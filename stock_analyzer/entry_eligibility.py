"""Shared new-entry eligibility (docs/plans/shared-entry-check.md, chunk 2).

One pure place for the checks that decide whether a NEW position may be
called today: stale data, market tone, macro calendar (G-07), negative news,
earnings.  Grow Today calls the lifted pieces in place (zero behaviour
change); the Watchlist / email / Analysis surfaces call ``entry_check`` from
later chunks.

Pure: no clock reads (``now_et`` / ``today`` are always passed in), no app or
``stock_analyzer.db`` imports, every threshold imported from ``constants``.
"""
from __future__ import annotations

import math
from datetime import date, datetime as _datetime, time as _time
from zoneinfo import ZoneInfo

from stock_analyzer import buy_check_state as _bcs
from stock_analyzer import entry_stretch as _es
from stock_analyzer import fund_buy_bar as _fbb
from stock_analyzer import journal_read as _jr
from stock_analyzer import macro_read as _mr
from stock_analyzer import macro_sector_gate as _msg
from stock_analyzer import own_chart_hold as _och
from stock_analyzer import price_dispute_hold as _pdh
from stock_analyzer import session_label as _sl
from stock_analyzer import session_phase as _sp
from stock_analyzer import tone_freshness as _tf
from stock_analyzer import trend_hold as _th
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.news_feed import (
    NEWS_STATUS_CACHED, NEWS_STATUS_ERROR, NEWS_STATUS_NONE,
)

from stock_analyzer.constants import (
    COMPOSITE_STRONG_BUY,
    EARNINGS_IMMINENT_DAYS,
    ETF_AUM_THIN_FLOOR_USD,
    EARNINGS_PAST_DATE_HOLD_DAYS,
    GROW_TODAY_MAX_FUND_AGE_DAYS,
    MACRO_IMMINENT_DAYS,
    MARKET_TONE_BEAR_PCT,
    MARKET_TONE_BULL_PCT,
    NEWS_SENTIMENT_NEGATIVE,
    RR_ENTRY_MIN,
    TONE_HOME_READ_MAX_AGE_MINUTES,
)


_ET_ZONE = ZoneInfo("America/New_York")


# ── Tone ─────────────────────────────────────────────────────────────────────
def classify_tone(sp500_pct) -> str:
    """bull / bear / flat from the S&P 500 daily % change."""
    return (
        "bull" if sp500_pct >= MARKET_TONE_BULL_PCT
        else "bear" if sp500_pct <= MARKET_TONE_BEAR_PCT
        else "flat"
    )


def _finite(x) -> bool:
    """A real, finite number (NaN / inf / bool / None / str are not)."""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def resolve_tone_state(home_ctx, home_is_today, home_built_at, live_pct, live_ok,
                      *, now_et=None, live_read_at=None, live_cause=None) -> dict:
    """Today's Home market context first, else the live read, else unavailable.

    A NaN / inf S&P change reads as unavailable on both legs (never classified).

    ``now_et=None`` (cron, tests) keeps the original rule: any same-day Home
    context with a readable tone is used.  With ``now_et`` the Home leg also
    needs ``tone_freshness.home_read_state(...)["state"] == "usable"`` (under
    ``TONE_HOME_READ_MAX_AGE_MINUTES`` old and the same session; buy-check C4a).

    The result adds ``why`` (None when Home's read was used; else why it wasn't:
    ``home_not_today`` / ``home_aged`` / ``home_other_session`` / ``home_failed`` /
    ``home_unreadable``, or ``live_failed`` when nothing was readable and Home
    can't be blamed) and ``home_read_at`` (Home's aware read time when known).
    ``as_of`` is Home's read time on the Home leg and ``live_read_at`` on the
    live leg. ``live_cause`` (IndexReadMissingSession C4: why the live S&P 500 read failed,
    e.g. "Yahoo has no S&P 500 close for Tue Dec 22") rides on an UNAVAILABLE state as the
    additive key ``cause``, read only by ``tone_freshness.unread_detail``; a non-str or
    empty cause adds nothing."""
    why = None
    home_read_at = None
    if now_et is None:
        home_ok = bool(home_is_today)
    else:
        hs = _tf.home_read_state(home_ctx, home_is_today, now_et)
        home_ok = hs["state"] == _tf.STATE_USABLE
        home_read_at = hs["read_at"]
        why = _tf.why_for_state(hs["state"])
    if (
        home_ok
        and isinstance(home_ctx, dict)
        and home_ctx.get("tone_available") is True
        and home_ctx.get("tone") is not None
        and _finite(home_ctx.get("sp500_pct"))
    ):
        return {
            "tone": home_ctx.get("tone"),
            "sp500_pct": home_ctx.get("sp500_pct"),
            "available": True,
            "source": "home",
            "as_of": home_built_at,
            "why": None,
            "home_read_at": home_read_at,
        }
    if live_ok and _finite(live_pct):
        return {
            "tone": classify_tone(live_pct),
            "sp500_pct": live_pct,
            "available": True,
            "source": "live",
            "as_of": live_read_at,
            "why": why,
            "home_read_at": home_read_at,
        }
    # Nothing readable: blame Home only when it had a read that couldn't be used.
    if why in (None, _tf.WHY_HOME_NOT_TODAY):
        why = _tf.WHY_LIVE_FAILED
    out = {"tone": None, "sp500_pct": None, "available": False, "source": None,
           "as_of": None, "why": why, "home_read_at": home_read_at}
    if isinstance(live_cause, str) and live_cause.strip():
        out["cause"] = live_cause.strip()
    return out


# ── Macro (G-07) ─────────────────────────────────────────────────────────────
def _days_until(date_str, today: date):
    try:
        d = date.fromisoformat(str(date_str)[:10])
        return (d - today).days
    except Exception:
        return None


def macro_block_map(macro_events, today: date, now_et):
    """Sector -> reason map of imminent HIGH macro events.

    Returns ``None`` when ``macro_events is None`` (unchecked); a map with empty
    sets when checked and nothing applies.  ``now_et`` is a datetime (or time)
    in ET, or None (a same-day release then cannot be proven resolved, so the
    gate stays on -- fail safe, as before).
    """
    if macro_events is None:
        return None
    from stock_analyzer.macro_calendar import HIGH as _MC_HIGH, affected_sectors as _aff_sectors
    blocked: set = set()
    reasons: dict = {}
    for _ev in macro_events:
        if _ev.get("impact") != _MC_HIGH:
            continue
        _d = _days_until(_ev.get("date"), today)
        if _d is None or _d < 0 or _d > MACRO_IMMINENT_DAYS:
            continue
        # Today's events: FOMC is never lifted same-day; other HIGH events lift
        # when FRED confirms the actual (released) or the wall clock has passed
        # the scheduled release time. Any exception keeps the gate on.
        if _d == 0 and _ev.get("category") != "Fed Policy":
            _resolved = bool(_ev.get("released"))
            if not _resolved and _ev.get("time_et"):
                try:
                    _now_t = now_et.time() if hasattr(now_et, "time") else now_et
                    _resolved = _time.fromisoformat(_ev["time_et"]) <= _now_t
                except Exception:
                    pass
            if _resolved:
                continue
        _affected = _aff_sectors(_ev.get("category", ""))
        if "__ALL__" in _affected:
            blocked = {"__ALL__"}
            reasons["__ALL__"] = f"{_ev.get('event','')} ({_ev.get('date')}) — {_d}d away"
            break
        for _s in _affected:
            blocked.add(_s)
            reasons.setdefault(_s, f"{_ev.get('event','')} ({_ev.get('date')}) — {_d}d away")
    return {"sectors": blocked, "reasons": reasons}


def macro_hold(sector, block_map):
    """Reason string if ``sector`` is held by the macro map, else None.

    Delegates to ``macro_sector_gate.decide``: only a "blocked" state returns a
    reason (never an empty one: membership decides, the text only words it).
    An unknown sector is NOT a hold here; Grow Today abstains on it separately."""
    if not block_map:
        return None
    d = _msg.decide(sector, block_map)
    if d["state"] != "blocked":
        return None
    return d["event_reason"] or "imminent HIGH-impact macro event"


# ── Data trust ───────────────────────────────────────────────────────────────
def data_trust_hold(bundle):
    """None (no hold) or a hold dict: stale cache, then fundamentals age."""
    if bundle.get("stale_as_of") is not None:
        return {
            "check": "stale", "gate_id": None, "kind": "stale_as_of",
            "reason": f"score uses cached data from {bundle.get('stale_as_of')}",
            "clears_when": "a refresh brings fresh data — reload the page",
            "gate_value": None, "gate_threshold": None,
        }
    _fund_age = bundle.get("fund_cache_age_days")
    if _fund_age is not None and _fund_age > GROW_TODAY_MAX_FUND_AGE_DAYS:
        return {
            "check": "stale", "gate_id": None, "kind": "fund_age",
            "reason": (f"fundamentals {_fund_age} days old — the score uses fundamentals "
                       f"older than {GROW_TODAY_MAX_FUND_AGE_DAYS} days"),
            "clears_when": "a refresh brings fresh data — reload the page",
            "gate_value": _fund_age, "gate_threshold": GROW_TODAY_MAX_FUND_AGE_DAYS,
        }
    return None


# ── News ─────────────────────────────────────────────────────────────────────
def is_negative_news(avg_compound) -> bool:
    """Same predicate as ``reconcile_signals``' negative-news skip."""
    return avg_compound is not None and avg_compound <= NEWS_SENTIMENT_NEGATIVE


def news_compound(items):
    """Mean ``compound`` over the headlines, or None when there are none."""
    items = list(items or [])
    if not items:
        return None
    return sum(n.get("compound", 0) for n in items) / len(items)


# ── Ordered check functions (A4) ─────────────────────────────────────────────
# Each takes the context dict and returns None (pass), or a dict with
# kind "hold" (a hold row), "unchecked" (a {check, why} note) or "passed"
# (a {check, detail} note: the check ran and cleared, shown so a pass is not
# invisible).
def _gid(ctx, name):
    gids = ctx.get("gate_ids")
    return None if gids is None else gids.get(name)


def check_stale(ctx):
    b = ctx.get("bundle")
    if b is None:
        return {"kind": "unchecked", "check": "stale",
                "why": "no data bundle — the stale-data check couldn't run"}
    h = data_trust_hold(b)
    return None if h is None else {"kind": "hold", **h}


def check_tone(ctx):
    ts = ctx.get("tone_state")
    if not isinstance(ts, dict) or not ts.get("available"):
        # Buy-check C4a (owner D1 of 2026-10-16 reversed 2026-11-27): a market
        # that couldn't be read HOLDS a new entry; it is never read as flat.
        # No gate_id and no _HOLD_SUPPRESSION_KIND entry: a data abstention, not
        # a ledgered policy gate.
        return {
            "kind": "hold", "check": "tone_unread", "gate_id": None,
            "reason": _tf.unread_reason(ts),
            "clears_when": ("the S&P 500 read succeeds — re-checked every time "
                            "you open this page"),
            "gate_value": None, "gate_threshold": None,
        }
    if ts.get("tone") == "bear":
        pct = ts.get("sp500_pct")
        return {
            "kind": "hold", "check": "tone", "gate_id": _gid(ctx, "tone"),
            "reason": ("market risk-off"
                       + (f" (S&P {pct:+.1f}%)" if isinstance(pct, (int, float)) else "")),
            "clears_when": (f"a session where the S&P isn't down {abs(MARKET_TONE_BEAR_PCT):g}% "
                            "or more — re-checked every time you open this page"),
            "gate_value": pct, "gate_threshold": MARKET_TONE_BEAR_PCT,
        }
    return None


def check_macro(ctx):
    bundle = ctx.get("bundle")
    is_etf = isinstance(bundle, dict) and bundle.get("asset_type") == ASSET_TYPE_ETF
    d = _msg.decide(ctx.get("sector"), ctx.get("macro_map"), is_etf=is_etf,
                    sector_error=ctx.get("sector_error") is True)
    if d["state"] == "unchecked":
        # buy-check C4m: an unreadable calendar HOLDS the name (never "no event").
        return {**_mr.entry_hold()}
    if d["state"] == "blocked":
        return {
            "kind": "hold", "check": "macro", "gate_id": _gid(ctx, "macro"),
            "reason": f"macro event · {d['event_reason']}",
            "clears_when": "the release is out",
            "gate_value": None, "gate_threshold": MACRO_IMMINENT_DAYS,
        }
    if d["state"] == "unknown":
        # No gate_id and no _HOLD_SUPPRESSION_KIND entry: a data abstention, not
        # a ledgered policy gate (macro-sector-gate plan C2).
        return {
            "kind": "hold", "check": "macro_unknown_sector", "gate_id": None,
            "reason": d["reason"],
            "clears_when": _msg.unknown_clears_when(is_etf=is_etf),
            "gate_value": None, "gate_threshold": MACRO_IMMINENT_DAYS,
        }
    return None


def check_news(ctx):
    news = ctx.get("news")
    if news and not isinstance(news, dict):
        # Fail CLOSED on a malformed input, as before 3a (the caller's
        # except turns this into "entry check couldn't run").
        raise TypeError(f"check_news: news must be a dict or None, got {type(news).__name__}")
    t = ctx.get("ticker")
    who = str(t).upper() if t else "this ticker"
    # Headlines the relevance filter dropped (named another company). None/absent =
    # not checked; only a real positive int is disclosed.
    _bd = ctx.get("bundle")
    unrel = _bd.get("news_unrelated_n") if isinstance(_bd, dict) else None
    unrel = unrel if isinstance(unrel, int) and not isinstance(unrel, bool) and unrel > 0 else 0
    if isinstance(news, dict) and news.get("compound") is not None and news.get("n"):
        # Real headlines are evaluated whatever the feed status says.
        c = news["compound"]
        n = news["n"]
        if is_negative_news(c):
            return {
                "kind": "hold", "check": "news", "gate_id": None,
                "reason": f"negative news (avg {c:+.2f} across {n} headlines)",
                "clears_when": f"the news average rises above {NEWS_SENTIMENT_NEGATIVE:g}",
                "gate_value": c, "gate_threshold": NEWS_SENTIMENT_NEGATIVE,
            }
        return {"kind": "passed", "check": "news", "n": n, "compound": c,
                "detail": (f"{n} headline{'s' if n != 1 else ''}, avg {c:+.2f}"
                           f" — above the negative-news bar ({NEWS_SENTIMENT_NEGATIVE:+.2f})"
                           + (f" · {unrel} that didn't name {who} not counted"
                              if unrel else ""))}
    bundle = ctx.get("bundle")
    status = bundle.get("news_status") if isinstance(bundle, dict) else None
    if (ctx.get("news_read_failed") is True
            or status in (NEWS_STATUS_ERROR, NEWS_STATUS_CACHED)):
        return {"kind": "unchecked", "check": "news",
                "why": f"headlines for {who} couldn't be read — the news check didn't run"}
    if status == NEWS_STATUS_NONE:
        return {"kind": "unchecked", "check": "news",
                "why": f"no headlines tagged to {who}"}
    if unrel:
        return {"kind": "unchecked", "check": "news",
                "why": (f"no headlines naming {who} — {unrel} headline{'s' if unrel != 1 else ''}"
                        f" tagged to {who} didn't name it in the title and "
                        f"{'weren' if unrel != 1 else 'wasn'}'t counted")}
    return {"kind": "unchecked", "check": "news", "why": "no recent headlines to check"}


def check_earnings(ctx):
    d = ctx.get("earnings_days")
    if d is not None and 0 <= d <= EARNINGS_IMMINENT_DAYS:
        return {
            "kind": "hold", "check": "earnings", "gate_id": None,
            "reason": "earnings today" if d == 0 else f"earnings in {d}d",
            "clears_when": "the report is out",
            "gate_value": d, "gate_threshold": EARNINGS_IMMINENT_DAYS,
        }
    # Buy-check C3b: the imminent policy hold above binds first. Then a date that
    # couldn't be confirmed HOLDS the name (`earnings_unknown`, an abstention: no gate
    # id, no ledger row). A bundle with no `earnings_resolved` stamp (legacy / test, or
    # no bundle at all) is unchanged.
    b = ctx.get("bundle")
    h = _bcs.earnings_unknown_hold(b, d)
    if h is not None:
        return h
    note = _bcs.earnings_pass_note(b)
    if note:
        return {"kind": "passed", "check": "earnings", "detail": note}
    return None


def check_journal(ctx):
    """Buy-check C5 chunk B (SoldTodayLeak): an unreadable trade journal HOLDS the
    name -- the app can't tell whether it was sold today. Only an explicit False
    (the surface tried and failed) holds; None / absent / True do not. No gate_id
    and no ledger row: a data abstention."""
    if ctx.get("trades_read") is False:
        return {**_jr.entry_hold()}
    return None


def check_trend(ctx):
    """Entry-holds Batch A1 (docs/plans/entry-holds-batch-a.md A1-3): the S&P 500 trend
    holds the name while its last completed session's label reads Weakening or Falling
    (``trend_hold``; rule A of the entry-regime check). ``ctx["trend_state"]`` None /
    absent = not wired = no hold (the ``check_journal`` precedent); ``clear`` holds
    nothing; ``unknown`` holds as the abstention ``trend_unread`` (no gate id). A
    ``trend`` hold carries the calling surface's ``gate_ids["trend"]`` (G-37 on the
    Watchlist). Appended LAST to ``DEFAULT_CHECKS``: every other hold binds first."""
    h = _th.entry_hold(ctx.get("trend_state"))
    if h is None:
        return None
    if h["check"] == _th.CHECK_TREND:
        h = {**h, "gate_id": _gid(ctx, "trend")}
    return h


def check_stretch(ctx):
    """B3 / entry timing C1 (docs/plans/entry-timing.md): a not-held new entry OUTSIDE Grow
    Today's lane is held while its price is more than ``ENTRY_STRETCH_MAX_ATR`` ATRs above its
    20-day average, both from completed daily bars as of ``ctx["as_of"]``
    (``entry_stretch.entry_result``). ``ctx["as_of"]`` None / absent = not wired = no hold and
    no note (the ``check_journal`` / ``check_trend`` precedent). A wired check that can't
    measure holds as the abstention ``stretch_unread`` (no gate id), never a pass.
    ``ctx["grow_lane"]`` True = Grow Today's own name, decided there (a passed lane note);
    False / None = the check applies. A ``stretch`` hold carries the calling surface's
    ``gate_ids["stretch"]`` (G-40 on the Watchlist). Appended LAST to ``DEFAULT_CHECKS``: every
    other hold binds first."""
    if ctx.get("as_of") is None:
        return None
    r = _es.entry_result(ctx.get("bundle"), ctx["as_of"], ctx.get("grow_lane"))
    if r.get("kind") == "hold" and r.get("check") == _es.CHECK_STRETCH:
        r = {**r, "gate_id": _gid(ctx, "stretch")}
    return r


def check_deterioration(ctx):
    """D1 C2 (docs/plans/falling-name-hold.md; gate G-42): a not-held new entry is HELD while its OWN
    chart reads EXIT: the drop from the 63-bar high is at or past the ATR-scaled EXIT line AND the
    price is under its 50-day average, both from completed daily bars as of ``ctx["as_of"]``
    (``own_chart_hold.entry_result``). ``ctx["as_of"]`` None / absent = not wired = no hold and no
    note (the ``check_stretch`` precedent). A wired check that can't read the chart holds as the
    abstention ``deterioration_unread`` (no gate id), never a pass; a young listing (under 50 completed
    sessions) passes with a ``young`` note. There is NO Grow-lane bypass: 🏠 Grow Today holds this
    check too, so a Grow-lane name is not exempt. A ``deterioration`` hold carries the calling surface's
    ``gate_ids["deterioration"]`` (G-42 on the Watchlist). Runs after ``check_stretch`` and before
    ``check_price_dispute`` (a stretched name stays G-40-bound)."""
    if ctx.get("as_of") is None:
        return None
    r = _och.entry_result(ctx.get("bundle"), ctx["as_of"])
    if r is not None and r.get("kind") == "hold" and r.get("check") == _och.CHECK_HOLD:
        r = {**r, "gate_id": _gid(ctx, "deterioration")}
    return r


def check_price_dispute(ctx):
    """XcheckBuyHold C1 (docs/plans/xcheck-buy-hold.md): a not-held new entry OUTSIDE Grow Today's
    lane is HELD while its two price sources disagree (`price_dispute_hold.entry_result`).
    ``ctx["price_check"]`` is `price_dispute_hold.ticker_input`'s result for this name: None /
    absent = not wired = no hold and no note (the ``check_stretch`` precedent); a name whose
    check couldn't run carries the "couldn't be checked against a second source" note, never a
    pass. ``ctx["grow_lane"]`` True = Grow Today (or an unreleased allocation from Grow Today's own emails) decides
    this name. Appended LAST to ``DEFAULT_CHECKS`` and an abstention check: a policy hold
    (G-28 / G-29 / G-37 / G-40) always binds first."""
    return _pdh.entry_result(ctx.get("price_check"), ticker=ctx.get("ticker"),
                             grow_lane=ctx.get("grow_lane"))


# ── Fund buy bar (EtfBuyBarSplit; C2a built, C2b wired into DEFAULT_CHECKS) ──
def _fund_hold(leg, ticker, *, total=None, aum=None, held=None, group=None, pct=None,
               origin=None) -> dict:
    """A fund hold dict for one `fund_buy_bar` leg: its wording from `fund_buy_bar.hold_text`,
    its check name from `fund_buy_bar.CHECK_BY_LEG`; ``origin`` names the producing check
    (`fund_bar` / `fund_up_day`). No gate id and no ledger row (pages write
    none). `same_check` None: no other surface applies a fund hold's sentence."""
    txt = _fbb.hold_text(leg, ticker=ticker, total=total, aum=aum, held=held, group=group,
                         pct=pct)
    gv, gt = ((total, COMPOSITE_STRONG_BUY) if leg == _fbb.LEG_SCORE
              else (aum, ETF_AUM_THIN_FLOOR_USD) if leg == _fbb.LEG_AUM_LOW
              else (pct, MARKET_TONE_BULL_PCT) if leg == _fbb.LEG_UP_DAY
              else (None, None))
    return {
        "kind": "hold", "check": _fbb.CHECK_BY_LEG[leg], "gate_id": None, "leg": leg,
        # which check function produced it (a crash inside check_fund_up_day reads on the
        # "Fund up day" tile, not the "Fund bar" tile)
        "origin": origin or (_fbb.CHECK_FUND_UP_DAY if leg == _fbb.LEG_UP_DAY
                             else _fbb.CHECK_FUND_BAR),
        "reason": txt["reason"], "clears_when": txt["clears_when"],
        "gate_value": gv, "gate_threshold": gt,
        "banner_title": txt["banner_title"], "banner_body": txt["banner_body"],
        "same_check": None,
    }


def check_fund_bar(ctx):
    """EtfBuyBarSplit (owner Q1): a not-held FUND meets 🏠 Grow Today's own fund bar on every
    page, before the tone and the trend. Never raises, and a non-fund (None, {}, a non-dict,
    a stock, a legacy bundle with no asset_type) is always None, so no stock is ever frozen.
    A fund whose check blows up holds as the abstention ``fund_bar_unread`` ("the fund check
    couldn't run"); if even "is it a fund" can't be judged the answer is None.

    Policy legs first, in this order, the first one found is the ``fund_bar`` hold: (1) D-G, a
    fund you hold tracks the same index (``ctx["fund_ctx"]["group"]`` state ``held_group``),
    (2) fund assets under the floor, (3) composite under the bar. Then the abstentions
    (``fund_bar_unread``): the registry unread, the composite unread, the fund size unread.
    A fund at 70 whose size is unread is "needs 75" (true and decisive), not "no decision".
    Otherwise a pass note (check ``fund_bar``). ``fund_ctx`` None / absent = not wired: no D-G
    leg and no same-index clause in the pass note."""
    try:
        if not _fbb.is_fund(ctx.get("bundle")):
            return None
    except Exception:
        return None
    tk = None
    try:
        tk = ctx.get("ticker")
        fc = ctx.get("fund_ctx")
        # Only fund_ctx None is "not wired". A fund_ctx that is given but malformed (not a
        # dict, or no "group" key) means the registry read can't be trusted: unread, never
        # silently skipped. {"group": None} is the explicit "D-G not wired".
        group_bad = fc is not None and (not isinstance(fc, dict) or "group" not in fc)
        group = fc.get("group") if isinstance(fc, dict) else None
        gstate = group.get("state") if isinstance(group, dict) else None
        s = _fbb.bar_legs(ctx.get("bundle"))
        v = s["values"]
        if gstate == "held_group":
            return _fund_hold(_fbb.LEG_GROUP_HELD, tk, held=group.get("held"),
                              group=group.get("group"))
        if s["state"] == "hold":
            return _fund_hold(s["leg"], tk, total=v["total"], aum=v["aum"])
        if group_bad or (group is not None and gstate != "clear"):
            return _fund_hold(_fbb.LEG_GROUP_UNREAD, tk)
        if s["state"] == "unread":
            return _fund_hold(s["leg"], tk)
        if s["state"] != "clear":
            return _fund_hold(_fbb.LEG_CHECK_FAILED, tk)
        return {"kind": "passed", "check": _fbb.CHECK_FUND_BAR,
                "detail": _fbb.pass_detail(tk, v["total"], v["aum"], group is not None)}
    except Exception:
        try:
            return _fund_hold(_fbb.LEG_CHECK_FAILED, tk, origin=_fbb.CHECK_FUND_BAR)
        except Exception:
            return None


def check_fund_up_day(ctx):
    """EtfBuyBarSplit (owner Q2 / Q3): a not-held FUND is bought only on an up day. Never
    raises; a non-fund is always None; a fund whose check blows up is ``fund_bar_unread``.

    The market read (``ctx["tone_state"]``) must be available, else None (``check_tone`` holds
    as ``tone_unread`` and speaks once); a bear read is None too (``check_tone`` holds it). Then
    the read's ``as_of`` must be an aware datetime, else the abstention ``fund_bar_unread``
    ("today's market move couldn't be dated", fail closed). A read NOT from today's open
    session (``session_label.price_move_session`` says the read time is before today's open,
    a weekend or a holiday, or the read is at or after ``session_phase.session_close``, 16:00
    or the half-day close) is None: ``page_sizing.session_hold`` withholds every size outside
    the session, the same as for a stock. Inside the session: tone bull is a pass note (check
    ``fund_up_day``); tone flat is a pass note with lane "grow" only when
    ``ctx["fund_ctx"]["listed"]`` is True (Home's Grow Today list holds the fund today, Q3),
    else a ``fund_up_day`` hold (no gate id). Any other tone holds (only bull and a listed flat
    pass)."""
    try:
        if not _fbb.is_fund(ctx.get("bundle")):
            return None
    except Exception:
        return None
    tk = None
    try:
        tk = ctx.get("ticker")
        ts = ctx.get("tone_state")
        if not isinstance(ts, dict) or not ts.get("available"):
            return None
        tone = ts.get("tone")
        if tone == "bear":
            return None
        as_of = ts.get("as_of")
        if (not isinstance(as_of, _datetime) or as_of.tzinfo is None
                or as_of.tzinfo.utcoffset(as_of) is None):
            return _fund_hold(_fbb.LEG_DATE_UNREAD, tk, origin=_fbb.CHECK_FUND_UP_DAY)
        t = as_of.astimezone(_ET_ZONE)
        is_today, day = _sl.price_move_session(t)
        if not is_today or t >= _sp.session_close(day):
            return None
        pct = ts.get("sp500_pct")
        pct = pct if _finite(pct) else None
        if _fbb.up_day_leg(tone)["state"] == "clear":
            return {"kind": "passed", "check": _fbb.CHECK_FUND_UP_DAY,
                    "detail": _fbb.up_day_pass_detail(pct)}
        fc = ctx.get("fund_ctx")
        if tone == "flat" and isinstance(fc, dict) and fc.get("listed") is True:
            return {"kind": "passed", "check": _fbb.CHECK_FUND_UP_DAY, "lane": "grow",
                    "detail": _fbb.PASS_DETAIL_LISTED}
        return _fund_hold(_fbb.LEG_UP_DAY, tk, pct=pct, origin=_fbb.CHECK_FUND_UP_DAY)
    except Exception:
        try:
            return _fund_hold(_fbb.LEG_CHECK_FAILED, tk, origin=_fbb.CHECK_FUND_UP_DAY)
        except Exception:
            return None


# stale -> fund_bar -> tone -> fund_up_day -> macro -> news -> earnings -> journal -> trend ->
# stretch -> deterioration -> price_dispute. A future check is one function above plus one entry here.
# (`check_fund_bar` binds before the tone and the trend, owner Q1; `check_fund_up_day` sits right
# after `check_tone` so on a bear / unread market `check_tone` speaks once. Both return None for a
# non-fund, so a stock's run is unchanged. EtfBuyBarSplit C2b.)
DEFAULT_CHECKS = (check_stale, check_fund_bar, check_tone, check_fund_up_day, check_macro,
                  check_news, check_earnings, check_journal, check_trend, check_stretch,
                  check_deterioration, check_price_dispute)

DEFAULT_GATE_IDS = {"tone": None, "macro": None}

# Data holds, not policy gates: a check that couldn't run (a data abstention), or
# (price_dispute) a price read that the two sources dispute. The set sets BINDING
# PRIORITY only: when a policy hold fires on the same name it binds instead, so the
# ledgered gate row (G-28 etc.) is never lost behind a data hold. It does not mean
# "no decision": a price dispute is a held call (don't copy this set into a
# "no decision" classifier such as watchlist_lane._ABSTAIN_HOLD).
_ABSTENTION_CHECKS = frozenset({"tone_unread", _mr.CHECK_UNREAD, _jr.CHECK_UNREAD,
                                _bcs.CHECK_EARNINGS_UNKNOWN, _th.CHECK_UNREAD,
                                _es.CHECK_UNREAD, _pdh.CHECK_PRICE_DISPUTE,
                                _fbb.CHECK_FUND_BAR_UNREAD, _och.CHECK_UNREAD})


def _binding_hold(holds):
    """The first hold whose ``check`` is not an abstention, else the first hold
    (None when there are none). ``holds`` order itself is unchanged."""
    for h in holds:
        if not (isinstance(h, dict) and h.get("check") in _ABSTENTION_CHECKS):
            return h
    return holds[0] if holds else None


def entry_check(*, bundle=None, tone_state=None, sector=None, macro_map=None,
                news=None, earnings_days=None, gate_ids=None, checks=None,
                ticker=None, news_read_failed=False, trades_read=None,
                trend_state=None, sector_error=False, as_of=None,
                grow_lane=None, price_check=None, fund_ctx=None) -> dict:
    """Run every check; never returns None.

    Returns ``eligible``/``holds``/``binding`` plus ``unchecked`` (checks that
    couldn't run) and ``passed`` (checks that ran and cleared, a
    ``{check, detail}`` note each; a pass never blocks).  ``ticker`` only words
    the news note; ``news_read_failed`` True = the headline read itself raised.

    ``news`` is ``{"compound", "n", "headline"}`` or None. ``gate_ids`` maps
    "tone"/"macro" (and "trend" / "stretch" / "deterioration") to the calling surface's ledger gate id
    (stale/news/earnings never carry one). ``macro_map`` is ``macro_block_map``'s result (None = the
    calendar couldn't be read: a HOLD, ``macro_unread``). ``trades_read`` is False
    when the surface's strict read of the trade journal failed (a HOLD,
    ``trades_unread``: the app can't tell whether the name was sold today); None
    (not wired) and True hold nothing. ``trend_state`` is ``trend_hold.state_from``'s
    result: ``hold`` holds the name (``trend``, ledger id from ``gate_ids["trend"]``),
    ``unknown`` holds it as the abstention ``trend_unread``, ``clear`` and None (not
    wired) hold nothing. ``sector_error`` True (R7 C11) = the surface's sector resolution
    crashed, so an unknown-sector macro hold says "couldn't be resolved" rather than
    "no sector label from the data provider". ``as_of`` (B3) is the ET date the price stretch
    is measured as of (completed bars before it): None = the stretch check is not wired and
    holds nothing (and the own-chart check, D1 C2, reads the same ``as_of``: completed bars before it,
    held as ``deterioration`` / ``deterioration_unread``); ``grow_lane`` True = 🏠 Grow Today's own name
    (the stretch check passes with a lane note; the own-chart check has no lane bypass), False / None =
    the check applies. ``price_check`` (XcheckBuyHold C1) is
    `price_dispute_hold.ticker_input`'s result for this name: a disputed one holds it
    (``price_dispute``, an abstention: no gate id, no ledger row), an unchecked one adds the
    "couldn't be checked against a second source" note; None = not wired (no hold, no note).
    ``fund_ctx`` (EtfBuyBarSplit) is ``{"listed": True|False|None, "group": {"state": "clear"} |
    {"state": "held_group", "held", "group"} | {"state": "unread", "why"} | None}`` for a
    not-held fund, read only by ``check_fund_bar`` / ``check_fund_up_day``; None = not wired.
    """
    ctx = {
        "bundle": bundle, "tone_state": tone_state, "sector": sector,
        "macro_map": macro_map, "news": news, "earnings_days": earnings_days,
        "gate_ids": gate_ids, "ticker": ticker, "news_read_failed": news_read_failed,
        "trades_read": trades_read, "trend_state": trend_state,
        "sector_error": sector_error, "as_of": as_of, "grow_lane": grow_lane,
        "price_check": price_check, "fund_ctx": fund_ctx,
    }
    holds: list = []
    unchecked: list = []
    passed: list = []
    for fn in (checks if checks is not None else DEFAULT_CHECKS):
        r = fn(ctx)
        if not r:
            continue
        r = dict(r)
        kind = r.pop("kind", "hold")
        if kind == "unchecked":
            unchecked.append({"check": r.get("check"), "why": r.get("why")})
        elif kind == "passed":
            note = {"check": r.get("check"), "detail": r.get("detail")}
            for k in ("n", "compound", "stretch", "lane", "young", "watch"):
                if k in r:
                    note[k] = r[k]
            passed.append(note)
        else:
            holds.append(r)
    return {
        "eligible": not holds,
        "holds": holds,
        "binding": _binding_hold(holds),
        "unchecked": unchecked,
        "passed": passed,
    }


# ── Watchlist wiring helpers (chunk 4) ───────────────────────────────────────
# Pure: app.py reads the caches / makes the live fetches and passes the RESULTS
# in; every decision (which tone source, which hold reads how) is here.
def news_ctx_from_items(items):
    """``{"compound", "n", "headline"}`` from curated headline items (the
    ``data.curate_news_items`` shape: ``title`` + raw-VADER ``compound``), or
    None when there are none (-> check_news reads the bundle's ``news_status`` to say WHY there are
    none: headlines couldn't be read vs no headline tagged to the ticker)."""
    items = [n for n in (items or []) if isinstance(n, dict)]
    if not items:
        return None
    worst = min(items, key=lambda n: n.get("compound", 0))
    return {"compound": news_compound(items), "n": len(items),
            "headline": worst.get("title")}


def pick_macro_events(home_events, home_is_today, live_events):
    """Today's Home brief's macro events first, else the live calendar read.
    None (= unchecked) only when neither is available; ``[]`` is a real
    "checked, none"."""
    if home_is_today and home_events is not None:
        return home_events
    return live_events


def watchlist_run_ctx(tone_state, macro_events, today: date, now_et,
                      trades_read=None, trend_state=None) -> dict:
    """The per-run part of an ``entry_ctx``: the tone state (from
    ``resolve_tone_state``), the macro block map (None when the events
    couldn't be loaded -> check_macro holds every name, ``macro_unread``) and
    ``trades_read`` (False when the surface's strict trade-journal read failed ->
    check_journal holds every name, ``trades_unread``; None = not wired) and
    ``trend_state`` (``trend_hold.state_from``'s result: hold / unknown hold every name,
    ``trend`` / ``trend_unread``; None = not wired, no hold). ``as_of`` (B3) is `today`: the ONE
    production wiring point for the price-stretch check (app Watchlist, cron Watchlist, Analysis
    and Research all build their run context here)."""
    return {"tone_state": tone_state,
            "macro_map": macro_block_map(macro_events, today, now_et),
            "trades_read": trades_read,
            "trend_state": trend_state,
            "as_of": today}


def watchlist_ticker_ctx(run_ctx, *, sector, classified, news_items,
                         sector_error=False, grow_lane=None, price_check=None) -> dict:
    """The full per-ticker ``entry_ctx``. ``sector`` is the curated
    ``sector_gate_context`` sector and is passed ONLY when ``classified`` (else
    None -> check_macro holds it as "sector unknown" while a sector-keyed event
    is imminent, and passes it when none is). ``news_items`` None means the
    headline read raised (``news_read_failed`` True -> "headlines couldn't be read");
    an empty list is a completed read with nothing usable, which check_news words
    from the bundle's ``news_status`` (``curate_news_items`` never returns None). ``grow_lane``
    (B3) is the caller's ``entry_rr_hold.in_lane`` read for this ticker (the lane is computed by
    callers: this module can't import ``entry_rr_hold``, an import cycle); True = Grow Today's
    own name. ``price_check`` (XcheckBuyHold C1) is `price_dispute_hold.ticker_input`'s result for
    this name, carried through to ``entry_check``; None = not wired."""
    return {
        "tone_state": run_ctx.get("tone_state"),
        "macro_map": run_ctx.get("macro_map"),
        "trades_read": run_ctx.get("trades_read"),
        "trend_state": run_ctx.get("trend_state"),
        "news": news_ctx_from_items(news_items),
        "news_read_failed": news_items is None,
        "sector": sector if classified else None,
        "sector_error": sector_error is True,
        "as_of": run_ctx.get("as_of"),
        "grow_lane": grow_lane,
        "price_check": price_check,
    }


def _fmt_clock(dt) -> "str | None":
    """12-hour clock text in ET: an aware datetime is converted to
    America/New_York first (a UTC-stamped read must not print UTC hours); a
    naive one is read as ET wall clock, as before."""
    try:
        if getattr(dt, "tzinfo", None) is not None and dt.tzinfo.utcoffset(dt) is not None:
            dt = dt.astimezone(_ET_ZONE)
        hour = dt.hour % 12 or 12
        return f"{hour}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"
    except Exception:
        return None


HOME_TODAY_OK = "home_today_ok"
HOME_TODAY_TONE_FAILED = "home_today_tone_failed"
HOME_NOT_TODAY = "home_not_today"


def home_tone_state(home_ctx, home_is_today) -> str:
    """How Home's Brief stands for TODAY's tone: built today with a real read,
    built today but its index read failed (Home then holds its new picks), or
    not built today. Drives the Protect banner's wording only."""
    if not home_is_today:
        return HOME_NOT_TODAY
    if isinstance(home_ctx, dict) and home_ctx.get("tone_available") is True:
        return HOME_TODAY_OK
    return HOME_TODAY_TONE_FAILED


def _fmt_read_time(as_of) -> "str | None":
    clock = _fmt_clock(as_of)
    return None if clock is None else clock


def _session_tail(tone_state) -> str:
    """" This is the move in the last session (Wed Nov 25), not today's." when the
    read's S&P move is an earlier session's; else ""."""
    phrase = _tf.session_phrase(tone_state)
    return f" This is the move {phrase}, not today's." if phrase else ""


def tone_source_line(tone_state, home_state=None) -> "str | None":
    """Where the tone came from, worded so it is true on every path.

    home  -> "Market read from Home's Brief, 9:42 AM ET." (time omitted when
             the context carries none);
    live  -> says why Home's read wasn't used from the state's ``why`` (else
             from ``home_state``);
    unavailable -> None (the caller says the check couldn't run instead).
    A read whose S&P move belongs to an earlier session says so (pre-open,
    weekend, holiday)."""
    if not isinstance(tone_state, dict) or not tone_state.get("available"):
        return None
    tail = _session_tail(tone_state)
    if tone_state.get("source") == "home":
        clock = _fmt_read_time(tone_state.get("as_of"))
        return ("Market read from Home's Brief" + (f", {clock} ET" if clock else "") + "." + tail)
    clock = _fmt_read_time(tone_state.get("as_of"))
    at = f" at {clock} ET" if clock else ""
    why = tone_state.get("why")
    home_clock = _fmt_read_time(tone_state.get("home_read_at"))
    home_read = f"Home's read from {home_clock} ET" if home_clock else "Home's read"
    n = TONE_HOME_READ_MAX_AGE_MINUTES
    if why == _tf.WHY_HOME_AGED:
        return f"Market read live{at} ({home_read} is over {n:g} minutes old)." + tail
    if why == _tf.WHY_HOME_OTHER_SESSION:
        return f"Market read live{at} ({home_read} is from an earlier session)." + tail
    if why == _tf.WHY_HOME_UNREADABLE:
        return f"Market read live{at} ({home_read} has no readable time)." + tail
    if why == _tf.WHY_HOME_FAILED or home_state == HOME_TODAY_TONE_FAILED:
        return (f"Market read live{at} — 🏠 Home's Brief couldn't read the market "
                "this run; its new picks are held until it can." + tail)
    if why == _tf.WHY_HOME_NOT_TODAY or home_state == HOME_NOT_TODAY:
        return f"Market read live{at} (🏠 Home's Brief isn't built today)." + tail
    return f"Market read live{at}." + tail


def tone_line(tone_state, home_state=None) -> "str | None":
    """One caption for a bull / flat day: the tone, the S&P change and where /
    when it was read (None on a bear day, where the Protect box says it, and
    when the tone is unavailable, where the unread box says it)."""
    ts = tone_state if isinstance(tone_state, dict) else {}
    if not ts.get("available") or ts.get("tone") not in ("bull", "flat"):
        return None
    pct = ts.get("sp500_pct")
    if not _finite(pct):
        return None
    src = tone_source_line(ts, home_state)
    return f"Market tone: {ts.get('tone')} (S&P {pct:+.1f}%)." + (f" {src}" if src else "")


def _tickers_held_only_by(recs, check, exclude) -> list:
    """Tickers of ENTRY_HELD cards whose every hold is ``check`` (one check name or
    a set / tuple of them), minus ``exclude`` (an Already-in-Portfolio /
    Sold-Today override replaces the held card)."""
    _checks = {check} if isinstance(check, str) else set(check)
    skip = {str(x).upper() for x in (exclude or ())}
    tickers = []
    for r in (recs if recs is not None else []):
        if not (isinstance(r, dict) and r.get("action") == "ENTRY_HELD"):
            continue
        if str(r.get("ticker", "")).upper() in skip:
            continue
        holds = r.get("holds")
        holds = [] if holds is None else holds
        if holds and all(isinstance(h, dict) and h.get("check") in _checks for h in holds):
            tickers.append(str(r.get("ticker")))
    return tickers


def watchlist_banner(tone_state, macro_map, recs, home_state=None, exclude=(),
                     trades_read=None, trend_state=None, after_close: bool = False) -> dict:
    """What the top of the Actionable view says.

    ``{"protect": None | {"title", "body", "source"},
    "unread": None | {"title", "body"}, "macro_unread": None | {"title", "body"},
    "trades_unread": None | {"title", "body"},
    "earnings_unknown": None | {"title", "body"}, "trend": None | {"title", "body"},
    "tone_line": str | None, "notes": [str, ...]}``.
    ``protect`` is set on a bear tone; "matching 🏠 Home" is said ONLY when the
    tone really came from Home's Brief. ``unread`` is set when the market move
    couldn't be read (new entries are HELD, never read as flat). The "would
    otherwise be Ready" lists are names held ONLY by that one tone check and not
    replaced by an Already-in-Portfolio / Sold-Today override (``exclude``).
    ``tone_line`` is one caption on every bull / flat day (the time and source
    of the read). ``macro_unread`` is set when the macro calendar couldn't be read
    (buy-check C4m: new entries are HELD; its list is the names held only by that
    check, or none when the tone is also unread -- the tone ``unread`` block then
    lists every name held only by either check, one list, never two).
    ``earnings_unknown`` (buy-check C3b) is set when at least one name is held ONLY by
    the unconfirmed-earnings-date check: it lists those names (minus ``exclude``) and is
    None when there are none (the hold is per name, not run-level).
    ``trades_unread`` is set when ``trades_read`` is False (buy-check C5 chunk B:
    the trade journal couldn't be read, so the app can't tell which names were sold
    today; new entries are HELD). ONE list across the unread blocks: the first
    active block in the order tone -> macro -> journal lists the names held only by
    the union of the unread checks; the later blocks carry no list. ``trend`` (entry-holds
    Batch A1) is set while ``trend_state`` is a hold (the S&P 500 trend label reads
    Weakening or Falling: names held ONLY by the ``trend`` check) or unknown (the trend
    couldn't be read: an abstention that joins the unread union above, so its own block
    lists names only when no earlier unread block is active); None = clear or not wired.
    ``after_close`` (TrendAsOfEveningWording; display only): the page is read after the
    session's close, so a trend hold's body says today's close is read tomorrow.
    ``notes`` is kept for future run-level disclosures (none today)."""
    notes: list = []
    macro_unread = None
    trades_unread = None
    protect = None
    unread = None
    _jr_unread = trades_read is False
    _tr_status = _th.status(trend_state)
    _tr_unread = _tr_status == "unknown"
    ts = tone_state if isinstance(tone_state, dict) else {}
    if not ts.get("available"):
        _macro_too = _mr.map_unread(macro_map)
        _unread_checks = {"tone_unread"}
        if _macro_too:
            _unread_checks.add(_mr.CHECK_UNREAD)
        if _jr_unread:
            _unread_checks.add(_jr.CHECK_UNREAD)
        if _tr_unread:
            _unread_checks.add(_th.CHECK_UNREAD)
        tickers = _tickers_held_only_by(recs, _unread_checks, exclude)
        n = len(tickers)
        unread = {
            "title": "Market move couldn't be read — new entries held",
            "body": ((f"{n} name{'s' if n != 1 else ''} would otherwise be "
                      f"Ready: {', '.join(tickers)}. " if n else "")
                     + _tf.unread_detail(ts)
                     + " Clears when the S&P 500 read succeeds — re-checked "
                       "every time you open this page."),
        }
    elif ts.get("tone") == "bear":
        pct = ts.get("sp500_pct")
        pct_txt = f"{pct:+.1f}%" if _finite(pct) else "down"
        tickers = _tickers_held_only_by(recs, "tone", exclude)
        n = len(tickers)
        matching = " matching 🏠 Home." if ts.get("source") == "home" else ""
        protect = {
            "title": (f"🛡️ Protect Mode — S&P {pct_txt} "
                      f"(risk-off at {MARKET_TONE_BEAR_PCT:g}% or worse)."),
            "body": ("New entries deferred," + matching if matching else "New entries deferred.")
                    + (f" {n} name{'s' if n != 1 else ''} would otherwise be "
                       f"Ready: {', '.join(tickers)}." if n else ""),
            "source": tone_source_line(ts, home_state),
        }
    if _mr.map_unread(macro_map):
        _both = unread is not None
        _m_checks = {_mr.CHECK_UNREAD}
        if _jr_unread:
            _m_checks.add(_jr.CHECK_UNREAD)
        if _tr_unread:
            _m_checks.add(_th.CHECK_UNREAD)
        _mtickers = [] if _both else _tickers_held_only_by(recs, _m_checks, exclude)
        _mn = len(_mtickers)
        macro_unread = {
            "title": "Macro calendar couldn't be read — new entries held",
            "body": ((f"{_mn} name{'s' if _mn != 1 else ''} would otherwise be "
                      f"Ready: {', '.join(_mtickers)}. " if _mn else "")
                     + "The app can't tell whether a CPI, jobs or Fed release is due, "
                       "so it holds new entries rather than assume none. Clears when "
                       "the macro calendar can be read — re-checked every time you "
                       "open this page."),
        }
    if _jr_unread:
        _j_checks = {_jr.CHECK_UNREAD}
        if _tr_unread:
            _j_checks.add(_th.CHECK_UNREAD)
        _jtickers = ([] if (unread is not None or macro_unread is not None)
                     else _tickers_held_only_by(recs, _j_checks, exclude))
        _jn = len(_jtickers)
        trades_unread = {
            "title": "Trade journal couldn't be read — new entries held",
            "body": ((f"{_jn} name{'s' if _jn != 1 else ''} would otherwise be "
                      f"Ready: {', '.join(_jtickers)}. " if _jn else "")
                     + "The app never suggests buying back a name the same day you "
                       "sold it, and without the journal it can't tell which names "
                       "you sold today. Clears when the trade journal can be read — "
                       "re-checked every time you open this page."),
        }
    trend = None
    if _tr_status == "hold":
        trend = _th.banner(trend_state, _tickers_held_only_by(recs, _th.CHECK_TREND, exclude),
                           after_close=after_close)
    elif _tr_unread:
        _earlier = (unread is not None or macro_unread is not None
                    or trades_unread is not None)
        trend = _th.banner(trend_state, [] if _earlier else _tickers_held_only_by(
            recs, {_th.CHECK_UNREAD}, exclude))
    earnings_unknown = None
    _etickers = _tickers_held_only_by(recs, _bcs.CHECK_EARNINGS_UNKNOWN, exclude)
    if _etickers:
        _en = len(_etickers)
        earnings_unknown = {
            "title": "Earnings date unconfirmed — new entries held",
            "body": (f"{_en} name{'s' if _en != 1 else ''} would otherwise be Ready: "
                     f"{', '.join(_etickers)}. "
                     f"{'Their' if _en != 1 else 'Its'} next earnings date couldn't be "
                     "confirmed, and a buy just before a report is what this check stops. "
                     "Clears when the date is confirmed (re-checked each time the data "
                     "reloads); a date on file that passed more than "
                     f"{EARNINGS_PAST_DATE_HOLD_DAYS} days ago stops holding."),
        }
    return {"protect": protect, "unread": unread, "macro_unread": macro_unread,
            "trades_unread": trades_unread, "earnings_unknown": earnings_unknown,
            "trend": trend,
            "tone_line": None if protect is not None else tone_line(ts, home_state),
            "notes": notes}


def held_budget_footer(em_line, allocs) -> str:
    """The sentence under a held card. The "not counted against today's budget"
    claim is made ONLY when the emailed-allocation record was actually read
    (``allocs`` not None) and holds nothing for the name (no emailed line)."""
    base = "No size and no trade button while held."
    if em_line:
        return base
    if allocs is None:
        return base
    return base + " Not counted against today's new-position budget."


# NEAR_ENTRY card `suppression_kind`s that are a portfolio-fit hold (Batch 4,
# JournalNoteFitHolds): G-05 sector, G-06 beta, and the fit / beta / sector
# abstentions. G-13 "rr" is excluded (a missing R:R, not a hold on the name). The correlated-group
# cap's three kinds (ClusterWeightUncapped C2b: a firm hold and the two no-decision holds) ride the
# same cache, so the Trade Journal note names the hold.
_FIT_HELD_KINDS = frozenset({"sector", "beta", "sector_unknown", "fit_unknown",
                             "beta_unknown", "fit_unpriced",
                             "group", "group_unmeasured", "group_unread"})


def watchlist_held_cache(recs, day_iso) -> "dict | None":
    """``{"day", "held": {TICKER: hold_reason}, "fit": [TICKER, ...]}`` over the
    ENTRY_HELD cards plus the NEAR_ENTRY cards a portfolio-fit hold downgraded
    (``suppression_kind`` in ``_FIT_HELD_KINDS``; reason = the card's
    ``portfolio_caution``), or None when there are no recs to read (the page couldn't
    build them -- never ``{}`` for failure; an empty ``held`` means checked, nothing
    held). ``fit`` is the sorted tickers whose held entry came from a fit card, mirroring
    ``held``'s writes (an ENTRY_HELD card overwrites the entry and makes it a market hold;
    a fit card marks it only when it inserts), so a reader can tell a market hold (stands
    after a trade) from a book-dependent fit hold (A6 C9b, `stale_withhold.journal_buy_note`).
    A cache built before this key existed has no ``fit``: readers treat it as unknown."""
    if recs is None:
        return None
    held = {}
    source = {}
    for r in recs:
        if not isinstance(r, dict):
            continue
        if r.get("action") == "ENTRY_HELD":
            tk = str(r.get("ticker", "")).upper()
            held[tk] = (r.get("hold_reason") or "held by the shared entry check")
            source[tk] = "entry"
        elif (r.get("action") == "NEAR_ENTRY"
                and r.get("suppression_kind") in _FIT_HELD_KINDS):
            tk = str(r.get("ticker", "")).upper()
            if tk not in held:
                held[tk] = r.get("portfolio_caution") or "held by the portfolio-fit check"
                source[tk] = "fit"
    return {"day": day_iso, "held": held,
            "fit": sorted(tk for tk, s in source.items() if s == "fit")}


def _note_reason(text) -> str:
    """A hold reason as it reads inside "— <reason>.": no trailing period."""
    return str(text if text is not None else "").strip().rstrip(".").strip()


def journal_hold_note(ticker, held_cache, today_iso, *, grow_hold=None,
                      grow_entry_hold=None) -> "str | None":
    """Trade Journal BUY-confirm awareness: 'Note: X is held today — <reason>.'
    None when nothing applies -- it never claims "not held" and never blocks.

    Sources, first match wins: (1) the 📋 Watchlist's held-today cache
    (``held_cache``; unreadable / not today's / the ticker absent = no match);
    (2) ``grow_hold`` -- Grow Today's own hold of this ticker, a dict with ``reason``
    (``redeploy_buy_check.grow_ticker_hold``): "Note: X is held in today's 🏠 Grow
    Today — <reason>."; (3) ``grow_entry_hold`` -- Grow Today's whole-day hold, a dict
    with ``reason`` (``redeploy_buy_check.grow_day_hold``): "Note: 🏠 Grow Today is
    holding new buys today — <reason>.".

    The two Grow Today arguments are used as passed: this function cannot see the
    brief's date or epoch, so the CALLER passes them only when the brief's date and
    coordination epoch are today's (both ``redeploy_buy_check`` helpers return None
    otherwise). Existing callers that pass neither read as before."""
    tk = str(ticker or "").upper()
    if isinstance(held_cache, dict) and held_cache.get("day") == today_iso:
        held = held_cache.get("held")
        if isinstance(held, dict) and tk in held:
            return f"Note: {tk} is held today — {_note_reason(held[tk])}."
    if isinstance(grow_hold, dict) and grow_hold.get("reason"):
        return (f"Note: {tk} is held in today's 🏠 Grow Today — "
                f"{_note_reason(grow_hold['reason'])}.")
    if isinstance(grow_entry_hold, dict) and grow_entry_hold.get("reason"):
        return ("Note: 🏠 Grow Today is holding new buys today — "
                f"{_note_reason(grow_entry_hold['reason'])}.")
    return None


def emailed_then_held_line(card, allocs, alloc_times=None) -> "str | None":
    """'Emailed at 9:45 AM with 6 sh — now deferred: <reason>' for an
    ENTRY_HELD card whose name was already sized in an email today; else None.
    The allocation is only READ -- it stays counted against today's budget.
    The email time is `alloc_times[TICKER]` when a dict is given, else the
    allocation's own `created_at` (BuyWindowSplit 1a-ii: the one allocations read
    carries it; no second read). No time -> "today".
    An allocation the owner released ("Not buying today", BuyWindowSplit 1b:
    `released_at` set) holds no room, so this returns None and the card's footer
    (`held_budget_footer`) can truthfully say it isn't counted against the budget."""
    if not isinstance(card, dict) or card.get("action") != "ENTRY_HELD":
        return None
    tk = str(card.get("ticker", "")).upper()
    alloc = allocs.get(tk) if isinstance(allocs, dict) else None
    if not isinstance(alloc, dict) or alloc.get("released_at"):
        return None
    sh = alloc.get("shares")
    try:
        sh_txt = f" with {float(sh):g} sh" if sh is not None and float(sh) > 0 else ""
    except (TypeError, ValueError):
        sh_txt = ""
    clock = None
    raw = alloc_times.get(tk) if isinstance(alloc_times, dict) else alloc.get("created_at")
    if raw is not None:
        try:
            import pytz
            from datetime import datetime as _dt
            d = raw if isinstance(raw, _dt) else _dt.fromisoformat(str(raw).replace("Z", "+00:00"))
            if d.tzinfo is not None:
                d = d.astimezone(pytz.timezone("America/New_York"))
            clock = _fmt_clock(d)
        except Exception:
            clock = None
    when = f"at {clock}" if clock else "today"
    reason = card.get("hold_reason") or "held by the shared entry check"
    word = "deferred" if card.get("hold_kind") == "tone" else "held"
    return f"Emailed {when}{sh_txt} — now {word}: {reason}"


HELD_KIND_LABELS = {
    "macro": "macro event",
    "macro_unknown_sector": "sector unknown (macro check)",
    "news": "negative news",
    "stale": "stale data",
    "earnings": "earnings",
    "check_failed": "entry check couldn't run",
    # buy-check C4a: the S&P 500 read couldn't run (never read as a flat day)
    "tone_unread": "market move couldn't be read",
    # buy-check C4m: the macro-event calendar couldn't be read
    "macro_unread": "macro calendar couldn't be read",
    # buy-check C5 chunk B: the trade journal couldn't be read (sold today unknown)
    "trades_unread": "trade journal couldn't be read",
    # entry-fail-closed C2a: a portfolio-fit / beta check that couldn't run
    "fit_unknown": "portfolio fit couldn't be checked",
    "beta_unknown": "portfolio beta couldn't be checked",
    # buy-check C3b: the next earnings date couldn't be confirmed
    "earnings_unknown": "earnings date unconfirmed",
    # entry-holds Batch A1: the S&P 500 trend label reads Weakening / Falling (G-37),
    # or the trend couldn't be read
    "trend": "market trend",
    "trend_unread": "market trend couldn't be read",
    # ClusterWeightUncapped C2b: the correlated-group cap (a firm hold) and its two no-decision
    # holds, read by the Analysis Shares column
    "group": "correlated-group cap",
    "group_unmeasured": "group can't be measured",
    "group_unread": "group check couldn't run",
    # B3 / entry timing C1: the price is more than ENTRY_STRETCH_MAX_ATR ATRs above its 20-day
    # average (G-40 on the Watchlist), or the stretch couldn't be measured
    "stretch": "price stretched",
    "stretch_unread": "price stretch couldn't be measured",
    # XcheckBuyHold C1: the two price sources disagree on the prior close or the live price
    "price_dispute": "price sources disagree",
    # D1 C2 (G-42): the name's own chart reads EXIT, or couldn't be read. These are HOLD-check names
    # (the `hold_kind` namespace); `fixed_trim_session.KIND_DETERIORATION` is the same string in an
    # unrelated namespace and has its own label map: never merge the two.
    "deterioration": "own chart reads EXIT",
    "deterioration_unread": "own chart couldn't be read",
}


def held_label(card) -> str:
    """Badge text of an ENTRY_HELD card: "Deferred — market risk-off" on a bear
    tone, "Held: <kind>" otherwise ("Held today" if the kind is unknown)."""
    kind = card.get("hold_kind") if isinstance(card, dict) else None
    if kind == "tone":
        return "Deferred — market risk-off"
    if kind in HELD_KIND_LABELS:
        return f"Held: {HELD_KIND_LABELS[kind]}"
    return "Held today"


# ── Watchlist email footer (chunk 5) ─────────────────────────────────────────
def email_footer_lines(entry_run) -> "list[str]":
    """Plain-text footer lines for the "Ready to Enter" email.

    ``entry_run`` is ``{"tone_state": <resolve_tone_state result>,
    "macro_available": bool}`` (what ``compute_watchlist_entries`` returns), or
    None / malformed -> no lines (an old caller says nothing rather than
    guessing). An optional ``entry_run["trend_state"]`` (``trend_hold.state_from``'s
    result) adds one line: the S&P 500 trend hold, "couldn't be read", or the clear read;
    an absent / None one adds nothing. RUN-level lines only: one for the tone the run used -- or that it
    couldn't be read -- and one if the macro calendar was unavailable. A check
    that couldn't run for a single name (no headlines) is that card's
    ``entry_unchecked`` note (an unknown sector is a hold, not a note), which the email prints under the name.  The caller escapes before building HTML.
    """
    if not isinstance(entry_run, dict):
        return []
    lines: list = []
    ts = entry_run.get("tone_state")
    if isinstance(ts, dict) and ts.get("available") and _finite(ts.get("sp500_pct")):
        clock = _fmt_clock(ts.get("as_of"))
        at = f" at {clock} ET" if clock else ""
        lines.append(
            f"Market tone{at}: {ts.get('tone')} (S&P {float(ts['sp500_pct']):+.1f}%). "
            "The app re-checks when you open it and defers if the market turns risk-off."
        )
    else:
        lines.append("Market tone couldn't be read — no name is listed as Ready to Enter this run.")
    if entry_run.get("macro_available") is not True:
        lines.append("Macro calendar couldn't be read — no name is listed as Ready to Enter this run.")
    if entry_run.get("trades_available") is False:
        # buy-check C5 chunk B: only an explicit False (the strict journal read
        # failed); an old payload without the key says nothing.
        lines.append("Trade journal couldn't be read — no name is listed as Ready to Enter this run.")
    _tst = entry_run.get("trend_state")
    _tstat = _th.status(_tst)
    if _tstat == "hold":
        lines.append(f"Market trend: the S&P 500 is {_tst.get('label_text') or 'Weakening or Falling'} "
                     f"(as of {_tst.get('close_text') or 'the last completed session'}) "
                     "— no name is listed as Ready to Enter this run.")
    elif _tstat == "unknown":
        lines.append("Market trend couldn't be read — no name is listed as Ready to Enter this run.")
    elif _tstat == "clear":
        lines.append(f"Market trend: the S&P 500 is {_tst.get('label_text') or 'not Weakening or Falling'} "
                     f"(as of {_tst.get('close_text') or 'the last completed session'}) "
                     "— no trend hold.")
    return lines


# ── Analysis wiring (chunk 6) ────────────────────────────────────────────────
# One decision for "may the Analysis page offer a share count for this name?"
# (docs/plans/shared-entry-check.md D7 / S-A).  The Watchlist runs the same
# ``entry_check`` over the same per-run context, so the two surfaces cannot
# disagree on a not-held Buy.  Held-name ADD sizing is deliberately unchanged
# here (the known D5 / S-D gap).
_ANALYSIS_BUY_LABELS = ("Buy", "Strong Buy")


def analysis_entry_hold(*, basis, label, held, entry=None, check_crashed=False,
                        trend_hold=None) -> dict:
    """``{offer_size, hold, holds, unchecked, passed, reason_if_no_size,
    entry_checked, crashed}`` (plus ``trend_held`` True on a held Buy the S&P 500 trend
    holds).

    * withheld / unknown verdict basis -> no size.
    * any non-Buy verdict (held or not) -> no size (S-A); no entry check needed.
    * held Buy (an add) -> size offered, unchanged (D5 gap); no check applied. EXCEPT
      ``trend_hold`` (``trend_hold.entry_hold``'s hold dict, entry-holds Batch A1, owner
      Q3): a trend hold withholds the add size too (``hold`` / ``holds`` carry it,
      ``entry_checked`` stays False: none of the other checks ran for a held name).
    * not-held Buy -> ``entry`` (an ``entry_check`` result) decides; any hold,
      a crashed check or a missing result -> no size (fail CLOSED).
    """
    out = {"offer_size": False, "hold": None, "holds": [], "unchecked": [], "passed": [],
           "reason_if_no_size": None, "entry_checked": False, "crashed": False}
    if basis not in ("equity", "etf"):
        out["reason_if_no_size"] = "verdict withheld"
        return out
    if label not in _ANALYSIS_BUY_LABELS:
        out["reason_if_no_size"] = (f"no size on a {label} verdict" if label
                                    else "no size without a verdict")
        return out
    if held:
        if isinstance(trend_hold, dict):
            out["hold"] = trend_hold
            out["holds"] = [trend_hold]
            out["reason_if_no_size"] = trend_hold.get("reason") or "held by the market trend"
            out["trend_held"] = True
            return out
        out["offer_size"] = True
        return out
    out["entry_checked"] = True
    if check_crashed or not isinstance(entry, dict):
        out["crashed"] = True
        out["reason_if_no_size"] = "entry check couldn't run"
        return out
    holds = entry.get("holds")
    holds = [] if holds is None else list(holds)
    unchecked = entry.get("unchecked")
    out["unchecked"] = [] if unchecked is None else list(unchecked)
    passed = entry.get("passed")
    out["passed"] = [] if passed is None else list(passed)
    out["holds"] = holds
    if holds:
        binding = entry.get("binding")
        out["hold"] = binding if binding is not None else holds[0]
        reason = out["hold"].get("reason") if isinstance(out["hold"], dict) else None
        out["reason_if_no_size"] = reason or "held by the entry check"
        return out
    out["offer_size"] = True
    return out


def analysis_needs_check(basis, label, held) -> bool:
    """True only for a not-held Buy / Strong Buy with a real verdict."""
    return bool(basis in ("equity", "etf") and label in _ANALYSIS_BUY_LABELS
                and not held)


def analysis_entry_decision(*, bundle, basis, label, held, run_ctx, sector,
                            classified, news_items, earnings, today: date,
                            ticker=None, sector_error=False, grow_lane=None,
                            price_check=None, fund_ctx=None) -> dict:
    """Build the per-ticker context with the Watchlist's own helpers, run
    ``entry_check`` and decide.  A crash anywhere in the check fails CLOSED
    (``reason_if_no_size`` = "entry check couldn't run"); a held name or a
    non-Buy verdict skips the check entirely.  ``grow_lane`` (B3) is the caller's
    ``entry_rr_hold.in_lane`` read for this ticker (True = 🏠 Grow Today's own name: the
    price-stretch check passes); the price stretch is measured as of ``run_ctx["as_of"]``.
    ``price_check`` (XcheckBuyHold C1) is `price_dispute_hold.ticker_input`'s result for this
    ticker (None = not wired). ``fund_ctx`` (EtfBuyBarSplit) is ``entry_check``'s fund input for a
    not-held fund (None = not wired)."""
    needs_check = analysis_needs_check(basis, label, held)
    entry = None
    crashed = False
    # Entry-holds Batch A1 (owner Q3): a held Buy's ADD size is held by the trend too.
    _trend_hold = (_th.entry_hold(run_ctx.get("trend_state"))
                   if held and isinstance(run_ctx, dict) else None)
    if needs_check:
        try:
            tctx = watchlist_ticker_ctx(run_ctx, sector=sector, classified=classified,
                                        news_items=news_items, sector_error=sector_error,
                                        grow_lane=grow_lane, price_check=price_check)
            entry = entry_check(
                bundle=bundle, tone_state=tctx["tone_state"], sector=tctx["sector"],
                macro_map=tctx["macro_map"], news=tctx["news"],
                earnings_days=_days_until(earnings, today) if earnings else None,
                ticker=ticker, news_read_failed=tctx["news_read_failed"],
                trades_read=tctx["trades_read"],
                trend_state=tctx["trend_state"],
                sector_error=tctx["sector_error"],
                as_of=tctx["as_of"], grow_lane=tctx["grow_lane"],
                price_check=tctx["price_check"], fund_ctx=fund_ctx,
            )
        except Exception:
            entry, crashed = None, True
    return analysis_entry_hold(basis=basis, label=label, held=held,
                               entry=entry, check_crashed=crashed,
                               trend_hold=_trend_hold)


def _trend_tile(decision, trend_state, crashed=False) -> dict:
    """The "Market trend" tile (entry-holds Batch A1): False on a trend / trend_unread
    hold, True on a clear read, None when the check crashed."""
    holds = decision.get("holds")
    hold = next((h for h in ([] if holds is None else holds)
                 if isinstance(h, dict) and h.get("check") in (_th.CHECK_TREND, _th.CHECK_UNREAD)),
                None)
    if crashed:
        return {"label": "Market trend", "state": None, "detail": "not checked"}
    if hold is not None:
        return {"label": "Market trend", "state": False,
                "detail": str(hold.get("reason") or "held")}
    ts = trend_state if isinstance(trend_state, dict) else {}
    return {"label": "Market trend", "state": True,
            "detail": (f"S&P 500 reads {ts.get('label_text')}" if ts.get("label_text")
                       else "S&P 500 trend isn't Weakening or Falling")}


def _stretch_tile(holds, passed, crashed) -> "dict | None":
    """The "Stretch" tile (B3): "not checked" when the entry check crashed (a crashed check
    leaves no hold or note, so this is read FIRST: like every other tile it reads "not
    checked", never a silent blank); None when the check left nothing on the decision (not
    wired); False on a stretch hold (its reason) or an unread hold ("couldn't be measured");
    None-state "Grow Today decides" for a name in the lane; True with the pass note's detail
    on a clear."""
    if crashed:
        return {"label": "Stretch", "state": None, "detail": "not checked"}
    hold = next((h for h in holds if isinstance(h, dict)
                 and h.get("check") in (_es.CHECK_STRETCH, _es.CHECK_UNREAD)), None)
    note = next((p for p in passed if isinstance(p, dict)
                 and p.get("check") == _es.CHECK_STRETCH), None)
    if hold is None and note is None:
        return None
    if hold is not None:
        if hold.get("check") == _es.CHECK_UNREAD:
            return {"label": "Stretch", "state": False, "detail": "couldn't be measured"}
        return {"label": "Stretch", "state": False, "detail": str(hold.get("reason") or "held")}
    if note.get("lane") is True:
        return {"label": "Stretch", "state": None, "detail": str(note.get("detail") or "")}
    return {"label": "Stretch", "state": True, "detail": str(note.get("detail") or "")}


def _chart_tile(holds, passed, crashed) -> "dict | None":
    """The "Own chart" tile (D1 C2, G-42): "not checked" when the entry check crashed (read FIRST, the
    ``_stretch_tile`` rule); None when the check left nothing on the decision (not wired); False on a
    ``deterioration`` hold (its reason, which ends with the clear price) or on the unread abstention
    ("couldn't be read"); None-state with the note's detail for a young listing (the 50-day own-chart
    check doesn't apply); True with the pass note's detail on a clear."""
    if crashed:
        return {"label": "Own chart", "state": None, "detail": "not checked"}
    hold = next((h for h in holds if isinstance(h, dict)
                 and h.get("check") in (_och.CHECK_HOLD, _och.CHECK_UNREAD)), None)
    note = next((p for p in passed if isinstance(p, dict)
                 and p.get("check") == _och.CHECK_HOLD), None)
    if hold is None and note is None:
        return None
    if hold is not None:
        if hold.get("check") == _och.CHECK_UNREAD:
            return {"label": "Own chart", "state": False, "detail": "couldn't be read"}
        return {"label": "Own chart", "state": False, "detail": str(hold.get("reason") or "held")}
    if note.get("young") is True:
        return {"label": "Own chart", "state": None, "detail": str(note.get("detail") or "")}
    return {"label": "Own chart", "state": True, "detail": str(note.get("detail") or "")}


def _fund_tiles(decision, holds, passed, crashed) -> "list[dict]":
    """The "Fund bar" and "Fund up day" tiles (EtfBuyBarSplit), LAST on the card so every
    existing tile keeps its index. A tile shows only when its check left a hold or a pass note;
    both read "not checked" when the entry check crashed on a fund (``decision["basis"]`` is
    "etf"). A stock never gets them: its decision carries neither hold nor note, and a crashed
    stock's basis is not "etf". The up-day tile also reads the fund-bar abstention for an
    undatable market read (leg ``date_unread``)."""
    if crashed:
        if decision.get("basis") == "etf":
            return [{"label": "Fund bar", "state": None, "detail": "not checked"},
                    {"label": "Fund up day", "state": None, "detail": "not checked"}]
        return []

    def _is_up_hold(h):
        return isinstance(h, dict) and (
            h.get("check") == _fbb.CHECK_FUND_UP_DAY
            or h.get("origin") == _fbb.CHECK_FUND_UP_DAY
            or (h.get("check") == _fbb.CHECK_FUND_BAR_UNREAD
                and h.get("leg") == _fbb.LEG_DATE_UNREAD))

    bar_hold = next((h for h in holds if isinstance(h, dict) and not _is_up_hold(h)
                     and h.get("check") in (_fbb.CHECK_FUND_BAR, _fbb.CHECK_FUND_BAR_UNREAD)),
                    None)
    up_hold = next((h for h in holds if _is_up_hold(h)), None)
    bar_note = next((p for p in passed if isinstance(p, dict)
                     and p.get("check") == _fbb.CHECK_FUND_BAR), None)
    up_note = next((p for p in passed if isinstance(p, dict)
                    and p.get("check") == _fbb.CHECK_FUND_UP_DAY), None)
    out = []
    for label, hold, note in (("Fund bar", bar_hold, bar_note),
                              ("Fund up day", up_hold, up_note)):
        if hold is not None:
            unread = hold.get("check") == _fbb.CHECK_FUND_BAR_UNREAD
            out.append({"label": label, "state": False,
                        "detail": (("No decision: " if unread else "")
                                   + str(hold.get("reason") or "held"))})
        elif note is not None:
            out.append({"label": label, "state": True, "detail": str(note.get("detail") or "")})
    return out


def analysis_gate_tiles(decision, trend_state=None) -> "list[dict]":
    """The four extra Gate-checks tiles (Market tone / Macro / News / Data
    fresh): ``{label, state, detail}`` with state True (passed), False (held)
    or None (not checked).  Empty when the entry check did not run.

    ``trend_state`` (``trend_hold.state_from``'s result; entry-holds Batch A1) adds a
    fifth "Market trend" tile when it is wired (not None); a held Buy whose add size the
    trend holds (``trend_held``) shows that tile alone. B3 (entry timing C1) appends a "Stretch"
    tile LAST (after Journal / Sold today) whenever the price-stretch check left a hold or a pass
    note on the decision, or the entry check crashed (it then reads "not checked", like every
    other tile, N5); it is absent when the check is not wired. D1 C2 appends an "Own chart" tile
    after the fund tiles on the same terms (a hold, a pass or young note, or a crash)."""
    if not isinstance(decision, dict):
        return []
    if not decision.get("entry_checked"):
        if decision.get("trend_held") is True and _th.status(trend_state) is not None:
            return [_trend_tile(decision, trend_state)]
        return []
    holds = decision.get("holds")
    holds = [] if holds is None else holds
    unchecked = decision.get("unchecked")
    unchecked = [] if unchecked is None else unchecked
    passed = decision.get("passed")
    passed = [] if passed is None else passed
    crashed = decision.get("crashed") is True
    # The pass text claims only what check_tone reads: the one-day S&P move (batch 1b C1c).
    spec = (("tone", "Market tone",
             f"S&P 500 not down {abs(MARKET_TONE_BEAR_PCT):g}% or more"),
            ("macro", "Macro", "No imminent macro event"),
            ("news", "News", "No negative news"),
            ("stale", "Data fresh", "Data is current"))
    # The Macro tile reads the G-28 hold, the unknown-sector hold and the unread hold.
    # The Market tone tile reads both the bear-day hold and the unread hold.
    _checks_for = {"macro": ("macro", "macro_unknown_sector", "macro_unread"),
                   "tone": ("tone", "tone_unread")}
    tiles = []
    for chk, label, ok in spec:
        _names = _checks_for.get(chk, (chk,))
        hold = next((h for h in holds if isinstance(h, dict) and h.get("check") in _names), None)
        if crashed:
            tiles.append({"label": label, "state": None, "detail": "not checked"})
        elif hold is not None:
            tiles.append({"label": label, "state": False,
                          "detail": str(hold.get("reason") or "held")})
        elif any(isinstance(u, dict) and u.get("check") == chk for u in unchecked):
            u = next(u for u in unchecked
                     if isinstance(u, dict) and u.get("check") == chk)
            tiles.append({"label": label, "state": None,
                          "detail": (str(u.get("why") or "not checked")
                                     if chk == "news" else "not checked")})
        else:
            detail = ok
            p = next((p for p in passed
                      if isinstance(p, dict) and p.get("check") == chk), None)
            if chk == "news" and p is not None:
                n, c = p.get("n"), p.get("compound")
                if n is not None and c is not None:
                    detail = (f"Above the negative-news bar ({n} headline"
                              f"{'s' if n != 1 else ''}, avg {c:+.2f})")
            tiles.append({"label": label, "state": True, "detail": detail})
    if _th.status(trend_state) is not None:
        tiles.append(_trend_tile(decision, trend_state, crashed=crashed))
    # R7 C11 (AnalysisGateTileJournal): the hold state already on the decision also
    # carries the journal checks, which have no chip of their own among the five above;
    # without these a held size read as if every chip had run. Last, so the trend tile
    # keeps its fifth place.
    if not crashed:
        if any(isinstance(h, dict) and h.get("check") == _jr.CHECK_UNREAD for h in holds):
            tiles.append({"label": "Journal", "state": False,
                          "detail": "couldn't be read"})
        sold = next((h for h in holds
                     if isinstance(h, dict) and h.get("check") == _jr.CHECK_SOLD_TODAY), None)
        if sold is not None:
            tiles.append({"label": "Sold today", "state": False,
                          "detail": str(sold.get("reason") or "held")})
    # B3 (entry timing C1): the price-stretch tile, LAST so every existing tile keeps its
    # index. Shown when the check ran (a stretch hold, an unread hold or a pass note) and as
    # "not checked" when the entry check crashed; absent only when it is not wired.
    st_tile = _stretch_tile(holds, passed, crashed)
    if st_tile is not None:
        tiles.append(st_tile)
    # EtfBuyBarSplit: the fund tiles, LAST (after the stretch tile). A stock gets none.
    tiles.extend(_fund_tiles(decision, holds, passed, crashed))
    # D1 C2 (G-42): the own-chart tile, appended after the fund tiles so every existing index holds.
    ch_tile = _chart_tile(holds, passed, crashed)
    if ch_tile is not None:
        tiles.append(ch_tile)
    return tiles


def analysis_hold_banner(decision, tone_state=None, home_state=None,
                         trend_state=None) -> "dict | None":
    """The banner above the Trade Plan of a held-back not-held Buy:
    ``{title, body, source}`` or None when nothing was held back.  "Same call
    as 🏠 Home" is said only when the tone really came from Home's Brief.
    ``trend_state`` words the source line of a trend / trend_unread hold; a held Buy
    whose add size the trend holds (``trend_held``) gets the same banner, titled "Not an
    add today"."""
    _trend_held = isinstance(decision, dict) and decision.get("trend_held") is True
    if (not isinstance(decision, dict)
            or (not decision.get("entry_checked") and not _trend_held)
            or decision.get("offer_size")):
        return None
    binding = decision.get("hold")
    if not isinstance(binding, dict):
        return {
            # C1a review N2: a HELD name's crashed check is an add check, not an entry check.
            "title": ("Not an add today — the add check couldn't run"
                      if decision.get("held") is True
                      else "Not an entry today — the entry check couldn't run"),
            "body": ("The verdict stands on its own numbers; no size is offered "
                     "until the check can run. Reload the page to retry."),
            "source": None,
        }
    # EtfBuyBarSplit: a fund hold carries its own words ("Not a buy: ..."); never the stock
    # banner's "The verdict stands on its own numbers" (a fund below its bar does not). A
    # policy `fund_bar` hold ANYWHERE in the holds supplies the banner, even when an earlier
    # check (stale data) is the binding one: the binding hold and every other hold then go
    # under "Also:". Otherwise a binding hold that carries its own title supplies it.
    _fh = decision.get("holds")
    _fh = [] if _fh is None else _fh

    def _has_title(h):
        return (isinstance(h, dict) and isinstance(h.get("banner_title"), str)
                and h["banner_title"].strip() != "")

    _supplier = next((h for h in _fh if _has_title(h)
                      and h.get("check") == _fbb.CHECK_FUND_BAR), None)
    if _supplier is None and _has_title(binding):
        _supplier = binding
    if _supplier is not None:
        _fo = [str(h.get("reason")) for h in _fh
               if isinstance(h, dict) and h is not _supplier and h.get("reason")]
        _fbody = str(_supplier.get("banner_body") or "").strip()
        if _fo:
            _fbody += " Also: " + "; ".join(_fo) + "."
        _fc = _supplier.get("clears_when")
        if _fc:
            _fbody += f" Clears when: {_fc}."
        return {"title": _supplier["banner_title"], "body": _fbody.strip(), "source": None}
    reason = binding.get("reason") or "held by the entry check"
    lead = "deferred: " if binding.get("check") == "tone" else "held: "
    _noun = "an add" if _trend_held else "an entry"
    _is_trend = binding.get("check") in (_th.CHECK_TREND, _th.CHECK_UNREAD)
    _tone_check = binding.get("check") in ("tone", "tone_unread")
    ts = tone_state if isinstance(tone_state, dict) else {}
    # 🏠 Home is named only when the binding hold IS the tone and the tone
    # really came from Home's Brief; no claim about what the Watchlist shows
    # for this ticker (it may not be listed there at all).
    same = ("📋 Watchlist and 🏠 Home apply the same check."
            if (binding.get("check") == "tone" and ts.get("available")
                and ts.get("source") == "home")
            else "📋 Watchlist and 🏠 Grow Today apply the same check."
            if binding.get("check") == _th.CHECK_TREND
            # A hold that carries the key says exactly that (None / "" = no same-check
            # sentence, e.g. a fund's R:R hold, which no other surface applies); a hold
            # without the key reads the default line.
            else (binding["same_check"] if "same_check" in binding
                  else "📋 Watchlist applies the same check."))
    all_holds = decision.get("holds")
    all_holds = [] if all_holds is None else all_holds
    others = [str(h.get("reason")) for h in all_holds
              if isinstance(h, dict) and h is not binding and h.get("reason")]
    # XcheckBuyHold C1 (D6): beside a price dispute (binding, or listed under "Also:") the verdict
    # does not "stand on its own numbers": the price those numbers read is the disputed one.
    _disputed = any(isinstance(h, dict) and h.get("check") == _pdh.CHECK_PRICE_DISPUTE
                    for h in all_holds)
    # A fund hold beside a non-fund binding hold (stale data, say) never reads "the verdict
    # stands on its own numbers" either: a fund under its bar has no standing verdict.
    _fund_hold_present = any(isinstance(h, dict) and h.get("check") in _fbb.NOT_A_BUY_CHECKS
                             for h in all_holds)
    # D1 C2 (G-42): the same beside an own-chart EXIT hold, binding or not: a name whose own chart
    # reads EXIT has no "own numbers" to stand on.
    _chart_hold_present = any(isinstance(h, dict) and h.get("check") == _och.CHECK_HOLD
                              for h in all_holds)
    body = ("No size is offered today." if (_disputed or _fund_hold_present or _chart_hold_present)
            else "The verdict stands on its own numbers; no size is offered today.")
    if same:
        body += " " + same
    if others:
        body += " Also: " + "; ".join(others) + "."
    clears = binding.get("clears_when")
    if clears:
        body += f" Clears when: {clears}."
    return {
        "title": f"Not {_noun} today — {lead}{reason}",
        "body": body,
        "source": (_tf.unread_detail(ts) if binding.get("check") == "tone_unread"
                   else tone_source_line(ts, home_state) if _tone_check
                   else _th.source_line(trend_state) if _is_trend else None),
    }


def analysis_notes(tone_state, macro_map, home_state=None) -> "list[str]":
    """Disclosures for the Analysis page (worded for sizes, not for the
    Watchlist's entries): the tone line on a bull / flat day (an unread market
    is a HOLD on the card, not a note; so is an unread macro calendar)."""
    notes = []
    ts = tone_state if isinstance(tone_state, dict) else {}
    line = tone_line(ts, home_state)
    if line:
        notes.append(line)
    return notes


# Analysis-only hold checks with no HELD_KIND_LABELS entry.
_ANALYSIS_SHARES_EXTRA = {
    "sold_today": "sold today",
    "fit_check_failed": "portfolio fit couldn't be checked",
    # Batch 1e C1: the entry R:R leg (`entry_rr_hold`); the bar is `RR_ENTRY_MIN`.
    "rr": f"entry R:R below the {RR_ENTRY_MIN:g}:1 bar",
    "rr_unread": "entry R:R couldn't be measured",
    "rr_failed": "entry R:R check couldn't run",
    # EtfBuyBarSplit: the fund buy bar's three checks (fund_buy_bar.NOT_A_BUY_CHECKS).
    _fbb.CHECK_FUND_BAR: "fund bar",
    _fbb.CHECK_FUND_UP_DAY: "funds buy on up days only",
    _fbb.CHECK_FUND_BAR_UNREAD: "fund check couldn't run",
}


def analysis_shares_label(decision) -> str:
    """Scorecard Shares text for a held-back not-owned Buy: "— (deferred)" when the
    binding hold is the tone, otherwise "— (on hold: <what>)" naming the hold (a
    HELD_KIND_LABELS / Analysis-only check, "portfolio fit" for any other fit_ check,
    bare "— (on hold)" for an unknown one). No readable hold on a checked, unsized
    decision = "— (on hold: entry check couldn't run)".

    The Shares column never says the bare word "held": an owned row in the same column
    reads "5 held" (AnalysisHeldWordClash, 2026-11-30)."""
    hold = decision.get("hold") if isinstance(decision, dict) else None
    if not isinstance(hold, dict):
        return "— (on hold: entry check couldn't run)"
    chk = hold.get("check")
    if chk == "tone":
        return "— (deferred)"
    if chk in HELD_KIND_LABELS:
        return f"— (on hold: {HELD_KIND_LABELS[chk]})"
    if chk in _ANALYSIS_SHARES_EXTRA:
        return f"— (on hold: {_ANALYSIS_SHARES_EXTRA[chk]})"
    if isinstance(chk, str) and chk.startswith("fit_"):
        return "— (on hold: portfolio fit)"
    return "— (on hold)"

"""
Evening Debrief — PM companion to Today's Brief.

Closes the loop on the trading day:
  1. Plan vs. Reality — for each AM Go-verdict pick, was a trade taken? And for
     each Skip / Filtered-Out pick, what did it do today? (Learning loop.)
  2. Today's Trades — buys, sells, deployed capital, realized P&L.
  3. Tomorrow's Setup — macro events tomorrow + held positions with imminent
     earnings.

Designed to consume the locked AM snapshot (preferred — the user's actual
planning baseline) or fall back to the current live Brief.

Pure logic — no Streamlit, no API calls. Caller is responsible for fetching
intraday prices and passing them in via the intraday_pct map. Keeps this module
testable and decoupled from yfinance.
"""

from datetime import date, timedelta

from stock_analyzer import earnings_date, entry_day_view, tone_freshness
from stock_analyzer.followed_signal import normalise as _followed_normalise
from stock_analyzer.constants import MEANINGFUL_INTRADAY_PCT, EARNINGS_IMMINENT_DAYS
from stock_analyzer.data import is_trading_day
from stock_analyzer.trade_day import et_day


def _opt(val):
    """None-preserving float coercion — returns None for None / NaN."""
    if val is None:
        return None
    try:
        f = float(val)
        return None if (f != f) else f
    except (TypeError, ValueError):
        return None


def _f(v, default=0.0):
    if v is None:
        return default
    try:
        x = float(v)
        return default if x != x else x
    except (TypeError, ValueError):
        return default


def _trades_today(trades_df, today: date) -> list[dict]:
    """
    Filter trades_df to entries with traded_at date == today. Returns list of
    dicts with normalized keys for downstream rendering.

    Excludes action='SPLIT' synthetic rows — those are stock-split adjustments
    inserted by the Apply-Split handler so recalculate_from_trades can replay
    the post-split holdings; they're not trades and shouldn't surface in the
    "Today's Trades" list or get counted in BUY/SELL aggregates.
    """
    if trades_df is None or trades_df.empty:
        return []
    out: list[dict] = []
    for _, row in trades_df.iterrows():
        ta = row.get("traded_at")
        if ta is None:
            continue
        # ET calendar day (UtcDateTradedAtReaders): the UTC slice dated a
        # 19:00-19:59 EST fill onto the next day's debrief.
        ta_date = et_day(ta)
        if ta_date is None:
            continue
        if ta_date != today:
            continue
        _act = str(row.get("action", "") or "").upper()
        if "SPLIT" in _act:
            continue
        out.append({
            "id":               row.get("id"),
            "ticker":           str(row.get("ticker", "")).upper(),
            "action":           str(row.get("action", "")),
            "shares":           _f(row.get("shares")),
            "price":            _f(row.get("price")),
            "cost_basis":       _f(row.get("cost_basis")),
            "realized_pnl":     _f(row.get("realized_pnl")),
            "trigger_type":     str(row.get("trigger_type", "") or ""),
            "signal_seen":      str(row.get("signal_seen", "") or ""),
            "followed_signal":  row.get("followed_signal"),
            "notes":            str(row.get("notes", "") or ""),
            "traded_at":        ta,
        })
    return out


def _plan_vs_reality(brief: dict | None, trades_today_list: list[dict],
                     intraday_pct: dict[str, float]) -> dict:
    """
    Match AM picks against today's trades + intraday performance.

    Returns:
      go_picks    — list of {ticker, am_verdict, action_taken, today_pct, outcome}
      skip_picks  — list of {ticker, momentum, composite, today_pct, would_have_worked}
      skip_movers_excluded — int: composite-skipped breakout MOVERS left out of
                    skip_picks (2026-10-14, owner decision). A mover's
                    today_pct includes the very gain that surfaced it, so
                    grading it "Missed" would bias the scorecard against the
                    composite gate. Legacy briefs without `is_mover` grade as
                    before.
      held_back_other — {display label: count} for the morning's OTHER held-out
                    Grow Today buckets (Skip, earnings-wait, macro, sector,
                    sector-unknown, couldn't-score). Not graded here; counted
                    so the card never reads as "nothing was filtered" when
                    those fired. Zero-count buckets are omitted.
      held_baseline — str | None: one sentence saying the Home build this Debrief
                    was handed held Grow Today (so there is nothing to grade);
                    None for no brief, no hold, the policy trend hold and any
                    hold it doesn't recognise. Present on every return path.
    """
    if not brief:
        return {"go_picks": [], "skip_picks": [], "skip_movers_excluded": 0,
                "held_back_other": {}, "held_baseline": None}

    held_baseline = _held_baseline(brief)
    grow      = brief.get("grow_today") or {}
    new_picks = grow.get("new_picks")    or []
    adds      = grow.get("add_positions") or []
    skipped   = grow.get("composite_skipped") or []

    today_buy_tickers = {
        t["ticker"] for t in trades_today_list
        if "BUY" in t.get("action", "").upper()
    }

    # Go-verdict picks: union of new_picks (high/moderate conviction) + adds.
    # The retired scanner "buy_candidates" list is never graded as a Go pick
    # (Grow Today owns every buy). Dedupe by ticker. `_first_seen_at`
    # is plumbed through from the source dict so the Evening Debrief Go-pick
    # cards can render the same "⏱ First surfaced" chip the Today's Brief cards
    # show. App.py attaches it from the recommendations table at brief-build
    # time before this function is called.
    go_set: dict[str, dict] = {}
    for p in new_picks:
        tk = str(p.get("ticker", ""))
        if not tk:
            continue
        go_set.setdefault(tk, {
            "ticker":          tk,
            "sector":          p.get("sector", ""),
            "momentum":        _opt(p.get("score")),
            "composite":       p.get("composite_score"),
            "source":          "new_pick",
            "thesis":          p.get("thesis", ""),
            "_first_seen_at":  p.get("_first_seen_at"),
        })
    for p in adds:
        tk = str(p.get("ticker", ""))
        if not tk:
            continue
        go_set.setdefault(tk, {
            "ticker":          tk,
            "sector":          p.get("sector", ""),
            "momentum":        _opt(p.get("score")),
            "composite":       _opt(p.get("score")),
            "source":          "add_winner",
            "thesis":          p.get("thesis", ""),
            "_first_seen_at":  p.get("_first_seen_at"),
        })

    go_picks: list[dict] = []
    for tk, info in go_set.items():
        action_taken   = tk in today_buy_tickers
        today_pct_val  = intraday_pct.get(tk)
        if action_taken:
            outcome = "✅ Acted — see today's trades for entry/PnL"
        elif today_pct_val is None:
            outcome = "— No action taken (intraday data unavailable)"
        elif today_pct_val >= MEANINGFUL_INTRADAY_PCT:
            outcome = f"💸 Missed — would have gained {today_pct_val:+.2f}% today"
        elif today_pct_val <= -MEANINGFUL_INTRADAY_PCT:
            outcome = f"🛡 Dodged — would have lost {today_pct_val:+.2f}% today"
        else:
            outcome = f"⚖ Flat — {today_pct_val:+.2f}% today; no meaningful move"
        go_picks.append({**info, "action_taken": action_taken,
                         "today_pct": today_pct_val, "outcome": outcome})

    skip_picks: list[dict] = []
    skip_movers_excluded = 0
    for s in skipped:
        tk = str(s.get("ticker", ""))
        if not tk:
            continue
        if s.get("is_mover") is True:
            skip_movers_excluded += 1
            continue
        today_pct_val = intraday_pct.get(tk)
        if today_pct_val is None:
            outcome = "— Intraday data unavailable"
            verdict = "unknown"
        elif today_pct_val >= MEANINGFUL_INTRADAY_PCT:
            # Same icon/phrase as go_picks' analogous "Missed" case above — both
            # describe the identical underlying concept (a positive move on a
            # name not acted on), confirmed by this branch's own verdict="missed"
            # below (2026-08-04 UX audit QW12).
            outcome = f"💸 Missed — would have gained {today_pct_val:+.2f}% today (composite still says wait)"
            verdict = "missed"
        elif today_pct_val <= -MEANINGFUL_INTRADAY_PCT:
            outcome = f"🛡 Dodged — {today_pct_val:+.2f}% today (skip was right)"
            verdict = "validated"
        else:
            outcome = f"⚖ Flat — {today_pct_val:+.2f}% today"
            verdict = "flat"
        skip_picks.append({
            "ticker":           tk,
            "sector":           s.get("sector", ""),
            "momentum":         _opt(s.get("momentum_score")),
            "composite":        _opt(s.get("composite_score")),
            "composite_label":  s.get("composite_label", "Hold"),
            "today_pct":        today_pct_val,
            "outcome":          outcome,
            "verdict":          verdict,
        })

    # Sort: acted Go picks first, then highest-magnitude movers
    go_picks.sort(key=lambda x: (
        0 if x["action_taken"] else 1,
        -abs(x.get("today_pct") or 0),
    ))
    skip_picks.sort(key=lambda x: -abs(x.get("today_pct") or 0))

    held_back_other: dict[str, int] = {}
    for _key, _label in _HELD_BACK_OTHER:
        _items = grow.get(_key)
        if isinstance(_items, list) and _items:
            held_back_other[_label] = len(_items)

    return {"go_picks": go_picks, "skip_picks": skip_picks,
            "skip_movers_excluded": skip_movers_excluded,
            "held_back_other": held_back_other,
            "held_baseline": held_baseline}


# How each time-phase hold names the Home build the Debrief was handed.
_HELD_BASELINE_PHASE = {
    tone_freshness.PHASE_PRE_OPEN:     "before the open",
    tone_freshness.PHASE_AFTER_CLOSE:  "after the close",
    tone_freshness.PHASE_CLOSED_DAY:   "while the market was closed",
    tone_freshness.PHASE_EARLIER_DAY:  "an earlier day",
}
_HELD_BASELINE_UNREAD = frozenset({"macro_unread", "trades_unread", "tone_unread",
                                   "trend_unread"})
_HELD_BASELINE_TAIL = "so today's picks can't be graded from it."


def _held_baseline(brief) -> str | None:
    """Why the Debrief has no Go / Skip picks to grade when the Home build it was handed
    held Grow Today (``grow_today["entry_hold"]``): one sentence, or None.

    The kind comes from `entry_day_view.hold_kind` (the one classifier). The policy
    S&P 500 trend hold (``trend``) and a hold it doesn't recognise return None: a bear
    day isn't an entry hold and keeps today's wording. A time-phase hold names the
    build's phase; an unread-input hold names its own short reason. Never raises."""
    try:
        grow = brief.get("grow_today") if isinstance(brief, dict) else None
        hold = grow.get("entry_hold") if isinstance(grow, dict) else None
        kind = entry_day_view.hold_kind(hold)
        if kind in _HELD_BASELINE_PHASE:
            return (f"Your latest Home build is from {_HELD_BASELINE_PHASE[kind]}, "
                    "so Grow Today was held and today's picks can't be graded from it.")
        if kind in _HELD_BASELINE_UNREAD:
            # A hold that carries a time phase names the phase (the build's age is what
            # matters), even when an unread input also holds it.
            phase = hold.get("phase")
            if isinstance(phase, str) and phase in _HELD_BASELINE_PHASE:
                return (f"Your latest Home build is from {_HELD_BASELINE_PHASE[phase]}, "
                        "so Grow Today was held and today's picks can't be graded from it.")
            reason = hold.get("reason")
            reason = reason.strip().rstrip(".").strip() if isinstance(reason, str) else ""
            held = (f"Grow Today was held in your latest Home build ({reason}), "
                    if reason else "Grow Today was held in your latest Home build, ")
            return held + _HELD_BASELINE_TAIL
        return None
    except Exception:
        return None


# Grow Today buckets the skip scorecard does NOT grade (it reads only
# composite_skipped), in the order the Brief renders them.
_HELD_BACK_OTHER = (
    ("news_skipped",          "❌ signal-check skip"),
    ("earnings_waiting",      "⏳ waiting on earnings"),
    ("macro_blocked_picks",   "macro event"),
    ("sector_blocked_picks",  "sector cap"),
    ("sector_unknown_picks",  "sector unknown"),
    ("composite_unavailable", "couldn't be scored"),
    # Beta-gate C2: G-06 holds on Grow Today (a hold, never silently dropped).
    ("beta_blocked_picks",    "portfolio beta"),
    ("beta_unknown_picks",    "beta couldn't be checked"),
    # Buy-check C5 (chunk A): a holding in the pick's sector couldn't be priced.
    ("fit_unpriced_picks",    "sector weight incomplete"),
    # Buy-check C3b: the pick's next earnings date couldn't be confirmed.
    ("earnings_unknown_picks", "earnings date unconfirmed"),
)


def _today_summary(trades_today_list: list[dict]) -> dict:
    """Aggregate stats for today's trades."""
    n_buy   = sum(1 for t in trades_today_list if "BUY"  in t["action"].upper())
    n_sell  = sum(1 for t in trades_today_list if "SELL" in t["action"].upper())
    deployed = sum(
        t["shares"] * t["price"]
        for t in trades_today_list
        if "BUY" in t["action"].upper()
    )
    # Realized P&L is only meaningful on SELL rows. BUYs SHOULD have
    # realized_pnl = None / 0, but defensively filter — a stray non-zero on
    # a BUY (e.g. legacy row, manual DB edit) would otherwise inflate the
    # daily total without warning.
    realized = sum(
        t["realized_pnl"]
        for t in trades_today_list
        if "SELL" in t["action"].upper()
    )
    # The journal stores "yes" / "no" / "discretionary" text; normalise reads that and a
    # real bool the same way (a SELL marked "yes" counts as app-followed, owner 2026-12-09).
    followed = [t for t in trades_today_list
                if _followed_normalise(t.get("followed_signal")) is True]
    deviated = [t for t in trades_today_list
                if _followed_normalise(t.get("followed_signal")) is False]
    return {
        "n_trades":      len(trades_today_list),
        "n_buys":        n_buy,
        "n_sells":       n_sell,
        "deployed":      round(deployed, 2),
        "realized_pnl":  round(realized, 2),
        "n_followed":    len(followed),
        "n_deviated":    len(deviated),
    }


def _next_trading_day(d: date) -> date:
    """
    Return the next U.S. equity-market trading day after `d`, from the repo's NYSE
    calendar (`data.is_trading_day`): skips weekends AND full-day holidays, so
    "Tomorrow's Setup" never names a closed day (Wed 2026-11-25 -> Fri 11-27;
    Thu 2026-12-24 -> Mon 12-28). Early-close days are still trading days.
    """
    nxt = d + timedelta(days=1)
    while not is_trading_day(nxt):
        nxt += timedelta(days=1)
    return nxt


MACRO_UNREAD_NOTE = "Macro calendar couldn't be read"


def _tomorrow_setup(macro_events: list | None, held_data: dict | None,
                    today: date) -> dict:
    """
    Compose tomorrow's playbook: macro events on the next trading day +
    held names with earnings inside the next 1–7 days, plus (`earnings_unconfirmed`)
    held names whose next earnings date couldn't be confirmed.

    Uses next-trading-day rather than literal calendar tomorrow so the
    Friday-PM debrief surfaces Monday's macro events rather than an
    empty Saturday list.
    """
    tomorrow = _next_trading_day(today)
    macro_tomorrow: list[dict] = []
    for ev in (macro_events or []):
        ev_date = ev.get("date")
        if not ev_date:
            continue
        try:
            ev_d = ev_date if isinstance(ev_date, date) else date.fromisoformat(str(ev_date)[:10])
        except Exception:
            continue
        if ev_d == tomorrow:
            macro_tomorrow.append({
                "event":    str(ev.get("event", "")),
                "impact":   str(ev.get("impact", "")),
                "time":     str(ev.get("time", "")),
                "category": str(ev.get("category", "")),
                "playbook": str(ev.get("playbook_note", "") or ""),
            })

    earnings_imminent: list[dict] = []
    # Buy-check C3c (b): a held name whose next earnings date couldn't be confirmed
    # (a failed read: `earnings` is None for it; or a resolved date that has passed
    # since the data loaded) is listed, never silently dropped.
    earnings_unconfirmed: list[dict] = []
    for tk, data in (held_data or {}).items():
        er = earnings_date.raw_resolved(data)
        _disp = earnings_date.display(er, today) if er is not None else None
        if _disp is not None and _disp["urgency"] == "unconfirmed":
            _why = _disp["note"]
            if _why:
                _why = _why[0].upper() + _why[1:]
            earnings_unconfirmed.append({
                "ticker": str(tk).upper(),
                "line":   f"{str(tk).upper()} · date unconfirmed",
                "note":   (f"{_why}. " if _why else "")
                          + "Check the company's investor-relations page.",
            })
            continue
        ed = (data or {}).get("earnings")
        if not ed:
            continue
        try:
            ed_d = ed if isinstance(ed, date) else date.fromisoformat(str(ed)[:10])
        except Exception:
            continue
        days = (ed_d - today).days
        if 1 <= days <= EARNINGS_IMMINENT_DAYS:
            earnings_imminent.append({
                "ticker": str(tk).upper(),
                "date":   ed_d.isoformat(),
                "days":   days,
            })
    earnings_imminent.sort(key=lambda x: x["days"])
    earnings_unconfirmed.sort(key=lambda x: x["ticker"])

    # None = the macro calendar couldn't be read (a failed read); [] = read, no events.
    # Without this note an unread calendar rendered as an empty list: "no events".
    macro_unread = macro_events is None
    return {
        "macro_tomorrow":    macro_tomorrow,
        "macro_unread":      macro_unread,
        "macro_note":        MACRO_UNREAD_NOTE if macro_unread else None,
        "earnings_imminent": earnings_imminent,
        "earnings_unconfirmed": earnings_unconfirmed,
        "tomorrow_date":     tomorrow.isoformat(),
    }


def build_evening_debrief(
    brief:          dict | None,
    trades_df,
    port_df,
    held_data:      dict | None,
    macro_events:   list | None,
    today:          date,
    intraday_pct:   dict[str, float] | None = None,
    am_baseline_source: str = "live",
    am_baseline_at = None,
) -> dict:
    """
    Synthesize the day's loop. Returns:
      am_baseline_source : 'locked' | 'live' | 'none'
      am_baseline_at     : datetime | None — when the AM read was captured
      plan_vs_reality    : {go_picks, skip_picks}
      today_trades       : list of normalized trade dicts
      today_summary      : aggregate stats
      tomorrow_setup     : {macro_tomorrow, macro_unread, macro_note,
                            earnings_imminent, earnings_unconfirmed, tomorrow_date}
                           (macro_events=None -> macro_unread True and macro_note
                           "Macro calendar couldn't be read"; [] -> no note)
    """
    trades_today_list = _trades_today(trades_df, today)
    intraday_pct      = intraday_pct or {}
    return {
        "am_baseline_source": am_baseline_source,
        "am_baseline_at":     am_baseline_at,
        "plan_vs_reality":    _plan_vs_reality(brief, trades_today_list, intraday_pct),
        "today_trades":       trades_today_list,
        "today_summary":      _today_summary(trades_today_list),
        "tomorrow_setup":     _tomorrow_setup(macro_events, held_data, today),
    }

"""The weekly debrief's standing sell decisions and Patterns verdict, in the APP's words
(batch 1b C2a, docs/plans/batch-1b-golden-rule-legs.md; owner decision 2026-12-26).

Before this module the AI wrote section 4 ("One thing to watch") and the verdict of the
Patterns section: a forward-looking observation with no decision behind it. From
`SECTIONS_VERSION` 1 on:

* section 4 is "Standing sell decisions": for every name held at the week's last session
  `L`, what the sell rules say for the next session `N`, built from stored data only (the
  cron's protective sightings, the saved held stops, the owner's manual stops, the journal,
  the daily closes). A check that could not run says "No decision", never silence and never
  an all-clear.
* Patterns opens with Track Record's own verdict (`track_record_edge.judgment_vs_app` over
  `trade_review`'s "All time" buy buckets), then keeps only the AI's number-bearing,
  hedge-free lines.

What the lines relay (no new decider, no threshold, nothing imported from the constants
module): a stop breached at the last close is a sale at the next open
(`stop_breach_timing.breach_cause`, the same call and the same 0.1% rounding as the Brief);
an EXIT tier is a full exit and a TRIM tier a sized, netted trim, both decided by
🏠 Act Today on the next session, so this debrief states the deferral and never a size; a
WATCH tier alone sells nothing.

Tier source: the `exit_tier_sightings` rows written by the premarket and scan lanes only
(`CRON_SOURCES`). The app writes a row only when its tier map changes, so its latest row can
hide a re-raised tier. A name counts as checked on `L` only when a cron row's
`price_session` is `L`.

Pure apart from `load_inputs` (the reads). Every public function never raises; a failure
gives the safe "No decision" result.
"""
from __future__ import annotations

import math
import numbers
import re
from datetime import date, datetime, timedelta

import pandas as pd

from stock_analyzer import (
    capital_vs_margin,
    data,
    held_stop_wiring,
    session_labels,
    session_phase,
    stop_breach_timing,
    track_record_edge,
    trade_review,
)
from stock_analyzer.market_time import ET, now_et

SECTIONS_VERSION = 1
HEADING_STANDING = "Standing sell decisions"
HEADING_OLD_WATCH = "One thing to watch"
HEADING_PATTERNS = "Patterns this week"
OLD_SUFFIX = " (old wording)"
CRON_SOURCES = ("cron_premarket", "cron_scan")

NOT_SUPPLIED_LINE = "No decision — this debrief was generated without the protective check."
FALLBACK_LINE = "No decision — the standing sell decisions couldn't be built."
NO_HOLDINGS_LINE = "No held name at the week's close: no standing sell decision."
SIGHTINGS_UNREAD_LINE = "No tier decision — the protective signals couldn't be read."

_TIERS = ("WATCH", "TRIM", "EXIT")


# ── small parsers ────────────────────────────────────────────────────────────

def _tk(v) -> str:
    return str(v if v is not None else "").strip().upper()


def _num(v) -> "float | None":
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _date(v) -> "date | None":
    """A date from a date, datetime, Timestamp or ISO string; None when unreadable."""
    try:
        if v is None or pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    try:
        if isinstance(v, datetime):
            return v.date()
        if isinstance(v, date):
            return v
        return date.fromisoformat(str(v)[:10])
    except Exception:   # noqa: BLE001
        return None


def _utc_ts(v) -> "pd.Timestamp | None":
    """A UTC Timestamp from an ISO string / datetime, else None (NaT, junk, None)."""
    try:
        if v is None:
            return None
        ts = pd.to_datetime(v, utc=True, errors="coerce", format="ISO8601")
        return None if pd.isna(ts) else ts
    except Exception:   # noqa: BLE001
        return None


def _et_date(v) -> "date | None":
    ts = _utc_ts(v)
    return None if ts is None else ts.tz_convert(ET).date()


def _bool_or_none(v) -> "bool | None":
    if isinstance(v, bool):
        return v
    try:
        import numpy as np
        if isinstance(v, np.bool_):
            return bool(v)
    except Exception:   # noqa: BLE001
        pass
    return None


def _upper_keys(d) -> "dict | None":
    if d is None:
        return None
    if not isinstance(d, dict):
        raise TypeError("expected a dict")
    return {_tk(k): v for k, v in d.items() if _tk(k)}


# ── the reads ────────────────────────────────────────────────────────────────

def track_verdict(trades_df, closes, spy_df, today=None) -> "dict | None":
    """Track Record's judgment-vs-app counts, the same as the 🪞 Track Record page's "All
    time" view: `trade_review.build_trade_review(..., lookback_days=0)` -> the app-followed
    and deviated BUY buckets -> `track_record_edge.judgment_vs_app`. `{"state", "a", "n",
    "b", "m"}` (a / n = app-followed wins / judged, b / m = deviated), or None on any
    exception or a missing bucket. Never raises."""
    try:
        if trades_df is None:
            return None
        review = trade_review.build_trade_review(
            trades_df, closes or {}, spy_df, today, lookback_days=0)
        m = review["metrics"]
        afb, dvb = m.get("app_followed_buys"), m.get("deviated_buys")
        if not isinstance(afb, dict) or not isinstance(dvb, dict):
            return None
        a, n = afb.get("n_wins"), afb.get("n_judged")
        b, mm = dvb.get("n_wins"), dvb.get("n_judged")
        cmp = track_record_edge.judgment_vs_app(a, n, b, mm)
        return {"state": cmp["state"], "a": a, "n": n, "b": b, "m": mm}
    except Exception:   # noqa: BLE001
        return None


def _through(trades_df, last_day):
    """`trades_df` cut to rows whose ET `traded_at` date is on or before `last_day`, so a
    debrief generated after the week counts the same trades the Sunday run did. An
    unreadable frame or date is passed through unchanged (track_verdict then decides)."""
    try:
        if trades_df is None or getattr(trades_df, "empty", True) or last_day is None:
            return trades_df
        keep = [(_et_date(v) is not None and _et_date(v) <= last_day)
                for v in trades_df["traded_at"]]
        return trades_df[keep]
    except Exception:   # noqa: BLE001
        return trades_df


def load_inputs(db, trades_df, daily_snapshots_df, week_start, week_ending) -> dict:
    """Everything `decide` reads, each part None when its read failed (never an empty
    container standing in for a failed read). Never raises.

    `L` = the week's last session, `N` = the first trading day after it. `holdings` =
    `{TICKER: shares}` at the close of `L` (the journal replayed by ET date, so a sale dated
    `L` and logged later counts); `closes` = `{TICKER: close}` from the daily snapshots dated
    `L`; `sightings` = the week's `exit_tier_sightings`; `carry` / `manual` = the saved held
    stops and the owner's manual stops; `track` = `track_verdict`; `trades` = `trades_df`
    (the split / buy-on-`L` stop checks read it)."""
    out = {"sightings": None, "carry": None, "manual": None, "holdings": None,
           "closes": None, "book": None, "track": None, "generated_at": None, "trades": trades_df, "L": None, "N": None,
           "week_start": week_start, "week_ending": week_ending}
    try:
        L = data.previous_trading_day(week_ending + timedelta(days=1))
        N = L + timedelta(days=1)
        while not data.is_trading_day(N):
            N += timedelta(days=1)
        out["L"], out["N"] = L, N
        # the clock the decisions are read at: after N's close they are history (C2b review)
        out["generated_at"] = now_et()
    except Exception:   # noqa: BLE001
        return out
    try:
        if trades_df is not None:
            if not getattr(trades_df, "empty", True) and "traded_at" not in trades_df.columns:
                raise ValueError("trades frame has no traded_at")
            _hb = capital_vs_margin.holdings_by_date(trades_df, L, L)
            if L not in _hb and not getattr(trades_df, "empty", True):
                # a non-empty journal the replay couldn't date (every traded_at unparseable)
                raise ValueError("journal replay produced no day for L")
            held = _hb.get(L, {})
            out["holdings"] = {_tk(k): float(v) for k, v in held.items() if _tk(k)}
    except Exception:   # noqa: BLE001
        out["holdings"] = None
    try:
        if daily_snapshots_df is not None:
            if getattr(daily_snapshots_df, "empty", False):
                out["closes"] = {}
                out["book"] = set()
            elif {"snapshot_date", "ticker", "close_price"} <= set(daily_snapshots_df.columns):
                closes: dict = {}
                book: set = set()
                for row in daily_snapshots_df.to_dict("records"):
                    t = _tk(row.get("ticker"))
                    if not t or _date(row.get("snapshot_date")) != L:
                        continue
                    book.add(t)       # EOD writes L's book from the holdings table
                    c = _num(row.get("close_price"))
                    if c is not None and c > 0:
                        closes[t] = c
                out["closes"] = closes
                out["book"] = book
    except Exception:   # noqa: BLE001
        out["closes"] = None
    try:
        out["sightings"] = db.load_exit_tier_sightings_or_none(week_start, week_ending)
    except Exception:   # noqa: BLE001
        out["sightings"] = None
    try:
        if out["holdings"] is not None:
            _book = out.get("book")      # None = L's book unread: the journal names only
            out["carry"] = db.load_held_stop_carry_or_none(
                sorted(set(out["holdings"]) | (set() if _book is None else set(_book))))
    except Exception:   # noqa: BLE001
        out["carry"] = None
    try:
        out["manual"] = db.load_manual_stops_or_none()
    except Exception:   # noqa: BLE001
        out["manual"] = None
    try:
        spy_df = None
        try:
            spy_df = data.fetch_spy(trade_review.spy_period_for(0))
        except Exception:   # noqa: BLE001 - what the Track Record page does with no SPY
            spy_df = None
        # unread closes = open buys unpriced = counts that differ from Track Record: no verdict
        out["track"] = (track_verdict(_through(trades_df, week_ending), out["closes"],
                                      spy_df, today=L)
                        if out["closes"] is not None else None)
    except Exception:   # noqa: BLE001
        out["track"] = None
    return out


# ── the decision ─────────────────────────────────────────────────────────────

def _cron_rows(sightings) -> "dict | None":
    """`{TICKER: [row, ...]}` of the cron-written sightings, each row parsed; None when the
    read failed. Rows with no readable ticker are dropped."""
    if sightings is None:
        return None
    if not isinstance(sightings, pd.DataFrame):
        raise TypeError("sightings is not a frame")
    out: dict = {}
    floor = pd.Timestamp("1900-01-01", tz="UTC")
    for r in sightings.to_dict("records"):
        src = str(r.get("source") or "").strip()
        t = _tk(r.get("ticker"))
        if src not in CRON_SOURCES or not t:
            continue
        tier = str(r.get("tier") or "").strip().upper()
        ps = _date(r.get("price_session"))
        out.setdefault(t, []).append({
            "seen": _utc_ts(r.get("seen_at")) or floor,
            "source": src,
            "tier": tier if tier in _TIERS else None,
            "tier_raw": r.get("tier"),
            "assessed": _bool_or_none(r.get("assessed")) is True,
            "risk_off": _bool_or_none(r.get("risk_off")),
            "day": ps if ps is not None else _date(r.get("session_date")),
            "price_session": ps,
        })
    return out


def _latest(rows: list) -> dict:
    """The latest sighting: max by (seen_at, source, str(tier)), a deterministic tie-break."""
    return max(rows, key=lambda x: (x["seen"], x["source"], str(x["tier_raw"])))


def _trade_flags(trades, week_start, L) -> "tuple[set, set]":
    """(tickers with a SPLIT row dated in [week_start, L], tickers with a BUY dated L), by
    ET date. An unreadable frame gives two empty sets."""
    splits: set = set()
    buys_l: set = set()
    if trades is None or getattr(trades, "empty", True) or "traded_at" not in trades.columns:
        return splits, buys_l
    ws = _date(week_start)
    for r in trades.to_dict("records"):
        d = _et_date(r.get("traded_at"))
        t = _tk(r.get("ticker"))
        act = str(r.get("action") or "").upper()
        if d is None or not t:
            continue
        if "SPLIT" in act and ws is not None and ws <= d <= L:
            splits.add(t)
        if "BUY" in act and d == L:
            buys_l.add(t)
    return splits, buys_l


def _stop_state(T, carry, manual, closes, splits, buys_l, L, N) -> dict:
    """`{"state": "breached" | "above" | "unverifiable", "x": stop at L's close | None}`."""
    unver = {"state": "unverifiable", "x": None}
    try:
        if carry is None or manual is None or closes is None:
            return unver
        row = carry.get(T)
        if not isinstance(row, dict):
            return unver
        _asof = _date(row.get("as_of"))
        if _asof is not None and _asof > L:
            # the nightly carry row was rewritten after L: readable, but no longer L's stop
            return {"state": "recalculated", "x": None}
        if _asof != L:
            return unver
        close = _num(closes.get(T))
        if close is None or close <= 0 or T in splits or T in buys_l:
            return unver
        auto = _num(row.get("stop"))
        mrow = manual.get(T)
        stop, is_manual = held_stop_wiring.analysis_manual_override(auto, mrow)
        stop_at_close = stop
        set_at = None
        if is_manual:
            set_at = mrow.get("set_at") if isinstance(mrow, dict) else None
            ts = _utc_ts(set_at)
            if ts is None:
                return unver
            if ts >= session_phase.session_close(L):
                stop_at_close = auto          # set after that close: the auto stop stood
        if stop_at_close is None or stop_at_close <= 0:
            return unver
        res = stop_breach_timing.breach_cause(
            stop=stop, last_close=close, last_session=L, expected_session=L,
            stop_type="Manual" if is_manual else "Auto", auto_stop=auto,
            manual_set_at=set_at if is_manual else None, stop_since=None, today=N,
            stop_basis=None, carried=None)
        cause = res.get("cause")
        if cause == stop_breach_timing.CLOSE:
            return {"state": "breached", "x": stop_at_close}
        if cause == stop_breach_timing.INTRADAY:
            return {"state": "above", "x": stop_at_close}
        return unver
    except Exception:   # noqa: BLE001 - a stop that can't be read is "couldn't be read"
        return unver


def _usd(x) -> str:
    return f"${x:,.2f}"


def _decide(inputs) -> dict:
    if inputs is None:
        return {"kind": "not_supplied", "lines": [NOT_SUPPLIED_LINE]}
    if not isinstance(inputs, dict):
        raise TypeError("inputs is not a dict")
    L, N = _date(inputs.get("L")), _date(inputs.get("N"))
    if L is None or N is None:
        raise ValueError("no L / N")
    dl, ct = session_labels.day_label, session_labels.clock_text
    Ls, Ns = dl(L), dl(N)
    gen = inputs.get("generated_at")
    if isinstance(gen, datetime) and gen.tzinfo is not None \
            and gen >= session_phase.session_close(N):
        # generated after the session these decisions were for (a later 💡 Generate Now or
        # a forced retry): the stops have been rewritten since, so state none
        return {"kind": "after_next_session",
                "lines": [f"No standing sell decision in this debrief: it was generated on "
                          f"{dl(gen.astimezone(ET).date())}, after {Ns}'s close, the session "
                          "these decisions were for; 🏠 Act Today states today's sell "
                          "decisions."]}

    holdings_raw = inputs.get("holdings")
    if holdings_raw is None:
        return {"kind": "holdings_unread",
                "lines": [f"No decision — the holdings at {Ls} couldn't be read."]}
    # held = the journal replay at L PLUS L's EOD book (written from the holdings table 🏠 Act
    # Today reads): a position the journal can't explain (old BUYs, a deleted SELL, a manual
    # holdings edit) is still held, never "sold", and keeps its stop / tier check
    book = inputs.get("book")
    held = sorted({_tk(k) for k in holdings_raw if _tk(k)}
                  | ({_tk(k) for k in book if _tk(k)} if book is not None else set()))
    rows = _cron_rows(inputs.get("sightings"))          # None = the read failed

    def _sold_line():
        if rows is None:
            return []
        sold = sorted(t for t in rows if t not in set(held))
        return [f"Sold this week, no standing decision: {', '.join(sold)}."] if sold else []

    if not held:
        return {"kind": "no_holdings", "lines": [NO_HOLDINGS_LINE]}

    carry, manual = _upper_keys(inputs.get("carry")), _upper_keys(inputs.get("manual"))
    closes = _upper_keys(inputs.get("closes"))
    splits, buys_l = _trade_flags(inputs.get("trades"), inputs.get("week_start"), L)
    stops = {t: _stop_state(t, carry, manual, closes, splits, buys_l, L, N) for t in held}

    # the latest cron check per held name, and whether any held name was checked on L's prices
    latest = {t: _latest(rows[t]) for t in held if rows is not None and rows.get(t)}
    l_rows = [x for t in held if rows is not None for x in rows.get(t, ())
              if x["price_session"] == L]
    lead = None
    stamp = None
    if l_rows:
        seen_et = max(x["seen"] for x in l_rows).tz_convert(ET)
        stamp = f"{dl(seen_et.date())} {ct(seen_et)} ET"
        lead = f"As of the week's last recorded protective check ({stamp}):"
    global_line = None
    if rows is None:
        global_line = SIGHTINGS_UNREAD_LINE
    elif not l_rows:
        global_line = (f"No tier decision — no protective check was recorded on {Ls}'s "
                       "prices, the week's last session.")

    breach: list = []
    exit_: list = []
    trim: list = []
    riskoff: list = []
    watch: list = []
    unknown: list = []
    nostop: list = []
    clear: set = set()
    recalc: list = []

    def _no_stop(t, st):
        (recalc if st["state"] == "recalculated" else nostop).append(t)

    for t in held:
        st = stops[t]
        ok_stop = st["state"] == "above"
        why = (f"its held stop has been recalculated since {Ls}"
               if st["state"] == "recalculated" else f"its held stop for {Ls} couldn't be read")
        if st["state"] == "breached":
            breach.append(f"{t}: sell all on {Ns} — it closed at or below its held stop "
                          f"({_usd(st['x'])}) on {Ls}.")
            continue
        if global_line is not None:              # no tier read to speak of: the stop line only
            if not ok_stop:
                _no_stop(t, st)
            continue
        stop_sentence = (f" It exits if it closes below its held stop ({_usd(st['x'])} on {Ls})."
                         if ok_stop else
                         f" No stop decision: {why}.")
        x = latest.get(t)
        if x is None:
            unknown.append(f"No decision on {t} — no protective check was recorded for it "
                           "this week.")
            if not ok_stop:
                _no_stop(t, st)
            continue
        if x["price_session"] != L:
            unknown.append(f"No decision on {t} — its last protective check was on "
                           f"{dl(x['day'])}'s prices." if x["day"] is not None else
                           f"No decision on {t} — its last protective check was before "
                           f"{Ls}.")
            if not ok_stop:
                _no_stop(t, st)
            continue
        if not x["assessed"]:
            unknown.append(f"No decision on {t} — the protective check couldn't read it at "
                           "the last check.")
            if not ok_stop:
                _no_stop(t, st)
            continue
        tier, ro = x["tier"], x["risk_off"]
        if tier == "EXIT":
            exit_.append(f"{t}: sell all on {Ns} if 🏠 Act Today still shows its EXIT tier "
                         "that morning; it was open at the week's last check.")
        elif tier == "TRIM":
            trim.append(f"No trim decision on {t} in this debrief: its TRIM tier was open at "
                        f"the week's last check, and 🏠 Act Today on {Ns} decides the size "
                        "from that morning's prices, counting what you've sold since its "
                        "peak." + stop_sentence)
        elif ro is True:
            riskoff.append(f"No trim decision on {t} in this debrief: a de-risk trim was open "
                           f"at the week's last check, and 🏠 Act Today on {Ns} decides it "
                           "from that morning's prices." + stop_sentence)
        elif ro is None:
            riskoff.append(f"No trim decision on {t} in this debrief: the de-risk check "
                           f"couldn't run at the week's last check, so 🏠 Act Today on {Ns} "
                           "decides it from that morning's prices." + stop_sentence)
        elif tier == "WATCH":
            watch.append(f"{t}: no sell from its WATCH tier; it exits if it closes below its "
                         f"held stop ({_usd(st['x'])} on {Ls})." if ok_stop else
                         f"No decision on {t}: {why}.")
        elif ok_stop:
            clear.add(t)
        else:
            _no_stop(t, st)

    lines: list = []
    if lead:
        lines.append(lead)
    lines += breach + exit_ + trim + riskoff + watch + unknown
    if global_line:
        lines.append(global_line)
    if nostop:
        _poss = "its held stop" if len(nostop) == 1 else "their held stops"
        lines.append(f"No stop decision on {', '.join(sorted(nostop))}: {_poss} "
                     f"for {Ls} couldn't be read.")
    if recalc:
        _poss = "its held stop" if len(recalc) == 1 else "their held stops"
        lines.append(f"No stop decision on {', '.join(sorted(recalc))}: {_poss} "
                     f"{'has' if len(recalc) == 1 else 'have'} been recalculated since {Ls}.")
    lines += _sold_line()
    if global_line is None and len(clear) == len(held):
        lines.append("No held name carries a sell from its tier or its stop: no WATCH, TRIM "
                     f"or EXIT tier was open at the week's last check ({stamp}), and each "
                     f"closed above its held stop on {Ls}.")
    return {"kind": "ok", "lines": lines, "L": L, "N": N}


def decide(inputs) -> dict:
    """`{"kind", "lines"}`: the standing sell decision lines (no bullets) for the names held
    at the week's last session, from `load_inputs`' dict. `inputs` None = the debrief was
    generated without the protective check (kind `not_supplied`). Any error gives the safe
    "No decision" line. Never raises."""
    try:
        return _decide(inputs)
    except Exception:   # noqa: BLE001
        return {"kind": "error", "lines": [FALLBACK_LINE]}


# ── section texts ────────────────────────────────────────────────────────────

def watch_text(standing) -> str:
    """Section 4's text: every decision line as "• line", one per line. Malformed or empty
    input gives the fallback line. Never raises."""
    try:
        if isinstance(standing, dict):
            ls = standing.get("lines")
            if ls is None and standing.get("kind") == "not_supplied":
                ls = [NOT_SUPPLIED_LINE]
            if isinstance(ls, (list, tuple)) and ls:
                return "\n".join("• " + str(x) for x in ls)
    except Exception:   # noqa: BLE001
        pass
    return "• " + FALLBACK_LINE


def _counts(track) -> "tuple | None":
    vals = tuple(track.get(k) for k in ("a", "n", "b", "m"))
    if all(isinstance(v, numbers.Integral) and not isinstance(v, bool) for v in vals):
        return tuple(int(v) for v in vals)
    return None


def _verdict_line(track) -> str:
    unread = "No process decision this week — the track record couldn't be read."
    if not isinstance(track, dict):
        return unread
    state = track.get("state")
    if state == "none":
        return "No process decision this week — no judged buys to compare."
    c = _counts(track)
    if c is None or state not in ("app_better", "judgment_better", "unproven", "similar"):
        return unread
    a, n, b, m = c
    if state == "app_better":
        return (f"Process: follow the app's entry call on your next buy — app-followed buys "
                f"won {a}/{n}, your own {b}/{m}.")
    if state == "judgment_better":
        return (f"No process change: your own entry calls are winning more often "
                f"({b}/{m} vs {a}/{n}).")
    return (f"No process change: app-followed and your own buys don't differ by more than "
            f"chance ({a}/{n} vs {b}/{m}).")


_HEDGE = re.compile(
    r"\b(?:suggests?|you lean|consider|worth(?! of)|may want|might|could|may|should|tends?|"
    r"seems?|appears?|likely|perhaps|watch|monitor|keep an eye|be mindful|be careful|"
    r"going forward|next week)\b", re.IGNORECASE)
_NET_WORTH = re.compile(r"\bnet worth\b", re.IGNORECASE)
# a list marker counts only when whitespace follows it, so a leading minus sign ("-8pp",
# "-4.1%") stays on the number (review 2026-12-26)
_BULLET = re.compile(r"^\s*(?:[•\-\*]\s+)+")
_BOLD = re.compile(r"\*\*")     # markdown bold markers the model writes


def patterns_text(llm_text, track) -> str:
    """The Patterns section: Track Record's verdict line first, then the AI's lines that
    carry a number and no interpretation (any line with a hedge word is dropped; "net worth"
    is not a hedge). The verdict alone when no AI line is kept. Never raises."""
    verdict = _verdict_line(track if isinstance(track, dict) else None)
    try:
        kept = []
        for ln in str(llm_text if llm_text is not None else "").split("\n"):
            body = _BULLET.sub("", _BOLD.sub("", ln)).strip()
            if not body or not re.search(r"\d", body):
                continue
            if _HEDGE.search(_NET_WORTH.sub(" ", body)):
                continue
            kept.append("• " + body)
        return "\n".join([verdict] + kept)
    except Exception:   # noqa: BLE001
        return verdict


def _is_current(version) -> bool:
    if isinstance(version, bool):
        return False
    if isinstance(version, numbers.Integral):
        return int(version) == SECTIONS_VERSION
    if isinstance(version, float):
        # a nullable INTEGER column read into pandas is a float column (1.0)
        return math.isfinite(version) and version == SECTIONS_VERSION
    return False


def section_heading(kind, version) -> str:
    """The heading for section 4 (`kind` "watch") or Patterns ("patterns"): the current
    wording when `version` is `SECTIONS_VERSION`, else the old heading plus `OLD_SUFFIX`
    (a row the AI wrote). None, NaN, 0, a string or any other value reads as old. Never
    raises."""
    try:
        current = _is_current(version)
        if kind == "watch":
            return HEADING_STANDING if current else HEADING_OLD_WATCH + OLD_SUFFIX
        if kind == "patterns":
            return HEADING_PATTERNS if current else HEADING_PATTERNS + OLD_SUFFIX
    except Exception:   # noqa: BLE001
        pass
    return str(kind)

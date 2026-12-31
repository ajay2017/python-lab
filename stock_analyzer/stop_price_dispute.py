"""Gate module: a held stop whose two price sources disagree around it during the session
(XcheckStraddleStop, S2b; owner Q4' 2026-12-29).

WHY
---
The price cross-check (`providers.orchestrator.crosscheck_batch`) compares the primary source
(Finnhub) with an independent validator (Yahoo) on a PRIOR-CLOSE leg and a LIVE leg.  Until now a
held name whose two sources disagreed around its stop still got a stop call made on ONE of them
(the primary live price for the build and the view, the Yahoo history for the close), and 🏠 Home's
banner said the stop "stands as shown".  A stop sale on a data fault, a sale the stop rule owes
that was never built, or a real breach demoted to Resolved on a disputed price, are all money
errors.  This module decides, per held name, whether such a dispute exists and what Act Today
does with it.

THE DECISION
------------
A held name gets a dispute RECORD only when all of the following hold:

  (a) the cross-check read is a dict with a `rows` dict and an aware `measured_at`;
  (b) the build clock and the measurement stamp both read the OPEN phase of the SAME session
      (`session_phase`);
  (c) the name has a cross-check row and `price_dispute_hold.ticker_input(...)` calls it
      DISPUTED (the house rule, reused);
  (d) the row has a finite Stop above zero;
  (e) `stop_breach_timing.row_breach_cause` reads a cause for the row at the clock.

Precedence, first match wins:

  PRIOR CLOSE  `prev_ok` is False, the validator is Yahoo (the source of the held-stop history),
               the primary's prior close and the row's "Stop Last Close" are readable, "Stop Last
               Session" is the previous trading day, and judging the history close and the
               primary's prior close through `breach_cause` gives one CLOSE and one INTRADAY:
               a WATCH card.  No stop decision on that close; today's close decides; adds pause.
  LIVE, CLOSE  `live_ok` is False, the history cause is CLOSE, and the two measured live prices
               fall in different ZONES with one in zone 2 (above the band): a SELL card.  The
               sale stands on the close and is never demoted.
  LIVE, INTRADAY  `live_ok` is False, the history cause is INTRADAY, and the two live prices fall
               in different zones with one in zone 0 (at or below the stop): a WATCH card.  It
               sells nothing today; if the close is below the stop, sell at the dated next open;
               adds pause.
  anything else  live zones equal; CLOSE with zones {0, 1} (both active: today's card anyway);
               INTRADAY with zones {1, 2} (both say no breach); cause UNKNOWN; a validator that is
               not Yahoo for the prior leg; a misaligned session; unreadable values: no record,
               today's behaviour.

ZONES use the stop rule's own rounded gap `g = act_today_precedence.gap_to_stop_pct(px, stop)`:
zone 0 when `g <= 0`; zone 1 when `util.stop_recovery_state(g, margin) == "active"` (0 < g <=
`STOP_RECOVERY_MARGIN_PCT`); zone 2 otherwise ("recovered").  `straddles` is True exactly when the
zones differ.

FACTS THIS RESTS ON
-------------------
* The stop rule's close is the row's "Stop Last Close" / "Stop Last Session": the last completed
  session of the Yahoo-only, split-adjusted, dividend-unadjusted history
  (`data.fetch_unadjusted_history`).  In session that session is `previous_trading_day(today)`,
  the session Finnhub's `pc` and the validator's `prev_close` describe (the Yahoo provider blanks
  `prev_close` unless the last bar is today's and the bar before it the prior session).  So in
  session the prior-close leg compares exactly the stop rule's own close (Yahoo) with Finnhub's.
* Grow Today's `price_disputed_at_build` reader covers only the names Grow Today asks about, so a
  held-name read comes from the SAME stamped held-batch measurement the Home banner reads.

NO DISPUTE (today's behaviour)
------------------------------
A cross-check that failed or could not run (None), a paused check, no holdings, no row for the
name, `validator_bar_stale` (the live leg is skipped), pre-open, after the close, a weekend or
holiday, and a measurement stamped in another phase.  A closed market is never a dispute: after
the close today's close decides (S2a) and the prior-close leg would describe yesterday's close; on
a weekend or holiday the prior-close leg describes the session before the one the stop judges;
before the open the validator's bar is stale so it has no prior-close leg.  A check that could not
run is deliberately NOT a dispute: failing every stop closed on a validator outage would be worse.

RESIDUALS (named, not handled; bug-register rows StopDisputeOtherVoices, EmailStopDisputeParity,
AfterCloseDisputeUnjudged, UnknownCauseDisputeUnjudged, DisputeWatchPrefillWording,
DisputeGraceRepeats)
* Other screens read the breach on the primary live price alone.
* The 09:45 email judges the stop on the history close with no cross-check.
* After the close, on a weekend or holiday, a disagreement on the close that decides is the
  quiet path.
* A live straddle on a name whose last-close cause is UNKNOWN keeps today's behaviour.
* The journal-sell prefill words a dispute watch as an intraday dip.
* A fault that lasts: from the second consecutive disputed close the close the stop rule checks
  decides (`stop_dispute_repeat`, owner A' 2026-12-30); a first disputed close is still a watch.

Pure: no streamlit, no I/O, no clock of its own (the build clock is passed in).  No function here
raises.  Plain text only (no `$`, no `**`, no HTML).  Records hold JSON-safe values only.
"""
from __future__ import annotations

import math
from datetime import date, datetime

from stock_analyzer import price_dispute_hold as _pdh
from stock_analyzer import session_labels, session_phase, stop_breach_timing
from stock_analyzer.act_today_precedence import gap_to_stop_pct
from stock_analyzer.constants import STOP_RECOVERY_MARGIN_PCT
from stock_analyzer.data import previous_trading_day
from stock_analyzer.market_time import ET
from stock_analyzer.text_fmt import share_word
from stock_analyzer.util import stop_recovery_state

RECORD_KEY = "stop_dispute"          # the Act item key (and stop_watch sub-key) carrying the record
REPEAT_KEY = "repeat"                # the day-2 sub-record stop_dispute_repeat.annotate adds (DisputeGraceRepeats)
VIEW_STATE = "disputed"              # act_today_view `_breach_state` for a disputed card
LIVE, PRIOR_CLOSE = "live", "prior_close"
CARD_SELL, CARD_WATCH = "sell", "watch"
HISTORY_SOURCE = "yahoo_finance"     # the source of the held-stop history (data.fetch_unadjusted_history)
WATCH_ACTION = "WATCH THE CLOSE — Price Sources Disagree"
# The trigger line of a dispute watch: the house "today's close decides it" is not used, because
# a repeat dispute on today's close defers again (the Opus adversarial pass, 2026-12-30).
WATCH_TRIGGER = ("Not the exit signal yet: today's close decides it, unless the two sources "
                 "disagree on it across the stop.")
_PRIMARY_FALLBACK = "the primary source"
_VALIDATOR_FALLBACK = "the second source"


# ── small parsers ────────────────────────────────────────────────────────────
def _num(v) -> "float | None":
    """A finite, non-bool float above 0, else None."""
    try:
        if isinstance(v, bool):
            return None
        x = float(v)
        return x if math.isfinite(x) and x > 0 else None
    except Exception:
        return None


def _day(v) -> "date | None":
    """A date from a datetime, a date or an ISO string; None otherwise."""
    try:
        if isinstance(v, datetime):
            return v.date()
        if isinstance(v, date):
            return v
        if isinstance(v, str):
            return date.fromisoformat(v.strip()[:10])
    except Exception:
        pass
    return None


def _tick(v) -> str:
    """A ticker: stripped, upper-cased, markup characters removed; "" when unusable."""
    try:
        if not isinstance(v, str):
            return ""
        t = v.strip().upper()
        for ch in "$<>*":
            t = t.replace(ch, "")
        t = t.strip()
        return "" if t in ("", "NAN", "NONE") else t
    except Exception:
        return ""


def _zone(price, stop, margin) -> "int | None":
    """0 at or below the stop (the rule's rounded gap <= 0), 1 inside the recovery band, 2 above
    it; None when either input is unreadable."""
    try:
        p, s = _num(price), _num(stop)
        if p is None or s is None:
            return None
        g = gap_to_stop_pct(p, s)
        if g is None:
            return None
        if g <= 0:
            return 0
        return 1 if stop_recovery_state(g, margin) == "active" else 2
    except Exception:
        return None


def straddles(stop, primary, validator, margin_pct=None) -> bool:
    """True when the two prices sit in different zones of the stop (at or below it, inside the
    recovery band, above the band).  False when either zone is unreadable.  Never raises."""
    try:
        m = STOP_RECOVERY_MARGIN_PCT if margin_pct is None else margin_pct
        zp, zv = _zone(primary, stop, m), _zone(validator, stop, m)
        return zp is not None and zv is not None and zp != zv
    except Exception:
        return False


def _label(fn, key, fallback) -> str:
    """The display label of a provider key through `fn`; the key itself without `fn`; the
    fallback for an unusable key or any error."""
    try:
        if isinstance(key, str) and key.strip():
            return str(fn(key)) if callable(fn) else key
    except Exception:
        pass
    return fallback


# ── the record ───────────────────────────────────────────────────────────────
def _one(T, row, rec, *, now_et, today, prev_session, next_session, measured_iso, margin,
         label) -> "dict | None":
    """One held name's dispute record, or None (the table in the module docstring)."""
    try:
        stop = _num(row.get("Stop"))
        hist = stop_breach_timing.row_breach_cause(row, now_et)
        if stop is None or not isinstance(hist, dict):
            return None
        base = {"ticker": T, "stop": round(stop, 2),
                "primary_label": _label(label, rec.get("primary_source"), _PRIMARY_FALLBACK),
                "validator_label": _label(label, rec.get("validator"), _VALIDATOR_FALLBACK),
                "today": today.isoformat(), "next_session": next_session.isoformat(),
                "measured_at": measured_iso}
        if rec.get("prev_ok") is False and rec.get("validator") == HISTORY_SOURCE:
            ppc, hc = _num(rec.get("primary_pc")), _num(row.get("Stop Last Close"))
            if ppc is not None and hc is not None and _day(row.get("Stop Last Session")) == prev_session:
                alt = stop_breach_timing.row_breach_cause(row, now_et, last_close=ppc)
                if (isinstance(alt, dict) and {hist.get("cause"), alt.get("cause")}
                        == {stop_breach_timing.CLOSE, stop_breach_timing.INTRADAY}):
                    return {**base, "kind": PRIOR_CLOSE, "card": CARD_WATCH,
                            "primary_value": round(ppc, 2), "validator_value": round(hc, 2),
                            "close_session": prev_session.isoformat()}
        if rec.get("live_ok") is False:
            pp, vp = _num(rec.get("primary_price")), _num(rec.get("other_price"))
            zp, zv = _zone(pp, stop, margin), _zone(vp, stop, margin)
            if zp is None or zv is None or zp == zv:
                return None
            zs = {zp, zv}
            if hist.get("cause") == stop_breach_timing.CLOSE and 2 in zs:
                cs = _day(hist.get("close_session"))
                if cs is None:
                    return None
                return {**base, "kind": LIVE, "card": CARD_SELL, "primary_value": round(pp, 2),
                        "validator_value": round(vp, 2), "close_session": cs.isoformat()}
            if hist.get("cause") == stop_breach_timing.INTRADAY and 0 in zs:
                return {**base, "kind": LIVE, "card": CARD_WATCH, "primary_value": round(pp, 2),
                        "validator_value": round(vp, 2),
                        "close_session": prev_session.isoformat()}
        return None
    except Exception:
        return None


def disputed_stops(xcheck, port_df, *, now_et, margin_pct=None, label=None) -> "dict | None":
    """``{TICKER: record}`` for the held names whose two price sources disagree around their stop.

    `xcheck` is the app wrapper's stamped read ``{"rows": {T: row}, "measured_at": aware ET}``;
    None / not a dict / a `rows` that is not a dict reads as None ("the check couldn't run": the
    caller keeps today's behaviour, and the memo term says so).  An empty dict is "checked, no
    dispute" (also every clock outside the session, see the module docstring).  `label` maps a
    provider key to its display name.  Never raises (None on any exception)."""
    try:
        if not isinstance(xcheck, dict) or not isinstance(xcheck.get("rows"), dict):
            return None
        rows = xcheck["rows"]
        measured_at = xcheck.get("measured_at")
        ph_now = session_phase.phase(now_et)
        ph_m = session_phase.phase(measured_at)
        if (ph_now["phase"] != session_phase.OPEN or ph_m["phase"] != session_phase.OPEN
                or ph_now["session"] != ph_m["session"] or ph_now.get("next_session") is None):
            return {}
        if (port_df is None or getattr(port_df, "empty", True)
                or "Ticker" not in port_df.columns or "Stop" not in port_df.columns):
            return {}
        margin = STOP_RECOVERY_MARGIN_PCT if margin_pct is None else margin_pct
        today = now_et.astimezone(ET).date()
        prev_session = previous_trading_day(today)
        measured_iso = measured_at.astimezone(ET).isoformat()
        out: dict = {}
        for _, row in port_df.iterrows():
            T = _tick(row["Ticker"])
            if not T or T in out:
                continue
            rec = rows.get(T)
            if rec is None:
                rec = rows.get(row["Ticker"])
            if not isinstance(rec, dict):
                continue
            if _pdh.ticker_input(T, xcheck, paused=False)["state"] != _pdh.DISPUTED:
                continue
            r = _one(T, row, rec, now_et=now_et, today=today, prev_session=prev_session,
                     next_session=ph_now["next_session"], measured_iso=measured_iso,
                     margin=margin, label=label)
            if r is not None:
                out[T] = r
        return out
    except Exception:
        return None


def memo_term(disputes) -> "tuple | None":
    """The memo-signature term: None when `disputes` is not a dict, else the sorted
    ``(ticker, kind, card)`` triples (a day-2 record adds ``(prior, outcome, recorded)``, so a
    recorded flip rebuilds the Brief).  Prices are left out on purpose: a price drift inside the
    same dispute never rebuilds the Brief.  Never raises."""
    try:
        if not isinstance(disputes, dict):
            return None
        from stock_analyzer import stop_dispute_repeat as _sdr
        return tuple(sorted((str(t), r.get("kind"), r.get("card")) + _sdr.memo_extra(r)
                            for t, r in disputes.items() if isinstance(r, dict)))
    except Exception:
        return None


def disputed_tickers(items) -> frozenset:
    """Upper-cased tickers of the Act items that carry a dispute record, directly or on a folded
    `stop_watch`.  Never raises."""
    out: set = set()
    try:
        for it in items or ():
            if not isinstance(it, dict):
                continue
            sw = it.get("stop_watch")
            if (isinstance(it.get(RECORD_KEY), dict)
                    or (isinstance(sw, dict) and isinstance(sw.get(RECORD_KEY), dict))):
                tk = str(it.get("ticker") or "").strip().upper()
                if tk:
                    out.add(tk)
    except Exception:
        pass
    return frozenset(out)


# ── text ─────────────────────────────────────────────────────────────────────
def _valid(record) -> bool:
    try:
        return (isinstance(record, dict)
                and isinstance(record.get("ticker"), str) and bool(record["ticker"].strip())
                and record.get("kind") in (LIVE, PRIOR_CLOSE)
                and record.get("card") in (CARD_SELL, CARD_WATCH)
                and all(_num(record.get(k)) is not None
                        for k in ("stop", "primary_value", "validator_value"))
                and all(isinstance(record.get(k), str) and record[k].strip()
                        for k in ("primary_label", "validator_label"))
                and all(_day(record.get(k)) is not None
                        for k in ("today", "next_session", "close_session")))
    except Exception:
        return False


is_valid = _valid                     # public alias: stop_dispute_repeat checks a base record with it


def _pieces(record, shares_text="") -> dict:
    """The text pieces of a VALID record (the caller checks `_valid`)."""
    r = record
    s = str(shares_text).strip()
    return {
        "T": r["ticker"].strip(),
        "S": f"{float(r['stop']):.2f}",
        "PAIR": (f"{r['primary_label']} {float(r['primary_value']):.2f} vs "
                 f"{r['validator_label']} {float(r['validator_value']):.2f}"),
        "CLOSE": stop_breach_timing.close_label(_day(r["close_session"]), _day(r["today"])),
        "OPEN": f"the {session_labels.day_label(_day(r['next_session']))} open",
        "N": f"{s} {share_word(s)}",
    }


def card_parts(row, record, shares_text, now_et) -> "dict | None":
    """``{"action", "directive", "why", "trigger", "breach_timing"}`` for the Act Today card a
    dispute record builds, or None (the caller falls back to today's build): an invalid record,
    a sell record whose timing is not SELL_NOW at `now_et`, a watch record whose timing is not a
    watch (a prior-close dispute on a CLOSE history is re-worded as a watch), or no next
    session.  Never raises."""
    try:
        if not _valid(record):
            return None
        if isinstance(record.get(REPEAT_KEY), dict):
            # DisputeGraceRepeats: one entry point, so no caller can bypass the day-2 rule
            from stock_analyzer import stop_dispute_repeat as _sdr
            return _sdr.card_parts(row, record, shares_text, now_et)
        t = stop_breach_timing.decide_for_row(row, now_et)
        p = _pieces(record, shares_text)
        if record["card"] == CARD_SELL:
            if t.get("when") != stop_breach_timing.SELL_NOW:
                return None
            why = (f"The two price sources disagree on {p['T']}'s price around its stop "
                   f"({p['PAIR']}; stop {p['S']}): this sale stands on {p['CLOSE']}, which was "
                   f"at or below the stop.")
            return {"action": stop_breach_timing.action(t),
                    "directive": stop_breach_timing.directive(t, shares_text),
                    "why": why, "trigger": stop_breach_timing.trigger(t),
                    "breach_timing": t}
        if t.get("when") == stop_breach_timing.SELL_NOW and record["kind"] == PRIOR_CLOSE:
            t = {**t, "when": stop_breach_timing.WATCH_CLOSE,
                 "reason": "the two price sources disagree on the last close"}
        elif t.get("when") != stop_breach_timing.WATCH_CLOSE:
            return None
        if t.get("next_session") is None:
            return None
        if record["kind"] == PRIOR_CLOSE:
            what = p["CLOSE"]
            directive = (f"No stop decision on {what} (sources disagree: {p['PAIR']}, stop "
                         f"{p['S']}); if {p['T']} closes below {p['S']} today, sell all "
                         f"{p['N']} at {p['OPEN']}, unless the two sources disagree on today's "
                         f"close too, one at or below {p['S']} and one above.")
            why = (f"The stop rule sells on a completed close at or below the stop; one source "
                   f"has {p['CLOSE']} at or below it and the other above it, so the stop waits "
                   f"for today's close, and adds to {p['T']} stay paused while the sources "
                   f"disagree.")
        else:
            directive = (f"No stop decision on today's price (sources disagree: {p['PAIR']}, "
                         f"stop {p['S']}); if {p['T']} closes below {p['S']} today, sell all "
                         f"{p['N']} at {p['OPEN']}, unless the two sources disagree on today's "
                         f"close, one at or below {p['S']} and one above.")
            why = (f"The stop rule sells on a completed close at or below the stop; the two "
                   f"sources put today's price on either side of it, so the stop waits for "
                   f"today's close, and adds to {p['T']} stay paused while the sources "
                   f"disagree.")
        return {"action": WATCH_ACTION, "directive": directive, "why": why,
                "trigger": WATCH_TRIGGER, "breach_timing": t}
    except Exception:
        return None


def rider_text(record) -> str:
    """The sentence a dispute watch carries when it folds onto a same-name sell card; "" for an
    invalid record or a sell record (no fold: the stop card owns).  Contains "only if"."""
    try:
        if not _valid(record):
            return ""
        if isinstance(record.get(REPEAT_KEY), dict):
            from stock_analyzer import stop_dispute_repeat as _sdr
            return _sdr.rider_text(record)
        if record["card"] != CARD_WATCH:
            return ""
        p = _pieces(record)
        tail = (f"for any shares you keep, sell at {p['OPEN']} only if {p['T']} closes below "
                f"{p['S']} today and the two sources do not split on that close, one at or "
                f"below {p['S']} and one above.")
        if record["kind"] == PRIOR_CLOSE:
            return (f"Stop: no stop decision on {p['CLOSE']} (sources disagree: {p['PAIR']}, "
                    f"stop {p['S']}); {tail}")
        return (f"Stop: no stop decision on today's price (sources disagree: {p['PAIR']}, "
                f"stop {p['S']}); {tail}")
    except Exception:
        return ""


def banner_line(record) -> "str | None":
    """The 🏠 Home banner sentence that states Act Today's stop call for a disputed name, or
    None for an invalid record."""
    try:
        if not _valid(record):
            return None
        if isinstance(record.get(REPEAT_KEY), dict):
            from stock_analyzer import stop_dispute_repeat as _sdr
            return _sdr.banner_line(record)
        p = _pieces(record)
        if record["card"] == CARD_SELL:
            return (f"{p['T']}'s stop sale stands on {p['CLOSE']} while the two sources "
                    f"disagree on its price (🔴 Act Today).")
        if record["kind"] == PRIOR_CLOSE:
            return (f"No stop decision on {p['T']} for {p['CLOSE']} while the two sources "
                    f"disagree on it: the stop waits for today's close (🔴 Act Today).")
        return (f"No stop decision on {p['T']}'s price today while the two sources disagree: "
                f"if it closes below {p['S']} today, the stop sells at {p['OPEN']}, unless the "
                f"two sources disagree on that close across the stop (🔴 Act Today).")
    except Exception:
        return None


def banner_lines(disputes) -> dict:
    """``{TICKER: banner sentence}`` for the records that have one; {} for None / not a dict."""
    try:
        if not isinstance(disputes, dict):
            return {}
        out = {}
        for t, r in disputes.items():
            line = banner_line(r)
            if line:
                out[t] = line
        return out
    except Exception:
        return {}

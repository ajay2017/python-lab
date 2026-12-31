"""Gate module: the second consecutive disputed close is decided on the close the stop rule checks
(DisputeGraceRepeats, S2b day 2; owner A' 2026-12-30, amended by the owner's ESDP O2 answer).

WHY
---
S2b (`stop_price_dispute`) turns a held name whose two price sources disagree on its LAST CLOSE
(Finnhub's prior close and the Yahoo history close the stop rule checks put it on either side of
the stop) into a watch-the-close card.  A data fault that lasts would then give a fresh watch every
session and never a decision.  The owner's rule: from the SECOND consecutive disputed close, the
close the stop rule checks decides, because a source fault that lasts two sessions running is not a
market event.

THE RULE
--------
Today's session is D2; the prior-close leg compares the close of D1 = the previous trading day.
A name with a prior-close straddle record today is FOUND when the table `stop_dispute_closes` holds
a row the app wrote in the session before (close_session = D0 = the trading day before D1,
seen_session = D1, kind prior_close, a counted writer).

  FOUND   the close the stop rule checks (Yahoo "Stop Last Close" for D1) decides.  The name is
          judged as if the sources agreed on D1's close (D-1): at or below the stop is a sale
          built and cleared like an undisputed close breach (the STOP_RECOVERY_MARGIN_PCT band) and
          no stop sale above it; a live price in dispute too uses S2b's live rule (a never-demoted
          sale, or a live watch).
  ABSENT  (read OK, no row) today's S2b watch.  Never a sale without a record.
  UNREAD  (the read failed) today's S2b watch plus one sentence saying the record couldn't be read.

D-2: the day-1 card's "unless" clause changes only when the app has CONFIRMED today's record is
written: this browser session's confirmed-written key set UNION today's rows read back from the
table.  Otherwise the S2b clause stays, because it is still the true one.

Only prior-close records count on both ends.  A live-only straddle is never recorded.

Pure: no streamlit, no I/O, no clock of its own (the build clock is passed in).  No function here
raises.  Plain text only (no `$`, no `**`, no HTML).  Records hold JSON-safe values only.
`stop_price_dispute` imports this module lazily (inside its dispatch), so there is no import cycle.
"""
from __future__ import annotations

import math

import pandas as pd

from stock_analyzer import session_phase, stop_breach_timing
from stock_analyzer import stop_price_dispute as _spd
from stock_analyzer.constants import STOP_RECOVERY_MARGIN_PCT
from stock_analyzer.data import previous_trading_day
from stock_analyzer.market_time import ET

FOUND, ABSENT, UNREAD = "found", "absent", "unread"
OUT_SELL, OUT_NO_SALE = "sell", "no_sale"
SESSION_KEY = "_stop_dispute_recorded"    # a write-side dedupe set (not a coordination cache)
KIND = _spd.PRIOR_CLOSE

REC_TRIGGER = ("Not the exit signal yet: today's close decides it; if the two sources "
               "disagree on it, the close the stop rule checks decides.")


# ── small helpers ────────────────────────────────────────────────────────────
def _clean(v):
    try:
        if v is None or pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def _fin(v) -> "float | None":
    """A finite, non-bool float (may be <= 0), else None."""
    try:
        if isinstance(v, bool) or v is None:
            return None
        x = float(v)
        return x if math.isfinite(x) else None
    except Exception:
        return None


def _today(now_et):
    return now_et.astimezone(ET).date()


def _accepted(disputes, now_et) -> dict:
    """``{T: record}`` for the prior-close records of TODAY whose close_session is the previous
    trading day: the records `write_rows` records and the day-2 lookups ask about.  {} on any
    error or a non-dict."""
    out: dict = {}
    try:
        if not isinstance(disputes, dict):
            return out
        today = _today(now_et)
        d1 = previous_trading_day(today)
        for t, r in disputes.items():
            if (_spd.is_valid(r) and r.get("kind") == KIND
                    and _spd._day(r.get("today")) == today
                    and _spd._day(r.get("close_session")) == d1):
                out[t] = r
    except Exception:
        return {}
    return out


def _stop_then(row, close_d) -> "float | None":
    """The stop that stood at the close of `close_d` (the words only; the decision reads
    `row_breach_cause`).  Mirrors breach_cause step 3: a Manual stop set at or after that session's
    close gives the Auto Stop; any other case gives the row's Stop.  None when unreadable or <= 0."""
    try:
        def g(k):
            try:
                return _clean(row.get(k))
            except Exception:
                return None
        if str(g("Stop Type")) == "Manual":
            set_at = pd.to_datetime(g("Manual Stop Set At"), utc=True, format="ISO8601",
                                    errors="coerce")
            if pd.isna(set_at):
                return None
            if set_at >= session_phase.session_close(close_d):
                return _spd._num(g("Auto Stop"))
        return _spd._num(g("Stop"))
    except Exception:
        return None


# ── the write side ───────────────────────────────────────────────────────────
def write_rows(disputes, *, now_et) -> list:
    """One table row per accepted prior-close record (today's, with the previous trading day as
    its close_session), from S2b's RAW output.  [] for None, a non-dict or any error."""
    try:
        rows = []
        for t, r in _accepted(disputes, now_et).items():
            rows.append({
                "ticker": str(r["ticker"]).strip().upper(),
                "close_session": r["close_session"], "seen_session": r["today"],
                "kind": KIND, "stop": r["stop"],
                "primary_close": r["primary_value"], "history_close": r["validator_value"],
                "primary_label": r["primary_label"], "validator_label": r["validator_label"],
                "measured_at": r.get("measured_at"),
            })
        return rows
    except Exception:
        return []


def row_key(row) -> str:
    """``"T|YYYY-MM-DD"``: the per (ticker, close session) write-dedupe key."""
    return f"{row['ticker']}|{row['close_session']}"


def done_keys(v) -> frozenset:
    """The confirmed-written keys from a session value: a set / frozenset of str, else empty."""
    try:
        if isinstance(v, (set, frozenset)) and all(isinstance(k, str) for k in v):
            return frozenset(v)
    except Exception:
        pass
    return frozenset()


def pending_rows(rows, done) -> list:
    """The rows whose key is not yet confirmed written."""
    try:
        d = done_keys(done)
        return [r for r in rows if row_key(r) not in d]
    except Exception:
        return []


def keys_of(rows) -> frozenset:
    try:
        return frozenset(row_key(r) for r in rows)
    except Exception:
        return frozenset()


def save_ok(res, n_sent) -> bool:
    """True only when the write ran clean for EVERY row sent: a dict, `attempted` above zero and
    equal to `n_sent` (a row dropped by coercion or the trading-day guards must not join the done
    set), `saved` equal to `attempted`, and no error (or the compat note).  Never raises."""
    try:
        if not isinstance(res, dict) or isinstance(n_sent, bool) or not isinstance(n_sent, int):
            return False
        att = res.get("attempted", 0)
        err = res.get("error")
        return (isinstance(att, int) and att > 0 and att == n_sent
                and res.get("saved", 0) == att
                and (err is None or (isinstance(err, str) and err.startswith("compat:"))))
    except Exception:
        return False


def lookup_args(disputes, *, now_et) -> "tuple | None":
    """``(tickers_sorted, D0_iso, D1_iso)`` for the FOUND read: rows with close_session = D0 and
    seen_session = D1, the session before.  Never asks for today's seen date, so a row written
    today can never make FOUND.  None when there are no accepted records or on any error."""
    try:
        acc = _accepted(disputes, now_et)
        if not acc:
            return None
        d1 = previous_trading_day(_today(now_et))
        return (tuple(sorted(str(r["ticker"]).strip().upper() for r in acc.values())),
                previous_trading_day(d1).isoformat(), d1.isoformat())
    except Exception:
        return None


def today_args(disputes, *, now_et) -> "tuple | None":
    """``(tickers_sorted, D1_iso, today_iso)`` for the SEPARATE read of today's own rows (the
    day-1 card's `recorded` flag).  None when there are no accepted records or on any error."""
    try:
        acc = _accepted(disputes, now_et)
        if not acc:
            return None
        today = _today(now_et)
        return (tuple(sorted(str(r["ticker"]).strip().upper() for r in acc.values())),
                previous_trading_day(today).isoformat(), today.isoformat())
    except Exception:
        return None


def recorded_tickers(rows, done, today_prior=None) -> frozenset:
    """Tickers whose record of today is confirmed written: the rows whose key is in this browser
    session's confirmed set UNION the tickers today's own table rows name (`today_prior`, from the
    shared reader).  A failed read (None) leaves the session set alone."""
    try:
        d = done_keys(done)
        out = {str(r["ticker"]).strip().upper() for r in (rows or []) if row_key(r) in d}
        if isinstance(today_prior, (set, frozenset)):
            out |= {t for t in today_prior if isinstance(t, str)}
        return frozenset(out)
    except Exception:
        return frozenset()


# ── the decision ─────────────────────────────────────────────────────────────
def _in_band(row, now_et) -> bool:
    """Section 1's own build test for a close breach: the live gap at or below zero, or inside the
    recovery margin with the last close broken (`margin_close_breach`)."""
    gap = _fin(row.get("Gap to Stop (%)"))
    if gap is None:
        return False
    return gap <= 0 or stop_breach_timing.margin_close_breach(gap, row, now_et)


def annotate(disputes, prior, xcheck, port_df, *, now_et, recorded, label=None) -> "dict | None":
    """`disputes` with the day-2 sub-record (`stop_price_dispute.REPEAT_KEY`) on every accepted
    prior-close record.  `prior` is a frozenset of the tickers the table holds a row for in the
    session before (FOUND for members, ABSENT otherwise) or None (UNREAD).  `recorded` is the
    frozenset of tickers whose record of today is confirmed written (None reads as empty).  A
    FOUND name is re-classified with its prior leg settled, so a live straddle still gets S2b's
    live rule.  A non-dict `disputes` is returned as is; any exception returns it unchanged (today's
    S2b behaviour, no sale)."""
    if not isinstance(disputes, dict):
        return disputes
    try:
        acc = _accepted(disputes, now_et)
        if not acc:
            return disputes
        rec_set = recorded if isinstance(recorded, (set, frozenset)) else frozenset()
        rows_by_t: dict = {}
        for _, row in port_df.iterrows():
            tk = _spd._tick(row["Ticker"])
            if tk and tk not in rows_by_t:
                rows_by_t[tk] = row
        out = dict(disputes)
        for T, r in acc.items():
            row = rows_by_t.get(T)
            if row is None:
                continue
            close_d = _spd._day(r["close_session"])
            hist = stop_breach_timing.row_breach_cause(row, now_et)
            cause = hist.get("cause") if isinstance(hist, dict) else None
            if cause not in (stop_breach_timing.CLOSE, stop_breach_timing.INTRADAY):
                continue
            stop_then = _stop_then(row, close_d)
            if stop_then is None:
                continue
            if isinstance(prior, (set, frozenset)):
                state = FOUND if T in prior else ABSENT
            else:
                state = UNREAD
            rep = {"prior": state, "recorded": T in rec_set, "outcome": None,
                   "decided_close": close_d.isoformat(),
                   "prev_close": previous_trading_day(close_d).isoformat(),
                   "close_pair": [r["primary_value"], r["validator_value"]],
                   "stop_then": round(stop_then, 2), "demotable": False,
                   "in_band": _in_band(row, now_et)}
            if state != FOUND:
                out[T] = {**r, _spd.REPEAT_KEY: rep}
                continue
            rep["outcome"] = OUT_SELL if cause == stop_breach_timing.CLOSE else OUT_NO_SALE
            rows = xcheck["rows"] if isinstance(xcheck, dict) else None
            if not isinstance(rows, dict):
                continue
            key = T if T in rows else row["Ticker"]
            xr = rows.get(key)
            if not isinstance(xr, dict):
                continue
            xc2 = {"rows": {**rows, key: {**xr, "prev_ok": True}},
                   "measured_at": xcheck.get("measured_at")}
            live = _spd.disputed_stops(xc2, port_df, now_et=now_et, label=label)
            if not isinstance(live, dict):
                continue
            lt = live.get(T)
            if isinstance(lt, dict) and lt.get("kind") == _spd.LIVE:
                want = (_spd.CARD_SELL if cause == stop_breach_timing.CLOSE
                        else _spd.CARD_WATCH)
                if lt.get("card") != want:
                    continue
                out[T] = {**lt, _spd.REPEAT_KEY: rep}
            else:
                out[T] = {**r, _spd.REPEAT_KEY: {**rep,
                                                 "demotable": cause == stop_breach_timing.CLOSE}}
        return out
    except Exception:
        return disputes


# ── text ─────────────────────────────────────────────────────────────────────
def _split(record):
    """``(rep, base)`` for a day-2 record, or None for anything else / an invalid base."""
    rep = record.get(_spd.REPEAT_KEY) if isinstance(record, dict) else None
    if not isinstance(rep, dict):
        return None
    base = {k: v for k, v in record.items() if k != _spd.REPEAT_KEY}
    if not _spd.is_valid(base):
        return None
    return rep, base


def _bits(rep, base) -> dict:
    """The text pieces only a day-2 FOUND text needs (raises on a malformed `rep`)."""
    today = _spd._day(base["today"])
    cp = rep["close_pair"]
    stop_s = f"{float(base['stop']):.2f}"
    then_s = f"{float(rep['stop_then']):.2f}"
    return {
        "CLOSE": stop_breach_timing.close_label(_spd._day(rep["decided_close"]), today),
        "PREV": stop_breach_timing.close_label(_spd._day(rep["prev_close"]), today),
        "CPAIR": (f"{base['primary_label']} {float(cp[0]):.2f} vs "
                  f"{base['validator_label']} {float(cp[1]):.2f}"),
        "HC": f"{base['validator_label']} {float(cp[1]):.2f}",
        "ST": f"stop {stop_s}" if then_s == stop_s else f"stop at that close {then_s}",
        "M": f"{STOP_RECOVERY_MARGIN_PCT:g}%",
        "S": stop_s,
    }


def _no_sale_sentence(b) -> str:
    return (f"No stop sale on {b['CLOSE']}: the close the stop rule checks ({b['HC']}) was above "
            f"the stop ({b['ST']}), and it decides because the two sources disagreed on "
            f"{b['PREV']} too.")


def _rec_directive(p, today_price: bool, tail_close: str) -> str:
    lead = ("No stop decision on today's price" if today_price
            else f"No stop decision on {p['CLOSE']}")
    return (f"{lead} (sources disagree: {p['PAIR']}, stop {p['S']}); if {p['T']}'s close today "
            f"is at or below {p['S']}, sell all {p['N']} at {p['OPEN']}; if the two sources "
            f"disagree on that close{tail_close}, the close the stop rule checks decides it.")


def _rec_rider(p, today_price: bool) -> str:
    what = "today's price" if today_price else p["CLOSE"]
    return (f"Stop: no stop decision on {what} (sources disagree: {p['PAIR']}, stop {p['S']}); "
            f"for any shares you keep, sell at {p['OPEN']} only if {p['T']}'s close today is at "
            f"or below {p['S']}, on the close the stop rule checks if the two sources disagree "
            f"on it.")


def _rec_live_banner(p) -> str:
    return (f"No stop decision on {p['T']}'s price today while the two sources disagree: if it "
            f"closes at or below {p['S']} today, the stop sells at {p['OPEN']}; if the two "
            f"sources disagree on that close, the close the stop rule checks decides it "
            f"(🔴 Act Today).")


def card_parts(row, record, shares_text, now_et) -> "dict | None":
    """``{"action", "directive", "why", "trigger", "breach_timing"}`` for a day-2 record, or None
    (the caller falls back to section 1's normal build).  Called through
    `stop_price_dispute.card_parts`.  Never raises."""
    try:
        sp = _split(record)
        if sp is None:
            return None
        rep, base = sp
        state = rep.get("prior")
        recorded = rep.get("recorded") is True
        if state == FOUND:
            b = _bits(rep, base)
            if base["kind"] == KIND:
                if rep.get("outcome") != OUT_SELL:
                    return None          # no stop sale on the close: section 1 builds what it builds
                t = stop_breach_timing.decide_for_row(row, now_et)
                if t.get("when") != stop_breach_timing.SELL_NOW or not _in_band(row, now_et):
                    return None          # out of the band: no card, as for an undisputed close
                why = (f"The two price sources disagree on {b['CLOSE']} for {base['ticker']} "
                       f"({b['CPAIR']}; {b['ST']}), as they did on {b['PREV']}: this sale "
                       f"stands on {b['CLOSE']}, the close the stop rule checks, which was at or "
                       f"below the stop.")
                return {"action": stop_breach_timing.action(t),
                        "directive": stop_breach_timing.directive(t, shares_text),
                        "why": why, "trigger": stop_breach_timing.trigger(t),
                        "breach_timing": t}
            p = _spd.card_parts(row, base, shares_text, now_et)
            if p is None:
                return None
            if base["card"] == _spd.CARD_SELL:
                why = (f"{p['why']} The two sources also disagree on {b['CLOSE']} itself "
                       f"({b['CPAIR']}), as they did on {b['PREV']}, so the close the stop rule "
                       f"checks decides it.")
                return {**p, "why": why}
            out = {**p, "why": f"{p['why']} {_no_sale_sentence(b)}"}
            if recorded:
                pc = _spd._pieces(base, shares_text)
                out["directive"] = _rec_directive(pc, True, "")
                out["trigger"] = REC_TRIGGER
            return out
        # ABSENT / UNREAD
        p = _spd.card_parts(row, base, shares_text, now_et)
        if p is None or base["kind"] != KIND:
            return p
        out = dict(p)
        pc = _spd._pieces(base, shares_text)
        if recorded:
            out["directive"] = _rec_directive(pc, False, " too")
            out["trigger"] = REC_TRIGGER
        if state == UNREAD:
            prev = stop_breach_timing.close_label(_spd._day(rep["prev_close"]),
                                                  _spd._day(base["today"]))
            out["why"] = (f"{p['why']} The app couldn't read its record of whether the two "
                          f"sources also disagreed on {prev}, so the close the stop rule checks "
                          f"does not decide {pc['CLOSE']}.")
        return out
    except Exception:
        return None


def rider_text(record) -> str:
    """The sentence a day-2 watch carries when it folds onto a same-name sell card; "" when no
    conditional card exists to fold.  Contains "only if" when non-empty.  Never raises."""
    try:
        sp = _split(record)
        if sp is None:
            return ""
        rep, base = sp
        if rep.get("prior") == FOUND and base["kind"] == KIND:
            return ""
        if base["card"] != _spd.CARD_WATCH:
            return ""
        if rep.get("recorded") is True:
            return _rec_rider(_spd._pieces(base), base["kind"] != KIND)
        return _spd.rider_text(base)
    except Exception:
        return ""


def banner_line(record) -> "str | None":
    """The 🏠 Home banner sentence for a day-2 record, or None for an invalid one."""
    try:
        sp = _split(record)
        if sp is None:
            return None
        rep, base = sp
        if rep.get("prior") != FOUND:
            return _spd.banner_line(base)
        b = _bits(rep, base)
        if base["kind"] == KIND:
            t = base["ticker"].strip()
            if rep.get("outcome") == OUT_SELL:
                if rep.get("in_band") is True:
                    return (f"{t}'s stop broke at {b['CLOSE']} on the close the stop rule checks "
                            f"({b['HC']}, {b['ST']}), which decides because the two sources "
                            f"disagreed on {b['PREV']} too: 🔴 Act Today sells it.")
                return (f"No stop sale on {t} today: the breach on {b['CLOSE']} is resolved "
                        f"because the price is back more than {b['M']} above its stop "
                        f"{b['S']}.")
            return (f"No stop sale on {t} for {b['CLOSE']}: the close the stop rule checks "
                    f"({b['HC']}) was above the stop ({b['ST']}), and it decides because the "
                    f"two sources disagreed on {b['PREV']} too.")
        if base["card"] == _spd.CARD_SELL:
            return _spd.banner_line(base)
        tail = (_rec_live_banner(_spd._pieces(base)) if rep.get("recorded") is True
                else _spd.banner_line(base))
        return f"{_no_sale_sentence(b)} {tail}" if tail else None
    except Exception:
        return None


def memo_extra(record) -> tuple:
    """The memo-signature extras of a day-2 record: ``(prior, outcome, recorded)``; () for any
    other record.  Prices are left out, as in S2b."""
    try:
        rep = record.get(_spd.REPEAT_KEY) if isinstance(record, dict) else None
        if not isinstance(rep, dict):
            return ()
        return (rep.get("prior"), rep.get("outcome"), bool(rep.get("recorded")))
    except Exception:
        return ()

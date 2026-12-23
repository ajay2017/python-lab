"""Protective-email re-send decision (decision-leak sweep Batch 1, 2026-11-28).

Pure: no DB, no network, no clock. `cron_runner._run_premarket` wires it.

Owner ruling 2026-11-28: an open protective call (a stop breach, a deterioration
EXIT, a risk-off trim) is emailed again every trading day until it clears, and
again the same day when it gets bigger; the subject says "still open, day N".
Before this, the premarket lane compared only the set fingerprint, so an unacted
breach was emailed on day 1 and never again.

Fail direction: a duplicate email is allowed, a missing one never is. Every
unreadable input (no saved open-map, a malformed one, a failed session count, an
internal error) leads to a send, never a skip.

Also here (all pure, all part of the same batch):
  * `stop_breach_directive`  the stop-breach directive that states the live
    re-check (🏠 Home resolves a breach above stop + STOP_RECOVERY_MARGIN_PCT).
  * `exit_box_items`  what the 09:45 email's "handle exits first" box lists.
  * `footer_key`  the fingerprint key of a held-stop footer note.
  * `broker_only_items`  Robinhood-only positions as pseudo-alerts (sell-cards Batch 3):
    `decide` treats them like an open call (re-sent every trading day, "day N"), the
    fingerprint and the send / empty conditions read them, but they are never a stop,
    a size or a lane failure.
  * `open_breach_tickers` / `book_gaps` / `book_timings`  the 09:45 box's hysteresis inputs
    (ProtectiveEmailTidy 1; `book_timings` is B1: a hysteresis name's stop-breach timing).
  * `box_label` / `card_headline`  the B1 wording of a conditional ("watch the close") stop:
    the exit box label and the premarket alert card's headline (docs/plans/b1-conditional-exit.md).
"""
from __future__ import annotations

import json
import math
from datetime import date

from stock_analyzer import conditional_exit
from stock_analyzer.constants import STOP_RECOVERY_MARGIN_PCT
from stock_analyzer.util import stop_recovery_state

# Reasons `decide` returns.
REASON_NEW_SET = "new_set"
REASON_STILL_OPEN = "still_open"
REASON_WORSE = "worse"
REASON_UNCHANGED = "unchanged_today"

_OPEN_VERSION = 1

# Pseudo-alert kind for a position Robinhood holds that the journal lacks
# (`broker_qty_check.unprotected`): never an engine alert, only a send reason.
BROKER_ONLY_KIND = "broker_only"

# Alert kinds the 09:45 exit box labels (the kinds `compute_protective_alerts` emits).
_BOX_LABEL = {
    "stop_breach": "STOP BREACHED",
    "deterioration_exit": "EXIT",
    "sell_signal_exit": "SELL BEFORE EARNINGS",
    "risk_off_derisk": "RISK-OFF TRIM",
}
_TRIM_LABEL = "TRIM"
# B1: a stop below only on today's live price sells nothing today, so the box does not call it
# "STOP BREACHED" (ExitBoxIntradayLabel). No "below": a hysteresis item is inside the recovery
# band or its gap is unknown. Display text, not a threshold.
WATCH_BOX_LABEL = "STOP — WATCH CLOSE"
WATCH_CARD_HEADLINE = "🛑 BELOW STOP — WATCH THE CLOSE"
# Engine faults that mean the protective read did not really run (a hard-alert read
# of `[]` then is not "checked, nothing").
_UNREAD_REASONS = ("db_unavailable", "no_bundles", "empty_port_df")


# ── B1 labels: a "watch the close" stop is not a sale ─────────────────────────

def box_label(kind, timing) -> "str | None":
    """The 09:45 exit box label for an alert `kind` with a stop-breach `timing`
    (`stop_breach_timing.decide` result): `WATCH_BOX_LABEL` for a conditional stop (kind
    stop_breach and `is_watch_close(timing)`), else today's `_BOX_LABEL[kind]` (None for a
    kind the box does not label). Missing, junk or any other timing is a sale: "STOP BREACHED"."""
    try:
        if conditional_exit.is_conditional({"kind": kind, "breach_timing": timing}):
            return WATCH_BOX_LABEL
    except Exception:
        pass
    return _BOX_LABEL.get(kind)


def card_headline(alert, default) -> str:
    """The headline of a premarket protective alert card: `WATCH_CARD_HEADLINE` for a
    conditional stop alert (`alert` carries `breach_timing`), else `default` (the kind's
    usual label). Never raises."""
    try:
        if conditional_exit.is_conditional(alert):
            return WATCH_CARD_HEADLINE
    except Exception:
        pass
    return default


# ── keys and shares ──────────────────────────────────────────────────────────

def alert_key(a) -> str:
    """`kind:TICKER`, the key the premarket fingerprint uses (upper-cased)."""
    try:
        return f"{a.get('kind')}:{str(a.get('ticker') or '').strip().upper()}"
    except Exception:
        return "None:"


def alert_shares(a) -> float | None:
    """Shares the alert tells the owner to sell (its additive `shares` field), or
    None when the alert is unsized / the field is absent or not a positive number."""
    try:
        v = a.get("shares")
        if v is None or isinstance(v, bool):
            return None
        x = float(v)
        return x if math.isfinite(x) and x > 0 else None
    except Exception:
        return None


def broker_only_items(broker_only) -> list[dict]:
    """Pseudo-alerts `{"kind": "broker_only", "ticker": T}` for the Robinhood-only
    positions (`compute_protective_alerts`'s `broker_only`). [] for None (not checked)
    or an empty list; an entry without a ticker is skipped. Never raises."""
    out: list[dict] = []
    try:
        for b in (broker_only or []):
            t = str((b or {}).get("ticker") or "").strip().upper() if isinstance(b, dict) else ""
            if t:
                out.append({"kind": BROKER_ONLY_KIND, "ticker": t})
    except Exception:
        return []
    return out


def footer_key(note) -> str:
    """The fingerprint key of a held-stop footer note ("ANT (label): ..." -> "ANT").
    A note with no leading ticker keys on its first 40 characters."""
    s = str(note or "").strip()
    if not s:
        return "note"
    first = s.split()[0].strip("():,;").upper()
    return first if first else s[:40]


# ── the saved open-map (alert_state row 10) ──────────────────────────────────

def _iso(d) -> str | None:
    try:
        if isinstance(d, date):
            return d.isoformat()
        s = str(d or "").strip()[:10]
        return date.fromisoformat(s).isoformat() if s else None
    except Exception:
        return None


def encode_open(open_map: dict) -> str:
    """JSON {"v": 1, "open": {key: {"since": "YYYY-MM-DD", "shares": float|null}}}."""
    clean = {}
    for k, v in (open_map or {}).items():
        v = v if isinstance(v, dict) else {}
        sh = v.get("shares")
        clean[str(k)] = {"since": _iso(v.get("since")), "shares": sh}
    return json.dumps({"v": _OPEN_VERSION, "open": clean}, sort_keys=True)


def decode_open(text) -> dict | None:
    """The saved open-map, or None when `text` is missing, malformed or legacy.
    None means unknown, never `{}` (an empty map means "read, nothing was open")."""
    try:
        if text is None:
            return None
        obj = json.loads(text) if isinstance(text, (str, bytes)) else None
        if not isinstance(obj, dict) or obj.get("v") != _OPEN_VERSION:
            return None
        raw = obj.get("open")
        if not isinstance(raw, dict):
            return None
        out = {}
        for k, v in raw.items():
            if not isinstance(v, dict):
                return None
            since = _iso(v.get("since"))
            if since is None:
                return None
            sh = v.get("shares")
            if sh is not None:
                if isinstance(sh, bool) or not isinstance(sh, (int, float)) or not math.isfinite(float(sh)):
                    return None
                sh = float(sh)
            out[str(k)] = {"since": since, "shares": sh}
        return out
    except Exception:
        return None


# ── the decision ─────────────────────────────────────────────────────────────

def _day_numbers(open_map: dict, prior_open, today: date, sessions_between) -> dict:
    """{key: trading-day number | None}. `sessions_between(a, b)` counts the sessions in
    the half-open span (a, b] (`data.trading_sessions_between`), so the first day is
    `+ 1`. A key not in the saved map is day 1; an unreadable saved map gives None."""
    out: dict = {}
    for k in open_map:
        if prior_open is None:
            out[k] = None
            continue
        prior = prior_open.get(k)
        if prior is None:
            out[k] = 1
            continue
        try:
            since = date.fromisoformat(prior["since"])
            out[k] = 1 if since >= today else int(sessions_between(since, today)) + 1
        except Exception:
            out[k] = None
    return out


def decide(alerts, *, today: date, last_emailed_date, last_fp, fp, prior_open,
           sessions_between) -> dict:
    """Should the premarket lane email this run's protective set?

    `alerts` are the HARD alerts (stop breach / deterioration EXIT / risk-off) plus
    the `broker_only_items` pseudo-alerts (a Robinhood-only position is an open call:
    re-sent daily, day N, never "worse" since it carries no size);
    `fp` is the lane's combined fingerprint (hard + velocity + split + coverage-gap +
    footer keys), `last_fp` / `last_emailed_date` the row-1 state, `prior_open` the
    decoded row-10 map (None = unreadable). Returns
    {"send", "reason", "open", "day_n"}; see the module docstring for the reasons.
    Never raises: on an internal error it returns send=True, reason="new_set"."""
    try:
        today_iso = today.isoformat()
        alerts = list(alerts or [])
        cur: dict = {}
        for a in alerts:
            cur[alert_key(a)] = alert_shares(a)
        open_map = {}
        for k, sh in cur.items():
            prior = prior_open.get(k) if prior_open is not None else None
            since = prior["since"] if prior else today_iso
            if since > today_iso:
                since = today_iso
            open_map[k] = {"since": since, "shares": sh}
        day_n = _day_numbers(open_map, prior_open, today, sessions_between)

        if fp != last_fp:
            reason, send = REASON_NEW_SET, True
        elif not alerts:
            # velocity / split / coverage / footer only: once per changed set.
            reason, send = REASON_UNCHANGED, False
        elif _iso(last_emailed_date) != today_iso:
            reason, send = REASON_STILL_OPEN, True
        else:
            worse = False
            if prior_open is not None:
                for k, sh in cur.items():
                    prior = prior_open.get(k)
                    old = prior.get("shares") if prior else None
                    if sh is not None and old is not None and sh > old:
                        worse = True
                        break
            reason, send = (REASON_WORSE, True) if worse else (REASON_UNCHANGED, False)
        return {"send": send, "reason": reason, "open": open_map, "day_n": day_n}
    except Exception:
        return {"send": True, "reason": REASON_NEW_SET, "open": {}, "day_n": {}}


# ── the stop-breach directive (EmailStopNoRecheck) ───────────────────────────

def stop_breach_directive(ticker, shares_text: str, stop, timing=None) -> str:
    """The premarket stop-breach directive. With a known stop it states the live
    re-check: 🏠 Home treats the breach as resolved once the price is more than
    STOP_RECOVERY_MARGIN_PCT above the stop, so the email says to sell only while
    the price is still at or below that level. An unknown stop (or unsized)
    keeps the original wording.

    `timing` (a `stop_breach_timing.decide` result): the directive says WHEN, per cause and
    clock (StopBreachNextOpenInSession): `stop_breach_timing.email_directive` keeps the
    live re-check sentence for a sell-now / open call and words a watch-the-close call
    without it. `timing=None` is the text above, unchanged."""
    if timing is not None:
        from stock_analyzer import stop_breach_timing
        return stop_breach_timing.email_directive(timing, ticker, shares_text, stop)
    base = f"Sell all {shares_text} shares at next open — mechanical stop rule."
    try:
        s = float(stop)
        t = str(ticker or "").strip().upper()
        if not (math.isfinite(s) and s > 0) or not t or str(shares_text).strip() in ("", "0"):
            return base
        y = s * (1 + STOP_RECOVERY_MARGIN_PCT / 100.0)
        return (f"Sell all {shares_text} shares at the open only if {t} is still at or below "
                f"${y:.2f} (the stop ${s:.2f} + {STOP_RECOVERY_MARGIN_PCT:g}%). "
                f"Above that, 🏠 Home treats the breach as resolved — check it first.")
    except Exception:
        return base


# ── the 09:45 email's exit box (BuyEmailExitBoxBlind) ────────────────────────

def protective_read_failed(payload) -> bool:
    """True when a `compute_protective_alerts` payload did not really read the book
    (so an empty alert list is not "checked, nothing"): no payload, an engine fault
    reason, or a raised stop / deterioration / risk-off leg."""
    if not isinstance(payload, dict):
        return True
    if payload.get("reason") in _UNREAD_REASONS:
        return True
    return bool(payload.get("deterioration_error") or payload.get("risk_off_error"))


def open_breach_tickers(open_state, today: date) -> frozenset:
    """Upper-cased tickers whose `stop_breach:T` key is in today's saved open-map (row 10).

    `open_state` is `db.load_alert_state(row 10)` (or None). Only a row dated `today`
    counts (an older row is yesterday's breach, not an 08:00 call of today), and an
    unreadable map gives the empty set. The 09:45 box uses it for hysteresis: a name
    breached at 08:00 stays in the box while it trades inside the recovery band."""
    try:
        if not isinstance(open_state, dict):
            return frozenset()
        if _iso(open_state.get("last_emailed_date")) != today.isoformat():
            return frozenset()
        m = decode_open(open_state.get("last_fingerprint"))
        if m is None:
            return frozenset()
        return frozenset(k.split(":", 1)[1].strip().upper() for k in m
                         if str(k).startswith("stop_breach:") and k.split(":", 1)[1].strip())
    except Exception:
        return frozenset()


def book_gaps(port_df, held_tickers=None) -> dict:
    """{TICKER: {"gap_pct": float | None, "pnl_pct": float | None}} from the priced book
    frame ("Gap to Stop (%)", "P&L (%)"); a NaN / unreadable value is None. A ticker
    missing from the result is not held now.

    `held_tickers` (the engine's raw held list, built BEFORE any bundle failed to load):
    an unpriced holding drops out of the priced frame, so every held name the frame lacks
    is added with an unknown gap (`None`), which the exit box's hysteresis keeps rather
    than reading the name as gone from the book. Omitted = the frame alone."""
    out: dict = {}
    try:
        if port_df is not None and not getattr(port_df, "empty", True) \
                and "Ticker" in port_df.columns:
            out = _frame_gaps(port_df)
    except Exception:
        out = {}
    try:
        if isinstance(held_tickers, (list, tuple, set, frozenset)):
            for t in held_tickers:
                tk = str(t or "").strip().upper()
                if tk and tk not in out:
                    out[tk] = {"gap_pct": None, "pnl_pct": None}
    except Exception:
        pass
    return out


def book_timings(port_df, now_et) -> dict:
    """{TICKER: stop-breach timing} for every row of the priced book frame, from
    `stop_breach_timing.decide_for_row(row, now_et)`; the exit box's hysteresis items
    (breached at 08:00, no alert now) take their label from it. Fail-quiet: an empty or
    unreadable frame is {}, and a name this can't decide for is simply absent (the box
    then keeps "STOP BREACHED": a sale)."""
    out: dict = {}
    try:
        if port_df is None or getattr(port_df, "empty", True) \
                or "Ticker" not in port_df.columns:
            return {}
        from stock_analyzer import stop_breach_timing
        for _, row in port_df.iterrows():
            t = str(row.get("Ticker") or "").strip().upper()
            if t:
                out[t] = stop_breach_timing.decide_for_row(row, now_et)
    except Exception:
        return {}
    return out


def _frame_gaps(port_df) -> dict:
    out: dict = {}
    try:

        def _val(row, col):
            try:
                v = row.get(col)
                if v is None or isinstance(v, bool):
                    return None
                f = float(v)
                return f if math.isfinite(f) else None
            except (TypeError, ValueError):
                return None

        for _, row in port_df.iterrows():
            t = str(row.get("Ticker") or "").strip().upper()
            if t:
                out[t] = {"gap_pct": _val(row, "Gap to Stop (%)"), "pnl_pct": _val(row, "P&L (%)")}
    except Exception:
        return {}
    return out


def _coverage_incomplete(payload) -> bool:
    """True when a real engine payload could not vouch that every held name was priced
    at this run: `coverage` is None (couldn't verify) or lists an unpriced / saved-copy /
    behind name. A short-circuit payload (it carries a `reason`, e.g. no_holdings) ran
    no check, so it is not an incomplete one."""
    if not isinstance(payload, dict) or payload.get("reason"):
        return False
    cov = payload.get("coverage")
    if cov is None:
        return True
    try:
        from stock_analyzer import protective_coverage
        return bool(protective_coverage.gap_tickers(cov))
    except Exception:
        return True


def box_rechecked(payload) -> bool:
    """True only when the 09:45 box really is "re-checked at this run's prices": every
    engine leg ran and every held name was freshly priced. A raised leg, an engine
    fault or a partly priced book (ProtectiveEmailTidy 2, 3) reads False."""
    return (not protective_read_failed(payload)) and not _coverage_incomplete(payload)


def exit_box_items(protective_payload, exit_rows, exit_rows_failed: bool, *,
                   margin_pct: float = STOP_RECOVERY_MARGIN_PCT,
                   breached_today=None, gaps=None,
                   timings=None, trim_settled=None,
                   trim_rest=None) -> tuple[list[dict], bool]:
    """(items, check_unavailable) for the 09:45 "handle exits first" box.

    The box is (a) today's hard protective alerts at THIS run's prices, a stop breach
    kept only while `util.stop_recovery_state(gap, margin_pct) == "active"` (🏠 Home's
    rule; an alert without a gap is kept, never dropped), (b) a name breached at 08:00
    that is still inside the recovery band (hysteresis, below), plus (c) today's saved
    `exit_signals` EXIT / TRIM rows for tickers not already in (a) / (b). Each item
    carries a `kind`, a label in `signal_type` (STOP BREACHED / EXIT / RISK-OFF TRIM /
    TRIM), and `pnl_pct` / `dd_from_peak_pct` when known (an EXIT alert's drawdown comes
    from the matching `all_deterioration_signals` entry).

    Hysteresis (ProtectiveEmailTidy 1): the engine emits a breach only at gap <= 0, so a
    name breached at 08:00 that trades in (stop, stop x (1 + margin)] at 09:45 has no
    alert, though Home still shows it breached. `breached_today` (the tickers of today's
    saved `stop_breach:*` keys, `open_breach_tickers`) and `gaps` (`book_gaps(port_df)`)
    keep such a name while `stop_recovery_state` is "active" or "unavailable"; a name
    gone from the book (absent from `gaps`) or recovered above the band is dropped.
    Omit either and the box behaves as before.

    B1: a stop-breach item carries its `breach_timing` (the alert's; a hysteresis item's from
    `timings`, `book_timings(port_df, now)`) and its label comes from `box_label`: a
    watch-the-close stop reads "STOP — WATCH CLOSE", every other or missing timing
    "STOP BREACHED". Omit `timings` and a hysteresis item reads "STOP BREACHED" as before.

    `check_unavailable` (the email's "could not check" disclosure) is set when the saved
    rows couldn't be read, the engine could not run, a deterioration / risk-off leg
    raised, or the book was only partly priced (`coverage` None or a gap name). A raised
    LEG no longer discards the stop breaches that computed fine (ProtectiveEmailTidy 2):
    they stay, and the saved rows fill in the rest. Only a total engine failure falls
    back to the saved EXIT / TRIM rows alone (what the box listed before). `exit_rows`
    are `exit_signals` records (any tier).

    `trim_settled` (FixedPctTrimRepeatsAfterLog C2): the tickers whose fixed-percent deterioration
    trim is already covered or held (a set / frozenset / list). A saved `exit_rows` item whose
    `signal_type` is "TRIM" and whose upper-cased ticker is in it is dropped, so the box doesn't
    list a trim the Brief has settled. EXIT rows, stop-breach items and RISK-OFF TRIM items are
    never dropped. None (or anything else) leaves the box exactly as before.

    `trim_rest` (C2): {TICKER: k} for the names whose trim the Brief sized to "k more shares" (a
    part-followed trim). A saved TRIM item for such a name carries `trim_rest` = k, which the email
    renders as "TRIM k more"; its `signal_type` stays "TRIM" (the fingerprint and the subject read
    it). None (or anything else) adds no field."""
    _settled = (frozenset(str(x).strip().upper() for x in trim_settled if x is not None)
                if isinstance(trim_settled, (set, frozenset, list, tuple)) else frozenset())
    engine_down = (not isinstance(protective_payload, dict)
                   or protective_payload.get("reason") in _UNREAD_REASONS)
    leg_failed = (not engine_down) and bool(
        protective_payload.get("deterioration_error") or protective_payload.get("risk_off_error"))
    partial_book = (not engine_down) and _coverage_incomplete(protective_payload)
    _rest = ({str(k).strip().upper(): v for k, v in trim_rest.items()
              if isinstance(v, int) and not isinstance(v, bool) and v >= 1}
             if isinstance(trim_rest, dict) else {})
    rows = []
    for r in (exit_rows or []):
        if isinstance(r, dict) and r.get("ticker"):
            if (_settled and r.get("signal_type") == _TRIM_LABEL
                    and str(r.get("ticker")).strip().upper() in _settled):
                continue
            rows.append(r)
    items: list[dict] = []
    seen: set[str] = set()
    if not engine_down:
        _det = protective_payload.get("all_deterioration_signals")
        dd_by_ticker: dict = {}
        for d in (_det if isinstance(_det, list) else []):
            if isinstance(d, dict) and d.get("ticker") and d.get("dd_from_peak_pct") is not None:
                dd_by_ticker[str(d["ticker"]).strip().upper()] = d.get("dd_from_peak_pct")
        _alerts = protective_payload.get("alerts")
        for a in (_alerts if isinstance(_alerts, list) else []):
            kind = a.get("kind")
            t = str(a.get("ticker") or "").strip().upper()
            if not t or kind not in _BOX_LABEL:
                continue
            if kind == "stop_breach" and a.get("gap_pct") is not None:
                if stop_recovery_state(a.get("gap_pct"), margin_pct) == "recovered":
                    continue
            _item = {"ticker": t, "kind": kind,
                     "signal_type": box_label(kind, a.get("breach_timing")),
                     "pnl_pct": a.get("pnl_pct"),
                     "dd_from_peak_pct": (dd_by_ticker.get(t)
                                          if kind == "deterioration_exit" else None)}
            if kind == "stop_breach":
                _item["breach_timing"] = a.get("breach_timing")
            items.append(_item)
            seen.add(t)
        # Hysteresis: breached at 08:00, no alert now, still inside the recovery band.
        if breached_today and isinstance(gaps, dict):
            for t in sorted({str(x).strip().upper() for x in breached_today if str(x).strip()}):
                if t in seen or t not in gaps:
                    continue
                g = gaps[t]
                if not isinstance(g, dict):
                    g = {}
                if stop_recovery_state(g.get("gap_pct"), margin_pct) == "recovered":
                    continue
                _bt = timings.get(t) if isinstance(timings, dict) else None
                items.append({"ticker": t, "kind": "stop_breach",
                              "signal_type": box_label("stop_breach", _bt),
                              "pnl_pct": g.get("pnl_pct"), "dd_from_peak_pct": None,
                              "breach_timing": _bt})
                seen.add(t)
        # Saved 8am EXIT / TRIM rows for tickers the re-check didn't list: a
        # deterioration EXIT the live prices no longer reproduce stays in the box
        # (it was emailed at 08:00; the box must never show less than that).
        for r in rows:
            t = str(r.get("ticker") or "").strip().upper()
            st = r.get("signal_type")
            if st in ("EXIT", _TRIM_LABEL) and t not in seen:
                items.append({"ticker": t, "kind": str(st).lower(), "signal_type": st,
                              "pnl_pct": r.get("pnl_pct"),
                              "dd_from_peak_pct": r.get("dd_from_peak_pct"),
                              **({"trim_rest": _rest[t]}
                                 if st == _TRIM_LABEL and t in _rest else {})})
                seen.add(t)
    else:
        for r in rows:
            t = str(r.get("ticker") or "").strip().upper()
            if r.get("signal_type") in ("EXIT", _TRIM_LABEL):
                items.append({"ticker": t, "kind": str(r.get("signal_type")).lower(),
                              "signal_type": r.get("signal_type"),
                              "pnl_pct": r.get("pnl_pct"),
                              "dd_from_peak_pct": r.get("dd_from_peak_pct"),
                              **({"trim_rest": _rest[t]}
                                 if r.get("signal_type") == _TRIM_LABEL and t in _rest else {})})
    return items, bool(engine_down or leg_failed or partial_book or exit_rows_failed)

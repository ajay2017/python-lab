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
"""
from __future__ import annotations

import json
import math
from datetime import date

from stock_analyzer.constants import STOP_RECOVERY_MARGIN_PCT
from stock_analyzer.util import stop_recovery_state

# Reasons `decide` returns.
REASON_NEW_SET = "new_set"
REASON_STILL_OPEN = "still_open"
REASON_WORSE = "worse"
REASON_UNCHANGED = "unchanged_today"

_OPEN_VERSION = 1

# Alert kinds the 09:45 exit box labels (the kinds `compute_protective_alerts` emits).
_BOX_LABEL = {
    "stop_breach": "STOP BREACHED",
    "deterioration_exit": "EXIT",
    "risk_off_derisk": "RISK-OFF TRIM",
}
_TRIM_LABEL = "TRIM"
# Engine faults that mean the protective read did not really run (a hard-alert read
# of `[]` then is not "checked, nothing").
_UNREAD_REASONS = ("db_unavailable", "no_bundles", "empty_port_df")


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

    `alerts` are the HARD alerts only (stop breach / deterioration EXIT / risk-off);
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

def stop_breach_directive(ticker, shares_text: str, stop) -> str:
    """The premarket stop-breach directive. With a known stop it states the live
    re-check: 🏠 Home treats the breach as resolved once the price is more than
    STOP_RECOVERY_MARGIN_PCT above the stop, so the email says to sell only while
    the price is still at or below that level. An unknown stop (or unsized)
    keeps the original wording."""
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


def exit_box_items(protective_payload, exit_rows, exit_rows_failed: bool, *,
                   margin_pct: float = STOP_RECOVERY_MARGIN_PCT) -> tuple[list[dict], bool]:
    """(items, check_unavailable) for the 09:45 "handle exits first" box.

    The box is (a) today's hard protective alerts at THIS run's prices, a stop breach
    kept only while `util.stop_recovery_state(gap, margin_pct) == "active"` (🏠 Home's
    rule; an alert without a gap is kept, never dropped), plus (b) today's saved
    `exit_signals` EXIT / TRIM rows for tickers not already in (a). Each item carries a
    `kind`, a label in `signal_type` (STOP BREACHED / EXIT / RISK-OFF TRIM / TRIM),
    and `pnl_pct` / `dd_from_peak_pct` when known.

    Either read failing sets `check_unavailable` (the email's "could not check"
    disclosure). When the protective read failed, the box falls back to the saved
    EXIT / TRIM rows (what it listed before), so a failed re-check never shows less
    than the old box did. `exit_rows` are `exit_signals` records (any tier)."""
    protective_failed = protective_read_failed(protective_payload)
    rows = []
    for r in (exit_rows or []):
        if isinstance(r, dict) and r.get("ticker"):
            rows.append(r)
    items: list[dict] = []
    seen: set[str] = set()
    if not protective_failed:
        _alerts = protective_payload.get("alerts")
        for a in (_alerts if isinstance(_alerts, list) else []):
            kind = a.get("kind")
            t = str(a.get("ticker") or "").strip().upper()
            if not t or kind not in _BOX_LABEL:
                continue
            if kind == "stop_breach" and a.get("gap_pct") is not None:
                if stop_recovery_state(a.get("gap_pct"), margin_pct) == "recovered":
                    continue
            items.append({"ticker": t, "kind": kind, "signal_type": _BOX_LABEL[kind],
                          "pnl_pct": a.get("pnl_pct"), "dd_from_peak_pct": None})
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
                              "dd_from_peak_pct": r.get("dd_from_peak_pct")})
                seen.add(t)
    else:
        for r in rows:
            t = str(r.get("ticker") or "").strip().upper()
            if r.get("signal_type") in ("EXIT", _TRIM_LABEL):
                items.append({"ticker": t, "kind": str(r.get("signal_type")).lower(),
                              "signal_type": r.get("signal_type"),
                              "pnl_pct": r.get("pnl_pct"),
                              "dd_from_peak_pct": r.get("dd_from_peak_pct")})
    return items, bool(protective_failed or exit_rows_failed)

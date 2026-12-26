"""The price-dispute entry hold: a not-held name whose two price sources disagree is HELD from a
new entry (XcheckBuyHold C1, docs/plans/xcheck-buy-hold.md).

The price cross-check (`providers.orchestrator.crosscheck_*`) compares the primary source
(Finnhub) with an independent validator (Yahoo) on two legs: the PRIOR CLOSE (strict,
`DATA_XCHECK_PREVCLOSE_TOL_PCT`) and the LIVE price (loose, `DATA_XCHECK_LIVE_TOL_PCT`). Until
now only 🏠 Home's banner and 📈 Analysis's note said so; a size was still offered. This module
is the pure decision every surface that builds a new-entry decision reads, through ONE shared
check (`entry_eligibility.check_price_dispute`, last in `DEFAULT_CHECKS`) and ONE text:

* `ticker_input`   one name's measurement -> ``DISPUTED`` / ``AGREE`` / ``UNCHECKED``;
* `entry_result`   what the shared check returns: None (not wired, Grow Today's own name, or the
                   sources agree), a ``price_dispute`` hold, or the "couldn't be checked" note;
* `split`          the sets 📈 Analysis's banner lists (bad / quiet / unread);
* `gap_text`, `log_line`   the display gap and the one log line per binding measurement.

Rules (the planner's R5 / R7):

* The decision reads the row's FLAGS (``prev_ok`` / ``live_ok``), never a rounded gap: a stored
  gap of 0.5 may be 0.5004 and over the limit.
* A live gap is a dispute only while the market was OPEN AT THE MEASURE TIME (``measured_at``,
  `session_phase`): off-hours live gaps are latency and are quiet. A naive or unknown clock is
  not open. A prior-close gap is a dispute at any hour.
* The limits are read from `constants` only to be printed.
* A check that couldn't run is the unchecked note, never a pass and never a hold; the note names
  no cause (a failed check returns the same empty result as an unavailable source).

Pure: no I/O, no clock, no streamlit. Never raises. Plain text only (no `$`, no `**`).
"""
from __future__ import annotations

import math

from stock_analyzer import session_phase
from stock_analyzer.constants import (
    DATA_XCHECK_LIVE_TOL_PCT,
    DATA_XCHECK_PREVCLOSE_TOL_PCT,
)

CHECK_PRICE_DISPUTE = "price_dispute"
CHECK_PRICE_UNCHECKED = "price_xcheck"      # the unchecked note's check name
DISPUTED, AGREE, UNCHECKED = "disputed", "agree", "unchecked"

_NAME_FALLBACK = "this name"
_LEG_TEXT = {"prev": "prior close", "live": "live price"}
_LEG_TOL = {"prev": DATA_XCHECK_PREVCLOSE_TOL_PCT, "live": DATA_XCHECK_LIVE_TOL_PCT}
_LEG_GAP_KEY = {"prev": "prev_gap_pct", "live": "live_gap_pct"}


def _clean(value) -> str:
    """A display ticker: stripped, upper-cased, markup characters removed; "" if unusable."""
    if not isinstance(value, str):
        return ""
    t = value.strip().upper()
    for ch in "$<>*":
        t = t.replace(ch, "")
    t = t.strip()
    return "" if t in ("NAN", "NONE") else t


def _num(x) -> "float | None":
    """A finite non-bool number as a float, else None."""
    if isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _is_open(measured_at) -> bool:
    """True only when the clock reading is an aware datetime inside a trading session
    (`session_phase.OPEN`); a naive / unreadable clock is not open."""
    try:
        return session_phase.phase(measured_at)["phase"] == session_phase.OPEN
    except Exception:
        return False


def _unchecked_state(measured_at=None, row=None) -> dict:
    return {"state": UNCHECKED, "leg": None, "gap_pct": None, "tol_pct": None,
            "measured_at": measured_at, "row": row}


def ticker_input(ticker, measured, *, paused) -> dict:
    """``{"state", "leg", "gap_pct", "tol_pct", "measured_at", "row"}`` for one name.

    `measured` is the app wrapper's output ``{"rows": {T: row}, "measured_at": aware ET
    datetime}`` (None = the read failed); `paused` True = the validator is degraded and the
    wrapper was not called. Rules, in order (flags only, never gaps):

    * paused, `measured` not a dict, or no row for the name: ``UNCHECKED``;
    * ``prev_ok`` False: ``DISPUTED`` on the ``prev`` leg (any hour);
    * ``live_ok`` False while the market was OPEN at ``measured_at``: ``DISPUTED``, ``live`` leg;
    * ``prev_ok`` True, or (OPEN and ``live_ok`` True): ``AGREE``;
    * otherwise ``UNCHECKED`` (e.g. an off-hours live gap with no prior-close leg).

    Never raises."""
    try:
        when = measured.get("measured_at") if isinstance(measured, dict) else None
        if paused or not isinstance(measured, dict):
            return _unchecked_state(when)
        rows = measured.get("rows")
        name = ticker.strip().upper() if isinstance(ticker, str) else ""
        row = None
        if isinstance(rows, dict) and name:
            row = rows.get(name)
            if row is None and isinstance(ticker, str):
                row = rows.get(ticker)
        if not isinstance(row, dict):
            return _unchecked_state(when)
        prev_ok, live_ok = row.get("prev_ok"), row.get("live_ok")
        is_open = _is_open(when)
        leg = None
        if prev_ok is False:
            leg = "prev"
        elif live_ok is False and is_open:
            leg = "live"
        if leg is not None:
            return {"state": DISPUTED, "leg": leg, "gap_pct": row.get(_LEG_GAP_KEY[leg]),
                    "tol_pct": _LEG_TOL[leg], "measured_at": when, "row": row}
        if prev_ok is True or (is_open and live_ok is True):
            return {"state": AGREE, "leg": None, "gap_pct": None, "tol_pct": None,
                    "measured_at": when, "row": row}
        return _unchecked_state(when, row)
    except Exception:
        return _unchecked_state()


def split(entries) -> dict:
    """The sets 📈 Analysis's banner lists, from ``{ticker: ticker_input result}``:
    ``{"bad": {T: row}, "quiet": {T: row}, "unread": [T]}``. ``bad`` = ``DISPUTED``; ``quiet`` =
    a row whose live leg is over its limit but is not disputed (an off-hours gap); ``unread`` =
    every ``UNCHECKED`` name, with or without a row (a name can be both quiet and unread).
    Never raises."""
    out: dict = {"bad": {}, "quiet": {}, "unread": []}
    try:
        if not isinstance(entries, dict):
            return out
        for t, st in entries.items():
            if not isinstance(t, str) or not isinstance(st, dict):
                continue
            row = st.get("row") if isinstance(st.get("row"), dict) else None
            state = st.get("state")
            if state == DISPUTED and row is not None:
                out["bad"][t] = row
            elif row is not None and row.get("live_ok") is False:
                out["quiet"][t] = row
            # Every UNCHECKED name is unread, with or without a row (a blank prior-close leg
            # off-hours): its decision carries the "couldn't be checked" note, so the banner
            # names it too, never a "cross-checked" line (one voice). It may also be quiet.
            if state == UNCHECKED:
                out["unread"].append(t)
        out["unread"].sort()
    except Exception:
        pass
    return out


def gap_text(gap_pct, tol_pct) -> "str | None":
    """``"0.82%"`` when the gap, printed to 2 decimals, is numerically above the limit printed
    to 2 decimals; else None (the caller then omits the number rather than print a gap that
    reads as the limit it is past). Never raises."""
    try:
        g, t = _num(gap_pct), _num(tol_pct)
        if g is None or t is None:
            return None
        gs = f"{g:.2f}"
        return f"{gs}%" if float(gs) > float(f"{t:.2f}") else None
    except Exception:
        return None


def _unchecked_note(name) -> dict:
    return {"kind": "unchecked", "check": CHECK_PRICE_UNCHECKED,
            "why": f"{name}'s price couldn't be checked against a second source"}


def _hold(name, st) -> dict:
    """The ``price_dispute`` hold for a DISPUTED `st`. An unknown leg still holds (fail closed:
    the state says the sources disagree), worded without the leg or the limit."""
    leg = st.get("leg")
    if leg not in _LEG_TEXT:
        return {"check": CHECK_PRICE_DISPUTE, "gate_id": None,
                "reason": f"{name}'s two price sources disagree",
                "clears_when": f"{name}'s two price sources agree again",
                "gate_value": _num(st.get("gap_pct")), "gate_threshold": None,
                "same_check": None}
    tol = _num(st.get("tol_pct"))
    tol = _LEG_TOL[leg] if tol is None else tol
    gap = _num(st.get("gap_pct"))
    g = gap_text(gap, tol)
    head = f"{name}'s two price sources disagree on its {_LEG_TEXT[leg]}"
    reason = (f"{head} ({g} apart, more than the {tol:g}% limit)" if g
              else f"{head} (more than the {tol:g}% limit apart)")
    return {"check": CHECK_PRICE_DISPUTE, "gate_id": None, "reason": reason,
            "clears_when": f"{name}'s two price sources agree again",
            "gate_value": gap, "gate_threshold": tol, "same_check": None}


def entry_result(price_check, *, ticker, grow_lane) -> "dict | None":
    """What `entry_eligibility.check_price_dispute` returns for one name; never raises.

    * `price_check` None (not wired) or `grow_lane` True (🏠 Grow Today / an unreleased allocation
      from Grow Today's own emails decides this name): None;
    * ``AGREE``: None;
    * ``DISPUTED``: the ``price_dispute`` hold (carries ``same_check`` None: no other surface
      applies this check by that name), also when its leg is unknown (fail closed);
    * ``UNCHECKED``, a non-dict or an unknown / malformed state: the unchecked note, never a
      pass."""
    name = _NAME_FALLBACK
    try:
        if price_check is None or grow_lane is True:
            return None
        name = _clean(ticker) or _NAME_FALLBACK
        if isinstance(price_check, dict):
            state = price_check.get("state")
            if state == AGREE:
                return None
            if state == DISPUTED:
                return _hold(name, price_check)
        return _unchecked_note(name)
    except Exception:
        return _unchecked_note(name)


def own_dispute(price_check, needs_check) -> bool:
    """True when this surface's OWN just-read `price_check` (`ticker_input`'s result) is DISPUTED
    on a name that `needs_check` (`needs_check is True`: a not-held new entry, the one case the
    entry check reads a price check for). The one test `entry_rr_hold.price_held_for` (📈 Analysis /
    🏠 Research / 📋 Watchlist) and `redeploy_buy_check.decide` share to take the name out of Grow
    Today's lane (XcheckGrowTodaySize C3a). Never raises; False on anything else (fail toward
    "no own dispute" only here: each caller's other lane reads still fail closed)."""
    try:
        return (needs_check is True and isinstance(price_check, dict)
                and price_check.get("state") == DISPUTED)
    except Exception:
        return False


def log_line(ticker, state) -> str:
    """``[xcheck-hold] T leg=prev gap=0.82 tol=0.5 measured_at=<iso>``: the one line the app
    wrapper prints per DISPUTED measurement (D4). Never raises."""
    try:
        st = state if isinstance(state, dict) else {}
        gap, tol = _num(st.get("gap_pct")), _num(st.get("tol_pct"))
        when = st.get("measured_at")
        when_txt = when.isoformat() if hasattr(when, "isoformat") else str(when)
        return (f"[xcheck-hold] {_clean(ticker) or '?'} leg={st.get('leg')} "
                f"gap={'n/a' if gap is None else f'{gap:g}'} "
                f"tol={'n/a' if tol is None else f'{tol:g}'} measured_at={when_txt}")
    except Exception:
        return "[xcheck-hold] ?"

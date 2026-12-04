"""When is a VIX / S&P 500 bar too old to clear the risk-off regime? (pure)

Why this exists (docs/plans/sell-check-unread-3c.md, chunk C8 BenchmarkBarAge, owner
decision U6): the risk-off de-risk check reads two legs, the S&P 500 trend (SPY below its
200-day average) and VIX (at or above its level). Each leg reads whatever bar the provider
returned last. A provider that serves a stale series (the last bar is a day or more behind
the session being judged) made a leg read CLEAR on yesterday's, or last week's, number, and
a quiet clear read is the one thing the de-risk check must not say on old data.

The rule (U6, zero tolerance against an existing anchor, no new constant):

* A leg is STALE when its last bar's ET session date is older than
  `data.previous_trading_day(today)`.
* A stale leg that `regime_read.read_regime` reads CLEAR is DROPPED: its effective input is
  None, so the regime reads it as UNREAD (never as clear).
* A stale leg that reads TRIPPED is KEPT, with a note to check today's value: arming on old
  data is the cautious direction, and a tripped leg may not be silently un-armed.
* An undated input (a frame without a DatetimeIndex, a VIX with no date) is never flagged.

Arming never changes: `exit_advisor.risk_off_regime(effective)[0]` equals
`risk_off_regime(raw)[0]` for every input. A clear leg contributes nothing to arming, so
dropping it cannot arm or disarm; a tripped leg is never dropped.

Pure: the clock is a parameter (`today`), no streamlit, no db, no network. Never raises: on
any error `regime_inputs` returns the raw inputs with an empty stale list, `sessions_old`
returns None, the text functions return None. Plain text only (no `$`, no `**`, no HTML).
"""
from __future__ import annotations

from datetime import date, datetime

from stock_analyzer import data
from stock_analyzer import protective_coverage
from stock_analyzer import regime_read
from stock_analyzer.constants import RISK_OFF_TREND_MA, RISK_OFF_VIX_LEVEL

_LEGS = ("spy", "vix")
_LEG_NAME = {"spy": "The S&P 500", "vix": "VIX"}
# Inside "check today's ...": the S&P 500 reads without its article ("today's S&P 500").
_LEG_TODAY = {"spy": "S&P 500", "vix": "VIX"}
_LEG_SHORT = {"spy": "S&P 500", "vix": "VIX"}
_ICON = "⚠ "


def _as_date(value):
    """A date from a date, datetime / Timestamp or ISO string; None when undated or bad."""
    try:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            return datetime.fromisoformat(value.strip()).date()
    except Exception:
        return None
    return None


def sessions_old(last_bar, today):
    """How many trading sessions the leg's last bar is behind the anchor, or None.

    None when `last_bar` is None (undated) or either date is unusable. 0 when the bar is at
    or after `data.previous_trading_day(today)` (fresh). Otherwise the number of sessions
    between the bar and that anchor (always at least 1). Never raises."""
    try:
        bar = _as_date(last_bar)
        now = _as_date(today)
        if bar is None or now is None:
            return None
        anchor = data.previous_trading_day(now)
        if bar >= anchor:
            return 0
        return data.trading_sessions_between(bar, anchor)
    except Exception:
        return None


def regime_inputs(spy_trend_df, vix_value, vix_last_bar, *, today,
                  trend_ma=RISK_OFF_TREND_MA, vix_threshold=RISK_OFF_VIX_LEVEL):
    """The regime's effective inputs, with a stale clear leg dropped.

    Returns {"spy": frame | None, "vix": float | None,
             "stale": [{"leg": "spy" | "vix", "last_bar": date, "sessions_old": int,
                        "kept": bool}]}.
    A stale CLEAR leg is dropped (effective None, kept False); a stale TRIPPED leg is kept
    (kept True); an already UNREAD or undated leg is left as it is and not listed. Never
    raises: on any error the raw inputs come back with an empty stale list."""
    raw = {"spy": spy_trend_df, "vix": vix_value, "stale": []}
    try:
        read = regime_read.read_regime(
            spy_trend_df, vix_value, trend_ma=trend_ma, vix_threshold=vix_threshold)
        out = {"spy": spy_trend_df, "vix": vix_value, "stale": []}
        legs = (
            ("spy", "trend", protective_coverage.last_bar_session(spy_trend_df)),
            ("vix", "vix", _as_date(vix_last_bar)),
        )
        for leg, key, last_bar in legs:
            state = read.get(key)
            if state not in (regime_read.CLEAR, regime_read.TRIPPED):
                continue
            age = sessions_old(last_bar, today)
            if not age:
                continue
            kept = state == regime_read.TRIPPED
            if not kept:
                out[leg] = None
            out["stale"].append(
                {"leg": leg, "last_bar": last_bar, "sessions_old": int(age), "kept": kept})
        return out
    except Exception:
        return raw


def _usable(stale) -> list:
    """The well-formed entries of `stale`; [] for anything else."""
    if not isinstance(stale, (list, tuple)):
        return []
    out = []
    for e in stale:
        try:
            if (isinstance(e, dict) and e.get("leg") in _LEGS
                    and isinstance(e.get("last_bar"), date)
                    and isinstance(e.get("sessions_old"), int)
                    and not isinstance(e.get("sessions_old"), bool)
                    and e["sessions_old"] >= 1):
                out.append(e)
        except Exception:
            continue
    return out


def _fmt_date(d) -> str:
    """'Wed Dec 2' (never %-d, which fails on Windows)."""
    return f"{d:%a %b} {d.day}"


def _sentence(e, icon: bool) -> str:
    n = e["sessions_old"]
    age = f"{n} trading session{'' if n == 1 else 's'} old"
    when = f"{_LEG_NAME[e['leg']]}'s last close is from {_fmt_date(e['last_bar'])} ({age})"
    if e.get("kept"):
        body = (f"{when} and reads risk-off: check today's {_LEG_TODAY[e['leg']]} before "
                "acting on a de-risk trim.")
    else:
        body = (f"{when}, so it isn't counted as clear today: the risk-off de-risk check "
                "treats it as unread.")
    return (_ICON if icon else "") + body


def note(stale, *, icon: bool = True):
    """One sentence per stale leg, joined with a space; None for an empty or bad list.

    `icon=False` drops the leading warning sign (for a surface that adds its own)."""
    try:
        good = _usable(stale)
        if not good:
            return None
        return " ".join(_sentence(e, icon) for e in good)
    except Exception:
        return None


def split(stale):
    """(dropped, kept): the well-formed stale entries, by whether the leg was dropped (a stale
    clear leg, read as unread) or kept (a stale tripped leg). ([], []) for anything else."""
    try:
        good = _usable(stale)
        return ([e for e in good if not e.get("kept")], [e for e in good if e.get("kept")])
    except Exception:
        return [], []


def kept_short(stale):
    """The header phrase for the KEPT legs only ("de-risk check read old VIX data"): the check
    ran and armed on a bar older than the previous trading session. None when no leg was kept."""
    try:
        kept = split(stale)[1]
        if not kept:
            return None
        names = [_LEG_SHORT[leg] for leg in _LEGS if any(e["leg"] == leg for e in kept)]
        return f"de-risk check read old {' and '.join(names)} data"
    except Exception:
        return None

"""Why the cron's book beta was unread (CronBetaUnreadAppReads, step 1: logging only).

The scan lane has logged ``watchlist: N held, a check couldn't run (beta_unknown: ...)``
while the app read the book beta the same day, and nothing in the log said why the cron
could not. `why` names the first cause in the cron's own path that explains an unread
beta, so the scan log can carry it. Pure and log-only: it reads the inputs, never changes
them, and no hold, size or payload decision key depends on it.

Deliberately NOT a `_GATE_FILES` member: it decides nothing.

  why(*, ctx_ok, ctx_reason, port_risk, risk_coverage, spy_present, beta_fit_result)
      None when the book beta WAS read (or the book is flat); else ONE plain-text clause.
"""
from __future__ import annotations

import math

from stock_analyzer.buy_check_state import beta_or_none
from stock_analyzer.constants import PORTFOLIO_RISK_MIN_DAYS

_FLAT_REASON = "no_holdings"          # `_build_context`'s reason for an empty book (a true zero)
_UNKNOWN = "an unknown cause"
_CHECK_FAILED = "an unknown cause (the cause check failed)"
_MAX_LEFT_OUT = 6                     # names listed before "and N more"


def _num(v) -> "float | None":
    """A finite number, else None (a bool is not a number)."""
    try:
        if v is None or isinstance(v, bool):
            return None
        f = float(v)
        return f if math.isfinite(f) else None
    except Exception:  # noqa: BLE001
        return None


def _pct(v) -> str:
    """'4.1%' for a number, '?%' for a missing one."""
    f = _num(v)
    return f"{f:.1f}%" if f is not None else "?%"


def _clean(s) -> str:
    """One line, no dollar sign (the clause is logged and may be echoed into markdown)."""
    return " ".join(str(s).replace("$", "").split())


def _unpriced_clause(info: dict) -> str:
    names = info.get("names")
    names_txt = ", ".join(_clean(n) for n in names) if isinstance(names, (list, tuple)) and names else "?"
    pct, combined = _num(info.get("pct")), _num(info.get("combined_pct"))
    share = f"{pct:.1f}% of the book" if pct is not None else "an unknown share of the book"
    if combined is not None:
        share += f" ({combined:.1f}% with the unmeasured ones)"
    return f"holdings without a price are {share}, over the unmeasured cap: {names_txt}"


def _coverage_clause(cov) -> str:
    if not isinstance(cov, dict):
        return "the book's return series couldn't be built (no coverage could be built)"
    state = _clean(cov.get("state")) if cov.get("state") is not None else "unknown"
    cap = _num(cov.get("max_unmeasured_pct"))
    cap_txt = f"{cap:.1f}%" if cap is not None else "?%"
    segs = [f"coverage {state}",
            f"unmeasured {_pct(cov.get('unmeasured_pct'))} vs the {cap_txt} cap"]
    left_parts = []
    left = cov.get("left_out")
    if isinstance(left, (list, tuple)):
        rows = [x for x in left if isinstance(x, dict)]
        for x in rows[:_MAX_LEFT_OUT]:
            left_parts.append(f"{_clean(x.get('ticker') or '?')} {_clean(x.get('reason') or '?')} "
                              f"{_pct(x.get('weight_pct'))}")
        if len(rows) > _MAX_LEFT_OUT:
            left_parts.append(f"and {len(rows) - _MAX_LEFT_OUT} more")
    late_parts = []
    late = cov.get("late_detail")
    if isinstance(late, (list, tuple)):
        rows = [x for x in late if isinstance(x, dict)]
        for x in rows[:_MAX_LEFT_OUT]:
            miss = _num(x.get("missing_returns"))
            miss_txt = ("missing ? returns" if miss is None else
                        f"missing {int(miss)} return" + ("" if int(miss) == 1 else "s"))
            late_parts.append(f"{_clean(x.get('ticker') or '?')} {_pct(x.get('weight_pct'))} "
                              f"({miss_txt})")
        if len(rows) > _MAX_LEFT_OUT:
            late_parts.append(f"and {len(rows) - _MAX_LEFT_OUT} more")
    days = _num(cov.get("averaged_over"))
    days_txt = None
    if days is not None and days > 0:
        n = int(days)
        days_txt = (f"only {n} usable days, {PORTFOLIO_RISK_MIN_DAYS} needed"
                    if n < PORTFOLIO_RISK_MIN_DAYS else f"averaged over {n} days")
    if left_parts:
        segs.append("left out: " + ", ".join(left_parts))
    if late_parts:
        segs.append("late start: " + ", ".join(late_parts))
    if days_txt:
        segs.append(days_txt)
    if not (left_parts or late_parts or days_txt):
        segs.append("left out: none")      # nothing named: say so rather than imply a cause
    return f"the book's return series couldn't be built ({'; '.join(segs)})"


def spy_read(spy) -> bool:
    """True when the S&P 500 6-month frame was read AND has rows (None or an empty frame is an
    unread history). Pure; never raises."""
    try:
        return spy is not None and not getattr(spy, "empty", False)
    except Exception:  # noqa: BLE001
        return False


def why(*, ctx_ok, ctx_reason, port_risk, risk_coverage, spy_present, beta_fit_result) -> "str | None":
    """One plain-text clause naming why the cron's book beta was unread, or None when it was
    read (``beta_fit_result["portfolio_beta"]`` is a finite beta) or the book is flat
    (``ctx_reason`` "no_holdings": an empty book has no beta to read). Checked in order:
    the book couldn't be built; `unpriced_share.beta_fit` blanked it; no book return series;
    no S&P 500 history; too few overlapping returns; a read book beta that the unpriced-share
    check lost; else unknown. `spy_read(frame)` is the one definition of "SPY was read".
    Never raises."""
    try:
        if ctx_reason == _FLAT_REASON:
            return None
        bf = beta_fit_result if isinstance(beta_fit_result, dict) else {}
        if beta_or_none(bf.get("portfolio_beta")) is not None:
            return None
        if not ctx_ok:
            reason = _clean(ctx_reason) if ctx_reason else ""
            return f"the book couldn't be built ({reason or 'unknown reason'})"
        info = bf.get("beta_unpriced")
        if isinstance(info, dict) and info:
            return _unpriced_clause(info)
        if port_risk is None:
            return _coverage_clause(risk_coverage)
        if not spy_present:
            return "the S&P 500 6-month history couldn't be read"
        pr_beta = port_risk.get("beta") if isinstance(port_risk, dict) else None
        read = beta_or_none(pr_beta)
        if read is None:
            cov = risk_coverage if isinstance(risk_coverage, dict) else {}
            got, need = _num(cov.get("window_returns")), _num(cov.get("min_returns"))
            got_txt = f"{int(got)}" if got is not None else "?"
            need_txt = f"{int(need)}" if need is not None else "?"
            return (f"the book has {got_txt} returns, but fewer than {need_txt} overlapped the "
                    "S&P 500, or the market had no variance")
        if bf.get("beta_unpriced") is None:
            return f"the book beta read {read:.2f} but the unpriced-share check failed"
        return _UNKNOWN
    except Exception:  # noqa: BLE001
        return _CHECK_FAILED

"""Factor tilt view: say which factor funds were not measured (YfBatchDropsTicker C2).

`app._fetch_factor_etf_returns_ok` skips a factor whose fund has no column in the batch
download, so `portfolio_intelligence.factor_tilt` never sees that factor and
`portfolio_tilt` simply has no key for it. The page then said "Your portfolio leans X"
among the factors that happened to come back. This view names the factors that were not
measured, for the page and for the LLM evidence line (`util.factor_tilt_evidence_line`).

A factor is "missing" only when the cache is a measured one and its `portfolio_tilt` has
no key for an expected factor. A factor that is present with a None value (fund read, no
usable correlation) is NOT missing: the heatmap already shows it blank. When
`portfolio_tilt` carries a key that is not an expected factor label (the cache is in a
different namespace than `FACTOR_ETF_TICKERS`), nothing can be said and the result is [].

Pure: no streamlit, no network, no clock. Nothing here raises.
"""
from __future__ import annotations

from stock_analyzer.constants import FACTOR_ETF_TICKERS
from stock_analyzer.util import _factor_tilt_state_and_values


def _expected(expected) -> list:
    return list(FACTOR_ETF_TICKERS) if expected is None else list(expected)


def missing_factors(cache, expected=None) -> list:
    """The expected factor labels (canonical order) absent from a measured cache's
    `portfolio_tilt`; [] unless the state is "measured". Never raises."""
    try:
        state, _valid = _factor_tilt_state_and_values(cache)
        if state != "measured":
            return []
        exp = _expected(expected)
        tilt = cache.get("portfolio_tilt")
        if not isinstance(tilt, dict) or any(k not in exp for k in tilt):
            return []
        return [f for f in exp if f not in tilt]
    except Exception:
        return []


def lean_text(cache):
    """Today's "Your portfolio leans X-tilted" sentence (markdown), or None when no factor
    has a usable reading. Never raises."""
    try:
        state, valid = _factor_tilt_state_and_values(cache)
        if state != "measured":
            return None
        dom = max(valid, key=lambda k: abs(valid[k]))
        return (f"Your portfolio leans **{dom}**-tilted "
                f"(weighted correlation **{valid[dom]:+.2f}**).")
    except Exception:
        return None


def _join(names) -> str:
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def missing_note(cache):
    """One caption naming the factors that were not measured, or None when none are
    missing. Never raises."""
    try:
        missing = missing_factors(cache)
        if not missing:
            return None
        _state, valid = _factor_tilt_state_and_values(cache)
        n_read = len(valid)
        if len(missing) == 1:
            return (f"{missing[0]} wasn't measured: its fund price couldn't be read this time, "
                    f"so the lean is among the {n_read} factors read.")
        return (f"{_join(missing)} weren't measured: their fund prices couldn't be read this "
                f"time, so the lean is among the {n_read} factors read.")
    except Exception:
        return None

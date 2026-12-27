"""WatchlistOfflineMislabel (docs/bug-register.md, owner screenshots 2026-12-01): the 📋
Watchlist folded three causes into one "Today's Brief offline ... Visit the Portfolio
page first" banner.  `watchlist_offline.decide` named the real cause; C4d deleted it with the
banner (the Watchlist no longer has a sector-overlap caution to be offline).
`analysis_context_note` is the 📈 Analysis Trade Plan's note.  Pure; no network, no DB, no streamlit."""
import pathlib

import pytest

from stock_analyzer import watchlist_offline as wo

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent

UNMEASURED = {"state": "unmeasured", "left_out": [], "unmeasured_pct": None,
              "max_unmeasured_pct": 10.0}
FULL = {"state": "full", "left_out": [], "unmeasured_pct": 0.0, "max_unmeasured_pct": 10.0}


def test_the_risk_advisor_legs_are_gone():
    # A6 C9a-1: the active-risk-alert caution on the Watchlist was deleted with its banner lines
    assert not hasattr(wo, "LINE_RISK_UNMEASURED") and not hasattr(wo, "LINE_RISK_ADVISOR")


@pytest.mark.parametrize("junk", [None, "x", 5, [], {}, object(), float("nan"), [None]])
def test_never_raises_on_garbage(junk):
    n = wo.analysis_context_note(port_risk=junk, risk_coverage=junk)
    assert n is None or isinstance(n, str)


def test_no_portfolio_page_wording_anywhere_in_the_module():
    src = (ROOT / "stock_analyzer" / "watchlist_offline.py").read_text(encoding="utf-8")
    assert "Portfolio page" not in src and "visit the Portfolio" not in src.lower()
    for n in (wo.analysis_context_note(port_risk=None, risk_coverage=UNMEASURED),
              wo.analysis_context_note(port_risk=None, risk_coverage=None)):
        assert "Portfolio page" not in n


# ── the Analysis Trade Plan note ─────────────────────────────────────────────
ANALYSIS_UNMEASURED = (
    "ℹ️ Portfolio risk can't be measured right now (see 🏠 Home's risk card), so the "
    "beta-envelope check on this Trade Plan can't run. The size/stop suggestions below are "
    "based on the stock alone, not on how it fits your existing book.")
ANALYSIS_OTHER = (
    "ℹ️ Portfolio context unavailable — open 🏠 Home first to enable beta-envelope checks on "
    "this Trade Plan. The size/stop suggestions below are based on the stock alone, not on "
    "how it fits your existing book.")


def test_analysis_note_none_when_port_risk_present():
    assert wo.analysis_context_note(port_risk={"beta": 1.1}, risk_coverage=UNMEASURED) is None
    assert wo.analysis_context_note(port_risk={"beta": 1.1}, risk_coverage=None) is None


def test_analysis_note_unmeasured():
    assert wo.analysis_context_note(port_risk=None, risk_coverage=UNMEASURED) == ANALYSIS_UNMEASURED


@pytest.mark.parametrize("cov", [None, FULL, {"state": "partial"}, {}, "x"])
def test_analysis_note_other(cov):
    assert wo.analysis_context_note(port_risk=None, risk_coverage=cov) == ANALYSIS_OTHER
    assert wo.analysis_context_note(port_risk={}, risk_coverage=cov) == ANALYSIS_OTHER

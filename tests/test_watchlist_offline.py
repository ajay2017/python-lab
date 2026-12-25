"""WatchlistOfflineMislabel (docs/bug-register.md, owner screenshots 2026-12-01): the 📋
Watchlist folded three causes into one "Today's Brief offline ... Visit the Portfolio
page first" banner.  `watchlist_offline.decide` names the real cause (plain text, the caller
escapes); A6 C9a-1 (owner U1 2026-12-24) deleted the risk-alert leg, so two causes remain:
the Brief failed, or Grow Today's sectors were unread.  `analysis_context_note` is the 📈
Analysis Trade Plan's matching note.  Pure; no network, no DB, no streamlit."""
import itertools
import json
import pathlib

import pytest

from stock_analyzer import watchlist_offline as wo

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent

BRIEF_LINE = ("Today's Brief couldn't be built — open 🏠 Home to rebuild it. Until it is, the "
              "sector-overlap caution on Ready to Enter can't run.")
SECTORS_LINE = ("Grow Today's sectors couldn't be read, so the sector-overlap caution on "
                "Ready to Enter can't run — open 🏠 Home to rebuild today's Brief.")
FOOTER = "The Watchlist still shows stock-level signals; only this cross-check is off."
TITLE_BRIEF = "⚠ Today's Brief offline"
TITLE_OTHER = "⚠ A Ready to Enter caution can't run"

UNMEASURED = {"state": "unmeasured", "left_out": [], "unmeasured_pct": None,
              "max_unmeasured_pct": 10.0}
FULL = {"state": "full", "left_out": [], "unmeasured_pct": 0.0, "max_unmeasured_pct": 10.0}


def _d(**kw):
    base = dict(brief_offline=False, grow_sectors=[])
    base.update(kw)
    return wo.decide(**base)


# ── nothing offline ──────────────────────────────────────────────────────────
def test_nothing_offline_is_none():
    assert _d() is None


def test_checked_clean_empty_list_is_not_offline():
    assert _d(grow_sectors=[]) is None


def test_populated_values_are_not_offline():
    assert _d(grow_sectors=["Technology"]) is None


# ── one cause at a time ──────────────────────────────────────────────────────
def test_brief_offline_only_the_brief_line():
    r = _d(brief_offline=True)
    assert r["title"] == TITLE_BRIEF
    assert r["lines"] == [BRIEF_LINE, FOOTER]


def test_brief_offline_explains_the_sectors_leg():
    # a failed Brief leaves the sectors cache None (LINE_BRIEF names that caution)
    r = _d(brief_offline=True, grow_sectors=None)
    assert r["title"] == TITLE_BRIEF
    assert r["lines"] == [BRIEF_LINE, FOOTER]
    assert SECTORS_LINE not in r["lines"]


def test_sectors_none_only():
    r = _d(grow_sectors=None)
    assert r["title"] == TITLE_OTHER
    assert r["lines"] == [SECTORS_LINE, FOOTER]


def test_the_risk_advisor_legs_are_gone():
    # A6 C9a-1: the active-risk-alert caution on the Watchlist was deleted with its banner lines
    assert not hasattr(wo, "LINE_RISK_UNMEASURED") and not hasattr(wo, "LINE_RISK_ADVISOR")
    assert "risk_high_alerts" not in wo.decide.__code__.co_varnames


# ── every combination ────────────────────────────────────────────────────────
@pytest.mark.parametrize("brief,sectors", list(itertools.product(
    [True, False], [None, [], ["Tech"]])))
def test_every_combination(brief, sectors):
    r = wo.decide(brief_offline=brief, grow_sectors=sectors)
    if not (brief or sectors is None):
        assert r is None
        return
    assert r["title"] == (TITLE_BRIEF if brief else TITLE_OTHER)
    assert r["lines"] == [BRIEF_LINE if brief else SECTORS_LINE, FOOTER]
    json.dumps(r)


# ── shape, safety, wording ───────────────────────────────────────────────────
def test_result_is_json_safe_plain_text_lines():
    r = _d(grow_sectors=None)
    assert json.loads(json.dumps(r)) == r
    assert set(r) == {"title", "lines"}
    assert all(isinstance(l, str) and l for l in r["lines"])
    for s in [r["title"], *r["lines"]]:
        assert "$" not in s and "**" not in s and "<" not in s


@pytest.mark.parametrize("junk", [None, "x", 5, [], {}, object(), float("nan"), [None]])
def test_never_raises_on_garbage(junk):
    r = wo.decide(brief_offline=junk, grow_sectors=junk)
    assert r is None or (isinstance(r["title"], str) and isinstance(r["lines"], list))
    json.dumps(r)
    n = wo.analysis_context_note(port_risk=junk, risk_coverage=junk)
    assert n is None or isinstance(n, str)


def test_no_portfolio_page_wording_anywhere_in_the_module():
    src = (ROOT / "stock_analyzer" / "watchlist_offline.py").read_text(encoding="utf-8")
    assert "Portfolio page" not in src and "visit the Portfolio" not in src.lower()
    for r in (_d(brief_offline=True), _d(grow_sectors=None)):
        assert "Portfolio page" not in json.dumps(r)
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

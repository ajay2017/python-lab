"""WatchlistOfflineMislabel (docs/bug-register.md, owner screenshots 2026-12-01): the 📋
Watchlist folded three causes into one "Today's Brief offline ... Visit the Portfolio
page first" banner.  `watchlist_offline.decide` names the real cause, one line per cause
(plain text, the caller escapes); `analysis_context_note` is the 📈 Analysis Trade Plan's
matching note.  Pure; no network, no DB, no streamlit."""
import itertools
import json
import pathlib

import pytest

from stock_analyzer import risk_window, watchlist_offline as wo

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent

BRIEF_LINE = ("Today's Brief couldn't be built — open 🏠 Home to rebuild it. Until it is, the "
              "sector-overlap caution on Ready to Enter can't run.")
SECTORS_LINE = ("Grow Today's sectors couldn't be read, so the sector-overlap caution on "
                "Ready to Enter can't run — open 🏠 Home to rebuild today's Brief.")
UNMEASURED_LINE = ("Portfolio risk can't be measured right now (see 🏠 Home's risk card), so "
                   "the active-risk-alert caution on Ready to Enter can't run.")
ADVISOR_LINE = ("The Risk Advisor couldn't run, so the active-risk-alert caution on Ready to "
                "Enter can't run — open 🏠 Home to retry.")
FOOTER = "The Watchlist still shows stock-level signals; only these cross-checks are off."
TITLE_BRIEF = "⚠ Today's Brief offline"
TITLE_OTHER = "⚠ Some Ready to Enter cautions can't run"

UNMEASURED = {"state": "unmeasured", "left_out": [], "unmeasured_pct": None,
              "max_unmeasured_pct": 10.0}
FULL = {"state": "full", "left_out": [], "unmeasured_pct": 0.0, "max_unmeasured_pct": 10.0}


def _d(**kw):
    base = dict(brief_offline=False, grow_sectors=[], risk_high_alerts=[], risk_coverage=FULL)
    base.update(kw)
    return wo.decide(**base)


# ── nothing offline ──────────────────────────────────────────────────────────
def test_nothing_offline_is_none():
    assert _d() is None


def test_checked_clean_empty_lists_are_not_offline():
    assert _d(grow_sectors=[], risk_high_alerts=[]) is None


def test_populated_values_are_not_offline():
    assert _d(grow_sectors=["Technology"], risk_high_alerts=["Beta high"]) is None


def test_unmeasured_coverage_alone_is_not_offline_while_alerts_ran():
    # coverage "unmeasured" with alerts present cannot happen live, but only a None
    # alerts cache trips the line: the coverage just picks the wording.
    assert _d(risk_coverage=UNMEASURED, risk_high_alerts=[]) is None


# ── one cause at a time ──────────────────────────────────────────────────────
def test_brief_offline_only_the_brief_line():
    r = _d(brief_offline=True)
    assert r["title"] == TITLE_BRIEF
    assert r["lines"] == [BRIEF_LINE, FOOTER]


def test_brief_offline_explains_the_sectors_leg_but_not_the_risk_leg():
    # a failed Brief leaves the sectors cache None (LINE_BRIEF names that caution), but the
    # risk-alert cache is published before the Brief runs: its own line is still checked.
    r = _d(brief_offline=True, grow_sectors=None, risk_high_alerts=None,
           risk_coverage=UNMEASURED)
    assert r["title"] == TITLE_BRIEF
    assert SECTORS_LINE not in r["lines"]
    assert r["lines"][0] == BRIEF_LINE
    assert r["lines"][1].startswith(UNMEASURED_LINE)
    assert r["lines"][-1] == FOOTER and len(r["lines"]) == 3


def test_brief_offline_with_alerts_checked_clean_has_no_risk_line():
    # the active-risk-alert caution still runs when the Brief failed
    for alerts in ([], ["Beta high"]):
        r = _d(brief_offline=True, grow_sectors=None, risk_high_alerts=alerts)
        assert r["lines"] == [BRIEF_LINE, FOOTER]
        assert "active-risk-alert" not in BRIEF_LINE


def test_brief_offline_with_alerts_none_unmeasured_names_the_unmeasured_book():
    r = _d(brief_offline=True, risk_high_alerts=None, risk_coverage=UNMEASURED)
    assert r["title"] == TITLE_BRIEF
    assert r["lines"][0] == BRIEF_LINE
    assert r["lines"][1].startswith(UNMEASURED_LINE)
    assert r["lines"][-1] == FOOTER


def test_brief_offline_with_alerts_none_and_measured_book_is_the_advisor_line():
    r = _d(brief_offline=True, risk_high_alerts=None, risk_coverage=FULL)
    assert r["lines"] == [BRIEF_LINE, ADVISOR_LINE, FOOTER]


def test_sectors_none_only():
    r = _d(grow_sectors=None)
    assert r["title"] == TITLE_OTHER
    assert r["lines"] == [SECTORS_LINE, FOOTER]


def test_risk_alerts_none_with_unmeasured_coverage_names_risk_not_the_brief():
    r = _d(risk_high_alerts=None, risk_coverage=UNMEASURED)
    assert r["title"] == TITLE_OTHER
    assert r["lines"][0].startswith(UNMEASURED_LINE)
    assert r["lines"][-1] == FOOTER
    joined = " ".join(r["lines"])
    assert "Brief" not in joined and "rebuild" not in joined


def test_unmeasured_line_carries_the_real_coverage_reason():
    cov = {"state": "unmeasured", "min_returns": 20, "max_unmeasured_pct": 10.0,
           "unmeasured_pct": 13.1,
           "left_out": [{"ticker": "ANT", "reason": "short_history", "n_returns": 7,
                         "weight_pct": 13.1}], "late_start": []}
    note = risk_window.coverage_note(cov)
    assert note and "ANT" in note
    r = _d(risk_high_alerts=None, risk_coverage=cov)
    assert r["lines"][0] == f"{UNMEASURED_LINE} {note}"


def test_unmeasured_without_a_dict_reason_has_no_reason():
    r = _d(risk_high_alerts=None, risk_coverage={"state": "unmeasured"})
    assert r["lines"][0].startswith(UNMEASURED_LINE)


def test_malformed_unmeasured_coverage_never_prints_the_generic_measured_without_note():
    # coverage_note falls back to "was measured without some holdings" on garbage, which
    # contradicts "can't be measured": the reason must be dropped, not appended.
    cov = {"state": "unmeasured", "min_returns": "x", "left_out": 5}
    r = _d(risk_high_alerts=None, risk_coverage=cov)
    assert r["lines"][0] == UNMEASURED_LINE


@pytest.mark.parametrize("cov", [None, FULL, {"state": "partial", "left_out": []}, {}, "x", 5])
def test_risk_alerts_none_otherwise_is_the_advisor_line(cov):
    r = _d(risk_high_alerts=None, risk_coverage=cov)
    assert r["title"] == TITLE_OTHER
    assert r["lines"] == [ADVISOR_LINE, FOOTER]


def test_two_causes_two_lines_in_order():
    r = _d(grow_sectors=None, risk_high_alerts=None, risk_coverage=UNMEASURED)
    assert r["lines"][0] == SECTORS_LINE
    assert r["lines"][1].startswith(UNMEASURED_LINE)
    assert r["lines"][2] == FOOTER and len(r["lines"]) == 3


# ── every combination ────────────────────────────────────────────────────────
@pytest.mark.parametrize("brief,sectors,alerts,cov", list(itertools.product(
    [True, False], [None, [], ["Tech"]], [None, [], ["x"]], [None, FULL, UNMEASURED])))
def test_every_combination(brief, sectors, alerts, cov):
    r = wo.decide(brief_offline=brief, grow_sectors=sectors, risk_high_alerts=alerts,
                  risk_coverage=cov)
    anything = brief or sectors is None or alerts is None
    if not anything:
        assert r is None
        return
    assert r["title"] == (TITLE_BRIEF if brief else TITLE_OTHER)
    assert r["lines"][-1] == FOOTER
    body = r["lines"][:-1]
    if brief:
        assert body[0] == BRIEF_LINE and SECTORS_LINE not in body
        risk = body[1:]
        assert len(risk) == (1 if alerts is None else 0)
        if alerts is None:
            assert risk[0].startswith(UNMEASURED_LINE if cov is UNMEASURED else ADVISOR_LINE)
        json.dumps(r)
        return
    assert (SECTORS_LINE in body) == (sectors is None)
    risk_lines = [l for l in body if "active-risk-alert caution" in l and "sector" not in l]
    assert len(risk_lines) == (1 if alerts is None else 0)
    assert len(body) == (sectors is None) + (alerts is None)
    json.dumps(r)


# ── shape, safety, wording ───────────────────────────────────────────────────
def test_result_is_json_safe_plain_text_lines():
    r = _d(grow_sectors=None, risk_high_alerts=None, risk_coverage=UNMEASURED)
    assert json.loads(json.dumps(r)) == r
    assert set(r) == {"title", "lines"}
    assert all(isinstance(l, str) and l for l in r["lines"])
    for s in [r["title"], *r["lines"]]:
        assert "$" not in s and "**" not in s and "<" not in s


@pytest.mark.parametrize("junk", [None, "x", 5, [], {}, object(), float("nan"), [None]])
def test_never_raises_on_garbage(junk):
    r = wo.decide(brief_offline=junk, grow_sectors=junk, risk_high_alerts=junk,
                  risk_coverage=junk)
    assert r is None or (isinstance(r["title"], str) and isinstance(r["lines"], list))
    json.dumps(r)
    n = wo.analysis_context_note(port_risk=junk, risk_coverage=junk)
    assert n is None or isinstance(n, str)


def test_never_raises_when_the_coverage_reader_raises(monkeypatch):
    def boom(_):
        raise RuntimeError("x")
    monkeypatch.setattr(risk_window, "coverage_note", boom)
    r = _d(risk_high_alerts=None, risk_coverage=UNMEASURED)
    assert r["lines"][0] == UNMEASURED_LINE


def test_no_portfolio_page_wording_anywhere_in_the_module():
    src = (ROOT / "stock_analyzer" / "watchlist_offline.py").read_text(encoding="utf-8")
    assert "Portfolio page" not in src and "visit the Portfolio" not in src.lower()
    for r in (_d(brief_offline=True), _d(grow_sectors=None),
              _d(risk_high_alerts=None, risk_coverage=UNMEASURED), _d(risk_high_alerts=None)):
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

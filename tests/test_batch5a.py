"""Batch 5a (decision-leak sweep 2026-11-28; docs/plans/batch5a-spec.md).

ThesisReevalNoEvidence (`thesis_advisor.evidence_is_empty` + the Re-evaluate refusal),
BrokenThesisDaily (both in-app thesis saves re-arm the broken-thesis read),
BrokerOnlySummaryDock (`home_dock_digest` carries the Robinhood-only count; 🧾 Summary
words it), PlaybookEmptySilent (`playbook_trend_view.empty_caption`) and
ReadoutDefsTidy (2)-(3) (the monthly log line and COUNT DISCIPLINE carry `withdrawn`).
Pure functions are tested at their boundaries; no test imports app.py, so its wiring is
pinned on the source text.
"""
from __future__ import annotations

import pathlib
from datetime import datetime

import pytest

from stock_analyzer import coord_freshness as cf
from stock_analyzer import home_dock_digest as hdd
from stock_analyzer import intelligence_report as ir
from stock_analyzer import playbook_trend_view as pv
from stock_analyzer import thesis_advisor as ta
from stock_analyzer.constants import (
    MACRO_LEGACY_TLT_RET_PCT,
    RISK_OFF_VIX_LEVEL,
    RISK_ON_VIX_LEVEL,
)
from stock_analyzer.macro import REGIME_FAVORED, detect_macro_regime_legacy
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")
_CRON = (ROOT / "cron_runner.py").read_text(encoding="utf-8")


# ── A. evidence_is_empty ─────────────────────────────────────────────────────

_EMPTY_EV = {"technical": {}, "fundamentals": {}, "news_headlines": []}
_NONE_EV = {   # what bundle_evidence returns for a bundle with nothing loaded
    "technical": {},
    "fundamentals": {"revenue_growth": None, "profit_margin": None, "earnings_trend": None},
    "news_headlines": [],
}


@pytest.mark.parametrize("ev", [
    None, "x", 3, [], {}, _EMPTY_EV, _NONE_EV,
    {"technical": None, "fundamentals": None, "news_headlines": None},
    {"technical": "up", "fundamentals": [1], "news_headlines": "headline"},
    {"technical": {"rsi": None, "above_sma50": None}, "fundamentals": {}, "news_headlines": []},
    # analyst consensus alone is not evidence
    {**_EMPTY_EV, "analyst_consensus": {"consensus_rating": "Buy"}},
])
def test_evidence_is_empty_true(ev):
    assert ta.evidence_is_empty(ev) is True


@pytest.mark.parametrize("ev", [
    {**_EMPTY_EV, "technical": {"rsi": 55.0}},
    {**_EMPTY_EV, "technical": {"above_sma50": False}},      # False is a reading, not absence
    {**_EMPTY_EV, "fundamentals": {"revenue_growth": 0.0}},  # so is 0.0
    {**_NONE_EV, "news_headlines": ["Earnings beat"]},
    {**_EMPTY_EV, "news_headlines": ["x"]},
])
def test_evidence_is_empty_false_when_any_leg_has_data(ev):
    assert ta.evidence_is_empty(ev) is False


def test_evidence_is_empty_never_raises_on_a_hostile_mapping():
    class Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("boom")
    assert ta.evidence_is_empty(Boom()) is True


def test_a_real_empty_bundle_is_empty_and_a_real_headline_bundle_is_not():
    assert ta.evidence_is_empty(ta.bundle_evidence({})) is True
    assert ta.evidence_is_empty(ta.bundle_evidence(
        {"headlines": [{"headline": "Big news"}]})) is False


# ── A/B. app.py wiring pins ──────────────────────────────────────────────────

def _reeval_segment() -> str:
    start = _APP.index('if st.button(f"Re-evaluate {_ticker}"')
    end = _APP.index("# ── Earnings checkpoint CTA (Phase 2)", start)
    return _APP[start:end]


def test_reevaluate_reads_last_held_data_through_get_or_offline_never_held_data():
    seg = _reeval_segment()
    assert '_get_or_offline(st.session_state, "_last_held_data")' in seg
    assert 'get("held_data"' not in _APP
    assert '["held_data"]' not in _APP


def test_reevaluate_refusal_precedes_the_llm_call_and_the_save():
    seg = _reeval_segment()
    gate = seg.index("_ev_empty = ")
    assert "_ta.evidence_is_empty(_ev)" in seg[gate:gate + 200]
    # the LLM call is skipped when the evidence is empty, and the refusal is the FIRST
    # branch of the chain that ends in the save, so nothing is saved
    call = seg.index("_result = None if (_ev_empty or _dup_blocked) else _ta.review_thesis(")
    refuse = seg.index("if _ev_empty:\n")
    assert (gate < call < refuse < seg.index("elif _dup_blocked:")
            < seg.index("_ai_db.save_thesis_review("))
    # the refusal is a plain-text warning, no `$`
    warn = seg[refuse:seg.index("elif _dup_blocked:")]
    assert "st.warning(" in warn and "No review run:" in warn and "$" not in warn
    assert "Open 🏠 Home first, " in warn


def test_both_in_app_thesis_saves_rearm_the_broken_thesis_read():
    pop = 'st.session_state.pop("_broken_thesis_tickers_date", None)'
    seg = _reeval_segment()
    # first site: the pop sits inside `if _saved:`
    assert seg.index("if _saved:") < seg.index(pop) < seg.index("st.success(f\"Review saved")
    # second site (the earnings checkpoint save)
    ck = _APP[_APP.index("elif _saved_ckpt:"):]
    ck = ck[:ck.index("st.rerun()")]
    assert pop in ck


# ── C. BrokerOnlySummaryDock ─────────────────────────────────────────────────

NOW = ET.localize(datetime(2026, 11, 30, 21, 0))
BUILT = ET.localize(datetime(2026, 11, 30, 20, 46))


def _view(state="clear", active=None, n_active=0):
    return {"state": state, "active": active if active is not None else [],
            "n_active": n_active}


def _dg(act="clear", n_act=0, **kw):
    d = {"built_at": BUILT.isoformat(), "act": act, "n_act": n_act,
         "notices_tier": None, "notices_headline": None}
    d.update(kw)
    return d


# A6 C3: the dock line reads Home's memo state against the live book; these digest-line tests
# describe a digest read against a CURRENT book, so they pass one.
_CURRENT = {"state": "current", "touched": frozenset(), "sold": frozenset(),
            "built_at": BUILT.isoformat()}


def _dl(digest, freshness, now, **kw):
    kw.setdefault("book", _CURRENT)
    return hdd.digest_line(digest, freshness, now, **kw)


@pytest.mark.parametrize("n", [0, 1, 2, None])
def test_build_digest_stores_the_count_or_none(n):
    d = hdd.build_digest(_view(), None, None, "x", broker_only_n=n)
    assert d["broker_only_n"] == n


@pytest.mark.parametrize("bad", ["2", 2.0, True, [], {}])
def test_build_digest_a_non_int_count_is_none(bad):
    assert hdd.build_digest(_view(), None, None, "x", broker_only_n=bad)["broker_only_n"] is None


def test_build_digest_default_is_none_not_zero():
    assert hdd.build_digest(_view(), None, None, "x")["broker_only_n"] is None


def test_digest_line_clear_with_robinhood_only_positions_is_a_warning_not_all_clear():
    for n, word in ((1, "1 Robinhood position not protected"),
                    (2, "2 Robinhood positions not protected")):
        out = _dl(_dg(broker_only_n=n), cf.FRESH, NOW)
        assert out["text"] == f"🏠 Home at 8:46 PM ET: ⚠️ {word} · no notices"
        assert out["tier"] == "warning"
        assert "nothing to act on" not in out["text"]


@pytest.mark.parametrize("n", [0, None])
def test_digest_line_zero_or_unchecked_reads_as_before(n):
    out = _dl(_dg(broker_only_n=n), cf.FRESH, NOW)
    assert out["text"] == "🏠 Home at 8:46 PM ET: ✅ nothing to act on · no notices"
    assert out["tier"] == "info"


def test_digest_line_legacy_digest_without_the_key_reads_as_before():
    out = _dl(_dg(), cf.FRESH, NOW)
    assert "✅ nothing to act on" in out["text"] and out["tier"] == "info"


@pytest.mark.parametrize("junk", ["2", 2.5, True, None])
def test_digest_line_non_int_count_is_ignored(junk):
    out = _dl(_dg(broker_only_n=junk), cf.FRESH, NOW)
    assert "✅ nothing to act on" in out["text"]


def test_digest_line_derisk_unchecked_keeps_precedence_over_robinhood_only():
    out = _dl(_dg(risk_off_unchecked=True, broker_only_n=2), cf.FRESH, NOW)
    assert "⚠️ de-risk check couldn't run" in out["text"]
    assert "Robinhood" not in out["text"]
    assert out["tier"] == "warning"


def test_digest_line_act_offline_and_no_holdings_unchanged_by_the_count():
    act = _dl(_dg(act="act", n_act=3, broker_only_n=2), cf.FRESH, NOW)
    assert "🔴 3 Act Today" in act["text"] and "Robinhood" not in act["text"]
    assert act["tier"] == "error"
    off = _dl(_dg(act="offline", n_act=None, broker_only_n=2), cf.FRESH, NOW)
    assert "NOT checked" in off["text"] and "Robinhood" not in off["text"]
    nh = _dl(_dg(act="no_holdings", n_act=None, broker_only_n=2), cf.FRESH, NOW)
    assert "no holdings yet" in nh["text"] and "Robinhood" not in nh["text"]


def test_digest_line_stale_stamp_beside_a_current_book_never_prints_the_count():
    # A6 C3: the "may be out of date" caveat is gone; a STALE stamp with a CURRENT memo reads as
    # "can't be matched" (the Robinhood-only count isn't printed beside it).
    out = _dl(_dg(broker_only_n=1), cf.STALE, NOW)
    assert "can't be matched to your current holdings" in out["text"]
    assert "Robinhood" not in out["text"] and "may be out of date" not in out["text"]


def test_summary_broker_note_texts():
    assert hdd.summary_broker_note(_dg(broker_only_n=1)) == (
        "No trade calls today, but 1 Robinhood position isn't protected (see 🏠 Home).")
    assert hdd.summary_broker_note(_dg(broker_only_n=3)) == (
        "No trade calls today, but 3 Robinhood positions aren't protected (see 🏠 Home).")


@pytest.mark.parametrize("digest", [
    None, "x", [], {}, _dg(), _dg(broker_only_n=0), _dg(broker_only_n=None),
    _dg(broker_only_n=-1), _dg(broker_only_n="2"), _dg(broker_only_n=True),
])
def test_summary_broker_note_none_when_absent_zero_or_unreadable(digest):
    assert hdd.summary_broker_note(digest) is None


def test_home_publishes_the_count_from_the_same_bq_map_it_worded():
    assert "broker_only_n=None) -> None:" in _APP
    assert "broker_only_n=broker_only_n," in _APP
    seg = _APP[_APP.index("    _publish_home_dock_digest(\n        _act_view,"):]
    seg = seg[:seg.index("\n    )\n") + 4]
    assert "broker_only_n=(len(broker_qty_check.unprotected(_bq_map))" in seg
    assert "if isinstance(_bq_map, dict) else None" in seg


def test_summary_words_the_no_trade_day_and_risk_off_text_keeps_precedence():
    seg = _APP[_APP.index("_sm_bo_note = ("):]
    seg = seg[:seg.index("elif not _sm_act_bucket:")]
    assert "home_dock_digest.summary_broker_note(" in seg
    assert '_get_or_offline(st.session_state, "_home_dock_digest")' in seg
    assert "None if (_sm_act_bucket or _sm_ro_text)" in seg
    # the risk-off branch comes first, then the Robinhood-only warning, then the green box
    assert seg.index("if not _sm_act_bucket and _sm_ro_text:") < seg.index("elif _sm_bo_note:")
    assert 'st.warning("⚠️ " + _sm_bo_note)' in seg


# ── D. PlaybookEmptySilent ───────────────────────────────────────────────────

def test_empty_caption_uses_the_constants():
    text = pv.empty_caption()
    assert text == (
        f"The playbook favours no sectors in a neutral market (VIX between "
        f"{RISK_ON_VIX_LEVEL:g} and {RISK_OFF_VIX_LEVEL:g}, and long bonds (TLT) within "
        f"±{MACRO_LEGACY_TLT_RET_PCT:g}% over 3 months), so there's nothing to set "
        f"against the trend today.")
    assert "$" not in text and "**" not in text


def test_the_map_is_empty_exactly_for_the_neutral_regime_the_caption_describes():
    empty = [k for k, v in REGIME_FAVORED.items()
             if not v["overweight"] and not v["underweight"]]
    assert empty == ["neutral"]
    # the caption's conditions are exactly detect_macro_regime_legacy's neutral ones
    t, mid = MACRO_LEGACY_TLT_RET_PCT, (RISK_ON_VIX_LEVEL + RISK_OFF_VIX_LEVEL) / 2
    for tlt in (-t, 0.0, t):                         # the +/- bound itself is inside
        assert detect_macro_regime_legacy(tlt, 0.0, mid)["combined"] == "neutral"
    assert detect_macro_regime_legacy(t + 0.1, 0.0, mid)["combined"] != "neutral"
    assert detect_macro_regime_legacy(-t - 0.1, 0.0, mid)["combined"] != "neutral"
    assert detect_macro_regime_legacy(0.0, 0.0, RISK_OFF_VIX_LEVEL)["combined"] != "neutral"
    assert detect_macro_regime_legacy(0.0, 0.0, RISK_ON_VIX_LEVEL)["combined"] != "neutral"


def test_playbook_render_says_so_when_there_are_no_rows():
    seg = _APP[_APP.index("def _render_playbook_vs_trend("):]
    seg = seg[:seg.index("# ── Factor-proxy ETF daily returns")]
    assert "    else:\n" in seg and "st.caption(_pv.empty_caption())" in seg
    assert seg.index("    if _rows:\n") < seg.index("st.caption(_pv.empty_caption())") \
        < seg.index("_pb1, _pb2 = st.columns(2)")


# ── E. ReadoutDefsTidy (2) + (3) ─────────────────────────────────────────────

def test_monthly_cron_log_line_carries_withdrawn():
    seg = _CRON[_CRON.index('_log(f"monthly: {package[\'n_surfaced\']} name(s)'):]
    seg = seg[:seg.index("rule=v")]
    assert "withdrawn={package.get('n_withdrawn', 0)}" in seg
    assert seg.index("unknown=") < seg.index("withdrawn=") < seg.index("graded=")


def _pkg(**kw):
    p = {
        "period_start": "2026-11-01", "period_end": "2026-11-30",
        "n_surfaced": 10, "n_total": 10, "n_acted": 6, "n_missed": 4,
        "n_open": 0, "n_unknown": 0, "open_names": [], "unknown_names": [],
        "action_rate": 60.0, "q0_ready": True, "min_graded": 5,
        "avg_acted_pct": 5.0, "avg_missed_pct": -1.0,
        "avg_acted_alpha": 3.0, "avg_missed_alpha": -2.0,
        "missed_alpha": -5.0, "best": None, "worst": None,
        "band_rows": [], "verdict_rows": [], "weekly_trajectory": [],
    }
    p.update(kw)
    return p


def test_count_discipline_without_withdrawn_is_unchanged():
    for kw in ({}, {"n_withdrawn": 0}):
        text = ir._format_prompt(_pkg(**kw))
        assert ("surfaced = 10, acted on = 6, not acted on = 4, still open = 0, "
                "not judged = 0.") in text
        assert "withdrawn the same day = " not in text


def test_prose_count_sentence_names_withdrawn_only_when_there_are_some():
    # Batch5aTidy (3), R6 C10: the prose sentence above COUNT DISCIPLINE names the
    # withdrawn names too, so its numbers sum to surfaced; with none it is unchanged.
    text = ir._format_prompt(_pkg(n_surfaced=12, n_withdrawn=2))
    assert ("0 not judged; 2 withdrawn the same day (neither acted on nor skipped). "
            "Every count here") in text
    for kw in ({}, {"n_withdrawn": 0}):
        text = ir._format_prompt(_pkg(**kw))
        assert "0 not judged. Every count here" in text
        assert "(neither acted on nor skipped)" not in text


def test_count_discipline_adds_withdrawn_and_the_counts_sum_to_surfaced():
    package = _pkg(n_surfaced=12, n_total=10, n_withdrawn=2,
                   withdrawn_names=[{"ticker": "AAA"}, {"ticker": "BBB"}])
    text = ir._format_prompt(package)
    assert ("surfaced = 12, acted on = 6, not acted on = 4, still open = 0, "
            "not judged = 0, withdrawn the same day = 2.") in text
    assert (package["n_acted"] + package["n_missed"] + package["n_open"]
            + package["n_unknown"] + package["n_withdrawn"]) == package["n_surfaced"]

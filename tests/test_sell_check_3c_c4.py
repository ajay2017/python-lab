"""Sell-check batch 3C, chunks C4a + C4b (spec docs/plans/sell-check-unread-3c.md).

C4a: `stock_analyzer/sell_check_notice.py` decides which of today's sell checks couldn't
fully run (the de-risk check, the depth-only deterioration check) and words the Home
header / warnings, the Summary lines, the Signals head and the AI snapshot lines;
`risk_off_check.derisk_unchecked` gains a "short"; the "VIX unread and the S&P too short"
case gets its own wording.

C4b (DetSpyFail-Home): Home reads the S&P 500 6-month / 1-year history through a guard
(try -> None, outside the st.cache_data function), so a failed Yahoo read runs the
deterioration check depth-only and says so, instead of crashing Home or taking the Brief
offline. The Brief result carries `deterioration_basis`; the memo signature carries it.

app.py is never imported: its wiring is pinned by AST / source. No network, no DB.
"""
from __future__ import annotations

import ast
import pathlib
from datetime import date

import pandas as pd
import pytest

from stock_analyzer import daily_briefing as db
from stock_analyzer import exit_advisor
from stock_analyzer import home_dock_digest as hdd
from stock_analyzer import protective_coverage as pc
from stock_analyzer import regime_read
from stock_analyzer import risk_off_check
from stock_analyzer import sell_check_notice as scn
from stock_analyzer.constants import (
    REL_STRENGTH_LOOKBACK_DAYS,
    RISK_OFF_TREND_MA,
    RISK_OFF_VIX_LEVEL,
)
from tests._ast_cache import shared_tree
from tests.conftest import make_port_df

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")

_N = RISK_OFF_TREND_MA
_T = RISK_OFF_VIX_LEVEL
_BARS = REL_STRENGTH_LOOKBACK_DAYS

_DEPTH_TEXT = pc.email_lines(None, lane="premarket", deterioration_basis="depth_only")[0]
_RO_TEXT = "Risk-off de-risk check couldn't run: nothing to go on."


def _frame(n, last=100.0):
    return pd.DataFrame({"Close": [100.0] * (n - 1) + [last]})


def _rising(n):
    return pd.DataFrame({"Close": [100.0 + i for i in range(n)]})


def _falling(n):
    return pd.DataFrame({"Close": [200.0 - i for i in range(n)]})


# ═════════════════════ C4b: the deterioration basis boundary ════════════════════════
def test_basis_none_and_short_frames_are_depth_only_and_the_lookback_plus_one_is_full():
    assert pc.deterioration_basis(None) == "depth_only"
    assert pc.deterioration_basis(_frame(20)) == "depth_only"
    assert pc.deterioration_basis(_frame(_BARS)) == "depth_only"        # needs lookback + 1 bars
    assert pc.deterioration_basis(_frame(_BARS + 1)) == "full"
    assert _BARS == 20                                                   # the plan's 20 / 21 cases
    assert pc.deterioration_basis(_frame(21)) == "full"


def _book():
    return make_port_df([{"ticker": "AAA", "weight": 10.0, "sector": "Tech",
                          "shares": 10, "price": 100.0, "market_value": 10_000.0,
                          "score": 70.0}])


def _brief(**kw):
    args = dict(port_df=_book(), alert_list=[], risk_recs=[], news_items=[],
                macro_events=[], held_data={}, scanner_results=None,
                portfolio_value=100_000.0, today=date(2026, 12, 3),
                market_context={"tone": "bull"})
    args.update(kw)
    return db.build_daily_briefing(**args)


def test_brief_accepts_none_spy_frames_and_reports_depth_only():
    b = _brief(spy_df=None, spy_trend_df=None, vix_level=None)
    assert b["deterioration_basis"] == "depth_only"


def test_brief_without_a_spy_argument_is_depth_only_and_a_21_bar_frame_is_full():
    assert _brief()["deterioration_basis"] == "depth_only"
    assert _brief(spy_df=_frame(20))["deterioration_basis"] == "depth_only"
    assert _brief(spy_df=_frame(21))["deterioration_basis"] == "full"


def test_brief_with_a_failed_spy_read_still_builds_the_other_sell_calls():
    # the whole point of the guard: no spy leg must never take the Brief down
    b = _brief(spy_df=None, spy_trend_df=None, vix_level=None,
               fragility={"severity": "caution"})
    assert isinstance(b["act_today"], list)
    assert "risk_off_unchecked" in b


def test_brief_risk_off_unchecked_carries_a_short():
    b = _brief(spy_trend_df=None, vix_level=None, fragility={"severity": "caution"})
    ro = b["risk_off_unchecked"]
    assert ro["kind"] == "regime_unread" and ro["short"] == "de-risk check couldn't run"


# ═════════════════════ C4a: risk_off_check "short" ═════════════════════════════════
def test_short_one_leg_unread_is_couldnt_fully_run():
    r = risk_off_check.derisk_unchecked({"severity": "caution"}, _rising(_N), None)
    assert r["kind"] == "regime_unread"
    assert r["short"] == "de-risk check couldn't fully run"
    r = risk_off_check.derisk_unchecked({"severity": "fragile"}, None, _T - 5)
    assert r["short"] == "de-risk check couldn't fully run"


def test_short_both_legs_unread_is_couldnt_run():
    r = risk_off_check.derisk_unchecked({"severity": "caution"}, None, None)
    assert r["kind"] == "regime_unread" and r["short"] == "de-risk check couldn't run"


def test_short_beta_unmeasured_and_both_unread_kinds_are_couldnt_run():
    r = risk_off_check.derisk_unchecked(None, _falling(_N), _T - 5)
    assert r["kind"] == "beta_unmeasured" and r["short"] == "de-risk check couldn't run"
    r = risk_off_check.derisk_unchecked(None, None, None)
    assert r["kind"] == "both_unread" and r["short"] == "de-risk check couldn't run"


def test_short_on_the_failed_read_path_is_couldnt_run():
    class _Boom:
        def get(self, *_a, **_k):
            raise RuntimeError("boom")
    r = risk_off_check.derisk_unchecked(_Boom(), None, None)
    assert r["kind"] == "both_unread" and r["short"] == "de-risk check couldn't run"


def test_short_is_additive_the_text_and_reasons_keys_are_unchanged():
    r = risk_off_check.derisk_unchecked({"severity": "caution"}, _rising(_N), None)
    assert set(r) == {"kind", "reasons", "text", "short"}


_SPY_GRID = {
    "none": None, "short": _frame(_N - 1), "199": _frame(199),
    "rising": _rising(_N), "falling": _falling(_N),
}
_VIX_GRID = {"none": None, "calm": _T - 5.0, "at": _T, "high": _T + 5.0}


@pytest.mark.parametrize("spy_name", list(_SPY_GRID))
@pytest.mark.parametrize("vix_name", list(_VIX_GRID))
@pytest.mark.parametrize("sev", ["calm", "caution", "fragile", None])
def test_arming_is_unchanged_on_the_spy_by_vix_grid(spy_name, vix_name, sev):
    spy, vix = _SPY_GRID[spy_name], _VIX_GRID[vix_name]
    armed, _ = exit_advisor.risk_off_regime(
        spy, vix, trend_ma=_N, vix_threshold=_T)
    read = regime_read.read_regime(spy, vix)
    assert (read["state"] == "risk_off") == armed          # the arming rule, untouched
    out = risk_off_check.derisk_unchecked({"severity": sev} if sev else None, spy, vix)
    if sev == "calm":
        assert out is None
    elif sev in ("caution", "fragile") and read["state"] in ("risk_off", "calm"):
        assert out is None                                  # the check ran
    else:
        # an unread leg or an unmeasured book: disclosed, and always with a short
        if read["state"] == "calm":
            assert out is None
        else:
            assert out is not None and out["short"] in (
                "de-risk check couldn't run", "de-risk check couldn't fully run")


# ═════════════════════ C4a: wording (3), the short-history case ═════════════════════
def test_vix_unread_with_a_199_bar_spy_gets_the_new_display_line_never_neither():
    read = regime_read.read_regime(_frame(199), None)
    assert read["trend_unread_why"] == "short_history"
    line = regime_read.display_line(read)
    assert line == (
        f"⚠ VIX couldn't be read and the S&P 500's history was too short for the {_N}-day "
        "check this session, so the market regime is unknown. The book half of this "
        "posture is shown; no risk-off action is armed on missing data.")
    assert "Neither" not in line and "neither" not in line


def test_both_unread_no_data_keeps_the_old_display_line():
    line = regime_read.display_line(regime_read.read_regime(None, None))
    assert line.startswith("⚠ Neither VIX nor the S&P 500's 1-year history could be read")


def test_unread_phrase_short_history_with_vix_unread():
    read = regime_read.read_regime(_frame(199), None)
    assert regime_read.unread_phrase(read) == "neither VIX nor a long enough S&P 500 history"
    # unchanged cases
    assert regime_read.unread_phrase(regime_read.read_regime(None, None)) == (
        "neither VIX nor the S&P 500's 1-year history")
    assert regime_read.unread_phrase(regime_read.read_regime(_frame(199), 18.0)) == (
        "the S&P 500's 1-year history")
    assert regime_read.unread_phrase(regime_read.read_regime(_rising(_N), None)) == "VIX"
    assert regime_read.unread_phrase(regime_read.read_regime(_rising(_N), 18.0)) is None


@pytest.mark.parametrize("sev,book", [("caution", "more volatile than the market"),
                                       ("fragile", "would fall outsized in a routine pullback")])
def test_regime_unread_text_vix_unread_and_spy_short(sev, book):
    r = risk_off_check.derisk_unchecked({"severity": sev}, _frame(199), None)
    assert r["kind"] == "regime_unread"
    assert r["text"] == (
        "Risk-off de-risk check couldn't run: VIX couldn't be read and the S&P 500's "
        f"history was too short for the {_N}-day check today, so the market regime is "
        f"unknown. Your book is {book}, so either signal (VIX at {_T:g} or more, or the "
        f"S&P 500 below its {_N}-day average) would have armed a de-risk trim. "
        "Review your highest-beta holdings yourself before adding risk.")
    assert "Neither" not in r["text"] and "neither" not in r["text"]
    assert r["short"] == "de-risk check couldn't run"


def test_both_unread_text_vix_unread_and_spy_short_never_says_the_one_year_history():
    r = risk_off_check.derisk_unchecked(None, _frame(199), None)
    assert r["kind"] == "both_unread"
    assert "neither VIX nor a long enough S&P 500 history could be read" in r["text"]
    assert "1-year" not in r["text"]


def test_no_data_both_unread_wording_is_unchanged():
    r = risk_off_check.derisk_unchecked({"severity": "caution"}, None, None)
    assert r["text"].startswith(
        "Risk-off de-risk check couldn't run: neither VIX nor the S&P 500's "
        "1-year history could be read today")


# ═════════════════════ C4a: sell_check_notice.items ═════════════════════════════════
def test_items_none_when_the_brief_is_not_a_dict():
    for junk in (None, [], "x", 5):
        assert scn.items(junk) is None


def test_items_empty_for_a_clean_brief_and_for_a_legacy_brief_without_the_keys():
    assert scn.items({}) == []
    assert scn.items({"risk_off_unchecked": None, "deterioration_basis": "full"}) == []
    # a legacy memoised Brief has neither key: nothing to say, never a crash
    assert scn.items({"act_today": []}) == []


def test_items_depth_only_item_reuses_the_email_wording_verbatim():
    (it,) = scn.items({"deterioration_basis": "depth_only"})
    assert it == {"kind": "deterioration_depth_only",
                  "short": "exit check couldn't fully run", "text": _DEPTH_TEXT}


def test_items_risk_off_item_reads_the_short_and_text():
    ro = {"kind": "regime_unread", "reasons": [], "text": _RO_TEXT,
          "short": "de-risk check couldn't fully run"}
    (it,) = scn.items({"risk_off_unchecked": ro})
    assert it == {"kind": "risk_off", "short": "de-risk check couldn't fully run",
                  "text": _RO_TEXT}


def test_items_legacy_risk_off_dict_without_short_reads_couldnt_run():
    (it,) = scn.items({"risk_off_unchecked": {"kind": "regime_unread", "text": _RO_TEXT}})
    assert it["short"] == "de-risk check couldn't run"
    # an empty or non-string short is no short
    for bad in ("", None, 5):
        (it,) = scn.items({"risk_off_unchecked": {"text": _RO_TEXT, "short": bad}})
        assert it["short"] == "de-risk check couldn't run"


def test_items_ignores_a_risk_off_dict_with_no_text_and_a_non_dict():
    assert scn.items({"risk_off_unchecked": {"kind": "x", "text": ""}}) == []
    assert scn.items({"risk_off_unchecked": "junk"}) == []
    assert scn.items({"risk_off_unchecked": True}) == []


def test_items_order_is_depth_only_then_risk_off():
    got = scn.items({"deterioration_basis": "depth_only",
                     "risk_off_unchecked": {"text": _RO_TEXT}})
    assert [i["kind"] for i in got] == ["deterioration_depth_only", "risk_off"]


def test_items_full_basis_is_no_item_only_depth_only_counts():
    for basis in ("full", None, "", "other", 5):
        assert scn.items({"deterioration_basis": basis}) == []


# ═════════════════════ C4a: the header short ════════════════════════════════════════
def _two():
    return scn.items({"deterioration_basis": "depth_only",
                      "risk_off_unchecked": {"text": _RO_TEXT}})


def test_header_short_one_item_is_its_short():
    assert scn.header_short(scn.items({"deterioration_basis": "depth_only"})) == (
        "exit check couldn't fully run")
    assert scn.header_short(scn.items({"risk_off_unchecked": {"text": _RO_TEXT}})) == (
        "de-risk check couldn't run")


def test_header_short_two_items_count_them():
    assert scn.header_short(_two()) == "2 sell checks couldn't fully run"


def test_header_short_is_none_for_no_items_and_for_junk():
    assert scn.header_short([]) is None
    assert scn.header_short(None) is None
    assert scn.header_short("junk") is None


def test_heading_capitalises_the_short():
    assert scn.heading(scn.items({"risk_off_unchecked": {"text": _RO_TEXT}})) == (
        "De-risk check couldn't run")
    assert scn.heading(_two()) == "2 sell checks couldn't fully run"
    assert scn.heading([]) is None and scn.heading(None) is None


# ═════════════════════ C4a: Home warnings, Summary, no-trade caption ═════════════════
def test_warning_lines_one_per_item_in_order():
    assert scn.warning_lines(_two()) == ["⚠️ " + _DEPTH_TEXT, "⚠️ " + _RO_TEXT]
    assert scn.warning_lines(None) == [] and scn.warning_lines([]) == []


def test_summary_lines_with_an_act_item_are_just_the_warning_text():
    assert scn.summary_lines(_two(), True) == ["⚠️ " + _DEPTH_TEXT, "⚠️ " + _RO_TEXT]


def test_summary_lines_without_an_act_item_say_not_an_all_clear_once_first():
    got = scn.summary_lines(_two(), False)
    assert got == ["⚠️ No trade calls today, but this is not an all-clear: " + _DEPTH_TEXT,
                   "⚠️ " + _RO_TEXT]


def test_summary_lines_risk_off_only_is_byte_identical_to_the_pre_c4_text():
    items = scn.items({"risk_off_unchecked": {"text": _RO_TEXT}})
    assert scn.summary_lines(items, False) == [
        "⚠️ No trade calls today, but this is not an all-clear: " + _RO_TEXT]
    assert scn.summary_lines(items, True) == ["⚠️ " + _RO_TEXT]


def test_summary_lines_empty_for_no_items_or_junk():
    assert scn.summary_lines([], False) == [] and scn.summary_lines(None, True) == []


def test_no_trade_caption_names_the_check_and_is_none_without_items():
    one = scn.items({"deterioration_basis": "depth_only"})
    assert scn.no_trade_caption(one) == (
        "No trade calls today, but this is not an all-clear: the exit check "
        "couldn't fully run (see above).")
    assert scn.no_trade_caption(_two()) == (
        "No trade calls today, but this is not an all-clear: 2 sell checks "
        "couldn't fully run (see above).")
    assert scn.no_trade_caption([]) is None and scn.no_trade_caption(None) is None


# ═════════════════════ C4a: Signals head (U7) and snapshot lines ═════════════════════
_CLEAR = {"kind": "clear", "text": "✅ Portfolio is well-balanced", "note": None}


def test_signals_head_clear_becomes_unchecked_only_when_the_brief_is_ok():
    one = scn.items({"deterioration_basis": "depth_only"})
    got = scn.signals_head(_CLEAR, one, "ok")
    assert got["kind"] == "unchecked"
    assert got["text"] == (
        "⚠️ No signal-driven actions, but this is not an all-clear: today's Brief says "
        "the exit check couldn't fully run (see 🏠 Home).")
    assert got["note"] is None
    got2 = scn.signals_head(_CLEAR, _two(), "ok")
    assert got2["text"] == (
        "⚠️ No signal-driven actions, but this is not an all-clear: today's Brief says "
        "2 sell checks couldn't fully run (see 🏠 Home).")


@pytest.mark.parametrize("state", ["offline", "not_built", "", None])
def test_signals_head_unchanged_unless_the_brief_state_is_ok(state):
    assert scn.signals_head(_CLEAR, _two(), state) is _CLEAR


@pytest.mark.parametrize("kind", ["act", "attention", "resolved", "none", "offline", "act_elsewhere"])
def test_signals_head_act_attention_and_the_rest_are_unchanged(kind):
    head = {"kind": kind, "text": "t", "note": "n"}
    assert scn.signals_head(head, _two(), "ok") is head


def test_signals_head_no_items_or_junk_is_unchanged():
    assert scn.signals_head(_CLEAR, [], "ok") is _CLEAR
    assert scn.signals_head(_CLEAR, None, "ok") is _CLEAR
    assert scn.signals_head(None, _two(), "ok") is None


def test_snapshot_lines_block_and_empty():
    assert scn.snapshot_lines([]) == [] and scn.snapshot_lines(None) == []
    assert scn.snapshot_lines(_two()) == [
        "Sell checks that couldn't run today (say this in the narrative; today is not "
        "an all-clear):",
        "- " + _DEPTH_TEXT, "- " + _RO_TEXT]


def test_module_text_has_no_dollar_or_bold_markers():
    blobs = scn.warning_lines(_two()) + scn.summary_lines(_two(), False) + scn.snapshot_lines(_two())
    blobs += [scn.header_short(_two()), scn.no_trade_caption(_two()),
              scn.signals_head(_CLEAR, _two(), "ok")["text"]]
    for b in blobs:
        assert "$" not in b and "**" not in b


# ═════════════════════ C4b: the dock digest ═════════════════════════════════════════
_ACT_CLEAR = {"state": "clear", "active": [], "n_active": 0}


def _digest(**kw):
    return hdd.build_digest(_ACT_CLEAR, {"tier": "info"}, "no notices",
                            "2026-12-03T09:00:00-05:00", **kw)


def _line(digest):
    from stock_analyzer import coord_freshness as cf
    from stock_analyzer.market_time import ET
    from datetime import datetime
    now = datetime(2026, 12, 3, 9, 30, tzinfo=ET)
    # A6 C3: the dock line reads Home's memo state against the live book; these tests pin the
    # act-text wording of a digest read against a CURRENT book.
    book = {"state": "current", "touched": frozenset(), "sold": frozenset(),
            "built_at": "2026-12-03T09:00:00-05:00"}
    return hdd.digest_line(digest, cf.FRESH, now, book=book)


def test_dock_legacy_digest_with_only_risk_off_unchecked_keeps_todays_text():
    d = _digest(risk_off_unchecked={"text": _RO_TEXT})
    assert d["risk_off_unchecked"] is True
    line = _line(d)
    assert "⚠️ de-risk check couldn't run" in line["text"]
    assert line["tier"] == "warning"
    legacy = dict(d)
    legacy.pop("unchecked_short", None)       # a digest memoised before C4b
    assert "⚠️ de-risk check couldn't run" in _line(legacy)["text"]


def test_dock_new_digest_prints_the_short():
    d = _digest(risk_off_unchecked=None, unchecked_short="exit check couldn't fully run")
    assert d["unchecked_short"] == "exit check couldn't fully run"
    line = _line(d)
    assert "⚠️ exit check couldn't fully run" in line["text"]
    assert "nothing to act on" not in line["text"]
    assert line["tier"] == "warning"


def test_dock_new_digest_with_a_two_item_short():
    d = _digest(risk_off_unchecked={"text": _RO_TEXT},
                unchecked_short="2 sell checks couldn't fully run")
    assert "⚠️ 2 sell checks couldn't fully run" in _line(d)["text"]


def test_dock_without_either_is_the_plain_all_clear():
    d = _digest()
    assert d["unchecked_short"] is None
    assert "✅ nothing to act on" in _line(d)["text"]
    assert _line(d)["tier"] == "info"


def test_dock_an_act_count_still_outranks_the_short():
    d = hdd.build_digest({"state": "act", "active": [{"x": 1}], "n_active": 1},
                         {"tier": "info"}, "no notices", "2026-12-03T09:00:00-05:00",
                         unchecked_short="exit check couldn't fully run")
    assert "🔴 1 Act Today" in _line(d)["text"]


def test_dock_ignores_a_non_string_or_blank_short():
    for bad in (5, "", "   ", ["x"]):
        d = _digest(unchecked_short=bad)
        assert d["unchecked_short"] is None


# ═════════════════════ C4b: app.py wiring (AST / source) ═════════════════════════════
def _tree():
    return shared_tree(ROOT / "app.py")


def _calls(tree, callee):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and getattr(n.func, "id", getattr(n.func, "attr", None)) == callee]


def _has_cached_spy_call(node):
    return any(isinstance(n, ast.Call) and getattr(n.func, "id", None) == "_cached_spy"
               for n in ast.walk(node))


def test_no_bare_cached_spy_among_the_home_brief_calls_args():
    briefs = _calls(_tree(), "build_daily_briefing")
    assert len(briefs) == 2, "the memo-hit rebuild and the miss build"
    for call in briefs:
        kw = {k.arg: k.value for k in call.keywords}
        for name in ("spy_df", "spy_trend_df"):
            assert name in kw
            assert not _has_cached_spy_call(kw[name]), f"{name} must be a guarded local"


def test_both_brief_calls_get_the_same_guarded_locals():
    briefs = _calls(_tree(), "build_daily_briefing")
    got = {(ast.unparse({k.arg: k.value for k in c.keywords}["spy_df"]),
            ast.unparse({k.arg: k.value for k in c.keywords}["spy_trend_df"]))
           for c in briefs}
    assert got == {("_home_spy_6mo", "_regime_eff['spy']")}   # C8: the effective regime frame


def test_home_deterioration_signals_call_reads_the_guarded_local():
    hits = [n for n in ast.walk(_tree()) if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "_det_signals" for t in n.targets)]
    assert len(hits) == 1
    call = hits[0].value
    assert isinstance(call, ast.Call) and not _has_cached_spy_call(call)
    assert ast.unparse(call.args[2]) == "_home_spy_6mo"


def test_the_guarded_read_is_a_try_that_falls_back_to_none_and_logs_the_type():
    i = _APP.index("_home_spy_6mo = _cached_spy(\"6mo\")")
    window = _APP[i - 120:i + 700]
    assert window.lstrip().startswith("try:") or "try:\n" in window
    assert "except Exception as" in window and "_home_spy_6mo = None" in window
    assert "type(" in window and "__name__" in window        # the exception type is logged


def test_the_guard_sits_outside_the_cache_data_function():
    tree = _tree()
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
              and n.name == "_cached_spy")
    assert [ast.unparse(s) for s in fn.body] == ["return fetch_spy(period)"]


def test_synth_sig_carries_the_deterioration_basis_of_the_guarded_6mo_read():
    tree = _tree()
    sig = next(n for n in ast.walk(tree) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_synth_sig" for t in n.targets))
    src = ast.unparse(sig.value)
    assert "deterioration_basis(_home_spy_6mo)" in src


def test_synth_schema_names_the_basis_in_the_bumped_or_was_52_part():
    i = _APP.index("_SYNTH_SCHEMA_VER = ")
    line = _APP[i:_APP.index("\n", i)]
    assert line.startswith("_SYNTH_SCHEMA_VER = 80  # bumped: ")
    assert "deterioration_basis" in line.split("; was 51:")[0]
    assert "; was 51: the memo bundle carries _concentration_recs" in line


def test_home_header_and_warnings_read_the_notice_module_not_the_raw_key():
    i = _APP.index("# Act Today — genuine decisions only (resolved stop_breaches demoted below)")
    window = _APP[i:i + 6000]
    assert "sell_check_notice.items(" in window
    assert "sell_check_notice.header_short(" in window
    assert "sell_check_notice.warning_lines(" in window
    assert '(_daily_brief or {}).get("risk_off_unchecked")' not in window


def test_summary_reads_the_notice_module():
    i = _APP.index("# RiskOffUnchecked (C4): a risk-off day whose de-risk check couldn't run is")
    window = _APP[i:i + 2500]
    assert "sell_check_notice.items(" in window
    assert "sell_check_notice.summary_lines(" in window


def test_dock_publish_passes_the_short_from_the_notice_module():
    i = _APP.index("    _publish_home_dock_digest(\n        _act_view,")
    window = _APP[i:i + 700]
    assert "unchecked_short=" in window and "sell_check_notice.header_short(" in window


def test_app_never_compares_against_the_notice_module_output_for_a_decision():
    # Decisions live in the module; the app only branches on "are there lines".
    # Opus C4 review note 4: assert something real. The app never reads the Brief's
    # deterioration_basis itself (sell_check_notice.items does), and never tests a
    # notice item's kind / short against a literal.
    assert "from stock_analyzer import sell_check_notice" in _APP
    assert '.get("deterioration_basis")' not in _APP
    assert "['deterioration_basis']" not in _APP and '["deterioration_basis"]' not in _APP
    # code constants only (comments may name the values)
    import ast as _ast
    from tests._ast_cache import shared_tree as _parse
    consts = {n.value for n in _ast.walk(_parse(ROOT / "app.py"))
              if isinstance(n, _ast.Constant) and isinstance(n.value, str)}
    for lit in ("depth_only", "deterioration_depth_only", "deterioration_basis"):
        assert lit not in consts, lit


def test_risk_build_reads_the_sp500_in_the_same_try_as_the_risk_free_rate():
    """Opus 3C C4 confirming round (blocking): the risk build's own S&P 500 read sits in
    the SAME try as _get_rfr(), so a failed read nulls both and the risk build fails whole
    (port_risk None: the disclosed "beta, Sharpe … checks are off" lane). Feeding the
    guarded _home_spy_6mo (None) instead returns a metrics dict with beta None and silently
    drops the beta card. Pins the producer end (the try) and the consumer end (the bundle
    call reads _spy_for_risk)."""
    import ast as _ast
    tree = shared_tree(ROOT / "app.py")
    hits = []
    for n in _ast.walk(tree):
        if isinstance(n, _ast.Try):
            body = [_ast.unparse(s) for s in n.body]
            if "_spy_for_risk = _cached_spy('6mo')" in body:
                hits.append((body, [_ast.unparse(s) for h in n.handlers for s in h.body]))
    assert len(hits) == 1, "exactly one guarded risk-build S&P read"
    body, handler = hits[0]
    assert "_rfr_for_risk = _get_rfr()" in body
    assert "_spy_for_risk = None" in handler and "_rfr_for_risk = None" in handler
    assert "_spy_for_risk = _home_spy_6mo" not in _APP
    i = _APP.index("_rb = home_risk_synthesis.build_risk_bundle(")
    assert "_spy_for_risk" in _APP[i:i + 900]  # R1-B B2 added a comment above the spy arg

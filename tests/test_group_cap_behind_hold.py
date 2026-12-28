"""GroupCapUnnamedBehindHold C1 + C2 (owner 2026-12-28, U1 = A): behind an earlier hold on a NOT-held Buy
the correlated-group cap's decision joins the hold banner's "Also:" list on 📈 Analysis and
🏠 Research a Stock (and so the 📄 Full report's group row), like the G-05 / G-06 fit holds and the
R:R hold do. Never a size, never a check mark in the banner, never the binding hold.

* `analysis_fit_hold.note_group` / `also_hold`: the pure edges (CLEAR appends nothing, inclusive at
  `GROUP_CEILING`, an unread / failed step is stored as the unread decision and never None).
* `buy_decision.decide(group_behind_hold=...)`: byte-identical when the flag is off or the read is
  not wired; no change for a non-Buy, a held add, a withheld verdict, unknown holdings, an unpriced
  holding, a crashed decision or an offered size; skipped for a Grow Today lane name.
* The banner body, the report's group row, `_r_fit`, Home's "Also held" parity, an ETF candidate.
No network, no DB, no app.py.
"""
from __future__ import annotations

import copy
import datetime

import pytest

from stock_analyzer import analysis_fit_hold as afh
from stock_analyzer import buy_call_relay as bcr
from stock_analyzer import buy_decision as bd
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import group_cap
from stock_analyzer import group_cap_surfaces as gcs
from stock_analyzer import research_report as rr
from stock_analyzer.constants import GROUP_CEILING
from tests import test_buy_decision as TB
from tests.test_buy_call_relay import _vi_for
from tests.test_buy_decision import EPOCH, NOW, TICKER, TODAY, _book, _bundle, _etf_bundle, _run, _sctx
from tests.test_group_cap import _cand_book, _cand_like, _entry, _fill, _closes, _rets
from tests.test_group_cap import _read as _gc_read
from tests.test_group_cap_c2b import _UNREAD, _nd_candidate, _nodecision_read
from tests.test_research_report import (
    _build, _gd_clear, _gd_hold, _gd_unread, _hold_rl, _rows, _with_decision,
)
from tests.test_trend_hold_a1 import HOLD_S
from tests.test_entry_timing_c2 import _bd_bundle_for
from tests.test_price_dispute_hold import DISPUTED_PREV
from tests.test_xcheck_grow_c3a import _STRETCHED, _lane_book

pytestmark = pytest.mark.fast

_LEAD = "Also held when the trend lifts: "


# ───────────────────────────── fixtures ─────────────────────────────
def _sndk_read(weight):
    """A firm read where the SNDK singleton weighs `weight` percent of the book."""
    data = _cand_book()
    return _gc_read(data, _fill(data, {"ANT": 10.0, "CRWD": 10.0, "SNDK": weight, "OKTA": 1.0, "X": 1.0}))


def _linked():
    return _cand_like([1])                                  # moves with SNDK


def _free():
    return _entry(_closes(_rets(77, 200)))                  # moves with nothing


def _dec(book, *, flag=True, run=None, bundle=None, **kw):
    return bd.decide(ticker=TICKER, bundle=_bundle() if bundle is None else bundle, sctx=_sctx(),
                     news_items=TB.GOOD_NEWS, book=book, run=_run(trend=HOLD_S) if run is None else run,
                     today=TODAY, now_et=NOW, epoch=EPOCH, group_behind_hold=flag, **kw)


def _gbook(read, cand=None, **over):
    return _book(group_read=read, group_bundle=_linked() if cand is None else cand, **over)


def _checks(d):
    return [h["check"] for h in d["holds"]]


def _binding(d):
    return (d["hold"], d["reason_if_no_size"], d["offer_size"])


# ═══════════════════ 1. the threshold, inclusive, behind a trend hold ═══════════════════
@pytest.mark.parametrize("delta,held", [(-0.1, False), (0.0, True), (0.1, True)])
def test_the_group_cap_joins_the_hold_list_inclusive_at_the_ceiling(delta, held):
    book = _gbook(_sndk_read(GROUP_CEILING + delta))
    base, d = _dec(book, flag=False), _dec(book)
    assert base["hold"]["check"] == "trend" and base["offer_size"] is False
    assert "group_decision" not in base
    assert _binding(d) == _binding(base)                    # the binding hold is untouched
    assert "group_room" not in d and d["offer_size"] is False
    g = d["group_decision"]
    if held:
        assert g["decision"] == group_cap.HELD
        assert _checks(d) == _checks(base) + ["group"]
        h = d["holds"][-1]
        assert h["gate_value"] == g["lo"] and h["reason"] == afh._no_stop(gcs.clause(g))
        assert h["clears_when"] == g["clears_when"]
    else:
        assert g["decision"] == group_cap.CLEAR
        assert d["holds"] == base["holds"]                  # a CLEAR decision appends nothing
    assert d["hold"] is base["hold"] or d["hold"] == base["hold"]


# ═══════════════════ 2. nothing to say: clear / flat book ═══════════════════
@pytest.mark.parametrize("read,cand", [
    (_sndk_read(GROUP_CEILING - 15.0), _free()),             # no linked group
    ({"state": "not_applicable"}, _linked()),                # a flat book
])
def test_a_clear_group_appends_nothing(read, cand):
    book = _gbook(read, cand)
    base, d = _dec(book, flag=False), _dec(book)
    assert d["holds"] == base["holds"] and d["group_decision"]["decision"] == group_cap.CLEAR
    assert _binding(d) == _binding(base)


# ═══════════════════ 3. an unread read ═══════════════════
@pytest.mark.parametrize("read", [
    _UNREAD,
    {"state": "weird"},
    "x",
    gcs.read_from_cache(None, TODAY, EPOCH),                                      # nothing cached
    gcs.read_from_cache(gcs.cache_entry(_sndk_read(GROUP_CEILING), day=TODAY - datetime.timedelta(days=1),
                                        epoch=EPOCH, built_at="10:00"), TODAY, EPOCH),   # another day
    gcs.read_from_cache(gcs.cache_entry(_sndk_read(GROUP_CEILING), day=TODAY, epoch=EPOCH - 1,
                                        built_at="10:00"), TODAY, EPOCH),              # another epoch
])
def test_an_unread_group_read_is_stated_as_group_unread(read):
    book = _gbook(read)
    base, d = _dec(book, flag=False), _dec(book)
    assert _binding(d) == _binding(base)
    assert _checks(d) == _checks(base) + ["group_unread"]
    h = d["holds"][-1]
    assert h["gate_value"] is None and "couldn't run" in h["reason"] and not h["reason"].endswith(".")
    assert d["group_decision"]["decision"] == group_cap.UNREAD


# ═══════════════════ 4. an unmeasured holding ═══════════════════
def test_an_unmeasured_holding_states_its_could_reach_clause():
    book = _gbook(_nodecision_read(), _nd_candidate())
    base, d = _dec(book, flag=False), _dec(book)
    assert d["group_decision"]["decision"] == group_cap.NO_DECISION
    assert _checks(d) == _checks(base) + ["group_unmeasured"]
    assert "could reach" in d["holds"][-1]["reason"] and d["holds"][-1]["gate_value"] is None
    assert _binding(d) == _binding(base)


# ═══════════════════ 5. a failed step is never None ═══════════════════
def test_a_failed_group_step_stores_the_unread_decision_never_none(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(gcs, "decide_for", boom)
    book = _gbook(_sndk_read(GROUP_CEILING))
    base, d = _dec(book, flag=False), _dec(book)
    g = d["group_decision"]
    assert isinstance(g, dict) and g["decision"] == group_cap.UNREAD
    assert d["holds"][-1]["check"] == "group_unread" and not d["holds"][-1]["check"].startswith("fit_")
    assert _binding(d) == _binding(base)


# ═══════════════════ 6 / 7. byte-identical without a read or without the flag ═══════════════════
def test_no_read_wired_is_byte_identical_to_the_unflagged_run():
    book = _book()                                           # no group_read key at all
    assert "group_read" not in book
    assert _dec(book) == _dec(book, flag=False)
    assert "group_decision" not in _dec(book)
    assert _dec(_book(group_read=None)) == _dec(_book(group_read=None), flag=False)


def test_the_default_is_off_and_equal_to_the_unflagged_run():
    book = _gbook(_sndk_read(GROUP_CEILING))
    kw = dict(ticker=TICKER, bundle=_bundle(), sctx=_sctx(), news_items=TB.GOOD_NEWS, book=book,
              run=_run(trend=HOLD_S), today=TODAY, now_et=NOW, epoch=EPOCH)
    assert bd.decide(**kw) == _dec(book, flag=False)
    assert "group_decision" not in bd.decide(**kw)


def test_compose_without_the_flag_never_reads_the_group_behind_a_hold(monkeypatch):
    calls = []
    real = gcs.decide_for
    monkeypatch.setattr(gcs, "decide_for", lambda *a, **k: calls.append(a) or real(*a, **k))
    book = _gbook(_sndk_read(GROUP_CEILING))
    kw = dict(book=book, run=_run(trend=HOLD_S), price_check=None, size_for=lambda d: None,
              view_inputs_for=_vi_for, budget=TB.ROOM, today=TODAY, now_et=NOW, epoch=EPOCH)
    off = bcr.compose(TICKER, _bundle(), **kw)
    assert calls == [] and "group_decision" not in off["decision"]      # the Scanner / Catalyst rows
    on = bcr.compose(TICKER, _bundle(), group_behind_hold=True, **kw)
    assert len(calls) == 1 and on["decision"]["group_decision"]["decision"] == group_cap.HELD


# ═══════════════════ 8. what never changes ═══════════════════
def test_no_change_for_a_non_buy_a_withheld_verdict_and_a_crashed_decision():
    book = _gbook(_sndk_read(GROUP_CEILING))
    for bundle in (_bundle("Hold"), _bundle("Sell"), {}):
        assert _dec(book, bundle=bundle) == _dec(book, flag=False, bundle=bundle)
    crashed = bd.decide(ticker=TICKER, bundle=_bundle(), sctx=_sctx(), news_items=None, book={},
                        run=_run(), today=TODAY, now_et=NOW, epoch=EPOCH, group_behind_hold=True)
    assert crashed["decide_crashed"] is True and "group_decision" not in crashed


def test_no_change_for_a_held_add_holdings_unknown_or_an_unpriced_holding():
    read = _sndk_read(GROUP_CEILING)
    cases = [
        _gbook(read, held_set={TICKER}),                                       # a held add
        _gbook(read, holdings_state="unknown"),
        _gbook(read, unpriced={TICKER}),
    ]
    for book in cases:
        assert _dec(book) == _dec(book, flag=False)
        assert "group_decision" not in _dec(book)


def test_a_trend_held_add_is_not_touched():
    book = _gbook(_sndk_read(GROUP_CEILING), held_set={TICKER})
    d = _dec(book)
    assert d.get("held") is True and "group_decision" not in d


def test_an_offered_size_takes_the_apply_group_path_unchanged():
    book = _gbook(_sndk_read(GROUP_CEILING))
    clear_run = _run()
    d, base = _dec(book, run=clear_run), _dec(book, flag=False, run=clear_run)
    assert d == base
    assert d["offer_size"] is False and d["hold"]["check"] == "group"       # apply_group's own hold
    assert d["group_decision"]["decision"] == group_cap.HELD


def test_note_group_pure_edges():
    r = _sndk_read(GROUP_CEILING)
    base = {"offer_size": False, "hold": {"check": "trend"}, "holds": [{"check": "trend"}],
            "entry_checked": True, "unchecked": [], "passed": []}
    for bad in (None, "x", 3):
        assert afh.note_group(bad, ticker="XYZ", candidate=_linked(), group_read=r) is bad
    assert afh.note_group(base, ticker="XYZ", candidate=_linked(), group_read=None) is base
    for k, v in (("offer_size", True), ("hold", None), ("hold", "x"), ("entry_checked", False)):
        d = {**base, k: v}
        assert afh.note_group(d, ticker="XYZ", candidate=_linked(), group_read=r) is d
    marked = {**base, "group_decision": None}
    assert afh.note_group(marked, ticker="XYZ", candidate=_linked(), group_read=r) is marked
    before = copy.deepcopy(base)
    out = afh.note_group(base, ticker="XYZ", candidate=_linked(), group_read=r)
    assert base == before and out is not base                 # the input is never mutated
    assert out["holds"] is not base["holds"] and len(out["holds"]) == 2
    assert out["hold"] is base["hold"]
    # a missing holds list still gets the group entry
    nolist = {k: v for k, v in base.items() if k != "holds"}
    assert [h["check"] for h in afh.note_group(nolist, ticker="XYZ", candidate=_linked(),
                                               group_read=r)["holds"]] == ["group"]


def test_also_hold_shapes():
    assert afh.also_hold(_gd_clear()) is None
    held = afh.also_hold(_gd_hold())
    assert set(held) == {"check", "reason", "clears_when", "gate_value"}
    assert held["check"] == "group" and held["gate_value"] == _gd_hold()["lo"]
    assert held["reason"] == afh._no_stop(gcs.clause(_gd_hold()))
    assert afh.also_hold(_gd_unread())["gate_value"] is None
    for bad in (None, "x", 3, {}, {"decision": "held"}, {"decision": "held", "reason": ""}):
        h = afh.also_hold(bad)
        assert h["check"] == group_cap.CHECK_GROUP_UNREAD and h["gate_value"] is None
        assert not h["check"].startswith("fit_") and "$" not in h["reason"]


# ═══════════════════ 9. a Grow Today lane name is skipped ═══════════════════
def test_a_grow_lane_name_skips_the_group_step_and_keeps_the_dispute_clears_when():
    book = _lane_book(group_read=_sndk_read(GROUP_CEILING), group_bundle=_linked())
    run = _run()
    run["run_ctx"] = {**run["run_ctx"], "as_of": TODAY}
    kw = dict(ticker=TICKER, bundle=_bd_bundle_for(_STRETCHED), sctx=_sctx(), news_items=TB.GOOD_NEWS,
              book=book, run=run, today=TODAY, now_et=NOW, epoch=EPOCH, price_check=DISPUTED_PREV)
    d = bd.decide(group_behind_hold=True, **kw)
    off = bd.decide(group_behind_hold=False, **kw)
    assert d.pop("group_in_lane") is True and "group_in_lane" not in off
    assert d == off and "group_decision" not in d and "group" not in _checks(d)
    assert d["grow_lane"] is False and d["hold"]["check"] == "stretch"
    assert d["hold"]["clears_when"] == f"{TICKER}'s two price sources agree again"


# ═══════════════════ 10. the banner ═══════════════════
@pytest.mark.parametrize("name,run,pc", [
    ("trend", None, None),
    ("macro", _run(macro=TB.HIT_MAP), None),
    ("price_dispute", _run(), DISPUTED_PREV),
])
def test_the_banner_lists_the_group_clause_under_also_and_states_no_size(name, run, pc):
    book = _gbook(_sndk_read(GROUP_CEILING))
    d = _dec(book, run=run, price_check=pc)
    assert d["offer_size"] is False and d["hold"]["check"] != "group"
    banner = ee.analysis_hold_banner(d)
    body = banner["body"]
    reason = d["holds"][-1]["reason"]
    assert d["holds"][-1]["check"] == "group"
    assert "Also: " in body and reason in body.split("Also: ")[1].split(" Clears when:")[0]
    assert "$" not in body and "share" not in body.lower() and "✓" not in body
    assert banner["title"].startswith("Not an entry today") and reason not in banner["title"]


# ═══════════════════ 11. the report's group row ═══════════════════
def test_the_report_group_row_states_the_decision_behind_a_hold():
    rl = _hold_rl(tone=TB.BEAR)
    assert _rows(_build(_with_decision(rl, group_decision=_gd_clear())))["group"]["state"] == "pass"
    h = _gd_hold()
    row = _rows(_build(_with_decision(rl, group_decision=h)))["group"]
    assert row["state"] == "hold" and row["reading"] == gcs.clause(h)
    assert _rows(_build(_with_decision(rl, group_decision=_gd_unread())))["group"]["state"] == "hold"
    assert _rows(_build(_with_decision(rl, group_decision=None)))["group"]["state"] == "unread"
    absent = _rows(_build(rl))["group"]
    assert "group_decision" not in rl["decision"]
    assert absent["state"] == "unread"
    assert absent["reading"] == "the group check didn't run behind today's hold"
    assert absent["clears_when"] is None
    lane = _rows(_build(_with_decision(rl, group_in_lane=True)))["group"]
    assert lane["state"] == "lane" and lane["reading"] == "🏠 Grow Today decides"


def test_the_real_decision_flows_into_the_report_group_row():
    book = _gbook(_sndk_read(GROUP_CEILING))
    d = _dec(book)
    rl = {"decision": d, "inputs": {}, "size": None, "vi": {}, "view": TB._rv(d), "book": book,
          "run": _run(trend=HOLD_S)}
    row = _rows(_build(rl))["group"]
    assert row["state"] == "hold" and row["reading"] == gcs.clause(d["group_decision"])


# ═══════════════════ 12. `_r_fit` never reads the group step's failure as a pass ═══════════════════
def test_a_real_fit_failed_hold_is_not_hidden_by_a_group_step_that_failed(monkeypatch):
    fit = {"check": afh.CHECK_FIT_FAILED, "reason": "the portfolio-fit check couldn't run",
           "clears_when": "the page reloads", "gate_value": None}
    base = {"offer_size": False, "hold": fit, "holds": [fit], "entry_checked": True,
            "unchecked": [], "passed": []}

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(gcs, "decide_for", boom)
    out = afh.note_group(base, ticker="XYZ", candidate=_linked(), group_read=_sndk_read(GROUP_CEILING))
    assert isinstance(out["group_decision"], dict)
    rl = _with_decision(_hold_rl(tone=TB.BEAR), **out)
    rows = _rows(_build(rl))
    assert rows["fit"]["state"] == "hold"                    # never "pass"
    assert rows["group"]["state"] == "hold"                  # the group row reads the unread decision


# ═══════════════════ 13. parity with Home's "Also held" line ═══════════════════
@pytest.mark.parametrize("read,cand", [
    (_sndk_read(GROUP_CEILING), None),                       # a firm hold
    (_nodecision_read(), _nd_candidate()),                   # an unmeasured holding
    (_UNREAD, None),                                         # an unread read
])
def test_the_banner_reason_equals_homes_also_held_line(read, cand):
    d = _dec(_gbook(read, cand))
    g = d["group_decision"]
    home = gcs.also_held_line(g)
    assert home.startswith(_LEAD)
    assert home[len(_LEAD):].rstrip(".") == d["holds"][-1]["reason"]


# ═══════════════════ 14. an ETF candidate behaves the same ═══════════════════
def test_an_etf_candidate_gets_the_group_entry_too():
    book = _gbook(_sndk_read(GROUP_CEILING))
    base, d = _dec(book, flag=False, bundle=_etf_bundle()), _dec(book, bundle=_etf_bundle())
    assert base["hold"]["check"] == "trend" and _binding(d) == _binding(base)
    assert _checks(d) == _checks(base) + ["group"]
    assert d["group_decision"]["decision"] == group_cap.HELD


# ═══════════════════ 15. app.py wiring (never imported; pinned structurally) ═══════════════════
def test_app_asks_for_the_group_step_only_on_analysis_and_research():
    import ast
    import pathlib
    from tests._ast_cache import shared_tree
    tree = shared_tree(pathlib.Path(__file__).resolve().parent.parent / "app.py")

    def _kw(call, name):
        return next((k.value for k in call.keywords if k.arg == name), None)

    def _calls(node, attr):
        return [c for c in ast.walk(node) if isinstance(c, ast.Call)
                and isinstance(c.func, ast.Attribute) and c.func.attr == attr]
    # 📈 Analysis: the one direct decide() call states True
    decides = _calls(tree, "decide")
    decides = [c for c in decides if ast.unparse(c.func) == "buy_decision.decide"]
    assert len(decides) == 1 and ast.unparse(_kw(decides[0], "group_behind_hold")) == "True"
    # 🏠 Research a Stock reaches compose through `_relay_buy_view`, True for surface "research" only;
    # the Scanner / Catalyst rows (`_relay_buy_views`) go through the same function with their own surface
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_relay_buy_view")
    comp = _calls(fn, "compose")
    assert len(comp) == 1
    assert ast.unparse(_kw(comp[0], "group_behind_hold")) == "surface == 'research'"


def test_scanner_and_catalyst_callers_never_reach_the_group_step():
    """Review note 3: `_relay_buy_view` defaults to surface "research", so pin that every
    `_relay_buy_views` caller names a non-research surface and that the many-ticker helper forwards
    its own `surface` (a direct `_relay_buy_view` call outside it is the Research box only)."""
    import ast
    import pathlib
    from tests._ast_cache import shared_tree
    tree = shared_tree(pathlib.Path(__file__).resolve().parent.parent / "app.py")
    many = [c for c in ast.walk(tree) if isinstance(c, ast.Call)
            and isinstance(c.func, ast.Name) and c.func.id == "_relay_buy_views"]
    assert many, "no _relay_buy_views caller found"
    for c in many:
        s = next((k.value for k in c.keywords if k.arg == "surface"), None)
        assert isinstance(s, ast.Constant) and s.value in ("scanner", "catalyst"), ast.unparse(c)
    helper = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                  and n.name == "_relay_buy_views")
    inner = [c for c in ast.walk(helper) if isinstance(c, ast.Call)
             and isinstance(c.func, ast.Name) and c.func.id == "_relay_buy_view"]
    assert len(inner) == 1
    assert ast.unparse(next(k.value for k in inner[0].keywords if k.arg == "surface")) == "surface"
    single = [c for c in ast.walk(tree) if isinstance(c, ast.Call)
              and isinstance(c.func, ast.Name) and c.func.id == "_relay_buy_view"]
    outside = [c for c in single if c not in inner]
    assert len(outside) == 1
    s = next((k.value for k in outside[0].keywords if k.arg == "surface"), None)
    assert isinstance(s, ast.Constant) and s.value == "research"

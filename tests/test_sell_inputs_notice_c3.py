"""(1b) SellInputsNotice, chunk C3 (spec docs/plans/sell-inputs-notice.md): the app wiring
and the wording fixes from the C1 / C2 review.

* `sell_check_notice` words a single K1 / K3 short without a leading "the" ("ANT has no stop",
  not "the ANT has no stop"); the plural K1 text says "their".
* `app.py` (never imported: pinned by AST / source): `_sell_inputs` always has the five keys and
  reads the same `_home_spy_6mo` frame the Brief uses; `_synth_sig` carries
  `_manual_stops_unreadable` (the memo hole), the stopless tickers and the 6-month last bar; both
  Brief builds pass `sell_inputs=`; `_SYNTH_SCHEMA_VER` is bumped; the risk chip is stepped down at
  render only, after the memo bundle is written and before the Command Center markdown.

No network, no DB, no clock.
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from stock_analyzer import sell_check_notice as scn
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = ROOT / "app.py"


def _tree():
    return shared_tree(_APP)


def _src(node) -> str:
    return ast.unparse(node)


# ───────────────────────── A1: "the" is dropped for K1 / K3 shorts ───────────────────────
def _si(**kw):
    base = {"manual_stops_unread": False, "stopless": [], "unpriced": {}, "spy_6mo_stale": None}
    base.update(kw)
    return {"sell_inputs": base}


_ROW = {"ticker": "ANT", "reason": "short_history", "bars": 3, "need": 15}
_CLEAR = {"kind": "clear", "text": "ok", "note": None}

# (brief, the single item's short, the phrase after "Brief says ")
_BARE = {
    "k1_named": (_si(unpriced={"ANT": "Tech"}), "ANT couldn't be checked"),
    "k1_count": (_si(unpriced={"ANT": "Tech", "BBB": "x"}), "2 holdings couldn't be checked"),
    "k3_named": (_si(stopless=[_ROW]), "ANT has no stop"),
    "k3_count": (_si(stopless=[_ROW, {**_ROW, "ticker": "BBB"}]), "2 holdings have no stop"),
}


@pytest.mark.parametrize("name", sorted(_BARE))
def test_no_trade_caption_has_no_the_before_a_k1_or_k3_short(name):
    brief, short = _BARE[name]
    its = scn.items(brief)
    assert len(its) == 1 and its[0]["short"] == short
    assert scn.no_trade_caption(its) == (
        f"No trade calls today, but this is not an all-clear: {short} (see above).")


@pytest.mark.parametrize("name", sorted(_BARE))
def test_signals_head_has_no_the_before_a_k1_or_k3_short(name):
    brief, short = _BARE[name]
    head = scn.signals_head(_CLEAR, scn.items(brief), "ok")
    assert head["kind"] == "unchecked"
    assert head["text"] == ("⚠️ No signal-driven actions, but this is not an all-clear: today's "
                            f"Brief says {short} (see 🏠 Home).")


@pytest.mark.parametrize("name", sorted(_BARE))
def test_self_contained_no_alerts_line_has_no_the_before_a_k1_or_k3_short(name):
    brief, short = _BARE[name]
    out = scn.no_alerts_note(("success", "ok"), scn.items(brief), "none")
    assert out == {"text": ("No active alerts from today's signals, but this is not an "
                            f"all-clear: today's Brief says {short} (see 🏠 Home)."),
                   "tone": "neutral"}


def test_the_stays_for_the_unconfirmed_k1_and_the_other_single_kinds():
    its = scn.items(_si(unpriced=None))
    assert its[0]["short"] == "holding check couldn't be confirmed"
    assert scn.no_trade_caption(its) == (
        "No trade calls today, but this is not an all-clear: the holding check couldn't be "
        "confirmed (see above).")
    for brief, phrase in (
            (_si(manual_stops_unread=True), "the stop check couldn't fully run"),
            ({"premortem_unread": True}, "the pre-commitment check couldn't run"),
            ({"deterioration_basis": "depth_only"}, "the exit check couldn't fully run")):
        head = scn.signals_head(_CLEAR, scn.items(brief), "ok")
        assert f"today's Brief says {phrase} (see" in head["text"]


def test_a_bare_kind_among_several_items_uses_the_count_header():
    its = scn.items({**_si(stopless=[_ROW]), "deterioration_basis": "depth_only"})
    assert scn.no_trade_caption(its) == (
        "No trade calls today, but this is not an all-clear: 2 sell checks couldn't fully run "
        "(see above).")


def test_plural_k1_text_says_their_for_shares_or_cost():
    one = scn.items(_si(unpriced={"ANT": "Tech"}))[0]["text"]
    many = scn.items(_si(unpriced={"ANT": "Tech", "BBB": "x"}))[0]["text"]
    assert "or its shares or cost on record can't be used" in one
    assert "or their shares or cost on record can't be used" in many
    assert "its shares" not in many


# ───────────────────────────── app.py wiring (AST) ──────────────────────────────────────
def _assigns(name):
    return [n for n in ast.walk(_tree()) if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]


def _brief_builds():
    return [n for n in ast.walk(_tree()) if isinstance(n, ast.Call)
            and _src(n.func) == "build_daily_briefing"]


def _sell_inputs_dict():
    hit = _assigns("_sell_inputs")
    assert len(hit) == 1, "exactly one `_sell_inputs = {...}` assignment"
    assert isinstance(hit[0].value, ast.Dict)
    return hit[0].value


def test_sell_inputs_always_has_exactly_the_five_keys():
    # the fifth, `composite_withheld`, is WithheldCompositeSellUnchecked (S1)
    d = _sell_inputs_dict()
    assert [k.value for k in d.keys] == [
        "manual_stops_unread", "stopless", "unpriced", "spy_6mo_stale", "composite_withheld"]


def test_sell_inputs_values_are_read_from_the_homes_own_inputs():
    node = _sell_inputs_dict()
    d = dict(zip((k.value for k in node.keys), (_src(v) for v in node.values)))
    assert d["manual_stops_unread"] == "_manual_stops_unreadable"
    assert d["unpriced"] == "_synth_unpriced"
    assert d["stopless"] == (
        "_young_holding_stop.stopless(_held_stops, None if _manual_stops_unreadable "
        "else _manual_stops)")
    # the SAME frame the Brief builds deterioration_basis from
    assert d["spy_6mo_stale"] == "benchmark_age.frame_age(_home_spy_6mo, today=_today_et())"


def test_sell_inputs_sits_after_its_inputs_and_before_the_signature():
    line = _assigns("_sell_inputs")[0].lineno
    assert _assigns("_synth_unpriced")[0].lineno < line < _assigns("_synth_sig")[0].lineno
    assert _assigns("_home_spy_6mo")[-1].lineno < line
    assert _assigns("_held_stops")[0].lineno < line


def test_both_brief_builds_pass_sell_inputs():
    builds = _brief_builds()
    assert len(builds) == 2
    for call in builds:
        kws = {k.arg: _src(k.value) for k in call.keywords}
        assert kws.get("sell_inputs") == "_sell_inputs"
        # and the same 6-month frame feeds the deterioration leg
        assert kws.get("spy_df") == "_home_spy_6mo"


def _synth_sig_elements():
    sig = _assigns("_synth_sig")
    assert len(sig) == 1 and isinstance(sig[0].value, ast.Tuple)
    return [_src(e) for e in sig[0].value.elts]


def test_synth_sig_carries_the_manual_stops_unreadable_flag():
    # the memo hole: a readable empty table and a failed read build the same local `{}`
    assert "_manual_stops_unreadable" in _synth_sig_elements()


def test_synth_sig_carries_the_stopless_term():
    hits = [e for e in _synth_sig_elements() if "stopless" in e]
    assert len(hits) == 1
    assert "r['ticker']" in hits[0] and "r['reason']" in hits[0] and "sorted" in hits[0]


def test_synth_sig_carries_the_six_month_last_bar():
    hits = [e for e in _synth_sig_elements() if "last_bar" in e and "spy_6mo_stale" in e]
    assert len(hits) == 1
    assert "isoformat" in hits[0] and "None" in hits[0]


def test_synth_schema_version_is_55_and_prepends_its_reason():
    hits = [n for n in _assigns("_SYNTH_SCHEMA_VER")]
    assert len(hits) == 1 and hits[0].value.value >= 55   # 55 -> 56 by R4 C3
    src = _APP.read_text(encoding="utf-8")
    line = next(ln for ln in src.splitlines() if ln.lstrip().startswith("_SYNTH_SCHEMA_VER = "))
    assert "the Brief result carries sell_inputs" in line
    assert "was 54: the Brief result carries benchmark_stale" in line


# ───────────────────────────── the risk chip (render only) ──────────────────────────────
def _chip_calls():
    return [n for n in ast.walk(_tree()) if isinstance(n, ast.Call)
            and _src(n.func).endswith("chip_after_sell_checks")]


def _command_center_markdown():
    hit = [n for n in ast.walk(_tree()) if isinstance(n, ast.Call)
           and _src(n.func) == "st.markdown"
           and "Portfolio Command Center</span>" in _src(n)]
    assert len(hit) == 1
    return hit[0]


def _chip_assign():
    hits = [n for n in ast.walk(_tree()) if isinstance(n, ast.Assign)
            and isinstance(n.value, ast.Call)
            and _src(n.value.func).endswith("chip_after_sell_checks")]
    assert len(hits) == 1
    return hits[0]


def test_chip_call_args():
    assert len(_chip_calls()) == 1
    call = _chip_calls()[0]
    assert [_src(a) for a in call.args] == [
        "_rag_label", "_rag_color", "sell_check_notice.items(_daily_brief)"]
    kw = {k.arg: _src(k.value) for k in call.keywords}
    # ChipBrokerOnlyGreen (R1-B B4) added `broker_only_n`; the other keyword is unchanged.
    assert list(kw) == ["brief_offline", "broker_only_n"]
    assert "is_offline_brief(_daily_brief)" in kw["brief_offline"]
    assert "_daily_brief is None" in kw["brief_offline"]


def test_chip_writes_new_locals_and_never_reassigns_the_rag_names():
    targets = _chip_assign().targets[0]
    names = [_src(e) for e in targets.elts]
    assert len(names) == 2
    assert not set(names) & {"_rag_label", "_rag_color", "_rag_record_label"}
    for n in ("_rag_label", "_rag_color", "_rag_record_label"):
        for a in _assigns(n):
            assert "chip_after_sell_checks" not in _src(a.value)


def test_chip_comes_after_the_memo_bundle_write_and_before_the_command_center():
    chip_line = _chip_calls()[0].lineno
    bundle = [n for n in ast.walk(_tree()) if isinstance(n, ast.Dict)
              and any(isinstance(k, ast.Constant) and k.value == "_rag_record_label"
                      for k in n.keys)]
    assert len(bundle) == 1
    assert bundle[0].lineno < chip_line < _command_center_markdown().lineno


def test_command_center_shows_the_chip_locals_not_the_memo_labels():
    md = _src(_command_center_markdown())
    names = [_src(e) for e in _chip_assign().targets[0].elts]
    label_local, color_local = names
    assert label_local in md and color_local in md
    assert "{_rag_label}" not in md and "{_rag_color}" not in md


def test_chip_outputs_never_reach_the_memo_bundle_or_record_label():
    names = {_src(e) for e in _chip_assign().targets[0].elts}
    chip_line = _chip_calls()[0].lineno
    # `_rag_record_label` is built from classify_risk_banner's own label, never the chip's
    for a in _assigns("_rag_record_label"):
        used = {n.id for n in ast.walk(a.value) if isinstance(n, ast.Name)}
        assert not used & names
    for n in ast.walk(_tree()):
        if isinstance(n, ast.Name) and n.id in names and isinstance(n.ctx, ast.Load):
            assert n.lineno > chip_line, "a chip local is read before the chip is computed"
    bundle = [n for n in ast.walk(_tree()) if isinstance(n, ast.Dict)
              and any(isinstance(k, ast.Constant) and k.value == "_rag_record_label"
                      for k in n.keys)][0]
    used = {x.id for x in ast.walk(bundle) if isinstance(x, ast.Name)}
    assert not used & names


def test_classify_risk_banner_and_record_label_stay_untouched():
    assert [_src(c.func) for c in ast.walk(_tree()) if isinstance(c, ast.Call)
            and _src(c.func) in {"home_risk_synthesis.classify_risk_banner",
                                 "home_risk_synthesis.risk_banner_record_label"}] == [
        "home_risk_synthesis.classify_risk_banner",
        "home_risk_synthesis.risk_banner_record_label"]


def test_chip_wording_helpers_exist_in_the_pure_module():
    from stock_analyzer import home_risk_synthesis as hrs
    assert hrs.chip_after_sell_checks("All Clear", "#00ff00", [], brief_offline=False) == (
        "All Clear", "#00ff00")
    assert hrs.chip_after_sell_checks("All Clear", "#00ff00", None, brief_offline=False)[0] == (
        hrs.RISK_BANNER_INCOMPLETE_LABEL)

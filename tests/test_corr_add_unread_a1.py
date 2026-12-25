"""Entry holds, batch A1, CorrNoneProceeds (docs/plans/entry-holds-batch-a.md A1-6; owner
Q5 2026-11-29): when the caller says the G-26 / G-25 correlation maps were wired and
EITHER one is None (couldn't be built), an add-to-winner is HELD instead of proceeding.

Pure layer only (`corr_add_unread`, `_grow_today`, `build_daily_briefing`'s signature).
The app rewording and the two `corr_gate_wired=True` call sites are pass 2.
"""
from __future__ import annotations

import inspect
import json
from datetime import date

import pytest

from stock_analyzer import (
    cluster_add_gate, corr_add_unread, daily_briefing, gate_ledger, pair_add_gate,
)
from stock_analyzer.constants import ADD_WINNER_MIN_GAP_PCT, COMPOSITE_BUY, CORR_MIN_OBS_TRUSTED
from stock_analyzer.daily_briefing import _grow_today
from tests.conftest import make_port_df_with_book as make_port_df   # RiskAdvisorElevatedVsRoom: G-16 reads the raw share
from tests.test_corr_young_c3 import THIN_COV, OK_COV, _blocks

pytestmark = pytest.mark.fast

TODAY = date(2026, 7, 27)


def _winner(**kw):
    row = dict(ticker="AAA", weight=10.0, score=COMPOSITE_BUY + 5, signal="Strong Buy",
               gap_to_stop=ADD_WINNER_MIN_GAP_PCT + 2)
    row.update(kw)
    return row


def _grow(rows, tone="bull", **kw):
    return _grow_today(make_port_df(rows), None, [], {}, TODAY, 100_000.0,
                       {"tone": tone}, **kw)


# ═════════════════════ corr_add_unread.decide (pure) ══════════════════════════
@pytest.mark.parametrize("wired", [False, None, 0, 1, "yes", "True", []])
def test_decide_requires_wired_to_be_exactly_true(wired):
    assert corr_add_unread.decide(None, None, wired) is None


def test_decide_wired_with_both_maps_present_is_none():
    assert corr_add_unread.decide({}, {}, True) is None
    assert corr_add_unread.decide({"AAA": {}}, {"BBB": {}}, True) is None


def test_decide_pair_none_cluster_none_and_both():
    p = corr_add_unread.decide(None, {}, True)
    c = corr_add_unread.decide({}, None, True)
    b = corr_add_unread.decide(None, None, True)
    for d in (p, c, b):
        assert d["kind"] == "corr_unread" and d["gate_value"] is None
        assert d["gate_threshold"] is None
        assert d["clears_when"] == ("on the next 🏠 Home build that can read your holdings' "
                                    "correlations")
        assert "$" not in d["reason"] and "**" not in d["reason"]
        assert "so this add is held until they can be." in d["reason"]
        assert "the correlation map couldn't be built or read reliably" in d["reason"]
        assert d["reason"].startswith("Correlation pauses couldn't be checked this run (")
        json.dumps(d)
    assert "pair" in p["reason"] and "cluster" not in p["reason"]
    assert "cluster" in c["reason"] and "pair" not in c["reason"]
    assert "pair" in b["reason"] and "cluster" in b["reason"]


# ═════════════════════ Grow Today ═════════════════════════════════════════════
def test_wired_pair_none_holds_the_add_as_corr_unread():
    g = _grow([_winner()], corr_gate_wired=True, pair_add_blocks=None, cluster_add_blocks={})
    assert g["add_positions"] == []
    (held,) = g["entry_held_adds"]
    assert held["ticker"] == "AAA" and held["check"] == "corr_unread"
    assert held["gate_id"] is None and held["counterfactual"] is True
    assert held["gate_value"] is None and held["gate_threshold"] is None
    assert held["holds"] == [] and held["unchecked"] == []
    assert held["reason"].startswith("Correlation pauses couldn't be checked this run (pair")
    assert held["clears_when"].startswith("on the next 🏠 Home build")
    assert g["pair_blocked_adds"] == [] and g["cluster_blocked_adds"] == []


def test_wired_cluster_none_and_both_none_hold_too():
    for kw in ({"pair_add_blocks": {}, "cluster_add_blocks": None},
               {"pair_add_blocks": None, "cluster_add_blocks": None}):
        g = _grow([_winner()], corr_gate_wired=True, **kw)
        assert g["add_positions"] == []
        assert [h["check"] for h in g["entry_held_adds"]] == ["corr_unread"], kw


def test_the_corr_unread_hold_writes_no_ledger_row_and_is_not_adds_paused():
    g = _grow([_winner()], corr_gate_wired=True)
    assert gate_ledger.build_suppression_rows(
        g, rec_date=TODAY, source="app", tone="bull", sp500_pct=0.5) == []
    flat = _grow([_winner()], tone="flat", corr_gate_wired=True)
    assert flat["adds_paused"] == [] and flat["add_positions"] == []
    assert flat["entry_held_adds"] == []                      # flat day: no add loop at all


def test_wired_with_both_maps_checked_lets_the_add_proceed():
    g = _grow([_winner()], corr_gate_wired=True, pair_add_blocks={}, cluster_add_blocks={})
    assert [a["ticker"] for a in g["add_positions"]] == ["AAA"] and g["entry_held_adds"] == []


def test_not_wired_is_byte_identical_to_today_even_with_none_maps():
    rows = [_winner(), _winner(ticker="CCC", score=COMPOSITE_BUY + 7)]
    port_kw = ({}, {"pair_add_blocks": None}, {"cluster_add_blocks": None},
               {"pair_add_blocks": None, "cluster_add_blocks": None})
    for kw in port_kw:
        base = _grow(rows, **kw)
        assert _grow(rows, corr_gate_wired=False, **kw) == base
        assert [a["ticker"] for a in base["add_positions"]] == ["CCC", "AAA"]
        assert base["entry_held_adds"] == []
    assert inspect.signature(_grow_today).parameters["corr_gate_wired"].default is False


def test_g26_binds_before_corr_unread_even_when_the_cluster_map_is_none():
    pair, _ = _blocks(OK_COV)
    g = _grow([_winner()], corr_gate_wired=True, pair_add_blocks=pair, cluster_add_blocks=None)
    assert [p["ticker"] for p in g["pair_blocked_adds"]] == ["AAA"]
    assert g["entry_held_adds"] == []
    rows = gate_ledger.build_suppression_rows(g, rec_date=TODAY, source="app",
                                              tone="bull", sp500_pct=0.5)
    assert [r["gate_id"] for r in rows] == ["G-26"]


def test_g25_binds_before_corr_unread_even_when_the_pair_map_is_none():
    _, cluster = _blocks(OK_COV)
    g = _grow([_winner()], corr_gate_wired=True, pair_add_blocks=None, cluster_add_blocks=cluster)
    assert [p["ticker"] for p in g["cluster_blocked_adds"]] == ["AAA"]
    assert g["entry_held_adds"] == []


def test_entry_check_binds_before_corr_unread():
    held = {"AAA": {"stale_as_of": "2026-07-20", "total": 80.0}}
    g = _grow_today(make_port_df([_winner()]), None, [], held, TODAY, 100_000.0,
                    {"tone": "bull"}, corr_gate_wired=True)
    (item,) = g["entry_held_adds"]
    assert item["check"] == "stale" and item["check"] != "corr_unread"


def test_g16_sector_cap_binds_before_corr_unread():
    rows = [_winner(weight=20.0, market_value=20_000.0),
            _winner(ticker="BBB", weight=20.0, score=COMPOSITE_BUY + 3, market_value=20_000.0)]
    g = _grow(rows, corr_gate_wired=True)
    assert g["sector_blocked_adds"], "the scenario must breach the sector cap"
    assert all(h["check"] != "corr_unread" for h in g["entry_held_adds"])


def test_a_thin_sample_is_corr_unmeasured_not_corr_unread():
    pair, _ = _blocks(THIN_COV)
    g = _grow([_winner()], corr_gate_wired=True, pair_add_blocks=pair, cluster_add_blocks=None)
    (item,) = g["entry_held_adds"]
    assert item["check"] == "corr_unmeasured"


def test_corr_unread_binds_before_beta_unknown_and_after_corr_unmeasured():
    src = inspect.getsource(daily_briefing._grow_today)
    i_unmeasured = src.index('return "CORR_UNMEASURED"')
    i_unread = src.index('return "CORR_UNREAD"')
    i_beta = src.index('return "BETA_UNKNOWN"')
    assert i_unmeasured < i_unread < i_beta


def test_build_daily_briefing_passes_corr_gate_wired_straight_through():
    sig = inspect.signature(daily_briefing.build_daily_briefing)
    assert sig.parameters["corr_gate_wired"].default is False
    assert "corr_gate_wired=corr_gate_wired" in inspect.getsource(
        daily_briefing.build_daily_briefing)


def test_the_gate_docstrings_carry_the_dated_d4_reversal_note():
    for fn in (pair_add_gate.add_block_map, cluster_add_gate.add_block_map):
        doc = fn.__doc__
        assert "D4" in doc and "2026-11-30" in doc and "corr_add_unread" in doc, fn.__module__
    assert CORR_MIN_OBS_TRUSTED > 0


# ═════════════════════ app wording helpers (A1-6 app half) ═══════════════════════════
def test_unchecked_caption_says_held_on_a_bull_day_and_keeps_the_old_text_otherwise():
    assert corr_add_unread.unchecked_caption("cluster", "flat") == \
        "🧬 (couldn't check for new correlation pauses this run)"
    assert corr_add_unread.unchecked_caption("pair", "flat") == \
        "🔗 (couldn't check for correlated-pair add pauses this run)"
    assert corr_add_unread.unchecked_caption("cluster", "bull") == (
        "🧬 (couldn't check for new correlation pauses this run — adds are held until "
        "they can be)")
    assert corr_add_unread.unchecked_caption("pair", "bull") == (
        "🔗 (couldn't check for correlated-pair add pauses this run — adds are held until "
        "they can be)")
    for k in ("pair", "cluster"):
        for t in ("bull", "flat"):
            assert "$" not in corr_add_unread.unchecked_caption(k, t)


def test_structural_unverified_text_none_says_held_and_an_empty_map_keeps_couldnt_verify():
    old = ("Couldn't verify which, if any, add-to-winner suggestions this pauses — review "
           "the cluster directly in 🧩 Intelligence → 🧬 Structural Scan.")
    assert corr_add_unread.structural_unverified_text({}) == old
    assert corr_add_unread.structural_unverified_text({"AAA": {}}) == old
    held = corr_add_unread.structural_unverified_text(None)
    assert held.startswith("The correlation check couldn't be built this run, so add-to-winner "
                           "suggestions are held until it can be")
    assert "Couldn't verify" not in held and "$" not in held
    assert "review the cluster directly in 🧩 Intelligence → 🧬 Structural Scan" in held

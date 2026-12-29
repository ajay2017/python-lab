"""EtfBuyBarSplit C4: the G-41 fund up-day SHADOW count.

Producer (daily_briefing._grow_today ETF loop), writer (gate_ledger.build_suppression_rows incl.
the per-session `__MARKET__` marker), registry (G-41 / SHADOW_GATE_IDS / is_shadow_row), the readout
guard (gate_ledger_readout) and every reader of gate_suppressions that could otherwise count a
shadow row. The pre-registered readout rule itself: tests/test_etf_up_day_readout.py.
"""
from __future__ import annotations

import copy
import re
from datetime import date
from pathlib import Path

import pytest

from stock_analyzer import daily_briefing, gate_held_buys as ghb, gate_ledger, gate_ledger_readout as glr
from stock_analyzer import gate_registry, etf_candidates as ec_mod
from stock_analyzer.constants import (
    COMPOSITE_BUY, COMPOSITE_STRONG_BUY, ETF_AUM_THIN_FLOOR_USD, MARKET_TONE_BEAR_PCT,
    MARKET_TONE_BULL_PCT,
)
from stock_analyzer.daily_briefing import _grow_today
from stock_analyzer.macro_calendar import HIGH as _MACRO_HIGH
from tests.conftest import find_item
from tests.conftest import make_port_df_with_book as make_port_df

pytestmark = pytest.mark.fast

_TODAY = date(2026, 7, 27)
_REPO = Path(__file__).parent.parent


# ── builders ────────────────────────────────────────────────────────────────

def _bundle(**over):
    base = {
        "asset_type": "etf", "stale_as_of": None, "etf_available": True,
        "etf_total": COMPOSITE_STRONG_BUY + 5.0,
        "etf_rec": {"label": "Strong Buy", "icon": "x", "rationale": "Cheap and trending."},
        "etf_facts": {"total_assets": ETF_AUM_THIN_FLOOR_USD + 1.0, "net_expense_ratio": 0.03},
        "current_price": 450.0, "atr": 0.0, "stop": 400.0, "entry_lo": 440.0, "entry_hi": 460.0,
        "df": None, "fetched_at": "2026-10-04T12:00:00+00:00",
    }
    base.update(over)
    return base


def _cand(ticker="SPY", group="Broad Market", **over):
    return {"ticker": ticker, "group": group, "bundle": _bundle(**over)}


def _grow(tone, cands, **kw):
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    ctx = {"tone": tone}
    if tone == "flat":
        ctx["sp500_pct"] = 0.2
    if tone == "bull":
        ctx["sp500_pct"] = 0.9
    return _grow_today(port_df, None, [], {}, _TODAY, 100_000.0, ctx, etf_candidates=cands, **kw)


def _shadow(grow):
    return grow["etf_up_day_shadow"]


# ── producer ────────────────────────────────────────────────────────────────

def test_clear_fund_on_flat_day_is_one_shadow_item():
    g = _grow("flat", [_cand(etf_total=80.0)])
    items = _shadow(g)
    assert len(items) == 1
    it = items[0]
    assert it["ticker"] == "SPY" and it["group"] == "Broad Market"
    assert it["gate_id"] == "G-41"
    assert it["composite_score"] == 80.0
    assert it["price"] == 450.0
    assert it["gate_value"] == 0.2
    assert it["gate_threshold"] == MARKET_TONE_BULL_PCT
    assert it["counterfactual"] is True
    assert it["reason"] == "only the up-day rule held it"


def test_score_just_below_bar_is_not_shadowed():
    assert _shadow(_grow("flat", [_cand(etf_total=COMPOSITE_STRONG_BUY - 0.1)])) == []


def test_score_exactly_at_bar_is_shadowed():
    assert len(_shadow(_grow("flat", [_cand(etf_total=COMPOSITE_STRONG_BUY)]))) == 1


def test_aum_unread_is_not_shadowed():
    assert _shadow(_grow("flat", [_cand(etf_facts={"total_assets": None})])) == []
    assert _shadow(_grow("flat", [_cand(etf_facts=None)])) == []


def test_aum_below_floor_is_not_shadowed():
    assert _shadow(_grow("flat", [_cand(etf_facts={"total_assets": ETF_AUM_THIN_FLOOR_USD - 1})])) == []


def test_held_group_is_not_shadowed():
    held = {"ticker": "VOO", "group": "Broad Market", "kind": "held_group",
            "reason": "already hold SPY (same Broad Market exposure)", "bundle": _bundle()}
    g = _grow("flat", [held])
    assert _shadow(g) == []


def test_act_blocked_is_not_shadowed():
    g = _grow("flat", [_cand("SPY")], sold_today={"SPY"})
    assert _shadow(g) == []


def test_sold_sibling_is_not_shadowed():
    g = _grow("flat", [_cand("SPY"), _cand("VOO")], sold_today={"SPY"})
    assert _shadow(g) == []


def test_macro_block_is_not_shadowed():
    macro = [{"impact": _MACRO_HIGH, "date": _TODAY.isoformat(),
              "category": "Fed Policy", "event": "FOMC Decision"}]
    g = _grow("flat", [_cand()], macro_events=macro)
    assert _shadow(g) == []


def test_bull_day_has_no_shadow_item_and_the_fund_is_a_normal_pick():
    g = _grow("bull", [_cand()])
    assert _shadow(g) == []
    assert find_item(g["new_picks"], "SPY") is not None


def test_stale_or_missing_data_fund_is_not_shadowed():
    assert _shadow(_grow("flat", [_cand(stale_as_of="2026-07-01T00:00:00+00:00")])) == []
    assert _shadow(_grow("flat", [_cand(etf_available=False)])) == []
    assert _shadow(_grow("flat", [_cand(etf_total=None)])) == []


def test_lane_didnt_run_key_absent():
    assert "etf_up_day_shadow" not in _grow("flat", None)
    assert "etf_up_day_shadow" not in _grow("flat", [])
    # while etf_screened_out is always present
    assert _grow("flat", None)["etf_screened_out"] == []


def test_lane_ran_with_nothing_is_an_empty_list_not_absent():
    g = _grow("flat", [_cand(etf_total=COMPOSITE_STRONG_BUY - 10)])
    assert g["etf_up_day_shadow"] == []


def test_bear_day_early_return_has_no_key():
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    g = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0,
                    {"tone": "bear", "sp500_pct": -3.0}, etf_candidates=[_cand()])
    assert "etf_up_day_shadow" not in g


def _strip_shadow(monkeypatch, live_tone="flat"):
    """Make the shadow probe (the only etf_newpick_eligible call with tone 'bull' on a non-bull
    day) raise, which the producer must swallow: the live lane is then exactly the no-shadow lane.
    On a bull day there is no probe, so nothing is stripped."""
    real = ec_mod.etf_newpick_eligible

    def boom(bundle, tone):
        if tone == "bull" and live_tone != "bull":
            raise RuntimeError("shadow probe blew up")
        return real(bundle, tone)
    monkeypatch.setattr(ec_mod, "etf_newpick_eligible", boom)


@pytest.mark.parametrize("tone", ["flat", "bull"])
def test_live_lane_outputs_are_identical_with_and_without_the_shadow(tone, monkeypatch):
    cands = [_cand("SPY", etf_total=80.0), _cand("VOO", etf_total=80.0),
             _cand("QQQ", "Nasdaq", etf_total=60.0),
             _cand("XYZ", "Other", etf_facts={"total_assets": None})]
    with_shadow = _grow(tone, copy.deepcopy(cands))
    _strip_shadow(monkeypatch, tone)
    without = _grow(tone, copy.deepcopy(cands))
    assert with_shadow["new_picks"] == without["new_picks"]
    assert with_shadow["etf_screened_out"] == without["etf_screened_out"]


def test_shadow_raising_never_breaks_the_live_lane(monkeypatch):
    _strip_shadow(monkeypatch)
    g = _grow("flat", [_cand(etf_total=80.0)])
    assert g["etf_up_day_shadow"] == []          # skipped, not raised
    assert g["new_picks"] == [] and g["etf_screened_out"] == []


def test_shadow_probe_does_not_mutate_the_bundle():
    c = _cand(etf_total=80.0)
    before = copy.deepcopy(c)
    _grow("flat", [c])
    assert c == before


def test_flat_day_screen_out_suppression_uses_the_reason_constant():
    # non-bull days still hide the trivial "bull days only" reason; a bull day still shows others
    g = _grow("flat", [_cand()])
    assert g["etf_screened_out"] == []
    g2 = _grow("bull", [_cand(etf_facts={"total_assets": None})])
    assert [e["reason"] for e in g2["etf_screened_out"]] == ["fund size unknown"]
    src = (_REPO / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    assert '_why != "bull days only"' not in src
    assert "_why != etf_candidates_mod.REASON_BULL_DAYS_ONLY" in src


def test_shadow_survives_the_trend_and_group_cap_dict_copies():
    from stock_analyzer import group_cap, trend_hold
    g = _grow("flat", [_cand(etf_total=80.0)])
    assert "etf_up_day_shadow" in group_cap.apply_to_grow(g, {"state": "unread"})
    assert "etf_up_day_shadow" in trend_hold.apply_to_grow(g, {"state": "clear"})
    assert "etf_up_day_shadow" in trend_hold.apply_to_grow(g, None)


def test_unread_tone_early_return_does_not_carry_the_key():
    # the unread-tone hold returns before the ETF lane: the key is absent, so no marker is written
    port_df = make_port_df([{"ticker": "HELD", "weight": 10.0}])
    g = _grow_today(port_df, None, [], {}, _TODAY, 100_000.0,
                    {"tone": "flat", "tone_available": False}, etf_candidates=[_cand()])
    assert "etf_up_day_shadow" not in g
    assert _g41(_rows(g)) == []


# ── writer ──────────────────────────────────────────────────────────────────

_SHADOW_ITEM = {"ticker": "SPY", "group": "Broad Market", "gate_id": "G-41",
                "composite_score": 80.0, "price": 450.0, "gate_value": 0.2,
                "gate_threshold": MARKET_TONE_BULL_PCT, "counterfactual": True,
                "reason": "only the up-day rule held it"}


def _rows(grow, *, source="cron", tone="flat", pct=0.2):
    return gate_ledger.build_suppression_rows(grow, rec_date=_TODAY, source=source,
                                              tone=tone, sp500_pct=pct)


def _g41(rows):
    return [r for r in rows if r["gate_id"] == "G-41"]


def test_cron_flat_day_one_item_writes_one_fund_row_and_one_marker():
    rows = _g41(_rows({"entry_hold": None, "etf_up_day_shadow": [dict(_SHADOW_ITEM)]}))
    assert len(rows) == 2
    fund = next(r for r in rows if r["ticker"] == "SPY")
    mk = next(r for r in rows if r["ticker"] == "__MARKET__")
    assert fund["lane"] == "shadow" and fund["counterfactual"] is True
    assert fund["composite_score"] == 80.0 and fund["price_at_suppress"] == 450.0
    assert fund["tone"] == "flat" and fund["source"] == "cron"
    assert mk == {
        "ticker": "__MARKET__", "gate_id": "G-41", "lane": "shadow", "counterfactual": False,
        "gate_value": 0.2, "gate_threshold": MARKET_TONE_BULL_PCT, "tone": "flat",
        "composite_score": None, "momentum_score": None, "sector": None,
        "price_at_suppress": None, "reason": None, "rec_date": _TODAY.isoformat(),
        "source": "cron",
    }


def test_bull_day_empty_bucket_writes_the_marker_only():
    rows = _g41(_rows({"entry_hold": None, "etf_up_day_shadow": []}, tone="bull", pct=0.9))
    assert [r["ticker"] for r in rows] == ["__MARKET__"]
    assert rows[0]["tone"] == "bull" and rows[0]["gate_value"] == 0.9


def test_app_source_writes_no_g41_rows_at_all():
    g = {"entry_hold": None, "etf_up_day_shadow": [dict(_SHADOW_ITEM)]}
    assert _g41(_rows(g, source="app")) == []


@pytest.mark.parametrize("check", ["trend", "trend_unread"])
def test_trend_days_write_no_g41_rows(check):
    g = {"entry_hold": {"check": check}, "etf_up_day_shadow": [dict(_SHADOW_ITEM)]}
    assert _g41(_rows(g)) == []


def test_any_other_entry_hold_writes_nothing_at_all():
    g = {"entry_hold": {"check": "tone_not_today"}, "etf_up_day_shadow": [dict(_SHADOW_ITEM)]}
    assert _rows(g) == []


def test_bear_day_writes_only_g23():
    g = {"entry_hold": None, "etf_up_day_shadow": [dict(_SHADOW_ITEM)]}
    rows = _rows(g, tone="bear", pct=MARKET_TONE_BEAR_PCT - 1)
    assert [r["gate_id"] for r in rows] == ["G-23"]


def test_grow_none_is_still_empty():
    assert _rows(None) == []


def test_bucket_key_absent_writes_no_marker_and_no_rows():
    assert _g41(_rows({"entry_hold": None})) == []
    assert _g41(_rows({})) == []


def test_unread_tone_writes_no_marker():
    assert _g41(_rows({"entry_hold": None, "etf_up_day_shadow": []}, tone=None)) == []


def test_marker_is_one_per_session_even_with_several_funds():
    items = [dict(_SHADOW_ITEM), dict(_SHADOW_ITEM, ticker="VOO")]
    rows = _g41(_rows({"entry_hold": None, "etf_up_day_shadow": items}))
    assert sorted(r["ticker"] for r in rows) == ["SPY", "VOO", "__MARKET__"]


def test_item_without_gate_id_is_still_skipped():
    it = dict(_SHADOW_ITEM)
    it.pop("gate_id")
    rows = _g41(_rows({"entry_hold": None, "etf_up_day_shadow": [it]}))
    assert [r["ticker"] for r in rows] == ["__MARKET__"]


def test_producer_output_feeds_the_writer_end_to_end():
    g = _grow("flat", [_cand(etf_total=80.0)])
    rows = _g41(_rows(g))
    assert sorted(r["ticker"] for r in rows) == ["SPY", "__MARKET__"]


# ── registry ────────────────────────────────────────────────────────────────

def test_g41_is_registered_with_the_shadow_wording():
    assert "G-41" in gate_registry.GATE_IDS
    assert "SHADOW" in gate_registry.GATE_IDS["G-41"]
    assert gate_registry.SHADOW_GATE_IDS == frozenset({"G-41"})
    assert gate_registry.SHADOW_LANE == "shadow"


def test_g41_is_in_exactly_one_held_buys_set_and_never_a_held_call():
    assert "G-41" in ghb.SHADOW_GATES
    assert "G-41" not in ghb.HELD_CALL_IDS
    assert "G-41" not in ghb.SELL_SIDE_CONFLICT_GATES | ghb.NO_TICKER_GATES | ghb.OWNER_CAUSED_GATES


def test_is_shadow_row():
    f = gate_registry.is_shadow_row
    assert f({"lane": "shadow", "gate_id": "G-41"})
    assert f({"lane": "SHADOW"})
    assert f({"gate_id": "G-41", "lane": None})
    assert f({"gate_id": " G-41 "})
    assert not f({"lane": "new_pick", "gate_id": "G-37g"})
    assert not f({"lane": float("nan"), "gate_id": None})
    assert not f(None) and not f("G-41") and not f(5)
    assert not f({})


# ── readout guard ───────────────────────────────────────────────────────────

def _srow(**over):
    base = {"ticker": "SPY", "gate_id": "G-41", "lane": "shadow", "source": "cron",
            "counterfactual": True, "tone": "flat", "rec_date": date(2026, 1, 5),
            "price_at_suppress": 450.0, "composite_score": 80.0}
    base.update(over)
    return base


def _enrich(rows):
    def no_fetch(*a, **k):
        raise AssertionError("a shadow row must never be priced")
    return glr.enrich_and_grade(
        rows, today=date(2027, 6, 30), spy_close_by_date={}, historical_close_fn=no_fetch,
        horizon_trading_days=30, composite_buy=COMPOSITE_BUY)


def test_shadow_fund_row_and_marker_are_tagged_shadow_and_never_priced():
    marker = _srow(ticker="__MARKET__", counterfactual=False, composite_score=None,
                   price_at_suppress=None)
    out = _enrich([_srow(), marker])
    assert [r["status"] for r in out] == ["shadow", "shadow"]
    assert all(r["alpha_pct"] is None for r in out)
    assert glr.STATUS_SHADOW == "shadow"


def test_shadow_check_precedes_the_market_wide_check():
    marker = _srow(ticker="__MARKET__")
    assert _enrich([marker])[0]["status"] == "shadow"


def test_grade_by_gate_with_all_gate_ids_has_no_g41_entry():
    enriched = _enrich([_srow(), _srow(ticker="__MARKET__")])
    graded = glr.grade_by_gate(
        enriched, gate_ids=tuple(gate_registry.GATE_IDS.keys()),
        min_calls=1, firm_calls=2, min_tickers=1)
    ids = [g["gate_id"] for g in graded]
    assert "G-41" not in ids
    assert len(ids) == len(gate_registry.GATE_IDS) - 1


def test_a_nonshadow_row_is_graded_as_before():
    out = glr.enrich_and_grade(
        [_srow(gate_id="G-37g", lane="new_pick", counterfactual=False)],
        today=date(2026, 1, 6), spy_close_by_date={}, historical_close_fn=lambda *a: None,
        horizon_trading_days=30, composite_buy=COMPOSITE_BUY)
    assert out[0]["status"] == "excluded_counterfactual_false"


# ── readers (EtfBuyBarSplit C4 §5 audit) ────────────────────────────────────

_FUND = _srow()
_MARK = _srow(ticker="__MARKET__", counterfactual=False, composite_score=None,
              price_at_suppress=None, suppressed_at="2027-01-12T14:47:03+00:00")


def test_prepare_holds_ignores_shadow_rows():
    assert ghb.prepare_holds([_FUND, _MARK]) == {}


def test_prepare_withdrawals_ignores_shadow_rows():
    from stock_analyzer import entry_call_action as eca
    assert eca.prepare_withdrawals([dict(_FUND, suppressed_at="2027-01-12T14:47:03+00:00"), _MARK]) == {}


def test_ledger_held_calls_ignores_shadow_rows():
    from stock_analyzer import enter_now_readout as eno
    assert eno.ledger_held_calls([_FUND, _MARK]) == []


def test_trend_hold_notice_ignores_shadow_rows():
    from stock_analyzer import recommendations_history as rh
    assert rh.trend_hold_notice([_FUND, _MARK], date(2026, 1, 1), date(2027, 12, 31)) is None


def test_performance_review_gates_section_drops_shadow_rows():
    from stock_analyzer import performance_review as pr
    out = pr._build_gates_section(
        [_FUND, _MARK], period_start=date(2025, 1, 1), period_end=date(2027, 12, 31),
        today=date(2027, 6, 30), spy_prices_by_date={}, historical_close_fn=lambda *a: None,
        gate_min_calls=1, gate_firm_calls=2, gate_min_tickers=1, gate_horizon_days=30,
        composite_buy=COMPOSITE_BUY, gate_ids=tuple(gate_registry.GATE_IDS))
    assert out == {"status": "empty", "by_gate": [], "enriched_rows": []}


def test_performance_review_gates_csv_never_lists_a_shadow_row():
    from stock_analyzer import performance_review as pr
    real = _srow(gate_id="G-37g", lane="new_pick", ticker="AAA")
    out = pr._build_gates_section(
        [_FUND, _MARK, real], period_start=date(2025, 1, 1), period_end=date(2027, 12, 31),
        today=date(2027, 6, 30), spy_prices_by_date={}, historical_close_fn=lambda *a: None,
        gate_min_calls=1, gate_firm_calls=2, gate_min_tickers=1, gate_horizon_days=30,
        composite_buy=COMPOSITE_BUY, gate_ids=tuple(gate_registry.GATE_IDS))
    assert out["status"] == "ok"
    assert {r["gate_id"] for r in out["enriched_rows"]} == {"G-37g"}
    assert "G-41" not in [g["gate_id"] for g in out["by_gate"]]


def test_gate_readout_page_filters_shadow_rows_before_grading():
    src = (_REPO / "app.py").read_text(encoding="utf-8")
    i = src.index("_rnt_rows = db.load_gate_suppressions()")
    j = src.index("gate_ledger_readout.enrich_and_grade(", i)
    assert "gate_registry.is_shadow_row" in src[i:j]


def test_gate_holds_on_day_reader_is_only_asked_for_watchlist_ids():
    from stock_analyzer.gate_ledger import WATCHLIST_HOLD_LABELS
    assert "G-41" not in WATCHLIST_HOLD_LABELS


def test_cron_debrief_and_monthly_readers_pass_the_raw_ledger_to_lane_filtered_readers():
    # cron_runner.py :4904 / :5251 hand the ledger straight to debrief_entry_calls /
    # monthly_entry_calls, which read it only through entry_call_action.prepare_withdrawals
    # (WITHDRAWAL_LANES = entry_held / downgrade): a shadow lane can never match.
    from stock_analyzer import entry_call_action as eca
    assert "shadow" not in eca.WITHDRAWAL_LANES
    assert "shadow" not in ghb.HELD_CALL_GATES

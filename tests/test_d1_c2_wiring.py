"""D1 C2 (docs/plans/falling-name-hold.md; spec c:/tmp/planner_1229/d1_c2_build_spec.md): the own-chart
BUY hold (`stock_analyzer.own_chart_hold`) wired into the entry checks as gate G-42.

Covers `entry_eligibility` (DEFAULT_CHECKS order, `check_deterioration`, the abstention set, the
labels, the Analysis "Own chart" tile and banner), `watchlist_advisor` (G-42 ledger kind, the held
card's title / `chart_hold`, the candidate chart lines now read from the SAME read as the hold),
`gate_ledger` / `gate_registry` / `gate_held_buys`, the Research label, the redeploy leg, Home's
lane, and the cron Watchlist (`checks_held`, `chart_held`, the young count, the lane failure).

No network, no DB, no live clock.
"""
from __future__ import annotations

import math
import re
from datetime import date

import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import buy_decision as bd
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import exit_advisor as xa
from stock_analyzer import gate_held_buys as ghb
from stock_analyzer import gate_ledger
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import own_chart_hold as och
from stock_analyzer import redeploy_buy_check as rbc
from stock_analyzer import research_report as rr
from stock_analyzer import watchlist_advisor as wa
from stock_analyzer import watchlist_lane as wl
from stock_analyzer import watchlist_lane_checks
from stock_analyzer.gate_registry import GATE_IDS
from tests.test_entry_hold_c4b import _run_scan
from tests.test_redeploy_buy_check import _bundle as _rb_bundle, _decide as _rb_decide
from tests.test_trend_hold_a1 import HOLD_S
from tests.test_watchlist_entry_cron import FLAT_CTX, SEMIS, TODAY as CRON_TODAY
from tests.test_watchlist_entry_cron import _bundle as _cron_bundle
from tests.test_watchlist_entry_cron import _wle as _cron_wle
from tests.test_watchlist_lane_decide import _alloc, _card as _lane_card, _decide as _lane_decide

pytestmark = pytest.mark.fast

AS_OF = date(2026, 12, 28)                      # a Monday; the last completed bar is Thu 12-24
FLAT = {"tone": "flat", "sp500_pct": -0.1, "available": True, "source": "live", "as_of": None}
CLEAR_MAP = {"sectors": set(), "reasons": {}}
GOOD_NEWS = {"compound": 0.1, "n": 3, "headline": "fine"}
GIDS = {"tone": "G-29", "macro": "G-28", "trend": "G-37", "stretch": "G-40",
        "deterioration": "G-42"}


@pytest.fixture(autouse=True)
def _no_group_read(monkeypatch):
    monkeypatch.setattr(hae.group_cap_surfaces, "read_for_ctx",
                        lambda ctx, today: {"state": "not_applicable"})


# ── fixtures ─────────────────────────────────────────────────────────────────
def _frame(closes, end="2026-12-24", hi=0.5, lo=0.5):
    idx = pd.bdate_range(end=end, periods=len(closes))
    c = pd.Series(list(closes), index=idx, dtype=float)
    return pd.DataFrame({"Open": c, "High": c + hi, "Low": c - lo, "Close": c})


def _bundle(price=85.0, closes=None, asset_type=None, **over):
    """Flat 100 for 70 sessions (SMA50 100, peak 100, ATR 1.0): 85 reads EXIT (15% under the
    high, under the average, line 12), clear price 88.01."""
    b = {"df": _frame(closes if closes is not None else [100.0] * 70), "current_price": price}
    if asset_type is not None:
        b["asset_type"] = asset_type
    b.update(over)
    return b


def _check(bundle, **kw):
    base = dict(bundle=bundle, as_of=AS_OF, tone_state=FLAT, macro_map=CLEAR_MAP, news=GOOD_NEWS,
                gate_ids=GIDS)
    base.update(kw)
    return ee.entry_check(**base)


def _data(price=85.0, closes=None, asset_type=None, **over):
    d = {"total": 70.0, "rec": {"label": "Buy"}, "current_price": price, "entry_lo": price - 5.0,
         "entry_hi": price + 1.0, "stop": price - 10.0, "targets": {"base": price + 40.0},
         "earnings": None, "df": _frame(closes if closes is not None else [100.0] * 70)}
    if asset_type is not None:
        d["asset_type"] = asset_type
    d.update(over)
    return d


def _ctx(**over):
    c = {"tone_state": FLAT, "macro_map": CLEAR_MAP, "news": GOOD_NEWS, "sector": "Technology",
         "as_of": AS_OF}
    c.update(over)
    return c


def _card(data=None, ctx=None, ticker="XYZ", **kw):
    return wa.build_watchlist_recommendation(ticker, data or _data(),
                                             entry_ctx=_ctx() if ctx is None else ctx, **kw)


# a name EXIT-held AND stretched: 30 bars at 100 then 40 at 70 (SMA50 76), price 74
_STACK_CLOSES = [100.0] * 30 + [70.0] * 40


# ═════════════════ 1. entry_eligibility ═════════════════
def test_default_checks_order_puts_deterioration_after_stretch_before_the_dispute():
    names = [fn.__name__ for fn in ee.DEFAULT_CHECKS]
    assert names[-3:] == ["check_stretch", "check_deterioration", "check_price_dispute"]
    assert names.index("check_trend") < names.index("check_stretch")


def test_check_deterioration_not_wired_without_as_of_is_none():
    assert ee.check_deterioration({"bundle": _bundle(), "as_of": None}) is None
    assert ee.check_deterioration({"bundle": _bundle()}) is None


def test_check_deterioration_hold_carries_the_gate_id_and_the_clear_price():
    h = ee.check_deterioration({"bundle": _bundle(), "as_of": AS_OF, "gate_ids": GIDS})
    assert h["kind"] == "hold" and h["check"] == "deterioration" and h["gate_id"] == "G-42"
    assert h["clear_price"] == 88.01 and math.isclose(h["gate_value"], 15.0)
    assert math.isclose(h["gate_threshold"], 12.0)
    # no gate ids dict: the hold stands, the id is None (a surface that ledgers nothing)
    h2 = ee.check_deterioration({"bundle": _bundle(), "as_of": AS_OF})
    assert h2["kind"] == "hold" and h2["gate_id"] is None


def test_check_deterioration_has_no_grow_lane_bypass():
    # unlike check_stretch: Grow Today holds this check too, so a Grow-lane name is not exempt
    for lane in (True, False, None):
        h = ee.check_deterioration({"bundle": _bundle(), "as_of": AS_OF, "grow_lane": lane,
                                    "gate_ids": GIDS})
        assert h["kind"] == "hold" and h["gate_id"] == "G-42", lane


def test_deterioration_unread_is_an_abstention_and_never_binds_over_a_policy_hold():
    assert och.CHECK_UNREAD in ee._ABSTENTION_CHECKS
    unread = {"check": "deterioration_unread", "reason": "x"}
    policy = {"check": "news", "reason": "y"}
    assert ee._binding_hold([unread, policy]) is policy
    assert ee._binding_hold([policy, unread]) is policy
    assert ee._binding_hold([unread]) is unread
    # through entry_check: an unreadable chart plus negative news binds to the news
    bad_news = {"compound": -0.9, "n": 3, "headline": "bad"}
    res = _check(_bundle(df=None), news=bad_news)
    assert "deterioration_unread" in [h["check"] for h in res["holds"]]
    assert res["binding"]["check"] == "news"


def test_entry_check_exit_alone_holds_with_g42_and_stays_ineligible():
    res = _check(_bundle())
    assert res["eligible"] is False
    assert [h["check"] for h in res["holds"]] == ["deterioration"]
    assert res["binding"]["gate_id"] == "G-42"


def test_entry_check_trend_binds_before_the_chart_hold():
    res = _check(_bundle(), trend_state=HOLD_S)
    assert [h["check"] for h in res["holds"]] == ["trend", "deterioration"]
    assert res["binding"]["check"] == "trend" and res["binding"]["gate_id"] == "G-37"


def test_entry_check_stretch_binds_before_the_chart_hold():
    res = _check(_bundle(price=74.0, closes=_STACK_CLOSES))
    assert [h["check"] for h in res["holds"]] == ["stretch", "deterioration"]
    assert res["binding"]["check"] == "stretch" and res["binding"]["gate_id"] == "G-40"


def test_entry_check_macro_binds_before_the_chart_hold():
    res = _check(_bundle(), macro_map={"sectors": {"Technology"}, "reasons": {"Technology": "CPI"}},
                 sector="Technology")
    assert res["binding"]["check"] == "macro" and res["binding"]["gate_id"] == "G-28"
    assert "deterioration" in [h["check"] for h in res["holds"]]


def test_entry_check_clear_is_a_passed_note_and_young_survives_the_copy_tuple():
    res = _check(_bundle(price=100.0))
    note = next(p for p in res["passed"] if p["check"] == "deterioration")
    assert "young" not in note and res["eligible"] is True
    young = _check(_bundle(price=100.0, closes=[100.0] * 30))           # 30 completed bars
    note = next(p for p in young["passed"] if p["check"] == "deterioration")
    assert note["young"] is True and "doesn't apply" in note["detail"]


def test_labels_for_both_deterioration_kinds_and_the_other_namespace_is_untouched():
    assert ee.HELD_KIND_LABELS["deterioration"] == "own chart reads EXIT"
    assert ee.HELD_KIND_LABELS["deterioration_unread"] == "own chart couldn't be read"
    assert ee.held_label({"hold_kind": "deterioration"}) == "Held: own chart reads EXIT"
    from stock_analyzer import fixed_trim_session as fts
    assert fts.KIND_DETERIORATION == "deterioration"
    assert fts._LABEL[fts.KIND_DETERIORATION] == "Deterioration trim"     # its own map, unchanged
    assert fts._LABEL is not ee.HELD_KIND_LABELS


def test_analysis_tile_is_appended_last_and_every_existing_index_holds():
    base = {"entry_checked": True, "holds": [], "unchecked": [], "passed": []}
    before = ee.analysis_gate_tiles(base)
    held = {**base, "holds": [ee.check_deterioration(
        {"bundle": _bundle(), "as_of": AS_OF, "gate_ids": GIDS})]}
    tiles = ee.analysis_gate_tiles(held)
    assert [t["label"] for t in tiles[:len(before)]] == [t["label"] for t in before]
    assert tiles[-1]["label"] == "Own chart" and tiles[-1]["state"] is False
    assert "88.01" in tiles[-1]["detail"]                                # the held state shows the clear price
    ok = {**base, "passed": [{"check": "deterioration", "detail": "10.0% below its 3-month high"}]}
    assert ee.analysis_gate_tiles(ok)[-1] == {"label": "Own chart", "state": True,
                                              "detail": "10.0% below its 3-month high"}
    young = {**base, "passed": [{"check": "deterioration", "young": True, "detail": "too young"}]}
    assert ee.analysis_gate_tiles(young)[-1]["state"] is None
    unread = {**base, "holds": [{"check": "deterioration_unread", "reason": "r"}]}
    t = ee.analysis_gate_tiles(unread)[-1]
    assert t["label"] == "Own chart" and t["state"] is False and "couldn't be read" in t["detail"]
    crashed = {**base, "crashed": True}
    assert ee.analysis_gate_tiles(crashed)[-1] == {"label": "Own chart", "state": None,
                                                   "detail": "not checked"}
    assert ee.analysis_gate_tiles({**base})[-1]["label"] != "Own chart"   # nothing left: no tile


def _banner_decision(holds, binding):
    return {"entry_checked": True, "offer_size": False, "holds": holds, "hold": binding,
            "passed": [], "unchecked": []}


def test_analysis_banner_prints_clears_when_once_and_never_stands_on_its_own_numbers():
    h = ee.check_deterioration({"bundle": _bundle(), "as_of": AS_OF, "gate_ids": GIDS})
    b = ee.analysis_hold_banner(_banner_decision([h], h))
    assert b["title"] == "Not a buy today — its own chart reads EXIT"
    assert b["body"].count("Clears when") == 1 and "88.01" in b["body"]
    assert "stands on its own numbers" not in b["body"]


def test_analysis_banner_beside_another_binding_hold_never_stands_on_its_own_numbers():
    chart = ee.check_deterioration({"bundle": _bundle(), "as_of": AS_OF, "gate_ids": GIDS})
    stale = {"check": "stale", "reason": "data is old", "clears_when": "it refreshes",
             "gate_id": None}
    b = ee.analysis_hold_banner(_banner_decision([stale, chart], stale))
    assert "stands on its own numbers" not in b["body"]
    assert "Also:" in b["body"] and "own chart reads EXIT" in b["body"]


def test_analysis_shares_label_names_the_chart_hold():
    h = ee.check_deterioration({"bundle": _bundle(), "as_of": AS_OF, "gate_ids": GIDS})
    assert ee.analysis_shares_label({"hold": h}) == "— (on hold: own chart reads EXIT)"


# ═════════════════ 2. watchlist_advisor ═════════════════
def test_held_card_for_exit_alone_is_titled_and_ledgered_as_g42():
    c = _card()
    assert c["action"] == "ENTRY_HELD" and c["hold_kind"] == "deterioration"
    assert c["title"] == "XYZ — Own Chart Reads EXIT, Held Today"
    assert "Ready on Its Own Numbers" not in c["title"]
    assert "setup is a go" not in c["detail"] and "setup is a go" not in c["summary"]
    assert c["suppression_kind"] == "entry_deterioration"
    assert c["deterioration_warning"] is None                        # no 📉 caption on a held-EXIT card
    assert "88.01" in c["hold_reason"] and c["hold_reason"].endswith("88.01")


def test_f2_title_keys_on_any_deterioration_hold_not_only_the_binding_one():
    for kw in (dict(ctx=_ctx(trend_state=HOLD_S)),):
        c = _card(**kw)
        assert c["hold_kind"] == "trend"
        assert c["title"] == "XYZ — Own Chart Reads EXIT, Held Today"
        assert "Ready on Its Own Numbers" not in c["title"] and "setup is a go" not in c["detail"]
        assert c["deterioration_warning"] is None
        assert c["suppression_kind"] == "entry_trend"               # the G-37 row is unchanged
    st = _card(_data(price=74.0, closes=_STACK_CLOSES))
    assert st["hold_kind"] == "stretch"
    assert st["title"] == "XYZ — Own Chart Reads EXIT, Held Today"
    assert "setup is a go" not in st["detail"]
    assert st["suppression_kind"] == "entry_stretch"                # the G-40 row is unchanged


def test_a_card_held_only_for_another_reason_keeps_its_old_title():
    c = _card(_data(price=100.0), _ctx(tone_state={**FLAT, "tone": "bear", "sp500_pct": -1.2}))
    assert c["action"] == "ENTRY_HELD" and c["title"] == "XYZ — Ready on Its Own Numbers, Held Today"
    assert c["chart_hold"] is None


def test_f3_chart_hold_carries_the_clear_price_reason_and_asset_without_widening_norm():
    c = _card()
    ch = c["chart_hold"]
    assert set(ch) == {"clear_price", "asset", "reason", "clears_when"}
    assert ch["clear_price"] == 88.01 and ch["asset"] == "stock"
    assert ch["reason"] == c["hold_reason"] and "88.01" in ch["clears_when"]
    # `_norm` is unchanged: the card's holds keep only the six normalised keys
    assert set(c["holds"][0]) == {"check", "gate_id", "reason", "clears_when", "gate_value",
                                  "gate_threshold"}
    assert _card(_data(asset_type="etf"))["chart_hold"]["asset"] == "etf"


def test_f4_the_home_relayed_reason_ends_with_the_card_clear_price():
    c = _card()
    num = re.search(r"([0-9]+\.[0-9]{2})$", c["hold_reason"]).group(1)
    assert float(num) == c["chart_hold"]["clear_price"]


def test_hold_suppression_kind_rules():
    f = wa._hold_suppression_kind
    d, pd_, tr, st = ({"check": k} for k in ("deterioration", "price_dispute", "trend", "stretch"))
    un = {"check": "deterioration_unread"}
    assert f("deterioration", [d]) == "entry_deterioration"
    assert f("deterioration", [d, pd_]) == "entry_deterioration"           # a dispute is allowed beside
    assert f("deterioration", [d, tr]) is None and f("deterioration", [d, st]) is None
    assert f("deterioration_unread", [un]) is None                            # an abstention writes nothing
    assert f("trend", [tr, d]) == "entry_trend" and f("trend", [tr, un]) == "entry_trend"
    assert f("stretch", [st, d]) == "entry_stretch" and f("stretch", [st, un]) == "entry_stretch"
    assert f("deterioration", [d], chart_asset="etf") is None                  # R2: no row for a fund
    assert f("trend", [tr, d], chart_asset="etf") == "entry_trend"             # a fund's trend row stays
    assert f("stretch", [st, d], chart_asset="etf") == "entry_stretch"


def test_an_etf_card_held_only_by_exit_writes_no_ledger_row_but_is_held():
    c = _card(_data(asset_type="etf"))
    assert c["action"] == "ENTRY_HELD" and c["hold_kind"] == "deterioration"
    assert c["suppression_kind"] is None
    assert gate_ledger.build_watchlist_suppression_rows(
        [c], rec_date=AS_OF, source="app") == []


def test_unread_chart_is_a_held_card_with_no_ledger_row():
    c = _card(_data(df=None))
    assert c["action"] == "ENTRY_HELD" and c["hold_kind"] in ("stretch_unread", "deterioration_unread")
    c2 = wa.build_watchlist_recommendation("XYZ", {**_data(), "df": _frame([100.0] * 70).drop(
        columns=["High"])}, entry_ctx=_ctx())
    assert c2["suppression_kind"] is None


def test_gate_ids_dict_in_the_advisor_names_g42():
    src = open(wa.__file__, encoding="utf-8").read()
    assert '"deterioration": "G-42"' in src


# ── R4: every Watchlist chart line comes from the same read as the hold ──────────────
def test_r4_as_of_none_never_falls_back_to_the_old_reader():
    from tests.test_watchlist_advisor import _det_df
    for ctx in (None, {**_ctx(), "as_of": None}):
        rec = wa.build_watchlist_recommendation("XYZ", _data(price=100.0, df=_det_df(),
                                                             entry_lo=95.0, entry_hi=101.0),
                                                entry_ctx=ctx)
        assert rec["action"] == "ENTER_NOW"
        assert rec["deterioration_warning"] is None and "deterioration_chart_only" not in rec
        assert "own chart" not in rec["summary"]                  # no as_of: no clause either


def test_r4_a_watch_tier_chart_on_a_buy_carries_the_clause_from_the_new_read():
    # D1 C6 (D2): the caption is retired; the clause is folded into the buy's own reason
    c = _card(_data(price=92.0))                       # 8% under the high: WATCH, not held
    assert c["action"] == "ENTER_NOW"
    assert c["deterioration_warning"] is None and "deterioration_chart_only" not in c
    assert ("Every entry check passes (its own chart is 8.0% below its 3-month high and under its "
            "50-day average, short of the EXIT line that would hold it): open the position today."
            ) in c["summary"]
    assert c["institutional_lens"] == ""


def test_r4_no_enter_now_card_ever_carries_an_exit_tier_line():
    """Blocking: the hold and the buy's chart clause are ONE read. A grid of prices across the line,
    over a frame whose TODAY partial bar (dated as_of) would flip the old reader."""
    base = [100.0] * 70
    flip = _frame(base + [60.0], end=AS_OF.isoformat())        # a partial bar dated as_of, Close 60
    saw_buy = saw_held = False
    for closes_df in (_frame(base), flip):
        for p10 in range(800, 1010, 5):
            price = p10 / 10
            d = _data(price=price, entry_lo=price - 3.0, entry_hi=price + 1.0,
                      stop=price - 8.0, targets={"base": price + 35.0})
            d["df"] = closes_df
            c = _card(d)
            if c["action"] == "ENTER_NOW":
                saw_buy = True
                d_ = och.decide(och.read(closes_df, AS_OF), price)
                assert d_["state"] == "clear", price                 # never a buy at an EXIT price
                assert "reads EXIT" not in c["summary"], price
                assert c["deterioration_warning"] is None and "deterioration_chart_only" not in c
            if c["action"] == "ENTRY_HELD" and c["hold_kind"] == "deterioration":
                saw_held = True
    assert saw_buy and saw_held


def test_r4_exit_advisor_tier_classifier_and_assess_holding_are_untouched():
    # the held-name exit path: the same scalars, the same tiers (a pin, not a re-derivation)
    t = xa.classify_deterioration_tier
    kw = dict(price=88.0, avg_cost=100.0, dollar_pnl=-500.0, age_days=30)
    assert t(dd_from_peak_pct=13.0, atr_pct=1.0, trend_broken_now=True, below_ma_count=3,
             rel_strength=-5.0, **kw) == xa.EXIT
    assert t(dd_from_peak_pct=9.0, atr_pct=1.0, trend_broken_now=True, below_ma_count=3,
             rel_strength=-5.0, price=91.0, avg_cost=91.0, dollar_pnl=0.0, age_days=30) == xa.TRIM
    assert t(dd_from_peak_pct=7.0, atr_pct=1.0, trend_broken_now=True, below_ma_count=1,
             rel_strength=0.0, price=93.0, avg_cost=93.0, dollar_pnl=0.0, age_days=30) == xa.WATCH
    assert not hasattr(xa, "_CANDIDATE_TIER_PHRASE")           # the candidate caption is gone (D1 C6)


def test_watch_line_is_a_watch_clear_only_and_none_when_unread():
    s = och.read(_frame([100.0] * 70), AS_OF)
    assert och.watch_line(och.decide(s, 92.0)).startswith("its own chart is 8.0% below")
    assert och.watch_line(och.decide(s, 85.0)) is None        # EXIT: a hold
    assert och.watch_line(och.decide(s, 99.0)) is None        # no tier
    assert och.watch_line(och.decide(s, None)) is None
    assert och.watch_line(och.decide(None, 90.0)) is None
    assert not hasattr(och, "candidate_flag")


# ═════════════════ 3. ledger / registry / held buys ═════════════════
def _rows(cards, **kw):
    return gate_ledger.build_watchlist_suppression_rows(cards, rec_date=AS_OF, source="cron", **kw)


def test_g42_ledger_row_for_exit_alone():
    rows = _rows([_card()])
    assert len(rows) == 1
    r = rows[0]
    assert r["gate_id"] == "G-42" and r["lane"] == "downgrade" and r["counterfactual"] is True
    assert math.isclose(r["gate_value"], 15.0) and math.isclose(r["gate_threshold"], 12.0)
    assert r["reason"] and "own chart" in r["reason"].lower() and r["price_at_suppress"] == 85.0
    assert gate_ledger._WATCHLIST_ACTION["entry_deterioration"] == "ENTRY_HELD"
    assert gate_ledger.WATCHLIST_HOLD_LABELS["G-42"] == "own chart reads EXIT"


def test_trend_plus_exit_and_stretch_plus_exit_rows_are_unchanged():
    trend_rows = _rows([_card(ctx=_ctx(trend_state=HOLD_S))])
    assert [r["gate_id"] for r in trend_rows] == ["G-37"]
    stretch_rows = _rows([_card(_data(price=74.0, closes=_STACK_CLOSES))])
    assert [r["gate_id"] for r in stretch_rows] == ["G-40"]
    macro = _card(ctx=_ctx(macro_map={"sectors": {"Technology"}, "reasons": {"Technology": "CPI"}}))
    assert [r["gate_id"] for r in _rows([macro])] == ["G-28"]


def test_a_held_ticker_writes_no_g42_row_and_the_kind_is_an_entry_hold_kind():
    assert "entry_deterioration" in gate_ledger._ENTRY_HOLD_KINDS
    assert _rows([_card()], held_tickers={"XYZ"}) == []


def test_no_g42_row_before_the_open():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    pre = datetime(2026, 12, 29, 8, 30, tzinfo=et)               # a Tuesday before 09:30
    post = datetime(2026, 12, 29, 10, 0, tzinfo=et)
    assert _rows([_card()], now_et=pre) == []
    assert [r["gate_id"] for r in _rows([_card()], now_et=post)] == ["G-42"]


def test_an_unknown_atr_hold_row_is_written_by_the_ledger_with_a_none_threshold():
    """Decision (reported): the ledger WRITES a G-42 row whose gate_threshold is None. None is a
    shape it already writes (G-01 / G-02) and no reader compares the threshold (gate_ledger_readout,
    gate_held_buys). In production the advisor rule seldom produces one: an ATR-unknown chart also
    holds `stretch_unread` (the stretch check reads the same ATR), and a G-42 row needs every
    hold in {deterioration, price_dispute}."""
    card = {"ticker": "XYZ", "action": "ENTRY_HELD", "suppression_kind": "entry_deterioration",
            "score": 70.0, "price": 60.0, "gate_value": 40.0, "gate_threshold": None}
    r = _rows([card])
    assert len(r) == 1 and r[0]["gate_id"] == "G-42" and r[0]["gate_threshold"] is None
    assert r[0]["gate_value"] == 40.0
    closes = [100.0] * 70
    c = _card(_data(price=60.0, closes=closes, df=_frame(closes, hi=0.0, lo=0.0)))
    assert c["hold_kind"] == "deterioration" and c["gate_threshold"] is None
    assert c["chart_hold"]["clear_price"] is None
    assert c["suppression_kind"] is None                        # stretch_unread sits beside it


def test_gate_registry_appends_g42_after_g41_and_held_buys_classifies_it():
    ids = list(GATE_IDS)
    # D1 C3 (intended re-pin): G-42g, Grow Today's lettered id, is appended right after G-42
    assert ids.index("G-42") == ids.index("G-41") + 1 and ids[-2:] == ["G-42", "G-42g"]
    assert "own chart" in GATE_IDS["G-42"].lower() and "EXIT" in GATE_IDS["G-42"]
    assert "G-42" in ghb.HELD_CALL_GATES["downgrade"]
    assert "G-42" not in ghb.HELD_CALL_GATES["new_pick"] and "G-42" not in ghb.HELD_CALL_GATES["add_winner"]
    assert "G-42g" in ghb.HELD_CALL_GATES["new_pick"] and "G-42g" not in ghb.HELD_CALL_GATES["add_winner"]
    assert ghb.GATE_PHRASES["G-42"] == "the own-chart hold"
    assert ghb._PICK_ORDER.index("G-42") > ghb._PICK_ORDER.index("G-40")
    assert ghb.gate_phrase("G-42") == "the own-chart hold"


# ═════════════════ 4. Research / redeploy / Home lane ═════════════════
def test_research_label_and_the_lane_legs_pin():
    assert rr._ROW_LABELS["deterioration"] == "Own chart"
    assert "deterioration" in rr._entry_keys()
    assert och.CHECK_HOLD not in bd._LANE_LEGS and och.CHECK_UNREAD not in bd._LANE_LEGS


def _rb(**over):
    return _rb_decide(bundle=_rb_bundle(**over.pop("bundle_kw", {})), as_of=AS_OF, **over)


def test_redeploy_check_tuple_runs_the_chart_check_between_stretch_and_dispute():
    src = open(rbc.__file__, encoding="utf-8").read()
    seg = src[src.index("checks=(entry_eligibility.check_stale"):]
    seg = seg[:seg.index("))") + 2]
    assert seg.index("check_stretch") < seg.index("check_deterioration") < seg.index("check_price_dispute")


def test_redeploy_binds_the_chart_hold_and_words_both_kinds():
    res = _rb_decide(bundle=_rb_bundle(df=_frame([100.0] * 70), current_price=85.0), as_of=AS_OF)
    assert res["state"] == "held" and res["binding"]["check"] == "deterioration"
    assert "own chart reads EXIT" in res["binding"]["sentence"] and "88.01" in res["binding"]["sentence"]
    assert "88.01" in res["binding"]["reason"]
    un = _rb_decide(bundle=_rb_bundle(df=_frame([100.0] * 70).drop(columns=["High"]),
                                      current_price=85.0), as_of=AS_OF)
    kinds = [h["check"] for h in un["holds"]]
    assert "deterioration_unread" in kinds and "deterioration_unread" in rbc._ABSTENTIONS
    leg = next(h for h in un["holds"] if h["check"] == "deterioration_unread")
    assert "couldn't be read" in leg["sentence"]


def test_redeploy_already_held_still_binds_first():
    res = _rb_decide(bundle=_rb_bundle(df=_frame([100.0] * 70), current_price=85.0),
                     as_of=AS_OF, held={"AAA", "SNOW"})
    assert res["binding"]["check"] == "already_held"
    assert "deterioration" in [h["check"] for h in res["holds"]]


def test_redeploy_grow_pick_hold_buckets_carry_the_c3_own_chart_buckets_before_price_held():
    # was "not extended in C2"; D1 C3 (intended re-pin) extends it: the policy hold is named before
    # the price abstention
    b = rbc._GROW_PICK_HOLD_BUCKETS
    assert "deterioration_held_picks" in b and "deterioration_unread_picks" in b
    assert b.index("deterioration_held_picks") < b.index("price_held_picks")
    assert b.index("deterioration_unread_picks") < b.index("price_held_picks")


def test_home_lane_abstain_set_and_withdrawn_line_carry_the_clear_price():
    assert "deterioration_unread" in wl._ABSTAIN_HOLD
    card = _card()
    lane_card = _lane_card("NVDA", "ENTRY_HELD", hold_reason=card["hold_reason"],
                           hold_kind="deterioration", chart_hold=card["chart_hold"])
    withdrawn = _lane_decide(cards={"NVDA": lane_card}, allocs={"NVDA": _alloc()})["withdrawn"][0]
    cp = f"{card['chart_hold']['clear_price']:.2f}"
    assert cp in withdrawn["line"] and withdrawn["line"].count(cp) >= 1
    cooled = _lane_decide(cards={"NVDA": lane_card})["cooled"][0]
    assert cp in cooled["line"]
    assert "$" not in withdrawn["line"] and "$" not in cooled["line"]


def test_home_lane_reads_deterioration_unread_as_no_decision_not_a_firm_hold():
    unread = _lane_card("NVDA", "ENTRY_HELD", hold_kind="deterioration_unread",
                        hold_reason="its own chart couldn't be read (no daily price history)")
    r = _lane_decide(cards={"NVDA": unread}, allocs={"NVDA": _alloc()})
    assert [n["ticker"] for n in r["no_decision"]] == ["NVDA"] and r["withdrawn"] == []


# ═════════════════ 5. cron Watchlist ═════════════════
_CRON_END = date(2026, 9, 9)


def _cron_exit(price=85.0, df=None, closes=None):
    f = df if df is not None else _frame(closes if closes is not None else [100.0] * 70,
                                         end=_CRON_END.isoformat(), hi=1.0, lo=1.0)
    return _cron_bundle(current_price=price, entry_lo=price - 4.0, entry_hi=price + 2.0,
                        stop=price - 10.0, targets={"base": price + 40.0}, df=f)


def test_cron_exit_name_is_held_logged_and_ledgered():
    r, save, spy = _cron_wle(entry_context=FLAT_CTX, bundle=_cron_exit())[:3]
    card = spy[0][3]
    assert card["action"] == "ENTRY_HELD" and card["hold_kind"] == "deterioration"
    assert r["entries"] == [] and not save.called
    assert [x["gate_id"] for x in r["gate_ledger_rows"]] == ["G-42"]
    ch = r["chart_held"]
    assert [h["ticker"] for h in ch] == [SEMIS] and ch[0]["behind"] == []
    assert ch[0]["clear_price"] == card["chart_hold"]["clear_price"]
    assert math.isclose(ch[0]["dd"], 15.0)
    assert r["checks_held"]["deterioration_unread"] == []


def test_cron_card_equals_the_page_card_on_the_same_inputs():
    r, _s, spy = _cron_wle(entry_context=FLAT_CTX, bundle=_cron_exit())[:3]
    _t, pctx, ectx, card = spy[0]
    again = wa.build_watchlist_recommendation(SEMIS, _cron_exit(), portfolio_ctx=pctx,
                                              entry_ctx=ectx)
    for k in ("action", "hold_kind", "hold_reason", "clears_when", "chart_hold",
              "suppression_kind", "title", "gate_value", "gate_threshold"):
        assert again[k] == card[k], k
    assert ectx["as_of"] == CRON_TODAY


def _fake_held(kind, **kw):
    c = {"ticker": SEMIS, "action": "ENTRY_HELD", "score": 80.0, "price": 100.0,
         "entry_lo": 95.0, "entry_hi": 105.0, "stop": 90.0, "rr": 2.5, "summary": "held",
         "hold_kind": kind, "suppression_kind": None, "holds": [], "entry_passed": []}
    c.update(kw)
    return c


def test_cron_unread_chart_counts_only_when_it_binds_and_reddens_the_lane():
    unread_h = {"check": "deterioration_unread", "gate_id": None, "reason": "r"}
    binding = _fake_held("deterioration_unread", holds=[unread_h])
    r = _cron_wle(entry_context=FLAT_CTX, fake_cards={SEMIS: binding})[0]
    assert r["checks_held"]["deterioration_unread"] == [SEMIS]
    assert r["chart_held"] == []
    behind_trend = _fake_held("trend", holds=[{"check": "trend", "gate_id": "G-37"}, unread_h])
    r2 = _cron_wle(entry_context=FLAT_CTX, fake_cards={SEMIS: behind_trend})[0]
    assert r2["checks_held"]["deterioration_unread"] == []          # not binding: not counted
    held = _cron_wle(entry_context=FLAT_CTX, fake_cards={SEMIS: binding}, held=(SEMIS,))[0]
    assert held["checks_held"]["deterioration_unread"] == []        # a held name is never counted
    lines = watchlist_lane_checks.lane_failures(
        {"checks_held": {"deterioration_unread": ["AAA", "BBB"]}}, False)
    assert len(lines) == 1 and lines[0].startswith("watchlist_deterioration_unread -- AAA, BBB")
    assert not [ln for ln in watchlist_lane_checks.lane_failures(
        {"checks_held": {"deterioration_unread": []}}, False) if "deterioration" in ln]


def test_cron_trend_plus_exit_logs_the_name_as_also_behind_g37():
    ctx = {**FLAT_CTX, "trend_state": HOLD_S}
    r, _s, spy = _cron_wle(entry_context=ctx, bundle=_cron_exit())[:3]
    assert spy[0][3]["hold_kind"] == "trend"
    assert [x["gate_id"] for x in r["gate_ledger_rows"]] == ["G-37"]
    ch = r["chart_held"]
    assert [h["ticker"] for h in ch] == [SEMIS] and ch[0]["behind"] == ["G-37"]


def test_cron_held_in_portfolio_name_is_never_in_chart_held():
    r, _s, _spy = _cron_wle(entry_context=FLAT_CTX, bundle=_cron_exit(), held=(SEMIS,))[:3]
    assert r["chart_held"] == []
    assert not [x for x in r["gate_ledger_rows"] if x["gate_id"] == "G-42"]


def test_cron_counts_young_passes_on_buy_verdicts():
    young = _cron_exit(price=100.0, closes=[100.0] * 30)
    r, _s, spy = _cron_wle(entry_context=FLAT_CTX, bundle=young)[:3]
    assert spy[0][3]["action"] == "ENTER_NOW"
    assert r["chart_young"] == [SEMIS]
    old = _cron_exit(price=100.0)
    assert _cron_wle(entry_context=FLAT_CTX, bundle=old)[0]["chart_young"] == []


def test_cron_log_helpers_are_pure_and_never_raise():
    line = cr._watchlist_chart_held_line({"chart_held": [
        {"ticker": "TTT", "dd": 15.2, "clear_price": 88.01, "behind": []},
        {"ticker": "UUU", "dd": 16.0, "clear_price": None, "behind": ["G-37", "G-40"]}]})
    assert line.startswith("watchlist: 2 held by the own-chart check (")
    assert "TTT 15.2% under its high, clears at 88.01" in line
    assert "also behind G-37 / G-40: UUU (G-37/G-40)" in line
    for bad in (None, {}, {"chart_held": []}, {"chart_held": None}, "junk", {"chart_held": "j"},
                {"chart_held": [{"ticker": ""}]}):
        assert cr._watchlist_chart_held_line(bad) is None
    y = cr._watchlist_chart_young_line({"chart_young": ["AAA", "BBB"]})
    assert y == "watchlist: 2 own-chart young passes on Buy verdicts (AAA, BBB)"
    for bad in (None, {}, {"chart_young": []}, {"chart_young": "x"}, 5):
        assert cr._watchlist_chart_young_line(bad) is None
    s = cr._watchlist_checks_held_line({"checks_held": {"deterioration_unread": ["AAA"]}})
    assert s == "watchlist: 1 held, a check couldn't run (deterioration_unread: AAA)"


def test_run_scan_logs_the_chart_lines_and_stays_green_on_a_firm_hold(monkeypatch, capsys):
    from tests.test_entry_stretch_live_wiring import _SpyMP, _WLE_BASE
    payload = {**_WLE_BASE, "checks_held": {}, "chart_held": [
        {"ticker": "TTT", "dd": 15.2, "clear_price": 88.01, "behind": []}],
        "chart_young": ["YYY"]}

    def _fake(**kw):
        return payload
    diag = {"tone": "flat", "sp500_pct": 0.1, "bar": 78, "entry_hold": None}
    rc, _e, notified = _run_scan(_SpyMP(monkeypatch, _fake), diag)
    out = capsys.readouterr().out
    assert "watchlist: 1 held by the own-chart check (TTT 15.2% under its high" in out
    assert "watchlist: 1 own-chart young passes on Buy verdicts (YYY)" in out
    assert rc == 0 and notified == []


def test_cron_runner_adds_no_constant_comparison():
    src = open(cr.__file__, encoding="utf-8").read()
    seg = src[src.index("def _watchlist_chart_held_line"):src.index("def _log_watchlist_d_b")]
    assert "constants" not in seg and "DETERIORATION_" not in seg


# ---- Research report: the "Own chart" entry row reader (D1 C2, lead-approved widening) ----
def _rr_row(**decision):
    c = {"T": "TTT", "decision": decision, "run": {}}
    return rr._r_deterioration(c, rr._Evidence(c))


def test_research_row_reads_the_own_chart_hold_with_its_clear_line():
    hold = {"kind": "hold", "check": och.CHECK_HOLD, "gate_id": "G-42",
            "reason": "15.2% below its 3-month high", "clears_when": "price reaches 88.01"}
    row = _rr_row(holds=[hold])
    assert row["key"] == "deterioration" and row["label"] == "Own chart"
    assert row["state"] == "hold"
    assert row["reading"] == "15.2% below its 3-month high"
    assert row["clears_when"] == "price reaches 88.01"
    assert _rr_row(holds=[{"kind": "hold", "check": och.CHECK_UNREAD, "reason": "couldn't be read"}])["state"] == "hold"


def test_research_row_reads_a_young_listing_as_not_run_and_a_clear_chart_as_pass():
    young = _rr_row(passed=[{"kind": "passed", "check": och.CHECK_HOLD, "young": True}])
    assert young["state"] == "not_run"
    assert young["reading"] == "not run: TTT has too few sessions to read its own chart"
    clear = _rr_row(passed=[{"kind": "passed", "check": och.CHECK_HOLD, "detail": "9.0% below its high"}])
    assert clear["state"] == "pass" and clear["reading"] == "9.0% below its high"
    bare = _rr_row(passed=[{"kind": "passed", "check": och.CHECK_HOLD}])
    assert bare["state"] == "pass" and bare["reading"] == "its own chart is above the EXIT line"


def test_research_row_with_nothing_recorded_reads_unread_not_not_wired():
    row = _rr_row()
    assert row["state"] == "unread"
    assert row["reading"] == "the own-chart check's result wasn't recorded"
    assert "deterioration" in rr._ENTRY_ROWS

"""TrendHeldBuys C2: the `gate_held` ("Bought while held") bucket in
self_track_record.classify_buys / self_vs_engine_summary, its captions, and the
two callers (🎯 My Edge in app.py, the Ask-tab investigator adapter).
"""
from __future__ import annotations

import ast
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from tests._ast_cache import parse_file_cached
from stock_analyzer import investigator as inv
from stock_analyzer import self_track_record as stv
from stock_analyzer.constants import (
    BEHAVIORAL_MIN_SAMPLE_N,
    SELF_TRACK_MATCH_LOOKBACK_DAYS,
    SELF_TRACK_RELIABLE_LOG_START,
    SITUATIONAL_CATEGORY_MIN_SAMPLE_N,
)

pytestmark = pytest.mark.fast

LB = SELF_TRACK_MATCH_LOOKBACK_DAYS
TODAY = date(2026, 12, 30)


def _trade(ticker="CPA", day="2026-12-10", action="BUY", id_=1, shares=5.0, price=100.0):
    return {"id": id_, "ticker": ticker, "traded_at": day, "action": action,
            "shares": shares, "price": price, "user_thesis": "", "trigger_type": "MANUAL"}


def _hold(ticker="CPA", day="2026-12-10", gate="G-37g", lane="new_pick", cf=True, comp=None):
    return {"ticker": ticker, "gate_id": gate, "lane": lane, "rec_date": day,
            "counterfactual": cf, "composite_score": comp, "source": "app"}


def _rec(ticker="CPA", day="2026-12-10", rec_type="new_pick"):
    return {"ticker": ticker, "rec_date": day, "rec_type": rec_type}


def _classify(trades, recs=(), hold_rows=None, universe=("CPA",), **kw):
    recs_df = pd.DataFrame(list(recs), columns=["ticker", "rec_date", "rec_type"])
    return stv.classify_buys(
        pd.DataFrame(trades), recs_df, set(universe), set(),
        SELF_TRACK_RELIABLE_LOG_START, LB,
        suppressions=hold_rows, **kw)


def _flat_spy():
    out, d = {}, TODAY - timedelta(days=120)
    while d <= TODAY:
        out[d] = 400.0
        d += timedelta(days=1)
    return out


def _summary(classified, prices):
    return stv.self_vs_engine_summary(classified, prices, _flat_spy(), TODAY, BEHAVIORAL_MIN_SAMPLE_N)


# ── precedence ──────────────────────────────────────────────────────────────

def test_a_hold_in_the_window_makes_the_buy_gate_held():
    c = _classify([_trade(day="2026-12-17")], hold_rows=[_hold(day="2026-12-16")])
    assert c[0]["bucket"] == "gate_held"
    assert c[0]["held_by"] == ["G-37g"]
    assert c[0]["bucket_without_hold"] == "self_in_scope"


def test_app_aligned_beats_gate_held():
    c = _classify([_trade(day="2026-12-17")], recs=[_rec(day="2026-12-16")],
                  hold_rows=[_hold(day="2026-12-16")])
    assert c[0]["bucket"] == "app_aligned"
    assert c[0]["held_by"] == ["G-37g"]          # still recorded, never changes the bucket
    assert c[0]["bucket_without_hold"] is None


def test_gate_held_beats_out_of_scope_and_coverage_limited():
    out = _classify([_trade(ticker="ZZZ", day="2026-12-17")], universe=("CPA",),
                    hold_rows=[_hold(ticker="ZZZ", day="2026-12-17")])
    assert out[0]["bucket"] == "gate_held"
    assert out[0]["bucket_without_hold"] == "self_out_of_scope"
    early = SELF_TRACK_RELIABLE_LOG_START - timedelta(days=1)
    cl = _classify([_trade(day=early.isoformat())], hold_rows=[_hold(day=early.isoformat())])
    assert cl[0]["bucket"] == "gate_held"
    assert cl[0]["bucket_without_hold"] == "coverage_limited"


def test_no_hold_keeps_the_old_bucket_and_empty_held_by():
    c = _classify([_trade(day="2026-12-17")], hold_rows=[])
    assert c[0]["bucket"] == "self_in_scope"
    assert c[0]["held_by"] == []


def test_ledger_none_keeps_old_buckets_and_held_by_none():
    c = _classify([_trade(day="2026-12-17")], hold_rows=None)
    assert c[0]["bucket"] == "self_in_scope"
    assert c[0]["held_by"] is None
    # same when the argument is simply not passed (every existing caller)
    c2 = stv.classify_buys(pd.DataFrame([_trade(day="2026-12-17")]),
                           pd.DataFrame([], columns=["ticker", "rec_date", "rec_type"]),
                           {"CPA"}, set(), SELF_TRACK_RELIABLE_LOG_START, LB)
    assert c2[0]["bucket"] == "self_in_scope" and c2[0]["held_by"] is None


def test_partial_ledger_is_not_checked_never_clean():
    bad = [{"ticker": "CPA", "gate_id": "G-37g"}]
    c = _classify([_trade(day="2026-12-17")], hold_rows=bad)
    assert c[0]["held_by"] is None and c[0]["bucket"] == "self_in_scope"


def test_hold_before_the_window_or_for_another_name_does_not_tag():
    thu = _classify([_trade(day="2026-12-14")], hold_rows=[_hold(day="2026-12-10")])   # Thu / Mon
    assert thu[0]["bucket"] == "self_in_scope"
    fri = _classify([_trade(day="2026-12-14")], hold_rows=[_hold(day="2026-12-11")])   # Fri / Mon
    assert fri[0]["bucket"] == "gate_held"
    other = _classify([_trade(day="2026-12-14")], hold_rows=[_hold(ticker="META", day="2026-12-14")])
    assert other[0]["bucket"] == "self_in_scope"


def test_pre_coverage_buy_is_untagged():
    # the ledger starts after the buy: nothing on file, so the buy stays as it was
    c = _classify([_trade(day="2026-08-10")], hold_rows=[_hold(day="2026-08-27")])
    assert c[0]["bucket"] == "self_in_scope"
    assert stv.GATE_HELD_RULE_SINCE <= date(2027, 1, 1)


def test_non_binding_hold_does_not_tag():
    c = _classify([_trade(day="2026-12-17")], hold_rows=[_hold(day="2026-12-17", cf=False)])
    assert c[0]["bucket"] == "self_in_scope"


def test_watchlist_g37_row_on_an_already_held_name_does_not_tag():
    trades = [_trade(day="2026-12-01", id_=1), _trade(day="2026-12-16", id_=2)]
    wl = _hold(day="2026-12-15", gate="G-37", lane="downgrade")
    c = _classify(trades, hold_rows=[wl])
    by_id = {r["id"]: r for r in c}
    assert by_id[2]["bucket"] == "self_in_scope"      # the name was held on 12-15


def test_cpa_case_watchlist_and_grow_today_holds_before_the_buy():
    wl = _hold(day="2026-12-17", gate="G-37", lane="downgrade")
    gt = _hold(day="2026-12-17", gate="G-37g", lane="new_pick")
    c = _classify([_trade(day="2026-12-17T10:21:00-05:00")], hold_rows=[wl, gt])
    assert c[0]["bucket"] == "gate_held" and c[0]["held_by"] == ["G-37", "G-37g"]


def test_several_buys_of_one_name_are_each_classified():
    trades = [_trade(day="2026-12-10", id_=1), _trade(day="2026-12-22", id_=2)]
    c = _classify(trades, hold_rows=[_hold(day="2026-12-09")])
    assert [r["bucket"] for r in c] == ["gate_held", "self_in_scope"]


# ── summary ─────────────────────────────────────────────────────────────────

def _book(n_self, n_held, n_aligned=0):
    """n_self plain self-in-scope buys, n_held buys with a hold, matured and flat-priced."""
    trades, recs, holds, uni = [], [], [], set()
    i = 0
    for kind, n in (("self", n_self), ("held", n_held), ("align", n_aligned)):
        for _ in range(n):
            i += 1
            tk = f"{kind[0].upper()}{i}"
            uni.add(tk)
            day = (date(2026, 12, 1) + timedelta(days=i % 10)).isoformat()
            trades.append(_trade(ticker=tk, day=day, id_=i))
            if kind == "held":
                holds.append(_hold(ticker=tk, day=day))
            if kind == "align":
                recs.append(_rec(ticker=tk, day=day))
    return trades, recs, holds, uni


def test_gate_held_leaves_self_graded_and_has_its_own_stats():
    trades, recs, holds, uni = _book(n_self=BEHAVIORAL_MIN_SAMPLE_N, n_held=3)
    c = _classify(trades, recs=recs, hold_rows=holds, universe=uni)
    prices = {t["ticker"]: 110.0 for t in trades}
    s = _summary(c, prices)
    assert s["n_gate_held"] == 3
    assert s["n_gate_held_moved"] == 3
    assert s["gate_held"]["n"] == 3 and s["gate_held"]["avg_alpha_pct"] == pytest.approx(10.0, abs=0.5)
    assert s["gate_held"]["sufficient"] is False
    assert s["self_graded"]["n"] == BEHAVIORAL_MIN_SAMPLE_N and s["n_self_graded"] == BEHAVIORAL_MIN_SAMPLE_N
    assert s["gate_holds_checked"] is True


def test_gate_held_floor_is_behavioral_min_sample_n():
    trades, recs, holds, uni = _book(n_self=0, n_held=BEHAVIORAL_MIN_SAMPLE_N)
    c = _classify(trades, hold_rows=holds, universe=uni)
    prices = {t["ticker"]: 110.0 for t in trades}
    assert _summary(c, prices)["gate_held"]["sufficient"] is True
    trades, recs, holds, uni = _book(n_self=0, n_held=BEHAVIORAL_MIN_SAMPLE_N - 1)
    c = _classify(trades, hold_rows=holds, universe=uni)
    assert _summary(c, {t["ticker"]: 110.0 for t in trades})["gate_held"]["sufficient"] is False


def test_self_graded_can_fall_below_the_floor_when_a_buy_moves_out():
    # exactly the floor of self buys, then one of them turns out to have been held
    trades, recs, holds, uni = _book(n_self=BEHAVIORAL_MIN_SAMPLE_N, n_held=0)
    prices = {t["ticker"]: 110.0 for t in trades}
    before = _summary(_classify(trades, hold_rows=[], universe=uni), prices)
    assert before["self_graded"]["sufficient"] is True
    after = _summary(_classify(trades, universe=uni,
                               hold_rows=[_hold(ticker=trades[0]["ticker"], day=trades[0]["traded_at"])]),
                     prices)
    assert after["self_graded"]["n"] == BEHAVIORAL_MIN_SAMPLE_N - 1
    assert after["self_graded"]["sufficient"] is False


def test_ledger_none_summary_says_not_checked_and_has_no_gate_held():
    trades, recs, holds, uni = _book(n_self=2, n_held=2)
    s = _summary(_classify(trades, hold_rows=None, universe=uni), {t["ticker"]: 110.0 for t in trades})
    assert s["gate_holds_checked"] is False
    assert s["n_gate_held"] == 0 and s["n_gate_held_moved"] == 0
    assert s["n_self_graded"] == 4              # the held ones still count as the owner's own


def test_app_aligned_counts_are_unchanged_by_the_ledger():
    trades, recs, holds, uni = _book(n_self=1, n_held=1, n_aligned=3)
    prices = {t["ticker"]: 110.0 for t in trades}
    with_l = _summary(_classify(trades, recs=recs, hold_rows=holds, universe=uni), prices)
    without = _summary(_classify(trades, recs=recs, hold_rows=None, universe=uni), prices)
    assert with_l["n_app_aligned"] == without["n_app_aligned"] == 3
    assert with_l["app_aligned"] == without["app_aligned"]


def test_moved_count_only_counts_buys_the_old_rule_called_self_initiated():
    early = SELF_TRACK_RELIABLE_LOG_START - timedelta(days=1)
    trades = [_trade(ticker="A", day="2026-12-10", id_=1),
              _trade(ticker="B", day=early.isoformat(), id_=2)]
    holds = [_hold(ticker="A", day="2026-12-10"), _hold(ticker="B", day=early.isoformat())]
    s = _summary(_classify(trades, hold_rows=holds, universe=("A", "B")), {"A": 110.0, "B": 110.0})
    assert s["n_gate_held"] == 2
    assert s["n_gate_held_moved"] == 1          # B was coverage_limited, never "self-initiated"


def test_moved_count_excludes_buys_after_the_rule_went_live():
    # the caption says "earlier buy(s) moved": a buy AFTER GATE_HELD_RULE_SINCE never
    # was graded as self-initiated, so it didn't move (it is still a gate_held buy)
    since = stv.GATE_HELD_RULE_SINCE
    on, after = since, since + timedelta(days=1)
    trades = [_trade(ticker="A", day=on.isoformat(), id_=1),
              _trade(ticker="B", day=after.isoformat(), id_=2)]
    holds = [_hold(ticker="A", day=on.isoformat()), _hold(ticker="B", day=after.isoformat())]
    s = _summary(_classify(trades, hold_rows=holds, universe=("A", "B")), {"A": 110.0, "B": 110.0})
    assert s["n_gate_held"] == 2
    assert s["n_gate_held_moved"] == 1          # A (on the date) moved; B (the day after) did not


def test_situational_breakdown_still_reconciles_with_self_graded():
    trades, recs, holds, uni = _book(n_self=5, n_held=4)
    c = _classify(trades, hold_rows=holds, universe=uni)
    prices = {t["ticker"]: 110.0 for t in trades}
    s = _summary(c, prices)
    bd = stv.situational_category_breakdown(
        c, prices, _flat_spy(), TODAY, SITUATIONAL_CATEGORY_MIN_SAMPLE_N)
    assert sum(r["n"] for r in bd) == s["self_graded"]["n"] == 5


# ── captions ────────────────────────────────────────────────────────────────

def test_rule_caption_exact_text_and_count():
    cap = stv.gate_held_rule_caption(3, date(2026, 8, 27))
    assert cap == ("ℹ️ Since 2026-12-17 a buy of a name a gate held is graded on its own; "
                   "3 earlier buy(s) moved out of self-initiated (gate holds on file since 2026-08-27).")
    assert stv.gate_held_rule_caption(1, None).endswith("moved out of self-initiated.")
    assert stv.gate_held_rule_caption(0, date(2026, 8, 27)) == ""
    assert stv.gate_held_rule_caption(None) == ""


def test_building_and_metric_strings():
    assert stv.GATE_HELD_METRIC_LABEL == "Bought while held — avg alpha vs SPY"
    assert stv.gate_held_building_line(3, 8) == "Building — need ≥8 matured buys of names a gate held (have 3)."
    cap = stv.gate_held_caption(3)
    assert "in the 3 days before the buy" in cap
    assert "still counts as your own" in cap
    assert stv.GATE_HELD_LEDGER_NONE_LINE.startswith("⚪ The gate-hold ledger couldn't be read")


def test_head_to_head_caption_no_longer_says_silent_unless_holds_were_read():
    ok_all = stv.head_to_head_caption(5, 5, 0, True)
    assert "no call and no recorded hold" in ok_all and "head-to-head against the engine" in ok_all
    ok_mix = stv.head_to_head_caption(5, 3, 2, True)
    assert ok_mix.startswith("3 of 5 are a head-to-head") and "The other 2 were outside" in ok_mix
    no_all = stv.head_to_head_caption(5, 5, 0, False)
    assert "couldn't be read" in no_all and "stayed silent" not in no_all and "true head-to-head against" not in no_all
    no_mix = stv.head_to_head_caption(5, 3, 2, False)
    assert "couldn't be read" in no_mix and "The other 2 were outside" in no_mix


def test_coverage_caption_gate_holds_part():
    recs = pd.DataFrame([_rec()])
    base = stv.matched_call_coverage_caption(recs, pd.DataFrame(), pd.DataFrame())
    assert "gate holds" not in base                       # not passed: unchanged
    none = stv.matched_call_coverage_caption(recs, pd.DataFrame(), pd.DataFrame(), suppressions=None)
    assert "gate holds couldn't be read" in none
    ok = stv.matched_call_coverage_caption(recs, pd.DataFrame(), pd.DataFrame(),
                                           suppressions=[_hold(day="2026-08-27")])
    assert "gate holds 2026-08-27." in ok
    empty = stv.matched_call_coverage_caption(recs, pd.DataFrame(), pd.DataFrame(), suppressions=[])
    assert "gate holds no rows yet." in empty


# ── callers ─────────────────────────────────────────────────────────────────

def _bundle(gate_suppressions):
    return {
        "trades_df": pd.DataFrame([_trade(day="2026-12-17")]),
        "recs_df": pd.DataFrame([], columns=["ticker", "rec_date", "rec_type"]),
        "universe_set": {"CPA"}, "watchlist_set": set(),
        "current_prices": {"CPA": 110.0}, "spy_close_by_date": _flat_spy(),
        "gate_suppressions": gate_suppressions,
    }


def test_investigator_adapter_agrees_with_my_edge_on_gate_held():
    out = inv.TOOLBOX["classify_buys"]["adapter"](_bundle([_hold(day="2026-12-16")]))["self_vs_engine_buys"]
    assert out["n_gate_held"] == 1 and out["gate_holds_checked"] is True
    me = _summary(_classify([_trade(day="2026-12-17")], hold_rows=[_hold(day="2026-12-16")]), {"CPA": 110.0})
    assert out["n_gate_held"] == me["n_gate_held"] and out["n_self_graded"] == me["n_self_graded"]


def test_investigator_adapter_without_ledger_reads_not_checked():
    out = inv.TOOLBOX["classify_buys"]["adapter"](_bundle(None))["self_vs_engine_buys"]
    assert out["gate_holds_checked"] is False and out["n_gate_held"] == 0


_APP = Path(__file__).resolve().parent.parent / "app.py"
_SRC = _APP.read_text(encoding="utf-8")
_TREE = parse_file_cached(_APP)


def test_my_edge_passes_the_ledger_to_classify_buys_and_the_coverage_caption():
    calls = [n for n in ast.walk(_TREE) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and n.func.attr == "classify_buys"]
    assert len(calls) == 1
    kw = {k.arg: k.value for k in calls[0].keywords}
    assert isinstance(kw["suppressions"], ast.Name) and kw["suppressions"].id == "_stv_gate_supp"
    assert "_stv_gate_supp = _gate_ledger_or_none(_today_et().isoformat())" in _SRC
    assert "suppressions=_stv_gate_supp" in _SRC


def test_investigator_bundle_carries_the_ledger():
    assert '"gate_suppressions": _b_gate_supp' in _SRC
    assert "_b_gate_supp = _gate_ledger_or_none(_today_et().isoformat())" in _SRC


def test_my_edge_renders_the_new_strings_from_the_module():
    for needle in ("_stv.GATE_HELD_METRIC_LABEL", "_stv.gate_held_building_line(",
                   "_stv.gate_held_caption(", "_stv.gate_held_rule_caption(",
                   "_stv.GATE_HELD_LEDGER_NONE_LINE", "_stv.head_to_head_caption("):
        assert needle in _SRC, needle
    # the retired "stayed silent about" caption text must not come back in the buy-side block
    buy_block = _SRC.split('st.subheader("🧭 Self vs Engine")')[1].split("with _me_sub_sell:")[0]
    assert "stayed silent about" not in buy_block

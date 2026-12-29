"""Readout-definitions batch 2 (decision-leak sweep 2026-11-28; spec
docs/plans/readout-definitions-batch2-spec.md sections 1, 2, 3 and 6):

  1. forward_alpha_at_horizon(anchor="close") vs the default "surface" anchor
  2. Grow Today beta holds ledgered as G-06g (+ the readout's re-label)
  3. the ledger mean per (ticker, episode), with the old per-ticker figure kept
  6. the post-hoc held-excluded go-live block (never feeds the verdict)
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from stock_analyzer import enter_now_readout as eno
from stock_analyzer import gate_ledger, gate_registry
from stock_analyzer import gate_ledger_readout as glr
from stock_analyzer import predictive_analytics as pa
from stock_analyzer.constants import COMPOSITE_BUY

pytestmark = pytest.mark.fast


# ── 1. alpha anchor ─────────────────────────────────────────────────────────

REC = date(2026, 3, 2)                      # a Monday
TARGET = pa.advance_trading_days(REC, 3)    # Thu 2026-03-05
SPY = {REC: 200.0, TARGET: 210.0}           # SPY +5.0% close -> close


def _closes(rec_close, fwd_close):
    """historical_close_fn: the rec-date window returns rec_close, the target
    window returns fwd_close (distinguished by the requested start date)."""
    seen = []

    def fn(ticker, start, end):
        seen.append((ticker, start, end))
        return rec_close if start == REC else fwd_close
    fn.seen = seen
    return fn


def test_surface_anchor_is_the_default_and_unchanged():
    # call-time price 100, rec-date CLOSE 90 (the afternoon fell), forward 108:
    # surface = (108-100)/100 = 8.0%; alpha 8.0 - 5.0 = 3.0
    fn = _closes(90.0, 108.0)
    default = pa.forward_alpha_at_horizon("AAA", REC, 100.0, 3, SPY, fn)
    explicit = pa.forward_alpha_at_horizon("AAA", REC, 100.0, 3, SPY, fn, anchor="surface")
    assert default == explicit == pytest.approx(3.0)
    # the surface path never asks for the rec-date close
    assert all(start == TARGET for _t, start, _e in fn.seen)


def test_close_anchor_starts_the_stock_leg_at_the_rec_date_close():
    # same inputs, anchor="close": (108-90)/90 = 20.0%; alpha 20.0 - 5.0 = 15.0
    fn = _closes(90.0, 108.0)
    out = pa.forward_alpha_at_horizon("AAA", REC, 100.0, 3, SPY, fn, anchor="close")
    assert out == pytest.approx(15.0)
    assert ("AAA", REC, REC + timedelta(days=7)) in fn.seen


def test_close_anchor_call_day_afternoon_move_changes_the_answer():
    # call-time price 100, but the stock ran to 110 by the close; forward 110:
    # surface alpha = 10 - 5 = +5.0, close alpha = 0 - 5 = -5.0
    fn = _closes(110.0, 110.0)
    assert pa.forward_alpha_at_horizon("AAA", REC, 100.0, 3, SPY, fn) == pytest.approx(5.0)
    assert pa.forward_alpha_at_horizon(
        "AAA", REC, 100.0, 3, SPY, fn, anchor="close") == pytest.approx(-5.0)


@pytest.mark.parametrize("bad", [None, 0, -3.0, float("nan")])
def test_close_anchor_missing_rec_date_close_is_unpriceable_never_the_surface(bad):
    fn = _closes(bad, 108.0)
    assert pa.forward_alpha_at_horizon("AAA", REC, 100.0, 3, SPY, fn, anchor="close") is None
    # the same call under the default anchor still prices (from the surface price)
    assert pa.forward_alpha_at_horizon("AAA", REC, 100.0, 3, SPY, fn) == pytest.approx(3.0)


def test_close_anchor_rec_date_fetch_error_is_none():
    def fn(ticker, start, end):
        if start == REC:
            raise RuntimeError("provider down")
        return 108.0
    assert pa.forward_alpha_at_horizon("AAA", REC, 100.0, 3, SPY, fn, anchor="close") is None


def test_close_anchor_still_needs_a_recorded_entry_price():
    # both definitions grade the same rows: no call-time price, no alpha
    fn = _closes(90.0, 108.0)
    assert pa.forward_alpha_at_horizon("AAA", REC, None, 3, SPY, fn, anchor="close") is None
    assert pa.forward_alpha_at_horizon("AAA", REC, 0, 3, SPY, fn, anchor="close") is None


def test_forward_return_pct_close_anchor_matches_the_alpha_anchor():
    fn = _closes(90.0, 108.0)
    assert eno.forward_return_pct("AAA", REC, 100.0, 3, fn) == pytest.approx(8.0)
    assert eno.forward_return_pct("AAA", REC, 100.0, 3, fn, anchor="close") == pytest.approx(20.0)
    assert eno.forward_return_pct("AAA", REC, 100.0, 3, _closes(None, 108.0),
                                  anchor="close") is None


def test_callers_that_switched_use_close_and_siblings_stay_on_surface():
    """The three named callers pass anchor="close"; the four siblings do not."""
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    for rel in ("scripts/enter_now_regime_readout.py", "stock_analyzer/gate_ledger_readout.py",
                "scripts/leading_bonus_readout.py"):
        assert 'anchor="close"' in (root / rel).read_text(encoding="utf-8"), rel
    for rel in ("stock_analyzer/judgment_grading.py", "stock_analyzer/rec_events_readout.py",
                "scripts/offense_attribution.py", "scripts/predictive_analytics_audit.py"):
        assert "anchor=" not in (root / rel).read_text(encoding="utf-8"), rel


# ── ledger fixtures ─────────────────────────────────────────────────────────

LEDGER_REC = date(2026, 1, 5)               # a Monday
HORIZON = 5


def _lrow(**over):
    base = {"ticker": "AAA", "gate_id": "G-04", "lane": "add_winner", "source": "app",
            "counterfactual": True, "rec_date": LEDGER_REC, "price_at_suppress": 100.0,
            "composite_score": 70.0}
    base.update(over)
    return base


def _spy_series(days=80):
    out, d, px = {}, date(2026, 1, 1), 100.0
    for _ in range(days):
        out[d] = px
        d += timedelta(days=1)
    return out                              # flat SPY: alpha == the stock return


def _grade(rows, close_fn):
    today = date(2026, 6, 30)
    return glr.enrich_and_grade(
        rows, today=today, spy_close_by_date=_spy_series(), historical_close_fn=close_fn,
        horizon_trading_days=HORIZON, composite_buy=COMPOSITE_BUY)


def test_enrich_and_grade_uses_the_close_anchor_and_keeps_the_surface_alpha():
    target = pa.advance_trading_days(LEDGER_REC, HORIZON)

    def fn(t, start, end):
        return 90.0 if start == LEDGER_REC else 108.0 if start == target else None

    out = _grade([_lrow()], fn)[0]
    assert out["status"] == glr.STATUS_MATURED_EVALUABLE
    assert out["alpha_pct"] == pytest.approx(20.0)          # 90 -> 108, flat SPY
    assert out["alpha_pct_surface"] == pytest.approx(8.0)   # 100 -> 108


def test_enrich_and_grade_missing_rec_date_close_is_unpriceable_but_keeps_the_legacy_alpha():
    target = pa.advance_trading_days(LEDGER_REC, HORIZON)

    def fn(t, start, end):
        return 108.0 if start == target else None

    out = _grade([_lrow()], fn)[0]
    assert out["status"] == glr.STATUS_MATURED_UNPRICEABLE
    assert out["alpha_pct"] is None
    assert out["alpha_pct_surface"] == pytest.approx(8.0)


# ── 2. G-06g ────────────────────────────────────────────────────────────────

def test_g06g_is_registered_and_g06_is_untouched():
    assert "G-06g" in gate_registry.GATE_IDS and "G-06" in gate_registry.GATE_IDS
    assert gate_registry.GATE_IDS["G-06g"] != gate_registry.GATE_IDS["G-06"]
    # append-only: G-06g keeps its place; ids added later (G-37 / G-37g, entry-holds
    # Batch A1; G-39 / G-39g, ClusterWeightUncapped C2a) come after it
    ids = list(gate_registry.GATE_IDS)
    # D1 C2 / C3: G-42 (the own-chart hold) and G-42g (its Grow Today slot gate) are appended after G-41
    assert ids[ids.index("G-06g") + 1:] == ["G-37", "G-37g", "G-39", "G-39g", "G-40", "G-41",
                                            "G-42", "G-42g"]


def _beta_item(ticker, gate_id="G-06"):
    return {"ticker": ticker, "gate_id": gate_id, "counterfactual": True,
            "gate_value": 1.9, "gate_threshold": 1.5, "price": 50.0,
            "composite_score": 70.0, "momentum_score": 60.0, "sector": "Technology",
            "reason": "beta"}


def test_grow_today_beta_buckets_are_ledgered_as_g06g():
    grow = {"beta_blocked_picks": [_beta_item("NEWP")],
            "beta_blocked_adds": [_beta_item("HELD")]}
    rows = gate_ledger.build_suppression_rows(
        grow, rec_date=date(2026, 11, 30), source="cron", tone="bull", sp500_pct=0.5)
    by = {r["ticker"]: r for r in rows}
    assert by["NEWP"]["gate_id"] == "G-06g" and by["NEWP"]["lane"] == "new_pick"
    assert by["HELD"]["gate_id"] == "G-06g" and by["HELD"]["lane"] == "add_winner"


def test_an_unlabelled_beta_item_is_still_skipped_and_other_buckets_keep_their_id():
    grow = {"beta_blocked_picks": [_beta_item("NOID", gate_id=None)],
            "macro_blocked_picks": [_beta_item("MAC", gate_id="G-07")]}
    rows = gate_ledger.build_suppression_rows(
        grow, rec_date=date(2026, 11, 30), source="app", tone="bull", sp500_pct=0.5)
    assert [(r["ticker"], r["gate_id"]) for r in rows] == [("MAC", "G-07")]


def test_watchlist_downgrade_keeps_g06():
    recs = [{"ticker": "WLX", "action": "NEAR_ENTRY", "suppression_kind": "beta",
             "price": 40.0, "score": 70.0, "gate_value": 1.9, "gate_threshold": 1.5}]
    rows = gate_ledger.build_watchlist_suppression_rows(
        recs, rec_date=date(2026, 11, 30), source="app")
    assert [(r["ticker"], r["gate_id"], r["lane"]) for r in rows] == [("WLX", "G-06", "downgrade")]


def test_relabel_only_grow_today_lanes_and_never_mutates():
    rows = [
        {"ticker": "A", "gate_id": "G-06", "lane": "new_pick"},
        {"ticker": "B", "gate_id": "G-06", "lane": "add_winner"},
        {"ticker": "C", "gate_id": "G-06", "lane": "downgrade"},     # Watchlist: stays
        {"ticker": "D", "gate_id": "G-06g", "lane": "new_pick"},     # already new: idempotent
        {"ticker": "E", "gate_id": "G-07", "lane": "new_pick"},
    ]
    snapshot = [dict(r) for r in rows]
    out = glr.relabel_grow_today_beta_rows(rows)
    assert [r["gate_id"] for r in out] == ["G-06g", "G-06g", "G-06", "G-06g", "G-07"]
    assert rows == snapshot
    assert glr.relabel_grow_today_beta_rows(out) == out
    assert glr.relabel_grow_today_beta_rows(None) == []


def test_enrich_and_grade_relabels_old_grow_today_g06_rows_before_grouping():
    target = pa.advance_trading_days(LEDGER_REC, HORIZON)
    fn = lambda t, start, end: 100.0 if start == LEDGER_REC else 105.0 if start == target else None  # noqa: E731
    rows = [_lrow(ticker="GT", gate_id="G-06", lane="add_winner"),
            _lrow(ticker="WL", gate_id="G-06", lane="downgrade")]
    out = _grade(rows, fn)
    assert {r["ticker"]: r["gate_id"] for r in out} == {"GT": "G-06g", "WL": "G-06"}
    graded = glr.grade_by_gate(out, gate_ids=("G-06", "G-06g"), min_calls=1, firm_calls=2,
                               min_tickers=1)
    assert [(g["gate_id"], g["n_matured_evaluable"]) for g in graded] == [("G-06", 1), ("G-06g", 1)]


def test_g06g_footnote_names_the_relabel_and_the_upsert_collision():
    (note,) = glr.readout_footnotes("G-06g")
    assert "G-06g rows before " in note and "were written as G-06" in note
    assert "upsert collision" in note and glr.G06G_FIRST_WRITTEN in note
    assert glr.readout_footnotes("G-06") == []


# ── 3. ledger mean per episode ──────────────────────────────────────────────

def _ev(ticker, rec_date, alpha, surface=None, gate_id="G-04"):
    return {"ticker": ticker, "gate_id": gate_id, "rec_date": rec_date,
            "status": glr.STATUS_MATURED_EVALUABLE, "alpha_pct": alpha,
            "alpha_pct_surface": surface}


def _mean(rows):
    return glr.grade_by_gate(rows, gate_ids=("G-04",), min_calls=1, firm_calls=2,
                             min_tickers=1)[0]


def _sessions_after(d, n):
    return pa.advance_trading_days(d, n)


def test_two_episodes_ten_sessions_apart_are_two_representatives():
    d1 = LEDGER_REC
    d2 = _sessions_after(d1, 10)
    reps = glr._collapse_evaluable_by_episode([_ev("AAA", d1, 1.0), _ev("AAA", d2, 5.0)])
    assert sorted(r["alpha_pct"] for r in reps) == [1.0, 5.0]
    g = _mean([_ev("AAA", d1, 1.0), _ev("AAA", d2, 5.0)])
    assert g["n_alpha_episodes"] == 2 and g["mean_alpha_pct"] == pytest.approx(3.0)
    assert g["n_distinct_tickers_evaluable"] == 1            # banding counts unchanged


def test_a_three_session_streak_is_one_episode_represented_by_its_earliest_row():
    days = [LEDGER_REC, _sessions_after(LEDGER_REC, 1), _sessions_after(LEDGER_REC, 2),
            _sessions_after(LEDGER_REC, 3)]
    rows = [_ev("AAA", d, float(i + 1)) for i, d in enumerate(days)]
    reps = glr._collapse_evaluable_by_episode(rows)
    assert len(reps) == 1 and reps[0]["rec_date"] == LEDGER_REC and reps[0]["alpha_pct"] == 1.0


def test_episode_gap_boundary_is_the_enter_now_constant():
    gap = eno.EPISODE_GAP_SESSIONS
    near = _sessions_after(LEDGER_REC, gap)
    far = _sessions_after(LEDGER_REC, gap + 1)
    assert len(glr._collapse_evaluable_by_episode(
        [_ev("AAA", LEDGER_REC, 1.0), _ev("AAA", near, 2.0)])) == 1
    assert len(glr._collapse_evaluable_by_episode(
        [_ev("AAA", LEDGER_REC, 1.0), _ev("AAA", far, 2.0)])) == 2


def test_gap_is_measured_from_the_previous_row_so_a_long_run_stays_one_episode():
    d = LEDGER_REC
    days = [d]
    for _ in range(5):                       # every 3 sessions for 15 sessions
        days.append(_sessions_after(days[-1], eno.EPISODE_GAP_SESSIONS))
    assert len(glr._collapse_evaluable_by_episode(
        [_ev("AAA", x, 1.0) for x in days])) == 1


def test_episodes_are_per_ticker_and_same_day_app_and_cron_rows_are_one():
    d1 = LEDGER_REC
    rows = [_ev("AAA", d1, 1.0), _ev("AAA", d1, 9.0), _ev("BBB", d1, 2.0)]
    reps = glr._collapse_evaluable_by_episode(rows)
    assert {r["ticker"] for r in reps} == {"AAA", "BBB"} and len(reps) == 2
    assert [r["alpha_pct"] for r in reps if r["ticker"] == "AAA"] == [1.0]   # first in input order


def test_undated_rows_of_a_ticker_with_dated_rows_are_ignored_and_all_undated_is_one():
    dated = _ev("AAA", LEDGER_REC, 1.0)
    undated = _ev("AAA", None, 7.0)
    assert glr._collapse_evaluable_by_episode([undated, dated]) == [dated]
    assert glr._collapse_evaluable_by_episode([undated, _ev("AAA", None, 8.0)]) == [undated]


def test_legacy_headline_is_first_ever_row_per_ticker_on_the_call_time_price():
    d1, d2 = LEDGER_REC, _sessions_after(LEDGER_REC, 10)
    rows = [_ev("AAA", d1, 1.0, surface=10.0), _ev("AAA", d2, 5.0, surface=-20.0)]
    g = _mean(rows)
    assert g["mean_alpha_pct"] == pytest.approx(3.0)              # per episode, close-anchored
    assert g["mean_alpha_pct_legacy"] == pytest.approx(10.0)      # first ever row, surface
    assert g["n_alpha_tickers_legacy"] == 1


def test_legacy_headline_is_none_without_surface_alphas():
    g = _mean([_ev("AAA", LEDGER_REC, 1.0)])
    assert g["mean_alpha_pct_legacy"] is None and g["n_alpha_tickers_legacy"] == 0


def test_legacy_headline_keeps_a_row_the_new_definition_cannot_price():
    unpriced = {"ticker": "AAA", "gate_id": "G-04", "rec_date": LEDGER_REC,
                "status": glr.STATUS_MATURED_UNPRICEABLE, "alpha_pct": None,
                "alpha_pct_surface": 4.0}
    g = _mean([unpriced])
    assert g["mean_alpha_pct"] is None and g["n_matured_evaluable"] == 0
    assert g["mean_alpha_pct_legacy"] == pytest.approx(4.0)


# ── 6. held-excluded split ──────────────────────────────────────────────────

def _ep(ticker, rule_a, a30, a10, held):
    return {"ticker": ticker, "rule_a": rule_a, "alpha_30": a30, "alpha_10": a10,
            "already_held": held}


def test_exclude_held_drops_only_known_held_rows():
    rows = [_ep("A", "hold", 1.0, 1.0, "yes"), _ep("B", "hold", 1.0, 1.0, "no"),
            _ep("C", "hold", 1.0, 1.0, "unknown"), {"ticker": "D"}]
    snapshot = list(rows)
    assert [r["ticker"] for r in eno.exclude_held(rows)] == ["B", "C", "D"]
    assert rows == snapshot


def test_held_excluded_block_is_headed_post_hoc_and_never_prints_a_verdict():
    rows = [_ep(f"T{i}", "hold" if i % 2 else "clear", -1.0 if i % 2 else 2.0, 0.5,
                "yes" if i % 5 == 0 else "no") for i in range(40)]
    res = eno.go_live_check(rows, rows)
    main = eno.format_go_live_lines(res)
    post = eno.format_go_live_lines(eno.go_live_check(eno.exclude_held(rows), eno.exclude_held(rows)),
                                    post_hoc=True)
    assert main[0].startswith("GO-LIVE CHECK")
    assert any(ln.strip().startswith("OVERALL:") for ln in main)
    assert post[0].startswith("Post-hoc, not pre-registered: held names excluded")
    assert not any("OVERALL" in ln for ln in post)
    assert any("never feeds the go-live verdict" in ln for ln in post)


def test_held_excluded_cells_count_fewer_episodes_than_the_main_cells():
    rows = [_ep(f"T{i}", "hold", -1.0, 0.5, "yes" if i < 4 else "no") for i in range(10)]
    full = eno.go_live_check(rows, rows)["hold"]["n"]
    ex = eno.exclude_held(rows)
    assert full == 10 and eno.go_live_check(ex, ex)["hold"]["n"] == 6


def test_the_script_feeds_the_go_live_check_only_the_close_anchored_fields():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "scripts"
           / "enter_now_regime_readout.py").read_text(encoding="utf-8")
    assert "go_live_check(episode_rows, episode_rows)" in src
    assert "alpha_surface" in src                       # the reference block exists
    # the go-live helper's field defaults are the close-anchored alpha_30 / alpha_10
    import inspect
    sig = inspect.signature(eno.go_live_check)
    assert sig.parameters["field_30"].default == "alpha_30"
    assert sig.parameters["field_10"].default == "alpha_10"

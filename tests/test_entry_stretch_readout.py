"""entry-timing C0: the pre-registered readout aggregation (docs/plans/entry-timing.md).

Pure and synthetic: CSV-shaped row dicts (strings, "" = missing) and flat / jumping
bar frames. No network, no database.
"""
from __future__ import annotations

from datetime import date

import pandas as pd

from stock_analyzer import enter_now_readout as eno
from stock_analyzer import entry_stretch_readout as esr


# -- helpers --------------------------------------------------------------------

def _row(ticker, rec_date, episode_id, a30="", a10=""):
    return {"ticker": ticker, "rec_date": rec_date, "episode_id": episode_id,
            "alpha_30": a30, "alpha_10": a10}


def _episodes(n_hold, n_clear, *, hold_tickers=6, clear_tickers=6,
              hold_beats=0, clear_beats=None):
    """CSV-style episode rows, already classified at 3.0 by hand. `*_beats` = how many
    of that cell's alpha_30 are positive (clear_beats defaults to all of them)."""
    if clear_beats is None:
        clear_beats = n_clear
    rows = []
    for i in range(n_hold):
        a = "5.0" if i < hold_beats else "-5.0"
        rows.append({**_row(f"H{i % hold_tickers}", "2026-10-01", f"h{i}", a, a),
                     "stretch_3_0": "hold"})
    for i in range(n_clear):
        a = "5.0" if i < clear_beats else "-5.0"
        rows.append({**_row(f"C{i % clear_tickers}", "2026-10-01", f"c{i}", a, a),
                     "stretch_3_0": "clear"})
    return rows


def _res(rows, field="stretch_3_0"):
    return eno.go_live_check(rows, rows, rule_field=field)


def _bars(spec, start="2026-01-05"):
    """spec: list of (open, high, low, close). Business-day index."""
    idx = pd.bdate_range(start, periods=len(spec))
    return pd.DataFrame(spec, index=idx, columns=["Open", "High", "Low", "Close"])


FLAT = (100.0, 101.0, 99.0, 100.0)


# -- first calls ----------------------------------------------------------------

def test_first_calls_keeps_the_earliest_rec_date_per_episode():
    rows = [
        _row("AAA", "2026-10-05", "e1", "1", "1"),
        _row("AAA", "2026-10-02", "e1", "2", "2"),      # earliest of e1
        _row("AAA", "2026-10-03", "e1", "3", "3"),
        _row("BBB", "2026-11-01", "e2", "4", "4"),
    ]
    out = esr.first_calls(rows)
    by_ep = {r["episode_id"]: r for r in out}
    assert set(by_ep) == {"e1", "e2"}
    assert by_ep["e1"]["rec_date"] == "2026-10-02"
    assert by_ep["e1"]["alpha_30"] == "2"
    assert len(out) == 2


def test_first_calls_skips_rows_it_cannot_place_and_never_mutates_input():
    rows = [_row("AAA", "not-a-date", "e1"), _row("BBB", "2026-10-02", ""),
            _row("CCC", "2026-10-02", "e3")]
    snap = [dict(r) for r in rows]
    out = esr.first_calls(rows)
    assert [r["episode_id"] for r in out] == ["e3"]
    assert rows == snap


# -- classify -------------------------------------------------------------------

def test_classify_sets_hold_clear_unread_and_keeps_alpha_strings():
    eps = [_row("AAA", "2026-10-02", "e1", "1.5", "0.5"),
           _row("BBB", "2026-10-02", "e2", "-1.5", ""),
           _row("CCC", "2026-10-02", "e3", "2", "2"),
           _row("DDD", "2026-10-02", "e4", "2", "2")]
    stretch = {"e1": 3.5, "e2": 3.51, "e3": None}          # e4 absent -> unread
    out = esr.classify(eps, stretch, 3.5)
    f = esr.field_name(3.5)
    assert f == "stretch_3_5"
    assert [r[f] for r in out] == ["clear", "hold", "unread", "unread"]
    assert esr.field_name(3.0) == "stretch_3_0"
    assert "stretch_3_5" not in eps[0]          # inputs untouched
    # ... and go_live_check reads the result as is (CSV strings, "" = unmatured)
    res = eno.go_live_check(out, out, rule_field=f)
    assert res["hold"]["n"] == 1 and res["pass"]["n"] == 1 and res["unknown_30"] == 2


def test_candidates_are_the_pre_registered_pair():
    assert esr.CANDIDATES == (3.0, 3.5)


# -- the pick -------------------------------------------------------------------

def test_pick_is_3_0_when_floors_met_and_hold_beats_less_often():
    rows = _episodes(20, 20, hold_beats=5, clear_beats=15)       # 25% vs 75%
    assert esr.pick(_res(rows)) == 3.0
    assert esr.pick_reason(_res(rows)) is None


def test_pick_is_3_5_when_hold_equals_clear():
    rows = _episodes(20, 20, hold_beats=10, clear_beats=10)
    assert esr.pick(_res(rows)) == 3.5
    assert esr.pick_reason(_res(rows)) == "hold not below clear"


def test_pick_is_3_5_when_hold_beats_more_often_than_clear():
    rows = _episodes(20, 20, hold_beats=15, clear_beats=5)
    assert esr.pick(_res(rows)) == 3.5
    assert esr.pick_reason(_res(rows)) == "hold not below clear"


def test_pick_is_3_5_when_floor_not_met_on_episodes():
    rows = _episodes(14, 20, hold_beats=0, clear_beats=20)       # 14 hold episodes
    assert esr.pick(_res(rows)) == 3.5
    assert esr.pick_reason(_res(rows)) == "not enough data"


def test_pick_is_3_5_when_floor_not_met_on_tickers():
    rows = _episodes(15, 20, hold_tickers=4, hold_beats=0, clear_beats=20)
    res = _res(rows)
    assert res["hold"]["n"] == 15 and res["hold"]["tickers"] == 4
    assert esr.pick(res) == 3.5
    assert esr.pick_reason(res) == "not enough data"


def test_pick_exactly_at_the_floor_is_enough():
    rows = _episodes(15, 15, hold_tickers=5, clear_tickers=5, hold_beats=0, clear_beats=15)
    assert esr.pick(_res(rows)) == 3.0


def test_pick_never_raises_on_a_malformed_result():
    assert esr.pick(None) == 3.5
    assert esr.pick({}) == 3.5


# -- the cost of waiting ----------------------------------------------------------

def _jump_then(later):
    """30 flat bars, then the call-day bar (open 108), then the `later` bars.
    Returns (df, rec_date)."""
    spec = [FLAT] * 30 + [(108.0, 109.0, 107.0, 108.0)] + list(later)
    df = _bars(spec)
    return df, df.index[30].date()


def test_wait_move_comes_back_on_day_3():
    later = [(130.0, 131.0, 129.0, 130.0), (130.0, 131.0, 129.0, 130.0),
             (101.0, 102.0, 100.0, 101.0), (95.0, 96.0, 94.0, 95.0)]
    df, rec = _jump_then(later)
    out = esr.wait_move(df, rec, 3.0)
    assert out["status"] == "came_back"
    assert out["sessions"] == 3
    assert abs(out["move_pct"] - (101.0 / 108.0 - 1.0) * 100.0) < 1e-9


def test_wait_move_never_comes_back_within_the_horizon():
    # five bars gapping up 20% a day: stretch stays far above 3.0 for the whole horizon
    later, px = [], 108.0
    for _ in range(6):
        px *= 1.2
        later.append((px, px * 1.01, px * 0.99, px))
    df, rec = _jump_then(later)
    out = esr.wait_move(df, rec, 3.0, horizon=5)
    assert out["status"] == "never"
    assert out["move_pct"] is None


def test_wait_move_pending_when_the_data_ends_before_the_horizon():
    later = [(130.0, 131.0, 129.0, 130.0), (130.0, 131.0, 129.0, 130.0)]
    df, rec = _jump_then(later)
    assert esr.wait_move(df, rec, 3.0)["status"] == "pending"      # only 2 later bars of 30
    df2, rec2 = _jump_then([])
    assert esr.wait_move(df2, rec2, 3.0)["status"] == "pending"


def test_wait_move_unread_without_the_call_day_bar():
    df, _ = _jump_then([(101.0, 102.0, 100.0, 101.0)])
    assert esr.wait_move(df, date(2030, 1, 1), 3.0)["status"] == "unread"
    assert esr.wait_move(None, date(2026, 3, 1), 3.0)["status"] == "unread"


def test_wait_cost_aggregates_moves_and_counts():
    back, rec_b = _jump_then([(130.0, 131.0, 129.0, 130.0), (130.0, 131.0, 129.0, 130.0),
                              (101.0, 102.0, 100.0, 101.0)])
    px, away = 108.0, []
    for _ in range(6):
        px *= 1.2
        away.append((px, px * 1.01, px * 0.99, px))
    never, rec_n = _jump_then(away)
    short, rec_s = _jump_then([(130.0, 131.0, 129.0, 130.0)])
    out = esr.wait_cost([(back, rec_b), (never, rec_n), (short, rec_s), (None, rec_b)],
                        3.0, horizon=5)
    assert len(out["moves"]) == 1
    assert out["never"] == 1 and out["pending"] == 1 and out["unread"] == 1
    assert abs(out["moves"][0] - (101.0 / 108.0 - 1.0) * 100.0) < 1e-9


# -- the report -----------------------------------------------------------------

def _per_candidate(rows_3_0, rows_3_5=None):
    out = {}
    for c, rows in ((3.0, rows_3_0), (3.5, rows_3_5 if rows_3_5 is not None else rows_3_0)):
        field = esr.field_name(c)
        rows = [{**r, field: r.get("stretch_3_0")} for r in rows]
        out[c] = esr.summarise_candidate(
            rows, c, xcheck_rows=rows,
            wait={"moves": [-2.0, 4.0, 1.0], "never": 2, "pending": 1, "unread": 0})
    return out


_META = {"n_episodes": 40, "n_tickers": 12, "missing_episodes": 3, "missing_tickers": 2,
         "first_date": "2026-09-10", "last_date": "2026-12-15"}


def test_report_pick_line_3_0():
    rows = _episodes(20, 20, hold_beats=5, clear_beats=15)
    lines = esr.format_report(_per_candidate(rows), _META)
    assert lines[-1] == "ENTRY_STRETCH_MAX_ATR pick (pre-registered rule): 3.0"


def test_report_pick_line_3_5_with_reason():
    rows = _episodes(20, 20, hold_beats=10, clear_beats=10)
    lines = esr.format_report(_per_candidate(rows), _META)
    assert lines[-1] == ("ENTRY_STRETCH_MAX_ATR pick (pre-registered rule): "
                         "3.5 (hold not below clear)")
    rows = _episodes(10, 20, hold_beats=0, clear_beats=20)
    lines = esr.format_report(_per_candidate(rows), _META)
    assert lines[-1] == ("ENTRY_STRETCH_MAX_ATR pick (pre-registered rule): "
                         "3.5 (not enough data)")


def test_report_withholds_figures_for_a_cell_below_the_floors():
    rows = _episodes(10, 20, hold_beats=0, clear_beats=20)
    text = "\n".join(esr.format_report(_per_candidate(rows), _META))
    assert "below the floor, figures withheld" in text
    # the hold cell (10 episodes) shows no share; the clear cell (20) does
    hold_lines = [ln for ln in text.splitlines() if "hold" in ln.lower() and "episodes 10" in ln]
    assert hold_lines and all("beat SPY" not in ln for ln in hold_lines)


def test_report_carries_the_caveat_cross_check_wait_cost_and_unread_lines():
    rows = _episodes(20, 20, hold_beats=5, clear_beats=15)
    text = "\n".join(esr.format_report(_per_candidate(rows), _META))
    assert "sample 2026-09-10..2026-12-15, one market regime" in text
    assert "prior-close cross-check" in text
    assert "wait cost" in text.lower() and "never came back" in text
    assert "unread" in text and "missing" in text
    assert "3.0" in text and "3.5" in text

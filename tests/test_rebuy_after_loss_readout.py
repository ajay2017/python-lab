"""A2-4 (docs/plans/entry-holds-batch-a.md, "A2b build spec" + the Q7 pre-registration):
the re-buy-after-loss readout. `stock_analyzer/rebuy_after_loss_readout.py` assigns each
journal BUY a cell, builds episodes with the pre-split, maps the cells onto
`enter_now_readout.go_live_check(rule_field="cell")` and words the verdict under the
stopping rule. `scripts/rebuy_after_loss_readout.py` is the read-only runner.

Synthetic journals only; no DB, no network.
"""
import ast
import copy
import pathlib
from datetime import date

import pandas as pd
import pytest

from stock_analyzer import enter_now_readout as eno
from stock_analyzer import rebuy_after_loss_readout as rb

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_TODAY = date(2026, 12, 2)
_COLS = ["id", "ticker", "action", "shares", "price", "cost_basis", "realized_pnl",
         "trigger_type", "traded_at", "traded_at_time_known"]


def _row(id_, ticker, action, shares, price, day, hhmm="15:00", trigger=None, known=None):
    """One trade; `day` is a date or an ISO date string, `hhmm` is a UTC clock."""
    return {"id": id_, "ticker": ticker, "action": action, "shares": shares, "price": price,
            "cost_basis": None, "realized_pnl": None, "trigger_type": trigger,
            "traded_at": f"{day}T{hhmm}:00Z", "traded_at_time_known": known}


def _df(rows):
    return pd.DataFrame(rows, columns=_COLS)


def _cells(rows, today=_TODAY):
    out = rb.classify_buys(_df(rows), today=today)
    return out, [(b["buy_date"], b["cell_name"]) for b in out["buys"]]


# Mondays / weekdays used below: 2026-06-01 Mon, 06-02 Tue, 06-03 Wed.
_JAN = date(2026, 1, 5)


# ── cell assignment ──────────────────────────────────────────────────────────

def test_none_trades_is_none():
    assert rb.classify_buys(None, today=_TODAY) is None


def test_empty_journal_has_no_buys():
    out = rb.classify_buys(pd.DataFrame(columns=_COLS), today=_TODAY)
    assert out["buys"] == [] and out["same_day_pairs"] == 0


def test_rebuy_after_a_loss_sale():
    out, cells = _cells([
        _row(1, "AAA", "BUY", 10, 100.0, _JAN),
        _row(2, "AAA", "SELL", 10, 80.0, date(2026, 6, 2)),
        _row(3, "AAA", "BUY", 10, 85.0, date(2026, 6, 3)),
    ])
    assert cells == [(_JAN, "other_buy"), (date(2026, 6, 3), "rebuy_after_loss")]
    b = out["buys"][1]
    assert b["cell"] == "hold" and b["loss_dollars"] == pytest.approx(200.0)
    assert b["days_since"] == 1 and not b["gain_only"]
    assert out["buys"][0]["cell"] == "clear"


def test_day_30_in_day_31_out():
    base = [_row(1, "AAA", "BUY", 10, 100.0, _JAN), _row(2, "AAA", "SELL", 10, 80.0, date(2026, 6, 1))]
    _, c30 = _cells(base + [_row(3, "AAA", "BUY", 5, 85.0, date(2026, 7, 1))])
    _, c31 = _cells(base + [_row(3, "AAA", "BUY", 5, 85.0, date(2026, 7, 2))])
    assert c30[-1][1] == "rebuy_after_loss"
    assert c31[-1][1] == "other_buy"


def test_a_sale_dated_after_the_buy_is_not_before_it():
    _, cells = _cells([
        _row(1, "AAA", "BUY", 10, 100.0, _JAN),
        _row(2, "AAA", "BUY", 5, 90.0, date(2026, 6, 1)),
        _row(3, "AAA", "SELL", 10, 80.0, date(2026, 6, 5)),
    ])
    assert cells[1] == (date(2026, 6, 1), "other_buy")


def test_priceless_loss_sell_is_unknown_cost_not_a_loss():
    for price in (None, 0.0):
        _, cells = _cells([
            _row(1, "AAA", "BUY", 10, 100.0, _JAN),
            _row(2, "AAA", "SELL", 10, price, date(2026, 6, 2)),
            _row(3, "AAA", "BUY", 10, 85.0, date(2026, 6, 3)),
        ])
        assert cells[-1][1] == "unknown_cost", price


def test_one_gain_lot_plus_one_unknown_cost_lot_is_unknown_cost():
    out, cells = _cells([
        _row(1, "AAA", "BUY", 10, 50.0, _JAN),
        _row(2, "AAA", "BUY", 10, None, date(2026, 1, 6)),      # cost unknown
        _row(3, "AAA", "SELL", 20, 80.0, date(2026, 6, 2)),
        _row(4, "AAA", "BUY", 10, 85.0, date(2026, 6, 3)),
    ])
    assert cells[-1][1] == "unknown_cost"
    assert out["buys"][-1]["cell"] == "unknown_cost" and not out["buys"][-1]["gain_only"]


def test_loss_lot_plus_gain_lot_is_rebuy():
    _, cells = _cells([
        _row(1, "AAA", "BUY", 10, 100.0, _JAN),
        _row(2, "AAA", "BUY", 10, 50.0, date(2026, 1, 6)),
        _row(3, "AAA", "SELL", 20, 70.0, date(2026, 6, 2)),     # lot 1 loses 300, lot 2 gains 200
        _row(4, "AAA", "BUY", 10, 85.0, date(2026, 6, 3)),
    ])
    assert cells[-1][1] == "rebuy_after_loss"


def test_mixed_lot_sale_with_a_net_gain_but_one_losing_lot_is_rebuy():
    out, cells = _cells([
        _row(1, "AAA", "BUY", 10, 100.0, _JAN),
        _row(2, "AAA", "BUY", 10, 10.0, date(2026, 1, 6)),
        _row(3, "AAA", "SELL", 15, 80.0, date(2026, 6, 2)),     # net +150, lot 1 loses 200
        _row(4, "AAA", "BUY", 10, 85.0, date(2026, 6, 3)),
    ])
    assert cells[-1][1] == "rebuy_after_loss"
    assert out["buys"][-1]["loss_dollars"] == pytest.approx(200.0)


def test_gain_only_window_is_other_buy_with_the_gain_only_flag():
    out, cells = _cells([
        _row(1, "AAA", "BUY", 10, 50.0, _JAN),
        _row(2, "AAA", "SELL", 10, 80.0, date(2026, 6, 2)),
        _row(3, "AAA", "BUY", 10, 85.0, date(2026, 6, 3)),
    ])
    assert cells[-1][1] == "other_buy"
    assert out["buys"][-1]["gain_only"] is True and out["buys"][-1]["cell"] == "clear"
    assert out["buys"][0]["gain_only"] is False


def test_split_rows_are_not_buys():
    out, cells = _cells([
        _row(1, "AAA", "BUY", 10, 100.0, _JAN),
        _row(2, "AAA", "SPLIT", 20, None, date(2026, 3, 1)),
    ])
    assert len(out["buys"]) == 1


def test_a_buy_in_another_ticker_window_is_not_affected():
    _, cells = _cells([
        _row(1, "AAA", "BUY", 10, 100.0, _JAN),
        _row(2, "AAA", "SELL", 10, 80.0, date(2026, 6, 2)),
        _row(3, "BBB", "BUY", 10, 85.0, date(2026, 6, 3)),
    ])
    assert cells[-1] == (date(2026, 6, 3), "other_buy")


def test_new_position_versus_add():
    out, _ = _cells([
        _row(1, "AAA", "BUY", 10, 100.0, _JAN),
        _row(2, "AAA", "BUY", 5, 101.0, date(2026, 1, 6)),
        _row(3, "AAA", "SELL", 15, 120.0, date(2026, 2, 2)),
        _row(4, "AAA", "BUY", 5, 100.0, date(2026, 3, 2)),
    ])
    assert [b["is_add"] for b in out["buys"]] == [False, True, False]


# ── same-day ordering ───────────────────────────────────────────────────────

def _same_day(sale_hhmm, buy_hhmm, sale_known=None, buy_known=None):
    d = date(2026, 6, 2)
    return _cells([
        _row(1, "AAA", "BUY", 10, 100.0, _JAN),
        _row(2, "AAA", "SELL", 10, 80.0, d, hhmm=sale_hhmm, known=sale_known),
        _row(3, "AAA", "BUY", 10, 85.0, d, hhmm=buy_hhmm, known=buy_known),
    ])


def test_same_date_loss_sale_timed_after_the_buy_is_other_buy():
    # the buy at 14:00Z is placed before the sale at 15:00Z; row order is by time
    d = date(2026, 6, 2)
    out, cells = _cells([
        _row(1, "AAA", "BUY", 10, 100.0, _JAN),
        _row(2, "AAA", "BUY", 10, 85.0, d, hhmm="14:00"),
        _row(3, "AAA", "SELL", 10, 80.0, d, hhmm="15:00"),
    ])
    assert cells[1] == (d, "other_buy")
    assert out["same_day_pairs"] == 0


def test_same_date_loss_sale_timed_before_the_buy_is_rebuy():
    out, cells = _same_day("14:00", "15:00")
    assert cells[-1][1] == "rebuy_after_loss"
    assert out["same_day_pairs"] == 0                # both rows have a real time


def test_same_date_with_no_time_of_day_counts_and_the_pair_count_goes_up():
    d = date(2026, 6, 2)
    # an import-anchored SELL (16:00 ET = 20:00Z in June) after a real-time buy
    out, cells = _cells([
        _row(1, "AAA", "BUY", 10, 100.0, _JAN),
        _row(2, "AAA", "BUY", 10, 85.0, d, hhmm="14:00"),
        _row(3, "AAA", "SELL", 10, 80.0, d, hhmm="20:00"),
    ])
    assert cells[1] == (d, "rebuy_after_loss")
    assert out["same_day_pairs"] == 1
    # time_known False on the buy has the same effect
    out2, cells2 = _cells([
        _row(1, "AAA", "BUY", 10, 100.0, _JAN),
        _row(2, "AAA", "BUY", 10, 85.0, d, hhmm="14:00", known=False),
        _row(3, "AAA", "SELL", 10, 80.0, d, hhmm="15:00"),
    ])
    assert cells2[1] == (d, "rebuy_after_loss") and out2["same_day_pairs"] == 1


def test_an_earlier_day_loss_does_not_need_a_time_and_adds_no_pair():
    out, cells = _cells([
        _row(1, "AAA", "BUY", 10, 100.0, _JAN),
        _row(2, "AAA", "SELL", 10, 80.0, date(2026, 6, 2), hhmm="20:00"),
        _row(3, "AAA", "BUY", 10, 85.0, date(2026, 6, 3), hhmm="20:00"),
    ])
    assert cells[-1][1] == "rebuy_after_loss" and out["same_day_pairs"] == 0


def test_a_same_day_gain_sale_after_the_buy_is_not_a_window_sale():
    _, cells = _cells([
        _row(1, "AAA", "BUY", 10, 50.0, _JAN),
        _row(2, "AAA", "BUY", 10, 85.0, date(2026, 6, 2), hhmm="14:00"),
        _row(3, "AAA", "SELL", 10, 80.0, date(2026, 6, 2), hhmm="15:00"),
    ])
    assert cells[1][1] == "other_buy"


# ── ET dates ────────────────────────────────────────────────────────────────

def test_a_2330_et_sale_stored_as_next_day_utc_counts_on_its_et_date():
    # 2026-06-02 03:30Z is Jun 1 23:30 ET; day 30 after Jun 1 is Jul 1
    base = [_row(1, "AAA", "BUY", 10, 100.0, _JAN),
            _row(2, "AAA", "SELL", 10, 80.0, "2026-06-02", hhmm="03:30")]
    _, c_in = _cells(base + [_row(3, "AAA", "BUY", 5, 85.0, date(2026, 7, 1))])
    _, c_out = _cells(base + [_row(3, "AAA", "BUY", 5, 85.0, date(2026, 7, 2))])
    assert c_in[-1][1] == "rebuy_after_loss" and c_out[-1][1] == "other_buy"


def test_a_late_et_buy_stored_as_next_day_utc_is_dated_by_its_et_day():
    out, _ = _cells([_row(1, "AAA", "BUY", 10, 100.0, "2026-06-03", hhmm="03:30")])
    assert out["buys"][0]["buy_date"] == date(2026, 6, 2)


def test_anchor_session_rolls_a_weekend_to_the_next_session():
    assert rb.anchor_session(date(2026, 12, 2)) == date(2026, 12, 2)
    assert rb.anchor_session(date(2026, 12, 5)) == date(2026, 12, 7)         # Saturday
    assert rb.anchor_session(date(2026, 4, 3)) == date(2026, 4, 6)           # Good Friday
    out, _ = _cells([_row(1, "AAA", "BUY", 10, 100.0, "2026-12-05")], today=date(2026, 12, 8))
    assert out["buys"][0]["anchor_date"] == date(2026, 12, 7)


# ── episodes ────────────────────────────────────────────────────────────────

def _mon_tue_wed():
    return [
        _row(1, "AAA", "BUY", 10, 100.0, date(2026, 6, 1)),    # Mon
        _row(2, "AAA", "SELL", 10, 80.0, date(2026, 6, 2)),    # Tue, a loss
        _row(3, "AAA", "BUY", 10, 85.0, date(2026, 6, 3)),     # Wed
    ]


def test_buy_mon_loss_sale_tue_buy_wed_is_two_episodes_the_second_a_rebuy():
    out = rb.classify_buys(_df(_mon_tue_wed()), today=_TODAY)
    eps = rb.build_episodes(out["buys"], out["df"])
    assert len(eps) == 2
    assert [e["first"]["cell_name"] for e in eps] == ["other_buy", "rebuy_after_loss"]
    assert [e["first_date"] for e in eps] == [date(2026, 6, 1), date(2026, 6, 3)]


def test_rule_a_group_episodes_is_unchanged_by_the_pre_split():
    # without the pre-split the same two buys (1 session apart) are ONE episode, and
    # building ours neither mutates the input nor changes group_episodes' result.
    out = rb.classify_buys(_df(_mon_tue_wed()), today=_TODAY)
    calls = [dict(c) for c in out["buys"]]
    before = copy.deepcopy(calls)
    plain = eno.group_episodes(calls)
    assert len(plain) == 1 and plain[0]["n_calls"] == 2
    assert calls == before
    rb.build_episodes(out["buys"], out["df"])
    again = eno.group_episodes(calls)
    assert [(e["episode_id"], e["n_calls"]) for e in again] == [(e["episode_id"], e["n_calls"]) for e in plain]


def test_a_sale_between_two_buys_ends_the_episode_even_without_a_loss():
    out = rb.classify_buys(_df([
        _row(1, "AAA", "BUY", 10, 50.0, date(2026, 6, 1)),
        _row(2, "AAA", "SELL", 10, 80.0, date(2026, 6, 2)),    # a gain
        _row(3, "AAA", "BUY", 10, 85.0, date(2026, 6, 3)),
    ]), today=_TODAY)
    assert len(rb.build_episodes(out["buys"], out["df"])) == 2


def test_nearby_buys_with_no_sale_are_one_episode_and_far_buys_are_two():
    out = rb.classify_buys(_df([
        _row(1, "AAA", "BUY", 10, 100.0, date(2026, 6, 1)),
        _row(2, "AAA", "BUY", 10, 100.0, date(2026, 6, 3)),
        _row(3, "AAA", "BUY", 10, 100.0, date(2026, 6, 24)),
    ]), today=_TODAY)
    eps = rb.build_episodes(out["buys"], out["df"])
    assert [e["n_calls"] for e in eps] == [2, 1]
    rows = rb.episode_rows(eps)
    assert [r["n_buys_in_episode"] for r in rows] == [2, 1]


def _loss_sale_then(buys):
    """A January buy, a loss sale on Mon 2026-06-01, then `buys` (id, shares, price, date)."""
    rows = [_row(1, "AAA", "BUY", 20, 100.0, _JAN),
            _row(2, "AAA", "SELL", 5, 80.0, date(2026, 6, 1))]
    rows += [_row(10 + k, "AAA", "BUY", sh, px, d) for k, (sh, px, d) in enumerate(buys)]
    out = rb.classify_buys(_df(rows), today=_TODAY)
    return out, rb.build_episodes(out["buys"], out["df"])


def test_consecutive_rebuys_with_no_sale_between_are_one_episode():
    # loss sale Mon, re-buys Tue, Wed, Thu (no SELL between them): one re-buy episode
    out, eps = _loss_sale_then([(5, 85.0, date(2026, 6, 2)), (5, 86.0, date(2026, 6, 3)),
                                (5, 87.0, date(2026, 6, 4))])
    assert [b["cell_name"] for b in out["buys"]] == ["other_buy"] + ["rebuy_after_loss"] * 3
    assert [e["first"]["cell_name"] for e in eps] == ["other_buy", "rebuy_after_loss"]
    assert [e["n_calls"] for e in eps] == [1, 3]
    assert eps[1]["first_date"] == date(2026, 6, 2)
    assert rb.episode_rows(eps)[1]["n_buys_in_episode"] == 3


def test_rebuys_further_apart_than_the_gap_with_no_sale_are_two_episodes():
    # re-buy Tue, then the next Tue (> 3 sessions, still inside the 30-day window, no SELL)
    out, eps = _loss_sale_then([(5, 85.0, date(2026, 6, 2)), (5, 86.0, date(2026, 6, 9))])
    assert [b["cell_name"] for b in out["buys"]][1:] == ["rebuy_after_loss"] * 2
    assert [e["first"]["cell_name"] for e in eps] == [
        "other_buy", "rebuy_after_loss", "rebuy_after_loss"]
    assert [e["first_date"] for e in eps][1:] == [date(2026, 6, 2), date(2026, 6, 9)]


def test_a_sale_between_two_rebuys_splits_them_even_when_close():
    out = rb.classify_buys(_df([
        _row(1, "AAA", "BUY", 20, 100.0, _JAN),
        _row(2, "AAA", "SELL", 5, 80.0, date(2026, 6, 1)),
        _row(3, "AAA", "BUY", 5, 85.0, date(2026, 6, 2)),       # rebuy
        _row(4, "AAA", "SELL", 5, 70.0, date(2026, 6, 3)),      # another sale between
        _row(5, "AAA", "BUY", 5, 86.0, date(2026, 6, 4)),       # rebuy again
    ]), today=_TODAY)
    eps = rb.build_episodes(out["buys"], out["df"])
    assert [e["first"]["cell_name"] for e in eps] == [
        "other_buy", "rebuy_after_loss", "rebuy_after_loss"]


def test_a_rebuy_after_a_non_rebuy_buy_starts_a_new_episode_with_no_sale_between():
    # two buys 1 session apart, no SELL between. The first is relabelled other_buy by hand: a
    # unit test of the split rule only. A real journal almost never reaches this (a loss sale
    # not between the buys is inside the earlier buy's window too); the one natural route is a
    # sale with the earlier buy's exact traded_at and a lower id. The rebuy is split off rather
    # than grouped under the first buy's cell.
    out = rb.classify_buys(_df([
        _row(1, "AAA", "BUY", 20, 100.0, _JAN),
        _row(2, "AAA", "SELL", 5, 80.0, date(2026, 6, 1)),
        _row(3, "AAA", "BUY", 5, 85.0, date(2026, 6, 2)),
        _row(4, "AAA", "BUY", 5, 86.0, date(2026, 6, 3)),
    ]), today=_TODAY)
    out["buys"][1]["cell_name"] = "other_buy"
    eps = rb.build_episodes(out["buys"], out["df"])
    assert [e["first"]["cell_name"] for e in eps] == [
        "other_buy", "other_buy", "rebuy_after_loss"]
    assert [e["n_calls"] for e in eps] == [1, 1, 1]


def test_a_non_rebuy_buy_after_a_rebuy_groups_with_it_under_the_first_buys_cell():
    # the split is only at a rebuy: a later other_buy within the gap joins the episode
    out = rb.classify_buys(_df([
        _row(1, "AAA", "BUY", 20, 100.0, _JAN),
        _row(2, "AAA", "SELL", 5, 80.0, date(2026, 6, 1)),
        _row(3, "AAA", "BUY", 5, 85.0, date(2026, 6, 2)),
        _row(4, "AAA", "BUY", 5, 86.0, date(2026, 6, 3)),
    ]), today=_TODAY)
    out["buys"][2]["cell_name"] = "other_buy"
    eps = rb.build_episodes(out["buys"], out["df"])
    assert [e["first"]["cell_name"] for e in eps] == ["other_buy", "rebuy_after_loss"]
    assert [e["n_calls"] for e in eps] == [1, 2]


# ── the pre-registered check ────────────────────────────────────────────────

def _eps(cell, n, beat, tickers, a30, a10, start=1):
    """n episode rows in one cell: `beat` of them with positive alpha, over `tickers` names."""
    rows = []
    for i in range(n):
        pos = i < beat
        rows.append({"ticker": f"T{start + i % tickers}", "cell_name": rb.REBUY if cell == "hold" else rb.OTHER,
                     "cell": cell, "buy_date": date(2026, 6, 1 + i % 20),
                     "alpha_30": a30 if pos else -abs(a30), "alpha_10": a10 if pos else -abs(a10),
                     "loss_dollars": 0.0, "gain_only": False, "days_since": 3})
    return rows


def _pass_rows():
    # re-buy: 15% beat SPY, median negative; other: 60% beat
    return (_eps("hold", 20, 3, 6, 5.0, 2.0) + _eps("clear", 20, 12, 6, 5.0, 2.0, start=20))


def test_below_the_floors_the_verdict_is_not_enough_data_never_not_met():
    rows = _eps("hold", 5, 1, 3, 5.0, 2.0) + _eps("clear", 5, 3, 3, 5.0, 2.0, start=20)
    res = rb.go_live(rows, rows)
    assert res["data_sufficient"] is False
    out = "\n".join(rb.check_lines(res) + rb.verdict_lines(
        res, population_ok=True, counted_read=True, today=date(2027, 2, 15)))
    assert "NOT ENOUGH DATA" in out
    assert "NOT MET" not in out
    # `overall` itself reads NOT MET on thin data: the printer must not use it
    assert res["overall"] == "NOT MET"


def test_not_met_with_the_floors_met_prints_the_closing_line():
    rows = (_eps("hold", 20, 12, 6, 5.0, 2.0) + _eps("clear", 20, 12, 6, 5.0, 2.0, start=20))
    res = rb.go_live(rows, rows)
    assert res["data_sufficient"] is True and res["overall"] == "NOT MET"
    v = "\n".join(rb.verdict_lines(res, population_ok=True, counted_read=True))
    assert "NOT MET" in v and "closes the question" in v and "NOT ENOUGH DATA" not in v
    assert "fresh pre-registration" in v


def test_not_met_on_a_day_that_is_not_a_counted_read_does_not_say_it_closed():
    rows = (_eps("hold", 20, 12, 6, 5.0, 2.0) + _eps("clear", 20, 12, 6, 5.0, 2.0, start=20))
    v = "\n".join(rb.verdict_lines(rb.go_live(rows, rows), population_ok=True, counted_read=False))
    assert "INFORMATIONAL" in v and "would close the question" in v


def test_first_met_prints_pass_needs_the_confirming_read():
    res = rb.go_live(_pass_rows(), _pass_rows())
    assert res["overall"] == "ALL MET"
    v = "\n".join(rb.verdict_lines(res, population_ok=True, counted_read=True))
    assert "Pass, needs the confirming read" in v
    assert "switches nothing on" in v


def test_confirming_read_met_licenses_a_design_only():
    res = rb.go_live(_pass_rows(), _pass_rows())
    v = "\n".join(rb.verdict_lines(res, population_ok=True, counted_read=True, confirming=True))
    assert "confirmed" in v and "DESIGNING" in v and "switches nothing on" in v


def test_not_met_at_the_confirming_read_closes_it():
    rows = (_eps("hold", 20, 12, 6, 5.0, 2.0) + _eps("clear", 20, 12, 6, 5.0, 2.0, start=20))
    v = "\n".join(rb.verdict_lines(rb.go_live(rows, rows), population_ok=True,
                                   counted_read=True, confirming=True))
    assert "not confirmed" in v and "closes the question" in v


def test_sunset_read_closes_unmet_floors_as_not_enough_data():
    rows = _eps("hold", 5, 1, 3, 5.0, 2.0) + _eps("clear", 5, 3, 3, 5.0, 2.0, start=20)
    res = rb.go_live(rows, rows)
    v = "\n".join(rb.verdict_lines(res, population_ok=True, counted_read=True,
                                   today=date(2027, 12, 31)))
    assert "sunset" in v and "'not enough data'" in v and "NOT MET" not in v
    early = "\n".join(rb.verdict_lines(res, population_ok=True, counted_read=True,
                                       today=date(2027, 2, 15)))
    assert "sunset" not in early


def test_other_population_prints_no_verdict():
    res = rb.go_live(_pass_rows(), _pass_rows())
    for ok in (False,):
        assert rb.verdict_lines(res, population_ok=ok, counted_read=True) == [
            "VERDICT: no verdict (not the pre-registered population)"]
    assert rb.population_ok(3, None) is True
    assert rb.population_ok(3, date(2026, 9, 1)) is False       # --since
    assert rb.population_ok(2, None) is False                   # non-default gap
    assert rb.population_ok(4, "") is False


def test_header_names_the_next_counted_read_and_flags_a_non_default_population():
    h = "\n".join(rb.header_lines(date(2026, 12, 2)))
    assert "2027-02-15" in h and "informational" in h and "counts for nothing" in h
    assert "INFORMATIONAL run (no --counted-read)" in h
    h2 = "\n".join(rb.header_lines(date(2026, 12, 2), since=date(2026, 9, 1)))
    assert "NOT the pre-registered one" in h2 and "no verdict (not the pre-registered population)" in h2
    assert rb.next_counted_read(date(2028, 1, 1)) is None


def test_a_counted_header_names_the_checkpoint_and_the_counts_only_if_line():
    h = "\n".join(rb.header_lines(date(2027, 2, 16), counted_read=date(2027, 2, 15)))
    assert "COUNTED READ for the 2027-02-15 checkpoint, evaluated AS OF that date" in h
    assert ('This read counts only if it is listed under CLAUDE.md "Dated gates" and the '
            "question is still open (no earlier counted NOT MET; not past the 2027-12-31 "
            "sunset). The script can't check either.") in h
    assert "INFORMATIONAL" not in h
    # an informational run never prints the counts-only-if line
    assert "counts only if" not in "\n".join(rb.header_lines(date(2027, 2, 15)))


def test_a_non_pre_registered_population_prints_cells_but_no_criterion_status():
    rows = (_eps("hold", 20, 12, 6, 5.0, 2.0) + _eps("clear", 20, 12, 6, 5.0, 2.0, start=20))
    res = rb.go_live(rows, rows)
    out = "\n".join(rb.check_lines(res, show_criteria=False) + rb.verdict_lines(
        res, population_ok=False, counted_read=True))
    assert "episodes 20" in out and "no verdict (not the pre-registered population)" in out
    assert "NOT MET" not in out and "MET" not in out.replace("NOT ENOUGH", "")


def test_the_event_split_labels_before_and_from():
    rows = [dict(r, buy_date=date(2026, 11, 1 + i % 28)) for i, r in enumerate(_pass_rows())]
    text = "\n".join(rb.event_split_lines(rows, "alpha_30"))
    assert "buys before that date:" in text and "buys from that date:" in text


def test_the_cells_feed_go_live_check_unchanged(monkeypatch):
    seen = {}

    def fake(rows_30, rows_10, **kw):
        seen["rows"], seen["kw"] = (rows_30, rows_10), kw
        return {"ok": True}

    monkeypatch.setattr(rb.eno, "go_live_check", fake)
    r30, r10 = [{"cell": "hold"}], [{"cell": "clear"}]
    assert rb.go_live(r30, r10) == {"ok": True}
    assert seen["rows"] == (r30, r10) and seen["kw"] == {"rule_field": "cell"}
    assert rb._VERDICT_OF[rb.REBUY] == "hold" and rb._VERDICT_OF[rb.OTHER] == "clear"


def test_cell_to_verdict_values_are_what_go_live_check_reads():
    # "hold" / "clear" are exactly the two values go_live_check's cells select on
    out = rb.classify_buys(_df(_mon_tue_wed()), today=_TODAY)
    assert {b["cell"] for b in out["buys"]} == {"hold", "clear"}


# ── exploratory output ──────────────────────────────────────────────────────

def test_exploratory_lines_name_every_pre_registered_split():
    out = rb.classify_buys(_df(_mon_tue_wed()), today=_TODAY)
    eps = rb.build_episodes(out["buys"], out["df"])
    rows = rb.episode_rows(eps)
    text = "\n".join(rb.exploratory_lines(out["buys"], rows, rows, out["lots"],
                                          out["same_day_pairs"]))
    for needle in ("rebuy_after_gain_only", "same-day pairs", "DEFERRED LOSS", "CONCENTRATION",
                   "most frequent re-buy ticker", "rule A's verdict", "trigger type",
                   "stock vs ETF", "new position vs add", "days since the loss sale",
                   "WINNERS A HOLD WOULD HAVE MISSED", "REALIZED P&L", "NOT GRADED",
                   "POPULATION EVENTS", "rule A went live", "the wash-sale note shipped (A2-3) (2026-12-02)"):
        assert needle in text, needle
    assert "$200.00" in text            # the re-buy episode's deferred loss
    assert "NOT MET" not in text and "ENOUGH DATA" not in text


def test_deferred_loss_is_per_cell():
    out = rb.classify_buys(_df(_mon_tue_wed()), today=_TODAY)
    rows = rb.episode_rows(rb.build_episodes(out["buys"], out["df"]))
    text = "\n".join(rb.deferred_loss_lines(rows))
    assert "rebuy_after_loss" in text and "$200.00" in text and "other_buy" in text


# ── AST pins ────────────────────────────────────────────────────────────────

def _tree(rel):
    return ast.parse((_ROOT / rel).read_text(encoding="utf-8"))


def test_the_readout_imports_lot_kind_and_has_no_copy_of_the_rule():
    src = (_ROOT / "stock_analyzer" / "rebuy_after_loss_readout.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported = [(n.module, a.name) for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                for a in n.names]
    assert ("stock_analyzer.wash_sale_note", "lot_kind") in imported
    assert not any(isinstance(n, ast.FunctionDef) and n.name == "lot_kind" for n in ast.walk(tree))
    assert "gain < 0" not in src and "gain<0" not in src
    # group_episodes is reused, never redefined
    assert not any(isinstance(n, ast.FunctionDef) and n.name == "group_episodes" for n in ast.walk(tree))
    assert "eno.group_episodes(" in src
    assert 'rule_field="cell"' in src


def test_the_readout_module_imports_no_streamlit_db_or_network():
    tree = _tree("stock_analyzer/rebuy_after_loss_readout.py")
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mods.add((n.module or "").split(".")[0])
            if n.module == "stock_analyzer":
                mods |= {a.name for a in n.names}
            elif n.module and n.module.startswith("stock_analyzer."):
                mods.add(n.module.split(".")[1])
    assert not mods & {"streamlit", "requests", "yfinance", "db", "providers", "orchestrator"}


def test_wash_sale_note_and_the_readout_are_gate_files():
    import sys
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/rebuy_after_loss_readout.py" in p._GATE_FILES
    assert "stock_analyzer/wash_sale_note.py" in p._GATE_FILES


def _db_calls(tree):
    """[(lineno, attr)] for every `db.<attr>` reference in source order."""
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "db":
            out.append((n.lineno, n.col_offset, n.attr))
    return sorted(out)


def test_the_script_sets_readonly_before_any_db_read_and_has_no_write_path():
    tree = _tree("scripts/rebuy_after_loss_readout.py")
    calls = _db_calls(tree)
    assert calls, "the script must use db"
    assert calls[0][2] == "set_readonly"
    setro = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and n.func.attr == "set_readonly"]
    assert len(setro) == 1 and setro[0].args[0].value is True
    attrs = {a for _, _, a in calls}
    for a in attrs:
        assert not a.startswith(("save", "upsert", "insert", "delete", "update", "write", "add_",
                                 "log_", "record")), a
    # the readout and the script read the journal strictly (None is "couldn't read")
    assert "load_trades_or_none" in attrs


def test_the_script_has_no_llm_and_drops_the_key_before_app_imports():
    src = (_ROOT / "scripts" / "rebuy_after_loss_readout.py").read_text(encoding="utf-8")
    assert 'os.environ.pop("ANTHROPIC_API_KEY", None)' in src
    assert src.index('os.environ.pop("ANTHROPIC_API_KEY"') < src.index("from stock_analyzer")
    assert "anthropic" not in src.lower().replace("anthropic_api_key", "")


def test_the_script_prints_a_verdict_only_for_the_pre_registered_population():
    src = (_ROOT / "scripts" / "rebuy_after_loss_readout.py").read_text(encoding="utf-8")
    assert "rb.population_ok(args.episode_gap, since)" in src
    assert "rb.verdict_for(" in src and "episode_gap=args.episode_gap" in src
    assert 'anchor="close"' in src
    assert "GATE_LEDGER_HORIZON_TRADING_DAYS" in src and "ENTRY_REGIME_GO_LIVE_EARLY_HORIZON" in src


def test_the_script_is_not_the_one_to_edit_constants():
    # the horizons come from constants.py, never numeric literals in the script
    src = (_ROOT / "scripts" / "rebuy_after_loss_readout.py").read_text(encoding="utf-8")
    assert "= 30" not in src and "= 10" not in src


# ── counted reads: the checkpoint is the as-of date ─────────────────────────

def _met_rows():
    return _pass_rows()


def test_no_counted_read_flag_is_informational_even_on_a_checkpoint_date():
    res = rb.go_live(_met_rows(), _met_rows())
    info = "\n".join(rb.verdict_for(res, episode_gap=3, since=None, counted_read=None))
    assert "INFORMATIONAL" in info and "no --counted-read was given" in info
    counted = "\n".join(rb.verdict_for(res, episode_gap=3, since=None,
                                        counted_read=date(2027, 2, 15)))
    assert "INFORMATIONAL" not in counted and "Pass, needs the confirming read" in counted


def test_not_met_off_a_counted_read_still_says_would_close_the_question():
    rows = (_eps("hold", 20, 12, 6, 5.0, 2.0) + _eps("clear", 20, 12, 6, 5.0, 2.0, start=20))
    res = rb.go_live(rows, rows)
    v = "\n".join(rb.verdict_for(res, episode_gap=3, since=None, counted_read=None))
    assert "would close the question" in v and "INFORMATIONAL" in v
    v2 = "\n".join(rb.verdict_for(res, episode_gap=3, since=None, counted_read=date(2027, 3, 31)))
    assert "closes the question" in v2 and "would close" not in v2


def test_verdict_for_other_populations_is_no_verdict():
    res = rb.go_live(_met_rows(), _met_rows())
    for kw in ({"episode_gap": 2, "since": None}, {"episode_gap": 3, "since": date(2026, 9, 1)}):
        assert rb.verdict_for(res, counted_read=date(2027, 2, 15), **kw) == [
            "VERDICT: no verdict (not the pre-registered population)"]


_FIRST = date(2027, 2, 15)


def test_validate_counted_read():
    ok = rb.validate_counted_read
    assert ok(None, date(2027, 2, 16), False) is None
    assert ok(_FIRST, date(2027, 2, 16), False) is None          # late run of the checkpoint
    assert ok(_FIRST, _FIRST, False) is None
    assert "not a pre-set counted read" in ok(date(2027, 2, 16), date(2027, 2, 16), False)
    assert "2027-02-15" in ok(date(2027, 2, 16), date(2027, 2, 16), False)   # the list is named
    assert "in the future" in ok(date(2027, 3, 31), date(2027, 2, 16), False)
    assert "needs --counted-read" in ok(None, date(2027, 2, 16), True)
    assert "not after the first counted read" in ok(_FIRST, date(2027, 2, 16), True)
    assert ok(date(2027, 3, 31), date(2027, 4, 1), True) is None


def test_a_counted_read_run_late_is_evaluated_as_of_the_checkpoint():
    # run on 2027-02-16 with --counted-read 2027-02-15: a buy dated 02-16 is left out, and
    # maturity is judged at 02-15 (the grader is handed the checkpoint, not the run date).
    rows = [
        _row(1, "AAA", "BUY", 10, 100.0, date(2027, 2, 12)),          # Fri
        _row(2, "BBB", "BUY", 10, 50.0, date(2027, 2, 13)),           # Sat: graded from Tue 02-16
        _row(3, "CCC", "BUY", 10, 20.0, date(2027, 2, 16)),           # after the checkpoint
        _row(4, "AAA", "BUY", 10, 100.0, "2027-02-16", hhmm="03:30"),  # 22:30 ET 02-15: in
    ]
    cls = rb.classify_buys(_df(rows), today=date(2027, 2, 15))
    assert {b["ticker"] for b in cls["buys"]} == {"AAA", "BBB"} and len(cls["buys"]) == 3
    assert cls["after_as_of_dropped"] == 1
    seen = []

    def fake(call, horizon, as_of):
        seen.append((call["ticker"], call["rec_date"], call["price_at_surface"], horizon, as_of))
        return "not_matured", None, None

    out = rb.assemble(cls, fake, as_of=date(2027, 2, 15))
    assert {x[4] for x in seen} == {date(2027, 2, 15)}                # judged at the checkpoint
    assert {x[3] for x in seen} == {30, 10}
    bbb = [x for x in seen if x[0] == "BBB"][0]
    assert bbb[1] == date(2027, 2, 16) and bbb[2] == 50.0              # rec_date = the anchor session
    assert all(b["buy_date"] <= date(2027, 2, 15) for b in out["buys"])
    assert out["res"]["hold"]["n"] == 0 and out["res"]["data_sufficient"] is False


def test_assemble_grades_with_the_injected_function_and_applies_since():
    rows = [
        _row(1, "AAA", "BUY", 10, 100.0, date(2027, 1, 4)),
        _row(2, "BBB", "BUY", 10, 50.0, date(2027, 1, 20)),
    ]
    cls = rb.classify_buys(_df(rows), today=date(2027, 2, 15))

    def fake(call, horizon, as_of):
        return "graded", 1.5 if horizon == 30 else 0.5, 7.0

    out = rb.assemble(cls, fake, as_of=date(2027, 2, 15), since=date(2027, 1, 10))
    assert [r["ticker"] for r in out["rows"]] == ["BBB"]
    r = out["rows"][0]
    assert (r["alpha_30"], r["alpha_10"], r["status_30"], r["ret_30"]) == (1.5, 0.5, "graded", 7.0)
    assert out["res"] == rb.go_live(out["rows"], out["rows"])
    # the cell field go_live_check reads is the pre-registered mapping
    assert r["cell"] == "clear"


def test_assemble_without_since_keeps_every_buy_up_to_the_checkpoint():
    rows = [_row(1, "AAA", "BUY", 10, 100.0, date(2027, 1, 4))]
    cls = rb.classify_buys(_df(rows), today=date(2027, 2, 15))
    out = rb.assemble(cls, lambda c, h, a: ("graded", 1.0, 1.0), as_of=date(2027, 2, 15))
    assert len(out["rows"]) == 1


# ── N1-N5 ────────────────────────────────────────────────────────────────────

def test_a_no_time_sell_closing_three_losing_lots_is_one_pair():
    d = date(2026, 6, 2)
    out, cells = _cells([
        _row(1, "AAA", "BUY", 5, 100.0, date(2026, 1, 5)),
        _row(2, "AAA", "BUY", 5, 100.0, date(2026, 1, 6)),
        _row(3, "AAA", "BUY", 5, 100.0, date(2026, 1, 7)),
        _row(4, "AAA", "BUY", 5, 85.0, d, hhmm="14:00"),
        _row(5, "AAA", "SELL", 15, 80.0, d, hhmm="20:00"),      # 16:00 ET anchor: no time
    ])
    assert cells[-1] == (d, "rebuy_after_loss")
    assert out["same_day_pairs"] == 1


def _floors_unmet_at_ten():
    rows = _pass_rows()
    for r in rows:
        if r["cell"] == "hold":
            r["alpha_10"] = None            # criterion 1 (30 sessions) is met, criterion 4's floors are not
    return rows


def test_criterion_1_met_but_criterion_4_floors_unmet_is_an_owner_call():
    rows = _floors_unmet_at_ten()
    res = rb.go_live(rows, rows)
    assert res["criteria"][0]["status"] == "MET" and res["data_sufficient"] is False
    out = "\n".join(rb.check_lines(res) + rb.verdict_for(
        res, episode_gap=3, since=None, counted_read=date(2027, 3, 31)))
    assert ("Criterion 1 is met, so this is the decision read, but criterion 4's 10-session "
            "floors are unmet: owner call before anything closes or passes.") in out
    assert "NOT MET" not in out and "NOT ENOUGH DATA" not in out
    assert "sunset" not in out


def test_criterion_1_met_but_criterion_4_floors_unmet_at_the_sunset_read():
    rows = _floors_unmet_at_ten()
    res = rb.go_live(rows, rows)
    out = "\n".join(rb.verdict_for(res, episode_gap=3, since=None, counted_read=date(2027, 12, 31)))
    assert "owner call before anything closes or passes" in out
    assert "This is the sunset read" in out and "closes at the sunset" in out
    assert "NOT MET" not in out


def test_ticker_whitespace_and_case_do_not_hide_a_loss_lot():
    _, cells = _cells([
        _row(1, " aaa ", "BUY", 10, 100.0, _JAN),
        _row(2, "AAA", "SELL", 10, 80.0, date(2026, 6, 2)),
        _row(3, "Aaa", "BUY", 10, 85.0, date(2026, 6, 3)),
    ])
    assert cells[-1] == (date(2026, 6, 3), "rebuy_after_loss")
    out, _ = _cells([_row(1, " AAA", "BUY", 10, 100.0, _JAN)])
    assert out["buys"][0]["ticker"] == "AAA"


def test_rows_with_an_unparseable_traded_at_are_counted_and_printed():
    rows = [_row(1, "AAA", "BUY", 10, 100.0, _JAN),
            dict(_row(2, "AAA", "SELL", 10, 80.0, _JAN), traded_at="not a date"),
            dict(_row(3, "BBB", "BUY", 10, 50.0, _JAN), traded_at=None)]
    out, _ = _cells(rows)
    assert out["unparseable_dropped"] == 2 and len(out["buys"]) == 1
    assert rb.integrity_lines(out) == [
        "journal rows left out: 2 with an unparseable traded_at, 0 dated after the as-of date"]


# ── the script's own argument checks (no database is reached) ───────────────

def _load_script():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "rebuy_script_under_test", _ROOT / "scripts" / "rebuy_after_loss_readout.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("argv,needle", [
    (["--counted-read", "2027-02-16"], "not a pre-set counted read"),
    (["--counted-read", "2027-03-31"], "in the future"),
    (["--counted-read", "garbage"], "not a YYYY-MM-DD date"),
    (["--confirming-read"], "needs --counted-read"),
    (["--counted-read", "2027-02-15", "--confirming-read"], "not after the first counted read"),
])
def test_the_script_rejects_a_bad_counted_read_before_touching_the_database(
        monkeypatch, capsys, argv, needle):
    import sys
    from stock_analyzer import db, market_time
    mod = _load_script()
    monkeypatch.setattr(market_time, "today_et", lambda: date(2027, 2, 16))
    monkeypatch.setattr(db, "set_readonly",
                        lambda *_a, **_k: pytest.fail("the database was reached"))
    monkeypatch.setattr(sys, "argv", ["rebuy_after_loss_readout.py"] + argv)
    assert mod.main() == 2
    err = capsys.readouterr().err
    assert needle in err

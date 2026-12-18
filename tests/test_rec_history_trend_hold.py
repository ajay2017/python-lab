"""RecHistoryTrendHoldSilent (TrendHeldBuys C5): recommendations_history.trend_hold_notice,
the one line 📜 Recommendations History shows when the S&P 500 trend hold is why a
range has no buy call, and its wiring in app.py."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer.recommendations_history import trend_hold_notice

pytestmark = pytest.mark.fast

START, END = date(2026, 12, 1), date(2026, 12, 17)
UNREAD = ("⚪ The hold ledger couldn't be read, so this page can't say whether "
          "the S&P 500 trend hold kept any names from getting a buy call in "
          "this range.")


def _buy(ticker, day, shares=5, action="BUY"):
    return {"ticker": ticker, "action": action, "shares": shares,
            "traded_at": f"{day}T15:00:00+00:00"}


FLAT_JOURNAL = []        # a readable journal with no trade of the name


def _row(ticker="CPA", gate="G-37g", day="2026-12-10", cf=True, lane="new_pick"):
    return {"ticker": ticker, "gate_id": gate, "lane": lane, "rec_date": day,
            "counterfactual": cf}


def test_unreadable_ledger_says_so_and_never_counts():
    assert trend_hold_notice(None, START, END) == UNREAD
    assert trend_hold_notice("junk", START, END) == UNREAD
    assert trend_hold_notice([{"ticker": "CPA"}], START, END) == UNREAD          # partial rows
    assert trend_hold_notice(pd.DataFrame([_row()]).drop(columns=["lane"]), START, END) == UNREAD


def test_readable_ledger_with_no_hold_in_range_says_nothing():
    assert trend_hold_notice([], START, END) is None
    assert trend_hold_notice(pd.DataFrame(), START, END) is None
    assert trend_hold_notice([_row(day="2026-11-30")], START, END) is None       # before the range
    assert trend_hold_notice([_row(day="2026-12-18")], START, END) is None       # after the range


def test_count_line_exact_text():
    out = trend_hold_notice([_row(), _row(ticker="META", gate="G-37", lane="downgrade")],
                            START, END, FLAT_JOURNAL)
    assert out == ("2 name(s) were held back by the S&P 500 trend hold on at least one day "
                   "in this range (no buy call on those days). See 🛑 The Road Not Taken.")


def test_counts_distinct_names_not_rows():
    rows = [_row(day="2026-12-10"), _row(day="2026-12-11"),
            _row(gate="G-37", lane="downgrade", day="2026-12-11")]
    assert trend_hold_notice(rows, START, END, FLAT_JOURNAL).startswith("1 name(s) were held back")


def test_a_watchlist_row_on_an_already_held_name_is_not_counted():
    # owner ruling 6: the ledger keeps G-37 rows for held names; an add is no would-be NEW buy
    wl = _row(ticker="META", gate="G-37", lane="downgrade", day="2026-12-10")
    held = [_buy("META", "2026-11-02")]
    assert trend_hold_notice([wl], START, END, held) is None
    flat = [_buy("META", "2026-11-02"), _buy("META", "2026-11-20", action="SELL")]
    assert trend_hold_notice([wl], START, END, flat).startswith("1 name(s)")
    # bought the same day: flat at the day's start -> counted
    assert trend_hold_notice([wl], START, END, [_buy("META", "2026-12-10")]).startswith("1 name(s)")


def test_an_unknowable_position_is_not_counted_but_grow_today_rows_still_are():
    wl = _row(ticker="META", gate="G-37", lane="downgrade")
    gt = _row(ticker="CPA", gate="G-37g", lane="new_pick")
    assert trend_hold_notice([wl], START, END) is None                      # no journal
    assert trend_hold_notice([wl], START, END, "junk") is None             # unreadable journal
    assert trend_hold_notice([gt], START, END).startswith("1 name(s)")      # never needs the journal
    assert trend_hold_notice([wl, gt], START, END).startswith("1 name(s)")


def test_an_add_lane_row_counts_only_for_a_name_held_at_the_start_of_its_day():
    add = _row(ticker="CPA", gate="G-37g", lane="add_winner", day="2026-12-10")
    held = [_buy("CPA", "2026-11-02")]
    assert trend_hold_notice([add], START, END, held).startswith("1 name(s)")
    # flat at day start (a same-day buy wrote the row): not counted
    assert trend_hold_notice([add], START, END, FLAT_JOURNAL) is None
    assert trend_hold_notice([add], START, END, [_buy("CPA", "2026-12-10")]) is None
    # unknowable position: not counted
    assert trend_hold_notice([add], START, END) is None
    assert trend_hold_notice([add], START, END, "junk") is None


def test_range_edges_are_inclusive():
    assert trend_hold_notice([_row(day="2026-12-01")], START, END) is not None
    assert trend_hold_notice([_row(day="2026-12-17")], START, END) is not None


def test_only_binding_trend_hold_rows_count():
    assert trend_hold_notice([_row(cf=False)], START, END) is None
    assert trend_hold_notice([_row(cf=None)], START, END) is None
    for gate, lane in (("G-07", "new_pick"), ("G-28", "downgrade"), ("G-29", "downgrade"),
                       ("G-23", "tone"), ("G-30", "new_pick")):
        assert trend_hold_notice([_row(gate=gate, lane=lane)], START, END) is None


def test_frame_and_row_list_agree():
    rows = [_row(), _row(ticker="QQQ", day="2026-12-12")]
    assert trend_hold_notice(pd.DataFrame(rows), START, END) == trend_hold_notice(rows, START, END)
    assert trend_hold_notice(pd.DataFrame(rows), START, END).startswith("2 name(s)")


def test_blank_ticker_and_unreadable_date_rows_are_skipped():
    rows = [_row(ticker=""), _row(day="garbage"), _row(day=None)]
    assert trend_hold_notice(rows, START, END) is None


def test_page_renders_the_notice_above_the_empty_and_unread_stops():
    src = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")
    page = src.split('elif page == "📜 Recommendations History":')[1].split("\nelif page ==")[0]
    notice = page.index("_rh_mod.trend_hold_notice(")
    assert notice < page.index("st.info(_RECS_UNREAD_CAPTION)")
    assert notice < page.index("No recommendations recorded for this range yet.")
    assert notice < page.index("st.tabs([")


def test_page_passes_its_own_trades_frame_and_the_cached_ledger():
    # never the session frame (None would drop every Watchlist row); the page's own
    # _rh_trades_df is loaded (session frame, else db.load_trades) before the notice
    src = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")
    page = src.split('elif page == "📜 Recommendations History":')[1].split("\nelif page ==")[0]
    call = page.split("_rh_mod.trend_hold_notice(")[1].split(")\n")[0]
    assert "_rh_trades_df" in call and "trades_df" not in call.replace("_rh_trades_df", "")
    assert "_gate_ledger_or_none(" in call
    assert page.index("_rh_trades_df = db.load_trades()") < page.index("_rh_mod.trend_hold_notice(")

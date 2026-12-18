"""B3 C2 (SplitBackdatedPostSplitTrade, docs/plans/b3-split-basis.md "Q2") plus the C1
review carry-overs.

A SPLIT row is stamped with the Apply moment, and `db.recalculate_from_trades` replays by
`traded_at` then id, so a BUY / SELL entered after the SPLIT row but dated before it is
replayed first and then overwritten by the split row. Owner Q2: a tick, never a block.
No replay changes here; the warnings are in two places:

  * `split_row_notice.rows_hidden_by_split` / `preview_split_warnings`  (Rebuild preview)
  * `trade_entry_checks.split_row_order_finding`                        (log time)
"""
import datetime as dt
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import split_basis as sb
from stock_analyzer import split_row_notice as srn
from stock_analyzer import trade_confirm as tc
from stock_analyzer import trade_entry_checks as tec

_ROOT = Path(__file__).resolve().parent.parent


def _j(*rows):
    """(id, ticker, action, traded_at ISO)"""
    return pd.DataFrame(rows, columns=["id", "ticker", "action", "traded_at"])


# 2026-12-10 is a Thursday (EST, UTC-5): 10:00 ET = 15:00Z, 16:00 ET = 21:00Z.
S_10AM = "2026-12-10T15:00:00+00:00"
S_5PM = "2026-12-10T22:00:00+00:00"
ANCHOR_4PM = "2026-12-10T16:00:00-05:00"


# ── rows_hidden_by_split ─────────────────────────────────────────────────────

def test_a_hidden_buy_is_listed():
    j = _j((1, "AAA", "BUY", "2026-11-01T15:00:00+00:00"),
           (2, "AAA", "SPLIT", S_5PM),
           (3, "AAA", "BUY", "2026-12-09T21:00:00+00:00"))
    got = srn.rows_hidden_by_split(j)
    assert got == [{"ticker": "AAA", "id": 3, "action": "BUY",
                    "traded_at_et": dt.date(2026, 12, 9),
                    "split_id": 2, "split_at_et": dt.date(2026, 12, 10)}]


def test_a_hidden_sell_is_listed():
    j = _j((1, "AAA", "BUY", "2026-11-01T15:00:00+00:00"),
           (2, "AAA", "SPLIT", S_5PM),
           (3, "AAA", "SELL", "2026-12-09T21:00:00+00:00"))
    got = srn.rows_hidden_by_split(j)
    assert [(r["id"], r["action"]) for r in got] == [(3, "SELL")]


def test_equal_timestamps_are_not_hidden_the_replay_orders_by_id():
    j = _j((1, "AAA", "BUY", "2026-11-01T15:00:00+00:00"),
           (2, "AAA", "SPLIT", S_5PM),
           (3, "AAA", "BUY", S_5PM))
    assert srn.rows_hidden_by_split(j) == []


def test_a_row_with_a_lower_id_than_the_split_is_not_hidden():
    j = _j((1, "AAA", "BUY", "2026-12-09T21:00:00+00:00"),
           (2, "AAA", "SPLIT", S_5PM))
    assert srn.rows_hidden_by_split(j) == []


def test_a_row_dated_after_the_split_is_not_hidden():
    j = _j((1, "AAA", "BUY", "2026-11-01T15:00:00+00:00"),
           (2, "AAA", "SPLIT", S_10AM),
           (3, "AAA", "SELL", S_5PM))
    assert srn.rows_hidden_by_split(j) == []


def test_two_split_rows_list_a_row_once_against_the_latest_that_hides_it():
    j = _j((1, "AAA", "BUY", "2026-06-01T15:00:00+00:00"),
           (2, "AAA", "SPLIT", "2026-09-10T15:00:00+00:00"),
           (3, "AAA", "SPLIT", S_5PM),
           (4, "AAA", "BUY", "2026-08-01T15:00:00+00:00"))   # before both splits
    got = srn.rows_hidden_by_split(j)
    assert len(got) == 1 and got[0]["id"] == 4 and got[0]["split_id"] == 3


def test_a_row_hidden_by_only_the_earlier_split_names_it():
    j = _j((1, "AAA", "BUY", "2026-06-01T15:00:00+00:00"),
           (2, "AAA", "SPLIT", "2026-09-10T15:00:00+00:00"),
           (3, "AAA", "SPLIT", "2026-07-01T15:00:00+00:00"),   # redated earlier, id above
           (4, "AAA", "BUY", "2026-08-01T15:00:00+00:00"))
    got = srn.rows_hidden_by_split(j)
    # id 4 is after id 2 (ts 09-10, hides it) and after id 3 (ts 07-01, does not): only #2 hides it
    assert [(r["id"], r["split_id"]) for r in got] == [(4, 2)]


def test_ordered_by_ticker_then_traded_at_and_other_tickers_are_separate():
    j = _j((1, "BBB", "BUY", "2026-11-01T15:00:00+00:00"),
           (2, "AAA", "BUY", "2026-11-01T15:00:00+00:00"),
           (3, "AAA", "SPLIT", S_5PM),
           (4, "BBB", "SPLIT", S_5PM),
           (5, "BBB", "BUY", "2026-12-08T15:00:00+00:00"),
           (6, "AAA", "BUY", "2026-12-09T15:00:00+00:00"),
           (7, "AAA", "BUY", "2026-12-08T15:00:00+00:00"))
    got = srn.rows_hidden_by_split(j)
    assert [(r["ticker"], r["id"]) for r in got] == [("AAA", 7), ("AAA", 6), ("BBB", 5)]


def test_a_split_row_of_another_ticker_hides_nothing():
    j = _j((1, "AAA", "SPLIT", S_5PM), (2, "BBB", "BUY", "2026-12-09T15:00:00+00:00"))
    assert srn.rows_hidden_by_split(j) == []


def test_ticker_is_stripped_and_upper_cased():
    j = _j((1, " aaa ", "SPLIT", S_5PM), (2, "AAA", "BUY", "2026-12-09T15:00:00+00:00"))
    assert [r["id"] for r in srn.rows_hidden_by_split(j)] == [2]


def test_the_action_is_matched_as_a_substring_like_the_replay():
    j = _j((1, "AAA", "stock split", S_5PM), (2, "AAA", "market buy", "2026-12-09T15:00:00+00:00"))
    assert [r["id"] for r in srn.rows_hidden_by_split(j)] == [2]


def test_unreadable_input_is_none_never_clean():
    assert srn.rows_hidden_by_split(None) is None
    assert srn.rows_hidden_by_split("nope") is None
    assert srn.rows_hidden_by_split(pd.DataFrame({"ticker": ["A"], "action": ["BUY"],
                                                   "traded_at": ["2026-01-01T00:00:00Z"]})) is None
    assert srn.rows_hidden_by_split(pd.DataFrame(
        {"id": [1], "ticker": ["A"], "action": ["BUY"]})) is None


def test_an_empty_readable_frame_is_empty_not_none():
    assert srn.rows_hidden_by_split(pd.DataFrame(columns=["id", "ticker", "action", "traded_at"])) == []


def test_a_row_with_an_unreadable_time_or_id_is_skipped():
    j = _j((1, "AAA", "SPLIT", S_5PM),
           (2, "AAA", "BUY", "not a time"),
           ("x", "AAA", "BUY", "2026-12-09T15:00:00+00:00"),
           (4, "AAA", "BUY", "2026-12-09T15:00:00+00:00"))
    assert [r["id"] for r in srn.rows_hidden_by_split(j)] == [4]
    # M3a (SplitCheckEdgeCases (2)): an unreadable SPLIT time replays LAST (+infinity), so it
    # hides every later-id BUY / SELL of the ticker
    j2 = _j((1, "AAA", "SPLIT", "garbage"), (2, "AAA", "BUY", "2026-12-09T15:00:00+00:00"))
    got2 = srn.rows_hidden_by_split(j2)
    assert [(r["id"], r["split_id"], r["split_at_et"]) for r in got2] == [(2, 1, None)]


def test_et_dates_across_the_utc_boundary_and_dst_end():
    # 2026-11-01 is the DST-end Sunday: 23:30 EST Oct 31 = 03:30Z Nov 1 is still ET Oct 31
    j = _j((1, "AAA", "SPLIT", "2026-11-02T15:00:00+00:00"),
           (2, "AAA", "BUY", "2026-11-01T03:30:00+00:00"))
    got = srn.rows_hidden_by_split(j)
    assert got[0]["traded_at_et"] == dt.date(2026, 10, 31)
    assert got[0]["split_at_et"] == dt.date(2026, 11, 2)


def test_a_saturday_apply_dates_the_split_on_saturday():
    # Sat 2026-12-12 12:00 ET = 17:00Z
    j = _j((1, "AAA", "SPLIT", "2026-12-12T17:00:00+00:00"),
           (2, "AAA", "BUY", "2026-12-11T21:00:00+00:00"))
    got = srn.rows_hidden_by_split(j)
    assert got[0]["split_at_et"] == dt.date(2026, 12, 12)


# ── preview_split_warnings ───────────────────────────────────────────────────

def _hidden_journal(n, ticker="AAA"):
    rows = [(1, ticker, "BUY", "2026-11-01T15:00:00+00:00"), (2, ticker, "SPLIT", S_5PM)]
    for i in range(n):
        rows.append((10 + i, ticker, "BUY" if i % 2 == 0 else "SELL",
                     f"2026-12-0{i + 1}T15:00:00+00:00"))
    return _j(*rows)


def test_a_hidden_row_gets_one_line_per_ticker_even_with_no_share_change():
    w = srn.preview_split_warnings([], _hidden_journal(1))
    assert w == ["AAA: 1 trade(s) entered after the AAA split entry but dated before it "
                 "(#10 BUY Dec 1): a rebuild replays them before the split entry, which then "
                 "replaces AAA's shares and cost, so they would not count."]


def test_the_listed_ids_are_capped_at_three_with_and_n_more():
    w = srn.preview_split_warnings([], _hidden_journal(5))
    assert len(w) == 1
    assert "5 trade(s)" in w[0]
    assert "(#10 BUY Dec 1, #11 SELL Dec 2, #12 BUY Dec 3, and 2 more)" in w[0]
    assert "#13" not in w[0]
    exactly3 = srn.preview_split_warnings([], _hidden_journal(3))[0]
    assert "and" not in exactly3.split("(")[1].split(")")[0]


def test_one_line_per_ticker():
    j = pd.concat([_hidden_journal(1, "AAA"),
                   _hidden_journal(1, "BBB").assign(id=lambda d: d["id"] + 100)],
                  ignore_index=True)
    w = srn.preview_split_warnings([], j)
    assert [x.split(":")[0] for x in w] == ["AAA", "BBB"]


def test_ratio_warnings_are_unchanged_and_come_first_then_the_hidden_lines():
    j = pd.concat([
        _j((50, "NVDA", "BUY", "2026-01-05T15:00:00+00:00")),
        _hidden_journal(1, "AAA"),
    ], ignore_index=True)
    w = srn.preview_split_warnings([{"ticker": "NVDA", "held": 1000, "replay": 100}], j)
    assert len(w) == 2
    assert w[0].startswith("NVDA: applying this would change 1000")
    assert w[1].startswith("AAA: 1 trade(s) entered after the AAA split entry")


def test_a_clean_journal_adds_no_line():
    j = _j((1, "AAA", "BUY", "2026-11-01T15:00:00+00:00"), (2, "AAA", "SPLIT", S_5PM))
    assert srn.preview_split_warnings([], j) == []


def test_a_frame_without_an_id_column_says_it_could_not_check():
    j = pd.DataFrame({"ticker": ["AAA"], "action": ["BUY"], "traded_at": ["2026-11-01T15:00:00+00:00"]})
    assert srn.preview_split_warnings([], j) == ["Couldn't check for trades hidden by a split entry."]


def test_hidden_lines_never_raise_on_junk_input():
    assert srn.preview_split_warnings(None, None) == []
    assert srn.preview_split_warnings([None], "x") == []


# ── split_row_order_finding ──────────────────────────────────────────────────

def _tj(*rows):
    return pd.DataFrame(rows, columns=["id", "ticker", "action", "shares", "price", "traded_at"])


def _split(rid, at, tk="AAA"):
    return (rid, tk, "SPLIT", 40.0, 50.0, at)


def test_constants_and_shape():
    assert tec.KIND_BEFORE_SPLIT_ROW == "BEFORE_SPLIT_ROW"
    j = _tj(_split(1, S_5PM))
    f = tec.split_row_order_finding(j, "AAA", "BUY", "2026-12-09T16:00:00-05:00")
    assert f["kind"] == tec.KIND_BEFORE_SPLIT_ROW
    assert f["severity"] == tec.SEV_TICK and f["group"] == tec.GROUP_TIME
    assert "$" not in f["text"]


def test_a_buy_and_a_sell_dated_before_the_latest_split_row_tick():
    j = _tj(_split(1, S_5PM))          # Thu Dec 10 5:00 PM ET
    for act in ("BUY", "SELL"):
        f = tec.split_row_order_finding(j, "AAA", act, "2026-12-09T14:30:00-05:00")
        assert f is not None and f["severity"] == "tick"
        assert f["text"] == (
            "AAA has a split entry recorded Thu Dec 10 5:00 PM (when Apply Adjustment was "
            f"pressed). This {act} is dated earlier, so a rebuild replays it before the split "
            "entry, and the split entry then replaces AAA's shares and cost: this trade would "
            "not count. Use the real fill date and time from Robinhood; tick only if the split "
            "entry already includes this trade. If the real fill was before the split entry was "
            "recorded, log it with its real time, then fix the split entry (a Rebuild preview "
            "lists this trade). A fill before the split's ex-date carries pre-split shares and "
            "price.")


def test_equal_time_and_later_are_not_findings():
    j = _tj(_split(1, S_5PM))
    assert tec.split_row_order_finding(j, "AAA", "BUY", S_5PM) is None
    assert tec.split_row_order_finding(j, "AAA", "BUY", "2026-12-10T17:00:01-05:00") is None
    assert tec.split_row_order_finding(j, "AAA", "SELL", "2026-12-11T09:45:00-05:00") is None


def test_no_split_row_for_the_ticker_is_none():
    j = _tj((1, "AAA", "BUY", 10.0, 100.0, "2026-11-01T15:00:00+00:00"), _split(2, S_5PM, "BBB"))
    assert tec.split_row_order_finding(j, "AAA", "BUY", "2026-12-01T14:00:00-05:00") is None
    assert tec.split_row_order_finding(_tj(), "AAA", "BUY", "2026-12-01T14:00:00-05:00") is None


def test_the_latest_split_row_is_the_one_compared():
    j = _tj(_split(1, "2026-09-10T15:00:00+00:00"), _split(2, S_5PM))
    f = tec.split_row_order_finding(j, "AAA", "BUY", "2026-12-01T14:00:00-05:00")
    assert f is not None and "Thu Dec 10 5:00 PM" in f["text"]
    # dated after the OLD split but before the newest: still a finding
    # dated after both: none
    assert tec.split_row_order_finding(j, "AAA", "BUY", "2026-12-11T10:00:00-05:00") is None


def test_ticker_is_stripped_and_case_insensitive():
    j = _tj(_split(1, S_5PM, " aaa "))
    assert tec.split_row_order_finding(j, " AAA ", "BUY", "2026-12-01T14:00:00-05:00") is not None
    assert tec.split_row_order_finding(j, "aaa", "BUY", "2026-12-01T14:00:00-05:00") is not None


def test_an_unreadable_journal_is_the_info_unchecked_finding():
    want = tec.split_row_order_unchecked_finding("AAA")
    assert want["kind"] == tec.KIND_BEFORE_SPLIT_ROW
    assert want["severity"] == tec.SEV_INFO and want["group"] == tec.GROUP_TIME
    assert want["text"] == "Couldn't check AAA's split entries (the journal couldn't be read)."
    at = "2026-12-01T14:00:00-05:00"
    assert tec.split_row_order_finding(None, "AAA", "BUY", at) == want
    assert tec.split_row_order_finding("x", "AAA", "BUY", at) == want
    for drop in ("ticker", "action", "traded_at"):
        assert tec.split_row_order_finding(_tj(_split(1, S_5PM)).drop(columns=[drop]),
                                           "AAA", "BUY", at) == want
    assert tec.split_row_order_unchecked_finding(" aaa ") == want


def test_split_rows_with_no_readable_time_cannot_be_compared_so_it_says_so():
    j = _tj(_split(1, "garbage"))
    f = tec.split_row_order_finding(j, "AAA", "BUY", "2026-12-01T14:00:00-05:00")
    assert f == tec.split_row_order_unchecked_finding("AAA")


def test_an_unreadable_new_time_raises_like_its_siblings():
    with pytest.raises(ValueError):
        tec.split_row_order_finding(_tj(_split(1, S_5PM)), "AAA", "BUY", "not a time")
    with pytest.raises(ValueError):
        tec.split_row_order_finding(_tj(_split(1, S_5PM)), "AAA", "BUY", "2026-12-09")


def test_a_16_00_placeholder_trade_against_a_split_applied_at_10_and_at_17():
    # plan time-context case: a past-date BUY logged without a time lands on the 16:00 anchor
    anchor_same_day = "2026-12-10T16:00:00-05:00"
    at_10 = _tj(_split(1, S_10AM))
    at_17 = _tj(_split(1, S_5PM))
    assert tec.split_row_order_finding(at_10, "AAA", "BUY", anchor_same_day) is None
    f = tec.split_row_order_finding(at_17, "AAA", "BUY", anchor_same_day)
    assert f is not None and f["kind"] == tec.KIND_BEFORE_SPLIT_ROW


def test_dst_end_day_compares_instants_not_wall_clocks():
    # DST ends Sun 2026-11-01. A split stamped 01:30 EST (06:30Z) vs a trade at 01:30 EDT
    # (05:30Z): the trade is an hour EARLIER, though both read "1:30 AM".
    j = _tj(_split(1, "2026-11-01T06:30:00+00:00"))
    f = tec.split_row_order_finding(j, "AAA", "BUY", "2026-11-01T01:30:00-04:00")
    assert f is not None
    assert tec.split_row_order_finding(j, "AAA", "BUY", "2026-11-01T01:30:00-05:00") is None


def test_a_saturday_apply_is_shown_as_saturday_and_gates_a_friday_trade():
    j = _tj(_split(1, "2026-12-12T17:00:00+00:00"))        # Sat Dec 12 12:00 PM ET
    f = tec.split_row_order_finding(j, "AAA", "SELL", "2026-12-11T16:00:00-05:00")
    assert f is not None and "Sat Dec 12 12:00 PM" in f["text"]


def test_a_utc_evening_apply_is_dated_in_et():
    # 2026-12-11 01:30Z is Thu Dec 10 8:30 PM EST
    j = _tj(_split(1, "2026-12-11T01:30:00+00:00"))
    f = tec.split_row_order_finding(j, "AAA", "BUY", "2026-12-10T16:00:00-05:00")
    assert f is not None and "Thu Dec 10 8:30 PM" in f["text"]


# ── confirm_gate ─────────────────────────────────────────────────────────────

def test_the_finding_needs_a_tick_and_is_not_hard():
    f = tec.split_row_order_finding(_tj(_split(1, S_5PM)), "AAA", "BUY", "2026-12-09T14:30:00-05:00")
    g = tc.confirm_gate(None, entry_findings=[f])
    assert g["hard"] is False and g["needs_tick"] is True and g["tick_label"]
    warn = [b for b in g["blocks"] if b["level"] == "warning"]
    assert warn and f["text"] in warn[0]["lines"]


def test_the_unchecked_finding_never_needs_a_tick():
    f = tec.split_row_order_unchecked_finding("AAA")
    g = tc.confirm_gate(None, entry_findings=[f])
    assert g["needs_tick"] is False and g["hard"] is False
    assert g["blocks"][-1] == {"level": "info", "title": f["text"], "lines": []}


# ── app wiring (render-only) ─────────────────────────────────────────────────

_APP = (_ROOT / "app.py").read_text(encoding="utf-8")


def test_the_manual_entry_stage_calls_the_finding_with_its_own_try_for_buy_and_sell():
    start = _APP.index("trade_entry_checks.same_day_order_finding(")
    end = _APP.index("_entry_pb = _tj_price_broker_stage(")
    seg = _APP[start:end]
    assert "trade_entry_checks.split_row_order_finding(" in seg
    assert "trade_entry_checks.split_row_order_unchecked_finding(" in seg
    # not gated on the typed fill time, nor on the action
    mine = seg[seg.index("B3 C2 (SplitBackdatedPostSplitTrade)"):]
    assert "_tj_ft" not in mine and "action ==" not in mine
    assert "except Exception:" in mine
    # M3a (SplitCheckEdgeCases (1)): the broker "Log this" staging calls it too (2 sites)
    assert _APP.count("trade_entry_checks.split_row_order_finding(") == 2


def test_the_rebuild_tick_label_covers_both_kinds_of_warning():
    blk = _APP[_APP.index('_rb_split_w = _rb_prev.get("split_warns", [])'):_APP.index("if _rb_apply:")]
    assert "I've checked these split warnings: apply anyway." in blk
    assert "I've checked: these share changes are not a split missing" not in _APP


def test_apply_guard_calls_pass_whether_the_holdings_were_read():
    assert _APP.count("holdings_read_ok=") == 2


# ── C1 carry-over (a): the DST gap in the window check ───────────────────────

TODAY = dt.date(2026, 12, 14)
WINDOW_START = dt.date(2024, 12, 14)


def _splits(*pairs):
    return pd.Series([r for _, r in pairs],
                     index=pd.DatetimeIndex([pd.Timestamp(d) for d, _ in pairs]), dtype=float)


def _basis(start):
    return {"start": start, "journal_ratio": 2.0, "shares": 40.0, "recorded_through": dt.date(2025, 3, 1)}


def test_a_start_one_day_past_the_window_start_now_falls_back():
    y = _splits(("2026-12-11", 2.0))
    assert list(sb.pending(_basis(WINDOW_START + dt.timedelta(days=1)), y,
                           window_start=WINDOW_START)) == [2.0]


def test_a_start_two_days_past_the_window_start_uses_the_ratio_rule():
    y = _splits(("2026-12-11", 2.0))
    assert sb.pending(_basis(WINDOW_START + dt.timedelta(days=2)), y,
                      window_start=WINDOW_START).empty


def test_a_start_on_or_before_the_window_start_still_falls_back():
    y = _splits(("2026-12-11", 2.0))
    assert list(sb.pending(_basis(WINDOW_START), y, window_start=WINDOW_START)) == [2.0]
    assert list(sb.pending(_basis(WINDOW_START - dt.timedelta(days=1)), y,
                           window_start=WINDOW_START)) == [2.0]


# ── C1 carry-over (b): a name no longer held is stale, not unread ────────────

FLAG = {"ticker": "AAA", "orig_shares": 20.0, "orig_avg_cost": 100.0,
        "split_date": dt.date(2026, 11, 11)}


def test_holdings_read_ok_with_no_row_is_stale_not_unread():
    g = sb.apply_guard(FLAG, None, None, None, holdings_read_ok=True)
    assert g["refuse"] == sb.REFUSE_STALE and g["tick"] is None


def test_holdings_not_read_or_unknown_keeps_refuse_unread():
    for kw in ({}, {"holdings_read_ok": None}, {"holdings_read_ok": False}):
        g = sb.apply_guard(FLAG, None, None, None, **kw)
        assert g["refuse"] == sb.REFUSE_UNREAD, kw


def test_holdings_read_ok_does_not_soften_an_unreadable_row():
    bad = {"Ticker": "AAA", "Shares": "x", "Avg Cost ($)": 100.0}
    g = sb.apply_guard(FLAG, bad, None, None, holdings_read_ok=True)
    assert g["refuse"] == sb.REFUSE_UNREAD


def test_journal_unreadable_still_wins_over_holdings_read_ok():
    g = sb.apply_guard(FLAG, None, None, None, journal_unreadable=True, holdings_read_ok=True)
    assert g["refuse"] == sb.REFUSE_JOURNAL


# ── C1 carry-over (c): the module docstring ──────────────────────────────────

def test_split_basis_docstring_no_longer_names_two_floors():
    doc = sb.__doc__
    assert "beyond the two named floors below" not in doc
    assert "_FLAT_EPS" in doc and "constants.py" in doc


# ── the new code adds no threshold of its own ────────────────────────────────

def test_the_new_functions_carry_no_numeric_literal_threshold():
    import ast
    for rel, names in (("stock_analyzer/split_row_notice.py", {"rows_hidden_by_split"}),
                       ("stock_analyzer/trade_entry_checks.py", {"split_row_order_finding"})):
        tree = ast.parse((_ROOT / rel).read_text(encoding="utf-8"))
        for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in names]:
            nums = [n.value for n in ast.walk(fn)
                    if isinstance(n, ast.Constant) and isinstance(n.value, (int, float))
                    and not isinstance(n.value, bool)]
            assert set(nums) <= {0, 1, -1}, (fn.name, nums)

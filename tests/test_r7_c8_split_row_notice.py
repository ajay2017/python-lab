"""R7 C8: pure decisions in split_row_notice (the unsaved SPLIT row notice and the
Rebuild-preview split guard) at their boundaries."""
import datetime as dt

import pandas as pd

from stock_analyzer import split_row_notice as srn
from stock_analyzer.constants import SPLIT_PREVIEW_FACTORS, SPLIT_PREVIEW_RATIO_REL_TOL

SPLIT_DAY = dt.date(2026, 12, 10)


def _entry(ticker="NVDA", split_date=SPLIT_DAY):
    return {"split_date": split_date, "ratio_str": "10:1",
            "record": {"ticker": ticker, "action": "SPLIT", "shares": 100.0, "price": 10.0}}


def _trades(*rows):
    return pd.DataFrame(rows, columns=["id", "ticker", "action", "traded_at"])


# ── still_missing ────────────────────────────────────────────────────────────

def test_none_frame_cant_tell():
    assert srn.still_missing(_entry(), None) is None


def test_non_frame_cant_tell():
    assert srn.still_missing(_entry(), "nope") is None


def test_frame_without_needed_columns_cant_tell():
    assert srn.still_missing(_entry(), pd.DataFrame({"ticker": ["NVDA"]})) is None


def test_empty_readable_frame_is_missing():
    df = pd.DataFrame(columns=["id", "ticker", "action", "traded_at"])
    assert srn.still_missing(_entry(), df) is True


def test_split_row_on_the_split_date_clears():
    # 2026-12-10 15:00 ET = 20:00 UTC, same ET day
    df = _trades((1, "NVDA", "SPLIT", "2026-12-10T20:00:00+00:00"))
    assert srn.still_missing(_entry(), df) is False


def test_split_row_the_day_before_does_not_clear():
    df = _trades((1, "NVDA", "SPLIT", "2026-12-09T20:00:00+00:00"))
    assert srn.still_missing(_entry(), df) is True


def test_apply_after_8pm_et_stored_next_utc_day_clears():
    # Applied 2026-12-10 21:30 ET (EST, UTC-5) = 2026-12-11T02:30 UTC; the ET date is the 10th.
    df = _trades((1, "NVDA", "SPLIT", "2026-12-11T02:30:00+00:00"))
    assert srn.still_missing(_entry(), df) is False


def test_late_utc_evening_row_on_prior_et_day_does_not_clear():
    # 2026-12-10T03:00Z is 22:00 ET on the 9th: before the split date.
    df = _trades((1, "NVDA", "SPLIT", "2026-12-10T03:00:00+00:00"))
    assert srn.still_missing(_entry(), df) is True


def test_other_ticker_split_row_does_not_clear():
    df = _trades((1, "AMD", "SPLIT", "2026-12-10T20:00:00+00:00"))
    assert srn.still_missing(_entry(), df) is True


def test_buy_row_is_not_a_split_row():
    df = _trades((1, "NVDA", "BUY", "2026-12-10T20:00:00+00:00"))
    assert srn.still_missing(_entry(), df) is True


def test_row_after_the_split_date_clears_and_case_insensitive():
    df = _trades((1, "nvda", "split", "2026-12-14T15:00:00+00:00"))
    assert srn.still_missing(_entry(), df) is False


def test_split_date_as_iso_text_and_datetime():
    df = _trades((1, "NVDA", "SPLIT", "2026-12-10T20:00:00+00:00"))
    assert srn.still_missing(_entry(split_date="2026-12-10"), df) is False
    assert srn.still_missing(_entry(split_date=dt.datetime(2026, 12, 10, 9, 30)), df) is False
    assert srn.still_missing(_entry(split_date="2026-12-11"), df) is True


def test_unusable_entry_stays_missing():
    df = _trades((1, "NVDA", "SPLIT", "2026-12-10T20:00:00+00:00"))
    assert srn.still_missing(_entry(split_date="garbage"), df) is True
    assert srn.still_missing({"split_date": SPLIT_DAY}, df) is True
    assert srn.still_missing(None, df) is True


def test_unparseable_traded_at_is_ignored():
    df = _trades((1, "NVDA", "SPLIT", None), (2, "NVDA", "SPLIT", "not a date"))
    assert srn.still_missing(_entry(), df) is True


# ── notice ───────────────────────────────────────────────────────────────────

_MAIN = ("NVDA's split was applied to holdings, but its SPLIT row isn't in the trade "
         "journal. Save it now; until it's saved, don't use 'Rebuild from trades': "
         "replaying the pre-split buys would put the old share count back.")


def test_notice_none_when_row_present():
    assert srn.notice(_entry(), False) is None


def test_notice_text_when_missing():
    n = srn.notice(_entry(), True)
    assert n == {"level": "warning", "text": _MAIN, "button": "Save the SPLIT row now"}


def test_notice_when_unread_keeps_text_and_says_cant_confirm():
    n = srn.notice(_entry(), None)
    assert n["level"] == "warning"
    assert n["text"].startswith(_MAIN)
    assert "can't confirm yet" in n["text"]
    assert n["button"] == "Save the SPLIT row now"


def test_notice_ticker_is_uppercased_and_falls_back():
    assert srn.notice(_entry("nvda"), True)["text"].startswith("NVDA's split")
    assert srn.notice({"record": {}}, True)["text"].startswith("This stock's split")


def test_flashes():
    assert srn.saved_flash("nvda")[0] == "success"
    assert "NVDA" in srn.saved_flash("nvda")[1]
    lvl, txt = srn.retry_failed_flash("NVDA", "boom")
    assert lvl == "error" and "still didn't save" in txt and "boom" in txt
    lvl, txt = srn.apply_flash("NVDA", None)
    assert lvl == "warning" and "was not saved" in txt and "()" not in txt
    assert "(boom)" in srn.apply_flash("NVDA", "boom")[1]


# ── preview_split_warnings ───────────────────────────────────────────────────

def _chg(ticker, held, replay):
    return {"ticker": ticker, "held": held, "replay": replay}


def _journal_buy_only(ticker="NVDA"):
    return _trades((1, ticker, "BUY", "2026-01-05T15:00:00+00:00"))


def test_forward_split_missing_names_the_split_to_undo():
    # held 1000, replay 100: the 10:1 split is missing from the journal
    w = srn.preview_split_warnings([_chg("NVDA", 1000, 100)], _journal_buy_only())
    assert w == ["NVDA: applying this would change 1000 → 100 shares, exactly a 10:1 split. "
                 "If NVDA split since you bought it, its SPLIT row is missing from the "
                 "journal and applying would undo the split."]


def test_two_to_one_forward():
    w = srn.preview_split_warnings([_chg("NVDA", 100, 50)], _journal_buy_only())
    assert len(w) == 1 and "exactly a 2:1 split" in w[0]


def test_reverse_split_missing_reads_one_to_n():
    # replay builds 2x what is held: a 1:2 reverse split is missing
    w = srn.preview_split_warnings([_chg("NVDA", 50, 100)], _journal_buy_only())
    assert len(w) == 1 and "exactly a 1:2 split" in w[0]


def test_three_four_five_ten_twenty_forward_and_reverse():
    j = pd.concat([_journal_buy_only(t) for t in "ABCDEFGHIJ"])
    w = srn.preview_split_warnings([
        _chg("A", 30, 10), _chg("B", 40, 10), _chg("C", 50, 10), _chg("D", 100, 10),
        _chg("E", 200, 10), _chg("F", 10, 30), _chg("G", 10, 40), _chg("H", 10, 50),
        _chg("I", 10, 100), _chg("J", 10, 200)], j)
    labels = [x.split("exactly a ")[1].split(" split")[0] for x in w]
    assert labels == ["3:1", "4:1", "5:1", "10:1", "20:1",
                      "1:3", "1:4", "1:5", "1:10", "1:20"]


def test_three_for_two_and_its_reverse_use_exact_small_integers():
    j = pd.concat([_journal_buy_only("A"), _journal_buy_only("B")])
    w = srn.preview_split_warnings([_chg("A", 150, 100), _chg("B", 100, 150)], j)
    assert "exactly a 3:2 split" in w[0] and "exactly a 2:3 split" in w[1]
    assert "1.5" not in w[0] + w[1]


def test_non_split_ratio_is_quiet():
    assert srn.preview_split_warnings([_chg("NVDA", 50, 80)], _journal_buy_only()) == []
    assert srn.preview_split_warnings([_chg("NVDA", 50, 51)], _journal_buy_only()) == []
    assert srn.preview_split_warnings([_chg("NVDA", 50, 60)], _journal_buy_only()) == []


def test_rounding_tolerance_boundary():
    tol = SPLIT_PREVIEW_RATIO_REL_TOL
    j = _journal_buy_only()
    inside = 100 * 2 * (1 + tol * 0.5)
    outside = 100 * 2 * (1 + tol * 2)
    assert len(srn.preview_split_warnings([_chg("NVDA", inside, 100)], j)) == 1
    assert srn.preview_split_warnings([_chg("NVDA", outside, 100)], j) == []


def test_constants_are_the_ones_the_plan_names():
    assert SPLIT_PREVIEW_RATIO_REL_TOL == 0.005
    assert SPLIT_PREVIEW_FACTORS == (1.5, 2, 3, 4, 5, 10, 20)


def test_split_row_after_last_buy_suppresses():
    j = _trades((1, "NVDA", "BUY", "2026-01-05T15:00:00+00:00"),
                (2, "NVDA", "SPLIT", "2026-06-01T15:00:00+00:00"))
    assert srn.preview_split_warnings([_chg("NVDA", 50, 100)], j) == []


def test_split_row_before_last_buy_still_warns():
    j = _trades((1, "NVDA", "SPLIT", "2026-01-05T15:00:00+00:00"),
                (2, "NVDA", "BUY", "2026-06-01T15:00:00+00:00"))
    assert len(srn.preview_split_warnings([_chg("NVDA", 50, 100)], j)) == 1


def test_other_tickers_split_row_does_not_suppress():
    j = _trades((1, "NVDA", "BUY", "2026-01-05T15:00:00+00:00"),
                (2, "AMD", "SPLIT", "2026-06-01T15:00:00+00:00"))
    assert len(srn.preview_split_warnings([_chg("NVDA", 50, 100)], j)) == 1


def test_same_time_split_orders_by_id():
    ts = "2026-06-01T15:00:00+00:00"
    after = _trades((1, "NVDA", "BUY", ts), (2, "NVDA", "SPLIT", ts))
    before = _trades((1, "NVDA", "SPLIT", ts), (2, "NVDA", "BUY", ts))
    assert srn.preview_split_warnings([_chg("NVDA", 50, 100)], after) == []
    assert len(srn.preview_split_warnings([_chg("NVDA", 50, 100)], before)) == 1


def test_no_buy_rows_is_quiet():
    j = _trades((1, "NVDA", "SELL", "2026-01-05T15:00:00+00:00"))
    assert srn.preview_split_warnings([_chg("NVDA", 50, 100)], j) == []
    empty = pd.DataFrame(columns=["id", "ticker", "action", "traded_at"])
    assert srn.preview_split_warnings([_chg("NVDA", 50, 100)], empty) == []


def test_none_frame_still_warns_on_a_ratio_match():
    assert len(srn.preview_split_warnings([_chg("NVDA", 50, 100)], None)) == 1
    assert srn.preview_split_warnings([_chg("NVDA", 50, 80)], None) == []


def test_unusable_frame_warns():
    assert len(srn.preview_split_warnings(
        [_chg("NVDA", 50, 100)], pd.DataFrame({"x": [1]}))) == 1


def test_malformed_changes_are_skipped():
    j = _journal_buy_only()
    assert srn.preview_split_warnings(None, j) == []
    assert srn.preview_split_warnings([None, {}, _chg("", 1, 2), _chg("NVDA", None, 2),
                                       _chg("NVDA", 0, 2), _chg("NVDA", 5, -10)], j) == []


def test_fractional_shares_format():
    j = _journal_buy_only()
    w = srn.preview_split_warnings([_chg("NVDA", 25.0, 12.5)], j)
    assert "25 → 12.5 shares" in w[0]


# ── actions are matched like db.recalculate_from_trades (substring, upper-cased) ──

def test_still_missing_matches_the_action_as_a_substring():
    df = _trades((1, "NVDA", "stock_split", "2026-12-10T20:00:00+00:00"))
    assert srn.still_missing(_entry(), df) is False


def test_preview_matches_buy_and_split_as_substrings():
    j = _trades((1, "NVDA", "Buy to open", "2026-01-05T15:00:00+00:00"),
                (2, "NVDA", "stock split", "2026-06-01T15:00:00+00:00"))
    assert srn.preview_split_warnings([_chg("NVDA", 100, 50)], j) == []
    j2 = _trades((1, "NVDA", "Buy to open", "2026-01-05T15:00:00+00:00"))
    assert len(srn.preview_split_warnings([_chg("NVDA", 100, 50)], j2)) == 1

"""N1 C2 (ThesisRebuyOldThesis, owner RA-4 option A 2026-12-18): a held name is
reviewed only against a thesis written for its CURRENT holding episode (since the
last full exit). `thesis_episode.episode_thesis` picks it from the journal."""
from datetime import date

import pandas as pd
import pytest

from stock_analyzer import thesis_episode as te

pytestmark = pytest.mark.fast


def _j(rows):
    """rows: (action, shares, traded_at, thesis[, premortem]) for ONE ticker, NVDA."""
    out = []
    for i, r in enumerate(rows, 1):
        action, shares, ts, thesis = r[:4]
        out.append({"id": i, "ticker": "NVDA", "action": action, "shares": shares,
                    "price": 100.0 + i, "traded_at": ts, "user_thesis": thesis,
                    "premortem_commitment": r[4] if len(r) > 4 else None})
    return pd.DataFrame(out)


_NVDA_SHAPE = [
    ("BUY", 10, "2026-11-09T15:00:00+00:00", "old position thesis", "old premortem"),
    ("SELL", 10, "2026-11-12T15:00:00+00:00", None),
    ("BUY", 5, "2026-12-02T15:00:00+00:00", None),
    ("BUY", 5, "2026-12-07T15:00:00+00:00", None),
]


def test_rebuy_after_full_exit_with_no_thesis_is_none_this_episode_with_prior_dates():
    r = te.episode_thesis("NVDA", _j(_NVDA_SHAPE), 10)
    assert r["status"] == "none_this_episode"
    assert r["thesis"] is None and r["premortem"] is None
    assert r["episode_start"] == date(2026, 12, 2)
    assert r["prior"] == {"buy_date": date(2026, 11, 9), "closed_on": date(2026, 11, 12)}
    assert r["latest_buy_date"] == date(2026, 12, 7)
    assert te.no_thesis_note("nvda", r) == (
        "NVDA: no thesis for this holding "
        "(the last one was written for the 11-09 buy, closed 11-12)")
    assert te.prior_short(r["prior"]) == "last thesis: 11-09 buy, closed 11-12"


def test_rebuy_with_its_own_thesis_uses_that_thesis():
    rows = list(_NVDA_SHAPE)
    rows[2] = ("BUY", 5, "2026-12-02T15:00:00+00:00", "new position thesis", "new pm")
    r = te.episode_thesis("NVDA", _j(rows), 10)
    assert r["status"] == "ok"
    assert r["thesis"] == "new position thesis"
    assert r["premortem"] == "new pm"
    assert r["buy_date"] == date(2026, 12, 2)
    assert r["prior"] is None


def test_thesis_on_an_earlier_buy_of_the_same_episode_still_counts():
    rows = [
        ("BUY", 6, "2026-12-01T15:00:00+00:00", "first buy thesis"),
        ("BUY", 4, "2026-12-08T15:00:00+00:00", None),
    ]
    r = te.episode_thesis("NVDA", _j(rows), 10)
    assert r["status"] == "ok" and r["thesis"] == "first buy thesis"
    assert r["buy_date"] == date(2026, 12, 1)
    assert r["latest_buy_date"] == date(2026, 12, 8)   # the add, thesis-less


def test_pyramid_thesis_from_first_buy_but_latest_buy_fields_from_the_add():
    # Red Team Phase 2: the position's age / entry price follow the TRUE latest
    # BUY of the episode, even when that add carries no thesis.
    rows = [
        ("BUY", 6, "2026-12-01T15:00:00+00:00", "first buy thesis", "first pm"),
        ("BUY", 4, "2026-12-08T15:00:00+00:00", None),
    ]
    r = te.episode_thesis("NVDA", _j(rows), 10)
    assert r["thesis"] == "first buy thesis" and r["premortem"] == "first pm"
    assert r["buy_date"] == date(2026, 12, 1) and r["entry_price"] == 101.0
    assert r["latest_buy_date"] == date(2026, 12, 8)
    assert r["latest_buy_price"] == 102.0


def test_thesis_buy_with_unreadable_time_is_unknown_not_silently_skipped():
    for bad in (None, "not a time"):
        rows = [("BUY", 10, bad, "a thesis")]
        r = te.episode_thesis("NVDA", _j(rows), 10)
        assert r["status"] == "unknown" and r["thesis"] is None
    # alongside a readable thesis BUY it still fails closed (it might be newer)
    rows = [("BUY", 5, "2026-12-01T15:00:00+00:00", "ok thesis"),
            ("BUY", 5, "garbage", "unplaceable thesis")]
    assert te.episode_thesis("NVDA", _j(rows), 10)["status"] == "unknown"
    # an unreadable time on a thesis-LESS BUY is not a thesis problem
    rows = [("BUY", 5, "2026-12-01T15:00:00+00:00", "ok thesis"),
            ("BUY", 5, "garbage", None)]
    assert te.episode_thesis("NVDA", _j(rows), 10)["status"] == "ok"


def test_split_inside_the_episode_does_not_end_it():
    rows = [
        ("BUY", 5, "2026-11-01T15:00:00+00:00", "pre-split thesis"),
        ("SPLIT", 50, "2026-11-20T15:00:00+00:00", None),   # 10:1, adjusted TOTAL
    ]
    r = te.episode_thesis("NVDA", _j(rows), 50)
    assert r["status"] == "ok" and r["thesis"] == "pre-split thesis"
    assert r["episode_start"] == date(2026, 11, 1)


def test_unreadable_journal_is_unknown_and_uses_no_thesis():
    r = te.episode_thesis("NVDA", None, 10)
    assert r["status"] == "unknown" and r["thesis"] is None


def test_no_open_position_in_the_journal_is_unknown_not_a_stale_thesis():
    # Journal says fully sold, holdings say 0 shares matches nothing open: the
    # thesis BUY exists but no episode is open -> fail closed.
    rows = _NVDA_SHAPE[:2]
    r = te.episode_thesis("NVDA", _j(rows), 0)
    assert r["status"] == "unknown" and r["thesis"] is None


def test_unreadable_holdings_shares_is_unknown():
    assert te.episode_thesis("NVDA", _j(_NVDA_SHAPE), None)["status"] == "unknown"
    assert te.episode_thesis("NVDA", _j(_NVDA_SHAPE), float("nan"))["status"] == "unknown"


def test_share_mismatch_uses_the_journals_own_episode_start():
    # holdings say 12, the journal nets 10: status "mismatch" in held_stop, but
    # the journal's episode (opened 12-02) still decides which thesis applies.
    r = te.episode_thesis("NVDA", _j(_NVDA_SHAPE), 12)
    assert r["status"] == "none_this_episode"
    assert r["episode_start"] == date(2026, 12, 2)
    assert te.current_episode_start("NVDA", _j(_NVDA_SHAPE), 12)["status"] == "mismatch"
    rows = list(_NVDA_SHAPE)
    rows[3] = ("BUY", 5, "2026-12-07T15:00:00+00:00", "added thesis")
    assert te.episode_thesis("NVDA", _j(rows), 12)["thesis"] == "added thesis"


def test_evening_fill_is_dated_in_et_not_utc():
    # 20:30 EST on 11-09 is 01:30 UTC on 11-10; the BUY's date reads 11-09, and a
    # sell at 21:00 EST 11-12 (02:00 UTC 11-13) closes on 11-12.
    rows = [
        ("BUY", 10, "2026-11-10T01:30:00+00:00", "evening thesis"),
        ("SELL", 10, "2026-11-13T02:00:00+00:00", None),
        ("BUY", 10, "2026-12-02T15:00:00+00:00", None),
    ]
    r = te.episode_thesis("NVDA", _j(rows), 10)
    assert r["status"] == "none_this_episode"
    assert r["prior"] == {"buy_date": date(2026, 11, 9), "closed_on": date(2026, 11, 12)}
    rows[2] = ("BUY", 10, "2026-12-02T15:00:00+00:00", "x")
    assert te.episode_thesis("NVDA", _j(rows), 10)["buy_date"] == date(2026, 12, 2)
    only = _j(rows[:1])
    assert te.episode_thesis("NVDA", only, 10)["buy_date"] == date(2026, 11, 9)


def test_no_thesis_anywhere_is_none_this_episode_with_no_prior():
    rows = [("BUY", 10, "2026-12-01T15:00:00+00:00", None)]
    r = te.episode_thesis("NVDA", _j(rows), 10)
    assert r["status"] == "none_this_episode" and r["prior"] is None
    assert te.no_thesis_note("NVDA", r) == "NVDA: no thesis for this holding"
    # a name with no journal rows at all reads the same, not "unknown"
    assert te.episode_thesis("ZZZ", _j(rows), 10)["status"] == "none_this_episode"


def test_a_partial_sell_does_not_end_the_episode():
    rows = [
        ("BUY", 10, "2026-11-09T15:00:00+00:00", "old thesis"),
        ("SELL", 4, "2026-11-12T15:00:00+00:00", None),    # partial only
        ("BUY", 10, "2026-12-02T15:00:00+00:00", None),
    ]
    # journal nets 16 vs holdings 16: ONE continuous episode from 11-09 -> thesis ok
    r = te.episode_thesis("NVDA", _j(rows), 16)
    assert r["status"] == "ok" and r["buy_date"] == date(2026, 11, 9)


def test_blank_thesis_text_does_not_count():
    rows = [("BUY", 10, "2026-12-01T15:00:00+00:00", "   ")]
    assert te.episode_thesis("NVDA", _j(rows), 10)["prior"] is None
    assert te.episode_thesis("NVDA", _j(rows), 10)["status"] == "none_this_episode"

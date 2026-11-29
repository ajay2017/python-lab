"""Sell-cards Batch 3 (SellSizeJournalShares, BrokerOnlyUnprotected): the Robinhood count
line on a sell card and the Robinhood-only positions, from `broker_sync.decide_drift_banner`'s
filtered verdict (docs/plans/sell-cards-batch3.md).

The line is a dated fact beside the JOURNAL's size, never a size; a verdict that wasn't
checked (None / "unknown" / "no_holdings") is never read as "matches".
"""
import pathlib
import sys

import pandas as pd
import pytest

from stock_analyzer import act_sell_cover
from stock_analyzer import broker_qty_check as bq
from stock_analyzer import broker_sync as bs
from stock_analyzer.constants import BROKER_DRIFT_SHARE_TOL, SNAPTRADE_BALANCE_STALE_HOURS
from stock_analyzer.trade_time import normalize_traded_at

pytestmark = pytest.mark.fast

SYNC = "2026-11-27T16:15:00-05:00"          # Fri 4:15 PM ET
MON_0800 = "2026-11-30T08:00:00-05:00"


def _snap(positions, captured_at=SYNC):
    return {"positions": positions, "captured_at": captured_at, "all_accounts_ok": True}


def _hold(pairs):
    return pd.DataFrame([{"Ticker": t, "Shares": s} for t, s in pairs])


def _verdict(positions, holdings, now=MON_0800, captured_at=SYNC, trades=None):
    ex = bs.drift_excuses(trades, captured_at)
    return bs.decide_drift_banner(
        _snap(positions, captured_at), _hold(holdings), now, SNAPTRADE_BALANCE_STALE_HOURS,
        recent_trade_tickers=ex["certain"], untimed_trade_shares=ex["untimed"])


# ── ticker_map: three states ─────────────────────────────────────────────────

@pytest.mark.parametrize("v", [None, "x", [], 3, {}, {"state": "unknown", "reason": "no_snapshot"},
                               {"state": "unknown", "reason": "check_failed"},
                               {"state": "none", "reason": "no_holdings"},
                               {"state": "none"}, {"state": "mystery"},
                               {"state": "drift", "diff": None}])
def test_unchecked_verdicts_are_none_never_a_match(v):
    assert bq.ticker_map(v) is None


def test_clean_stale_clean_and_awaiting_sync_are_checked_and_empty():
    assert bq.ticker_map(_verdict({"AAA": 5.0}, [("AAA", 5.0)], now="2026-11-27T20:00:00-05:00")) == {}
    stale = _verdict({"AAA": 5.0}, [("AAA", 5.0)])           # Monday: the Friday snapshot is stale
    assert stale["state"] == "stale_clean" and bq.ticker_map(stale) == {}
    trades = pd.DataFrame([{"ticker": "AAA", "action": "BUY", "shares": 2.0, "price": 10.0,
                            "traded_at": "2026-11-27T17:00:00-05:00",
                            "traded_at_time_kind": "fill"}])
    aw = _verdict({"AAA": 5.0}, [("AAA", 7.0)], trades=trades)
    assert aw["state"] == "awaiting_sync" and bq.ticker_map(aw) == {}


def test_drift_builds_one_entry_per_ticker_and_case():
    v = _verdict({"MORE": 10.0, "LESS": 2.0, "GONE": 0.0, "RHONLY": 4.0},
                 [("MORE", 4.0), ("LESS", 6.0), ("GONE", 3.0), ("APPONLY", 8.0)])
    assert v["state"] == "drift"
    m = bq.ticker_map(v)
    assert m["MORE"]["case"] == "rh_more" and m["MORE"]["rh"] == 10.0 and m["MORE"]["book"] == 4.0
    assert m["LESS"]["case"] == "rh_less" and m["LESS"]["rh"] == 2.0 and m["LESS"]["book"] == 6.0
    assert m["GONE"]["case"] == "rh_none" and m["GONE"]["rh"] == 0.0     # broker shows 0
    assert m["APPONLY"]["case"] == "rh_none" and m["APPONLY"]["book"] == 8.0
    assert m["RHONLY"]["case"] == "rh_only" and m["RHONLY"]["rh"] == 4.0 and m["RHONLY"]["book"] == 0.0
    assert all(e["captured_at"] == SYNC for e in m.values())


def test_tolerance_boundary_comes_from_the_filtered_diff():
    # at the tolerance: no line; clearly above: a line (the diff already applies it)
    at = _verdict({"AAA": 1.0 + BROKER_DRIFT_SHARE_TOL}, [("AAA", 1.0)])
    assert bq.ticker_map(at) == {}
    above = _verdict({"AAA": 1.0 + 2 * BROKER_DRIFT_SHARE_TOL}, [("AAA", 1.0)])
    assert bq.ticker_map(above)["AAA"]["case"] == "rh_more"


def test_fractional_share_count_prints_exactly():
    m = bq.ticker_map(_verdict({"AAA": 3.0}, [("AAA", 2.95)]))
    line = bq.card_line(m["AAA"], "AAA", "stop_breach", has_size=True)
    assert "3 shares" in line and "2.95" in line


def test_a_malformed_row_is_skipped_not_fatal():
    v = {"state": "drift", "captured_at": SYNC, "is_stale": False,
         "diff": {"qty_mismatch": [{"ticker": "AAA"}, "junk",
                                   {"ticker": "BBB", "rh_shares": 1.0, "app_shares": 5.0}],
                  "app_only": [{"shares": 3.0}], "rh_only": [None]}}
    assert list(bq.ticker_map(v)) == ["BBB"]


# ── stale / time-context matrix ──────────────────────────────────────────────

def test_stale_boundary_is_strictly_greater_than_stale_hours():
    from datetime import datetime, timedelta, timezone
    cap = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)
    fresh = cap + timedelta(hours=SNAPTRADE_BALANCE_STALE_HOURS)
    one_sec = fresh + timedelta(seconds=1)
    for now, stale in ((fresh, False), (one_sec, True)):
        v = bs.decide_drift_banner(_snap({"AAA": 9.0}, cap.isoformat()), _hold([("AAA", 5.0)]),
                                   now, SNAPTRADE_BALANCE_STALE_HOURS)
        assert bq.ticker_map(v)["AAA"]["stale"] is stale


def test_friday_snapshot_read_monday_is_stale_and_the_line_says_so():
    m = bq.ticker_map(_verdict({"AAA": 9.0}, [("AAA", 5.0)]))
    assert m["AAA"]["stale"] is True
    line = bq.card_line(m["AAA"], "AAA", "stop_breach", has_size=True)
    assert "Fri Nov 27, 4:15 PM ET" in line and "(not re-checked since)" in line


def test_a_fresh_snapshot_has_no_stale_note():
    m = bq.ticker_map(_verdict({"AAA": 9.0}, [("AAA", 5.0)], now="2026-11-27T17:00:00-05:00"))
    assert "(not re-checked since)" not in bq.card_line(m["AAA"], "AAA", "stop_breach", has_size=True)


def test_holiday_monday_read_is_the_same_dated_stale_line():
    # Mon 2026-01-19 (MLK day) 08:00: the Friday 01-16 snapshot is 63 h old, dated, stale
    v = _verdict({"AAA": 9.0}, [("AAA", 5.0)], now="2026-01-19T08:00:00-05:00",
                 captured_at="2026-01-16T16:15:00-05:00")
    line = bq.card_line(bq.ticker_map(v)["AAA"], "AAA", "stop_breach", has_size=True)
    assert "Fri Jan 16, 4:15 PM ET" in line and "(not re-checked since)" in line


def test_snapshot_label_converts_utc_by_zone_on_the_dst_end_day():
    # 2026-11-01 is the DST end: 05:30 UTC is 01:30 EDT, 06:30 UTC is 01:30 EST (not 00:30)
    assert bq.snapshot_label("2026-11-01T05:30:00+00:00") == "Sun Nov 1, 1:30 AM ET"
    assert bq.snapshot_label("2026-11-01T06:30:00+00:00") == "Sun Nov 1, 1:30 AM ET"
    assert bq.snapshot_label("2026-11-01T21:15:00+00:00") == "Sun Nov 1, 4:15 PM ET"
    assert bq.snapshot_label("2026-11-27T21:15:00Z") == "Fri Nov 27, 4:15 PM ET"
    assert bq.snapshot_label("2026-11-27T12:00:00+00:00") == "Fri Nov 27, 7:00 AM ET"
    assert bq.snapshot_label("2026-11-27T17:00:00+00:00") == "Fri Nov 27, 12:00 PM ET"


@pytest.mark.parametrize("bad", [None, "", "garbage", 12])
def test_snapshot_label_unreadable_is_empty_and_the_line_degrades(bad):
    assert bq.snapshot_label(bad) == ""
    e = {"case": "rh_more", "rh": 9.0, "book": 5.0, "captured_at": bad, "stale": False}
    assert "at the last check" in bq.card_line(e, "AAA", "stop_breach", has_size=True)


def test_a_trade_logged_after_the_snapshot_never_makes_a_line():
    trades = pd.DataFrame([{"ticker": "AAA", "action": "BUY", "shares": 4.0, "price": 10.0,
                            "traded_at": "2026-11-27T17:00:00-05:00",
                            "traded_at_time_kind": "fill"}])
    v = _verdict({"AAA": 5.0}, [("AAA", 9.0)], trades=trades, now="2026-11-27T18:00:00-05:00")
    assert bq.ticker_map(v) == {}


def test_untimed_import_excuses_only_on_an_exact_shares_match():
    rows = pd.DataFrame([{"id": 1, "ticker": "AAA", "action": "BUY", "shares": 4.0, "price": 10.0,
                          "traded_at": "2026-11-27T16:00:00-05:00", "notes": None,
                          "broker_txn_id": None, "fill_time_typed": False}])
    trades = normalize_traded_at(rows)
    exact = _verdict({"AAA": 5.0}, [("AAA", 9.0)], trades=trades, now="2026-11-27T18:00:00-05:00")
    assert bq.ticker_map(exact) == {}
    other = _verdict({"AAA": 5.0}, [("AAA", 12.0)], trades=trades, now="2026-11-27T18:00:00-05:00")
    assert bq.ticker_map(other)["AAA"]["case"] == "rh_less"


def test_late_logged_sell_reads_rh_more_until_the_sale_is_in_the_snapshot_and_logged_buy_rh_less():
    # sold after the snapshot but only logged as a later SELL: the journal holds less than
    # the snapshot: rh_more; a late-logged BUY is the mirror: rh_less
    sold = bq.ticker_map(_verdict({"AAA": 10.0}, [("AAA", 6.0)]))
    assert sold["AAA"]["case"] == "rh_more"
    bought = bq.ticker_map(_verdict({"AAA": 6.0}, [("AAA", 10.0)]))
    assert bought["AAA"]["case"] == "rh_less"
    gone = bq.ticker_map(_verdict({"AAA": 0.0}, [("AAA", 6.0)]))
    assert gone["AAA"]["case"] == "rh_none"


# ── card lines ───────────────────────────────────────────────────────────────

def _entry(case, rh, book, stale=False):
    return {"case": case, "rh": rh, "book": book, "captured_at": SYNC, "stale": stale}


def test_full_exit_lines_keep_the_journal_count_and_say_sell_every_share():
    more = bq.card_line(_entry("rh_more", 10.0, 4.0), "AAA", "stop_breach", has_size=True)
    assert "Robinhood showed 10 shares of AAA at Fri Nov 27, 4:15 PM ET" in more
    assert "your journal has 4" in more and "sell every share you hold" in more
    less = bq.card_line(_entry("rh_less", 2.0, 6.0), "AAA", "deterioration_exit", has_size=True)
    assert "fewer than your journal's 6" in less and "log it in 📒 Trade Journal" in less
    none = bq.card_line(_entry("rh_none", 0.0, 6.0), "AAA", "stop_breach", has_size=True)
    assert none.startswith("Robinhood showed no AAA shares at ")
    assert "log the sale in 📒 Trade Journal" in none


def test_partial_lines_say_where_the_size_came_from():
    for kind in ("deterioration_trim", "risk_off_derisk", "sell_signal"):
        t = bq.card_line(_entry("rh_less", 2.0, 6.0), "AAA", kind, has_size=True)
        assert "This size is from your journal's 6 shares; Robinhood showed 2 shares at " in t
        assert "Fix the journal (💰 Account → Broker Sync) and the size follows." in t
    none = bq.card_line(_entry("rh_none", 0.0, 6.0), "AAA", "deterioration_trim", has_size=True)
    assert "Robinhood showed no shares at " in none


def test_an_unsized_card_gets_the_neutral_line():
    t = bq.card_line(_entry("rh_more", 10.0, 4.0), "AAA", "sell_signal", has_size=False)
    assert t.startswith("Robinhood showed 10 shares, your journal 4 (at Fri Nov 27")
    assert "size" not in t


def test_stale_wording_is_added_only_when_stale():
    t = bq.card_line(_entry("rh_more", 10.0, 4.0, stale=True), "AAA", "stop_breach", has_size=True)
    assert "4:15 PM ET (not re-checked since)" in t


@pytest.mark.parametrize("kind", ["critical_news", "risk", "premortem_triggered", "macro", None, ""])
def test_a_kind_that_sells_nothing_gets_no_line(kind):
    assert bq.card_line(_entry("rh_more", 10.0, 4.0), "AAA", kind, has_size=True) is None


def test_rh_only_never_makes_a_card_line_and_bad_input_is_none():
    assert bq.card_line(_entry("rh_only", 4.0, 0.0), "AAA", "stop_breach", has_size=True) is None
    for bad in (None, "x", {}, {"case": "rh_more"}, {"case": "rh_more", "rh": "a", "book": 1}):
        assert bq.card_line(bad, "AAA", "stop_breach", has_size=True) is None
    assert bq.card_line(_entry("rh_more", 1.0, 2.0), "", "stop_breach", has_size=True) is None


def test_the_fmt_masker_leaves_no_count_digits():
    mask = lambda n: "••••••"  # noqa: E731
    for case, rh, book in (("rh_more", 10.0, 4.0), ("rh_less", 2.0, 6.0), ("rh_none", 0.0, 6.0)):
        for kind in ("stop_breach", "deterioration_trim", "sell_signal"):
            for has in (True, False):
                t = bq.card_line(_entry(case, rh, book), "AAA", kind, has_size=has, fmt=mask)
                import re
                # the only digits left are the snapshot's own date / time
                stripped = t.replace("Fri Nov 27, 4:15 PM ET", "")
                assert not re.search(r"\d", stripped), (case, kind, has, t)
    # a masked count never leaks "share" vs "shares"
    one = bq.card_line(_entry("rh_more", 1.0, 0.5), "AAA", "stop_breach", has_size=True, fmt=mask)
    assert "•••••• shares of AAA" in one


def test_a_raising_fmt_falls_back_and_never_raises():
    def boom(n):
        raise RuntimeError("x")
    t = bq.card_line(_entry("rh_more", 10.0, 4.0), "AAA", "stop_breach", has_size=True, fmt=boom)
    assert "10 shares" in t


# ── Robinhood-only positions ─────────────────────────────────────────────────

def test_unprotected_lists_only_rh_only_in_ticker_order():
    m = bq.ticker_map(_verdict({"ZZZ": 3.0, "AAA": 1.5, "MORE": 9.0}, [("MORE", 2.0)]))
    assert [u["ticker"] for u in bq.unprotected(m)] == ["AAA", "ZZZ"]
    lines = bq.unprotected_lines(m)
    assert len(lines) == 2 and lines[0].startswith("⚠️ Not protected: Robinhood showed 1.5 shares of AAA at ")
    assert "that your journal doesn't have" in lines[0]
    assert "no stop, deterioration or risk-off check runs on those shares" in lines[0]
    assert "Log the buy in 📒 Trade Journal." in lines[0]


def test_unprotected_is_empty_for_none_empty_and_masks_the_count():
    assert bq.unprotected(None) == [] and bq.unprotected_lines(None) == []
    assert bq.unprotected({}) == []
    m = {"AAA": _entry("rh_only", 7.0, 0.0)}
    t = bq.unprotected_lines(m, fmt=lambda n: "••••••")[0]
    assert "Robinhood showed •••••• shares of AAA" in t


def test_unprotected_lines_align_with_unprotected_when_a_count_is_unreadable():
    m = {"AAA": {"case": "rh_only", "rh": None, "book": 0.0, "captured_at": SYNC, "stale": False},
         "BBB": _entry("rh_only", 2.0, 0.0)}
    assert [u["ticker"] for u in bq.unprotected(m)] == ["BBB"]
    assert len(bq.unprotected_lines(m)) == 1


# ── the unchecked footer line (U6) ───────────────────────────────────────────

def test_unchecked_line_only_when_not_checked_and_a_share_sized_alert():
    sized = [{"kind": "stop_breach", "ticker": "A", "shares": 3.0}]
    unsized = [{"kind": "deterioration_exit", "ticker": "B", "shares": None}]
    assert "couldn't be checked this morning" in bq.unchecked_line(None, sized)
    assert bq.unchecked_line(None, unsized) is None
    assert bq.unchecked_line(None, []) is None
    assert bq.unchecked_line({}, sized) is None
    assert bq.unchecked_line({"A": _entry("rh_more", 2.0, 1.0)}, sized) is None


# ── has_size / membership ────────────────────────────────────────────────────

def test_item_has_size():
    assert bq.item_has_size({"kind": "stop_breach"}) and bq.item_has_size({"kind": "deterioration_exit"})
    assert not bq.item_has_size({"kind": "sell_signal"})
    assert bq.item_has_size({"kind": "sell_signal", "min_trim": {"trim_shares": 2}})
    assert not bq.item_has_size({"kind": "sell_signal", "min_trim": {"trim_shares": 0}})
    assert bq.item_has_size({"kind": "deterioration_trim", "trim_shares": 3})
    assert bq.item_has_size({"kind": "deterioration_trim", "trim_shares": 0, "min_trim": {"trim_shares": 2}})
    assert not bq.item_has_size({"kind": "deterioration_trim", "trim_shares": 0})
    assert bq.item_has_size({"kind": "risk_off_derisk", "trim_shares": 1})
    assert not bq.item_has_size({"kind": "risk_off_derisk"})
    assert not bq.item_has_size({"kind": "critical_news"}) and not bq.item_has_size(None)


def test_kind_sets_match_act_sell_cover_membership():
    assert bq.FULL_EXIT_KINDS == act_sell_cover._FULL_EXIT_KINDS
    # every kind that item_covers() reads as a sell, but not a full exit, is a partial kind
    partial = set()
    for k in ("deterioration_trim", "risk_off_derisk", "sell_signal", "critical_news", "risk",
              "premortem_triggered"):
        cov = act_sell_cover.item_covers({"kind": k, "ticker": "AAA"})
        if cov and not cov["AAA"]["exit"]:
            partial.add(k)
    assert bq.PARTIAL_KINDS == partial


def test_the_modules_are_gate_files():
    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/broker_qty_check.py" in p._GATE_FILES
    assert "stock_analyzer/sell_card_owner.py" in p._GATE_FILES


# ── fix round: unmasked fmt, unread accounts, the empty-state note ───────────

def test_an_unmasked_formatter_gets_singular_and_plural_by_the_count():
    from stock_analyzer.trim_sizing import fmt_shares
    plain = lambda n: fmt_shares(n)  # noqa: E731  (what Home passes with Hide values off)
    one = bq.card_line(_entry("rh_more", 1.0, 0.5), "AAA", "stop_breach", has_size=True, fmt=plain)
    assert "Robinhood showed 1 share of AAA" in one and "1 shares" not in one
    many = bq.card_line(_entry("rh_more", 2.0, 0.5), "AAA", "stop_breach", has_size=True, fmt=plain)
    assert "Robinhood showed 2 shares of AAA" in many
    unp = bq.unprotected_lines({"AAA": _entry("rh_only", 1.0, 0.0)}, fmt=plain)[0]
    assert "showed 1 share of AAA" in unp
    # a masked count is still always plural
    masked = bq.unprotected_lines({"AAA": _entry("rh_only", 1.0, 0.0)}, fmt=lambda n: "••••••")[0]
    assert "•••••• shares of AAA" in masked


@pytest.mark.parametrize("state", ["stale_clean", "awaiting_sync"])
def test_a_clean_read_with_an_unread_account_is_not_checked(state):
    v = {"state": state, "captured_at": SYNC, "is_stale": False, "diff": {}}
    assert bq.ticker_map({**v, "all_accounts_ok": True}) == {}
    assert bq.ticker_map({**v, "all_accounts_ok": False}) is None
    # a real verdict built by decide_drift_banner with an unread account
    snap = {"positions": {"AAA": 5.0}, "captured_at": SYNC, "all_accounts_ok": False}
    out = bs.decide_drift_banner(snap, _hold([("AAA", 5.0)]), "2026-11-27T17:00:00-05:00",
                                 SNAPTRADE_BALANCE_STALE_HOURS)
    assert out["state"] == "stale_clean" and bq.ticker_map(out) is None


def test_a_drift_verdict_is_still_listed_when_an_account_is_unread():
    snap = {"positions": {"AAA": 9.0}, "captured_at": SYNC, "all_accounts_ok": False}
    out = bs.decide_drift_banner(snap, _hold([("AAA", 5.0)]), "2026-11-27T17:00:00-05:00",
                                 SNAPTRADE_BALANCE_STALE_HOURS)
    assert bq.ticker_map(out)["AAA"]["case"] == "rh_more"


def test_no_trade_note_counts_robinhood_only_positions_and_is_quiet_otherwise():
    one = {"AAA": _entry("rh_only", 3.0, 0.0)}
    two = {**one, "BBB": _entry("rh_only", 1.0, 0.0), "CCC": _entry("rh_more", 5.0, 2.0)}
    assert bq.no_trade_note(one) == "No trade calls today, but 1 Robinhood position isn't protected (see above)."
    assert bq.no_trade_note(two) == "No trade calls today, but 2 Robinhood positions aren't protected (see above)."
    for quiet in (None, {}, {"CCC": _entry("rh_more", 5.0, 2.0)}, "x"):
        assert bq.no_trade_note(quiet) is None
    assert "$" not in bq.no_trade_note(one) and "**" not in bq.no_trade_note(one)


def test_no_trade_header_is_amber_wording_for_robinhood_only_positions_and_quiet_otherwise():
    one = {"AAA": _entry("rh_only", 3.0, 0.0)}
    two = {**one, "BBB": _entry("rh_only", 1.0, 0.0), "CCC": _entry("rh_more", 5.0, 2.0)}
    assert bq.no_trade_header(one) == "⚠️ Act Today — Robinhood position not protected"
    assert bq.no_trade_header(two) == "⚠️ Act Today — Robinhood positions not protected"
    for quiet in (None, {}, {"CCC": _entry("rh_more", 5.0, 2.0)}, "x"):
        assert bq.no_trade_header(quiet) is None
    # one condition for the header and the box note
    for tm in (one, two, None, {}, {"CCC": _entry("rh_more", 5.0, 2.0)}):
        assert (bq.no_trade_header(tm) is None) == (bq.no_trade_note(tm) is None)

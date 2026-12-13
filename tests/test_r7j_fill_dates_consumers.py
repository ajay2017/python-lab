"""R7J C1b: every consumer of a Robinhood fill's date goes through
`fill_session.fill_dates` (docs/plans/r7j-overnight-fill.md sections 3 to 5).

The matcher (`journal_broker_match`), Pending Imports (`pending_import_verdict`),
the log-time check (`trade_entry_checks`), the Account list's Log prefill
(`journal_match_view`) and the cron's Tier-2 auto-link (`broker_sync.
classify_transactions`) must agree about which day a fill belongs to.

Golden rows (the owner's 2026-12-13 orders probe): the four same-evening fills,
AAPL SELL 4 @ 345 (placed 12-03 22:14 ET, executed 12-04 00:06 ET), ANT (IPO order,
no fill time). The `classify_transactions` golden is the output of the pre-R7J
function on the same input (captured from `git show HEAD:` before the change).
"""
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from stock_analyzer import broker_sync as bs
from stock_analyzer import fill_session as fs
from stock_analyzer import journal_broker_match as jbm
from stock_analyzer import journal_match_view as jmv
from stock_analyzer import pending_import_verdict as pv
from stock_analyzer import trade_entry_checks as tec
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast

_COLS = ["id", "ticker", "action", "shares", "price", "traded_at", "broker_txn_id", "notes"]


def et(y, mo, d, h=0, mi=0, s=0):
    return ET.localize(datetime(y, mo, d, h, mi, s))


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def utc(dt):
    return dt.astimezone(timezone.utc)


NOW = et(2026, 12, 8, 12)
SYNC = et(2026, 12, 8, 9)
AAPL_P, AAPL_E = et(2026, 12, 3, 22, 14), et(2026, 12, 4, 0, 6)


def jrow(id_, tk, act, sh, px, at, txn=None):
    return {"id": id_, "ticker": tk, "action": act, "shares": sh, "price": px,
            "traded_at": at if isinstance(at, str) else at.isoformat(),
            "broker_txn_id": txn, "notes": None}


def frame(*rows):
    return pd.DataFrame(list(rows), columns=_COLS)


def prow(pid, txn, tk, act, sh, px, placed, executed=None, status="pending"):
    """A pending / fills-read record: placement time `placed` (ET), optional fill time."""
    row = {"id": pid, "snaptrade_txn_id": txn, "ticker": tk, "action": act, "shares": sh,
           "price": round(px, 2), "trade_date": placed.astimezone(ET).date().isoformat(),
           "raw_json": {"price": px, "trade_date": iso(placed)}, "status": status}
    if executed is not None:
        row["executed_at"] = iso(executed)
    return row


def run(journal_rows, fills, synced=SYNC, now=NOW):
    return jbm.match_journal_to_broker(frame(*journal_rows), fills, synced, now)


def kinds(findings):
    return [f["kind"] for f in findings]


def aapl(executed=AAPL_E, txn="A1", status="pending"):
    return prow(1, txn, "AAPL", "SELL", 4, 345.0, AAPL_P, executed, status)


SAME_EVENING = [
    ("SPCX", "BUY", 5, et(2026, 10, 20, 16, 8)),
    ("GOOGL", "BUY", 1, et(2026, 10, 28, 16, 6)),
    ("OKTA", "BUY", 2, et(2026, 10, 28, 16, 9)),
    ("DASH", "BUY", 5, et(2026, 10, 29, 16, 6)),
]


# ── matcher: the four same-evening fills and AAPL ───────────────────────────

@pytest.mark.parametrize("tk,act,sh,placed", SAME_EVENING)
def test_same_evening_fills_link_on_their_placement_date_and_the_key_is_unchanged(tk, act, sh, placed):
    now = placed + timedelta(days=3)
    f = [prow(1, "T1", tk, act, sh, 100.0, placed, executed=placed)]
    res = run([jrow(1, tk, act, sh, 100.0, placed)], f, synced=now, now=now)
    assert kinds(res) == ["LINK"] and res[0]["fill_dates"] == [placed.date()]
    # a journal row a session later is a counted REDATE_FILLED (the fill time is known)
    later = fs.next_session(placed.date())
    res = run([jrow(1, tk, act, sh, 100.0, et(later.year, later.month, later.day, 10))], f,
              synced=now, now=now)
    assert kinds(res) == ["REDATE_FILLED"] and res[0]["fill_dates"] == [placed.date()]
    # Tier-2: the key is the placement date, as it always was
    trades = frame(jrow(1, tk, act, sh, 100.0, placed))
    txn = {"id": "T1", "type": act, "symbol": {"symbol": tk}, "units": sh, "price": 100.0,
           "trade_date": iso(placed)}
    out = bs.classify_transactions([txn], trades, executed_by_txn={"T1": utc(placed)})
    assert out["backfill_broker_txn_id"] == [{"trade_id": 1, "broker_txn_id": "T1"}]
    assert out["new_pending"] == []


def test_aapl_known_fill_links_a_12_04_row_and_forwards_a_12_03_row():
    f = [aapl()]
    res = run([jrow(523, "AAPL", "SELL", 4, 345.0, AAPL_E)], f)                 # journal #523, 12-04 00:06 ET
    assert kinds(res) == ["LINK"] and res[0]["fill_dates"] == [date(2026, 12, 4)]
    assert res[0]["placed_dates"] == [date(2026, 12, 3)]
    res = run([jrow(523, "AAPL", "SELL", 4, 345.0, et(2026, 12, 3, 10))], f)
    assert kinds(res) == ["FORWARD"]
    assert "Robinhood's fill time for this order is Fri Dec 4, 12:06 AM ET" in res[0]["text"]
    assert "so it can't have filled on Thu Dec 3" in res[0]["text"] and "dated" not in res[0]["text"]


@pytest.mark.parametrize("act", ["BUY", "SELL"])
def test_late_logged_both_ways_known_fill_time(act):
    f = [prow(1, "T1", "X", act, 5, 100.0, et(2026, 12, 3, 22, 14), et(2026, 12, 4, 0, 6))]
    r = run([jrow(1, "X", act, 5, 100.0, et(2026, 12, 7, 10))], f)[0]            # one session AFTER the fill
    assert r["kind"] == "REDATE_FILLED" and r["severity"] == "differs"
    assert r["one_click_eligible"] is True and r["correction_shape"] == "redate"
    assert r["requires_fill_date_check"] is True and r["rank"] == 81
    assert "Robinhood's fill time is Fri Dec 4, 12:06 AM ET, but your journal (#1) has it on Mon Dec 7" in r["text"]
    assert "if it filled on" not in r["text"]                                    # never 'filled on' a guess
    assert "$" not in r["text"] and "**" not in r["text"]
    assert run([jrow(1, "X", act, 5, 100.0, et(2026, 12, 3, 10))], f)[0]["kind"] == "FORWARD"     # BEFORE


def test_redate_filled_is_counted_on_home_and_the_fallback_redate_is_not():
    known = [prow(1, "T1", "X", "BUY", 5, 100.0, et(2026, 12, 3, 10), et(2026, 12, 3, 10, 1))]
    fallback = [prow(1, "T1", "X", "BUY", 5, 100.0, et(2026, 12, 3, 10))]
    j = [jrow(1, "X", "BUY", 5, 100.0, et(2026, 12, 4, 10))]
    fk, ff = run(j, known), run(j, fallback)
    assert kinds(fk) == ["REDATE_FILLED"] and kinds(ff) == ["REDATE"]
    hk = jmv.home_line(fk, None, SYNC, SYNC, True)
    assert hk["counted"] == 1 and hk["tier"] == "caption" and "1 date" in hk["text"]
    assert jmv.diff_bucket(fk[0]) == "date"
    hf = jmv.home_line(ff, None, SYNC, SYNC, True)
    assert hf is None or hf["counted"] == 0
    # both land in an Account group: REDATE_FILLED under Differs, REDATE under dates
    acc = jmv.account_list(fk + ff, SYNC, NOW, False, [])
    assert {g["key"]: [i["kind"] for i in g["items"]] for g in acc["groups"]} == {
        "differs": ["REDATE_FILLED"], "dates": ["REDATE"]}


def test_split_filled_when_one_fill_time_is_known():
    j = [jrow(1, "X", "BUY", 5, 100.0, et(2026, 12, 7, 10))]
    f = [prow(1, "T1", "X", "BUY", 2, 100.0, et(2026, 12, 3, 10), et(2026, 12, 3, 10, 1)),
         prow(2, "T2", "X", "BUY", 3, 100.0, et(2026, 12, 4, 10))]
    res = run(j, f)
    assert kinds(res) == ["SPLIT_FILLED"] and res[0]["rank"] == 91
    assert "Robinhood's fill time Thu Dec 3, 10:01 AM ET" in res[0]["text"]
    assert "order placed Fri Dec 4" in res[0]["text"]
    assert kinds(run(j, [dict(x, executed_at=None) for x in f])) == ["SPLIT"]
    assert "SPLIT_FILLED" in {k for k in jmv.HOME_COUNTED_KINDS}


# ── matcher: fallback ───────────────────────────────────────────────────────

def test_aapl_without_a_fill_time_has_one_choice_and_accepts_12_03_and_12_04():
    f = [aapl(executed=None)]
    assert fs.fill_dates_for_row(f[0])["choices"] == (date(2026, 12, 4),)
    for d, h in ((3, 10), (4, 0)):
        res = run([jrow(1, "AAPL", "SELL", 4, 345.0, et(2026, 12, d, h, 6))], f)
        assert kinds(res) == ["LINK"], d
    r = run([jrow(1, "AAPL", "SELL", 4, 345.0, et(2026, 12, 7, 10))], f)[0]
    assert r["kind"] == "REDATE" and "is dated Thu Dec 3, placed 10:14 PM ET" in r["text"]
    assert "(placed Thu Dec 3, so its fill counts as Fri Dec 4 or later)" in r["text"]   # evening placement


def test_ant_fallback_links_on_either_choice_and_keeps_the_placement_date_key():
    placed = et(2026, 11, 18, 18, 33)
    now = et(2026, 11, 24, 12)
    f = [prow(1, "ANT1", "ANT", "BUY", 1, 83.0, placed)]
    assert fs.fill_dates_for_row(f[0])["choices"] == (date(2026, 11, 18), date(2026, 11, 19))
    for d in (18, 19):
        assert kinds(run([jrow(1, "ANT", "BUY", 1, 83.0, et(2026, 11, d, 11))], f, synced=now, now=now)) == ["LINK"]
    assert kinds(run([jrow(1, "ANT", "BUY", 1, 83.0, et(2026, 11, 20, 11))], f, synced=now, now=now)) == ["REDATE"]
    # Tier-2: an empty join (the synthetic ANT with time_executed is rejected by the join) keys on 11-18
    txn = {"id": "ANT1", "type": "BUY", "symbol": {"symbol": "ANT"}, "units": 1, "price": 83.0,
           "trade_date": iso(placed)}
    on_18 = frame(jrow(1, "ANT", "BUY", 1, 83.0, et(2026, 11, 18, 11)))
    on_19 = frame(jrow(1, "ANT", "BUY", 1, 83.0, et(2026, 11, 19, 11)))
    out = bs.classify_transactions([txn], on_18, executed_by_txn={})
    assert out["backfill_broker_txn_id"] == [{"trade_id": 1, "broker_txn_id": "ANT1"}]
    out = bs.classify_transactions([txn], on_19, executed_by_txn={})              # a secondary choice never keys
    assert out["backfill_broker_txn_id"] == [] and len(out["new_pending"]) == 1
    assert out["new_pending"][0]["trade_date"] == "2026-11-18" and out["new_pending"][0]["executed_at"] is None


def test_second_link_pass_never_steals_a_fill_another_row_owns_by_primary_date():
    # Two identical after-close fills: A placed Tue 16:30 (accepts Tue and Wed), B placed Wed 10:00.
    a = prow(1, "A", "X", "BUY", 5, 100.0, et(2026, 12, 1, 16, 30))
    b = prow(2, "B", "X", "BUY", 5, 100.0, et(2026, 12, 2, 10))
    j = [jrow(1, "X", "BUY", 5, 100.0, et(2026, 12, 2, 11))]                      # a Wednesday row
    res = run(j, [a, b])
    link = [r for r in res if r["kind"] == "LINK"]
    assert len(link) == 1 and link[0]["txn_ids"] == ["B"]                         # B is Wednesday's by primary date
    assert [r["txn_ids"] for r in res if r["kind"] == "UNLOGGED"] == [["A"]]
    # with only A, the Wednesday row links to it through its accepted choices
    assert kinds(run(j, [a])) == ["LINK"]
    # two candidates that merely accept Wednesday: not unique, so no second-pass LINK
    a2 = prow(3, "A2", "X", "BUY", 5, 100.0, et(2026, 12, 1, 16, 45))
    res = run(j, [a, a2])
    assert "LINK" not in kinds(res)


# ── matcher: LINKED_DIFFERS ─────────────────────────────────────────────────

def test_linked_row_on_the_placement_date_differs_when_the_fill_time_is_known():
    f = [aapl(status="logged")]
    res = run([jrow(523, "AAPL", "SELL", 4, 345.0, et(2026, 12, 3, 10), txn="A1")], f)
    assert kinds(res) == ["LINKED_DIFFERS"] and res[0]["differs_on"] == ["date"]
    assert ("date Thu Dec 3 in the journal, Robinhood's fill time is Fri Dec 4, 12:06 AM ET"
            in res[0]["text"])
    assert run([jrow(523, "AAPL", "SELL", 4, 345.0, AAPL_E, txn="A1")], f) == []
    # without the fill time the placement date counts, as does the next session
    fb = [aapl(executed=None, status="logged")]
    assert run([jrow(523, "AAPL", "SELL", 4, 345.0, et(2026, 12, 3, 10), txn="A1")], fb) == []
    assert run([jrow(523, "AAPL", "SELL", 4, 345.0, AAPL_E, txn="A1")], fb) == []
    res = run([jrow(523, "AAPL", "SELL", 4, 345.0, et(2026, 12, 7, 10), txn="A1")], fb)
    assert kinds(res) == ["LINKED_DIFFERS"] and "date Mon Dec 7 in the journal, Fri Dec 4 in Robinhood" in res[0]["text"]


def test_linked_row_on_the_calendar_date_of_a_21_00_fill_is_no_difference():
    placed, ex = et(2026, 12, 3, 20, 55), et(2026, 12, 3, 21, 0)                  # counts as Fri 12-04
    f = [prow(1, "T1", "X", "BUY", 5, 100.0, placed, ex, status="logged")]
    assert run([jrow(1, "X", "BUY", 5, 100.0, et(2026, 12, 3, 21, 0), txn="T1")], f) == []
    assert run([jrow(1, "X", "BUY", 5, 100.0, et(2026, 12, 4, 10), txn="T1")], f) == []
    assert kinds(run([jrow(1, "X", "BUY", 5, 100.0, et(2026, 12, 2, 10), txn="T1")], f)) == ["LINKED_DIFFERS"]
    # an unlinked Thursday row: LINK on the accepted calendar date (the fill is Friday's by primary)
    f = [prow(1, "T1", "X", "BUY", 5, 100.0, placed, ex)]
    res = run([jrow(1, "X", "BUY", 5, 100.0, et(2026, 12, 3, 21, 0))], f)
    assert kinds(res) == ["LINK"] and res[0]["fill_dates"] == [date(2026, 12, 4)]
    # the Fri fill text shows the real ET time and the session it counts as
    r = run([jrow(1, "X", "BUY", 5, 100.0, et(2026, 12, 7, 10))], f)[0]
    assert "Thu Dec 3, 9:00 PM ET (counted as Fri Dec 4)" in r["text"]


def test_merged_fills_text_uses_fill_times_when_known():
    j = [jrow(1, "X", "BUY", 5, 100.0, et(2026, 12, 7, 10))]
    f = [prow(1, "T1", "X", "BUY", 3, 100.0, et(2026, 12, 3, 10), et(2026, 12, 3, 10, 1)),
         prow(2, "T2", "X", "BUY", 2, 90.0, et(2026, 12, 4, 10), et(2026, 12, 4, 10, 1))]
    r = run(j, f)[0]
    assert r["kind"] == "MERGED_FILLS" and "dated Thu Dec 3, Fri Dec 4" in r["text"]
    assert "The dates are Robinhood's fill times" in r["text"] and "Robinhood dates each fill" not in r["text"]
    assert "Robinhood dates each fill by when its order was placed" in run(
        j, [dict(x, executed_at=None) for x in f])[0]["text"]


# ── cross-consistency with the log-time check (pending_fill_findings) ───────

def _c2b(rows, entry):
    return tec.pending_fill_findings(entry, tec.unlinked_fills(rows, frame()))


def _entry(tk, act, sh, px, d):
    return {"ticker": tk, "action": act, "shares": sh, "price": px, "trade_date": d}


def test_c2b_and_the_matcher_agree_on_a_known_fill_time():
    f = [aapl()]
    # entry 12-04 -> MATCH_SAME_DAY <-> LINK
    c = _c2b(f, _entry("AAPL", "SELL", 4, 345.0, date(2026, 12, 4)))
    assert [x["kind"] for x in c] == ["MATCH_SAME_DAY"] and c[0]["txn_ids"] == ["A1"]
    assert "Robinhood's fill time for this order is Fri Dec 4, 12:06 AM ET" in c[0]["text"]
    assert kinds(run([jrow(1, "AAPL", "SELL", 4, 345.0, AAPL_E)], f)) == ["LINK"]
    # entry 12-03 -> OTHER_DATE <-> FORWARD (the placement date no longer matches)
    c = _c2b(f, _entry("AAPL", "SELL", 4, 345.0, date(2026, 12, 3)))
    assert [x["kind"] for x in c] == ["OTHER_DATE"] and c[0]["fill_date"] == date(2026, 12, 4)
    assert ("Robinhood's fill time for this order (SELL 4 AAPL at 345.00) is Fri Dec 4, 12:06 AM ET, "
            "not Thu Dec 3") in c[0]["text"]
    assert kinds(run([jrow(1, "AAPL", "SELL", 4, 345.0, et(2026, 12, 3, 10))], f)) == ["FORWARD"]
    # entry 12-07 -> OTHER_DATE <-> REDATE_FILLED
    c = _c2b(f, _entry("AAPL", "SELL", 4, 345.0, date(2026, 12, 7)))
    assert [x["kind"] for x in c] == ["OTHER_DATE"]
    assert kinds(run([jrow(1, "AAPL", "SELL", 4, 345.0, et(2026, 12, 7, 10))], f)) == ["REDATE_FILLED"]


def test_c2b_and_the_matcher_agree_on_a_21_00_fill_and_on_the_fallback():
    placed, ex = et(2026, 12, 3, 20, 55), et(2026, 12, 3, 21, 0)
    f = [prow(1, "T1", "X", "BUY", 5, 100.0, placed, ex)]
    for d in (date(2026, 12, 3), date(2026, 12, 4)):                              # its calendar day and its session
        c = _c2b(f, _entry("X", "BUY", 5, 100.0, d))
        assert [x["kind"] for x in c] == ["MATCH_SAME_DAY"], d
        assert kinds(run([jrow(1, "X", "BUY", 5, 100.0, et(d.year, d.month, d.day, 11))], f)) == ["LINK"], d
    assert [x["kind"] for x in _c2b(f, _entry("X", "BUY", 5, 100.0, date(2026, 12, 2)))] == ["OTHER_DATE"]
    # the fallback: AAPL accepts 12-03 and 12-04 alike on both sides
    fb = [aapl(executed=None)]
    for d in (date(2026, 12, 3), date(2026, 12, 4)):
        assert [x["kind"] for x in _c2b(fb, _entry("AAPL", "SELL", 4, 345.0, d))] == ["MATCH_SAME_DAY"], d
        assert kinds(run([jrow(1, "AAPL", "SELL", 4, 345.0, et(d.year, d.month, d.day, 11))], fb)) == ["LINK"], d
    c = _c2b(fb, _entry("AAPL", "SELL", 4, 345.0, date(2026, 12, 7)))
    assert [x["kind"] for x in c] == ["OTHER_DATE"] and "is dated Thu Dec 3, not Mon Dec 7" in c[0]["text"]
    assert kinds(run([jrow(1, "AAPL", "SELL", 4, 345.0, et(2026, 12, 7, 11))], fb)) == ["REDATE"]


def test_c2b_second_pass_is_unique_only_like_the_matchers():
    a = prow(1, "A", "X", "BUY", 5, 100.0, et(2026, 12, 1, 16, 30))               # accepts Tue and Wed
    a2 = prow(2, "A2", "X", "BUY", 5, 100.0, et(2026, 12, 1, 16, 45))
    e = _entry("X", "BUY", 5, 100.0, date(2026, 12, 2))
    assert [x["kind"] for x in _c2b([a], e)] == ["MATCH_SAME_DAY"]
    got = _c2b([a, a2], e)
    assert "MATCH_SAME_DAY" not in [x["kind"] for x in got]
    # a primary-date match always comes first
    b = prow(3, "B", "X", "BUY", 5, 100.0, et(2026, 12, 2, 10))
    got = _c2b([a, a2, b], e)
    assert [x["kind"] for x in got] == ["MATCH_SAME_DAY"] and got[0]["txn_ids"] == ["B"]


def test_only_match_same_day_uses_accepted():
    # a known 21:00 Thursday fill counts as Friday: PRICE_DIFFERS / SHARES_SHORT / has_same_day_fill stay on Friday
    placed, ex = et(2026, 12, 3, 20, 55), et(2026, 12, 3, 21, 0)
    fills = tec.unlinked_fills([prow(1, "T1", "X", "BUY", 5, 100.0, placed, ex)], frame())
    thu, fri = date(2026, 12, 3), date(2026, 12, 4)
    assert fills[0]["trade_date"] == fri and fills[0]["accepted"] == frozenset({thu, fri})
    assert fills[0]["basis"] == "executed" and fills[0]["executed_at"] == utc(ex)
    # Thursday: the fill ACCEPTS it, but a different price is no MATCH_SAME_DAY and PRICE_DIFFERS reads the primary date
    assert tec.pending_fill_findings(_entry("X", "BUY", 5, 101.0, thu), fills) == []
    assert [x["kind"] for x in tec.pending_fill_findings(_entry("X", "BUY", 5, 100.0, date(2026, 12, 2)), fills)] == ["OTHER_DATE"]
    assert [x["kind"] for x in tec.pending_fill_findings(_entry("X", "BUY", 5, 101.0, fri), fills)] == ["PRICE_DIFFERS"]
    assert tec.has_same_day_fill(_entry("X", "BUY", 5, 100.0, fri), fills) is True
    assert tec.has_same_day_fill(_entry("X", "BUY", 5, 100.0, thu), fills) is False
    short = tec.unlinked_fills([prow(1, "T1", "X", "BUY", 8, 100.0, placed, ex)], frame())
    assert [x["kind"] for x in tec.pending_fill_findings(_entry("X", "BUY", 5, 100.0, thu), short)] == []
    assert [x["kind"] for x in tec.pending_fill_findings(_entry("X", "BUY", 5, 100.0, fri), short)] == ["SHARES_SHORT"]


def test_unlinked_fills_trade_date_is_the_primary_date():
    row = prow(1, "T1", "X", "BUY", 5, 100.0, et(2026, 11, 7, 12))                # a Saturday placement
    out = tec.unlinked_fills([row], frame())[0]
    assert out["trade_date"] == date(2026, 11, 9) and out["placed"] == date(2026, 11, 7)
    assert out["accepted"] == frozenset({date(2026, 11, 9)})
    # the placement date is still what the weekend OTHER_DATE text names
    c = tec.pending_fill_findings(_entry("X", "BUY", 5, 100.0, date(2026, 11, 11)), [out])
    assert c[0]["kind"] == "OTHER_DATE" and "is dated Sat Nov 7, not Wed Nov 11" in c[0]["text"]
    bad = tec.unlinked_fills([dict(row, trade_date="garbage")], frame())[0]
    assert bad["trade_date"] is None
    assert tec.pending_fill_findings(_entry("X", "BUY", 5, 100.0, date(2026, 11, 11)), [bad]) is None


def test_other_date_split_texts_branch_on_basis():
    ps = [(et(2026, 12, 3, 10), et(2026, 12, 3, 10, 1)), (et(2026, 12, 3, 11), et(2026, 12, 3, 11, 1))]
    known = [prow(i, f"T{i}", "X", "BUY", 3, 100.0, p, e) for i, (p, e) in enumerate(ps, 1)]
    fb = [prow(i, f"T{i}", "X", "BUY", 3, 100.0, p) for i, (p, _e) in enumerate(ps, 1)]
    e = _entry("X", "BUY", 6, 100.0, date(2026, 12, 7))
    k = _c2b(known, e)[0]
    assert k["kind"] == "OTHER_DATE_SPLIT" and "Robinhood's fill times for 2 fills" in k["text"]
    g = _c2b(fb, e)[0]
    assert g["kind"] == "OTHER_DATE_SPLIT" and "are dated Thu Dec 3, not Mon Dec 7. That is the date the orders were placed" in g["text"]


def test_fills_read_bounds_are_widened_by_the_extra_sessions_and_agree():
    for d in (date(2026, 11, 9), date(2026, 11, 7), date(2026, 11, 30), date(2027, 1, 4)):
        lo, floor = tec.fills_since(d), tec.fills_read_floor(d)
        assert floor == tec._previous_trading_day(lo) and tec._is_trading_day(floor)
    assert tec.fills_read_floor("2026-11-09") == date(2026, 11, 3)                # the window edge is 11-04
    now = et(2026, 11, 12, 12)
    pool_start = tec.fills_since(now.date() - timedelta(days=35))
    assert jbm.fills_read_since(now) == tec._previous_trading_day(tec._previous_trading_day(pool_start)) + timedelta(days=1)
    # the read bound reaches the evening placement that belongs to the pool start's session
    prev = tec._previous_trading_day(pool_start)
    evening = et(prev.year, prev.month, prev.day, 21)
    assert jbm.fills_read_since(now) <= evening.date()
    assert fs.fill_dates(evening.date(), iso(evening), None)["primary"] == pool_start


# ── Pending Imports ─────────────────────────────────────────────────────────

def decide(journal_rows, pending, fills=None, now=NOW, synced=SYNC):
    return pv.decide_pending_imports(pending, frame(*journal_rows), fills if fills is not None else pending,
                                     synced, now)


def test_pending_headline_adds_the_fill_time_when_known():
    row = decide([], [aapl()])["rows"][0]
    assert row["headline"] == "SELL 4 AAPL at 345.00, placed Thu Dec 3, filled Fri Dec 4, 12:06 AM ET"
    row = decide([], [aapl(executed=None)])["rows"][0]
    assert row["headline"] == "SELL 4 AAPL at 345.00, placed Thu Dec 3"


def test_pending_verdicts_follow_the_known_fill_date():
    f = [aapl()]
    r = decide([jrow(523, "AAPL", "SELL", 4, 345.0, AAPL_E)], f)["rows"][0]
    assert r["verdict"] == pv.V_IN_JOURNAL and r["kind"] == "LINK"
    r = decide([jrow(523, "AAPL", "SELL", 4, 345.0, et(2026, 12, 7, 10))], f)["rows"][0]
    assert r["verdict"] == pv.V_DIFFERS and r["kind"] == "REDATE_FILLED" and not r["log_enabled"]
    assert r["dismiss_primary"] is True
    r = decide([jrow(523, "AAPL", "SELL", 4, 345.0, et(2026, 12, 3, 10))], f)["rows"][0]
    assert r["verdict"] == pv.V_DIFFERS and r["kind"] == "FORWARD"
    assert pv._VERDICT_OF_KIND[jbm.KIND_REDATE_FILLED] == pv._VERDICT_OF_KIND[jbm.KIND_SPLIT_FILLED] == pv.V_DIFFERS


def test_same_fill_twins_use_intersecting_accepted_sets():
    def facts(row):
        return pv._facts(row)
    a = prow(1, "A", "X", "BUY", 5, 100.0, et(2026, 12, 1, 16, 30))               # fallback: Tue / Wed
    b = prow(2, "B", "X", "BUY", 5, 100.0, et(2026, 12, 2, 11))                   # fallback: Wed
    c = prow(3, "C", "X", "BUY", 5, 100.0, et(2026, 12, 3, 11))                   # fallback: Thu
    assert pv._same_fill(facts(a), facts(b)) is True                              # choices intersect on Wed
    assert pv._same_fill(facts(a), facts(c)) is False
    k1 = prow(4, "K1", "X", "BUY", 5, 100.0, et(2026, 12, 2, 10), et(2026, 12, 2, 10, 1))
    k2 = prow(5, "K2", "X", "BUY", 5, 100.0, et(2026, 12, 3, 10), et(2026, 12, 3, 10, 1))
    assert pv._same_fill(facts(k1), facts(k2)) is False                           # known, different dates
    assert pv._same_fill(facts(k1), facts(dict(k1, id=9))) is True
    assert pv._same_fill(facts(k1), dict(facts(k1), shares=4)) is False
    # facts built without an accepted set (an unlogged finding with no fill record) fall back to the session
    legacy = {"ticker": "X", "act": "BUY", "placed": None, "session": date(2026, 12, 2), "shares": 5, "price": 100.0}
    assert pv._same_fill(facts(b), legacy) is True


# ── Account list: the Log prefill ───────────────────────────────────────────

def _dismissed(row):
    return dict(row, status="dismissed")


def _view(fills, now=NOW):
    return jmv.decide_account_view(frame(), fills, SYNC, now, None)


def _log_item(view):
    items = [i for g in view["groups"] for i in g["items"] if i["kind"] == "UNLOGGED"]
    assert len(items) == 1
    return items[0]


def test_account_prefill_locks_a_known_fill_date():
    item = _log_item(_view([_dismissed(aapl())]))
    assert item["log_enabled"] is True
    p = item["log_prefill"]
    assert p["trade_date"] == date(2026, 12, 4) and p["date_choices"] == (date(2026, 12, 4),)
    assert p["date_basis"] == "executed" and p["log_block_reason"] == ""
    assert fs.broker_entry_date(p) == date(2026, 12, 4)


def test_account_log_fails_closed_on_a_fallback_with_two_choices_until_c3():
    # Removed by R7J C3 (the Trade Journal's required date pick). Until then app.py would show
    # today's date for a prefill with no locked date and save the database's now().
    ant = _dismissed(prow(1, "ANT1", "ANT", "BUY", 1, 83.0, et(2026, 11, 18, 18, 33)))
    now = et(2026, 11, 24, 12)
    item = _log_item(jmv.decide_account_view(frame(), [ant], now, now, None))
    assert item["log_enabled"] is False and item["log_prefill"] is None
    assert item["log_disabled_reason"] == (
        "Robinhood's record doesn't say whether this filled on Wed Nov 18 or Thu Nov 19; log it in "
        "the 📒 Trade Journal with the 'Filled' date from Robinhood.")
    # the date helpers still behave: a pick among the two choices decides the date
    p = fs.prefill_date_fields(ant, now.date())
    assert p["trade_date"] is None and p["date_choices"] == (date(2026, 11, 18), date(2026, 11, 19))
    assert fs.broker_entry_date(p) is None
    assert fs.broker_entry_date(p, date(2026, 11, 19)) == date(2026, 11, 19)


def test_account_log_is_off_when_the_fill_date_is_after_today():
    placed, ex = et(2026, 12, 4, 20, 55), et(2026, 12, 4, 21, 0)                  # Friday 21:00: counts as Monday
    row = _dismissed(prow(1, "T1", "X", "BUY", 5, 100.0, placed, ex))
    now = et(2026, 12, 4, 21, 30)
    item = _log_item(jmv.decide_account_view(frame(), [row], now, now, None))
    assert item["log_enabled"] is False and item["log_prefill"] is None
    assert "after today" in item["log_disabled_reason"] and "Mon Dec 7" in item["log_disabled_reason"]
    now = et(2026, 12, 7, 10)
    item = _log_item(jmv.decide_account_view(frame(), [row], now, now, None))
    assert item["log_enabled"] is True and item["log_prefill"]["trade_date"] == date(2026, 12, 7)


# ── broker_sync.classify_transactions (Tier-2) ──────────────────────────────

def _a(i, typ, tk, units, price, td):
    return {"id": i, "type": typ, "symbol": {"symbol": tk}, "units": units, "price": price, "trade_date": td}


_TXNS = [
    _a("A1", "SELL", "AAPL", -4, 345.0, "2026-12-04T03:14:00Z"),
    _a("A2", "BUY", "SPCX", 5, 12.5, "2026-10-20T20:08:00Z"),
    _a("A3", "BUY", "MSFT", 2, 400.0, "2026-12-01T15:00:00Z"),
    _a("A4", "BUY", "GOOGL", 1, 300.0, "2026-12-02T00:00:00Z"),
    _a("A5", "BUY", "OKTA", 2, 90.0, "2026-12-02T15:00:00Z"),
    _a("A6", "BUY", "OKTA", 2, 90.0, "2026-12-02T15:00:00Z"),
    _a("A1", "SELL", "AAPL", -4, 345.0, "2026-12-04T03:14:00Z"),
    _a("A7", "BUY", "", 1, 1.0, "2026-12-02T15:00:00Z"),
    _a("A8", "SELL", "NVDA", None, 1.0, "2026-12-02T15:00:00Z"),
    {"id": "D1", "type": "DIVIDEND", "symbol": {"symbol": "MSFT"}, "amount": 3.0,
     "trade_date": "2026-12-01T00:00:00Z"},
    {"id": "C1", "type": "CONTRIBUTION", "amount": 500.0, "trade_date": "2026-12-01T00:00:00Z"},
    {"id": "X1", "type": "SPLIT", "trade_date": "2026-12-01T00:00:00Z"},
    _a(None, "BUY", "TSLA", 1, 200.0, "2026-12-03T15:00:00Z"),
]
_TRADES = pd.DataFrame([
    {"id": 10, "ticker": "MSFT", "action": "BUY", "shares": 2, "price": 400.0,
     "traded_at": "2026-12-01T10:00:00-05:00", "broker_txn_id": None, "notes": None},
    {"id": 11, "ticker": "OKTA", "action": "BUY", "shares": 2, "price": 90.0,
     "traded_at": "2026-12-02T10:00:00-05:00", "broker_txn_id": "A5", "notes": None},
    {"id": 12, "ticker": "AAPL", "action": "SELL", "shares": 4, "price": 345.0,
     "traded_at": "2026-12-03T10:00:00-05:00", "broker_txn_id": None, "notes": None},
])


def _golden():
    """The output of `classify_transactions(_TXNS, _TRADES)` before R7J (captured from HEAD)."""
    def pend(txn, tk, act, sh, px, td, raw):
        return {"snaptrade_txn_id": txn, "ticker": tk, "action": act, "shares": sh, "price": px,
                "trade_date": td, "raw_json": raw}
    return {
        "new_pending": [
            pend("A2", "SPCX", "BUY", 5.0, 12.5, "2026-10-20", _TXNS[1]),
            pend("A4", "GOOGL", "BUY", 1.0, 300.0, "2026-12-02", _TXNS[3]),
            pend("A6", "OKTA", "BUY", 2.0, 90.0, "2026-12-02", _TXNS[5]),
            pend(None, "TSLA", "BUY", 1.0, 200.0, "2026-12-03", _TXNS[12]),
        ],
        "backfill_broker_txn_id": [{"trade_id": 12, "broker_txn_id": "A1"},
                                   {"trade_id": 10, "broker_txn_id": "A3"}],
        "income_events": [{"snaptrade_txn_id": "D1", "event_type": "dividend", "raw_code": "DIVIDEND",
                           "ticker": "MSFT", "amount": 3.0, "event_date": "2026-12-01"}],
        "flows": [{"snaptrade_txn_id": "C1", "flow_type": "deposit", "amount": 500.0,
                   "flow_date": "2026-12-01"}],
        "ignored": {"BUY (malformed)": 1, "SELL (malformed)": 1, "SPLIT": 1},
        "linked_txn_ids": ["A5"],
    }


def test_classify_without_executed_by_txn_is_byte_identical_to_before_r7j():
    golden = _golden()
    assert bs.classify_transactions(_TXNS, _TRADES) == golden
    assert bs.classify_transactions(_TXNS, _TRADES, None, None) == golden
    assert bs.classify_transactions(_TXNS, _TRADES, executed_by_txn=None) == golden
    assert all("executed_at" not in r for r in bs.classify_transactions(_TXNS, _TRADES)["new_pending"])
    assert bs.classify_transactions(None, _TRADES) is None
    assert bs.classify_transactions(None, _TRADES, executed_by_txn={}) is None


def test_classify_with_an_empty_join_only_adds_executed_at_none():
    out = bs.classify_transactions(_TXNS, _TRADES, executed_by_txn={})
    golden = _golden()
    for r in golden["new_pending"]:
        r["executed_at"] = None
    assert out == golden


def test_tier2_keys_on_the_fill_date_when_it_is_known():
    # AAPL: placed 12-03 22:14 ET, executed 12-04 00:06 ET; journal rows #12 (12-03) and #13 (12-04 00:06)
    txn = [_a("A1", "SELL", "AAPL", -4, 345.0, iso(AAPL_P))]
    ex = {"A1": utc(AAPL_E)}
    on_03 = pd.DataFrame([{"id": 12, "ticker": "AAPL", "action": "SELL", "shares": 4, "price": 345.0,
                           "traded_at": "2026-12-03T10:00:00-05:00", "broker_txn_id": None, "notes": None}])
    on_04 = pd.DataFrame([{"id": 13, "ticker": "AAPL", "action": "SELL", "shares": 4, "price": 345.0,
                           "traded_at": "2026-12-04T00:06:00-05:00", "broker_txn_id": None, "notes": None}])
    out = bs.classify_transactions(txn, on_04, executed_by_txn=ex)
    assert out["backfill_broker_txn_id"] == [{"trade_id": 13, "broker_txn_id": "A1"}] and out["new_pending"] == []
    out = bs.classify_transactions(txn, on_03, executed_by_txn=ex)                # not the placement-date row
    assert out["backfill_broker_txn_id"] == []
    row = out["new_pending"][0]
    assert row["trade_date"] == "2026-12-03" and row["executed_at"] == utc(AAPL_E).isoformat()
    # the old behaviour (no fill time) still links the 12-03 row, byte for byte
    out = bs.classify_transactions(txn, on_03)
    assert out["backfill_broker_txn_id"] == [{"trade_id": 12, "broker_txn_id": "A1"}]
    assert bs.classify_transactions(txn, on_04)["backfill_broker_txn_id"] == []   # placement key: 12-03 only


def test_tier2_never_keys_on_a_fallback_or_secondary_date():
    placed = et(2026, 12, 1, 16, 30)                                              # after-close fallback: Tue, may be Wed
    txn = [_a("T1", "BUY", "X", 5, 100.0, iso(placed))]
    wed = pd.DataFrame([{"id": 1, "ticker": "X", "action": "BUY", "shares": 5, "price": 100.0,
                         "traded_at": "2026-12-02T11:00:00-05:00", "broker_txn_id": None, "notes": None}])
    for ex in (None, {}, {"other": utc(placed)}):
        out = bs.classify_transactions(txn, wed, executed_by_txn=ex)
        assert out["backfill_broker_txn_id"] == [] and len(out["new_pending"]) == 1, ex
    # a rejected fill time (before the placement) is a fallback too
    bad = {"T1": utc(placed - timedelta(minutes=5))}
    assert bs.classify_transactions(txn, wed, executed_by_txn=bad)["new_pending"][0]["executed_at"] is None
    # a known fill time that is Wednesday's keys on Wednesday
    good = {"T1": utc(et(2026, 12, 2, 9, 45))}
    out = bs.classify_transactions(txn, wed, executed_by_txn=good)
    assert out["backfill_broker_txn_id"] == [{"trade_id": 1, "broker_txn_id": "T1"}]


def test_executed_by_txn_accepts_iso_text_and_ignores_an_activity_without_an_id():
    txn = [_a("A1", "SELL", "AAPL", -4, 345.0, iso(AAPL_P)), _a(None, "SELL", "AAPL", -4, 345.0, iso(AAPL_P))]
    out = bs.classify_transactions(txn, frame(), executed_by_txn={"A1": utc(AAPL_E).isoformat()})
    by = {r["snaptrade_txn_id"]: r for r in out["new_pending"]}
    assert by["A1"]["executed_at"] == utc(AAPL_E).isoformat() and by[None]["executed_at"] is None


# ── R7J fix-first round ─────────────────────────────────────────────────────

def test_split_with_a_known_fill_on_the_rows_date_and_a_fallback_fill_is_not_counted():
    # journal Fri 12-04 5 @ 100; known Fri 10:01 of 2 (agrees with the row) + fallback Thu 10:00 of 3
    j = [jrow(1, "X", "BUY", 5, 100.0, et(2026, 12, 4, 10))]
    f = [prow(1, "T1", "X", "BUY", 2, 100.0, et(2026, 12, 4, 10), et(2026, 12, 4, 10, 1)),
         prow(2, "T2", "X", "BUY", 3, 100.0, et(2026, 12, 3, 10))]
    res = run(j, f)
    assert kinds(res) == ["SPLIT"] and "SPLIT" not in jmv.HOME_COUNTED_KINDS
    home = jmv.home_line(res, None, SYNC, SYNC, True)
    assert home is None or home["counted"] == 0


def test_same_fill_known_pairs_compare_primary_dates_only():
    def facts(row):
        return pv._facts(row)
    thu21 = prow(1, "A", "X", "BUY", 5, 100.0, et(2026, 12, 3, 20, 55), et(2026, 12, 3, 21, 0))   # primary Fri
    thu10 = prow(2, "B", "X", "BUY", 5, 100.0, et(2026, 12, 3, 10), et(2026, 12, 3, 10, 1))      # primary Thu
    fri10 = prow(3, "C", "X", "BUY", 5, 100.0, et(2026, 12, 4, 10), et(2026, 12, 4, 10, 1))      # primary Fri
    assert facts(thu21)["accepted"] & facts(thu10)["accepted"]                                  # they do intersect
    assert pv._same_fill(facts(thu21), facts(thu10)) is False
    assert pv._same_fill(facts(thu21), facts(fri10)) is True
    # a known fill against a fallback one still uses the accepted sets
    fb_thu = prow(4, "D", "X", "BUY", 5, 100.0, et(2026, 12, 3, 10))
    assert pv._same_fill(facts(thu21), facts(fb_thu)) is True
    # two fallback fills with intersecting choices are twins
    a = prow(5, "E", "X", "BUY", 5, 100.0, et(2026, 12, 1, 16, 30))
    b = prow(6, "F", "X", "BUY", 5, 100.0, et(2026, 12, 2, 11))
    assert pv._same_fill(facts(a), facts(b)) is True


def test_evening_placement_wording_counts_as_but_a_weekend_placement_keeps_the_old_text():
    f = [prow(1, "T1", "X", "BUY", 5, 100.0, et(2026, 12, 3, 22, 14))]                 # evening
    r = run([jrow(1, "X", "BUY", 5, 100.0, et(2026, 12, 7, 10))], f)[0]
    assert "(placed Thu Dec 3, so its fill counts as Fri Dec 4 or later)" in r["text"]
    assert "so it filled" not in r["text"]
    r = run([jrow(1, "X", "BUY", 5, 100.0, et(2026, 12, 2, 10))], f)[0]                # FORWARD (Wed)
    assert r["kind"] == "FORWARD" and "so its fill counts as Fri Dec 4 or later" in r["text"]
    m = run([jrow(1, "X", "BUY", 5, 100.0, et(2026, 12, 7, 10))],
            [prow(1, "T1", "X", "BUY", 3, 100.0, et(2026, 12, 3, 22, 14)),
             prow(2, "T2", "X", "BUY", 2, 90.0, et(2026, 12, 4, 10))])[0]
    assert m["kind"] == "MERGED_FILLS" and "(placed Thu Dec 3, so its fill counts as Fri Dec 4 or later)" in m["text"]
    # a Saturday placement: the old text
    w = [prow(1, "T1", "X", "BUY", 5, 100.0, et(2026, 11, 7, 12))]
    r = run([jrow(1, "X", "BUY", 5, 100.0, et(2026, 11, 10, 10))], w)[0]
    assert "(placed Sat Nov 7, so it filled Mon Nov 9 or later)" in r["text"]
    # Log This Trade's future-date reason
    p = fs.prefill_date_fields(prow(1, "T1", "X", "BUY", 5, 100.0, et(2026, 12, 4, 20, 55)), date(2026, 12, 4))
    assert p["log_block_reason"] == ("this order's fill counts as Mon Dec 7 at the earliest, which is "
                                     "after today, so it can't be logged yet")
    p = fs.prefill_date_fields(prow(1, "T1", "X", "BUY", 5, 100.0, et(2026, 12, 6, 12)), date(2026, 12, 4))  # Sunday
    assert p["log_block_reason"].startswith("this order can't have filled before Mon Dec 7")
    assert fs.is_overnight_placement(et(2026, 12, 3, 20, 0)) and not fs.is_overnight_placement(et(2026, 12, 3, 19, 59))
    assert not fs.is_overnight_placement(None)


def test_match_same_day_fallback_text_names_the_placement_date():
    f = [aapl(executed=None)]                                  # placed Thu 12-03 22:14, primary Fri 12-04
    for d in (date(2026, 12, 3), date(2026, 12, 4)):
        c = _c2b(f, _entry("AAPL", "SELL", 4, 345.0, d))
        assert c[0]["kind"] == "MATCH_SAME_DAY"
        assert c[0]["text"].startswith("Robinhood's record of this order is dated Thu Dec 3: SELL 4 AAPL at 345.00.")
    plain = prow(1, "T1", "X", "BUY", 5, 100.0, et(2026, 12, 3, 10))
    assert _c2b([plain], _entry("X", "BUY", 5, 100.0, date(2026, 12, 3)))[0]["text"].startswith(
        "Robinhood's record of this order is dated Thu Dec 3: BUY 5 X")


def test_other_date_never_reads_dated_x_not_x():
    a = prow(1, "A", "X", "BUY", 5, 100.0, et(2026, 12, 3, 20, 55))      # two identical evening placements
    b = prow(2, "B", "X", "BUY", 5, 100.0, et(2026, 12, 3, 21, 5))
    got = _c2b([a, b], _entry("X", "BUY", 5, 100.0, date(2026, 12, 3)))
    assert [x["kind"] for x in got].count("OTHER_DATE") == 2
    for x in got:
        assert "not Thu Dec 3" not in x["text"] and "dated Thu Dec 3" not in x["text"]
    one = [x for x in got if x["kind"] == "OTHER_DATE"][0]["text"]
    assert one == ("Robinhood's record of this order (BUY 5 X at 100.00) was placed on Thu Dec 3 and its "
                   "fill counts as Fri Dec 4 or later; check the 'Filled' date in Robinhood.")
    split = _c2b([prow(1, "A", "X", "BUY", 3, 100.0, et(2026, 12, 3, 20, 55)),
                  prow(2, "B", "X", "BUY", 2, 100.0, et(2026, 12, 3, 21, 5))],
                 _entry("X", "BUY", 5, 100.0, date(2026, 12, 3)))
    sp = [x for x in split if x["kind"] == "OTHER_DATE_SPLIT"][0]["text"]
    assert sp == ("Robinhood's records of 2 fills totalling 5 X BUY (average 100.00) were placed on Thu Dec 3 "
                  "and their fills count as Fri Dec 4 or later; check the 'Filled' dates in Robinhood.")


"""BuyWindowSplit Part 2 C2: the scan lane's Watchlist run record (a shadow write).

`stock_analyzer.watchlist_lane` (pure state / merge / codec), `db.load_alert_state_strict`
(the three-outcome row read), the two additive `compute_watchlist_entries` lists the record
carries (`trend_held`, `scanner_go_ready`) and the cron wiring. Nothing reads the record yet, so
no email, size or call may change (the morning-email suites are the proof, run beside this one).
"""
import ast
import inspect
import json
from datetime import date

import pytest

import cron_runner as cr
from stock_analyzer import db
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import watchlist_lane as wl
from tests.test_cron_lane_write_failure_rc import _run_scan
from tests.test_watchlist_entries_headless import (
    _run_watchlist_entries, _wl_card, _prior_enter_now_df, _today_signals_df, _sold_today_df,
)

pytestmark = pytest.mark.fast

# captured at import (collection), before conftest's autouse fixture replaces the reader
_REAL_STRICT = db.load_alert_state_strict

DAY = date(2026, 12, 24)
AT = "2026-12-24T09:45:10-05:00"


def _payload(**over):
    p = {"entries": [{"ticker": "NVDA", "score": 71.0}],
         "still_ready": [{"ticker": "AAPL", "score": 69.0}],
         "trend_held": [{"ticker": "MSFT", "score": 66.0, "asset_type": "stock"}],
         "scanner_go_ready": ["GOGO"], "asset_types": {"NVDA": "stock", "AAPL": "etf"},
         "entries_unchecked": [], "reason": None}
    p.update(over)
    return p


def _run(payload=None, crashed=False, day=DAY, at=AT):
    return wl.build_run(_payload() if payload is None else payload, crashed, day=day, at_iso=at)


# ═════════════════════ run_state ═══════════════════════════════════════════════
def test_a_clean_payload_is_ok():
    assert wl.run_state(_payload(), False) == "ok"


def test_a_crash_or_no_payload_is_failed():
    assert wl.run_state(None, True) == "failed"
    assert wl.run_state(_payload(), True) == "failed"      # a crash wins over a stale payload
    assert wl.run_state(None, False) == "failed"
    assert wl.run_state("x", False) == "failed"


def test_db_unavailable_reason_is_its_own_state():
    assert wl.run_state({"reason": "db_unavailable", "entries": None}, False) == "db_unavailable"


def test_a_failed_suppressing_read_is_unchecked():
    assert wl.run_state(_payload(entries_unchecked=["sell_calls"]), False) == "unchecked"
    assert wl.run_state(_payload(still_ready=None), False) == "unchecked"
    assert wl.run_state(_payload(trend_held=None), False) == "unchecked"
    assert wl.run_state({"reason": None, "entries": []}, False) == "unchecked"   # keys absent


def test_entries_none_without_a_db_reason_is_unchecked_not_ok():
    assert wl.run_state(_payload(entries=None), False) == "unchecked"      # fail closed
    assert _run(_payload(entries=None))["ready"] is None


def test_empty_lists_are_ok_not_unchecked():
    assert wl.run_state(_payload(entries=[], still_ready=[], trend_held=[],
                                 scanner_go_ready=[]), False) == "ok"


# ═════════════════════ build_run ═══════════════════════════════════════════════
def test_ready_is_entries_union_still_ready_deduped_and_sorted_with_asset_types():
    rec = _run(_payload(entries=[{"ticker": "nvda", "score": 71.0}, {"ticker": "AAPL", "score": 70}],
                        still_ready=[{"ticker": "AAPL", "score": 69.0},
                                     {"ticker": "ZZZ", "score": None}]))
    assert rec["state"] == "ok" and rec["v"] == 1
    assert rec["day"] == "2026-12-24" and rec["at"] == AT and rec["later_run"] is None
    assert rec["ready"] == [
        {"ticker": "AAPL", "score": 70, "asset_type": "etf"},      # entries wins over still_ready
        {"ticker": "NVDA", "score": 71.0, "asset_type": "stock"},
        {"ticker": "ZZZ", "score": None, "asset_type": None}]
    assert rec["trend_held"] == [{"ticker": "MSFT", "score": 66.0, "asset_type": "stock"}]
    assert rec["scanner_go_ready"] == ["GOGO"]


def test_an_ok_run_with_nothing_ready_stores_empty_lists_not_none():
    rec = _run(_payload(entries=[], still_ready=[], trend_held=[], scanner_go_ready=[]))
    assert rec["state"] == "ok"
    assert rec["ready"] == [] and rec["trend_held"] == [] and rec["scanner_go_ready"] == []


@pytest.mark.parametrize("payload, crashed", [
    (None, True), (_payload(), True), ({"reason": "db_unavailable"}, False),
    (_payload(entries_unchecked=["trades"]), False), (_payload(still_ready=None), False),
    (_payload(trend_held=None), False)])
def test_a_run_that_is_not_ok_stores_none_never_empty_lists(payload, crashed):
    rec = _run(payload, crashed)
    assert rec["state"] != "ok"
    assert rec["ready"] is None and rec["trend_held"] is None and rec["scanner_go_ready"] is None


def test_an_absent_scanner_go_list_is_unknown_not_empty():
    p = _payload()
    del p["scanner_go_ready"]
    assert _run(p)["scanner_go_ready"] is None


def test_asset_type_carried_on_the_item_wins_over_the_map():
    rec = _run(_payload(entries=[{"ticker": "NVDA", "score": 1, "asset_type": "etf"}],
                        still_ready=[]))
    assert rec["ready"][0]["asset_type"] == "etf"


# ═════════════════════ merge_run ═══════════════════════════════════════════════
def test_an_ok_record_survives_a_later_failed_run_and_notes_it():
    ok = _run()
    failed = _run(None, True, at="2026-12-24T10:45:10-05:00")
    out = wl.merge_run(ok, failed)
    assert out["state"] == "ok" and out["ready"] == ok["ready"] and out["at"] == AT
    assert out["later_run"] == {"state": "failed", "at": "2026-12-24T10:45:10-05:00"}
    assert ok["later_run"] is None                        # the input record is not mutated


@pytest.mark.parametrize("bad", [
    dict(payload=_payload(entries_unchecked=["trades"]), crashed=False),
    dict(payload={"reason": "db_unavailable"}, crashed=False)])
def test_an_ok_record_survives_a_later_unchecked_or_unavailable_run(bad):
    out = wl.merge_run(_run(), _run(**bad))
    assert out["state"] == "ok" and out["later_run"]["state"] in ("unchecked", "db_unavailable")


def test_a_later_ok_run_overwrites_an_earlier_ok_one():
    first = _run()
    second = _run(_payload(entries=[], still_ready=[{"ticker": "AAPL", "score": 1}]),
                  at="2026-12-24T10:45:10-05:00")
    out = wl.merge_run(first, second)
    assert out is second and out["later_run"] is None
    assert [r["ticker"] for r in out["ready"]] == ["AAPL"]


def test_a_previous_day_ok_record_does_not_block_a_new_failed_record():
    yesterday = _run(day=date(2026, 12, 23))
    today_failed = _run(None, True)
    assert wl.merge_run(yesterday, today_failed) is today_failed


def test_an_earlier_unchecked_record_is_overwritten_by_a_later_ok_run():
    unchecked = _run(_payload(entries_unchecked=["sell_calls"]))
    ok = _run()
    assert wl.merge_run(unchecked, ok) is ok


def test_an_earlier_failed_record_is_overwritten_by_a_later_failed_run():
    a, b = _run(None, True), _run(None, True, at="x")
    assert wl.merge_run(a, b) is b


@pytest.mark.parametrize("prev", [None, {}, "x", []])
def test_no_usable_previous_record_returns_the_new_one(prev):
    new = _run(None, True)
    assert wl.merge_run(prev, new) is new


# ═════════════════════ encode / decode ═════════════════════════════════════════
def test_encode_decode_round_trips_and_is_compact_and_sorted():
    rec = _run()
    text = wl.encode_run(rec)
    assert wl.decode_run(text) == rec
    assert " " not in text.replace('"at":"2026-12-24T09:45:10-05:00"', "")
    assert text == json.dumps(rec, sort_keys=True, separators=(",", ":"))
    assert wl.decode_run(wl.encode_run(_run(None, True)))["ready"] is None   # None survives


@pytest.mark.parametrize("text", [
    "{not json", "", None, "[]", "5", '"x"', "null",
    '{"day": "2026-12-24", "state": "ok"}',                       # no v
    '{"v": 99, "day": "2026-12-24", "state": "ok"}',              # unknown v
    '{"v": 1, "state": "ok"}',                                    # no day
    '{"v": 1, "day": "", "state": "ok"}',
    '{"v": 1, "day": "2026-12-24"}',                              # no state
    '{"v": 1, "day": "2026-12-24", "state": "done"}'])            # a state outside the four
def test_decode_never_returns_a_record_for_garbage(text):
    assert wl.decode_run(text) is None


_OK = {"v": 1, "day": "2026-12-24", "state": "ok", "at": AT, "ready": [], "trend_held": [],
       "scanner_go_ready": [], "later_run": None}


@pytest.mark.parametrize("over", [
    {"ready": None}, {"trend_held": None}, {"scanner_go_ready": None},          # ok needs lists
    {"ready": "x"}, {"trend_held": {}}, {"scanner_go_ready": 5},
    {"state": "failed", "scanner_go_ready": []},                                # not ok needs None
    {"state": "unchecked", "ready": []}, {"state": "db_unavailable", "trend_held": []}])
def test_decode_rejects_a_record_whose_lists_do_not_match_its_state(over):
    if over.get("state") in ("failed", "unchecked", "db_unavailable"):
        rec = {**_OK, "ready": None, "trend_held": None, "scanner_go_ready": None, **over}
    else:
        rec = {**_OK, **over}
    assert wl.decode_run(json.dumps(rec)) is None


def test_decode_accepts_a_matching_record_of_each_state():
    assert wl.decode_run(json.dumps(_OK)) == _OK
    none = {"ready": None, "trend_held": None, "scanner_go_ready": None}
    for st in ("failed", "unchecked", "db_unavailable"):
        rec = {**_OK, **none, "state": st}
        assert wl.decode_run(json.dumps(rec)) == rec


def test_a_hand_edited_row_reads_unreadable_not_empty():
    raw = {"last_emailed_date": "2026-12-24",
           "last_fingerprint": json.dumps({**_OK, "ready": None})}
    assert wl.read_run(raw, DAY) == {"status": "unreadable", "record": None}


# ═════════════════════ read_run ════════════════════════════════════════════════
def _raw(rec):
    return {"last_emailed_date": rec["day"], "last_fingerprint": wl.encode_run(rec)}


def test_read_run_offline_no_record_and_unreadable():
    assert wl.read_run(None, DAY) == {"status": "offline", "record": None}
    assert wl.read_run({}, DAY) == {"status": "no_record", "record": None}
    assert wl.read_run({"last_fingerprint": "garbage"}, DAY) == {
        "status": "unreadable", "record": None}
    assert wl.read_run({"last_fingerprint": None}, DAY)["status"] == "unreadable"
    assert wl.read_run("x", DAY)["status"] == "unreadable"


def test_read_run_other_day():
    out = wl.read_run(_raw(_run(day=date(2026, 12, 23))), DAY)
    assert out["status"] == "other_day" and out["record"]["day"] == "2026-12-23"


@pytest.mark.parametrize("payload, crashed, status", [
    (None, False, "ok"), (None, True, "failed"), ({"reason": "db_unavailable"}, False,
                                                  "db_unavailable"),
    (_payload(entries_unchecked=["trades"]), False, "unchecked")])
def test_read_run_today_returns_the_records_own_state(payload, crashed, status):
    rec = _run(payload, crashed)
    out = wl.read_run(_raw(rec), DAY)
    assert out["status"] == status and out["record"] == rec


def test_the_four_read_statuses_are_distinct_from_the_failure_ones():
    assert set(wl.STATES) == {"ok", "unchecked", "failed", "db_unavailable"}


# ═════════════════════ db.load_alert_state_strict ══════════════════════════════
class _Q:
    def __init__(self, data=None, boom=False):
        self.data, self.boom, self.calls = data, boom, []

    def table(self, name):
        self.calls.append(("table", name))
        return self

    def select(self, cols):
        self.calls.append(("select", cols))
        return self

    def eq(self, col, val):
        self.calls.append(("eq", col, val))
        return self

    def limit(self, n):
        self.calls.append(("limit", n))
        return self

    def execute(self):
        if self.boom:
            raise RuntimeError("supabase down")
        return type("R", (), {"data": self.data})()


def test_strict_read_returns_the_row(monkeypatch):
    monkeypatch.setattr(db, "load_alert_state_strict", _REAL_STRICT)
    q = _Q([{"last_emailed_date": "2026-12-24", "last_fingerprint": "{}", "extra": 1}])
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: q)
    assert db.load_alert_state_strict(13) == {
        "last_emailed_date": "2026-12-24", "last_fingerprint": "{}"}
    assert ("eq", "id", 13) in q.calls and ("limit", 1) in q.calls


def test_strict_read_no_row_is_an_empty_dict_not_none(monkeypatch):
    monkeypatch.setattr(db, "load_alert_state_strict", _REAL_STRICT)
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: _Q([]))
    assert db.load_alert_state_strict(13) == {}


def test_strict_read_raising_is_none(monkeypatch):
    monkeypatch.setattr(db, "load_alert_state_strict", _REAL_STRICT)
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: _Q(boom=True))
    assert db.load_alert_state_strict(13) is None


def test_strict_read_without_a_db_is_none(monkeypatch):
    monkeypatch.setattr(db, "load_alert_state_strict", _REAL_STRICT)
    monkeypatch.setattr(db, "has_db", lambda: False)
    assert db.load_alert_state_strict(13) is None


def test_the_lenient_reader_is_unchanged(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: _Q([]))
    assert db.load_alert_state(13) is None          # no row -> None, as before


# ═════════════════════ compute_watchlist_entries: the two lists ════════════════
def _trend_card(t, holds=None, action="ENTRY_HELD", score=66.0):
    c = _wl_card(t, action=action, score=score)
    c["holds"] = [{"check": "trend"}] if holds is None else holds
    return c


def _tickers(rows):
    return [r["ticker"] for r in rows]


def test_a_name_held_only_by_the_trend_is_in_trend_held():
    r = _run_watchlist_entries(
        watchlist=["TTT"], cards={"TTT": _trend_card("TTT")},
        bundle={"sector": "Technology", "asset_type": "etf"})
    assert r["trend_held"] == [{"ticker": "TTT", "score": 66.0, "asset_type": "etf"}]
    assert r["asset_types"] == {"TTT": "etf"}
    assert r["entries"] == []                          # never emailed: held


def test_trend_held_excludes_every_other_hold_and_every_other_population():
    cards = {
        "ONLY": _trend_card("ONLY"),
        "STRCH": _trend_card("STRCH", [{"check": "trend"}, {"check": "stretch"}]),
        "UNRD": _trend_card("UNRD", [{"check": "trend"}, {"check": "stretch_unread"}]),
        "TONE": _trend_card("TONE", [{"check": "trend"}, {"check": "tone"}]),
        "NOHOLD": _trend_card("NOHOLD", []),
        "FITUNK": _trend_card("FITUNK", [], action="NEAR_ENTRY"),    # fit_unknown: not held-by-trend
        "OTHERACT": _trend_card("OTHERACT", action="ENTER_NOW"),
        "OWNED": _trend_card("OWNED"),
        "GOGO": _trend_card("GOGO"),
        "SOLD": _trend_card("SOLD"),
        "PROT": _trend_card("PROT"),
        "TWO": _trend_card("TWO", [{"check": "trend"}, {"check": "trend"}], score=70.0),
    }
    r = _run_watchlist_entries(
        watchlist=list(cards), cards=cards,
        held_rows=[{"Ticker": "OWNED", "Shares": 1, "Avg Cost ($)": 1.0}],
        scanner_go_tickers={"GOGO"}, trades_df=_sold_today_df(["SOLD"]),
        exit_signals_df=_today_signals_df(["PROT"], "TRIM"))
    assert _tickers(r["trend_held"]) == ["ONLY", "TWO"]        # sorted by ticker
    assert _tickers(r["entries"]) == ["OTHERACT"]              # a Ready name is not "held"


def test_an_unread_trend_makes_trend_held_unknown_not_empty():
    """A failed S&P 500 trend read holds every Ready name as `trend_unread` (no "trend" hold):
    "none held only by the trend" cannot be known, so None, and the run is unchecked."""
    r = _run_watchlist_entries(
        watchlist=["UNRD"], cards={"UNRD": _trend_card("UNRD", [{"check": "trend_unread"}])})
    assert r["trend_held"] is None
    assert wl.run_state(r, False) == "unchecked"
    assert wl.build_run(r, False, day=DAY, at_iso=AT)["trend_held"] is None
    # one unread name poisons the whole list, even beside a name held only by the trend
    r = _run_watchlist_entries(
        watchlist=["UNRD", "ONLY"],
        cards={"UNRD": _trend_card("UNRD", [{"check": "trend_unread"}]),
               "ONLY": _trend_card("ONLY")})
    assert r["trend_held"] is None


def test_an_unread_trend_on_a_name_outside_the_population_does_not_poison_the_list():
    cards = {"OWNED": _trend_card("OWNED", [{"check": "trend_unread"}]),
             "GOGO": _trend_card("GOGO", [{"check": "trend_unread"}]),
             "ONLY": _trend_card("ONLY")}
    r = _run_watchlist_entries(
        watchlist=list(cards), cards=cards, scanner_go_tickers={"GOGO"},
        held_rows=[{"Ticker": "OWNED", "Shares": 1, "Avg Cost ($)": 1.0}])
    assert _tickers(r["trend_held"]) == ["ONLY"]


def test_trend_held_is_none_when_the_population_cannot_be_known():
    cards = {"TTT": _trend_card("TTT")}
    assert _run_watchlist_entries(watchlist=["TTT"], cards=cards,
                                  trades_df=None)["trend_held"] is None     # sold_today unread
    assert _run_watchlist_entries(watchlist=["TTT"], cards=cards,
                                  prior_df=None)["trend_held"] is None      # prior list unread
    assert _run_watchlist_entries(watchlist=["TTT"], cards=cards,
                                  exit_signals_df=None)["trend_held"] is None   # protective failed
    for kw in ({"trades_df": None}, {"prior_df": None}, {"exit_signals_df": None}):
        r = _run_watchlist_entries(watchlist=["TTT"], cards=cards, **kw)
        assert r["scanner_go_ready"] is None and r["still_ready"] is None


def test_odd_card_shapes_never_break_the_list():
    odd = _trend_card("ODD")
    odd["holds"] = [object()]                           # not a dict: excluded, not a crash
    bad_score = _trend_card("BAD")
    bad_score["score"] = "n/a"                          # a score never breaks the list
    r = _run_watchlist_entries(watchlist=["ODD", "BAD"], cards={"ODD": odd, "BAD": bad_score})
    assert _tickers(r["trend_held"]) == ["BAD"] and r["trend_held"][0]["score"] == "n/a"


def test_a_build_error_leaves_both_lists_none_and_reports_it():
    class _Bad(dict):
        def get(self, k, d=None):
            if k == "holds":
                raise RuntimeError("holds boom")
            return super().get(k, d)

    r = _run_watchlist_entries(watchlist=["TTT"], cards={"TTT": _Bad(_trend_card("TTT"))})
    assert r["trend_held"] is None and r["scanner_go_ready"] is None
    assert any(e.startswith("trend-held / scanner-Go list failed (") for e in r["errors"])
    assert r["reason"] is None and r["entries"] == []   # nothing else is disturbed
    assert wl.run_state(r, False) == "unchecked"


def test_a_scanner_go_name_that_is_ready_is_listed_and_not_emailed():
    cards = {"GOGO": _wl_card("GOGO"), "NVDA": _wl_card("NVDA"),
             "HELD": _wl_card("HELD"), "SOLD": _wl_card("SOLD"), "PROT": _wl_card("PROT"),
             "NEAR": _wl_card("NEAR", action="NEAR_ENTRY")}
    r = _run_watchlist_entries(
        watchlist=list(cards), cards=cards, scanner_go_tickers={"GOGO", "HELD", "SOLD", "PROT",
                                                                "NEAR"},
        held_rows=[{"Ticker": "HELD", "Shares": 1, "Avg Cost ($)": 1.0}],
        trades_df=_sold_today_df(["SOLD"]), exit_signals_df=_today_signals_df(["PROT"], "EXIT"))
    assert r["scanner_go_ready"] == ["GOGO"]
    assert _tickers(r["entries"]) == ["NVDA"]


def test_the_early_returns_carry_the_new_keys():
    out = _run_watchlist_entries(watchlist=())
    assert out["trend_held"] == [] and out["scanner_go_ready"] == [] and out["asset_types"] == {}
    for kw in ({"watchlist_side_effect": RuntimeError("x")},
               {"holdings_side_effect": RuntimeError("x")}):
        out = _run_watchlist_entries(**kw)
        assert out["trend_held"] is None and out["scanner_go_ready"] is None
        assert out["asset_types"] is None and out["reason"] == "db_unavailable"


def test_the_new_keys_change_no_entry_still_ready_or_capture():
    """The emailed entries / still_ready items keep their exact keys (no asset_type added), so no
    email text, budget `is_etf` or golden file moves."""
    cards = {"NVDA": _wl_card("NVDA"), "AAPL": _wl_card("AAPL")}
    r = _run_watchlist_entries(
        watchlist=list(cards), cards=cards, prior_df=_prior_enter_now_df(["AAPL"]),
        bundle={"sector": "Technology", "asset_type": "etf"})
    assert all("asset_type" not in e for e in r["entries"])
    assert r["still_ready"] == [{"ticker": "AAPL", "score": 70.0}]
    assert r["asset_types"] == {"NVDA": "etf", "AAPL": "etf"}


def test_a_payload_from_the_engine_builds_an_ok_record():
    cards = {"NVDA": _wl_card("NVDA"), "AAPL": _wl_card("AAPL"), "TTT": _trend_card("TTT")}
    r = _run_watchlist_entries(watchlist=list(cards), cards=cards,
                               prior_df=_prior_enter_now_df(["AAPL"]))
    rec = wl.build_run(r, False, day=DAY, at_iso=AT)
    assert rec["state"] == "ok"
    assert _tickers(rec["ready"]) == ["AAPL", "NVDA"]
    assert _tickers(rec["trend_held"]) == ["TTT"]
    assert rec["scanner_go_ready"] == []


def test_the_engine_source_carries_the_keys():
    src = inspect.getsource(hae.compute_watchlist_entries)
    assert '"trend_held": _trend_held' in src and '"scanner_go_ready": _scanner_go_ready' in src
    assert src.count('"trend_held": None') == 2 and src.count('"trend_held": []') == 1


# ═════════════════════ the cron wiring ═════════════════════════════════════════
def _ok_payload(**over):
    p = {"entries": [], "built_at": "x", "errors": [], "reason": None, "gate_degraded": False,
         "still_ready": [{"ticker": "AAPL", "score": 69.0}], "trend_held": [],
         "scanner_go_ready": [], "asset_types": {"AAPL": "stock"}, "entries_unchecked": []}
    p.update(over)
    return p


_REAL_IS_TRADING_DAY = cr.is_trading_day


def _drive(monkeypatch, *, payload=None, wle=None, strict=None, save_ok=True, trading=True,
           fixed_now=None, log_boom=False):
    """`trading` None = the real calendar; `fixed_now` = an ET datetime the lane runs at."""
    saved, reads = [], []

    def _extra(mp):
        mp.setattr(cr, "is_trading_day",
                   _REAL_IS_TRADING_DAY if trading is None else (lambda _d: trading))
        if log_boom:
            _real_log = cr._log

            def _log(msg, *a, **k):
                if "watchlist run record saved" in msg:
                    raise RuntimeError("log boom")
                return _real_log(msg, *a, **k)
            mp.setattr(cr, "_log", _log)
        if fixed_now is not None:
            class _Clock(cr.datetime):
                @classmethod
                def now(cls, tz=None):
                    return fixed_now
            mp.setattr(cr, "datetime", _Clock)

        def _strict(row):
            reads.append(row)
            return strict
        mp.setattr(cr.db, "load_alert_state_strict", _strict)
        mp.setattr(cr.db, "save_alert_state", lambda *a, **_k: saved.append(a) or save_ok)

    rc, notified = _run_scan(
        monkeypatch, wle=wle or (lambda **_k: payload or _ok_payload()), extra=_extra)
    return rc, notified, saved, reads


def _row13(saved):
    return [a for a in saved if a[2] == 13]


def test_an_ok_run_writes_one_record_to_row_13(monkeypatch):
    rc, notified, saved, reads = _drive(monkeypatch, strict={})
    assert rc == 0 and notified == []
    (day, text, row), = _row13(saved)
    assert row == 13 and reads == [13]
    rec = wl.decode_run(text)
    assert rec["state"] == "ok" and day == rec["day"]
    assert day == cr.datetime.now(cr._ET).date().isoformat()
    assert [r["ticker"] for r in rec["ready"]] == ["AAPL"] and rec["ready"][0]["asset_type"] == "stock"


def test_a_crashed_run_after_an_ok_record_keeps_the_ok_record(monkeypatch):
    today = cr.datetime.now(cr._ET).date()
    earlier = wl.build_run(_ok_payload(), False, day=today, at_iso="2026-12-24T09:45:00-05:00")

    def _boom(**_k):
        raise RuntimeError("compute boom")
    rc, _n, saved, _r = _drive(monkeypatch, wle=_boom, strict=_raw(earlier))
    assert rc == 1 and "watchlist_entries_crashed" in cr._LAST_LANE_FAILURE_DETAIL
    (_d, text, _row), = _row13(saved)
    rec = wl.decode_run(text)
    assert rec["state"] == "ok" and rec["at"] == "2026-12-24T09:45:00-05:00"
    assert rec["later_run"]["state"] == "failed"
    assert "watchlist_run_record_unsaved" not in cr._LAST_LANE_FAILURE_DETAIL   # kept = saved


def test_a_crashed_first_run_saves_a_failed_record(monkeypatch):
    def _boom(**_k):
        raise RuntimeError("compute boom")
    _rc, _n, saved, _r = _drive(monkeypatch, wle=_boom, strict={})
    rec = wl.decode_run(_row13(saved)[0][1])
    assert rec["state"] == "failed" and rec["ready"] is None


def test_a_failing_success_log_after_a_good_save_is_never_an_unsaved_failure(monkeypatch):
    rc, notified, saved, _r = _drive(monkeypatch, strict={}, log_boom=True)
    assert rc == 0 and notified == [] and len(_row13(saved)) == 1


def test_a_failed_save_reddens_the_lane_without_stopping_it(monkeypatch):
    rc, notified, saved, _r = _drive(monkeypatch, strict={}, save_ok=False)
    assert rc == 1 and len(_row13(saved)) == 1
    d = cr._LAST_LANE_FAILURE_DETAIL
    assert "watchlist_run_record_unsaved" in d and "no email or size reads it yet" in d
    assert notified == [("scan", d)]


def test_an_offline_earlier_read_and_a_not_ok_run_writes_nothing(monkeypatch):
    """The earlier read came back offline (None): it could hide an ok record, so a not-ok run
    must not write (it could downgrade it) and the lane goes red."""
    def _boom(**_k):
        raise RuntimeError("compute boom")
    rc, _n, saved, _r = _drive(monkeypatch, wle=_boom, strict=None)
    assert _row13(saved) == []
    assert rc == 1 and "watchlist_run_record_unsaved" in cr._LAST_LANE_FAILURE_DETAIL


def test_an_ok_run_still_writes_when_the_earlier_read_is_offline(monkeypatch):
    _rc, _n, saved, _r = _drive(monkeypatch, strict=None)
    assert len(_row13(saved)) == 1                      # an ok record cannot downgrade anything


def test_the_second_ok_run_the_10_45_slot_overwrites_the_first(monkeypatch):
    today = cr.datetime.now(cr._ET).date()
    first = wl.build_run(_ok_payload(still_ready=[{"ticker": "OLD", "score": 60.0}]), False,
                         day=today, at_iso="2026-12-24T09:45:00-05:00")
    rc, _n, saved, _r = _drive(
        monkeypatch, strict=_raw(first),
        payload=_ok_payload(still_ready=[{"ticker": "NEW", "score": 70.0}]))
    assert rc == 0
    (_d, text, _row), = _row13(saved)
    rec = wl.decode_run(text)
    assert rec["state"] == "ok" and rec["later_run"] is None
    assert rec["at"] != "2026-12-24T09:45:00-05:00"
    assert [r["ticker"] for r in rec["ready"]] == ["NEW"]          # the new record, not the 09:45 one


@pytest.mark.parametrize("day", [date(2026, 12, 25), date(2026, 12, 26)])   # holiday, Saturday
def test_a_real_calendar_non_trading_day_never_reads_or_writes_the_record(monkeypatch, day):
    from datetime import datetime as _dt
    now = _dt(day.year, day.month, day.day, 9, 45, tzinfo=cr._ET)
    assert _REAL_IS_TRADING_DAY(day) is False                     # the calendar itself, not a mock
    rc, _n, saved, reads = _drive(monkeypatch, strict={}, trading=None, fixed_now=now)
    assert _row13(saved) == [] and reads == []


def test_a_non_trading_day_never_reads_or_writes_the_record(monkeypatch):
    rc, _n, saved, reads = _drive(monkeypatch, strict={}, trading=False)
    assert _row13(saved) == [] and reads == []
    assert rc == 0


def _scan_tree():
    return ast.parse(inspect.getsource(cr._run_scan))


def _parents(tree):
    out = {}
    for node in ast.walk(tree):
        for ch in ast.iter_child_nodes(node):
            out[ch] = node
    return out


def _call_named(tree, attr):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute) and n.func.attr == attr]


def test_the_write_sits_after_the_lane_failures_line_in_its_own_try_on_a_trading_day():
    tree = _scan_tree()
    par = _parents(tree)
    (merge,) = _call_named(tree, "merge_run")
    (lane_fail,) = _call_named(tree, "lane_failures")
    assert lane_fail.lineno < merge.lineno
    # nearest enclosing Try, and it is NOT the one holding compute_watchlist_entries
    node, tries = merge, []
    while node in par:
        node = par[node]
        if isinstance(node, ast.Try):
            tries.append(node)
    assert tries, "merge_run must sit inside a try"
    own = tries[0]
    assert not any(isinstance(n, ast.Name) and n.id == "compute_watchlist_entries"
                   for n in ast.walk(own))
    # that try's handler reddens the lane
    handler_src = "\n".join(ast.unparse(h) for h in own.handlers)
    assert "failures.append" in handler_src and "watchlist_run_record_unsaved" in handler_src
    # and the whole block is guarded by is_trading_day (the `--force` weekend / holiday case)
    guard = par[own]
    assert isinstance(guard, ast.If)
    assert any(isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
               and c.func.id == "is_trading_day" for c in ast.walk(guard.test))


def test_the_write_uses_row_13_merge_run_and_the_strict_read():
    src = inspect.getsource(cr._run_scan)
    assert cr._WATCHLIST_RUN_ROW == 13
    assert "db.load_alert_state_strict(_WATCHLIST_RUN_ROW)" in src
    assert "watchlist_lane.merge_run(" in src
    assert "_WATCHLIST_RUN_ROW)" in src and "db.save_alert_state(" in src
    assert "watchlist_run_record_unsaved" in src


def test_row_13_is_not_reused_by_another_lane():
    rows = {n: v for n, v in vars(cr).items() if n.endswith("_ROW") and isinstance(v, int)}
    assert list(rows.values()).count(13) == 1 and rows["_WATCHLIST_RUN_ROW"] == 13


def test_the_pure_module_has_no_io_clock_or_constants():
    src = inspect.getsource(wl)
    tree = ast.parse(src)
    imports = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    froms = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    # C3a-1 (`decide`) adds the pure session / sort helpers; still no I/O, clock, db, streamlit or
    # constants import
    assert imports == {"json"}
    assert froms <= {"__future__", "datetime", "stock_analyzer", "stock_analyzer.asset_type",
                     "stock_analyzer.market_time"}
    named = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
             and n.module == "stock_analyzer" for a in n.names}
    # ToneFlipCaptionWrongRule (2026-12-28): `tone_freshness.BEAR_RULE` is the bear-day hold's
    # reason; tone_freshness is pure (its own no-clock test) and adds no module `data` doesn't
    # already load through daily_budget
    assert named == {"daily_budget", "group_cap", "session_label", "session_phase",
                     "tone_freshness", "trade_entry_checks"}

"""WatchlistHeldSetIgnoresBroker B1 (design c:/tmp/planner_1230/whsib_spec_v3.md + v3_1 + v3_2):
`stock_analyzer/broker_held.py`, the one held-for-buys rule and the one drift-verdict builder.

Pure tests 1-8 of the spec, the time-context matrix 9-15 (real `decide_drift_banner` + real
excusals, real ET instants) and the impact-equality pin 27. The wiring tests live in
tests/test_broker_held_wiring.py.
"""
import pandas as pd
import pytest

from stock_analyzer import broker_connection as bc
from stock_analyzer import broker_held as bh
from stock_analyzer import broker_qty_check as bq
from stock_analyzer import broker_sync as bs
from stock_analyzer.broker_frame import BROKER_CASH_NOTE
from stock_analyzer.constants import (
    BROKER_DRIFT_SHARE_TOL, BROKER_FRAME_PAIR_MAX_MINUTES, SNAPTRADE_BALANCE_STALE_HOURS,
)

pytestmark = pytest.mark.fast

ET = "America/New_York"


def _et(s):
    """A wall-clock ET string as an aware UTC ISO stamp."""
    return pd.Timestamp(s, tz=ET).tz_convert("UTC").isoformat()


def _hold(pairs):
    return pd.DataFrame([{"Ticker": t, "Shares": s} for t, s in pairs])


def _trades(rows):
    """rows: (ticker, action, shares, ET time, kind)."""
    return pd.DataFrame([
        {"ticker": t, "action": a, "shares": float(s), "price": 100.0,
         "traded_at": _et(ts), "traded_at_time_kind": k}
        for t, a, s, ts, k in rows
    ])


def _snap(positions, captured_et, all_ok=True):
    return {"positions": positions, "captured_at": _et(captured_et), "all_accounts_ok": all_ok}


def _cash(updated_et, as_of_et="__absent__", note=BROKER_CASH_NOTE):
    rec = {"cash_balance": 100.0, "note": note, "updated_at": _et(updated_et)}
    if as_of_et != "__absent__":
        rec["broker_as_of"] = None if as_of_et is None else _et(as_of_et)
    return rec


def _conn(caveat=None):
    return {"caveat": caveat, "state": "flagged" if caveat else "clean", "reasons": []}


def _verdict(snap, holdings, trades=None, conn=None, cash=None, now_et="2026-12-29 11:30"):
    return bh.drift_verdict(snap, holdings, trades, conn, cash, _et(now_et),
                            SNAPTRADE_BALANCE_STALE_HOURS)


def _held(verdict, holdings_names, buys=()):
    tmap = bq.ticker_map(verdict)
    return bh.held_for_buys(list(holdings_names), {t: 1.0 for t in buys}, bh.robinhood_only(tmap))


def _is_held(verdict, name, holdings_names, buys=()):
    h = _held(verdict, holdings_names, buys)["held"]
    return h is not None and name in h


# ── 1. contract ──────────────────────────────────────────────────────────────

def test_contract_unread_and_checked_none_and_rh_only_and_malformed():
    assert bh.robinhood_only(None) is None
    assert bh.robinhood_only("not a map") is None
    assert bh.robinhood_only({}) == frozenset()
    r = bh.held_for_buys(["AAA"], {}, None)
    assert r["held"] == frozenset({"AAA"}) and r["basis"] == "journal_only"
    assert r["robinhood_only"] is None and r["why"] is None
    tmap = {"X": {"case": "rh_only", "rh": 10.0, "book": 0.0, "captured_at": None, "stale": False}}
    rh = bh.robinhood_only(tmap)
    assert rh == frozenset({"X"})
    r = bh.held_for_buys(["AAA"], {}, rh)
    assert r["held"] == frozenset({"AAA", "X"}) and r["robinhood_only"] == frozenset({"X"})
    assert r["basis"] == "journal_plus_robinhood"


def test_unread_inputs_make_held_none_with_a_why_never_the_robinhood_leg():
    rh = frozenset({"X"})
    assert bh.held_for_buys(None, {}, rh) == {
        "held": None, "robinhood_only": None, "basis": None, "n_journal": None,
        "n_today": None, "why": "holdings_unread"}
    assert bh.held_for_buys(["AAA"], None, rh)["why"] == "trades_unread"
    # the journal was read but a row can't be totalled: its own cause (never "couldn't be read")
    assert bh.held_for_buys(["AAA"], None, rh, rows_unreadable=True)["why"] == "trades_row_unreadable"
    assert bh.held_for_buys(["AAA"], {}, rh, rows_unreadable=True)["held"] == frozenset({"AAA", "X"})
    assert bh.held_for_buys(["AAA", float("nan")], {}, rh)["why"] == "bad_ticker"
    assert bh.held_for_buys(["AAA"], {"BBB": 1.0, 3: 1.0}, rh)["why"] == "bad_ticker"
    # a pandas Index is not a collection the lane accepts (lane_held_set's rule)
    assert bh.held_for_buys(pd.Index(["AAA"]), {}, rh)["why"] == "holdings_unread"
    # both unread: holdings first
    assert bh.held_for_buys(None, None, rh)["why"] == "holdings_unread"
    # an unread Robinhood leg never makes held None
    assert bh.held_for_buys(["AAA"], {}, None)["held"] == frozenset({"AAA"})


def test_names_are_stripped_and_upper_cased_and_blanks_dropped():
    r = bh.held_for_buys([" aaa ", ""], {"bbb": 5.0}, frozenset({" x "}))
    assert r["held"] == frozenset({"AAA", "BBB", "X"})
    assert r["n_journal"] == 1 and r["n_today"] == 1 and r["robinhood_only"] == frozenset({"X"})


# ── 2. the reverse direction: the journal holds it, Robinhood doesn't ────────

@pytest.mark.parametrize("rh_shares", [None, 4.0, 12.0])
def test_journal_held_name_stays_held_whatever_robinhood_shows(rh_shares):
    positions = {"AAA": 5.0} if rh_shares is None else {"AAA": 5.0, "X": rh_shares}
    v = _verdict(_snap(positions, "2026-12-29 11:15"), _hold([("AAA", 5.0), ("X", 8.0)]))
    assert bq.ticker_map(v)["X"]["case"] in ("rh_none", "rh_less", "rh_more")
    assert _is_held(v, "X", ["AAA", "X"])


# ── 3. invariants ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("holdings,buys,rh", [
    (["AAA"], [], frozenset({"X", "BRK.B", "BRK-B"})),
    (["AAA", "X"], ["BBB"], frozenset({"X", "Y"})),
    ([], ["CCC"], frozenset()),
    (["AAA"], ["AAA"], None),
])
def test_held_is_a_union_with_the_robinhood_names_only_added(holdings, buys, rh):
    r = bh.held_for_buys(holdings, {t: 1.0 for t in buys}, rh)
    base = {t for t in holdings} | set(buys)
    assert r["held"] >= base
    assert r["held"] - base <= (rh or frozenset())
    assert r["n_journal"] + r["n_today"] == len(base)


# ── 4. agreement with F-323 ──────────────────────────────────────────────────

_POS = {"AAA": 5.0, "X": 10.0}


@pytest.mark.parametrize("all_ok", [True, False])
@pytest.mark.parametrize("positions,holdings,state", [
    ({"AAA": 5.0}, [("AAA", 5.0)], "clean"),
    ({"AAA": 5.0, "X": 10.0}, [("AAA", 5.0)], "drift"),
])
def test_robinhood_only_equals_the_f323_unprotected_names(all_ok, positions, holdings, state):
    v = _verdict(_snap(positions, "2026-12-29 11:15", all_ok=all_ok), _hold(holdings))
    tmap = bq.ticker_map(v)
    rh = bh.robinhood_only(tmap)
    if tmap is None:                  # a clean read over an unanswered account is not checked
        assert rh is None and bq.unprotected(tmap) == []
        return
    assert {t for t in rh if "." not in t and "-" not in t} == {u["ticker"] for u in bq.unprotected(tmap)}
    assert (rh == frozenset({"X"})) == (state == "drift")


def test_a_drift_over_an_unanswered_account_still_holds_the_name():
    v = _verdict(_snap(_POS, "2026-12-29 11:15", all_ok=False), _hold([("AAA", 5.0)]))
    assert v["state"] == "drift" and _is_held(v, "X", ["AAA"])


@pytest.mark.parametrize("snap,holdings", [
    (None, [("AAA", 5.0)]),                                              # no snapshot
    ({"positions": None, "captured_at": _et("2026-12-29 11:15")}, [("AAA", 5.0)]),
    (_snap({"AAA": 5.0}, "2026-12-29 11:15"), []),                       # no_holdings
])
def test_unknown_and_no_holdings_verdicts_leave_the_leg_unread(snap, holdings):
    v = _verdict(snap, _hold(holdings) if holdings else _hold([]))
    assert bq.ticker_map(v) is None and bh.robinhood_only(bq.ticker_map(v)) is None


# ── 5. aliases ───────────────────────────────────────────────────────────────

def test_aliases_both_ways_and_a_plain_name_maps_to_itself():
    assert bh.alias("BRK.B") == "BRK-B" and bh.alias("brk-b") == "BRK.B"
    assert bh.alias("AAPL") == "AAPL" and bh.alias("") == ""
    for spelling in ("BRK.B", "BRK-B"):
        tmap = {spelling: {"case": "rh_only", "rh": 3.0, "book": 0.0, "captured_at": None,
                           "stale": False}}
        assert bh.robinhood_only(tmap) == frozenset({"BRK.B", "BRK-B"})
    plain = {"AAPL": {"case": "rh_only", "rh": 3.0, "book": 0.0, "captured_at": None, "stale": False}}
    assert bh.robinhood_only(plain) == frozenset({"AAPL"})


def test_entry_any_finds_the_other_spelling_and_entry_for_stays_exact():
    tmap = {"BRK.B": {"case": "rh_only", "rh": 3.0, "book": 0.0, "captured_at": None, "stale": False}}
    assert bq.entry_for(tmap, "BRK-B") is None
    assert bh.entry_any(tmap, "BRK-B") is tmap["BRK.B"]
    assert bh.entry_any(tmap, "BRK.B") is tmap["BRK.B"]
    assert bh.entry_any(tmap, "AAPL") is None and bh.entry_any(None, "BRK-B") is None
    rev = {"BRK-B": tmap["BRK.B"]}
    assert bh.entry_any(rev, "BRK.B") is rev["BRK-B"]


# ── 6. dust ──────────────────────────────────────────────────────────────────

def test_a_fractional_dust_row_is_held_pinned():
    v = _verdict(_snap({"AAA": 5.0, "X": 0.0003}, "2026-12-29 11:15"), _hold([("AAA", 5.0)]))
    assert _is_held(v, "X", ["AAA"])


# ── 7. anchor and excusal (R2-1) ─────────────────────────────────────────────

CAP = "2026-12-29 11:15"            # Tue, EST
FROZEN = "2026-12-28 09:00"         # Mon, the primary account's frozen holdings stamp


def _flagged_cash(updated="2026-12-29 11:15", as_of=FROZEN, note=BROKER_CASH_NOTE):
    return _cash(updated, as_of, note=note)


def _7_fixture(trades, caveat="stale", cash="__default__", holdings=None, positions=None):
    cash = _flagged_cash() if cash == "__default__" else cash
    return _verdict(_snap(positions or {"AAA": 5.0, "X": 10.0}, CAP),
                    _hold(holdings or [("AAA", 5.0)]), trades, _conn(caveat), cash)


def test_7a_flagged_sold_and_logged_after_the_freeze_clears_the_name():
    trades = _trades([("X", "SELL", 10, "2026-12-28 14:00", "fill")])
    v = _7_fixture(trades)
    assert v["anchor_kind"] == "primary_refresh" and v["positions_as_of"] == _et(FROZEN)
    assert bq.unprotected(bq.ticker_map(v)) == []
    assert not _is_held(v, "X", ["AAA"])
    # the same case unflagged anchors on the capture, so the sale reads "before the sync"
    v2 = _7_fixture(trades, caveat=None)
    assert v2["anchor_kind"] == "capture" and _is_held(v2, "X", ["AAA"])
    assert [u["ticker"] for u in bq.unprotected(bq.ticker_map(v2))] == ["X"]


def test_7a2_an_auxiliary_only_lag_never_excuses_a_real_gap():
    """caveat 'stale' raised by an auxiliary account while the primary stamp is 2 minutes before the
    capture: the anchor is the primary stamp, so a Monday trade is BEFORE it and excuses nothing."""
    trades = _trades([("X", "SELL", 3, "2026-12-28 14:00", "fill")])
    v = _7_fixture(trades, cash=_flagged_cash(as_of="2026-12-29 11:13"))
    assert v["anchor_kind"] == "primary_refresh"
    assert _is_held(v, "X", ["AAA"])
    # equal stamps are not "before": kind capture
    v2 = _7_fixture(trades, cash=_flagged_cash(as_of=CAP))
    assert v2["anchor_kind"] == "capture"


def test_7b_unflagged_equals_heads_drift_excuses_exactly():
    trades = _trades([("X", "SELL", 10, "2026-12-29 11:20", "fill"),
                      ("AAA", "BUY", 1, "2026-12-29 09:00", "recorded")])
    snap = _snap({"AAA": 5.0, "X": 10.0}, CAP)
    anc = bh.anchor(snap["captured_at"], _conn(None), _flagged_cash(), BROKER_FRAME_PAIR_MAX_MINUTES)
    assert anc["kind"] == "capture" and anc["at"] == pd.Timestamp(snap["captured_at"])
    assert bh.excuses(trades, anc) == bs.drift_excuses(trades, snap["captured_at"])


def test_7c_flagged_prefreeze_unlogged_buy_is_still_held():
    v = _7_fixture(None, caveat="disabled", positions={"AAA": 5.0, "Y": 4.0})
    assert v["anchor_kind"] == "primary_refresh" and _is_held(v, "Y", ["AAA"])


def _cap_plus(minutes):
    """CAP shifted by `minutes` (a CAP-relative stamp: the boundaries derive from the constant)."""
    return (pd.Timestamp(CAP) + pd.Timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M")


_PAIR = BROKER_FRAME_PAIR_MAX_MINUTES


@pytest.mark.parametrize("cash,kind", [
    (_cash("2026-12-29 11:15", None), "capture"),                          # broker_as_of NULL
    (_cash("2026-12-29 11:15"), "capture"),                                # key absent (legacy)
    ({**_cash("2026-12-29 11:15"), "broker_as_of": "garbage"}, "capture"),  # unreadable
    ({**_cash("2026-12-29 11:15"), "broker_as_of": "2026-12-28"}, "capture"),   # a bare date
    (_cash("2026-12-29 11:15", FROZEN, note="entered by hand"), "capture"),     # a hand cash note
    (_cash(_cap_plus(_PAIR + 1), FROZEN), "capture"),                      # one minute past: unpaired
    (_cash(_cap_plus(-_PAIR - 1), FROZEN), "capture"),                     # the other way
    (_cash(_cap_plus(_PAIR), FROZEN), "primary_refresh"),                  # exactly the limit: inclusive
    (_cash(_cap_plus(-_PAIR), FROZEN), "primary_refresh"),
    (None, "capture"), ({}, "capture"), ("junk", "capture"),
])
def test_7d_pairing_and_the_stamp_decide_the_anchor_kind(cash, kind):
    a = bh.anchor(_et(CAP), _conn("stale"), cash, BROKER_FRAME_PAIR_MAX_MINUTES)
    assert a["kind"] == kind
    assert (a["at"] == pd.Timestamp(_et(FROZEN))) == (kind == "primary_refresh")


@pytest.mark.parametrize("conn", [None, {}, _conn(None), {"caveat": "other"},
                                  {"state": "unknown", "caveat": None, "reasons": ["row_missing"]}])
def test_7e_an_unknown_or_unflagged_connection_anchors_on_the_capture(conn):
    a = bh.anchor(_et(CAP), conn, _flagged_cash(), BROKER_FRAME_PAIR_MAX_MINUTES)
    assert a["kind"] == "capture" and a["at"] == pd.Timestamp(_et(CAP))


def test_7e_an_unparseable_capture_has_no_anchor():
    assert bh.anchor("not a time", _conn("stale"), _flagged_cash(), 10) == {"at": None, "kind": "capture"}
    assert bh.anchor(None, _conn("stale"), _flagged_cash(), 10) == {"at": None, "kind": "capture"}
    assert bh.excuses(_trades([("X", "BUY", 1, CAP, "fill")]), {"at": None, "kind": "capture"}) == {
        "certain": [], "untimed": {}}


def test_7f_a_prefreeze_mismatch_stays_visible_after_a_postfreeze_buy():
    """journal 10, Robinhood 8 (an unlogged pre-freeze partial sale), then a logged post-freeze BUY of
    5 -> journal 15, gap 7 is not the net +5: not excused, the 'Robinhood showed fewer' line stays."""
    trades = _trades([("X", "BUY", 5, "2026-12-28 14:00", "fill")])
    v = _7_fixture(trades, holdings=[("AAA", 5.0), ("X", 15.0)], positions={"AAA": 5.0, "X": 8.0})
    assert v["anchor_kind"] == "primary_refresh" and v["state"] == "drift"
    e = bq.ticker_map(v)["X"]
    assert e["case"] == "rh_less" and e["rh"] == 8.0 and e["book"] == 15.0
    assert "fewer" in bq.card_line(e, "X", "stop_breach", has_size=True)


def test_7g_a_split_after_the_anchor_is_certain_and_excused_outright():
    trades = _trades([("X", "SPLIT", 20, "2026-12-28 14:00", "fill")])
    anc = bh.anchor(_et(CAP), _conn("stale"), _flagged_cash(), 10)
    assert bh.excuses(trades, anc) == {"certain": ["X"], "untimed": {}}
    v = _7_fixture(trades, holdings=[("AAA", 5.0), ("X", 20.0)])
    assert v["state"] == "awaiting_sync" and "X" in v["awaiting_sync"]


def test_7h_tolerance_is_the_existing_constant_both_sides():
    trades = _trades([("X", "BUY", 5, "2026-12-28 14:00", "fill")])
    inside = _7_fixture(trades, holdings=[("AAA", 5.0), ("X", 15.0 + BROKER_DRIFT_SHARE_TOL * 0.9)])
    assert inside["state"] == "awaiting_sync" and "X" in inside["awaiting_untimed"]
    outside = _7_fixture(trades, holdings=[("AAA", 5.0), ("X", 15.0 + BROKER_DRIFT_SHARE_TOL * 2)])
    assert outside["state"] == "drift"


def test_7i_caveat_drift_stays_monotonic_through_the_builder():
    clean = _verdict(_snap({"AAA": 5.0}, CAP), _hold([("AAA", 5.0)]), None, _conn("stale"),
                     _flagged_cash(), now_et="2026-12-29 11:30")
    assert clean["state"] == "stale_clean" and clean["reason"] == "connection_flagged"
    assert clean["connection"]["caveat"] == "stale"
    drift = _7_fixture(None)
    assert drift["state"] == "drift" and drift["connection"]["caveat"] == "stale"
    # a flagged connection never turns a drift into a clean read
    assert bq.ticker_map(drift)["X"]["case"] == "rh_only"


def test_the_builder_never_raises_and_says_unknown():
    out = bh.drift_verdict(_snap({"AAA": 5.0}, CAP), "not a frame", object(), _conn("stale"),
                           _flagged_cash(), _et("2026-12-29 11:30"), 25)
    assert out == {"state": "unknown", "reason": "check_failed", "positions_as_of": None,
                   "anchor_kind": "capture"}
    # an unreadable clock / stale-hours falls back to the plain verdict on the capture anchor
    out = bh.drift_verdict(_snap({"AAA": 5.0}, CAP), _hold([("AAA", 5.0)]), None, None, None, None, "x")
    assert out["state"] == "stale_clean" and out["anchor_kind"] == "capture"
    assert out["positions_as_of"] == "2026-12-29T16:15:00+00:00"


# ── 8. wording ───────────────────────────────────────────────────────────────

def _tmap_x(captured=None, stale=False, rh=10.0):
    return {"X": {"case": "rh_only", "rh": rh, "book": 0.0,
                  "captured_at": _et("2026-12-29 11:15") if captured is None else captured,
                  "stale": stale}}


def test_8_f323_line_carries_the_no_buy_or_add_clause_and_keeps_the_old_pin_substring():
    # WatchlistHeldSetIgnoresBroker A1: Home's Grow Today now reads the held set, so the line says
    # the name gets no buy or add call (the exact sentence is pinned in test_whsib_a1_clause.py)
    (line,) = bq.unprotected_lines(_tmap_x())
    assert line == (
        "⚠️ Not protected: Robinhood showed 10 shares of X at Tue Dec 29, 11:15 AM ET that your "
        "journal doesn't have, so no stop, deterioration or risk-off check runs on those shares, "
        "and X gets no buy or add call. Log the buy in 📒 Trade Journal.")
    assert "no stop, deterioration or risk-off check runs on those shares" in line
    assert "gets no buy or add call" in line


def test_8_page_lines_exact_and_the_as_of_words():
    t = _tmap_x()
    assert bh.page_line("X", t) == (
        "X: not a new buy. Robinhood showed 10 shares of X (at Tue Dec 29, 11:15 AM ET) that your "
        "journal doesn't have. Log the buy in 📒 Trade Journal; its add, stop and sell calls start then.")
    assert bh.page_line("X", t, mode="analysis") == (
        "🔍 No add decision: Robinhood showed 10 shares of X (at Tue Dec 29, 11:15 AM ET) that your "
        "journal doesn't have. Log the buy in 📒 Trade Journal first.")
    pa = _et(FROZEN)
    assert bh.page_line("X", t, positions_as_of=pa, anchor_kind="primary_refresh") == (
        "X: not a new buy. Robinhood showed 10 shares of X (SnapTrade's last Robinhood refresh, "
        "Mon Dec 28, 9:00 AM ET) that your journal doesn't have. Log the buy in 📒 Trade Journal; "
        "its add, stop and sell calls start then.")
    stale = bh.page_line("X", _tmap_x(stale=True))
    assert "(at Tue Dec 29, 11:15 AM ET (not re-checked since))" in stale
    # never "today" / "this morning" about the snapshot; plain text
    for s in (bh.page_line("X", t), bh.page_line("X", t, mode="analysis")):
        assert "today" not in s and "this morning" not in s and "$" not in s and "**" not in s
    # a name that is not Robinhood-only, an empty map, a None map: no line
    assert bh.page_line("AAA", t) is None and bh.page_line("X", {}) is None
    assert bh.page_line("X", None) is None
    both = {"X": {**t["X"], "case": "rh_less"}}
    assert bh.page_line("X", both) is None


def test_8_email_line_exact_primary_wording_and_alias_spelling():
    t = _tmap_x()
    (line,) = bh.email_lines(["X"], t)
    assert line == (
        "Not a new buy: X. Robinhood showed 10 shares (at Tue Dec 29, 11:15 AM ET) that your journal "
        "doesn't have. Log the buy in 📒 Trade Journal; its add, stop and sell calls start then.")
    assert "add, stop and sell calls" in line
    (p,) = bh.email_lines(["X"], t, positions_as_of=_et(FROZEN))
    assert "(SnapTrade's last Robinhood refresh, Mon Dec 28, 9:00 AM ET)" in p
    # Robinhood's spelling BRK.B, the candidate's BRK-B: the line carries the candidate's spelling
    # and Robinhood's count, and the reverse direction works too
    t2 = {"BRK.B": {**_tmap_x()["X"], "rh": 3.0}}
    (a,) = bh.email_lines(["BRK-B"], t2)
    assert a.startswith("Not a new buy: BRK-B. Robinhood showed 3 shares")
    assert bh.page_line("BRK-B", t2).startswith("BRK-B: not a new buy. Robinhood showed 3 shares of BRK-B")
    t3 = {"BRK-B": {**_tmap_x()["X"], "rh": 3.0}}
    assert bh.email_lines(["BRK.B"], t3)[0].startswith("Not a new buy: BRK.B.")
    # a name with no entry, a malformed map: nothing
    assert bh.email_lines(["ZZZ"], t) == [] and bh.email_lines(["X"], None) == []
    assert bh.email_lines(None, t) == []


def test_8_counts_go_through_the_callers_fmt_and_a_mask_hides_them():
    t = _tmap_x(rh=1.0)
    mask = lambda n: "•••"          # noqa: E731
    (line,) = bh.email_lines(["X"], t, fmt=mask)
    assert "•••" in line and "1 share" not in line and "shares (" in line   # a masked 1 stays plural
    assert "•••" in bh.page_line("X", t, fmt=mask)
    assert "•••" in bq.unprotected_lines(t, fmt=mask)[0]
    assert "10" not in bh.page_line("X", _tmap_x(), fmt=mask)


def test_8_grow_hold_lines_exact_and_merge_a_not_today_hold():
    assert bh.grow_hold("bad_ticker")["banner"] == (
        "🔍 No new buy or add today: a holdings row has no readable ticker, so the app can't tell "
        "which names you already hold. Fix that row in 📒 Trade Journal.")
    assert bh.grow_hold("holdings_unread")["banner"] == (
        "🔍 No new buy or add today: your holdings couldn't be read.")
    assert bh.grow_hold("trades_unread")["banner"] == (
        "🔍 No new buy or add today: your trade journal couldn't be read, so the app can't tell "
        "which names you bought today.")
    assert bh.grow_hold("trades_row_unreadable")["banner"] == (
        "🔍 No new buy or add today: a trade in your journal has no readable date, share count or "
        "price, so the app can't tell which names you bought today. Fix that row in 📒 Trade Journal.")
    assert bh.grow_hold("trades_row_unreadable")["held_why"] == "trades_row_unreadable"
    h = bh.grow_hold("bad_ticker")
    assert h["check"] == "held_unread" and h["held_why"] == "bad_ticker"
    assert h["clears_when"] == "when that holdings row is fixed"
    assert bh.grow_hold("nonsense")["held_why"] == "holdings_unread"
    merged = bh.grow_hold("holdings_unread", tone_hold={
        "check": "tone_not_today", "clears_when": "after the open", "session": "2026-12-29",
        "phase": "pre_open"})
    assert merged["session"] == "2026-12-29" and merged["phase"] == "pre_open"
    assert merged["clears_when"] == "when your holdings can be read again, and after the open"
    assert merged["banner"].startswith("🔍 No new buy or add today: your holdings couldn't be read. ")
    for k in ("check", "reason", "clears_when", "banner"):
        assert isinstance(merged[k], str) and "**" not in merged[k]


def test_email_names_are_only_candidates_the_robinhood_leg_removed():
    held = bh.held_for_buys(["AAA"], {"BBB": 1.0}, frozenset({"X", "Y", "BBB", "AAA"}))
    assert held["robinhood_only"] == frozenset({"X", "Y"})
    assert bh.email_names(["x", "Z", "AAA", "BBB", "X", "Y"], held) == ["X", "Y"]
    assert bh.email_names(["Y"], held, journal_held={"Y"}) == []
    assert bh.email_names(["X"], bh.held_for_buys(["AAA"], {}, None)) == []
    assert bh.email_names(["X"], bh.held_for_buys(None, {}, frozenset({"X"}))) == []
    assert bh.email_names(None, held) == [] and bh.email_names(["X"], None) == []


def test_log_line_shapes_and_never_an_id():
    held = bh.held_for_buys(["AAA", "BBB"], {}, frozenset({"X"}))
    v = {"anchor_kind": "primary_refresh", "positions_as_of": _et(FROZEN)}
    assert bh.log_line(held, v, {"caveat": "stale"}) == (
        "held for buys: journal 2 + today 0 + Robinhood-only 1 (X) "
        "anchor=primary_refresh Mon Dec 28, 9:00 AM ET [connection: stale]")
    assert bh.log_line(held, {"anchor_kind": "capture", "positions_as_of": _et(CAP)}, None) == (
        "held for buys: journal 2 + today 0 + Robinhood-only 1 (X) anchor=capture Tue Dec 29, 11:15 AM ET")
    assert bh.log_line(bh.held_for_buys(["AAA"], {}, None), None, None) == "Robinhood unread: journal only"
    assert bh.log_line(bh.held_for_buys(None, {}, None), None, None) == "held for buys: unread (holdings_unread)"
    both = bh.held_for_buys(["AAA"], {}, bh.robinhood_only(
        {"BRK.B": _tmap_x()["X"]}))
    assert "Robinhood-only 1 (BRK-B)" in bh.log_line(both, None, None)
    assert bh.footer_as_of(v) == _et(FROZEN)
    assert bh.footer_as_of({"anchor_kind": "capture", "positions_as_of": _et(CAP)}) is None


def test_held_known_for_tags_only():
    assert bh.held_known(["aaa"], frozenset({"X"})) == frozenset({"AAA", "X"})
    assert bh.held_known(["AAA"], None) == frozenset({"AAA"})
    assert bh.held_known(None, frozenset({"X"})) is None
    assert bh.held_known(["AAA", float("nan")], None) is None


# ── 9-15. time-context matrix (real excusals, real ET instants) ──────────────

def _day_held(now_et, captured_et, positions, holdings, trades=None, name="X"):
    v = _verdict(_snap(positions, captured_et), _hold(holdings), trades, now_et=now_et)
    return _is_held(v, name, [t for t, _ in holdings]), v


_BOOK = [("AAA", 5.0)]
_WITH_X = {"AAA": 5.0, "X": 10.0}
_NO_X = {"AAA": 5.0}


def test_9_est_buy_before_the_sync():
    # Monday 16:15 snapshot has no X; X is bought at Robinhood Tuesday 09:31 and not logged
    held, _ = _day_held("2026-12-29 09:45", "2026-12-28 16:15", _NO_X, _BOOK)
    assert not held                                             # (a) the inherent residual
    held, _ = _day_held("2026-12-29 11:30", "2026-12-29 11:15", _WITH_X, _BOOK)
    assert held                                                 # (b) the 11:15 capture has it
    held, _ = _day_held("2026-12-30 09:45", "2026-12-29 16:15", _WITH_X, _BOOK)
    assert held                                                 # (c) next morning


def test_10_edt_sync_at_1215_and_the_shrink_pin():
    d, caps = "2026-06-16", None
    before, _ = _day_held(f"{d} 10:45", "2026-06-15 17:15", _NO_X, _BOOK)
    mid, _ = _day_held(f"{d} 11:30", "2026-06-15 17:15", _NO_X, _BOOK)
    after, _ = _day_held(f"{d} 12:30", f"{d} 12:15", _WITH_X, _BOOK)
    assert (before, mid, after) == (False, False, True)
    # the shrink: a name offered at 11:30 is gone from the candidate set at 12:30 (the module side;
    # the re-send is MorningEmailShrinkResend's)
    pool = ["X", "AAB"]
    h_mid = bh.held_for_buys(["AAA"], {}, bh.robinhood_only(None))["held"]
    h_after = bh.held_for_buys(["AAA"], {}, frozenset({"X"}))["held"]
    assert [t for t in pool if t not in h_mid] == ["X", "AAB"]
    assert [t for t in pool if t not in h_after] == ["AAB"]


def test_11_weekend_and_holiday_visits():
    assert _day_held("2026-12-27 14:00", "2026-12-26 16:15", _WITH_X, _BOOK)[0]     # Sat snap, Sun
    held, v = _day_held("2026-12-28 09:45", "2026-12-25 16:15", _WITH_X, _BOOK)      # Fri snap, Mon
    assert held and v["is_stale"] is True
    assert _day_held("2026-12-25 10:00", "2026-12-24 16:15", _WITH_X, _BOOK)[0]     # Thu snap, holiday


def test_12_a_26_hour_old_snapshot_still_holds_the_name():
    held, v = _day_held("2026-12-30 18:15", "2026-12-29 16:15", _WITH_X, _BOOK)
    assert held and v["is_stale"] is True


def test_13_dst_change_day_before_and_after_the_capture():
    cap = "2027-03-15 12:15"       # Monday, EDT
    sell = lambda at: _trades([("X", "SELL", 10, at, "fill")])    # noqa: E731
    assert _day_held("2027-03-15 12:30", cap, _WITH_X, _BOOK, sell("2027-03-15 12:05"))[0]
    assert not _day_held("2027-03-15 12:30", cap, _WITH_X, _BOOK, sell("2027-03-15 12:20"))[0]
    # FLAGGED variant: the primary stamp is Friday (EST), the sale is Monday 10:00 EDT, after it
    v = bh.drift_verdict(
        _snap(_WITH_X, cap), _hold(_BOOK), sell("2027-03-15 10:00"), _conn("stale"),
        _cash("2027-03-15 12:15", "2027-03-12 16:00"), _et("2027-03-15 12:30"), SNAPTRADE_BALANCE_STALE_HOURS)
    assert v["anchor_kind"] == "primary_refresh" and v["positions_as_of"] == _et("2027-03-12 16:00")
    assert not _is_held(v, "X", ["AAA"])


def test_14a_a_buy_logged_a_day_late_is_held_via_robinhood_then_the_journal():
    snap = _snap({"AAA": 5.0, "X": 5.0}, "2026-12-29 11:15")
    v = _verdict(snap, _hold(_BOOK), None, now_et="2026-12-29 12:30")      # not logged yet
    assert _is_held(v, "X", ["AAA"])
    # logged Tue 13:00, dated Monday: the journal holds it and the snapshot agrees
    v = _verdict(snap, _hold(_BOOK + [("X", 5.0)]), _trades([("X", "BUY", 5, "2026-12-28 15:00", "fill")]),
                 now_et="2026-12-29 13:05")
    assert bq.ticker_map(v) == {} and _is_held(v, "X", ["AAA", "X"])


def test_14b_a_sell_journaled_late_is_held_until_the_log_then_eligible():
    snap = _snap(_NO_X, "2026-12-29 11:15")                # Robinhood sold X on Monday: not in the snapshot
    v = _verdict(snap, _hold(_BOOK + [("X", 5.0)]), None, now_et="2026-12-29 12:00")
    assert bq.ticker_map(v)["X"]["case"] == "rh_none" and _is_held(v, "X", ["AAA", "X"])
    v = _verdict(snap, _hold(_BOOK), _trades([("X", "SELL", 5, "2026-12-28 15:00", "fill")]),
                 now_et="2026-12-29 13:05")
    assert not _is_held(v, "X", ["AAA"])


def test_14c_a_sell_logged_after_the_capture_is_excused():
    snap = _snap(_WITH_X, "2026-12-29 11:15")
    v = _verdict(snap, _hold(_BOOK), _trades([("X", "SELL", 10, "2026-12-29 11:40", "fill")]),
                 now_et="2026-12-29 12:00")
    assert not _is_held(v, "X", ["AAA"])


def test_14d_an_untimed_sell_whose_net_is_not_the_gap_stays_held():
    snap = _snap(_WITH_X, "2026-12-29 11:15")
    sale = _trades([("X", "SELL", 7, "2026-12-29 11:40", "recorded")])    # no fill time: untimed
    v = _verdict(snap, _hold(_BOOK), sale, now_et="2026-12-29 12:00")
    assert _is_held(v, "X", ["AAA"])
    full = _trades([("X", "SELL", 10, "2026-12-29 11:40", "recorded")])
    assert not _is_held(_verdict(snap, _hold(_BOOK), full, now_et="2026-12-29 12:00"), "X", ["AAA"])


def test_15_after_hours():
    assert _day_held("2026-12-29 18:00", "2026-12-29 16:15", _WITH_X, _BOOK)[0]


# ── 27. impact equality (R2-2) ───────────────────────────────────────────────

def test_27_unflagged_verdict_equals_heads_with_a_price_map():
    snap = _snap({"AAA": 5.0, "X": 10.0, "Y": 4.0}, CAP)
    hold = _hold([("AAA", 5.0), ("Y", 6.0)])
    px = {"AAA": 100.0, "X": 50.0, "Y": 20.0}
    trades = _trades([("Z", "BUY", 1, "2026-12-29 11:20", "fill")])
    now = _et("2026-12-29 11:30")
    ex = bs.drift_excuses(trades, snap["captured_at"])
    head = bs.decide_drift_banner(snap, hold, now, SNAPTRADE_BALANCE_STALE_HOURS, price_map=px,
                                  recent_trade_tickers=ex["certain"], untimed_trade_shares=ex["untimed"])
    head = bc.caveat_drift(head, _conn(None))
    got = bh.drift_verdict(snap, hold, trades, _conn(None), _flagged_cash(), now,
                           SNAPTRADE_BALANCE_STALE_HOURS, price_map=px)
    assert got["impact"] == head["impact"] and head["impact"]["overstated"] > 0
    assert {k: v for k, v in got.items() if k not in ("positions_as_of", "anchor_kind")} == head
    assert got["anchor_kind"] == "capture" and got["positions_as_of"] == snap["captured_at"]
    # flagged over the same inputs keeps the same impact (only excusals move)
    got2 = bh.drift_verdict(snap, hold, None, _conn("stale"), _flagged_cash(), now,
                            SNAPTRADE_BALANCE_STALE_HOURS, price_map=px)
    assert got2["impact"] == head["impact"]


def test_the_module_is_pure_no_streamlit_no_db_no_clock():
    import ast
    import pathlib
    src = pathlib.Path(bh.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            imported |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module:
            imported.add(n.module.split(".")[0])
    assert not imported & {"streamlit", "requests", "datetime", "time"}
    assert "db" not in {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                        for a in n.names}
    assert "utcnow" not in src and ".now(" not in src and "today(" not in src

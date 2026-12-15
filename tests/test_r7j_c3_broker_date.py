"""R7J C3: a broker-prefilled trade is saved on the fill date, never today
(docs/plans/r7j-overnight-fill.md section 4, C3).

Pending Imports hands the Trade Journal a `log_prefill` built by the pure decision
(`pending_import_verdict.decide_pending_imports`, through `fill_session.
prefill_date_fields`); the Trade Journal's date comes from `fill_session.
broker_entry_date` (a locked fill date, or a required pick), and the banner's date
sentence is `fill_session.broker_banner_date_text`. app.py is wiring only, so the
wiring tests read its text.
"""
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import fill_session as fs
from stock_analyzer import pending_import_verdict as pv
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast

_COLS = ["id", "ticker", "action", "shares", "price", "traded_at", "broker_txn_id", "notes"]


def et(y, mo, d, h=0, mi=0, s=0):
    return ET.localize(datetime(y, mo, d, h, mi, s))


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def frame(*rows):
    return pd.DataFrame(list(rows), columns=_COLS)


def prow(pid, txn, tk, act, sh, px, placed, executed=None):
    row = {"id": pid, "snaptrade_txn_id": txn, "ticker": tk, "action": act, "shares": sh,
           "price": round(px, 2), "trade_date": placed.astimezone(ET).date().isoformat(),
           "raw_json": {"price": px, "trade_date": iso(placed)}, "status": "pending"}
    if executed is not None:
        row["executed_at"] = iso(executed)
    return row


def decide(pending, journal_rows=(), now=None, journal=True):
    now = now or et(2026, 12, 8, 12)
    j = frame(*journal_rows) if journal else None
    return pv.decide_pending_imports(pending, j, pending, now, now)


AAPL = prow(1, "A1", "AAPL", "SELL", 4, 345.0, et(2026, 12, 3, 22, 14), et(2026, 12, 4, 0, 6))
ANT = prow(2, "N1", "ANT", "BUY", 1, 83.0, et(2026, 11, 18, 18, 33))
ANT_NOW = et(2026, 11, 24, 12)


# ── Pending Imports: log_prefill ─────────────────────────────────────────────

def test_known_fill_row_gets_a_locked_fill_date_prefill():
    r = decide([AAPL])["rows"][0]
    assert r["log_enabled"] is True
    p = r["log_prefill"]
    assert p == {"ticker": "AAPL", "action": "SELL", "shares": 4, "price": 345.0,
                 "trade_date": date(2026, 12, 4), "date_choices": (date(2026, 12, 4),),
                 "date_basis": "executed", "log_block_reason": "",
                 "executed_at": AAPL["executed_at"], "placed": date(2026, 12, 3),
                 "placed_at": et(2026, 12, 3, 22, 14).astimezone(timezone.utc),
                 "snaptrade_txn_id": "A1", "pending_id": 1}
    assert fs.broker_entry_date(p) == date(2026, 12, 4)       # not the placement date, 12-03


def test_after_close_fallback_row_asks_for_a_pick():
    r = decide([ANT], now=ANT_NOW)["rows"][0]
    assert r["log_enabled"] is True and r["log_disabled_reason"] == ""
    p = r["log_prefill"]
    assert p["trade_date"] is None and p["date_choices"] == (date(2026, 11, 18), date(2026, 11, 19))
    assert p["date_basis"] == "placed" and p["executed_at"] is None
    assert fs.broker_entry_date(p) is None
    assert fs.broker_entry_date(p, date(2026, 11, 19)) == date(2026, 11, 19)


def test_same_session_fallback_row_locks_the_placement_session():
    row = prow(3, "S1", "X", "BUY", 5, 100.0, et(2026, 12, 2, 11))
    p = decide([row])["rows"][0]["log_prefill"]
    assert p["trade_date"] == date(2026, 12, 2) and p["date_choices"] == (date(2026, 12, 2),)
    assert p["date_basis"] == "placed"


def test_a_fill_date_after_today_turns_log_off_with_the_reason():
    placed, ex = et(2026, 12, 4, 20, 55), et(2026, 12, 4, 21, 0)       # Friday 21:00 counts as Monday
    row = prow(4, "F1", "X", "BUY", 5, 100.0, placed, ex)
    now = et(2026, 12, 4, 21, 30)
    r = decide([row], now=now)["rows"][0]
    assert r["log_enabled"] is False and r["log_prefill"] is None and r["log_needs_tick"] is False
    assert "after today" in r["log_disabled_reason"] and "Mon Dec 7" in r["log_disabled_reason"]
    assert pv.log_allowed(r, True) is False
    r = decide([row], now=et(2026, 12, 7, 10))["rows"][0]
    assert r["log_enabled"] is True and r["log_prefill"]["trade_date"] == date(2026, 12, 7)


def test_an_offline_compare_still_has_a_prefill_and_still_blocks_a_future_fill():
    out = decide([AAPL], journal=False)
    assert out["compare_state"] == "offline"
    r = out["rows"][0]
    assert r["log_enabled"] is True and r["log_prefill"]["trade_date"] == date(2026, 12, 4)
    row = prow(4, "F1", "X", "BUY", 5, 100.0, et(2026, 12, 4, 20, 55), et(2026, 12, 4, 21, 0))
    r = decide([row], now=et(2026, 12, 4, 21, 30), journal=False)["rows"][0]
    assert r["log_enabled"] is False and r["log_prefill"] is None and "after today" in r["log_disabled_reason"]


def test_log_prefill_is_none_whenever_log_is_off():
    j = [{"id": 523, "ticker": "AAPL", "action": "SELL", "shares": 4, "price": 345.0,
          "traded_at": et(2026, 12, 4, 0, 6).isoformat(), "broker_txn_id": "A1", "notes": None}]
    r = decide([AAPL], j)["rows"][0]
    assert r["verdict"] == pv.V_IN_JOURNAL and r["log_enabled"] is False
    assert r["log_prefill"] is None
    odd = decide([dict(ticker="X", id=9, snaptrade_txn_id="Z", action="BUY", shares=1, price=1.0,
                       trade_date="2026-12-01", raw_json={}, status="pending")])["rows"][0]
    assert (odd["log_prefill"] is not None) == odd["log_enabled"]


def test_every_row_has_the_key_and_an_unreadable_date_turns_log_off():
    bad = dict(prow(5, "B1", "X", "BUY", 5, 100.0, et(2026, 12, 2, 11)), trade_date=None, raw_json={})
    for journal in (True, False):                              # compare ok and compare offline
        rows = decide([AAPL, bad], journal=journal)["rows"]
        assert all("log_prefill" in r for r in rows)
        r = rows[1]
        assert r["log_enabled"] is False and r["log_prefill"] is None
        assert r["log_needs_tick"] is False and r["log_primary"] is False
        assert r["log_disabled_reason"] == fs.UNREADABLE_DATE_LOG_OFF_REASON
        assert pv.log_allowed(r, True) is False
        assert rows[0]["log_enabled"] is True and rows[0]["log_prefill"] is not None
    # the Trade Journal's own refusal stays as the backstop for a prefill that reaches it
    p = {"trade_date": None, "date_choices": (), "date_basis": "placed", "log_block_reason": ""}
    assert fs.broker_entry_date(p) is None
    assert "couldn't be read" in fs.broker_date_problem(p)


def test_unreadable_date_log_off_reason_reads_after_log_is_off_because():
    r = fs.UNREADABLE_DATE_LOG_OFF_REASON
    assert r == ("this fill's date couldn't be read, so it can't be logged here; log it in the "
                 "📒 Trade Journal by hand with the date from Robinhood")
    assert r[0].islower() and not r.endswith(".")


def test_a_pending_row_from_before_the_executed_at_column_runs_the_fallback():
    old = {k: v for k, v in AAPL.items() if k != "executed_at"}
    p = decide([old])["rows"][0]["log_prefill"]
    assert p["date_basis"] == "placed" and p["trade_date"] == date(2026, 12, 4) and p["executed_at"] is None  # Q1: a 22:14 placement is the next session


# ── Trade Journal: date helpers and banner ───────────────────────────────────

def test_broker_pick_choices_and_problem_text():
    two = {"trade_date": None, "date_choices": (date(2026, 11, 18), date(2026, 11, 19)),
           "date_basis": "placed", "log_block_reason": ""}
    assert fs.broker_pick_choices(two) == (date(2026, 11, 18), date(2026, 11, 19))
    assert fs.broker_entry_date(two) is None and fs.broker_entry_date(two, date(2026, 11, 18)) == date(2026, 11, 18)
    assert fs.broker_entry_date(two, date(2026, 11, 20)) is None
    assert fs.broker_date_problem(two) == (
        "Pick the fill date first: the app couldn't get a fill time for this fill from Robinhood, "
        "so choose the date shown as 'Filled' in Robinhood.")
    assert fs.broker_date_problem(two, date(2026, 11, 19)) == ""
    locked = {"trade_date": date(2026, 12, 4), "date_choices": (date(2026, 12, 4),),
              "date_basis": "executed", "log_block_reason": ""}
    assert fs.broker_pick_choices(locked) == () and fs.broker_date_problem(locked) == ""
    old = {"trade_date": "2026-11-10"}                                 # an old-shape prefill stays locked
    assert fs.broker_pick_choices(old) == () and fs.broker_entry_date(old) == date(2026, 11, 10)
    blocked = dict(locked, log_block_reason="this fill is after today")
    assert fs.broker_pick_choices(blocked) == () and fs.broker_entry_date(blocked) is None
    assert fs.broker_date_problem(blocked) == "Trade not recorded: this fill is after today."
    assert fs.broker_date_problem(None) != "" and fs.broker_pick_choices(None) == ()
    assert fs.date_label(date(2026, 12, 4)) == "Fri Dec 4" and fs.date_label("2026-11-19") == "Thu Nov 19"
    assert fs.date_label(None) == ""


def test_banner_date_text_covers_every_case():
    ex = {"trade_date": date(2026, 12, 4), "date_choices": (date(2026, 12, 4),), "date_basis": "executed",
          "log_block_reason": "", "executed_at": iso(et(2026, 12, 4, 0, 6)),
          "placed": date(2026, 12, 3), "placed_at": et(2026, 12, 3, 22, 14)}
    # the fill time's ET day is the locked date: no "counts as"
    assert fs.broker_banner_date_text(ex) == (
        "The date is locked to Robinhood's fill time (Fri Dec 4, 12:06 AM ET).")
    assert fs.broker_banner_date_text(dict(ex, executed_at=None)) == "The date is locked to Robinhood's fill time."
    # a 21:00 ET fill counts as the next session: the banner says so beside the time it names
    late = dict(ex, executed_at=iso(et(2026, 12, 3, 21, 0)))
    assert fs.broker_banner_date_text(late) == (
        "The date is locked to Robinhood's fill time (Thu Dec 3, 9:00 PM ET), which counts as Fri Dec 4.")
    # a Friday-evening fill counts as Monday
    fri = dict(ex, trade_date=date(2026, 12, 7), date_choices=(date(2026, 12, 7),),
               executed_at=iso(et(2026, 12, 4, 20, 30)))
    assert fs.broker_banner_date_text(fri).endswith("(Fri Dec 4, 8:30 PM ET), which counts as Mon Dec 7.")
    no_time = "the app couldn't get a fill time for this fill from Robinhood"
    placed = {"trade_date": date(2026, 12, 2), "date_choices": (date(2026, 12, 2),), "date_basis": "placed",
              "log_block_reason": "", "placed": date(2026, 12, 2), "placed_at": et(2026, 12, 2, 11)}
    assert fs.broker_banner_date_text(placed) == f"The date is locked to the order's date ({no_time})."
    # AAPL: placed Thu 22:14 ET, no fill time: the date is Fri Dec 4, and the banner says why
    aapl_fb = {"trade_date": date(2026, 12, 4), "date_choices": (date(2026, 12, 4),), "date_basis": "placed",
               "log_block_reason": "", "placed": date(2026, 12, 3), "placed_at": et(2026, 12, 3, 22, 14)}
    assert fs.broker_banner_date_text(aapl_fb) == (
        "The date is locked to Fri Dec 4, the trading day an order placed Thu Dec 3, 10:14 PM ET "
        f"counts toward ({no_time}).")
    # a Saturday placement with no placement time: the date label stands in for the clock
    sat = {"trade_date": date(2026, 11, 9), "date_choices": (date(2026, 11, 9),), "date_basis": "placed",
           "log_block_reason": "", "placed": date(2026, 11, 7), "placed_at": None}
    assert fs.broker_banner_date_text(sat) == (
        f"The date is locked to Mon Nov 9, the trading day an order placed Sat Nov 7 counts toward ({no_time}).")
    nop = {"trade_date": date(2026, 12, 2), "date_choices": (date(2026, 12, 2),), "date_basis": "placed",
           "log_block_reason": ""}
    assert fs.broker_banner_date_text(nop) == f"The date is locked to Wed Dec 2 ({no_time})."
    pick = {"trade_date": None, "date_choices": (date(2026, 11, 18), date(2026, 11, 19)),
            "date_basis": "placed", "log_block_reason": ""}
    assert fs.broker_banner_date_text(pick) == f"Pick the fill date below: {no_time}."
    assert fs.broker_banner_date_text({"trade_date": "2026-11-10"}) == "The date is locked from your broker's fill."
    assert fs.broker_banner_date_text(dict(ex, log_block_reason="after today")) == "The date can't be used yet."
    unreadable = {"trade_date": None, "date_choices": (), "date_basis": "placed", "log_block_reason": ""}
    assert fs.broker_banner_date_text(unreadable) == "The date couldn't be read."
    assert fs.broker_banner_date_text(None) == "The date couldn't be read."


def test_prefills_carry_the_placement_fields_the_banner_needs():
    p = decide([AAPL])["rows"][0]["log_prefill"]
    assert p["placed"] == date(2026, 12, 3) and p["placed_at"] == et(2026, 12, 3, 22, 14).astimezone(timezone.utc)
    fb = {k: v for k, v in AAPL.items() if k != "executed_at"}
    p = decide([fb])["rows"][0]["log_prefill"]
    assert p["executed_at"] is None and p["placed"] == date(2026, 12, 3) and p["trade_date"] == date(2026, 12, 4)
    assert fs.broker_banner_date_text(p) == (
        "The date is locked to Fri Dec 4, the trading day an order placed Thu Dec 3, 10:14 PM ET "
        "counts toward (the app couldn't get a fill time for this fill from Robinhood).")
    assert fs.broker_banner_date_text(decide([AAPL])["rows"][0]["log_prefill"]).startswith(
        "The date is locked to Robinhood's fill time (Fri Dec 4, 12:06 AM ET)")


# ── app.py wiring (text) ─────────────────────────────────────────────────────

APP = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")


def _slice(a, b):
    i = APP.index(a)
    return APP[i:APP.index(b, i)]


def test_trade_journal_broker_date_never_falls_back_to_today():
    seg = _slice("R7J C3: never today by itself.", "TJDate C2a (owner U2 option (c)")
    assert "_today_et" not in seg and "fromisoformat" not in seg
    assert "fill_session.broker_entry_date(_broker_prefill, _tj_picked)" in seg
    assert 'index=None' in seg and 'key="_tj_broker_date_pick"' in seg
    assert "fill_session.broker_pick_choices(_broker_prefill)" in seg


def test_save_path_dates_every_broker_trade_by_the_picked_date():
    seg = _slice('record["broker_txn_id"] = _broker_prefill.get("snaptrade_txn_id")', "Asset-type bridge")
    # AfterHoursAnchorBeforeCashRead C1: the real after-hours fill time, else the 16:00 ET anchor
    assert ('record["traded_at"] = fill_session.broker_traded_at_iso(\n'
            '                        _broker_prefill, _tj_picked_date)') in seg
    assert "_bp_date" not in seg and "if _bp_date" not in seg
    assert "is_trading_day(_tj_picked_date)" in seg
    # the refusal sits in the validation chain, before the staging `else:`
    chain = _slice("elif _is_broker_trade and _tj_picked_date is None:", "elif _shares_block_reason:")
    assert "fill_session.broker_date_problem(_broker_prefill)" in chain and "st.error(" in chain
    assert '_tj_prefill"] = _stash_failed_entry' in chain
    assert "_tj_broker_no_date" in _slice('submitted = st.form_submit_button("✅ Record Trade"', "# Read action + ticker")


def test_the_pick_is_cleared_wherever_the_broker_prefill_is():
    n_pre = APP.count('st.session_state.pop("_tj_broker_prefill", None)')
    n_pick = APP.count('st.session_state.pop("_tj_broker_date_pick", None)')
    assert n_pre == 6 and n_pick == n_pre + 2                         # + the two Log This Trade handoffs
    for m in ('st.session_state["_tj_broker_prefill"] = dict(_pi_row["log_prefill"])',
              'st.session_state["_tj_broker_prefill"] = dict(_jm_item["log_prefill"])'):
        i = APP.index(m)
        assert 'st.session_state.pop("_tj_broker_date_pick", None)' in APP[i:i + 400], m


def test_pending_imports_uses_the_decided_prefill_and_the_wider_read_floor():
    assert '"trade_date": _pi["trade_date"]' not in APP
    assert 'dict(_pi_row["log_prefill"])' in APP
    assert "trade_entry_checks.fills_read_floor(_d).isoformat()" in APP
    assert "trade_entry_checks.fills_since(" not in APP


def test_banner_names_the_date_by_the_pure_sentence():
    seg = _slice("Logging a Robinhood trade</b>", "unsafe_allow_html=True")
    assert "fill_session.broker_banner_date_text(_broker_prefill)" in seg and "_safe_html(" in seg
    assert "and date are locked" not in seg


def test_user_guide_says_how_a_fill_is_dated():
    assert "dated by Robinhood's fill time when the app has one" in APP
    assert "a fill at or after 8 PM ET counts as the next trading day" in APP
    assert "once the next trading day has come the Trade Journal asks you to pick the fill date" in APP
    assert "with ticker, shares and price locked in from the real fill, and the date locked when it is known" in APP
    assert "has a fill date after today, or has a date the app can't read" in APP
    assert "Robinhood's record doesn't give" not in APP and "Robinhood's record has no fill time" not in APP

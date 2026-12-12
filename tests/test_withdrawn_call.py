"""SameDayWithdrawnCall (readout-definitions batch 2, spec section 5).

An Enter Now call the app itself held or downgraded LATER THE SAME ET DAY (a
`gate_suppressions` row, lane downgrade / entry_held) is "withdrawn": not acted, and
not skipped either. A BUY inside the window still reads acted; suppressions=None
(unreadable ledger) changes nothing and claims no withdrawn call.

Times are UTC in the fixtures: EST = UTC-5 after 2026-11-01. Calendar: Mon 2026-11-02 ..
Sun 11-08 is one debrief week; Thu 11-26 is Thanksgiving.
"""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stock_analyzer import debrief_entry_calls as dec
from stock_analyzer import entry_call_action as eca
from stock_analyzer import intelligence_report as ir
from stock_analyzer import monthly_entry_calls as mec

D = date.fromisoformat

TRADE_COLS = ["id", "ticker", "action", "traded_at", "trigger_type", "notes",
              "broker_txn_id", "shares", "price"]


def trade(id_, ticker, action, traded_at, shares=10, price=100.0):
    return {"id": id_, "ticker": ticker, "action": action, "traded_at": traded_at,
            "trigger_type": "MANUAL", "notes": "", "broker_txn_id": None,
            "shares": shares, "price": price}


def trades_of(*rows):
    return pd.DataFrame(list(rows), columns=TRADE_COLS)


def call(ticker="NVDA", rec_date="2026-11-02", rec_type="enter_now", id_=1,
         surfaced_at="2026-11-02T14:45:00+00:00", **extra):
    c = {"id": id_, "ticker": ticker, "rec_date": rec_date, "rec_type": rec_type,
         "surfaced_at": surfaced_at, "already_held": False, "conviction": "Buy",
         "verdict": "Confirmed", "price_at_surface": 100.0, "composite_score": 70}
    c.update(extra)
    return c


def supp(ticker="NVDA", rec_date="2026-11-02", lane="downgrade", gate_id="G-29",
         suppressed_at="2026-11-02T20:00:00+00:00", counterfactual=True, source="app", **extra):
    r = {"ticker": ticker, "rec_date": rec_date, "lane": lane, "gate_id": gate_id,
         "suppressed_at": suppressed_at, "counterfactual": counterfactual, "source": source}
    r.update(extra)
    return r


CUT = D("2026-11-08")          # well past the 11-04 window end of a Mon 11-02 call


def judge(c, suppressions, trades=None, cutoff=CUT):
    return eca.classify_call(c, trades_of() if trades is None else trades,
                             cutoff=cutoff, suppressions=suppressions)


# ── entry_call_action ───────────────────────────────────────────────────────

def test_held_later_the_same_day_is_withdrawn():
    r = judge(call(), [supp()])
    assert r["status"] == "withdrawn" and r["reason"] is None
    assert r["matched_trade"] is None


@pytest.mark.parametrize("lane", ["downgrade", "entry_held"])
def test_both_withdrawal_lanes_count(lane):
    assert judge(call(), [supp(lane=lane)])["status"] == "withdrawn"


def test_any_source_counts():
    assert judge(call(), [supp(source="cron")])["status"] == "withdrawn"


def test_a_suppression_with_no_time_counts():
    assert judge(call(), [supp(suppressed_at=None)])["status"] == "withdrawn"
    assert judge(call(), [{k: v for k, v in supp().items() if k != "suppressed_at"}]
                 )["status"] == "withdrawn"


def test_a_hold_written_before_the_call_is_not_a_withdrawal():
    early = supp(suppressed_at="2026-11-02T13:00:00+00:00")        # 08:00 ET, call is 09:45
    assert judge(call(), [early])["status"] == "not_acted"


def test_a_suppression_with_a_time_cannot_be_shown_later_when_the_call_has_none():
    assert judge(call(surfaced_at=None), [supp()])["status"] == "not_acted"
    assert judge(call(surfaced_at=None), [supp(suppressed_at=None)])["status"] == "withdrawn"


def test_held_the_next_day_is_not_withdrawn():
    nxt = supp(rec_date="2026-11-03", suppressed_at="2026-11-03T15:00:00+00:00")
    assert judge(call(), [nxt])["status"] == "not_acted"


def test_a_stamp_on_a_different_et_day_than_the_rec_date_is_not_the_same_day():
    # same rec_date key, but written the following evening (ET): not the same day
    late = supp(suppressed_at="2026-11-03T20:00:00+00:00")
    assert judge(call(), [late])["status"] == "not_acted"


def test_the_et_day_decides_not_the_utc_day():
    # 01:00 UTC on 11-03 is 20:00 EST on 11-02: still the call's ET day
    assert judge(call(), [supp(suppressed_at="2026-11-03T01:00:00+00:00")])["status"] == "withdrawn"
    # and the call itself late in the ET evening, held a minute after, still withdrawn
    c = call(surfaced_at="2026-11-03T00:30:00+00:00")              # 19:30 ET on 11-02
    assert judge(c, [supp(suppressed_at="2026-11-03T00:31:00+00:00")])["status"] == "withdrawn"


def test_bought_anyway_inside_the_window_still_reads_acted():
    t = trades_of(trade(1, "NVDA", "BUY", "2026-11-03T15:00:00+00:00"))
    r = judge(call(), [supp()], trades=t)
    assert r["status"] == "acted" and r["matched_trade"]["id"] == 1


def test_a_buy_before_the_hold_on_the_call_day_is_acted_too():
    t = trades_of(trade(1, "NVDA", "BUY", "2026-11-02T15:00:00+00:00"))
    assert judge(call(), [supp()], trades=t)["status"] == "acted"


def test_still_open_window_is_not_withdrawn_yet():
    # a buy on 11-03 or 11-04 would still count, so the call is open, not withdrawn
    r = judge(call(), [supp()], cutoff=D("2026-11-03"))
    assert r["status"] == "still_open"


def test_an_unreadable_journal_stays_unknown_never_withdrawn():
    r = eca.classify_call(call(), None, cutoff=CUT, suppressions=[supp()])
    assert r["status"] == "unknown" and r["reason"] == "trades_unavailable"


def test_none_suppressions_is_todays_behaviour_byte_for_byte():
    c = call()
    assert judge(c, None) == eca.classify_call(c, trades_of(), cutoff=CUT)
    assert judge(c, None)["status"] == "not_acted"


@pytest.mark.parametrize("bad", ["not rows", 5, pd.DataFrame({"x": [1]})])
def test_an_unreadable_suppression_input_claims_nothing(bad):
    assert eca.prepare_withdrawals(bad) is None
    assert judge(call(), bad)["status"] == "not_acted"


def test_an_empty_ledger_is_checked_and_clean_not_unknown():
    assert eca.prepare_withdrawals([]) == {}
    assert eca.prepare_withdrawals(pd.DataFrame()) == {}
    assert judge(call(), [])["status"] == "not_acted"
    assert judge(call(), pd.DataFrame())["status"] == "not_acted"


def test_only_enter_now_calls_can_be_withdrawn():
    assert judge(call(rec_type="new_pick"), [supp()])["status"] == "not_acted"
    assert judge(call(rec_type="add_winner"), [supp()])["status"] == "not_acted"


def test_other_lanes_and_non_binding_rows_do_not_withdraw():
    assert judge(call(), [supp(lane="new_pick")])["status"] == "not_acted"
    assert judge(call(), [supp(lane="add_winner")])["status"] == "not_acted"
    assert judge(call(), [supp(counterfactual=False)])["status"] == "not_acted"
    assert judge(call(), [supp(counterfactual=None)])["status"] == "not_acted"
    assert judge(call(), [supp(ticker="AMD")])["status"] == "not_acted"


def test_numpy_bool_counterfactual_from_a_db_frame_counts():
    import numpy as np
    df = pd.DataFrame([supp(counterfactual=np.bool_(True))])
    assert judge(call(), df)["status"] == "withdrawn"


def test_a_dataframe_with_a_postgres_timestamp_string():
    df = pd.DataFrame([supp(suppressed_at="2026-11-02 20:00:00.123456+00")])
    assert judge(call(), df)["status"] == "withdrawn"


def test_per_name_precedence_withdrawn_is_lowest():
    mk = lambda st, rt="enter_now": {"ticker": "NVDA", "status": st, "rec_type": rt,  # noqa: E731
                                      "rec_date": D("2026-11-02"), "window_end": D("2026-11-04"),
                                      "id": 1, "matched_trade": None,
                                      "matched_trade_date": None, "confirmed": False}
    assert eca.per_name([mk("withdrawn")])[0]["status"] == "withdrawn"
    assert eca.per_name([mk("withdrawn"), mk("not_acted")])[0]["status"] == "not_acted"
    assert eca.per_name([mk("withdrawn"), mk("unknown")])[0]["status"] == "unknown"
    assert eca.per_name([mk("withdrawn"), mk("still_open")])[0]["status"] == "still_open"


def test_apply_to_matched_marks_withdrawn_and_arm_leaves_it_out_of_both_sides():
    recs = pd.DataFrame([call()])
    matched = [{"id": 1, "ticker": "NVDA", "rec_date": D("2026-11-02"),
                "rec_type": "enter_now", "surfaced_at": "2026-11-02T14:45:00+00:00",
                "acted_on": False, "acted_trade": None}]
    out = eca.apply_to_matched(matched, recs, trades_of(), cutoff=CUT, suppressions=[supp()])
    assert out[0]["entry_call_status"] == "withdrawn" and out[0]["acted_on"] is False
    assert eca.arm(out[0]) is None
    plain = eca.apply_to_matched(matched, recs, trades_of(), cutoff=CUT)
    assert plain[0]["entry_call_status"] == "not_acted" and eca.arm(plain[0]) == "passed"


# ── the weekly debrief ──────────────────────────────────────────────────────

def _week(recs, trades, suppressions=None):
    return dec.weekly_entry_calls(pd.DataFrame(recs), trades, week_start=D("2026-11-02"),
                                  week_ending=D("2026-11-08"), suppressions=suppressions)


def test_weekly_withdrawn_row_follow_counts_and_the_line():
    recs = [call("NVDA", id_=1), call("AMD", id_=2, rec_date="2026-11-03",
                                      surfaced_at="2026-11-03T14:45:00+00:00")]
    out = _week(recs, trades_of(), [supp("NVDA")])
    by = {r["ticker"]: r for r in out["this_week"]}
    assert by["NVDA"]["status"] == "withdrawn" and by["AMD"]["status"] == "not_acted"
    f = out["follow"]
    assert f["n_withdrawn"] == 1 and f["n_not_acted"] == 1 and f["n_acted"] == 0
    assert f["share_pct"] == 0                       # judged = acted + not_acted = 1
    lines = dec.entry_signal_lines(out)
    nv = next(ln for ln in lines if ln.startswith("• NVDA"))
    assert "Withdrawn the same day" in nv and "not counted as skipped" in nv
    assert "Not acted on" not in nv
    assert any(ln.startswith("Withdrawn the same day (the app held it later): 1") for ln in lines)


def test_weekly_without_suppressions_is_unchanged_and_carries_no_new_key():
    recs = [call("NVDA", id_=1)]
    out = _week(recs, trades_of())
    assert out["this_week"][0]["status"] == "not_acted"
    assert "n_withdrawn" not in out["follow"]
    assert out == _week(recs, trades_of(), None)
    assert not any("Withdrawn" in ln for ln in dec.entry_signal_lines(out))


def test_weekly_a_withdrawn_name_is_not_in_the_follow_through_share():
    recs = [call("NVDA", id_=1), call("AMD", id_=2)]
    t = trades_of(trade(1, "AMD", "BUY", "2026-11-03T15:00:00+00:00"))
    out = _week(recs, t, [supp("NVDA")])
    f = out["follow"]
    assert (f["n_acted"], f["n_not_acted"], f["n_withdrawn"], f["share_pct"]) == (1, 0, 1, 100)


def test_weekly_held_next_day_stays_not_acted():
    nxt = supp(rec_date="2026-11-03", suppressed_at="2026-11-03T15:00:00+00:00")
    out = _week([call()], trades_of(), [nxt])
    assert out["this_week"][0]["status"] == "not_acted"


def test_weekly_bought_anyway_is_acted():
    t = trades_of(trade(1, "NVDA", "BUY", "2026-11-03T15:00:00+00:00"))
    assert _week([call()], t, [supp()])["this_week"][0]["status"] == "acted"


def test_behavioural_rows_leave_a_withdrawn_call_out_of_the_skipped_arm():
    hist = pd.DataFrame([call(momentum_score=60, composite_score=70)])
    plain = dec.behavioural_rows(hist, trades_of(), cutoff=CUT)
    held = dec.behavioural_rows(hist, trades_of(), cutoff=CUT, suppressions=[supp()])
    assert [r["acted_on"] for r in plain] == [False]
    assert held == []


# ── the monthly report ──────────────────────────────────────────────────────

NOV = (D("2026-11-01"), D("2026-11-30"))


def _month(recs, trades, suppressions=None, as_of=D("2026-12-06")):
    return mec.build_month(
        pd.DataFrame(recs), trades, period_start=NOV[0], period_end=NOV[1], as_of=as_of,
        current_prices={}, spy_close_by_date=None, min_days=0, suppressions=suppressions)


def test_monthly_withdrawn_name_is_in_neither_the_bought_nor_the_skipped_count():
    recs = [call("NVDA", id_=1, rec_date="2026-11-10", surfaced_at="2026-11-10T14:45:00+00:00"),
            call("AMD", id_=2, rec_date="2026-11-10", surfaced_at="2026-11-10T14:45:00+00:00")]
    s = [supp("NVDA", rec_date="2026-11-10", suppressed_at="2026-11-10T20:00:00+00:00")]
    res = _month(recs, trades_of(), s)
    st = {n["ticker"]: n["status"] for n in res["names"]}
    assert st == {"NVDA": "withdrawn", "AMD": "not_acted"}
    c = res["counts"]
    assert (c["n_acted"], c["n_not_acted"], c["n_withdrawn"], c["n_surfaced"]) == (0, 1, 1, 2)
    assert res["viz"]["flow"]["n_missed"] == 1 and res["viz"]["flow"]["n_total"] == 1
    assert [j["ticker"] for j in res["judged"]] == ["AMD"]          # skipped average: AMD only
    assert res["viz"]["entry"]["n_withdrawn"] == 1
    assert [x["ticker"] for x in res["viz"]["entry"]["withdrawn_names"]] == ["NVDA"]


def test_monthly_without_suppressions_is_unchanged():
    recs = [call("NVDA", id_=1, rec_date="2026-11-10", surfaced_at="2026-11-10T14:45:00+00:00")]
    res = _month(recs, trades_of(), None)
    assert res["names"][0]["status"] == "not_acted"
    assert res["counts"]["n_not_acted"] == 1 and res["counts"]["n_withdrawn"] == 0
    assert res["viz"]["entry"]["withdrawn_names"] == []
    assert mec.signal_lines(res["viz"]) == [] or not any(
        "Withdrawn" in ln for ln in mec.signal_lines(res["viz"]))


def test_monthly_a_name_with_a_withdrawn_and_a_skipped_call_is_skipped():
    recs = [call("NVDA", id_=1, rec_date="2026-11-10", surfaced_at="2026-11-10T14:45:00+00:00"),
            call("NVDA", id_=2, rec_date="2026-11-12", surfaced_at="2026-11-12T14:45:00+00:00")]
    s = [supp("NVDA", rec_date="2026-11-10", suppressed_at="2026-11-10T20:00:00+00:00")]
    res = _month(recs, trades_of(), s)
    assert [(n["ticker"], n["status"]) for n in res["names"]] == [("NVDA", "not_acted")]
    assert res["counts"]["n_withdrawn"] == 0


def test_monthly_bought_anyway_is_acted():
    recs = [call("NVDA", id_=1, rec_date="2026-11-10", surfaced_at="2026-11-10T14:45:00+00:00")]
    s = [supp("NVDA", rec_date="2026-11-10", suppressed_at="2026-11-10T20:00:00+00:00")]
    t = trades_of(trade(1, "NVDA", "BUY", "2026-11-11T15:00:00+00:00"))
    assert _month(recs, t, s)["names"][0]["status"] == "acted"


def test_monthly_thanksgiving_week_held_the_holiday_is_a_different_day():
    # a Wed 11-25 call whose "hold" is stamped Thu 11-26 (a holiday, no builds) is the
    # next ET day's row, never the call's
    recs = [call("NVDA", id_=1, rec_date="2026-11-25", surfaced_at="2026-11-25T14:45:00+00:00")]
    s = [supp("NVDA", rec_date="2026-11-26", suppressed_at="2026-11-26T15:00:00+00:00")]
    res = _month(recs, trades_of(), s)
    assert res["names"][0]["status"] == "not_acted"


def test_monthly_signal_lines_and_rule_note_name_the_withdrawn_names():
    recs = [call("NVDA", id_=1, rec_date="2026-11-10", surfaced_at="2026-11-10T14:45:00+00:00")]
    s = [supp("NVDA", rec_date="2026-11-10", suppressed_at="2026-11-10T20:00:00+00:00")]
    res = _month(recs, trades_of(), s)
    lines = mec.signal_lines(res["viz"])
    assert any(ln.startswith("Withdrawn the same day (the app held it later;") and ln.endswith(": 1")
               for ln in lines)
    assert any(ln.startswith("• NVDA") and "The app held it later that day." in ln for ln in lines)
    assert "withdrew the same day" in mec.rule_note(res["viz"])
    plain = _month(recs, trades_of(), None)
    assert "withdrew" not in mec.rule_note(plain["viz"])


def test_intelligence_report_package_and_prompt_carry_the_withdrawn_names():
    recs = [call("NVDA", id_=1, rec_date="2026-11-10", surfaced_at="2026-11-10T14:45:00+00:00"),
            call("AMD", id_=2, rec_date="2026-11-10", surfaced_at="2026-11-10T14:45:00+00:00")]
    s = [supp("NVDA", rec_date="2026-11-10", suppressed_at="2026-11-10T20:00:00+00:00")]
    pkg = ir.build_report_package(NOV[0], NOV[1], pd.DataFrame(recs), trades_of(),
                                  current_prices={}, spy_close_by_date={},
                                  as_of=D("2026-12-06"), suppressions=s)
    assert pkg["n_withdrawn"] == 1 and [x["ticker"] for x in pkg["withdrawn_names"]] == ["NVDA"]
    assert pkg["n_missed"] == 1
    prompt = ir._format_prompt(pkg)
    assert "Withdrawn the same day (the app held it later): 1" in prompt and "NVDA" in prompt
    base = ir.build_report_package(NOV[0], NOV[1], pd.DataFrame(recs), trades_of(),
                                   current_prices={}, spy_close_by_date={},
                                   as_of=D("2026-12-06"))
    assert base["n_withdrawn"] == 0 and base["n_missed"] == 2
    assert "Withdrawn the same day" not in ir._format_prompt(base)


# ── the lanes read the ledger and pass it on ────────────────────────────────

def test_the_lanes_and_pages_pass_the_ledger_through():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    cron = (root / "cron_runner.py").read_text(encoding="utf-8")
    assert "gate_suppressions = db.load_gate_suppressions()" in cron
    assert "suppressions  = gate_suppressions" in cron
    assert "as_of=as_of, suppressions=gate_suppressions" in cron
    app = (root / "app.py").read_text(encoding="utf-8")
    assert "suppressions  = _wd_suppressions" in app
    assert app.count("suppressions=_ai_db.load_gate_suppressions()") == 2


def test_monthly_counts_sum_to_surfaced_and_match_the_flow():
    # Batch5aTidy (4), R6 C10: the identity is pinned on build_month's own counts,
    # not on a hand-built fixture, together with the flow chart it feeds.
    recs = [call("AAPL", id_=1, rec_date="2026-11-10", surfaced_at="2026-11-10T14:45:00+00:00"),
            call("AMD", id_=2, rec_date="2026-11-10", surfaced_at="2026-11-10T14:45:00+00:00"),
            call("NVDA", id_=3, rec_date="2026-11-10", surfaced_at="2026-11-10T14:45:00+00:00"),
            call("MSFT", id_=4, rec_date="2026-11-30", surfaced_at="2026-11-30T15:45:00+00:00")]
    s = [supp("NVDA", rec_date="2026-11-10", suppressed_at="2026-11-10T20:00:00+00:00")]
    t = trades_of(trade(1, "AAPL", "BUY", "2026-11-11T15:00:00+00:00"))
    res = _month(recs, t, s, as_of=D("2026-12-01"))
    st = {n["ticker"]: n["status"] for n in res["names"]}
    assert st == {"AAPL": "acted", "AMD": "not_acted", "NVDA": "withdrawn",
                  "MSFT": "still_open"}
    c = res["counts"]
    assert (c["n_acted"] + c["n_not_acted"] + c["n_open"] + c["n_unknown"]
            + c["n_withdrawn"]) == c["n_surfaced"] == 4
    flow = res["viz"]["flow"]
    assert (flow["n_acted"], flow["n_missed"]) == (c["n_acted"], c["n_not_acted"])
    assert flow["n_total"] == c["n_acted"] + c["n_not_acted"]
    assert res["viz"]["entry"]["n_withdrawn"] == c["n_withdrawn"]
    assert res["viz"]["entry"]["n_open"] == c["n_open"]


"""AppValueReadout: stock_analyzer/app_value_readout.py, the PURE logic of the T1 / P readout pinned
2026-12-31 (docs/plans/app-value-test.md). Every account row, flow, income event and benchmark close
here is a fixture: no network, no DB, no clock."""
import math
import statistics
from datetime import date, datetime, timezone

import pandas as pd
import pytest

from stock_analyzer import app_value_readout as m
from stock_analyzer import period_attribution as pa
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast


def D(s):
    return date.fromisoformat(s)


def at(day, hh=17, mm=0):
    """A UTC ISO-8601 'Z' stamp for `hh:mm` ET on `day` (DST-correct)."""
    return (ET.localize(datetime(day.year, day.month, day.day, hh, mm))
            .astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000000Z"))


def row(day, ne=10000.0, lev=2.0, **kw):
    d = D(day) if isinstance(day, str) else day
    gb = None if (ne is None or lev is None) else ne * lev
    r = {"snapshot_date": d.isoformat(), "gross_book": gb,
         "cash_balance": None if gb is None else ne - gb, "net_equity": ne,
         "leverage": lev, "cash_as_of": at(d)}
    r.update(kw)
    return r


def frame(rows):
    return pd.DataFrame(rows)


NO_TRADES = pd.DataFrame(columns=["id", "ticker", "action", "shares", "price", "traded_at"])


READ = D("2027-02-15")


def T1(*args, read=READ):
    return m.compute_t1(*args, read=read)


def bench_of(spy, qqq=None):
    return {"SPY": dict(spy), "QQQ": dict(spy if qqq is None else qqq)}


# -- plan values --------------------------------------------------------------

def test_plan_values_are_transcribed_exactly():
    assert m.WINDOW_BASE == D("2026-09-10")
    assert m.READ_DATES == (D("2027-02-15"), D("2027-06-30"))
    assert m.BENCHMARKS == ("SPY", "QQQ")
    assert (m.PASS_SE_MULT, m.FAIL_SE_MULT, m.MAX_BRIDGED_PCT) == (2.0, 1.0, 10)
    assert (m.CONTEXT_HORIZON_SESSIONS, m.CONTEXT_MIN_N) == (30, 10)
    assert m.OWNER_STATED_FLOWS_IN_WINDOW == 0


def test_the_docstring_carries_the_owner_answers_and_all_sixteen_pins():
    doc = m.__doc__
    assert "PINNED 2026-12-31, BEFORE ANY DATA" in doc
    assert "Q1 (owner 2026-12-31)" in doc and "Q2 (owner 2026-12-31)" in doc
    assert "Q3 (owner 2026-12-31" in doc
    for i in range(1, 17):
        assert f"P{i} " in doc or f"P{i}  " in doc


# -- decision rows, vote --------------------------------------------------------

def test_decision_row_texts_equal_the_plans_section_4_cells():
    assert m.DECISION_ROWS[1] == "Protection fixes only (Act Today, stops, leverage limits), nothing else."
    assert m.DECISION_ROWS[2] == ("Stop building buys. Close the buy-side queue; keep the protection "
                                  "layer, crons and pages as they are.")
    assert m.DECISION_ROWS[3] == "Resume building, within the owner's monthly budget (§5)."
    assert m.DECISION_ROWS[4] == ("Maintenance continues: only C / H defects on 🏠 Grow Today and "
                                  "🔴 Act Today, within the budget; the next read is 2027-06-30 with "
                                  "the same values.")


@pytest.mark.parametrize("t1", [m.PASS, m.FAIL, m.CANT_TELL, m.NOT_COMPUTABLE])
def test_p_fail_beats_every_t1_result(t1):
    assert m.decision_row(True, t1) == (1, m.DECISION_ROWS[1])


@pytest.mark.parametrize("t1,row_no", [(m.FAIL, 2), (m.PASS, 3), (m.CANT_TELL, 4), (m.NOT_COMPUTABLE, 4)])
def test_p_pass_picks_the_first_matching_row(t1, row_no):
    assert m.decision_row(False, t1) == (row_no, m.DECISION_ROWS[row_no])


def test_vote_is_the_lower_verdict_q1():
    assert m.vote({"SPY": m.PASS, "QQQ": m.PASS}) == m.PASS
    assert m.vote({"SPY": m.PASS, "QQQ": m.CANT_TELL}) == m.CANT_TELL
    assert m.vote({"SPY": m.CANT_TELL, "QQQ": m.PASS}) == m.CANT_TELL
    assert m.vote({"SPY": m.PASS, "QQQ": m.FAIL}) == m.FAIL
    assert m.vote({"SPY": m.CANT_TELL, "QQQ": m.FAIL}) == m.FAIL
    assert m.vote({"SPY": m.CANT_TELL, "QQQ": m.CANT_TELL}) == m.CANT_TELL
    assert m.vote({"SPY": m.PASS, "QQQ": m.NOT_COMPUTABLE}) == m.NOT_COMPUTABLE


# -- verdict boundaries -----------------------------------------------------------

def test_verdict_boundaries_are_inclusive():
    se = 0.03
    assert m.t1_verdict(2.0 * se, se) == m.PASS                    # exactly +2 SE
    assert m.t1_verdict(2.0 * se - 1e-6, se) == m.CANT_TELL
    assert m.t1_verdict(-1.0 * se, se) == m.FAIL                   # exactly -1 SE
    assert m.t1_verdict(-se + 1e-6, se) == m.CANT_TELL


def test_a_float_noise_sum_at_the_pass_line_is_a_pass():
    se = 0.0123456789
    assert m.t1_verdict(math.fsum([se, se]) - 1e-15, se) == m.PASS
    assert m.t1_verdict(-se + 1e-15, se) == m.FAIL                 # noise on the fail side too: still -1 SE


def test_no_usable_se_is_not_computable_never_a_pass():
    assert m.t1_verdict(0.05, None) == m.NOT_COMPUTABLE
    assert m.t1_verdict(0.0, 0.0) == m.NOT_COMPUTABLE              # 0 >= 0 must not pass
    assert m.t1_verdict(0.0, -1.0) == m.NOT_COMPUTABLE
    assert m.t1_verdict(0.0, float("nan")) == m.NOT_COMPUTABLE


# -- SE -----------------------------------------------------------------------------

def test_se_with_no_bridge_equals_stdev_times_sqrt_n():
    a = [0.01, -0.02, 0.005, 0.013, -0.004, 0.0, 0.021]
    assert abs(m.se_estimate([(x, 1) for x in a]) - statistics.stdev(a) * math.sqrt(len(a))) < 1e-12


def test_se_with_one_three_session_interval_matches_a_hand_computation():
    # S = 5, mu = 0.06 / 5 = 0.012; terms (0.03 - 3 mu)^2 / 3 + (0.01 - mu)^2 + (0.02 - mu)^2 = 8e-5
    # var = 8e-5 / (3 - 1) = 4e-5; SE = sqrt(4e-5) x sqrt(5) = sqrt(2e-4)
    se = m.se_estimate([(0.03, 3), (0.01, 1), (0.02, 1)])
    assert abs(se - math.sqrt(2e-4)) < 1e-12


def test_se_needs_two_observations():
    assert m.se_estimate([]) is None
    assert m.se_estimate([(0.01, 1)]) is None


# -- computability ----------------------------------------------------------------

OK_SE = {"SPY": 0.02, "QQQ": 0.02}


def test_bridged_share_boundary_is_ten_percent_inclusive():
    assert m.computability(100, 10, [], 8, OK_SE) == (True, [])
    ok, why = m.computability(100, 11, [], 8, OK_SE)
    assert not ok and "11 of 100 sessions bridged (11.0%, more than 10%)" in why[0]
    ok, why = m.computability(99, 10, [], 8, OK_SE)                # 10.1%
    assert not ok and "10 of 99 sessions bridged (10.1%" in why[0]


def test_zero_sessions_is_not_computable_with_the_no_sessions_reason():
    ok, why = m.computability(0, 0, [], 0, {"SPY": None, "QQQ": None})
    assert not ok and "no sessions in the window yet" in why


def test_a_missing_interest_month_is_not_computable_and_names_the_month():
    ok, why = m.computability(100, 0, ["2026-12", "2027-01"], 8, OK_SE)
    assert not ok and "margin interest not recorded for 2026-12, 2027-01 (📄 Reports' interest coverage)" in why


def test_too_few_observations_or_a_degenerate_se_is_not_computable():
    ok, why = m.computability(100, 0, [], 1, {"SPY": None, "QQQ": None})
    assert not ok and "too few measured sessions to estimate the uncertainty" in why
    ok, why = m.computability(100, 0, [], 8, {"SPY": 0.0, "QQQ": 0.02})
    assert not ok and "too few measured sessions" in why[0]


# -- windows ------------------------------------------------------------------------

def test_window_sessions_start_after_the_base_and_skip_weekends():
    s = m.window_sessions(D("2026-09-16"))
    assert s == [D("2026-09-11"), D("2026-09-14"), D("2026-09-15"), D("2026-09-16")]


def test_no_sessions_at_or_before_the_base():
    assert m.window_sessions(D("2026-09-10")) == []
    assert m.window_sessions(D("2026-09-09")) == []


@pytest.mark.parametrize("cut", ["2026-09-10", "2026-09-09"])
def test_zero_session_window_is_not_computable(cut):
    t = T1(frame([row("2026-09-10")]), NO_TRADES, [], [], bench_of({}), D(cut))
    assert t["n_sessions"] == 0 and not t["computable"] and t["vote"] == m.NOT_COMPUTABLE
    assert any("no sessions" in r for r in t["reasons"])


def test_current_read_picks_the_latest_read_on_or_before_today():
    assert m.current_read(D("2027-02-14")) is None
    assert m.current_read(D("2027-02-15")) == D("2027-02-15")
    assert m.current_read(D("2027-06-29")) == D("2027-02-15")
    assert m.current_read(D("2027-06-30")) == D("2027-06-30")
    assert m.current_read(D("2028-01-04")) == D("2027-06-30")


# -- usable rows (Q2 / P3) -----------------------------------------------------------

def classify(rows, cut="2026-09-30", trades=NO_TRADES):
    return m.classify_sessions(frame(rows), trades, D(cut))


def test_a_clean_post_close_row_is_usable():
    c = classify([row("2026-09-10"), row("2026-09-11")], "2026-09-11")
    assert set(c["usable"]) == {D("2026-09-10"), D("2026-09-11")} and c["why_not"] == {}


def test_a_session_with_no_row_is_no_account_record():
    c = classify([row("2026-09-10")], "2026-09-11")
    assert c["why_not"] == {D("2026-09-11"): "no account record"}


def test_dst_cash_read_at_1530_est_is_bridged_but_1630_edt_and_1600_est_are_usable():
    rows = [row("2026-10-30", cash_as_of="2026-10-30T20:30:00.000000Z"),     # 16:30 EDT
            row("2026-11-02", cash_as_of="2026-11-02T20:30:00.000000Z"),     # 15:30 EST
            row("2026-11-03", cash_as_of="2026-11-03T21:00:00.000000Z")]     # 16:00 EST, inclusive
    c = m.classify_sessions(frame(rows), NO_TRADES, D("2026-11-03"))
    assert D("2026-10-30") in c["usable"] and D("2026-11-03") in c["usable"]
    assert c["why_not"][D("2026-11-02")] == "cash not read after that day's close"


def test_stale_cash_days_are_bridged_with_their_reasons():
    d = D("2026-10-14")
    rows = [row(d, ne=None),                                               # net_equity NULL
            row("2026-10-15", cash_as_of=at(D("2026-10-14"))),             # cash read the day before
            row("2026-10-16", cash_as_of=at(D("2026-10-16"), 15, 59))]     # same day, before the close
    c = m.classify_sessions(frame(rows), NO_TRADES, D("2026-10-16"))
    assert c["why_not"][d] == "no equity figure"
    assert c["why_not"][D("2026-10-15")] == "cash not read after that day's close"
    assert c["why_not"][D("2026-10-16")] == "cash not read after that day's close"


def test_null_leverage_or_non_positive_equity_is_bridged():
    rows = [row("2026-10-14", lev=None), row("2026-10-15", ne=-5.0), row("2026-10-16", ne=0.0)]
    c = m.classify_sessions(frame(rows), NO_TRADES, D("2026-10-16"))
    assert c["why_not"][D("2026-10-14")] == "no leverage figure"
    assert c["why_not"][D("2026-10-15")] == "no equity figure"
    assert c["why_not"][D("2026-10-16")] == "no equity figure"


def test_non_session_rows_are_ignored_and_listed():
    rows = [row("2026-10-02"), row("2026-10-03"), row("2026-11-25"), row("2026-11-26")]   # Sat, Thanksgiving
    c = m.classify_sessions(frame(rows), NO_TRADES, D("2026-11-27"))
    assert c["ignored_non_session"] == [D("2026-10-03"), D("2026-11-26")]
    assert D("2026-10-03") not in c["usable"] and D("2026-11-26") not in c["usable"]


def test_rows_before_the_base_and_after_the_cut_are_ignored():
    c = classify([row("2026-09-09"), row("2026-09-10"), row("2026-09-14")], "2026-09-11")
    assert D("2026-09-09") not in c["usable"] and D("2026-09-14") not in c["usable"]
    assert D("2026-09-10") in c["usable"]


def _prov_trades(*specs):
    return pd.DataFrame([{"id": i, "ticker": t, "action": a, "shares": s, "price": 100.0,
                          "traded_at": ts} for i, t, a, s, ts in specs])


def test_a_row_the_journal_contradicts_is_left_out_and_a_repaired_row_is_used():
    trades = _prov_trades((1, "AAPL", "BUY", 10, "2026-09-20T15:00:00.000000Z"),
                          (2, "AAPL", "BUY", 5, "2026-10-05T15:00:00.000000Z"))
    mismatch = row("2026-10-05", journal_max_trade_id=1,
                   book_positions='{"AAPL": {"shares": 10, "close": 100}}')
    repaired = row("2026-10-06", journal_max_trade_id=1, repaired_at=at(D("2026-10-07")),
                   book_positions='{"AAPL": {"shares": 15, "close": 100}}')
    c = m.classify_sessions(frame([mismatch, repaired]), trades, D("2026-10-06"))
    assert c["why_not"][D("2026-10-05")].startswith("left out: its holdings don't match the trade journal")
    assert D("2026-10-06") in c["usable"] and c["repaired_used"] == 1


def test_an_unreadable_journal_leaves_out_every_row_with_provenance():
    mism = row("2026-10-05", journal_max_trade_id=1, book_positions="{}")
    c = m.classify_sessions(frame([mism]), None, D("2026-10-05"))
    assert c["why_not"][D("2026-10-05")].startswith("left out:")


# -- intervals ------------------------------------------------------------------------

def test_first_interval_runs_from_the_base_to_the_next_session():
    sess = m.window_sessions(D("2026-09-14"))
    br = m.build_intervals({D("2026-09-10"): {}, D("2026-09-11"): {}, D("2026-09-14"): {}}, sess)
    assert br["intervals"] == [(D("2026-09-10"), D("2026-09-11"), 1), (D("2026-09-11"), D("2026-09-14"), 1)]
    assert br["bridged"] == [] and br["s_covered"] == 2


def test_an_unusable_base_bridges_the_leading_sessions_and_the_weekend_is_not_counted():
    sess = m.window_sessions(D("2026-09-15"))                          # 11, 14, 15 (12 / 13 weekend)
    br = m.build_intervals({D("2026-09-14"): {}, D("2026-09-15"): {}}, sess)
    assert [d for d, _ in br["bridged"]] == [D("2026-09-11"), D("2026-09-14")]
    assert {r for _, r in br["bridged"]} == {"no usable record before it to measure from"}
    assert br["intervals"] == [(D("2026-09-14"), D("2026-09-15"), 1)] and br["n_sessions"] == 3


def test_trailing_sessions_after_the_last_anchor_are_bridged_with_no_return():
    sess = m.window_sessions(D("2026-09-16"))
    br = m.build_intervals({D("2026-09-10"): {}, D("2026-09-11"): {}}, sess)
    assert [d for d, _ in br["bridged"]] == [D("2026-09-14"), D("2026-09-15"), D("2026-09-16")]
    assert {r for _, r in br["bridged"]} == {"no usable record after it"}
    assert br["intervals"] == [(D("2026-09-10"), D("2026-09-11"), 1)]


def test_interior_gap_is_one_interval_with_k_equal_to_its_sessions():
    sess = m.window_sessions(D("2026-09-16"))
    why = {D("2026-09-14"): "no account record", D("2026-09-15"): "no equity figure"}
    br = m.build_intervals({D("2026-09-10"): {}, D("2026-09-11"): {}, D("2026-09-16"): {}}, sess, why)
    assert (D("2026-09-11"), D("2026-09-16"), 3) in br["intervals"]
    assert br["bridged"] == [(D("2026-09-14"), "no account record"), (D("2026-09-15"), "no equity figure")]


def test_no_usable_row_at_all_bridges_everything():
    sess = m.window_sessions(D("2026-09-14"))
    br = m.build_intervals({}, sess)
    assert br["intervals"] == [] and len(br["bridged"]) == 2


# -- interval math -----------------------------------------------------------------------

def test_interval_active_formula_and_sign():
    u, v = {"net_equity": 10000.0, "leverage": 2.0}, {"net_equity": 10100.0}
    r = m.interval_active(u, v, 0.0, 0.0, 100.0, 101.0)
    assert r["r_acct"] == pytest.approx(0.01) and r["r_bench"] == pytest.approx(0.02)
    assert r["active"] == pytest.approx(-0.01)


def test_a_deposit_is_subtracted_a_withdrawal_added_back_and_interest_added_back():
    u, v = {"net_equity": 10000.0, "leverage": 1.0}, {"net_equity": 11000.0}
    assert m.interval_active(u, v, 1000.0, 0.0, 100.0, 100.0)["r_acct"] == pytest.approx(0.0)
    assert m.interval_active(u, {"net_equity": 9000.0}, -1000.0, 0.0, 100.0, 100.0)["r_acct"] == pytest.approx(0.0)
    assert m.interval_active(u, {"net_equity": 9950.0}, 0.0, 50.0, 100.0, 100.0)["r_acct"] == pytest.approx(0.0)


# -- flows ---------------------------------------------------------------------------

def test_validate_flows_signs_and_ignores_the_baseline():
    got = m.validate_flows([
        {"id": "1", "flow_date": "2026-09-10", "flow_type": "baseline", "amount": "9000"},
        {"id": "2", "flow_date": "2026-11-26", "flow_type": "Deposit ", "amount": "500"},
        {"id": "3", "flow_date": "2026-11-27", "flow_type": "withdrawal", "amount": "200.5"}])
    assert got == [(D("2026-11-26"), 500.0), (D("2026-11-27"), -200.5)]


@pytest.mark.parametrize("bad", [
    {"id": "9", "flow_date": "2026-11-26", "flow_type": "gift", "amount": "5"},
    {"id": "9", "flow_date": "2026-11-26", "flow_type": "deposit", "amount": "NaN"},
    {"id": "9", "flow_date": "2026-11-26", "flow_type": "deposit", "amount": "0"},
    {"id": "9", "flow_date": "2026-11-26", "flow_type": "withdrawal", "amount": "-5"},
    {"id": "9", "flow_date": "2026-11-26", "flow_type": "deposit", "amount": ""},
    {"id": "9", "flow_date": "not a date", "flow_type": "deposit", "amount": "5"},
    {"id": "9", "flow_date": "", "flow_type": "withdrawal", "amount": "5"},
])
def test_an_unreadable_flow_row_raises_and_names_the_row(bad):
    with pytest.raises(m.InputError) as e:
        m.validate_flows([bad])
    assert "flow row id 9" in str(e.value)


def test_a_flow_in_the_window_contradicts_the_owners_no_flows_fact():
    parsed = [(D("2026-09-10"), 500.0), (D("2026-11-26"), 500.0), (D("2027-03-01"), 9.0)]
    assert m.flows_contradicting_owner(parsed, D("2027-02-12")) == [(D("2026-11-26"), 500.0)]
    assert m.flows_contradicting_owner([], D("2027-02-12")) == []


# -- interest ------------------------------------------------------------------------------

def ev(txn, etype, amount, day, raw="", ticker=""):
    return {"snaptrade_txn_id": txn, "event_type": etype, "raw_code": raw, "ticker": ticker,
            "amount": str(amount), "event_date": day}


def test_interest_charges_keep_negative_interest_only_as_positive_magnitudes():
    got = m.interest_charges([ev("a", "interest", -12.5, "2026-09-24", "MINT"),
                              ev("b", "interest", 3.0, "2026-09-25", "INT"),       # earned: not added back
                              ev("c", "dividend", 4.0, "2026-09-26", "CDIV", "AAPL"),
                              ev("d", "fee", -5.0, "2026-09-27", "TAX")])
    assert got == [(D("2026-09-24"), 12.5)]


def test_an_unmatched_live_fee_charge_is_margin_interest():
    got = m.interest_charges([ev("live1", "fee", -30.0, "2026-10-30", "FEE")])
    assert got == [(D("2026-10-30"), 30.0)]


# -- interest coverage (the Reports rule) -------------------------------------------------------

LEVERED = [row("2026-10-14", ne=10000.0, lev=2.0)]


def gaps(rows, events, cut):
    return m.interest_gap_months(frame(rows), events, D(cut))


def test_a_levered_month_with_no_interest_is_a_gap_and_a_charge_covers_it():
    assert gaps(LEVERED, [], "2026-11-30") == ["2026-10"]
    assert gaps(LEVERED, [ev("a", "interest", -9.0, "2026-10-30", "MINT")], "2026-11-30") == []


def test_a_month_that_has_not_ended_by_the_cut_is_not_checked():
    feb = [row("2027-02-10")]
    assert gaps(feb, [], "2027-02-12") == []
    assert gaps(feb, [], "2027-02-28") == ["2027-02"]


def test_a_month_with_cash_at_or_above_zero_is_not_checked():
    assert gaps([row("2026-10-14", lev=1.0)], [], "2026-11-30") == []     # cash = 0
    assert gaps([row("2026-10-14", lev=0.5)], [], "2026-11-30") == []


def test_a_positive_interest_row_does_not_cover_a_month():
    assert gaps(LEVERED, [ev("a", "interest", 4.0, "2026-10-30", "INT")], "2026-11-30") == ["2026-10"]


def test_an_unmatched_live_fee_covers_a_month_but_one_matched_to_gold_does_not():
    live = ev("live1", "fee", -30.0, "2026-10-30", "FEE")
    assert gaps(LEVERED, [live], "2026-11-30") == []
    gold = ev("csv:2026-10-29:GOLD::-3000", "fee", -30.0, "2026-10-29", "GOLD")
    assert gaps(LEVERED, [live, gold], "2026-11-30") == ["2026-10"]


def test_an_unusable_row_does_not_make_a_month_levered():
    stale = [row("2026-10-14", cash_as_of=at(D("2026-10-13")))]
    assert gaps(stale, [], "2026-11-30") == []


def test_interest_gap_months_equal_reconcile_periods_on_one_fixture():
    rows = [row("2026-09-10", 10000.0), row("2026-10-14", 10500.0), row("2026-11-05", 10700.0),
            row("2026-11-30", 10800.0), row("2026-12-01", 10900.0, lev=0.5)]
    events = [ev("a", "interest", -20.0, "2026-10-30", "MINT")]
    daily = pd.DataFrame(columns=["snapshot_date", "ticker", "close_price", "shares"])
    recon = pa.reconcile_period(period_start=D("2026-09-11"), period_end=D("2026-12-01"),
                                trades_df=NO_TRADES, account_snapshots_df=frame(rows),
                                daily_snapshots_df=daily, flows=[], income_events=events)
    theirs = recon["income"]["interest_coverage_gap_months"]
    assert theirs == ["2026-11"]                                          # the fixture does exercise a gap
    assert m.interest_gap_months(frame(rows), events, D("2026-12-01")) == theirs


# -- T1 end to end ------------------------------------------------------------------------------

def three_days():
    rows = [row("2026-09-10", 10000.0), row("2026-09-11", 10100.0), row("2026-09-14", 10050.0)]
    spy = {D("2026-09-10"): 100.0, D("2026-09-11"): 101.0, D("2026-09-14"): 100.5}
    return rows, spy


def test_t1_end_to_end_numbers_on_a_hand_fixture():
    rows, spy = three_days()
    t = T1(frame(rows), NO_TRADES, [], [], bench_of(spy), D("2026-09-14"))
    a1 = 0.01 - 2.0 * 0.01
    a2 = -50.0 / 10100.0 - 2.0 * (100.5 / 101.0 - 1.0)
    se = math.sqrt(((a1 - (a1 + a2) / 2) ** 2 + (a2 - (a1 + a2) / 2) ** 2) / 1) * math.sqrt(2)
    assert t["computable"] and t["n_sessions"] == 2 and t["n_bridged"] == 0
    f = t["per_bench"]["SPY"]
    assert f["cum"] == pytest.approx(a1 + a2) and f["se"] == pytest.approx(se)
    assert f["pass_line"] == pytest.approx(2 * se) and f["fail_line"] == pytest.approx(-se)
    assert f["verdict"] == m.CANT_TELL and t["vote"] == m.CANT_TELL
    assert t["closes"]["SPY"] == (D("2026-09-10"), 100.0, D("2026-09-14"), 100.5)
    assert t["largest"][0]["v"] == D("2026-09-11")                         # |-1.0%| is the largest


def test_a_three_session_gap_is_one_observation_with_k_3_and_the_prior_leverage():
    cut = D("2026-10-23")
    sessions = m.window_sessions(cut)
    rows = [row("2026-09-10", 10000.0, lev=2.0), row("2026-09-11", 10200.0, lev=3.0),
            row("2026-09-14", ne=None), row("2026-09-15", ne=None)]
    rows += [row(d, 10400.0, lev=1.0) for d in sessions if d >= D("2026-09-16")]
    spy = {m.WINDOW_BASE: 100.0, D("2026-09-11"): 100.0}
    spy.update({d: 102.0 for d in sessions if d >= D("2026-09-16")})
    paid = [ev("i1", "interest", -1.0, "2026-09-24", "MINT")]       # September's interest is recorded
    t = T1(frame(rows), NO_TRADES, [], paid, bench_of(spy), cut)
    assert (D("2026-09-11"), D("2026-09-16"), 3) in t["intervals"]
    assert t["n_bridged"] == 2 and t["computable"]
    expected = (10400.0 - 10200.0) / 10200.0 - 3.0 * (102.0 / 100.0 - 1.0)   # L_u = 3.0, the 09-11 row
    top = t["largest"][0]
    assert top["k"] == 3 and top["v"] == D("2026-09-16") and top["active"] == pytest.approx(expected)


def test_a_bridged_share_over_ten_percent_withholds_every_figure():
    rows = [row("2026-09-10", 10000.0), row("2026-09-11", 10100.0)]
    spy = {D("2026-09-10"): 100.0, D("2026-09-11"): 101.0}
    t = T1(frame(rows), NO_TRADES, [], [], bench_of(spy), D("2026-09-16"))
    assert not t["computable"] and t["vote"] == m.NOT_COMPUTABLE
    assert t["per_bench"] == {} and t["largest"] == [] and t["closes"] == {} and t["figures_withheld"]
    assert any("sessions bridged" in r for r in t["reasons"])


def test_a_missing_benchmark_bar_at_an_endpoint_raises_and_is_never_bridged():
    rows, spy = three_days()
    del spy[D("2026-09-11")]
    with pytest.raises(m.BenchmarkGap) as e:
        T1(frame(rows), NO_TRADES, [], [], bench_of(spy), D("2026-09-14"))
    assert "SPY" in str(e.value) and "2026-09-11" in str(e.value)
    rows, spy = three_days()
    with pytest.raises(m.BenchmarkGap):
        T1(frame(rows), NO_TRADES, [], [], {"SPY": spy, "QQQ": {**spy, D("2026-09-14"): float("nan")}},
                     D("2026-09-14"))


def test_one_measured_interval_is_not_computable_too_few():
    rows = [row("2026-09-10", 10000.0), row("2026-09-11", 10100.0)]
    spy = {D("2026-09-10"): 100.0, D("2026-09-11"): 101.0}
    t = T1(frame(rows), NO_TRADES, [], [], bench_of(spy), D("2026-09-11"))
    assert not t["computable"]
    assert "too few measured sessions to estimate the uncertainty" in t["reasons"]


def test_a_flow_is_subtracted_in_the_interval_holding_its_date():
    rows = [row("2026-11-24", 10000.0), row("2026-11-25", 10000.0), row("2026-11-27", 12000.0),
            row("2026-11-30", 12000.0)]
    flows = [{"id": "5", "flow_date": "2026-11-26", "flow_type": "deposit", "amount": "2000"}]
    spy = {D("2026-11-24"): 100.0, D("2026-11-25"): 100.0, D("2026-11-27"): 100.0, D("2026-11-30"): 100.0}
    t = T1(frame(rows), NO_TRADES, flows, [], bench_of(spy), D("2026-11-30"))
    assert t["flows_used"] == [(D("2026-11-26"), 2000.0)]                   # Thanksgiving: next interval
    assert t["intervals"][1] == (D("2026-11-25"), D("2026-11-27"), 1) and t["flow_sums"] == [0.0, 2000.0, 0.0]
    assert all(r["active"] == pytest.approx(0.0) for r in t["largest"]) if t["largest"] else True


def test_a_withdrawal_is_added_back_a_base_day_deposit_and_a_baseline_are_not_used():
    rows = [row("2026-09-10", 10000.0), row("2026-09-11", 9000.0), row("2026-09-14", 9000.0)]
    flows = [{"id": "1", "flow_date": "2026-09-10", "flow_type": "baseline", "amount": "10000"},
             {"id": "2", "flow_date": "2026-09-10", "flow_type": "deposit", "amount": "700"},
             {"id": "3", "flow_date": "2026-09-11", "flow_type": "withdrawal", "amount": "1000"}]
    spy = {D("2026-09-10"): 100.0, D("2026-09-11"): 100.0, D("2026-09-14"): 100.0}
    t = T1(frame(rows), NO_TRADES, flows, [], bench_of(spy), D("2026-09-14"))
    assert t["flows_used"] == [(D("2026-09-11"), -1000.0)] and t["flows_outside"] == 1
    assert t["flow_sums"] == [-1000.0, 0.0]


def test_an_interest_event_on_a_saturday_lands_in_the_interval_ending_monday():
    rows = [row("2026-10-30", 10000.0), row("2026-11-02", 9990.0)]
    spy = {D("2026-10-30"): 100.0, D("2026-11-02"): 100.0}
    t = T1(frame(rows), NO_TRADES, [], [ev("i1", "interest", -10.0, "2026-10-31", "MINT")],
                     bench_of(spy), D("2026-11-02"))
    assert t["interest_sums"] == [10.0] and t["interest_total"] == 10.0
    assert t["intervals"] == [(D("2026-10-30"), D("2026-11-02"), 1)]


def test_flows_and_interest_outside_every_interval_are_listed_not_used():
    rows = [row("2026-09-10", 10000.0), row("2026-09-11", 10000.0)]
    spy = {D("2026-09-10"): 100.0, D("2026-09-11"): 100.0}
    flows = [{"id": "1", "flow_date": "2026-09-16", "flow_type": "deposit", "amount": "50"}]
    t = T1(frame(rows), NO_TRADES, flows, [ev("i", "interest", -5.0, "2026-09-16", "MINT")],
                     bench_of(spy), D("2026-09-16"))
    assert t["flows_unused"] == [(D("2026-09-16"), 50.0)] and t["interest_unused"] == [(D("2026-09-16"), 5.0)]
    assert t["flows_used"] == [] and t["interest_total"] == 0.0


def test_an_unreadable_flow_aborts_compute_t1():
    rows, spy = three_days()
    with pytest.raises(m.InputError):
        T1(frame(rows), NO_TRADES, [{"id": "7", "flow_date": "2026-09-11",
                                               "flow_type": "deposit", "amount": "NaN"}],
                     [], bench_of(spy), D("2026-09-14"))


# -- section 2 -----------------------------------------------------------------------------

def sale(tk, day, bucket="engine_aligned"):
    return {"ticker": tk, "sell_date": D(day), "bucket": bucket}


USABLE = {D("2026-09-30"): {"leverage": 2.0}, D("2026-10-14"): {"leverage": 3.0}}


def test_only_engine_aligned_sales_count_and_two_rows_for_one_ticker_day_are_one_sale():
    cl = [sale("AAA", "2026-10-15"), sale("aaa", "2026-10-15"), sale("BBB", "2026-10-15", "self_initiated"),
          sale("CCC", "2026-10-15", "stop_unlogged")]
    got = m.context_sales(cl, USABLE, D("2027-02-12"))
    assert [(s["ticker"], s["sell_date"]) for s in got] == [("AAA", D("2026-10-15"))]


def test_sales_outside_the_window_or_on_a_non_session_are_not_in_the_population():
    cl = [sale("A", "2026-09-10"), sale("B", "2026-10-03"), sale("C", "2027-02-16"), sale("D", "2026-09-11")]
    got = m.context_sales(cl, USABLE, D("2027-02-12"))
    assert [s["ticker"] for s in got] == ["D"]


def test_exactly_thirty_sessions_to_the_cut_is_matured_and_twenty_nine_is_not():
    end = m.session_after(D("2026-10-15"), 30)
    assert m.context_sales([sale("A", "2026-10-15")], USABLE, end)[0]["mature"] is True
    prev = m.session_after(D("2026-10-15"), 29)
    assert m.context_sales([sale("A", "2026-10-15")], USABLE, prev)[0]["mature"] is False


def test_leverage_is_the_last_usable_row_strictly_before_the_sale():
    cl = [sale("A", "2026-10-14"), sale("B", "2026-10-15")]
    got = {s["ticker"]: s["lev"] for s in m.context_sales(cl, USABLE, D("2027-02-12"))}
    assert got == {"A": 2.0, "B": 3.0}                           # a sale on 10-14 reads 09-30, not 10-14
    assert m.context_sales([sale("Z", "2026-09-11")], {D("2026-09-11"): {"leverage": 9.0}},
                           D("2027-02-12"))[0]["lev"] is None


def test_sale_grade_formula_and_sign_on_a_hand_fixture():
    # name 100 -> 110 (+10%), SPY 200 -> 210 (+5%), leverage 2, beta 1.2: 10 - 2 x 1.2 x 5 = -2
    assert m.sale_grade(100.0, 110.0, 200.0, 210.0, 2.0, 1.2) == pytest.approx(-2.0)
    assert m.sale_grade(100.0, 90.0, 200.0, 200.0, 2.0, 1.0) == pytest.approx(-10.0)   # protected money
    assert m.sale_grade(100.0, 130.0, 200.0, 200.0, 2.0, 1.0) == pytest.approx(30.0)   # cost money


@pytest.mark.parametrize("args", [
    (None, 110.0, 200.0, 210.0, 2.0, 1.2), (100.0, 110.0, 0.0, 210.0, 2.0, 1.2),
    (100.0, 110.0, 200.0, 210.0, None, 1.2), (100.0, 110.0, 200.0, 210.0, 2.0, None),
    (100.0, float("nan"), 200.0, 210.0, 2.0, 1.2), (100.0, 110.0, 200.0, 210.0, 2.0, 0.0)])
def test_sale_grade_is_none_when_any_input_is_missing_or_not_positive(args):
    assert m.sale_grade(*args) is None


def test_nine_graded_sales_is_no_read_and_ten_prints_the_summary():
    nine = m.context_summary([-1.0] * 9)
    assert nine["n"] == 9 and not nine["read"] and nine["text"] == "fewer than 10 graded sales: no read"
    assert nine["mean"] is None and nine["median"] is None
    ten = m.context_summary([-2.0] * 4 + [1.0] * 6)
    assert ten["n"] == 10 and ten["read"]
    assert ten["mean"] == pytest.approx(-0.2) and ten["median"] == pytest.approx(1.0)
    assert ten["share_protected_pct"] == pytest.approx(40.0)


# -- P13: no figure before a read; double-count advisory -----------------------------------

def test_compute_t1_refuses_a_pre_read_call():
    rows = [row("2026-09-10"), row("2026-09-11")]
    spy = {D("2026-09-10"): 100.0, D("2026-09-11"): 100.0}
    args = (frame(rows), NO_TRADES, [], [], bench_of(spy), D("2026-09-11"))
    for bad in (D("2027-01-05"), D("2027-02-14"), D("2027-03-01")):          # not a read date
        with pytest.raises(m.InputError):
            m.compute_t1(*args, read=bad)
    with pytest.raises(m.InputError):                                         # the cut is not before the read
        m.compute_t1(frame(rows), NO_TRADES, [], [], bench_of(spy), READ, read=READ)
    assert m.compute_t1(*args, read=READ)["n_sessions"] == 1


def test_coverage_counts_unrecognised_interest_pairs_between_csv_and_live():
    live = ev("live1", "fee", -30.0, "2026-10-30", "FEE")
    csv = ev("csv:2026-10-30:MINT::-3000", "interest", -30.0, "2026-10-30", "MINT")
    assert m.interest_near_duplicates([live]) == 0
    assert m.interest_near_duplicates([live, csv]) == 0          # already one event under the dedup bucket
    other = ev("live2", "interest", -12.0, "2026-10-30", "INT")
    other_csv = ev("csv:2026-10-30:XYZ::-1200", "fee", -12.0, "2026-10-30", "GOLD")
    assert m.interest_near_duplicates([other, other_csv]) == 1   # same cents and date, different bucket

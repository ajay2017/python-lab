"""PremarketBehindPrevCloseGuard C2 (docs/plans/premarket-behind-close-guard.md; owner Q1 = B).

`behind_close_guard` decides whether a held name exactly ONE session behind may have its stop
judged on Finnhub's price for the missing session M, and words it.  Pure: the clock is passed in.

Unless a case says otherwise: now = Wed 2026-12-16 08:00 ET, M = Tue 2026-12-15, one session
behind, Yahoo's range for M = 228.10 to 236.40.  Epoch stamps are built from ET datetimes in the
tests, never hardcoded."""
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from stock_analyzer import act_today_precedence as atp
from stock_analyzer import behind_close_guard as g
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast

M = date(2026, 12, 15)
NOW = ET.localize(datetime(2026, 12, 16, 8, 0))
RNG = {"low": 228.10, "high": 236.40}


def et(y, m, d, hh=0, mm=0, ss=0):
    return ET.localize(datetime(y, m, d, hh, mm, ss))


def ts(dt):
    return dt.timestamp()


def utc_ts(y, m, d, hh, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=timezone.utc).timestamp()


def q(t, c=231.75, pc=229.00, **kw):
    out = {"c": c, "pc": pc, "t": t, "h": 236.4, "l": 228.1, "o": 229.0}
    out.update(kw)
    return out


def dec(quote, *, rng=RNG, m=M, sb=1, now=NOW):
    return g.decide(quote=quote, session_range=rng, missing_session=m, sessions_behind=sb,
                    now_et=now)


# ── the session rule: official close (pc) when Finnhub has rolled ────────────

def test_case1_last_trade_inside_the_missing_session_is_used():
    r = dec(q(ts(et(2026, 12, 15, 16, 0))))
    assert (r["state"], r["basis"], r["price"]) == (g.USED, g.LAST_TRADE, 231.75)
    assert r["reason"] is None and r["session"] == M and r["quote_session"] == M
    assert (r["low"], r["high"]) == (228.10, 236.40)


def test_case2_rolled_quote_uses_pc_as_the_official_close():
    r = dec(q(ts(et(2026, 12, 16, 7, 59)), c=240.0, pc=231.75))
    assert (r["state"], r["basis"], r["price"]) == (g.USED, g.OFFICIAL_CLOSE, 231.75)
    assert r["quote_session"] == date(2026, 12, 16)


def test_case3_a_quote_from_the_session_before_is_the_wrong_session():
    r = dec(q(ts(et(2026, 12, 14, 16, 0))))
    assert (r["state"], r["reason"]) == (g.NOT_USED, "wrong_session")
    assert r["quote_session"] == date(2026, 12, 14)


def test_case4_one_second_after_the_close_is_outside_hours():
    r = dec(q(ts(et(2026, 12, 15, 16, 0, 1))))
    assert (r["state"], r["reason"]) == (g.NOT_USED, "outside_hours")


def test_case5_an_evening_stamp_is_read_on_its_et_date_not_the_utc_date():
    # 20:00 ET on 12-15 is 01:00Z on 12-16: the UTC date would read as "today" and roll
    stamp = datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc).timestamp()
    r = dec(q(stamp, c=231.75, pc=100.0))
    assert (r["state"], r["reason"]) == (g.NOT_USED, "outside_hours")
    assert r["quote_session"] == M


def test_case6_the_last_second_of_the_session_is_inside():
    assert dec(q(ts(et(2026, 12, 15, 15, 59, 58))))["state"] == g.USED
    assert dec(q(ts(et(2026, 12, 15, 16, 0, 0))))["state"] == g.USED     # both ends inclusive
    assert dec(q(ts(et(2026, 12, 15, 9, 30, 0))))["state"] == g.USED
    assert dec(q(ts(et(2026, 12, 15, 9, 29, 59))))["reason"] == "outside_hours"


# ── the range bound ──────────────────────────────────────────────────────────

def test_case7_a_rolled_pc_outside_yahoos_range_is_not_used():
    r = dec(q(ts(et(2026, 12, 16, 7, 59)), pc=240.0))
    assert (r["state"], r["reason"]) == (g.NOT_USED, "outside_range")
    assert r["price"] == 240.0 and (r["low"], r["high"]) == (228.10, 236.40)


def test_case7a_a_price_at_the_low_is_used():
    assert dec(q(ts(et(2026, 12, 15, 16, 0)), c=228.10))["state"] == g.USED
    assert dec(q(ts(et(2026, 12, 15, 16, 0)), c=236.40))["state"] == g.USED


def test_case7b_float_noise_in_the_low_does_not_exclude_the_price():
    rng = {"low": 228.10000610351562, "high": 236.40}
    assert dec(q(ts(et(2026, 12, 15, 16, 0)), c=228.10), rng=rng)["state"] == g.USED


def test_case7c_a_cent_below_the_low_is_outside_the_range():
    r = dec(q(ts(et(2026, 12, 15, 16, 0)), c=228.09))
    assert (r["state"], r["reason"]) == (g.NOT_USED, "outside_range")


@pytest.mark.parametrize("rng", [
    None, {}, {"low": float("nan"), "high": 236.4}, {"low": 228.1, "high": None},
    {"low": 240.0, "high": 230.0}, {"low": float("inf"), "high": 236.4}, "x"])
def test_case8_a_missing_or_bad_range_is_unchecked(rng):
    r = dec(q(ts(et(2026, 12, 15, 16, 0))), rng=rng)
    assert (r["state"], r["reason"]) == (g.UNCHECKED, "range_unavailable")


# ── quotes that can't be read ────────────────────────────────────────────────

@pytest.mark.parametrize("quote,reason", [
    (None, "quote_unavailable"),
    ({}, "bad_timestamp"),
    ("x", "quote_unavailable"),
    (q(ts(et(2026, 12, 15, 16, 0)), c=0), "quote_unavailable"),
    (q(ts(et(2026, 12, 15, 16, 0)), c=None), "quote_unavailable"),
    (q(ts(et(2026, 12, 15, 16, 0)), c=float("nan")), "quote_unavailable"),
    (q(0), "bad_timestamp"),
    (q(None), "bad_timestamp"),
    (q(float("nan")), "bad_timestamp"),
    (q(-5), "bad_timestamp"),
    (q("abc"), "bad_timestamp"),
    (q(1e30), "bad_timestamp"),
    (q(ts(et(2026, 12, 16, 7, 59)), pc=0), "quote_unavailable"),
    (q(ts(et(2026, 12, 16, 7, 59)), pc=None), "quote_unavailable"),
])
def test_case9_an_unreadable_quote_is_unchecked_never_used(quote, reason):
    r = dec(quote)
    assert (r["state"], r["reason"]) == (g.UNCHECKED, reason)
    assert r["price"] is None or r["state"] != g.USED


def test_case16_a_future_timestamp_is_a_bad_timestamp():
    r = dec(q(ts(NOW + timedelta(minutes=1))))
    assert (r["state"], r["reason"]) == (g.UNCHECKED, "bad_timestamp")


@pytest.mark.parametrize("kw", [
    {"now": datetime(2026, 12, 16, 8, 0)},        # naive clock
    {"now": None},
    {"m": "2026-12-15"},                           # not a date
    {"m": datetime(2026, 12, 15)},                 # a datetime is not a session date
])
def test_bad_input_is_unchecked(kw):
    r = dec(q(ts(et(2026, 12, 15, 16, 0))), **kw)
    assert (r["state"], r["reason"]) == (g.UNCHECKED, "bad_input")


@pytest.mark.parametrize("sb", [None, "1", 1.0, True])
def test_an_unreadable_session_count_is_bad_input(sb):
    assert dec(q(ts(et(2026, 12, 15, 16, 0))), sb=sb)["reason"] == "bad_input"


@pytest.mark.parametrize("sb", [0, 2, 3, -1])
def test_case11_not_exactly_one_session_behind_is_too_far(sb):
    r = dec(q(ts(et(2026, 12, 15, 16, 0))), sb=sb)
    assert (r["state"], r["reason"]) == (g.NOT_USED, "too_far_behind")


def test_pick_close_gives_no_state_for_a_candidate_and_the_reason_otherwise():
    ok = g.pick_close(q(ts(et(2026, 12, 15, 16, 0))), missing_session=M, now_et=NOW)
    assert ok["state"] is None and ok["price"] == 231.75 and ok["basis"] == g.LAST_TRADE
    bad = g.pick_close(q(ts(et(2026, 12, 14, 16, 0))), missing_session=M, now_et=NOW)
    assert (bad["state"], bad["reason"]) == (g.NOT_USED, "wrong_session")
    assert g.pick_close(None, missing_session=M, now_et=NOW)["reason"] == "quote_unavailable"


# ── the time-context matrix ──────────────────────────────────────────────────

def test_case12_monday_morning_after_a_friday_missing_session():
    now = et(2026, 12, 21, 8, 0)
    m = date(2026, 12, 18)
    r = dec(q(ts(et(2026, 12, 18, 16, 0))), m=m, now=now)
    assert (r["state"], r["basis"]) == (g.USED, g.LAST_TRADE)
    r = dec(q(ts(et(2026, 12, 21, 7, 30)), pc=231.75), m=m, now=now)
    assert (r["state"], r["basis"]) == (g.USED, g.OFFICIAL_CLOSE)
    # a Saturday / Sunday stamp is neither
    assert dec(q(ts(et(2026, 12, 19, 10, 0))), m=m, now=now)["reason"] == "wrong_session"


def test_case13_the_day_after_a_monday_holiday():
    now = et(2027, 1, 19, 8, 0)           # Tue after MLK Mon 2027-01-18
    m = date(2027, 1, 15)
    r = dec(q(ts(et(2027, 1, 15, 16, 0))), m=m, now=now)
    assert (r["state"], r["basis"]) == (g.USED, g.LAST_TRADE)
    r = dec(q(ts(et(2027, 1, 19, 7, 30)), pc=231.75), m=m, now=now)
    assert (r["state"], r["basis"]) == (g.USED, g.OFFICIAL_CLOSE)
    r = dec(q(ts(et(2027, 1, 18, 12, 0))), m=m, now=now)       # a stamp on the holiday
    assert (r["state"], r["reason"]) == (g.NOT_USED, "wrong_session")


def test_case14_an_early_close_session_ends_at_one_oclock():
    now = et(2026, 12, 28, 8, 0)          # Mon after Thu 12-24 (early close) and Fri 12-25 (holiday)
    m = date(2026, 12, 24)
    assert dec(q(ts(et(2026, 12, 24, 13, 0))), m=m, now=now)["state"] == g.USED
    r = dec(q(ts(et(2026, 12, 24, 16, 0))), m=m, now=now)
    assert (r["state"], r["reason"]) == (g.NOT_USED, "outside_hours")


def test_case14a_the_morning_after_thanksgiving():
    now = et(2026, 11, 27, 8, 0)          # Fri 11-27; Thu 11-26 was a holiday
    m = date(2026, 11, 25)
    assert dec(q(ts(et(2026, 11, 25, 16, 0))), m=m, now=now)["state"] == g.USED


def test_case15_the_monday_after_the_spring_dst_change():
    now = et(2027, 3, 15, 8, 0)
    m = date(2027, 3, 12)                 # Friday, still EST: 16:00 EST = 21:00Z
    r = dec(q(utc_ts(2027, 3, 12, 21, 0)), m=m, now=now)
    assert (r["state"], r["basis"]) == (g.USED, g.LAST_TRADE)
    assert dec(q(utc_ts(2027, 3, 12, 21, 1)), m=m, now=now)["reason"] == "outside_hours"


def test_case15a_the_monday_after_the_fall_dst_change():
    now = et(2026, 11, 2, 8, 0)
    m = date(2026, 10, 30)                # Friday, still EDT: 16:00 EDT = 20:00Z
    assert dec(q(utc_ts(2026, 10, 30, 20, 0)), m=m, now=now)["state"] == g.USED
    assert dec(q(utc_ts(2026, 10, 30, 20, 1)), m=m, now=now)["reason"] == "outside_hours"
    # Monday's own premarket stamp after the change: 07:30 EST = 12:30Z
    r = dec(q(utc_ts(2026, 11, 2, 12, 30), pc=231.75), m=m, now=now)
    assert (r["state"], r["basis"]) == (g.USED, g.OFFICIAL_CLOSE)


def test_a_stamp_dated_after_today_is_a_future_timestamp():
    r = dec(q(ts(et(2026, 12, 17, 9, 0))))
    assert r["reason"] == "bad_timestamp"


# ── breach_view ──────────────────────────────────────────────────────────────

def _check(price, *, basis=g.LAST_TRADE, state=g.USED, session=M, **kw):
    return {"state": state, "reason": None, "price": price, "basis": basis, "session": session,
            "quote_session": session, "quote_at": NOW, "low": 90.0, "high": 110.0, **kw}


@pytest.mark.parametrize("price,breach", [(100.00, True), (100.04, True), (100.06, False)])
def test_case17_the_breach_rule_is_the_live_pages_rule(price, breach):
    row = {"Ticker": "CRWD", "Stop": 100.00, "Price": 105.0}
    bv = g.breach_view({"CRWD": _check(price)}, "CRWD", row)
    assert (bv is not None) is breach
    assert (bv is not None) == atp.is_stop_breached(price, 100.00)
    if bv is not None:
        assert bv["gap"] == atp.gap_to_stop_pct(price, 100.00)


def test_breach_view_returns_a_local_row_and_never_mutates_the_frame():
    df = pd.DataFrame([{"Ticker": "CRWD", "Stop": 100.0, "Price": 105.0,
                        "Stop Last Close": 105.0, "Stop Last Session": "2026-12-14"}])
    before = df.copy(deep=True)
    row = df.iloc[0]
    bv = g.breach_view({"CRWD": _check(99.0, basis=g.OFFICIAL_CLOSE)}, "crwd", row)
    assert bv["price"] == 99.0 and bv["basis"] == g.OFFICIAL_CLOSE and bv["session"] == M
    assert bv["row"]["Stop Last Close"] == 99.0 and bv["row"]["Stop Last Session"] == "2026-12-15"
    assert bv["row"]["Price"] == 105.0 and bv["row"]["Stop"] == 100.0
    pd.testing.assert_frame_equal(df, before)
    assert row["Stop Last Close"] == 105.0


@pytest.mark.parametrize("checks", [
    None, {}, {"AAA": _check(99.0)}, {"CRWD": None},
    {"CRWD": _check(99.0, state=g.NOT_USED)}, {"CRWD": _check(99.0, state=g.UNCHECKED)},
    {"CRWD": _check(None)}, {"CRWD": _check(float("nan"))}, {"CRWD": _check(0)},
    {"CRWD": _check(99.0, session="2026-12-15")}])
def test_breach_view_needs_a_used_check_with_a_real_price(checks):
    assert g.breach_view(checks, "CRWD", {"Ticker": "CRWD", "Stop": 100.0}) is None


@pytest.mark.parametrize("stop", [None, float("nan"), 0, -1, "x"])
def test_breach_view_needs_a_real_stop(stop):
    assert g.breach_view({"CRWD": _check(99.0)}, "CRWD", {"Ticker": "CRWD", "Stop": stop}) is None


def test_breach_view_never_raises_on_a_bad_row():
    assert g.breach_view({"CRWD": _check(99.0)}, "CRWD", None) is None
    assert g.breach_view({"CRWD": _check(99.0)}, None, {"Stop": 100.0}) is None


# ── check_behind ─────────────────────────────────────────────────────────────

def _cov(*names, sb=1, exp="2026-12-15", last="2026-12-14"):
    return {"state": "gaps", "expected_session": exp,
            "behind": [{"ticker": t, "last_bar": last, "sessions_behind": sb} for t in names]}


def _port(*rows):
    """(ticker, stop) or (ticker, stop, gap) rows; gap defaults to +1.2 (above its stop)."""
    return pd.DataFrame([{"Ticker": r[0], "Stop": r[1], "Price": 105.0,
                          "Gap to Stop (%)": r[2] if len(r) > 2 else 1.2} for r in rows])


class _Fetch:
    def __init__(self, quote=None, rng=RNG, exc=None, range_exc=None):
        self.quote, self.rng, self.exc, self.range_exc = quote, rng, exc, range_exc
        self.q_calls, self.r_calls = [], []

    def fetch_quote(self, t):
        self.q_calls.append(t)
        if self.exc:
            raise self.exc
        return self.quote

    def fetch_range(self, t, m):
        self.r_calls.append((t, m))
        if self.range_exc:
            raise self.range_exc
        return self.rng


def chk(cov, port, f, ready=True, now=NOW):
    return g.check_behind(cov, port, now_et=now, fetch_quote=f.fetch_quote,
                          fetch_range=f.fetch_range, quote_ready=ready)


GOOD_Q = q(ts(et(2026, 12, 15, 16, 0)))


def test_no_coverage_is_none_and_no_behind_names_is_an_empty_map_with_no_fetch():
    f = _Fetch(GOOD_Q)
    assert chk(None, _port(("CRWD", 100.0)), f) is None
    assert chk({"state": "full", "behind": []}, _port(("CRWD", 100.0)), f) == {}
    assert chk({"state": "full"}, _port(("CRWD", 100.0)), f) == {}
    assert f.q_calls == [] and f.r_calls == []


def test_a_used_check_carries_the_ticker_and_the_count_for_the_wording():
    f = _Fetch(GOOD_Q)
    out = chk(_cov("CRWD"), _port(("CRWD", 100.0)), f)
    r = out["CRWD"]
    assert r["state"] == g.USED and r["ticker"] == "CRWD" and r["sessions_behind"] == 1
    assert r["last_bar"] == "2026-12-14"
    assert f.q_calls == ["CRWD"] and f.r_calls == [("CRWD", M)]


def test_case10_an_unconfigured_source_fetches_nothing():
    f = _Fetch(GOOD_Q)
    r = chk(_cov("CRWD"), _port(("CRWD", 100.0)), f, ready=False)["CRWD"]
    assert (r["state"], r["reason"]) == (g.UNCHECKED, "source_not_configured")
    assert f.q_calls == [] and f.r_calls == []


def test_case11_two_sessions_behind_fetches_nothing():
    f = _Fetch(GOOD_Q)
    r = chk(_cov("CRWD", sb=2), _port(("CRWD", 100.0)), f)["CRWD"]
    assert (r["state"], r["reason"]) == (g.NOT_USED, "too_far_behind")
    assert f.q_calls == [] and f.r_calls == []


@pytest.mark.parametrize("gap", [0.0, -0.1, -2.5])
def test_a_name_already_breached_on_the_older_close_is_not_used_and_fetches_nothing(gap):
    f = _Fetch(GOOD_Q)
    r = chk(_cov("CRWD"), _port(("CRWD", 100.0, gap)), f)["CRWD"]
    assert (r["state"], r["reason"]) == (g.NOT_USED, "breached_on_older_close")
    assert f.q_calls == [] and f.r_calls == []
    assert g.footer_sentence(r, LB) is None and g.alert_note(r, LB) is None
    assert g.failure_item_suffix(r) is None


@pytest.mark.parametrize("gap", [None, float("nan"), "x", float("inf")])
def test_a_row_with_an_unreadable_gap_is_no_gap_and_fetches_nothing(gap):
    f = _Fetch(GOOD_Q)
    r = chk(_cov("CRWD"), _port(("CRWD", 100.0, gap)), f)["CRWD"]
    assert (r["state"], r["reason"]) == (g.UNCHECKED, "no_gap")
    assert f.q_calls == [] and f.r_calls == []
    assert g.footer_sentence(r, LB) is None


def test_a_row_with_no_gap_column_is_no_gap():
    f = _Fetch(GOOD_Q)
    port = pd.DataFrame([{"Ticker": "CRWD", "Stop": 100.0, "Price": 105.0}])
    assert chk(_cov("CRWD"), port, f)["CRWD"]["reason"] == "no_gap"
    assert f.q_calls == []


def test_the_stop_check_comes_before_the_gap_checks():
    f = _Fetch(GOOD_Q)
    assert chk(_cov("CRWD"), _port(("CRWD", None, -1.0)), f)["CRWD"]["reason"] == "no_stop"


def test_a_name_with_no_usable_stop_is_no_stop_and_fetches_nothing():
    f = _Fetch(GOOD_Q)
    for port in (_port(("CRWD", None)), _port(("CRWD", float("nan"))), _port(("CRWD", 0)),
                 _port(("OTHER", 100.0)), None, pd.DataFrame()):
        r = chk(_cov("CRWD"), port, f)["CRWD"]
        assert (r["state"], r["reason"]) == (g.UNCHECKED, "no_stop")
    assert f.q_calls == [] and f.r_calls == []


def test_the_range_is_fetched_only_when_the_quote_gave_a_candidate():
    f = _Fetch(q(ts(et(2026, 12, 14, 16, 0))))                  # the wrong session
    r = chk(_cov("CRWD"), _port(("CRWD", 100.0)), f)["CRWD"]
    assert r["reason"] == "wrong_session" and f.q_calls == ["CRWD"] and f.r_calls == []
    f = _Fetch(None)
    assert chk(_cov("CRWD"), _port(("CRWD", 100.0)), f)["CRWD"]["reason"] == "quote_unavailable"
    assert f.r_calls == []


def test_a_raising_fetcher_reads_as_none():
    f = _Fetch(GOOD_Q, exc=RuntimeError("down"))
    r = chk(_cov("CRWD"), _port(("CRWD", 100.0)), f)["CRWD"]
    assert (r["state"], r["reason"]) == (g.UNCHECKED, "quote_unavailable")
    f = _Fetch(GOOD_Q, range_exc=RuntimeError("yahoo down"))
    r = chk(_cov("CRWD"), _port(("CRWD", 100.0)), f)["CRWD"]
    assert (r["state"], r["reason"]) == (g.UNCHECKED, "range_unavailable")


def test_each_behind_name_gets_its_own_result():
    f = _Fetch(GOOD_Q)
    out = chk(_cov("CRWD", "snow"), _port(("CRWD", 100.0), ("SNOW", 100.0)), f)
    assert set(out) == {"CRWD", "SNOW"} and f.q_calls == ["CRWD", "SNOW"]


def test_check_behind_never_raises():
    assert g.check_behind({"behind": [object()]}, None, now_et=NOW, fetch_quote=None,
                          fetch_range=None, quote_ready=True) is None
    assert g.check_behind(_cov("CRWD", exp="junk"), _port(("CRWD", 100.0)), now_et=NOW,
                          fetch_quote=lambda t: GOOD_Q, fetch_range=lambda t, m: RNG,
                          quote_ready=True)["CRWD"]["reason"] == "bad_input"


# ── wording ──────────────────────────────────────────────────────────────────

def _used(basis):
    return {"state": g.USED, "reason": None, "price": 231.75, "basis": basis, "session": M,
            "quote_session": M, "quote_at": NOW, "low": 228.10, "high": 236.40,
            "ticker": "CRWD", "sessions_behind": 1}


LB = "2026-12-14"


def test_alert_note_official_close():
    assert g.alert_note(_used(g.OFFICIAL_CLOSE), LB) == (
        "Judged on Finnhub's Tue Dec 15 close ($231.75): the price history still ends "
        "Mon Dec 14, so check the live price before acting.")


def test_alert_note_last_trade():
    assert g.alert_note(_used(g.LAST_TRADE), LB) == (
        "Judged on Finnhub's last Tue Dec 15 trade ($231.75; the official close can differ by "
        "a few cents): the price history still ends Mon Dec 14, so check the live price "
        "before acting.")


def test_failure_item_suffix_used_only():
    assert g.failure_item_suffix(_used(g.OFFICIAL_CLOSE)) == (
        "stop checked on Finnhub's Tue Dec 15 close $231.75")
    assert g.failure_item_suffix(_used(g.LAST_TRADE)) == (
        "stop checked on Finnhub's last Tue Dec 15 trade $231.75")
    assert g.failure_item_suffix({**_used(g.LAST_TRADE), "state": g.NOT_USED}) is None
    assert g.failure_item_suffix({**_used(g.LAST_TRADE), "state": g.UNCHECKED}) is None
    assert g.failure_item_suffix(None) is None


def test_note_and_footer_are_none_for_a_check_that_was_not_used():
    c = {**_used(g.LAST_TRADE), "state": g.NOT_USED, "reason": "outside_range"}
    assert g.alert_note(c, LB) is None
    assert g.alert_note(None, LB) is None


def test_footer_sentence_used_official_close_and_last_trade():
    assert g.footer_sentence(_used(g.OFFICIAL_CLOSE), LB) == (
        "CRWD's price history ends Mon Dec 14, 1 session before the Tue Dec 15 close this "
        "check needs. Its stop was checked on Finnhub's Tue Dec 15 close ($231.75, inside "
        "Yahoo's Tue Dec 15 range $228.10 to $236.40) instead; its exit and risk-off checks used the "
        "older close. Check the live price before acting.")
    assert "checked on Finnhub's last Tue Dec 15 trade ($231.75, inside" in g.footer_sentence(
        _used(g.LAST_TRADE), LB)


@pytest.mark.parametrize("reason,extra,text", [
    ("quote_unavailable", {}, "Finnhub's quote couldn't be read"),
    ("bad_timestamp", {}, "Finnhub's quote couldn't be read"),
    ("source_not_configured", {}, "Finnhub isn't set up for this job"),
    ("wrong_session", {"quote_session": date(2026, 12, 14)}, "Finnhub's quote is from Mon Dec 14"),
    ("outside_hours", {}, "Finnhub's last trade is stamped outside the Tue Dec 15 session"),
    ("outside_range", {"price": 240.0},
     "Finnhub's $240.00 is outside Yahoo's Tue Dec 15 range $228.10 to $236.40"),
    ("range_unavailable", {}, "Yahoo has no Tue Dec 15 high / low"),
    ("too_far_behind", {}, "more than one session is missing"),
])
def test_footer_suffix_for_a_check_that_could_not_be_used(reason, extra, text):
    state = g.UNCHECKED if reason in ("quote_unavailable", "bad_timestamp", "source_not_configured",
                                      "range_unavailable") else g.NOT_USED
    c = {**_used(g.LAST_TRADE), "state": state, "reason": reason, **extra}
    assert g.footer_sentence(c, LB) == (
        f" A second source couldn't confirm the Tue Dec 15 close ({text}).")


@pytest.mark.parametrize("reason", ["no_stop", "bad_input"])
def test_no_stop_and_bad_input_have_no_suffix(reason):
    assert g.footer_sentence({**_used(g.LAST_TRADE), "state": g.UNCHECKED, "reason": reason}, LB) is None


def test_dates_come_from_fixed_tuples_not_locale_strftime():
    # a single-digit day must not be zero padded, and Windows has no %-d
    c = {**_used(g.OFFICIAL_CLOSE), "session": date(2026, 12, 1)}
    assert "Tue Dec 1 close" in g.alert_note(c, "2026-11-30")
    assert "Mon Nov 30" in g.alert_note(c, "2026-11-30")


def test_wording_helpers_never_raise_on_junk():
    for bad in (None, {}, [], "x", {"state": g.USED}):
        g.alert_note(bad, None)
        g.failure_item_suffix(bad)
        g.footer_sentence(bad, None)
    assert g.log_lines(None) == [] and g.log_lines({}) == [] and g.log_lines("x") == []


def test_log_lines_one_plain_line_per_checked_name():
    lines = g.log_lines({"SNOW": {**_used(g.LAST_TRADE), "ticker": "SNOW"},
                         "CRWD": {"state": g.NOT_USED, "reason": "wrong_session", "price": None,
                                  "basis": None}})
    assert lines == [
        "behind-close guard: CRWD state=not_used reason=wrong_session basis=- price=-",
        "behind-close guard: SNOW state=used reason=- basis=last_trade price=231.75"]


def test_the_module_adds_no_constant_and_reads_no_clock():
    import ast
    import pathlib
    src = pathlib.Path(g.__file__).read_text(encoding="utf-8")
    assert "constants" not in src
    tree = ast.parse(src)
    calls = {ast.unparse(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    assert not {"datetime.now", "date.today", "datetime.utcnow", "time.time"} & calls

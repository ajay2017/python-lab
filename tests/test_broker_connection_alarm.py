"""#34c C2a: the pure decision core of the SnapTrade connection alarm
(`stock_analyzer/broker_connection.decide` and friends;
docs/plans/broker-connection-alarm-34c.md, section "C2 respec").

Real dates, America/New_York via zoneinfo. The two bounds are imported from
constants, never retyped as policy: the boundary tests derive from them."""
import ast
import copy
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import broker_connection as bc
from stock_analyzer import db, market_time
from stock_analyzer import system_health as sh
from stock_analyzer.constants import (
    SNAPTRADE_BALANCE_STALE_HOURS,
    SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS,
    SNAPTRADE_TXN_LAG_FLAG_DAYS,
)

pytestmark = pytest.mark.fast

ET = ZoneInfo("America/New_York")
UTC = timezone.utc
STALE_H = SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS
_REPO = Path(__file__).resolve().parent.parent


def _et(y, mo, d, h=0, mi=0, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=ET)


def _iso(dt):
    return dt.astimezone(UTC).isoformat()


def _row(checked, oldest=None, newest=None, txn=None, **over):
    """A status row in the shape the DB returns (ISO strings with offsets, the
    transactions date as 'YYYY-MM-DD'). Defaults to a healthy row: a refresh 3 h
    before the check and a fills date one day behind that refresh."""
    if oldest is None:
        oldest = checked - timedelta(hours=3)
    if newest is None:
        newest = oldest
    if txn is None:
        txn = (newest.astimezone(UTC).date() - timedelta(days=1)).isoformat()
    elif isinstance(txn, date):
        txn = txn.isoformat()
    row = {
        "run_started_at": _iso(checked - timedelta(minutes=1)),
        "checked_at": _iso(checked),
        "accounts_ok": True, "connections_ok": True,
        "n_accounts": 5, "n_connections": 1,
        "any_disabled": False, "n_disabled": 0, "any_linked_disabled": False,
        "disabled_date": None,
        "any_holdings_unavailable": False,
        "holdings_refreshed_oldest": _iso(oldest),
        "holdings_refreshed_newest": _iso(newest),
        "holdings_stamp_missing": 0,
        "txn_refreshed_utc_date": txn,
        "freshness_modes": [{"holdings": "realtime", "transactions": "realtime"}],
        "positions_read_ok": True, "snapshot_saved": True,
        "positions_sig": "abc", "error": None,
    }
    row.update(over)
    return row


def _d(row, now=None, **kw):
    if now is None:
        now = bc.parse_holdings_stamp(row["checked_at"])
    return bc.decide(row, now=now, **kw)


_CHECKED = _et(2026, 12, 21, 11, 16)   # Mon 2026-12-21 11:16 ET


# ── the 36 h bound ───────────────────────────────────────────────────────────
def test_exactly_the_bound_is_clean_and_one_second_over_is_flagged():
    at = _row(_CHECKED, oldest=_CHECKED - timedelta(hours=STALE_H),
              newest=_CHECKED - timedelta(hours=2), txn="2026-12-20")
    v = _d(at)
    assert v["state"] == "clean" and v["reasons"] == []
    assert v["holdings_age_hours"] == STALE_H

    over = _row(_CHECKED, oldest=_CHECKED - timedelta(hours=STALE_H, seconds=1),
                newest=_CHECKED - timedelta(hours=2), txn="2026-12-20")
    v = _d(over)
    assert v["state"] == "flagged" and v["reasons"] == ["holdings_stale"]
    assert v["severity"] == "warn" and v["caveat"] == "stale"
    assert v["email_reasons"] == ["holdings_stale"]


def test_spring_forward_weekend_is_35_75_hours_and_clean():
    checked = _et(2027, 3, 15, 12, 15)                   # Mon, EDT
    oldest = _et(2027, 3, 13, 23, 30)                    # Sat, EST
    assert (checked - oldest.astimezone(UTC)).total_seconds() / 3600 == 35.75
    v = _d(_row(checked, oldest=oldest, txn="2027-03-14"))
    assert v["state"] == "clean"
    assert math.isclose(v["holdings_age_hours"], 35.75)


def test_fall_back_weekend_is_36_25_hours_and_flagged():
    checked = _et(2027, 11, 7, 11, 45)                   # Sun, EST
    oldest = _et(2027, 11, 6, 0, 30)                     # Sat, EDT
    v = _d(_row(checked, oldest=oldest, txn="2027-11-06"))
    assert math.isclose(v["holdings_age_hours"], 36.25)
    assert v["state"] == "flagged" and "holdings_stale" in v["reasons"]


# ── worked examples ──────────────────────────────────────────────────────────
def test_p1_saturday_reading_is_clean():
    """The real 2026-11-21 probe: fills date 2 days behind the run's ET date,
    1 behind SnapTrade's own holdings batch. The smaller lag counts."""
    checked = _et(2026, 11, 21, 14, 15)
    stamp = datetime(2026, 11, 20, 22, 52, 17, 376190, tzinfo=UTC)
    v = _d(_row(checked, oldest=stamp, newest=stamp, txn="2026-11-19"))
    assert v["state"] == "clean"
    assert v["txn_lag_days"] == 1
    assert v["txn_utc_date"] == date(2026, 11, 19)


def test_monday_healthy_run_is_clean_with_lag_zero():
    sun = _et(2026, 12, 20, 11, 15)
    v = _d(_row(_CHECKED, oldest=sun, newest=sun, txn="2026-12-20"))
    assert v["state"] == "clean" and v["txn_lag_days"] == 0


def test_monday_after_a_skipped_weekend_is_flagged_at_71_hours():
    fri = _CHECKED - timedelta(hours=71, minutes=12)     # Fri 2026-12-18 ~12:04 ET
    v = _d(_row(_CHECKED, oldest=fri, newest=fri, txn="2026-12-18"))
    assert v["state"] == "flagged" and "holdings_stale" in v["reasons"]
    assert 71.0 < v["holdings_age_hours"] < 71.4


def test_sunday_after_a_skipped_saturday_is_already_47_hours():
    sun_checked = _et(2026, 12, 20, 11, 15)
    fri = sun_checked - timedelta(hours=47, minutes=12)
    v = _d(_row(sun_checked, oldest=fri, newest=fri, txn="2026-12-18"))
    assert "holdings_stale" in v["reasons"]


def test_fills_feed_stuck_at_dec_18_is_flagged_lag_two():
    sun = _et(2026, 12, 20, 11, 15)
    v = _d(_row(_CHECKED, oldest=sun, newest=sun, txn="2026-12-18"))
    assert v["state"] == "flagged" and v["reasons"] == ["txn_lag"]
    assert v["txn_lag_days"] == 2
    assert v["severity"] == "warn"
    assert v["caveat"] is None                 # a fills lag never caveats the drift check
    assert v["email_reasons"] == ["txn_lag"]


def test_lag_one_is_clean_and_lag_at_the_bound_is_flagged():
    sun = _et(2026, 12, 20, 11, 15)
    newest = sun + timedelta(days=1)           # UTC date Mon 12-21
    # newest UTC date 12-21; txn 12-20 -> run lag 1, holdings lag 1
    assert _d(_row(_CHECKED, oldest=sun, newest=newest, txn="2026-12-20"))["state"] == "clean"
    base = date(2026, 12, 21) - timedelta(days=SNAPTRADE_TXN_LAG_FLAG_DAYS)
    v = _d(_row(_CHECKED, oldest=sun, newest=newest, txn=base))
    assert v["txn_lag_days"] == SNAPTRADE_TXN_LAG_FLAG_DAYS
    assert v["reasons"] == ["txn_lag"]


def test_adhoc_monday_evening_run_before_the_batch_is_clean():
    checked = _et(2026, 12, 21, 21, 30)
    sun_batch = _et(2026, 12, 20, 20, 22)
    v = _d(_row(checked, oldest=sun_batch, newest=sun_batch, txn="2026-12-20"))
    assert v["state"] == "clean"


def test_christmas_saturday_with_friday_stamp_is_clean():
    checked = _et(2026, 12, 26, 11, 16)
    fri = _et(2026, 12, 25, 20, 22)
    v = _d(_row(checked, oldest=fri, newest=fri, txn="2026-12-25"))
    assert v["state"] == "clean"


@pytest.mark.parametrize("stamp", [_et(2027, 1, 18, 20, 22), _et(2027, 1, 18, 12, 10)])
def test_tuesday_after_mlk_clean_when_the_holiday_refreshed(stamp):
    checked = _et(2027, 1, 19, 11, 16)
    v = _d(_row(checked, oldest=stamp, newest=stamp, txn="2027-01-18"))
    assert v["state"] == "clean"


@pytest.mark.parametrize("stamp", [_et(2026, 11, 26, 20, 22), _et(2026, 11, 26, 12, 10)])
def test_friday_after_thanksgiving_clean_when_the_holiday_refreshed(stamp):
    checked = _et(2026, 11, 27, 11, 16)
    v = _d(_row(checked, oldest=stamp, newest=stamp, txn="2026-11-26"))
    assert v["state"] == "clean"


def test_a_skipped_holiday_refresh_flags_by_design():
    """Calendar hours: Wed 20:22 to Fri 11:16 is 38.9 h. Accepted in the spec."""
    checked = _et(2026, 11, 27, 11, 16)
    wed = _et(2026, 11, 25, 20, 22)
    v = _d(_row(checked, oldest=wed, newest=wed, txn="2026-11-25"))
    assert "holdings_stale" in v["reasons"]


def test_thirty_day_old_fills_date_with_fresh_holdings_is_flagged():
    v = _d(_row(_CHECKED, txn=(_CHECKED.date() - timedelta(days=30))))
    assert v["state"] == "flagged" and v["reasons"] == ["txn_lag"]


# ── decide(): legs and order ─────────────────────────────────────────────────
def test_disabled_linked_connection_is_down_and_emails():
    v = _d(_row(_CHECKED, any_linked_disabled=True, disabled_date="2026-12-19"))
    assert v["state"] == "flagged" and v["reasons"] == ["disabled"]
    assert v["severity"] == "down" and v["caveat"] == "disabled"
    assert v["disabled_date"] == "2026-12-19"
    assert v["email_reasons"] == ["disabled"]


def test_link_unknown_is_unknown_never_clean():
    v = _d(_row(_CHECKED, any_linked_disabled=None))
    assert v["state"] == "unknown" and v["unknown_legs"] == ["link_unknown"]
    assert v["severity"] == "unknown" and v["caveat"] is None
    assert v["email_clean"] is False and v["email_reasons"] == []


def test_connections_failed_with_a_stale_stamp_still_flags():
    old = _CHECKED - timedelta(hours=40)
    v = _d(_row(_CHECKED, oldest=old, newest=old, txn="2026-12-19",
                connections_ok=False, any_linked_disabled=None))
    assert v["state"] == "flagged" and "holdings_stale" in v["reasons"]
    assert "link_unknown" in v["unknown_legs"]


def test_holdings_unavailable_true_is_down_but_none_and_false_are_available():
    v = _d(_row(_CHECKED, any_holdings_unavailable=True))
    assert v["reasons"] == ["holdings_unavailable"] and v["severity"] == "down"
    assert v["caveat"] == "stale"
    for ok in (None, False):
        assert _d(_row(_CHECKED, any_holdings_unavailable=ok))["state"] == "clean"


def test_disabled_outranks_stale_for_the_caveat_and_down_for_severity():
    old = _CHECKED - timedelta(hours=50)
    v = _d(_row(_CHECKED, oldest=old, newest=old, txn="2026-12-19",
                any_linked_disabled=True, any_holdings_unavailable=True))
    assert v["reasons"] == ["disabled", "holdings_unavailable", "holdings_stale"]
    assert v["caveat"] == "disabled" and v["severity"] == "down"


def test_missing_stamp_is_unknown_and_a_stale_stamp_beats_a_missing_one():
    v = _d(_row(_CHECKED, holdings_refreshed_oldest=None, holdings_refreshed_newest=None,
                holdings_stamp_missing=5))
    assert v["state"] == "unknown" and "holdings_stamp_missing" in v["unknown_legs"]
    assert "txn_unreadable" in v["unknown_legs"]
    old = _CHECKED - timedelta(hours=60)
    v = _d(_row(_CHECKED, oldest=old, newest=old, txn="2026-12-19", holdings_stamp_missing=1))
    assert v["state"] == "flagged" and v["reasons"] == ["holdings_stale"]
    assert "holdings_stamp_missing" not in v["unknown_legs"]
    # one account missing a stamp but the oldest present one is fine: still unknown
    v = _d(_row(_CHECKED, holdings_stamp_missing=1))
    assert v["state"] == "unknown" and v["unknown_legs"] == ["holdings_stamp_missing"]


def test_partial_read_warns_without_email_or_caveat():
    v = _d(_row(_CHECKED, positions_read_ok=False, snapshot_saved=False))
    assert v["state"] == "flagged" and v["reasons"] == ["partial_read"]
    assert v["severity"] == "warn" and v["caveat"] is None
    assert v["email_reasons"] == [] and v["email_clean"] is False


def test_read_ok_but_snapshot_not_saved_is_its_own_reason():
    v = _d(_row(_CHECKED, positions_read_ok=True, snapshot_saved=False))
    assert v["reasons"] == ["snapshot_not_saved"]
    assert v["severity"] == "warn" and v["caveat"] is None and v["email_reasons"] == []
    # not attempted (None / None) is not a reason
    assert _d(_row(_CHECKED, positions_read_ok=None, snapshot_saved=None))["state"] == "clean"


def test_reason_order_is_fixed():
    old = _CHECKED - timedelta(hours=50)
    v = _d(_row(_CHECKED, oldest=old, newest=old, txn="2026-12-10",
                any_linked_disabled=True, any_holdings_unavailable=True,
                positions_read_ok=True, snapshot_saved=False))
    assert v["reasons"] == ["disabled", "holdings_unavailable", "holdings_stale",
                            "txn_lag", "snapshot_not_saved"]
    assert v["email_reasons"] == ["disabled", "holdings_unavailable", "holdings_stale", "txn_lag"]


def test_accounts_failed_and_no_accounts_are_unknown_with_no_caveat():
    v = _d(_row(_CHECKED, accounts_ok=False, n_accounts=None))
    assert v["state"] == "unknown" and v["unknown_legs"] == ["accounts_failed"]
    v = _d(_row(_CHECKED, n_accounts=0))
    assert v["state"] == "unknown" and v["unknown_legs"] == ["no_accounts"]
    assert v["severity"] == "unknown" and v["caveat"] is None


def test_snapshot_newer_than_the_row_is_unknown_but_an_older_one_is_fine():
    cap = _CHECKED + timedelta(seconds=1)
    v = _d(_row(_CHECKED), snapshot_captured_at=cap)
    assert v["state"] == "unknown" and v["unknown_legs"] == ["snapshot_newer"]
    assert _d(_row(_CHECKED), snapshot_captured_at=_CHECKED - timedelta(minutes=1))["state"] == "clean"
    assert _d(_row(_CHECKED), snapshot_captured_at=_CHECKED)["state"] == "clean"


def test_none_row_is_row_missing():
    v = bc.decide(None, now=_CHECKED)
    assert v["state"] == "unknown" and v["unknown_legs"] == ["row_missing"]
    assert v["severity"] == "unknown" and v["checked_at"] is None


def test_row_age_25h_is_fresh_and_one_second_over_is_row_stale_warn():
    row = _row(_CHECKED)
    ok = bc.decide(row, now=_CHECKED + timedelta(hours=SNAPTRADE_BALANCE_STALE_HOURS))
    assert ok["state"] == "clean"
    stale = bc.decide(row, now=_CHECKED + timedelta(hours=SNAPTRADE_BALANCE_STALE_HOURS, seconds=1))
    assert stale["state"] == "unknown" and stale["unknown_legs"] == ["row_stale"]
    assert stale["severity"] == "warn"
    assert stale["email_reasons"] == [] and stale["email_clean"] is False


def test_a_stale_row_wins_over_a_bad_leg():
    row = _row(_CHECKED, any_linked_disabled=True)
    v = bc.decide(row, now=_CHECKED + timedelta(hours=26))
    assert v["unknown_legs"] == ["row_stale"] and v["reasons"] == []


def test_parity_fresh_rows_decide_the_same_at_check_time_and_a_day_later():
    for row in (_row(_CHECKED),
                _row(_CHECKED, any_linked_disabled=True),
                _row(_CHECKED, positions_read_ok=False, snapshot_saved=False),
                _row(_CHECKED, txn="2026-12-10")):
        checked = bc.parse_holdings_stamp(row["checked_at"])
        assert bc.decide(row, now=checked) == bc.decide(row, now=checked + timedelta(hours=24))


# ── never raises ─────────────────────────────────────────────────────────────
_JUNK = [None, "junk", 5, 1.5, float("nan"), [], {}, object(), True, "2026-12-21", b"x"]


@pytest.mark.parametrize("junk", _JUNK)
def test_junk_status_never_raises_and_is_never_clean(junk):
    v = bc.decide(junk, now=_CHECKED)
    assert v["state"] == "unknown"
    assert v["email_clean"] is False


@pytest.mark.parametrize("junk", _JUNK + [_CHECKED.replace(tzinfo=None)])
def test_junk_or_naive_now_never_raises(junk):
    v = bc.decide(_row(_CHECKED), now=junk)
    assert v["state"] == "unknown" and v["unknown_legs"] == ["unreadable"]


@pytest.mark.parametrize("junk", _JUNK)
def test_junk_field_values_never_raise(junk):
    for key in ("checked_at", "accounts_ok", "n_accounts", "any_linked_disabled",
                "any_holdings_unavailable", "holdings_refreshed_oldest",
                "holdings_refreshed_newest", "holdings_stamp_missing",
                "txn_refreshed_utc_date", "positions_read_ok", "snapshot_saved",
                "disabled_date"):
        v = bc.decide(_row(_CHECKED, **{key: junk}), now=_CHECKED)
        assert v["state"] in ("clean", "flagged", "unknown")
        for wording in (bc.system_trust_row, bc.account_lines, bc.email_content):
            wording(v)                                   # wording never raises either


def test_naive_snapshot_and_naive_stamp_strings_never_raise():
    v = bc.decide(_row(_CHECKED, holdings_refreshed_oldest="2026-12-21T05:00:00"),
                  now=_CHECKED, snapshot_captured_at=datetime(2026, 12, 21, 11, 0))
    assert v["state"] in ("clean", "flagged", "unknown")
    assert bc.decide(_row(_CHECKED), now=_CHECKED, snapshot_captured_at="junk")["state"] == "clean"


# ── production shape: through summarize_status with brokerage_authorization ──
def _acct(stamp, txn, auth="auth-1", unavailable=None):
    return {"id": "acct", "number": "RH1", "brokerage_authorization": auth,
            "sync_status": {"holdings": {"holdings_unavailable": unavailable,
                                         "last_successful_sync": stamp},
                            "transactions": {"last_successful_sync": txn}}}


def _summ(accounts, connections, checked=_CHECKED, **kw):
    base = dict(accounts=accounts, connections=connections,
                run_started_at=checked - timedelta(minutes=1), checked_at=checked,
                positions_read_ok=True, snapshot_saved=True, positions_sig="abc", error=None)
    base.update(kw)
    return bc.summarize_status(**base)


def test_production_shape_healthy_row_is_clean():
    stamp = "2026-12-20T16:15:00+00:00"
    row = _summ([_acct(stamp, "2026-12-20") for _ in range(5)],
                [{"id": "auth-1", "disabled": False, "data_freshness_mode": {"holdings": "realtime"}}])
    assert row["any_linked_disabled"] is False
    assert _d(row)["state"] == "clean"


def test_production_shape_disabled_linked_connection_is_down():
    stamp = "2026-12-20T16:15:00+00:00"
    row = _summ([_acct(stamp, "2026-12-20")],
                [{"id": "auth-1", "disabled": True, "disabled_date": "2026-12-19T10:00:00Z"}])
    v = _d(row)
    assert v["state"] == "flagged" and v["severity"] == "down" and v["reasons"] == ["disabled"]


def test_production_shape_old_disabled_authorization_after_reconnect_is_clean():
    stamp = "2026-12-20T16:15:00+00:00"
    row = _summ([_acct(stamp, "2026-12-20")],
                [{"id": "auth-1", "disabled": False}, {"id": "old", "disabled": True}])
    assert _d(row)["state"] == "clean"


def test_production_shape_without_an_authorization_reference_is_unknown_not_clean():
    stamp = "2026-12-20T16:15:00+00:00"
    acct = _acct(stamp, "2026-12-20")
    del acct["brokerage_authorization"]
    v = _d(_summ([acct], [{"id": "auth-1", "disabled": False}]))
    assert v["state"] == "unknown" and v["unknown_legs"] == ["link_unknown"]


# ── caveat_drift ─────────────────────────────────────────────────────────────
_BASE = {"diff": {}, "awaiting_sync": [], "captured_at": "2026-12-21T10:00:00+00:00",
         "is_stale": False, "all_accounts_ok": True, "impact": None}
_DRIFTS = [
    {"state": "none", "reason": "clean", **_BASE},
    {"state": "none", "reason": "no_holdings"},
    {"state": "unknown", "reason": "no_snapshot"},
    {"state": "unknown", "reason": "no_positions"},
    {"state": "stale_clean", **_BASE},
    {"state": "drift", **_BASE},
    {"state": "awaiting_sync", **_BASE},
]


def _conns():
    old = _CHECKED - timedelta(hours=50)
    return {
        "clean": _d(_row(_CHECKED)),
        "disabled": _d(_row(_CHECKED, any_linked_disabled=True, disabled_date="2026-12-19")),
        "stale": _d(_row(_CHECKED, oldest=old, newest=old, txn="2026-12-19")),
        "unavailable": _d(_row(_CHECKED, any_holdings_unavailable=True)),
        "txn_lag": _d(_row(_CHECKED, txn="2026-12-10")),
        "partial": _d(_row(_CHECKED, positions_read_ok=False, snapshot_saved=False)),
        "unknown": _d(_row(_CHECKED, any_linked_disabled=None)),
        "row_stale": bc.decide(_row(_CHECKED), now=_CHECKED + timedelta(hours=30)),
    }


def test_caveat_drift_is_monotonic_over_every_drift_and_connection_state():
    for dv in _DRIFTS:
        for name, conn in _conns().items():
            before = copy.deepcopy(dv)
            out = bc.caveat_drift(dv, conn)
            assert dv == before, "input must not be mutated"
            if dv["state"] == "none" and dv.get("reason") == "clean" and conn["caveat"]:
                assert out["state"] == "stale_clean" and out["reason"] == "connection_flagged"
                assert out["connection"]["caveat"] == conn["caveat"]
                assert out["diff"] == dv["diff"]            # the rest of the verdict survives
            else:
                assert out["state"] == dv["state"], (dv["state"], name)
                assert out.get("reason") == dv.get("reason")
            # never moves toward clean
            if dv["state"] != "none":
                assert out["state"] != "none"
            if dv["state"] == "unknown" or dv.get("reason") == "no_holdings":
                assert out == dv
            if conn["caveat"] is None:
                assert out == dv                            # identity: nothing to say


def test_caveat_drift_adds_the_connection_sub_dict_to_drift_awaiting_and_stale_clean():
    conn = _conns()["disabled"]
    for st in ("drift", "awaiting_sync", "stale_clean"):
        out = bc.caveat_drift({"state": st, **_BASE}, conn)
        assert out["state"] == st
        assert out["connection"]["caveat"] == "disabled"
        assert out["connection"]["disabled_date"] == "2026-12-19"


def test_caveat_drift_tolerates_junk():
    for junk in (None, "x", 5, [], {}):
        bc.caveat_drift(junk, _conns()["disabled"])
        bc.caveat_drift({"state": "none", "reason": "clean"}, junk)
    assert bc.caveat_drift(None, _conns()["disabled"]) is None
    assert bc.caveat_drift({"state": "none", "reason": "clean"}, None) == {"state": "none", "reason": "clean"}


def test_caveated_clean_flows_to_stale_clean_for_the_home_banner():
    out = bc.caveat_drift({"state": "none", "reason": "clean", **_BASE}, _conns()["stale"])
    assert out["state"] == "stale_clean"
    sentence = bc.drift_caveat_sentence(out["connection"], "Mon Dec 21, 10:00 AM ET")
    assert sentence.startswith("ℹ️ No broker mismatch as of Mon Dec 21, 10:00 AM ET")
    assert "Not a clean bill of health for right now" in sentence


# ── wording ──────────────────────────────────────────────────────────────────
def test_time_format_is_et_without_zero_padding():
    assert bc._fmt_et(datetime(2026, 11, 18, 1, 22, tzinfo=UTC)) == "Tue Nov 17, 8:22 PM ET"
    assert bc._fmt_et(datetime(2026, 12, 21, 16, 5, tzinfo=UTC)) == "Mon Dec 21, 11:05 AM ET"
    assert bc._fmt_et(datetime(2026, 12, 21, 17, 0, tzinfo=UTC)) == "Mon Dec 21, 12:00 PM ET"


def test_system_trust_row_shape_and_severity_follow_the_verdict():
    label = "Robinhood connection — SnapTrade (checked by the broker sync)"
    for name, conn in _conns().items():
        r = bc.system_trust_row(conn)
        assert r["label"] == label and r["source"] == "broker_connection"
        assert r["severity"] == conn["severity"]
        assert isinstance(r["detail"], str) and r["detail"]
    ok = bc.system_trust_row(_conns()["clean"])["detail"]
    assert ok.startswith("connection active") and "(UTC date)" in ok
    assert "checked Mon Dec 21, 11:16 AM ET" in ok


def test_the_bound_is_rendered_from_the_constant_and_the_word_is_once_a_day():
    detail = bc.system_trust_row(_conns()["stale"])["detail"]
    assert f"{STALE_H}" in detail and "each evening" not in detail
    assert "about once a day" in " ".join(bc.account_lines(_conns()["stale"]))


def test_row_stale_and_missing_captions():
    stale = bc.system_trust_row(_conns()["row_stale"])["detail"]
    assert stale.startswith("Connection health not checked:")
    assert str(SNAPTRADE_BALANCE_STALE_HOURS) in stale
    missing = bc.system_trust_row(bc.decide(None, now=_CHECKED))
    assert missing["severity"] == "unknown"
    assert ("no connection check could be read (the database didn't answer, "
            "or no broker sync has recorded one yet)") in missing["detail"]
    assert "broker-connection-status.sql" not in missing["detail"]


def test_account_lines_and_plain_text_no_html_no_markdown_bold():
    for conn in _conns().values():
        lines = bc.account_lines(conn)
        assert isinstance(lines, list) and lines and all(isinstance(x, str) for x in lines)
        text = " ".join(lines) + bc.system_trust_row(conn)["detail"]
        assert "**" not in text and "$" not in text and "<" not in text
    assert bc.account_lines(_conns()["disabled"])[0].startswith("⚠️ SnapTrade reports the Robinhood connection disabled since")


def test_drift_caveat_sentence_variants():
    conns = _conns()
    s = bc.drift_caveat_sentence(conns["disabled"], "Mon Dec 21, 10:00 AM ET")
    assert "disabled since" in s and "Details: 💰 Account → Broker Sync" in s
    s = bc.drift_caveat_sentence(conns["stale"], "Mon Dec 21, 10:00 AM ET")
    assert "SnapTrade's own Robinhood refresh last ran" in s
    assert bc.drift_caveat_sentence(conns["clean"], "x") == ""
    appended = bc.drift_caveat_sentence(conns["stale"], None)
    assert "may be an old copy at SnapTrade, not your journal" in appended
    assert "No broker mismatch" not in appended


def test_comparison_caveat_sentence_is_empty_without_a_caveat():
    conns = _conns()
    for name in ("clean", "unknown", "txn_lag", "partial", "row_stale"):
        assert bc.comparison_caveat_sentence(conns[name], "this drift check") == "", name
    for junk in (None, {}, "x", 5, []):
        assert bc.comparison_caveat_sentence(junk, "this drift check") == ""


def test_comparison_caveat_sentence_variants():
    conns = _conns()
    s = bc.comparison_caveat_sentence(conns["disabled"], "this drift check")
    assert s == ("ℹ️ SnapTrade reports the Robinhood connection disabled since Dec 19, 2026, "
                 "so this drift check may be comparing against an old copy at SnapTrade.")
    no_date = _d(_row(_CHECKED, any_linked_disabled=True))
    assert no_date["disabled_date"] is None
    s = bc.comparison_caveat_sentence(no_date, "this net capital check")
    assert s == ("ℹ️ SnapTrade reports the Robinhood connection disabled, "
                 "so this net capital check may be comparing against an old copy at SnapTrade.")
    s = bc.comparison_caveat_sentence(conns["stale"], "this drift check")
    assert s.startswith("ℹ️ SnapTrade's own Robinhood refresh last ran ")
    assert s.endswith(", so this drift check may be comparing against an old copy at SnapTrade.")
    s = bc.comparison_caveat_sentence(conns["unavailable"], "this net capital check")
    assert s == ("ℹ️ SnapTrade says Robinhood holdings are unavailable for at least one linked "
                 "account, so this net capital check may be comparing against an old copy at SnapTrade.")


def test_comparison_caveat_sentence_works_on_the_drift_connection_sub_dict():
    out = bc.caveat_drift({"state": "none", "reason": "clean", **_BASE}, _conns()["disabled"])
    assert bc.comparison_caveat_sentence(out["connection"], "this drift check").startswith(
        "ℹ️ SnapTrade reports the Robinhood connection disabled since")


def test_comparison_and_drift_sentences_share_one_fact_phrase():
    for name in ("disabled", "stale", "unavailable"):
        conn = _conns()[name]
        fact, _tail = bc._caveat_fact(conn)
        assert fact in bc.comparison_caveat_sentence(conn, "x")
        assert fact in bc.drift_caveat_sentence(conn, None)
        assert fact in bc.drift_caveat_sentence(conn, "Mon Dec 21, 10:00 AM ET")


def test_drift_branch_caveat_stale_clean_never_talks_about_a_difference():
    for name in ("disabled", "stale", "unavailable"):
        out = bc.drift_branch_caveat("stale_clean", _conns()[name])
        assert out.startswith("ℹ️ ") and "this check may be comparing against an old copy" in out
        assert "this difference" not in out


def test_drift_branch_caveat_drift_and_awaiting_keep_the_difference_clause():
    for st in ("drift", "awaiting_sync"):
        for name in ("disabled", "stale"):
            out = bc.drift_branch_caveat(st, _conns()[name])
            assert "part of this difference may be an old copy at SnapTrade" in out


def test_drift_branch_caveat_other_states_and_no_caveat_are_empty():
    for st in ("none", "unknown", None, "weird"):
        assert bc.drift_branch_caveat(st, _conns()["disabled"]) == ""
    for st in ("stale_clean", "drift", "awaiting_sync"):
        for name in ("clean", "unknown", "txn_lag", "partial"):
            assert bc.drift_branch_caveat(st, _conns()[name]) == ""
        for junk in (None, {}, "x", 5):
            assert bc.drift_branch_caveat(st, junk) == ""


def test_flagged_clean_sentence_uses_the_drift_sentence_else_the_fallback():
    conn = _conns()["disabled"]
    assert bc.flagged_clean_sentence(conn, "Mon Dec 21, 10:00 AM ET") == \
        bc.drift_caveat_sentence(conn, "Mon Dec 21, 10:00 AM ET")
    for junk in (None, {}, _conns()["clean"], "x"):
        out = bc.flagged_clean_sentence(junk, "the last check")
        assert out == bc.CONNECTION_FLAGGED_FALLBACK and out
    assert bc.CONNECTION_FLAGGED_FALLBACK == (
        "ℹ️ No broker mismatch at the last check, but SnapTrade's Robinhood connection needs a look. "
        "Not a clean bill of health for right now. Details: 💰 Account → Broker Sync.")


def test_email_content_closing_line_follows_the_caveat():
    stale_line = "the broker checks are marked as possibly stale until this clears"
    fills_line = ("recent Robinhood fills may be missing from 💰 Account → Broker Sync "
                  "until SnapTrade's fills feed catches up")
    disabled = bc.email_content(_d(_row(_CHECKED, any_linked_disabled=True)))["body"]
    assert stale_line in disabled and fills_line not in disabled
    lag = _d(_row(_CHECKED, txn="2026-12-10"))
    assert lag["caveat"] is None and lag["email_reasons"] == ["txn_lag"]
    body = bc.email_content(lag)["body"]
    assert fills_line in body and stale_line not in body
    assert "No figure was changed;" in body


def test_email_content_has_subject_reasons_and_the_no_figure_changed_line():
    v = _d(_row(_CHECKED, any_linked_disabled=True, disabled_date="2026-12-19",
                positions_read_ok=False, snapshot_saved=False))
    mail = bc.email_content(v)
    assert mail["subject"] == "⚠️ DRISHTA: Robinhood connection needs a look"
    assert "disabled since" in mail["body"]
    assert "couldn't read every linked account" not in mail["body"]    # partial read: not an email reason
    assert "No figure was changed; the broker checks are marked as possibly stale until this clears" in mail["body"]
    assert "<" not in mail["body"] and "**" not in mail["body"]


# ── email_decision ───────────────────────────────────────────────────────────
def _flag(**over):
    return _d(_row(_CHECKED, **over))


def test_email_decision_entry_sends_and_fingerprints_the_sorted_reasons():
    v = _flag(any_linked_disabled=True, any_holdings_unavailable=True)
    out = bc.email_decision(v, "clear", _d(_row(_CHECKED)))
    assert out["send"] is True and out["fingerprint"] == "disabled|holdings_unavailable"
    # sorted join, not the decide() order
    assert out["fingerprint"] == "|".join(sorted(v["email_reasons"]))


def test_email_decision_same_fingerprint_and_previous_flagged_does_not_send():
    v = _flag(any_linked_disabled=True)
    out = bc.email_decision(v, "disabled", _flag(any_linked_disabled=True))
    assert out["send"] is False and out["fingerprint"] is None


def test_email_decision_same_fingerprint_and_previous_unknown_does_not_send():
    v = _flag(any_linked_disabled=True)
    prev_unknown = _d(_row(_CHECKED, any_linked_disabled=None))
    assert prev_unknown["state"] == "unknown"
    assert bc.email_decision(v, "disabled", prev_unknown)["send"] is False


def test_email_decision_same_fingerprint_but_previous_clean_sends_again():
    v = _flag(any_linked_disabled=True)
    out = bc.email_decision(v, "disabled", _d(_row(_CHECKED)))
    assert out["send"] is True and out["fingerprint"] == "disabled"


def test_email_decision_reason_change_sends():
    v = _flag(any_linked_disabled=True, any_holdings_unavailable=True)
    out = bc.email_decision(v, "disabled", _flag(any_linked_disabled=True))
    assert out["send"] is True


def test_email_decision_previous_flagged_with_other_reasons_sends():
    v = _flag(any_linked_disabled=True)
    out = bc.email_decision(v, "disabled", _flag(positions_read_ok=False, snapshot_saved=False))
    assert out["send"] is True


def test_email_decision_unreadable_state_and_missing_previous_row_send():
    v = _flag(any_linked_disabled=True)
    assert bc.email_decision(v, None, _flag(any_linked_disabled=True))["send"] is True
    assert bc.email_decision(v, "disabled", None)["send"] is True
    assert bc.email_decision(v, "disabled", "junk")["send"] is True


def test_email_decision_clean_saves_clear_without_sending():
    v = _d(_row(_CHECKED))
    out = bc.email_decision(v, "disabled", _flag(any_linked_disabled=True))
    assert out == {"send": False, "fingerprint": "clear"}
    # already clear: nothing to write
    assert bc.email_decision(v, "clear", _d(_row(_CHECKED))) == {"send": False, "fingerprint": None}
    # unreadable state: write clear so the next entry is judged from a known state
    assert bc.email_decision(v, None, None) == {"send": False, "fingerprint": "clear"}


def test_email_decision_unknown_and_partial_only_do_nothing():
    for v in (_d(_row(_CHECKED, any_linked_disabled=None)),
              _flag(positions_read_ok=False, snapshot_saved=False),
              bc.decide(_row(_CHECKED), now=_CHECKED + timedelta(hours=30))):
        assert bc.email_decision(v, "disabled", _flag(any_linked_disabled=True)) == \
            {"send": False, "fingerprint": None}


def test_email_decision_never_raises():
    for junk in _JUNK:
        out = bc.email_decision(junk, junk, junk)
        assert out["send"] in (True, False)


# ── U7: the connection verdict never feeds sizing ────────────────────────────
@pytest.mark.parametrize("module", ["effective_capital", "broker_frame", "daily_budget", "margin"])
def test_sizing_modules_do_not_import_broker_connection(module):
    tree = ast.parse((_REPO / "stock_analyzer" / f"{module}.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not any("broker_connection" in a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert "broker_connection" not in (node.module or "")
            assert not any(a.name == "broker_connection" for a in node.names)


def test_broker_connection_imports_no_streamlit_db_or_network():
    tree = ast.parse((_REPO / "stock_analyzer" / "broker_connection.py").read_text(encoding="utf-8"))
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            mods.add(node.module or "")
    assert not any(m.startswith(("streamlit", "requests", "stock_analyzer.db")) for m in mods)


# ── system_health: check_broker_connection ───────────────────────────────────
_LABEL = "Robinhood connection — SnapTrade (checked by the broker sync)"


def _live_row(**over):
    checked = market_time.now_et() - timedelta(hours=1)
    return _row(checked, **over)


def test_check_broker_connection_healthy_row_is_ok(monkeypatch):
    monkeypatch.setattr(db, "load_latest_broker_connection_status", lambda: _live_row())
    rows = sh.check_broker_connection()
    assert len(rows) == 1
    assert rows[0]["label"] == _LABEL and rows[0]["severity"] == "ok"
    assert rows[0]["source"] == "broker_connection" and rows[0]["detail"]


def test_check_broker_connection_disabled_is_down_and_partial_is_warn(monkeypatch):
    monkeypatch.setattr(db, "load_latest_broker_connection_status",
                        lambda: _live_row(any_linked_disabled=True))
    assert sh.check_broker_connection()[0]["severity"] == "down"
    monkeypatch.setattr(db, "load_latest_broker_connection_status",
                        lambda: _live_row(positions_read_ok=False, snapshot_saved=False))
    assert sh.check_broker_connection()[0]["severity"] == "warn"


def test_check_broker_connection_no_row_is_unknown_not_ok(monkeypatch):
    monkeypatch.setattr(db, "load_latest_broker_connection_status", lambda: None)
    rows = sh.check_broker_connection()
    assert len(rows) == 1 and rows[0]["severity"] == "unknown"


def test_check_broker_connection_raising_loader_yields_one_unknown_row(monkeypatch):
    def _boom():
        raise RuntimeError("db exploded")
    monkeypatch.setattr(db, "load_latest_broker_connection_status", _boom)
    rows = sh.check_broker_connection()
    assert len(rows) == 1
    assert rows[0]["severity"] == "unknown" and rows[0]["label"] == _LABEL
    assert rows[0]["source"] == "broker_connection" and rows[0]["detail"]


def test_check_broker_connection_raising_decide_yields_one_unknown_row(monkeypatch):
    monkeypatch.setattr(db, "load_latest_broker_connection_status", lambda: _live_row())
    def _boom(*_a, **_k):
        raise RuntimeError("decide exploded")
    monkeypatch.setattr(bc, "decide", _boom)
    rows = sh.check_broker_connection()
    assert len(rows) == 1 and rows[0]["severity"] == "unknown"


def _quiet_other_checks(monkeypatch):
    monkeypatch.setattr(sh, "check_cron_liveness", lambda: [])
    monkeypatch.setattr(sh, "check_data_stores", lambda: [])
    monkeypatch.setattr(sh, "check_providers", lambda: [])
    monkeypatch.setattr(sh, "check_caches", lambda _s=None: [])
    monkeypatch.setattr(sh, "check_reference_data", lambda: [])
    monkeypatch.setattr(sh, "check_write_outcomes", lambda _s=None: [])


def test_compute_health_puts_the_row_in_providers_and_it_drives_the_chip(monkeypatch):
    _quiet_other_checks(monkeypatch)
    monkeypatch.setattr(db, "load_latest_broker_connection_status",
                        lambda: _live_row(any_linked_disabled=True))
    health = sh.compute_health(session_state={})
    assert [r["label"] for r in health["providers"]] == [_LABEL]
    assert health["chip_severity"] == "down" and health["n_down"] == 1

    monkeypatch.setattr(db, "load_latest_broker_connection_status",
                        lambda: _live_row(positions_read_ok=False, snapshot_saved=False))
    health = sh.compute_health(session_state={})
    assert health["chip_severity"] == "warn" and health["n_warn"] == 1


def test_compute_health_unknown_connection_row_does_not_move_the_chip(monkeypatch):
    _quiet_other_checks(monkeypatch)
    monkeypatch.setattr(db, "load_latest_broker_connection_status", lambda: None)
    health = sh.compute_health(session_state={})
    assert health["chip_severity"] == "ok"
    assert len(health["providers"]) == 1 and health["providers"][0]["severity"] == "unknown"


def test_compute_health_keeps_the_provider_rows_and_a_raising_check_still_leaves_one_row(monkeypatch):
    _quiet_other_checks(monkeypatch)
    monkeypatch.setattr(sh, "check_providers",
                        lambda: [{"source": "finnhub", "label": "Finnhub", "severity": "ok", "detail": "x"}])
    def _boom():
        raise RuntimeError("x")
    monkeypatch.setattr(db, "load_latest_broker_connection_status", _boom)
    health = sh.compute_health(session_state={})
    assert [r["source"] for r in health["providers"]] == ["finnhub", "broker_connection"]
    assert health["providers"][1]["severity"] == "unknown"

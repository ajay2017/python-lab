"""stock_analyzer.cash_as_of -- does the broker cash row's own SnapTrade refresh
stamp say Robinhood's cash figure is an older copy than its save time?
(LeverageLimits C5-1, CashAsOfFrozenConnection, docs/plans/c5-frozen-cash.md.)

Pure decision from the cash row alone: hand entry / legacy row / current copy ->
no floor; a stamp older than the save time -> FLOORED (floor = the stamp); a
broker row whose stamp key is present but empty or unreadable -> UNREAD (the one
fail-closed case, owner Q1).
"""
import ast
import datetime
import sys
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import cash_as_of as ca
from stock_analyzer.broker_frame import BROKER_CASH_NOTE
from stock_analyzer.constants import ACCOUNT_CASH_STALE_DAYS

pytestmark = pytest.mark.fast

# Save time S = Tue 2026-12-22 11:15 ET = 16:15Z.
S = pd.Timestamp("2026-12-22T16:15:00Z")
ROOT = Path(__file__).resolve().parent.parent


def _rec(stamp="__absent__", note=BROKER_CASH_NOTE, updated_at=None):
    r = {"cash_balance": -4000.0, "note": note,
         "updated_at": (updated_at if updated_at is not None else S.isoformat())}
    if stamp != "__absent__":
        r[ca.AS_OF_KEY] = stamp
    return r


# ---------------------------------------------------------------- A1 decide
@pytest.mark.parametrize("rec", [None, {}, [], "x", 5])
def test_decide_no_record_is_none(rec):
    d = ca.decide(rec)
    assert d["state"] == ca.NONE and d["floor"] is None and d["reason"] is None


@pytest.mark.parametrize("note", ["Manual", None, "", "Synced via SnapTrade", "anything else"])
def test_decide_hand_entry_wins_even_with_a_stamp(note):
    d = ca.decide(_rec(stamp="2026-12-21T01:00:00Z", note=note))
    assert d["state"] == ca.HAND and d["floor"] is None


def test_decide_broker_note_with_whitespace_still_broker():
    d = ca.decide(_rec(stamp=S.isoformat(), note="  " + BROKER_CASH_NOTE + " "))
    assert d["state"] == ca.CURRENT


def test_decide_key_absent_is_legacy():
    d = ca.decide(_rec())
    assert d["state"] == ca.LEGACY and d["floor"] is None and d["reason"] is None


@pytest.mark.parametrize("stamp", [None, "", "   ", "2026-12-21", "20261221",
                                   "garbage", True, False, float("nan"), 5, 1.5, [], {}])
def test_decide_present_but_empty_or_unreadable_is_unread(stamp):
    d = ca.decide(_rec(stamp=stamp))
    assert d["state"] == ca.UNREAD and d["floor"] is None
    assert d["reason"] == ca.UNREAD_REASON


def test_decide_pd_nat_stamp_is_unread():
    assert ca.decide(_rec(stamp=pd.NaT))["state"] == ca.UNREAD


@pytest.mark.parametrize("upd", ["x", "", "garbage"])
def test_decide_unreadable_updated_at_is_unread_with_date_reason(upd):
    r = _rec(stamp=S.isoformat())
    r["updated_at"] = upd
    d = ca.decide(r)
    assert d["state"] == ca.UNREAD and d["reason"] == ca.DATE_UNREADABLE_REASON


def test_decide_missing_or_none_updated_at_is_unread_with_date_reason():
    r = _rec(stamp=S.isoformat())
    r["updated_at"] = None
    assert ca.decide(r)["reason"] == ca.DATE_UNREADABLE_REASON
    del r["updated_at"]
    assert ca.decide(r)["reason"] == ca.DATE_UNREADABLE_REASON


def test_decide_stamp_equal_to_save_is_current():
    d = ca.decide(_rec(stamp=S.isoformat()))
    assert d["state"] == ca.CURRENT and d["floor"] is None


def test_decide_stamp_after_save_is_current():
    assert ca.decide(_rec(stamp=(S + pd.Timedelta(seconds=1)).isoformat()))["state"] == ca.CURRENT


def test_decide_stamp_one_second_before_save_is_floored():
    stamp = S - pd.Timedelta(seconds=1)
    d = ca.decide(_rec(stamp=stamp.isoformat()))
    assert d["state"] == ca.FLOORED and d["reason"] is None
    assert pd.Timestamp(d["floor"]) == stamp
    assert isinstance(d["floor"], str) and d["floor"].endswith("+00:00")


def test_decide_naive_stamp_is_read_as_utc():
    d = ca.decide(_rec(stamp="2026-12-22T01:22:00"))
    assert d["state"] == ca.FLOORED
    assert pd.Timestamp(d["floor"]) == pd.Timestamp("2026-12-22T01:22:00Z")


def test_decide_stamp_with_et_offset_is_normalised_to_utc():
    d = ca.decide(_rec(stamp="2026-12-21T20:22:00-05:00"))
    assert d["state"] == ca.FLOORED
    assert pd.Timestamp(d["floor"]) == pd.Timestamp("2026-12-22T01:22:00Z")
    assert d["floor"].endswith("+00:00")


def test_decide_accepts_datetime_objects():
    stamp = datetime.datetime(2026, 12, 22, 1, 22, tzinfo=datetime.timezone.utc)
    r = _rec(stamp=stamp)
    r["updated_at"] = S.to_pydatetime()
    assert ca.decide(r)["state"] == ca.FLOORED


def test_decide_never_raises_on_junk():
    class Boom:
        def __str__(self):
            raise RuntimeError("no")

        def __bool__(self):
            raise RuntimeError("no")

    for junk in (Boom(), object(), b"x", {"a": 1}, 3 + 4j):
        for rec in ({ca.AS_OF_KEY: junk, "note": BROKER_CASH_NOTE, "updated_at": junk},
                    {ca.AS_OF_KEY: junk, "note": junk},
                    {"note": junk, "updated_at": S.isoformat()}):
            out = ca.decide(rec)
            assert out["state"] in ca.STATES


def test_states_constant_is_exhaustive():
    assert set(ca.STATES) == {ca.NONE, ca.HAND, ca.LEGACY, ca.CURRENT, ca.FLOORED, ca.UNREAD}


# ---------------------------------------------------------------- A2 parse_check
@pytest.mark.parametrize("chk", [None, "x", 5, [], {}, {"state": "bogus"},
                                 {"state": "floored", "floor": None},
                                 {"state": "floored", "floor": "junk"},
                                 {"state": "floored"}])
def test_parse_check_invalid_fails_closed(chk):
    st, floor, why = ca.parse_check(chk)
    assert st == ca.UNREAD and floor is None and why == ca.UNREAD_REASON


def test_parse_check_unread_keeps_its_own_reason():
    st, floor, why = ca.parse_check({"state": ca.UNREAD, "reason": ca.DATE_UNREADABLE_REASON})
    assert (st, floor, why) == (ca.UNREAD, None, ca.DATE_UNREADABLE_REASON)
    st, floor, why = ca.parse_check({"state": ca.UNREAD})
    assert (st, floor, why) == (ca.UNREAD, None, ca.UNREAD_REASON)


@pytest.mark.parametrize("state", [ca.NONE, ca.HAND, ca.LEGACY, ca.CURRENT])
def test_parse_check_no_floor_states_pass_through(state):
    assert ca.parse_check({"state": state, "floor": None, "reason": None}) == (state, None, None)


def test_parse_check_floored_round_trips():
    d = ca.decide(_rec(stamp="2026-12-22T01:22:00Z"))
    st, floor, why = ca.parse_check(d)
    assert st == ca.FLOORED and why is None
    assert floor == pd.Timestamp("2026-12-22T01:22:00Z") and floor.tzinfo is not None


def test_parse_check_never_raises_on_junk():
    class Boom:
        def get(self, *a):
            raise RuntimeError("no")

    assert ca.parse_check(Boom())[0] == ca.UNREAD
    assert ca.parse_check({"state": object(), "floor": object()})[0] == ca.UNREAD


# ---------------------------------------------------------------- A3 wording
def test_floor_text_et_no_zero_padding():
    floor = pd.Timestamp("2026-12-21 20:22", tz="America/New_York")
    assert ca.floor_text(floor) == "Mon Dec 21, 8:22 PM ET"
    assert ca.floor_text(floor.tz_convert("UTC")) == "Mon Dec 21, 8:22 PM ET"
    assert ca.floor_text(floor.isoformat()) == "Mon Dec 21, 8:22 PM ET"


def test_floor_text_matches_the_connection_banner_format():
    # same shape as broker_connection._fmt_et (not imported by cash_as_of)
    from stock_analyzer import broker_connection as bc
    for s in ("2026-12-21 20:22", "2026-03-09 09:05", "2026-12-22 00:00", "2026-12-22 12:00"):
        t = pd.Timestamp(s, tz="America/New_York")
        assert ca.floor_text(t) == bc._fmt_et(t.to_pydatetime())


@pytest.mark.parametrize("bad", [None, "", "junk", pd.NaT])
def test_floor_text_unreadable(bad):
    assert ca.floor_text(bad) == "an unknown time"


def test_stale_reason_names_the_floor_and_the_limit_with_no_dollar_sign():
    floor = pd.Timestamp("2026-12-21 20:22", tz="America/New_York")
    r = ca.stale_reason(floor)
    assert "Mon Dec 21, 8:22 PM ET" in r
    assert f"{ACCOUNT_CASH_STALE_DAYS} days old" in r and "7 days old" in r
    assert "$" not in r
    assert r.startswith("Robinhood's cash figure is SnapTrade's copy from")


# ---------------------------------------------------------------- A4 fences
def _imports(path):
    tree = ast.parse(Path(path).read_text(encoding="utf-8-sig"))
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            base = n.module or ""
            mods.add(base)
            mods.update(f"{base}.{a.name}" for a in n.names)
    return mods


def test_cash_as_of_imports_none_of_the_forbidden_modules():
    mods = _imports(ROOT / "stock_analyzer" / "cash_as_of.py")
    for banned in ("stock_analyzer.broker_connection", "stock_analyzer.margin",
                   "stock_analyzer.db", "streamlit", "requests"):
        assert not any(m == banned or m.startswith(banned + ".") for m in mods), banned


@pytest.mark.parametrize("mod", ["effective_capital", "daily_budget", "broker_frame",
                                 "margin", "leverage_limits", "sync_timing"])
def test_sizing_modules_never_import_the_connection_verdict(mod):
    mods = _imports(ROOT / "stock_analyzer" / f"{mod}.py")
    assert not any("broker_connection" in m for m in mods), mod


def test_cash_as_of_is_a_gate_file():
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    try:
        import pre_tool_checks as p
    finally:
        sys.path.pop(0)
    assert "stock_analyzer/cash_as_of.py" in p._GATE_FILES


def test_stale_days_comes_from_constants_not_a_literal():
    src = (ROOT / "stock_analyzer" / "cash_as_of.py").read_text(encoding="utf-8-sig")
    assert "ACCOUNT_CASH_STALE_DAYS" in src

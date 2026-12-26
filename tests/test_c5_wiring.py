"""LeverageLimits C5-2b (CashAsOfFrozenConnection, docs/plans/c5-frozen-cash.md): the
cash row's own SnapTrade stamp is now WIRED into every sizing surface, with the 36 h rule
(`cash_as_of.decide` floors only a stamp more than SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS
before the save). The pure cores are tested in tests/test_cash_as_of.py and
tests/test_frozen_cash_basis.py; this file pins the wiring and the time-context matrix.

  W1  the app's `budget_view.postpass` and the cron's `_run_daily_budget` size every
      candidate alike for legacy / current / 30 h / 40 h (journal and broker path) / unread;
  W2  an unread stamp withholds every sized candidate and the email banner says why;
  W3  `leverage_decision_text.decision_text` is unchanged with no clause and carries the
      floor clause (masked in privacy mode) when there is one;
  W4  `sync_timing.account_cash_sets(floor_at=None)` is byte-identical to today; with a
      floor the gap rows are their own set and never in `certain_delta`;
  W5  the broker lane: a selected account with no stamp, or a stamp the DDL-less table
      dropped, is a lane failure (rc 1), and the cash save is never skipped;
  W6  the version pins;
  plus the C5-2a review notes carried here (the db loader reads its flag once).
"""
import copy
import html as _html
import inspect
import re

import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import budget_view, cash_as_of as ca, daily_briefing, daily_budget as db_
from stock_analyzer import db, effective_capital as ec, hold_reasons, notify
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import leverage_decision_text as ldt
from stock_analyzer import sync_timing as st
from stock_analyzer.constants import ACCOUNT_CASH_STALE_DAYS, SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS
from tests import test_frozen_cash_basis as fcb
from tests.test_frozen_cash_basis import (
    ET, FLOOR, FROZEN, GAP_BUY, R, SAVE, U, _df, _world,
)

pytestmark = pytest.mark.fast

H = SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS


def _wall(ts) -> str:
    return pd.Timestamp(ts).tz_convert(ET).strftime("%Y-%m-%d %H:%M:%S")


def _sc(save, stamp, rows=(), *, snap="frozen", now_min=45, base=None):
    """A world whose cash row was saved at ET wall `save` with the stamp at ET wall `stamp`
    (None = a present-but-empty stamp). The snapshot is paired one minute before the save."""
    base = base or FROZEN
    save_u = U(save)
    stamp_arg = None if stamp is None else "ET:" + stamp
    return _world(base=base, rows=list(rows), cash=-4000.0, save=save, stamp=stamp_arg,
                  px={"AAA": 100.0, "BBB": 100.0, "CCC": 100.0},
                  snap=dict(base) if snap == "frozen" else None,
                  capt=_wall(save_u - pd.Timedelta(minutes=1)),
                  now=_wall(save_u + pd.Timedelta(minutes=now_min)))


def _chain(w):
    """(decide's verdict, the legacy result, the checked result, broker_fields + state)."""
    chk = ca.decide(w["cash_rec"])
    head = fcb._run(w)[1]
    got = fcb._run(w, chk)[1]
    fields = {**ec.broker_fields(got), "state": got.get("state")}
    return chk, head, got, fields


def _same_as_legacy(head, got):
    got = dict(got)
    got.pop("cash_check")
    got.pop("cash_withheld")
    assert got == head


# =================================================================== W1 app vs cron
def _picks():
    out = []
    for i, (tk, comp, sh, px) in enumerate((("NEW1", 80, 20, 50.0), ("NEW2", 70, 30, 40.0))):
        out.append({"ticker": tk, "composite_score": comp, "score": 60.0 - i, "price": px,
                    "asset_type": "stock",
                    "sizing": {"shares": sh, "total_cost": round(sh * px, 2), "stop": 1.0}})
    return out


def _app_and_cron(monkeypatch, w):
    eff = ec.resolve(w["gross"], w["cash_rec"], w["jnet"], w["jstate"], w["snapshot"],
                     w["hold"], w["px"], w["now"], trades_df=w["trades"],
                     cash_check=ca.decide(w["cash_rec"]))
    bi = eff["budget_inputs"]
    brief = {"grow_today": {"new_picks": copy.deepcopy(_picks()), "add_positions": []}}
    app = budget_view.postpass(brief, bi, w["trades"], {}, w["day"], w["now"])
    monkeypatch.setattr(hae.db, "load_trades_or_none", lambda: w["trades"])
    monkeypatch.setattr(hae.db, "load_budget_allocations_or_none", lambda d: {})
    monkeypatch.setattr(hae.db, "save_budget_allocations",
                        lambda rows: {"error": None, "saved": len(rows), "attempted": len(rows),
                                      "dropped_invalid": 0})
    items = copy.deepcopy(_picks())
    cron = hae._run_daily_budget(w["day"], w["now"], bi, [("pick", it) for it in items])
    return app, cron, items


_W1 = {
    "legacy": dict(save=SAVE, stamp=None, drop_key=True),
    "current": dict(save=SAVE, stamp=SAVE),
    "30h": dict(save=SAVE, stamp="2026-12-21 05:15:00"),
    "40h_journal": dict(save=SAVE, stamp="2026-12-20 19:15:00", snap=None),
    "40h_broker": dict(save=SAVE, stamp="2026-12-20 19:15:00"),
    "unread": dict(save=SAVE, stamp=None),
}


@pytest.mark.parametrize("name", list(_W1))
def test_w1_postpass_and_the_cron_size_every_candidate_alike(monkeypatch, name):
    kw = dict(_W1[name])
    drop = kw.pop("drop_key", False)
    w = _sc(kw.pop("save"), kw.pop("stamp"), [GAP_BUY], **kw)
    if drop:
        w["cash_rec"].pop(ca.AS_OF_KEY, None)
    app, cron, items = _app_and_cron(monkeypatch, w)
    app_sizing = {it["ticker"]: it["sizing"] for it in app["brief"]["grow_today"]["new_picks"]}
    cron_sizing = {it["ticker"]: it["sizing"] for it in items}
    assert app_sizing == cron_sizing
    if name == "unread":
        assert all(s.get("budget_unknown") for s in app_sizing.values())
        assert app["cache"] is None
    if name in ("legacy", "current", "30h"):
        # no floor: the same sizes the pre-C5 engine gives
        head = fcb._run(w)[1]
        assert head["state"] == "ok"
        assert not (app["cache"] or {}).get("cash_floor")
    if name in ("40h_journal", "40h_broker"):
        # the floor actually applied (parity alone would also hold if neither side floored)
        got = fcb._run(w, ca.decide(w["cash_rec"]))[1]
        assert ca.decide(w["cash_rec"])["state"] == ca.FLOORED
        if name == "40h_journal":
            assert got["gap_applied"] is True and got["gap_adjustment"] < 0
        else:
            assert got["leverage_gap_buy"] > 0


# =================================================================== W2 unread
def test_w2_unread_withholds_every_sized_candidate_and_the_email_banner_says_why(monkeypatch):
    w = _sc(SAVE, None, [GAP_BUY])
    app, cron, items = _app_and_cron(monkeypatch, w)
    for it in items:
        assert it["sizing"].get("budget_unknown") is True
        assert it["sizing"].get("budget_reason") == ca.UNREAD_REASON
    budget = cron["budget"]
    assert budget["state"] == "unknown" and budget["reason"] == ca.UNREAD_REASON
    html = notify._budget_banner(budget, "this email")
    expected = hold_reasons.budget_note(hold_reasons.BUDGET_UNKNOWN, {"why": ca.UNREAD_REASON})
    assert _html.escape(expected) in html
    assert _html.escape(ca.UNREAD_REASON) in html


# =================================================================== W3 decision text
def _cache(**kw):
    c = {"state": "ok", "day": "2026-12-22", "leverage": 1.7, "leverage_max": 2.25,
         "leverage_left": 1500.0, "basis_source": "journal"}
    c.update(kw)
    return c


_FLOOR_FIELDS = {"cash_check": ca.FLOORED, "cash_floor": "2026-12-21T01:22:00+00:00",
                 "cash_withheld": False, "gap_applied": True, "gap_adjustment": -1800.0,
                 "gap_tickers": ["BBB"], "gap_buy_tickers": ["BBB"], "leverage_gap_buy": None,
                 "leverage_gap_tickers": []}


def test_w3_no_clause_is_byte_identical():
    plain = ldt.decision_text(_cache(), "2026-12-22")
    for extra in ({}, {"cash_check": ca.CURRENT}, {"cash_check": ca.LEGACY},
                  {**_FLOOR_FIELDS, "gap_applied": False, "gap_adjustment": 0.0}):
        assert ldt.decision_text(_cache(**extra), "2026-12-22") == plain, extra
    assert plain.endswith(ldt._TAIL)


def test_w3_clause_sits_between_the_body_and_the_tail():
    plain = ldt.decision_text(_cache(), "2026-12-22")
    got = ldt.decision_text(_cache(**_FLOOR_FIELDS), "2026-12-22")
    clause = ca.floor_clause({**_cache(), **_FLOOR_FIELDS})
    assert clause and got == plain[:-len(ldt._TAIL)] + " " + clause + ldt._TAIL


def test_w3_masked_text_hides_the_clause_dollars_too():
    got = ldt.decision_text(_cache(**_FLOOR_FIELDS), "2026-12-22", mask=True)
    assert "BBB" in got and not re.search(r"\$\d", got) and "$" not in got


def test_w3_a_cache_that_is_not_todays_carries_no_clause():
    got = ldt.decision_text(_cache(day="2026-12-21", **_FLOOR_FIELDS), "2026-12-22")
    assert got == ldt.decision_text(_cache(day="2026-12-21"), "2026-12-22")


def test_w3_offline_cache_states_are_unchanged():
    for c in (None, ldt.NOT_BUILT):
        assert ldt.decision_text(c, "2026-12-22").endswith(ldt._TAIL)


def test_w3_the_email_banner_appends_the_clause_in_ok_and_called_states():
    base = {"state": "ok", "pct_used": 10.0, "used_logged": 0.0, "used_allocated": 0.0,
            "used_list": 100.0, "left": 900.0, "leverage": 1.7, "leverage_max": 2.25,
            "leverage_left": 1500.0}
    floored = {**base, **_FLOOR_FIELDS}
    clause = ca.floor_clause(floored)
    assert clause
    assert _html.escape(clause) in notify._budget_banner(floored, "this email")
    assert "Net capital is" not in notify._budget_banner(base, "this email")
    called = {**floored, "state": "called", "called_by": "leverage", "leverage": 2.4,
              "basis_source": "journal"}
    assert _html.escape(ca.floor_clause(called)) in notify._budget_banner(called, "this email")
    other = {**floored, "state": "called", "reason": db_.CALLED_REASON}
    assert _html.escape(ca.floor_clause(other)) in notify._budget_banner(other, "this email")
    plain_called = {**called, "gap_applied": False, "gap_adjustment": 0.0}
    assert "Net capital is" not in notify._budget_banner(plain_called, "this email")


# =================================================================== W4 account_cash_sets
def _acct_rows():
    return _df([
        R("2026-12-21 15:30", "BUY", "AAA", 1),                       # before the floor
        R("2026-12-22 09:45", "BUY", "BBB", 20),                      # gap BUY   -2000
        R("2026-12-22 10:00", "SELL", "AAA", 5),                      # gap SELL  +500
        R("2026-12-22 12:30", "BUY", "CCC", 3),                       # after the save -300
        R("2026-12-22 16:00", "BUY", "DDD", 2, kind="placeholder"),   # the save's own day, unknown
    ])


def test_w4_no_floor_is_byte_identical_to_today():
    df = _acct_rows()
    today = st.account_cash_sets(df, U(SAVE))
    assert st.account_cash_sets(df, U(SAVE), floor_at=None) == today
    assert set(today) == {"certain_tickers", "certain_delta", "unknown_tickers", "unknown_delta"}
    assert today["certain_tickers"] == ["CCC"] and today["certain_delta"] == pytest.approx(-300.0)
    assert today["unknown_tickers"] == ["DDD"]


def test_w4_with_a_floor_gap_rows_are_their_own_set_and_never_in_certain():
    df = _acct_rows()
    out = st.account_cash_sets(df, U(SAVE), floor_at=U(FLOOR))
    assert out["certain_tickers"] == ["CCC"] and out["certain_delta"] == pytest.approx(-300.0)
    assert out["unknown_tickers"] == ["DDD"]
    # each side states its OWN dollars (positive), never the net of the two
    assert out["gap_buy_tickers"] == ["BBB"] and out["gap_buy_delta"] == pytest.approx(2000.0)
    assert out["gap_sell_tickers"] == ["AAA"] and out["gap_sell_delta"] == pytest.approx(500.0)
    assert "gap_tickers" not in out and "gap_delta" not in out
    assert not {"AAA", "BBB"} & set(out["certain_tickers"])
    # never summed: the gap figure is its own, the certain one is untouched
    base = st.account_cash_sets(df, U(SAVE))
    assert out["certain_delta"] == base["certain_delta"]
    assert out["unknown_delta"] == base["unknown_delta"]


def test_w4_a_floor_at_or_after_the_save_has_an_empty_gap_and_unreadable_floor_is_none():
    df = _acct_rows()
    out = st.account_cash_sets(df, U(SAVE), floor_at=U("2026-12-22 15:00"))
    assert out["gap_buy_tickers"] == [] and out["gap_buy_delta"] == 0.0
    assert out["gap_sell_tickers"] == [] and out["gap_sell_delta"] == 0.0
    assert st.account_cash_sets(None, U(SAVE), floor_at=U(FLOOR)) is None


def test_w4_an_unreadable_floor_keeps_the_four_base_keys_and_no_gap_keys():
    df = _acct_rows()
    base = st.account_cash_sets(df, U(SAVE))
    out = st.account_cash_sets(df, U(SAVE), floor_at="junk")
    assert out == base and out is not None
    assert not {"gap_buy_tickers", "gap_sell_tickers", "gap_buy_delta", "gap_sell_delta"} & set(out)
    # an unreadable log or sync time is still None
    assert st.account_cash_sets(None, U(SAVE), floor_at="junk") is None


def test_w4_a_buy_and_a_larger_sale_in_the_gap_are_two_dollar_figures_not_a_net():
    df = _df([R("2026-12-22 09:45", "BUY", "BBB", 30),     # 3000
              R("2026-12-22 10:00", "SELL", "AAA", 32)])   # 3200 (net would read +200)
    out = st.account_cash_sets(df, U(SAVE), floor_at=U(FLOOR))
    assert out["gap_buy_delta"] == pytest.approx(3000.0)
    assert out["gap_sell_delta"] == pytest.approx(3200.0)


# =================================================================== W5 the broker lane
from tests.test_c5_cash_as_of_store import _STAMPS, _POS, _acct, _run as _lane_run  # noqa: E402

NO_STAMP_FAILURE = ("balance: no SnapTrade holdings refresh stamp for the synced account; every "
                    "new-position size is withheld until a sync records one")
DROPPED_FAILURE = ("balance: the cash row's refresh stamp wasn't stored (the broker_as_of "
                   "column is missing); apply docs/sql/c5-account-cash-broker-as-of.sql")


@pytest.fixture(autouse=True)
def _reset_failure_detail():
    cr._LAST_LANE_FAILURE_DETAIL = None
    yield
    cr._LAST_LANE_FAILURE_DETAIL = None


def _accounts(**over):
    return [_acct(a, s, "dict") for a, s in dict(_STAMPS, **over).items()]


@pytest.mark.parametrize("junk", [None, "2026-12-23", "garbage", 12345])
def test_w5_no_usable_stamp_is_a_lane_failure_but_the_save_still_happens(monkeypatch, capsys, junk):
    saves, out, rc = _lane_run(monkeypatch, _accounts(individual=junk), _POS, capsys)
    assert len(saves) == 1 and saves[0]["as_of"] is None
    assert rc == 1
    assert NO_STAMP_FAILURE in cr._LAST_LANE_FAILURE_DETAIL
    assert "no SnapTrade holdings refresh stamp for the synced account" in out


def test_w5_a_stamped_account_is_rc_0(monkeypatch, capsys):
    saves, out, rc = _lane_run(monkeypatch, _accounts(), _POS, capsys)
    assert rc == 0 and saves[0]["as_of"] == "2026-12-23T17:47:14+00:00"
    assert not cr._LAST_LANE_FAILURE_DETAIL


def test_w5_a_dropped_stamp_column_is_a_lane_failure_too(monkeypatch, capsys):
    saves, out, rc = _lane_run(monkeypatch, _accounts(), _POS, capsys,
                               save_info={"as_of_dropped": True})
    assert len(saves) == 1 and rc == 1
    assert DROPPED_FAILURE in cr._LAST_LANE_FAILURE_DETAIL
    assert "cash stamp NOT stored" in out and "c5-account-cash-broker-as-of.sql" in out


def test_w5_a_failing_stamp_lookup_is_a_log_line_and_never_skips_the_save(monkeypatch, capsys):
    def _boom(_a):
        raise RuntimeError("lookup boom")
    monkeypatch.setattr(cr.broker_connection, "holdings_stamp", _boom)
    saves, out, rc = _lane_run(monkeypatch, _accounts(), _POS, capsys)
    assert len(saves) == 1 and saves[0]["as_of"] is None
    assert rc == 1 and "lookup boom" in out
    assert NO_STAMP_FAILURE in cr._LAST_LANE_FAILURE_DETAIL


def test_w5_a_failing_stamp_log_line_never_fails_the_lane_or_skips_the_save(monkeypatch, capsys):
    class _BadStamp:
        def isoformat(self):
            return "2026-12-23T17:47:14+00:00"

        def astimezone(self, *_a):
            raise RuntimeError("format boom")

        def __rsub__(self, other):
            raise RuntimeError("format boom")

    monkeypatch.setattr(cr.broker_connection, "holdings_stamp", lambda _a: _BadStamp())
    saves, out, rc = _lane_run(monkeypatch, _accounts(), _POS, capsys)
    assert len(saves) == 1 and saves[0]["as_of"] == "2026-12-23T17:47:14+00:00"
    assert rc == 0


def test_w5_balance_unavailable_still_saves_nothing(monkeypatch, capsys):
    saves, out, rc = _lane_run(monkeypatch, _accounts(), _POS, capsys, balance=False)
    assert saves == [] and rc == 1


# =================================================================== W6 versions
def test_w6_the_sizing_version_is_13_in_both_places():
    # 12 -> 13 with BuyWindowSplit Part 2 C3b-8a (2026-12-26); the history lines below stay pinned
    assert db_.BUDGET_SIZING_VERSION == 13
    assert daily_briefing.SIZING_FORMULA_VERSION == 13
    assert re.search(r"^#\s+9 = ", inspect.getsource(daily_briefing), re.M)


# =================================================================== C5-2a note 1 (db loader)
class _Res:
    def __init__(self, data):
        self.data = data


class _Q:
    def __init__(self, client):
        self._c = client

    def select(self, cols):
        self._c.selects.append(cols)
        return self

    def eq(self, *a):
        return self

    def limit(self, *a):
        return self

    def execute(self):
        return _Res([{"cash_balance": 1.0, "note": "n", "updated_at": "2026-12-23T18:00:00+00:00"}])


class _C:
    def __init__(self):
        self.selects = []

    def table(self, name):
        return _Q(self)


def test_db_loader_reads_the_missing_column_flag_once(monkeypatch):
    """C5-2a review note 1: the flag was read twice (`is not None`, then the subtraction), so
    a clear between the two reads raised TypeError out of the loader."""
    monkeypatch.setattr(db, "has_db", lambda: True)
    c = _C()
    monkeypatch.setattr(db, "_CLIENT", c)

    def _clearing_clock():
        db._as_of_missing_at = None          # another thread cleared the flag mid-call
        return 1000.0

    monkeypatch.setattr(db, "_as_of_missing_at", 990.0)
    monkeypatch.setattr(db.time, "monotonic", _clearing_clock)
    rows = db._load_account_cash_rows()
    assert rows and c.selects == ["cash_balance,note,updated_at"]      # inside the window: legacy


# =================================================================== time-context matrix
def _clause(fields):
    return ca.floor_clause(fields)


def test_tc_weekend_a_sunday_stamp_read_monday_is_current_and_equals_legacy():
    w = _sc("2026-12-21 11:15:00", "2026-12-20 15:18:00", [R("2026-12-21 09:45", "BUY", "BBB", 20)])
    chk, head, got, fields = _chain(w)
    assert chk["state"] == ca.CURRENT
    _same_as_legacy(head, got)
    assert _clause(fields) is None


def test_tc_weekend_a_friday_freeze_read_monday_is_floored_with_the_right_gap():
    rows = [R("2026-12-18 15:30", "BUY", "AAA", 1),                       # before the 16:10 stamp
            R("2026-12-18 16:00", "BUY", "CCC", 1, kind="placeholder"),   # the floor's own ET day: gap (note 6)
            R("2026-12-21 09:45", "BUY", "BBB", 20)]                       # Monday morning: gap
    w = _sc("2026-12-21 11:15:00", "2026-12-18 16:10:00", rows, snap=None)
    chk, head, got, fields = _chain(w)
    assert chk["state"] == ca.FLOORED
    assert got["gap_applied"] is True
    assert got["gap_tickers"] == ["BBB", "CCC"] and got["gap_buy_tickers"] == ["BBB", "CCC"]
    assert got["gap_adjustment"] == pytest.approx(-2100.0)
    assert got["basis"] == pytest.approx(head["basis"] - 2100.0)
    t = _clause(fields)
    assert t and "BBB and CCC" in t and "AAA" not in t


def test_tc_weekend_boundary_exactly_36_hours_is_current_and_one_second_more_is_floored():
    sat = "2026-12-19 23:15:00"
    assert ca.decide(_sc("2026-12-21 11:15:00", sat)["cash_rec"])["state"] == ca.CURRENT
    assert ca.decide(_sc("2026-12-21 11:15:00", "2026-12-19 23:14:59")["cash_rec"])["state"] == ca.FLOORED


def test_tc_christmas_a_holiday_week_stamp_is_current_then_floored_with_no_clause_on_an_empty_gap():
    w = _sc("2026-12-25 11:15:00", "2026-12-24 12:30:00", [R("2026-12-24 12:00", "BUY", "BBB", 5)], snap=None)
    chk, head, got, fields = _chain(w)
    assert chk["state"] == ca.CURRENT
    _same_as_legacy(head, got)
    # no holiday refresh: Saturday's save reads the 12-24 stamp (46.75 h); the half-day close at
    # 13:00 left nothing after the stamp, so the gap is empty and no clause is made
    w2 = _sc("2026-12-26 11:15:00", "2026-12-24 12:30:00", [R("2026-12-24 12:00", "BUY", "BBB", 5)], snap=None)
    chk2, head2, got2, fields2 = _chain(w2)
    assert chk2["state"] == ca.FLOORED
    assert got2["gap_applied"] is True and got2["gap_adjustment"] == 0.0
    assert got2["basis"] == pytest.approx(head2["basis"])
    assert _clause(fields2) is None


def test_tc_new_year_a_44_hour_stamp_is_floored_and_a_jan_1_visit_reads_current():
    # Weekdays: 2026-12-31 is a Thursday, 2027-01-01 a Friday (NYSE holiday), 2027-01-02 a
    # Saturday, 2027-01-04 a Monday.
    for iso, wd in (("2026-12-31", 3), ("2027-01-01", 4), ("2027-01-02", 5), ("2027-01-04", 0)):
        assert pd.Timestamp(iso).weekday() == wd, iso
    buy = R("2027-01-02 09:45", "BUY", "BBB", 20)
    # NB: Saturday 01-02 is not a trading day; the arithmetic is what is pinned here.
    w = _sc("2027-01-02 11:15:00", "2026-12-31 15:00:00", [buy], snap=None)
    chk, head, got, fields = _chain(w)
    assert chk["state"] == ca.FLOORED
    assert _clause(fields).startswith("Net capital is $2,000 lower than the cash record")
    wb = _sc("2027-01-02 11:15:00", "2026-12-31 15:00:00", [buy])           # a broker-bound basis
    _chk, _head, gotb, fieldsb = _chain(wb)
    assert _clause(fieldsb).startswith("Leverage includes BBB's $2,000 buy")
    w1 = _sc("2027-01-01 11:15:00", "2026-12-31 15:00:00", [], snap=None)
    assert ca.decide(w1["cash_rec"])["state"] == ca.CURRENT


def test_tc_new_year_monday_visit_after_the_holiday_weekend_floors_and_takes_off_the_buy():
    # Stamp Thu 2026-12-31 15:00 ET, save Mon 2027-01-04 11:15 ET (92.25 h: no refresh over the
    # Fri holiday and the weekend). A BUY filled Mon 10:00 ET is in the gap (Fri 01-01 has no fills).
    buy = R("2027-01-04 10:00", "BUY", "BBB", 20)
    w = _sc("2027-01-04 11:15:00", "2026-12-31 15:00:00", [buy], snap=None)
    chk, head, got, fields = _chain(w)
    assert chk["state"] == ca.FLOORED
    assert got["gap_applied"] is True and got["gap_adjustment"] == pytest.approx(-2000.0)
    assert got["basis"] == pytest.approx(head["basis"] - 2000.0)
    assert _clause(fields).startswith("Net capital is $2,000 lower than the cash record")
    # the Account page's gap set names the same buy, with its own dollars
    sets = st.account_cash_sets(w["trades"], U("2027-01-04 11:15:00"),
                                floor_at=ca.parse_check(chk)[1])
    assert sets["gap_buy_tickers"] == ["BBB"] and sets["gap_buy_delta"] == pytest.approx(2000.0)


@pytest.mark.parametrize("stamp,save,state,floor_wall", [
    # spring forward: wall 37 h, elapsed 36 h
    ("2027-03-13T04:15:00Z", "2027-03-14T16:15:00Z", ca.CURRENT, None),
    ("2027-03-13T04:14:59Z", "2027-03-14T16:15:00Z", ca.FLOORED, "Fri Mar 12, 11:14 PM ET"),
    # fall back: wall 35 h, elapsed 36 h
    ("2027-11-06T03:15:00Z", "2027-11-07T15:15:00Z", ca.CURRENT, None),
    ("2027-11-06T03:14:59Z", "2027-11-07T15:15:00Z", ca.FLOORED, "Fri Nov 5, 11:14 PM ET"),
])
def test_tc_dst_days_count_elapsed_time_not_wall_clock(stamp, save, state, floor_wall):
    rec = {"cash_balance": 1.0, "note": fcb.bf.BROKER_CASH_NOTE, "updated_at": save, ca.AS_OF_KEY: stamp}
    d = ca.decide(rec)
    assert d["state"] == state
    if floor_wall:
        assert ca.floor_text(d["floor"]) == floor_wall


def test_tc_dst_floor_text_shows_the_right_et_hour_on_both_sides():
    assert ca.floor_text("2027-03-13T04:15:00Z") == "Fri Mar 12, 11:15 PM ET"     # EST
    assert ca.floor_text("2027-03-14T16:15:00Z") == "Sun Mar 14, 12:15 PM ET"     # EDT
    assert ca.floor_text("2027-11-06T03:15:00Z") == "Fri Nov 5, 11:15 PM ET"      # EDT
    assert ca.floor_text("2027-11-07T15:15:00Z") == "Sun Nov 7, 10:15 AM ET"      # EST


def test_tc_after_hours_a_tuesday_evening_visit_reads_the_midday_save():
    now_min = 4 * 60 + 45                                   # 16:15 save, visited at 21:00
    w = _sc("2026-12-22 16:15:00", "2026-12-21 14:00:00", [], now_min=now_min)
    chk, head, got, fields = _chain(w)
    assert chk["state"] == ca.CURRENT
    _same_as_legacy(head, got)
    w2 = _sc("2026-12-22 16:15:00", "2026-12-21 04:14:59", [], now_min=now_min)
    assert ca.decide(w2["cash_rec"])["state"] == ca.FLOORED


def test_tc_logged_a_day_late_a_gap_buy_is_subtracted_once_a_gap_sell_never_added():
    # The code has no log-time input, only `traded_at`: a trade "logged a day late" is just a
    # normal fill, placed by its FILL time. These rows are ordinary fills at those times.
    save, stamp = "2026-12-21 11:15:00", "2026-12-19 10:00:00"          # 49.25 h
    rows = [R("2026-12-21 10:00", "BUY", "BBB", 20),                    # filled Mon 10:00, logged Tue
            R("2026-12-21 10:05", "SELL", "AAA", 3),                    # the same-day sale
            R("2026-12-18 15:00", "BUY", "CCC", 4)]                     # filled Fri 15:00, before the floor
    w = _sc(save, stamp, rows, snap=None)
    chk, head, got, fields = _chain(w)
    assert chk["state"] == ca.FLOORED
    assert got["gap_adjustment"] == pytest.approx(-2000.0)               # once
    assert got["basis"] == pytest.approx(head["basis"] - 2000.0)         # the SELL is never added
    assert got["gap_tickers"] == ["AAA", "BBB"] and got["gap_buy_tickers"] == ["BBB"]
    assert "CCC" not in got["gap_tickers"]
    assert got["gap_uncertain"] == pytest.approx(2000.0 + 300.0)


def test_tc_logged_a_day_late_the_broker_path_adds_only_the_gap_buy_to_the_gross():
    rows = [R("2026-12-21 10:00", "BUY", "BBB", 20), R("2026-12-21 10:05", "SELL", "AAA", 3)]
    w = _sc("2026-12-21 11:15:00", "2026-12-19 10:00:00", rows)
    chk, head, got, fields = _chain(w)
    assert chk["state"] == ca.FLOORED
    assert got["leverage_gap_buy"] == pytest.approx(2000.0)
    assert fields["leverage_gap_buy"] == pytest.approx(2000.0)
    assert fields["leverage_gap_tickers"] == ["BBB"]


def test_tc_recovery_a_fresh_stamp_after_a_floored_save_removes_the_clause():
    rows = [R("2026-12-22 09:45", "BUY", "BBB", 20)]
    w1 = _sc("2026-12-22 11:15:00", "2026-12-20 19:15:00", rows, snap=None)         # 40 h
    c1, h1, g1, f1 = _chain(w1)
    assert c1["state"] == ca.FLOORED and _clause(f1)
    w2 = _sc("2026-12-22 16:15:00", "2026-12-22 16:10:00", rows, snap=None)
    c2, h2, g2, f2 = _chain(w2)
    assert c2["state"] == ca.CURRENT
    _same_as_legacy(h2, g2)
    assert _clause(f2) is None


def test_tc_stale_floor_exactly_7_days_still_sizes_and_8_days_withholds_everywhere(monkeypatch):
    now = U("2026-12-22 12:00")
    kw = dict(gross_book=12000.0, net_capital=8000.0, basis_state="levered", cash_balance=-4000.0,
              cash_as_of=U(SAVE), trades_df=_df([]), day=None, now=now)

    def basis(age_from):
        return db_.budget_basis(kw["gross_book"], kw["net_capital"], kw["basis_state"],
                                kw["cash_balance"], kw["cash_as_of"], kw["trades_df"], None,
                                now, age_from=age_from)

    seven = basis(now - pd.Timedelta(days=ACCOUNT_CASH_STALE_DAYS))
    assert seven["state"] == "ok"
    eight = basis(now - pd.Timedelta(days=ACCOUNT_CASH_STALE_DAYS + 1))
    assert eight["state"] == "unknown" and eight["cash_floor_stale"] is True
    # the cards / Account line / email: the same withheld reading
    w = _sc(SAVE, "2026-12-10 10:00:00", [GAP_BUY])
    chk, head, got, fields = _chain(w)
    assert got["state"] == "unknown" and fields["cash_withheld"] is True
    # every real caller hands the clause the cache / basis, which carries its own `reason`
    assert got["reason"] and "7 days" in got["reason"]
    t = ca.floor_clause({**fields, "state": "unknown", "reason": got["reason"]})
    assert t.startswith("No new-position sizes today: Robinhood's cash figure is SnapTrade's copy from")
    assert "more than 7 days old" in t
    app, cron, items = _app_and_cron(monkeypatch, w)
    assert all(it["sizing"].get("budget_unknown") for it in items)
    banner = notify._budget_banner(cron["budget"], "this email")
    assert _html.escape("more than 7 days old") in banner


# =================================================================== C5-2c: app.py wiring (AST pins)
# No test imports app.py: each consumer end is pinned on the parsed tree.
def _app_tree():
    from pathlib import Path

    from tests._ast_cache import shared_tree
    return shared_tree(Path(__file__).resolve().parent.parent / "app.py")


def _calls_of(tree, owner, attr):
    import ast
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute) and n.func.attr == attr
            and isinstance(n.func.value, ast.Name) and n.func.value.id == owner]


def _u(node):
    import ast
    return ast.unparse(node)


def test_2c_the_home_memo_signature_carries_the_cash_stamp_verdict_beside_the_cash_stamps():
    import ast
    tree = _app_tree()
    sigs = _calls_of(tree, "_cash_as_of", "signature")
    assert len(sigs) == 1
    assert "_f255_nc['budget_inputs'].get('cash_check')" in _u(sigs[0])
    tuples = [n for n in ast.walk(tree) if isinstance(n, ast.Tuple)
              and any(e is sigs[0] for e in n.elts)]
    assert tuples and any(_u(e) == "str(_f255_nc['cash_as_of'])" for e in tuples[0].elts)


def test_2c_floor_clause_is_rendered_on_analysis_watchlist_and_account_with_mask_and_escape():
    tree = _app_tree()
    calls = _calls_of(tree, "_cash_as_of", "floor_clause")
    firsts = sorted(_u(c.args[0]) for c in calls)
    assert firsts == sorted(["_an_bplan['summary']", "_wl_bplan['summary']", "_bf_basis"])
    for c in calls:
        mask = [k for k in c.keywords if k.arg == "mask"]
        assert mask and "_privacy" in _u(mask[0].value), _u(c)
    captions = _calls_of(tree, "st", "caption")
    for var in ("_an_cfx", "_wl_cfx", "_bf_cf"):
        hits = [_u(c) for c in captions if f"{var}.replace('$', '\\\\$')" in _u(c)]
        assert hits, var


def test_2c_both_cash_as_of_lines_go_through_as_of_line_with_the_old_text_as_the_fallback():
    tree = _app_tree()
    calls = _calls_of(tree, "_cash_as_of", "as_of_line")
    assert len(calls) == 2
    for c in calls:
        assert [_u(a) for a in c.args] == ["_acct", "_stamp_et_date"]


def test_2c_account_gap_set_is_read_only_under_a_floor_and_said_with_its_kinds():
    tree = _app_tree()
    sets = _calls_of(tree, "sync_timing", "account_cash_sets")
    assert len(sets) == 1 and [k.arg for k in sets[0].keywords] == ["floor_at"]
    assert _u(sets[0].keywords[0].value) == "_ac_floor"
    gaps = _calls_of(tree, "_cash_as_of", "gap_sentence")
    assert len(gaps) == 1
    assert sorted(k.arg for k in gaps[0].keywords) == [
        "buy_delta", "buy_tickers", "sale_delta", "sale_tickers"]
    # the formatter is the privacy mask (a lambda over `_m(`), and the caption escapes `$`
    assert [_u(a) for a in gaps[0].args][0] == "_ac_floor"
    fmt = gaps[0].args[1]
    import ast
    assert isinstance(fmt, ast.Lambda) and "_m(" in _u(fmt)
    captions = _calls_of(tree, "st", "caption")
    assert any("_ac_gap.replace('$', '\\\\$')" in _u(c) for c in captions)


def test_2c_account_net_capital_readout_uses_homes_strict_trades_and_clock():
    tree = _app_tree()
    calls = [c for c in _calls_of(tree, "_effective_capital", "reconciled_basis")
             if "_bf_nc" in _u(c.args[0])]
    assert len(calls) == 1
    assert [_u(a) for a in calls[0].args] == [
        "_bf_nc['budget_inputs']", "_budget_strict_trades()", "_today_et()", "_now_et()"]

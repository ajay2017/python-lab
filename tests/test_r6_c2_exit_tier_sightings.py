"""R6 C2 -- ExitSignalFlicker step (1): the `exit_tier_sightings` capture.

One row per held ticker per Brief / cron build, so a tier going away is an explicit row
(`assessed=True, tier NULL`) and a name the check could not read is `assessed=False`
(never read as "cleared").  Pure helpers (`exit_advisor.assessable`,
`exit_signal_capture.sighting_inputs / sighting_rows / sighting_signature / app_save_plan`),
the db writer, the Brief's additive result key, the engine payload key, the cron wiring
and the app wiring (pinned at both ends).  Time-context matrix: docs/plans/r6-history-rows.md
section 6 "C2".
"""
import ast
import re
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import db
from stock_analyzer import exit_advisor
from stock_analyzer import exit_signal_capture as esc
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer.constants import DETERIORATION_TREND_MA
from stock_analyzer.daily_briefing import build_daily_briefing
from tests.conftest import make_port_df

pytestmark = pytest.mark.fast

ET = ZoneInfo("America/New_York")
_ROOT = Path(__file__).resolve().parent.parent
_MA = f"SMA_{DETERIORATION_TREND_MA}"

_COLUMNS = {
    "seen_at", "session_date", "phase", "price_session", "source", "ticker", "assessed",
    "tier", "risk_off", "price", "price_cached", "dd_from_peak_pct", "basis",
}


def _at(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


# A trading Thursday, mid-session.
BUILT = _at(2026, 12, 10, 10, 30)


def _frame(n=60, close=100.0, ma=100.0):
    return pd.DataFrame({"Close": [close] * n, _MA: [ma] * n})


def _port(rows):
    """rows: [(ticker, price)] -> a minimal port_df (Ticker, Price)."""
    return pd.DataFrame([{"Ticker": t, "Price": p} for t, p in rows])


def _inputs(port=None, held=None, det=None, **kw):
    args = dict(split_flagged=set(), risk_off_tickers=set(), risk_off_checked=True,
                basis="full", built_at=BUILT)
    args.update(kw)
    port = port if port is not None else _port([("AAA", 100.0)])
    held = held if held is not None else {"AAA": {"df": _frame()}}
    return esc.sighting_inputs(port, held, det if det is not None else [], **args)


def _by(inputs):
    return {n["ticker"]: n for n in inputs["names"]}


# ── exit_advisor.assessable ─────────────────────────────────────────────────

def _nan_ma_frame():
    return pd.DataFrame({"Close": [100.0] * 60, _MA: [float("nan")] * 60})


_EARLY_RETURN_INPUTS = [
    pytest.param(None, 100.0, id="no-df"),
    pytest.param(pd.DataFrame(), 100.0, id="empty-df"),
    pytest.param(pd.DataFrame({"Open": [1.0, 2.0]}), 100.0, id="no-close-col"),
    pytest.param(pd.DataFrame({"Close": [float("nan")] * 3, _MA: [1.0] * 3}), 100.0,
                 id="all-nan-close"),
    pytest.param(_frame(), None, id="price-none"),
    pytest.param(_frame(), 0.0, id="price-zero"),
    pytest.param(_frame(), -5.0, id="price-negative"),
    pytest.param(pd.DataFrame({"Close": [100.0] * 60}), 100.0, id="missing-ma-col"),
    pytest.param(_nan_ma_frame(), 100.0, id="sma-nan"),
]


@pytest.mark.parametrize("df,price", _EARLY_RETURN_INPUTS)
def test_assessable_agrees_with_assess_holdings_none_on_each_early_return(df, price):
    assert exit_advisor.assessable(df, price) is False
    assert exit_advisor.assess_holding("T", df, None, price=price) is None


def test_a_healthy_name_is_assessable_and_assess_holding_returns_no_tier():
    df = _frame()
    assert exit_advisor.assessable(df, 100.0) is True
    assert exit_advisor.assess_holding("T", df, None, price=100.0, age_days=200) is None


def test_a_firing_name_is_assessable():
    closes = [200.0] * 57 + [150.0, 120.0, 100.0]
    df = pd.DataFrame({"Close": closes, _MA: [180.0] * 60})
    assert exit_advisor.assessable(df, 100.0) is True
    out = exit_advisor.assess_holding("T", df, None, price=100.0, avg_cost=190.0, shares=5,
                                      age_days=200)
    assert out is not None and out["tier"] in (exit_advisor.WATCH, exit_advisor.TRIM,
                                               exit_advisor.EXIT)


def test_non_positive_closes_pass_assessable_and_stay_inside_assess_holding():
    # The peak <= 0 early return needs non-positive closes; it is left inside
    # assess_holding (documented there), so `assessable` is the INPUT guards only.
    df = pd.DataFrame({"Close": [-5.0] * 60, _MA: [-5.0] * 60})
    assert exit_advisor.assessable(df, 10.0) is True
    assert exit_advisor.assess_holding("T", df, None, price=10.0, age_days=200) is None


# ── sighting_inputs ─────────────────────────────────────────────────────────

def test_inputs_one_name_per_held_ticker_with_every_field():
    port = _port([("AAA", 100.0), ("BBB", 50.0)])
    held = {"AAA": {"df": _frame()}, "BBB": {"df": _frame(), "stale_as_of": "2026-12-09"}}
    det = [{"ticker": "BBB", "tier": "TRIM", "dd_from_peak_pct": 12.5}]
    inp = _inputs(port, held, det, risk_off_tickers={"AAA"}, basis="depth_only")
    assert inp["built_at"] is BUILT
    assert [n["ticker"] for n in inp["names"]] == ["AAA", "BBB"]
    a, b = _by(inp)["AAA"], _by(inp)["BBB"]
    assert a == {"ticker": "AAA", "assessed": True, "tier": None, "risk_off": True,
                 "price": 100.0, "price_cached": False, "dd_from_peak_pct": None,
                 "basis": "depth_only"}
    assert b == {"ticker": "BBB", "assessed": True, "tier": "TRIM", "risk_off": False,
                 "price": 50.0, "price_cached": True, "dd_from_peak_pct": 12.5,
                 "basis": "depth_only"}


@pytest.mark.parametrize("tier", ["WATCH", "TRIM", "EXIT"])
def test_each_tier_is_carried(tier):
    inp = _inputs(det=[{"ticker": "AAA", "tier": tier, "dd_from_peak_pct": 9.0}])
    assert _by(inp)["AAA"]["tier"] == tier


def test_an_unknown_tier_string_reads_as_no_tier():
    inp = _inputs(det=[{"ticker": "AAA", "tier": "BOGUS", "dd_from_peak_pct": 9.0}])
    assert _by(inp)["AAA"]["tier"] is None


def test_a_split_flagged_name_is_not_assessed_and_has_no_tier():
    inp = _inputs(split_flagged={"AAA"})
    n = _by(inp)["AAA"]
    assert n["assessed"] is False and n["tier"] is None


def test_split_flag_matching_is_case_and_space_insensitive():
    inp = _inputs(split_flagged={" aaa "})
    assert _by(inp)["AAA"]["assessed"] is False


def test_an_unpriced_name_is_not_assessed():
    inp = _inputs(port=_port([("AAA", None)]))
    n = _by(inp)["AAA"]
    assert n["assessed"] is False and n["price"] is None and n["tier"] is None


def test_a_nan_or_infinite_price_is_stored_as_none_and_not_assessed():
    for bad in (float("nan"), float("inf")):
        inp = _inputs(port=_port([("AAA", bad)]))
        n = _by(inp)["AAA"]
        assert n["price"] is None and n["assessed"] is False


def test_a_missing_bundle_df_is_not_assessed():
    inp = _inputs(held={})
    assert _by(inp)["AAA"]["assessed"] is False
    inp = _inputs(held={"AAA": {"df": None}})
    assert _by(inp)["AAA"]["assessed"] is False
    inp = _inputs(held={"AAA": "not a dict"})
    assert _by(inp)["AAA"]["assessed"] is False


def test_a_missing_ma_column_is_not_assessed():
    inp = _inputs(held={"AAA": {"df": pd.DataFrame({"Close": [100.0] * 60})}})
    assert _by(inp)["AAA"]["assessed"] is False


def test_a_healthy_assessable_name_is_assessed_with_no_tier():
    n = _by(_inputs())["AAA"]
    assert n["assessed"] is True and n["tier"] is None and n["dd_from_peak_pct"] is None


def test_tickers_are_normalised_and_deduplicated():
    port = _port([(" aaa ", 100.0), ("AAA", 99.0), ("", 5.0)])
    inp = _inputs(port=port, held={"AAA": {"df": _frame()}}, risk_off_tickers={" aaa"})
    assert [n["ticker"] for n in inp["names"]] == ["AAA"]
    assert inp["names"][0]["risk_off"] is True
    assert inp["names"][0]["price"] == 100.0       # first row wins


def test_price_cached_is_stale_as_of_is_not_none_never_truthiness():
    held = {"AAA": {"df": _frame(), "stale_as_of": None}}
    assert _by(_inputs(held=held))["AAA"]["price_cached"] is False
    held = {"AAA": {"df": _frame()}}                                # key absent
    assert _by(_inputs(held=held))["AAA"]["price_cached"] is False
    held = {"AAA": {"df": _frame(), "stale_as_of": "2026-12-09"}}
    assert _by(_inputs(held=held))["AAA"]["price_cached"] is True
    # An empty string is "set": C1's app `_es_cached` and the engine's snapshot loops all
    # test `is not None`, so a saved copy dated "" still counts as cached.
    held = {"AAA": {"df": _frame(), "stale_as_of": ""}}
    assert _by(_inputs(held=held))["AAA"]["price_cached"] is True


def test_price_cached_agrees_with_the_apps_es_cached_rule_on_every_value():
    for v in (None, "", "2026-12-09", 0, False):
        held = {"AAA": {"df": _frame(), "stale_as_of": v}}
        app_rule = isinstance(held["AAA"], dict) and held["AAA"].get("stale_as_of") is not None
        assert _by(_inputs(held=held))["AAA"]["price_cached"] is app_rule


def test_a_non_finite_dd_is_none():
    inp = _inputs(det=[{"ticker": "AAA", "tier": "WATCH", "dd_from_peak_pct": float("nan")}])
    assert _by(inp)["AAA"]["dd_from_peak_pct"] is None


@pytest.mark.parametrize("built_at", [
    None, "2026-12-10T10:30:00", datetime(2026, 12, 10, 10, 30), 5,
])
def test_a_built_at_that_is_not_an_aware_datetime_gives_none(built_at):
    assert _inputs(built_at=built_at) is None


@pytest.mark.parametrize("port", [None, pd.DataFrame()])
def test_no_port_df_gives_none(port):
    assert esc.sighting_inputs(port, {}, [], split_flagged=set(), risk_off_tickers=set(),
                               risk_off_checked=True, basis="full", built_at=BUILT) is None


def test_inputs_never_raise_on_garbage():
    out = esc.sighting_inputs(_port([("AAA", 100.0)]), None, None, split_flagged=None,
                              risk_off_tickers=None, risk_off_checked=True, basis=None,
                              built_at=BUILT)
    assert out is not None
    n = out["names"][0]
    assert n["assessed"] is False and n["basis"] is None


# ── sighting_rows: the time-context matrix ──────────────────────────────────

def _rows_at(built_at, source="app", **kw):
    return esc.sighting_rows(_inputs(built_at=built_at, **kw), source=source)


def test_rows_carry_exactly_the_ddl_columns():
    rows = _rows_at(BUILT, det=[{"ticker": "AAA", "tier": "EXIT", "dd_from_peak_pct": 22.0}])
    assert len(rows) == 1
    assert set(rows[0]) == _COLUMNS and "id" not in rows[0]
    r = rows[0]
    assert r["seen_at"] == BUILT and r["session_date"] == date(2026, 12, 10)
    assert r["phase"] == "open" and r["price_session"] == date(2026, 12, 10)
    assert (r["source"], r["ticker"], r["assessed"], r["tier"]) == ("app", "AAA", True, "EXIT")
    assert r["risk_off"] is False and r["price"] == 100.0 and r["price_cached"] is False
    assert r["dd_from_peak_pct"] == 22.0 and r["basis"] == "full"


def test_rows_are_empty_on_a_saturday():
    assert _rows_at(_at(2026, 12, 12, 10, 30)) == []


def test_rows_are_empty_on_an_nyse_holiday():
    assert _rows_at(_at(2026, 12, 25, 10, 30)) == []          # Christmas, a Friday


def test_rows_at_08_14_et_are_pre_open_priced_at_the_previous_session():
    rows = _rows_at(_at(2026, 12, 10, 8, 14))
    assert rows[0]["phase"] == "pre_open"
    assert rows[0]["price_session"] == date(2026, 12, 9)
    assert rows[0]["session_date"] == date(2026, 12, 10)


def test_pre_open_after_a_weekend_is_priced_at_friday():
    rows = _rows_at(_at(2026, 12, 14, 8, 0))                   # Monday
    assert rows[0]["phase"] == "pre_open" and rows[0]["price_session"] == date(2026, 12, 11)


def test_the_half_day_after_its_13_00_close_is_after_close():
    rows = _rows_at(_at(2026, 12, 24, 13, 5))
    assert rows[0]["phase"] == "after_close" and rows[0]["price_session"] == date(2026, 12, 24)
    assert _rows_at(_at(2026, 12, 24, 12, 55))[0]["phase"] == "open"


def test_16_20_et_is_after_close():
    rows = _rows_at(_at(2026, 12, 10, 16, 20))
    assert rows[0]["phase"] == "after_close" and rows[0]["price_session"] == date(2026, 12, 10)


def test_the_first_premarket_after_the_dst_change_is_pre_open():
    built = _at(2027, 3, 15, 8, 0)                             # Monday, EDT (UTC-4)
    assert built.utcoffset().total_seconds() == -4 * 3600
    rows = _rows_at(built)
    assert rows[0]["phase"] == "pre_open" and rows[0]["price_session"] == date(2027, 3, 12)
    assert rows[0]["session_date"] == date(2027, 3, 15)


def test_2359_and_0001_et_are_different_session_dates():
    late = _rows_at(_at(2026, 12, 9, 23, 59))
    early = _rows_at(_at(2026, 12, 10, 0, 1))
    assert late[0]["session_date"] == date(2026, 12, 9) and late[0]["phase"] == "after_close"
    assert early[0]["session_date"] == date(2026, 12, 10) and early[0]["phase"] == "pre_open"


def test_session_date_is_the_et_date_even_for_a_utc_built_at():
    from datetime import timezone
    built = datetime(2026, 12, 11, 2, 0, tzinfo=timezone.utc)   # 21:00 ET on 12-10
    rows = esc.sighting_rows(_inputs(built_at=built), source="app")
    assert rows[0]["session_date"] == date(2026, 12, 10)


@pytest.mark.parametrize("source", ["app", "cron_premarket", "cron_scan"])
def test_every_allowed_source_is_stamped(source):
    assert _rows_at(BUILT, source=source)[0]["source"] == source


@pytest.mark.parametrize("source", ["cron", "", None, "APP", "cron_eod"])
def test_a_source_outside_the_ddl_check_gives_no_rows(source):
    assert _rows_at(BUILT, source=source) == []


def test_none_or_malformed_inputs_give_no_rows():
    assert esc.sighting_rows(None, source="app") == []
    assert esc.sighting_rows({}, source="app") == []
    assert esc.sighting_rows({"built_at": "x", "names": []}, source="app") == []
    assert esc.sighting_rows({"built_at": BUILT, "names": None}, source="app") == []
    assert esc.sighting_rows("nope", source="app") == []


def test_seen_at_is_the_build_clock_not_a_later_one():
    # The inputs carry their own built_at; nothing reads a clock at row time.
    inp = _inputs(built_at=_at(2026, 12, 10, 9, 0))
    a = esc.sighting_rows(inp, source="app")
    b = esc.sighting_rows(inp, source="app")
    assert a[0]["seen_at"] == _at(2026, 12, 10, 9, 0) == b[0]["seen_at"]


def test_the_row_helpers_read_no_clock():
    src = (_ROOT / "stock_analyzer" / "exit_signal_capture.py").read_text(encoding="utf-8")
    assert "now_et" not in src.replace("built_at", "")
    assert "datetime.now" not in src and "date.today" not in src and "utcnow" not in src


def test_a_withheld_name_still_gets_a_row():
    rows = _rows_at(BUILT, split_flagged={"AAA"})
    assert len(rows) == 1 and rows[0]["assessed"] is False and rows[0]["tier"] is None


# ── sighting_signature ──────────────────────────────────────────────────────

def _sig(det=None, **kw):
    port = _port([("BBB", 50.0), ("AAA", 100.0)])
    held = {"AAA": {"df": _frame()}, "BBB": {"df": _frame()}}
    return esc.sighting_signature(
        esc.sighting_rows(_inputs(port, held, det or [], **kw), source="app"))


def test_signature_is_a_sorted_tuple_of_ticker_tier_risk_off_assessed():
    s = _sig(det=[{"ticker": "BBB", "tier": "TRIM", "dd_from_peak_pct": 5.0}],
             risk_off_tickers={"AAA"})
    assert s == (("AAA", None, True, True), ("BBB", "TRIM", False, True))
    assert isinstance(s, tuple)


def test_signature_ignores_price_and_the_build_clock():
    a = _sig(built_at=_at(2026, 12, 10, 10, 0))
    b = _sig(built_at=_at(2026, 12, 10, 11, 0))
    assert a == b


def test_signature_changes_with_tier_risk_off_and_assessed():
    base = _sig()
    assert _sig(det=[{"ticker": "AAA", "tier": "WATCH", "dd_from_peak_pct": 1.0}]) != base
    assert _sig(risk_off_tickers={"AAA"}) != base
    assert _sig(split_flagged={"AAA"}) != base


def test_signature_of_no_rows_is_empty():
    assert esc.sighting_signature([]) == ()


# ── app_save_plan: the write throttle decision ──────────────────────────────

def _brief(tier=None, built_at=BUILT, key=True):
    det = [{"ticker": "AAA", "tier": tier, "dd_from_peak_pct": 9.0}] if tier else []
    b = {"act_today": [], "review_list": []}
    if key:
        b["exit_sighting_inputs"] = _inputs(det=det, built_at=built_at)
    return b


def _plan(brief, last=None, readonly=False, offline=False):
    return esc.app_save_plan(brief, last, readonly=readonly, offline=offline)


def test_the_first_build_of_a_session_writes():
    plan = _plan(_brief("TRIM"))
    assert plan is not None
    assert plan["key"] == (date(2026, 12, 10), "app")
    assert [r["ticker"] for r in plan["rows"]] == ["AAA"]
    assert plan["last_sigs"] == {plan["key"]: plan["signature"]}
    assert plan["signature"] == esc.sighting_signature(plan["rows"])


def test_a_to_b_to_a_writes_three_times_and_an_identical_signature_once():
    last, writes = None, 0
    for i, tier in enumerate(["TRIM", "EXIT", "TRIM", "TRIM", "TRIM"]):
        plan = _plan(_brief(tier, built_at=_at(2026, 12, 10, 10, 30 + i)), last)
        if plan is not None:
            writes += 1
            last = plan["last_sigs"]
    assert writes == 3


def test_a_tier_going_away_is_a_write():
    last = _plan(_brief("TRIM"))["last_sigs"]
    plan = _plan(_brief(None, built_at=_at(2026, 12, 10, 10, 45)), last)
    assert plan is not None
    assert plan["rows"][0]["assessed"] is True and plan["rows"][0]["tier"] is None


def test_an_unchanged_signature_does_not_write():
    first = _plan(_brief("TRIM"))
    assert _plan(_brief("TRIM", built_at=_at(2026, 12, 10, 10, 50)), first["last_sigs"]) is None


def test_the_throttle_key_resets_across_the_et_midnight():
    late = _plan(_brief("TRIM", built_at=_at(2026, 12, 9, 23, 59)))
    assert late["key"][0] == date(2026, 12, 9)
    early = _plan(_brief("TRIM", built_at=_at(2026, 12, 10, 0, 1)), late["last_sigs"])
    assert early is not None and early["key"][0] == date(2026, 12, 10)


def test_a_failed_save_leaves_the_last_signature_unset_so_the_next_build_retries():
    # The caller stores plan["last_sigs"] only after a True save; with nothing stored
    # the same signature plans again.
    assert _plan(_brief("TRIM")) is not None
    assert _plan(_brief("TRIM"), None) is not None


def test_read_only_never_writes():
    assert _plan(_brief("TRIM"), readonly=True) is None


def test_an_offline_brief_never_writes():
    assert _plan(_brief("TRIM"), offline=True) is None
    stub = {"act_today": [], "review_list": [], "grow_today": {}}
    assert _plan(stub) is None


def test_a_brief_without_the_key_or_with_none_never_writes():
    assert _plan(_brief("TRIM", key=False)) is None
    assert _plan({"exit_sighting_inputs": None}) is None
    assert _plan(None) is None
    assert _plan("not a brief") is None


def test_a_closed_day_brief_gives_no_plan():
    assert _plan(_brief("TRIM", built_at=_at(2026, 12, 12, 10, 30))) is None


def test_a_malformed_last_sigs_reads_as_nothing_stored():
    for junk in ("x", 5, [("a", "b")], None):
        assert _plan(_brief("TRIM"), junk) is not None


# ── db.save_exit_tier_sightings ─────────────────────────────────────────────

class _Res:
    data = []


class _Table:
    def __init__(self, client):
        self.c = client

    def upsert(self, records, **kwargs):
        self.c.calls.append((records, kwargs))
        if self.c.raises:
            raise RuntimeError("boom")
        return self

    def execute(self):
        return _Res()


class _Client:
    def __init__(self, raises=False):
        self.calls, self.raises = [], raises

    def table(self, name):
        assert name == "exit_tier_sightings"
        return _Table(self)


@pytest.fixture
def client(monkeypatch):
    c = _Client()
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "_client", lambda: c)
    return c


def _good_rows():
    return _rows_at(BUILT, det=[{"ticker": "AAA", "tier": "EXIT", "dd_from_peak_pct": 22.0}])


def test_save_upserts_with_the_unique_key_and_ignore_duplicates(client):
    assert db.save_exit_tier_sightings(_good_rows()) is True
    (records, kwargs), = client.calls
    assert kwargs == {"on_conflict": "source,ticker,seen_at", "ignore_duplicates": True}
    r, = records
    assert r["ticker"] == "AAA" and r["tier"] == "EXIT" and r["assessed"] is True
    assert r["seen_at"] == BUILT.isoformat()
    assert r["session_date"] == "2026-12-10" and r["price_session"] == "2026-12-10"
    assert r["source"] == "app" and r["phase"] == "open"
    assert r["price"] == 100.0 and r["dd_from_peak_pct"] == 22.0 and r["basis"] == "full"


def test_save_is_json_safe_non_finite_floats_become_none(client):
    row = {**_good_rows()[0], "price": float("nan"), "dd_from_peak_pct": float("inf")}
    assert db.save_exit_tier_sightings([row]) is True
    r, = client.calls[0][0]
    assert r["price"] is None and r["dd_from_peak_pct"] is None
    import json
    json.dumps(client.calls[0][0], allow_nan=False)


def test_save_read_only_no_db_and_empty_are_false_and_never_call_the_client(monkeypatch, client):
    monkeypatch.setattr(db, "is_readonly", lambda: True)
    assert db.save_exit_tier_sightings(_good_rows()) is False
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "has_db", lambda: False)
    assert db.save_exit_tier_sightings(_good_rows()) is False
    monkeypatch.setattr(db, "has_db", lambda: True)
    assert db.save_exit_tier_sightings([]) is False
    assert db.save_exit_tier_sightings(None) is False
    assert client.calls == []


def test_a_failed_save_returns_false_and_never_raises(monkeypatch):
    c = _Client(raises=True)
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "_client", lambda: c)
    assert db.save_exit_tier_sightings(_good_rows()) is False
    assert len(c.calls) == 1, "no second (insert / compat) attempt"


def test_save_drops_malformed_rows_and_is_false_when_none_are_left(client):
    bad = [{"ticker": "", "source": "app"}, "x", {"ticker": "AAA"}]
    assert db.save_exit_tier_sightings(bad) is False
    assert client.calls == []


def test_the_writer_has_no_plain_insert_path():
    tree = ast.parse((_ROOT / "stock_analyzer" / "db.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "save_exit_tier_sightings")
    attrs = {c.func.attr for c in ast.walk(fn)
             if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)}
    assert "insert" not in attrs and "upsert" in attrs


def test_the_table_is_in_the_system_health_inventory():
    from stock_analyzer import system_health as sh
    st = [s for s in sh._INVENTORY if s.table == "exit_tier_sightings"]
    assert len(st) == 1 and st[0].unconditional is False


# ── the Brief: the additive result key ──────────────────────────────────────

def _build(port_df, held, now_et=BUILT, **kw):
    return build_daily_briefing(
        port_df=port_df, alert_list=[], risk_recs=[], news_items=[], macro_events=[],
        held_data=held, scanner_results=None, portfolio_value=10_000.0,
        today=date(2026, 12, 10), now_et=now_et, **kw)


def _brief_port():
    return make_port_df([{"ticker": "AAA", "price": 100.0}, {"ticker": "BBB", "price": 100.0}])


def _held_both():
    return {"AAA": {"df": _frame(), "atr": 2.0, "position_age_days": 200},
            "BBB": {"df": _frame(), "atr": 2.0, "position_age_days": 200,
                    "stale_as_of": "2026-12-09"}}


def test_the_brief_carries_exit_sighting_inputs_with_its_own_build_clock():
    res = _build(_brief_port(), _held_both(), fragility={"severity": "calm"})
    inp = res["exit_sighting_inputs"]
    assert inp["built_at"] == BUILT
    n = _by(inp)
    assert set(n) == {"AAA", "BBB"}
    assert n["AAA"]["assessed"] is True and n["AAA"]["tier"] is None
    assert n["BBB"]["price_cached"] is True
    assert all(x["basis"] == res["deterioration_basis"] for x in n.values())


def test_the_brief_marks_a_split_flagged_name_unassessed():
    res = _build(_brief_port(), _held_both(), split_flagged={"aaa"})
    n = _by(res["exit_sighting_inputs"])
    assert n["AAA"]["assessed"] is False and n["BBB"]["assessed"] is True


def test_the_brief_marks_a_risk_off_name():
    # a calm book can't arm the de-risk check, so the check ran (risk_off_unchecked None)
    card = {"kind": "risk_off_derisk", "ticker": "AAA", "action": "TRIM — Risk-Off",
            "directive": "d", "why": "w", "trigger": "t", "weight": 10.0, "pnl_pct": 1.0,
            "trim_shares": 2}
    with patch("stock_analyzer.daily_briefing.exit_advisor.assess_risk_off_derisk",
               return_value=[card]):
        res = _build(_brief_port(), _held_both(), fragility={"severity": "calm"})
    assert res["risk_off_unchecked"] is None
    n = _by(res["exit_sighting_inputs"])
    assert n["AAA"]["risk_off"] is True and n["BBB"]["risk_off"] is False


def test_the_brief_without_an_aware_clock_carries_none():
    assert _build(_brief_port(), _held_both(), now_et=None)["exit_sighting_inputs"] is None
    naive = datetime(2026, 12, 10, 10, 30)
    assert _build(_brief_port(), _held_both(), now_et=naive)["exit_sighting_inputs"] is None


def test_the_brief_with_a_firing_name_carries_its_tier_and_depth():
    closes = [200.0] * 57 + [150.0, 120.0, 100.0]
    held = {"AAA": {"df": pd.DataFrame({"Close": closes, _MA: [180.0] * 60}), "atr": 2.0,
                    "position_age_days": 200},
            "BBB": {"df": _frame(), "atr": 2.0, "position_age_days": 200}}
    res = _build(_brief_port(), held)
    a = _by(res["exit_sighting_inputs"])["AAA"]
    assert a["tier"] in ("WATCH", "TRIM", "EXIT") and a["dd_from_peak_pct"] is not None


# ── the engine / cron end ───────────────────────────────────────────────────

_CALM_BOOK = {"severity": "calm"}      # a calm book can't arm the de-risk check: it "ran"

def _engine_ctx(held=None, fragility=_CALM_BOOK):
    from tests import test_protective_coverage_wiring as t
    ctx = t._ctx(fragility=fragility)
    ctx["port_df"] = pd.DataFrame([t._row("AAA", 4.0), t._row("BBB", 5.0)])   # no breach
    ctx["held_data"] = held or {"AAA": {"df": _frame(), "stale_as_of": None, "financials": {}},
                                "BBB": {"df": _frame(), "stale_as_of": None, "financials": {}}}
    return ctx


def _engine(ctx, det=None, risk_off=None, det_exc=None, ro_exc=None, now_et=BUILT):
    det_kw = {"side_effect": det_exc} if det_exc else {"return_value": det or []}
    ro_kw = {"side_effect": ro_exc} if ro_exc else {"return_value": risk_off or []}
    with patch.object(hae, "_build_context", return_value=ctx), \
         patch.object(hae, "deterioration_signals", **det_kw), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", **ro_kw):
        return hae.compute_protective_alerts(date(2026, 12, 10), now_et=now_et)


def test_the_engine_payload_carries_the_inputs_with_the_run_clock():
    r = _engine(_engine_ctx(), det=[{"tier": "WATCH", "ticker": "AAA", "dd_from_peak_pct": 6.0}])
    inp = r["exit_sighting_inputs"]
    assert inp["built_at"] == BUILT
    n = _by(inp)
    assert n["AAA"]["tier"] == "WATCH" and n["BBB"]["tier"] is None
    assert n["AAA"]["basis"] == r["deterioration_basis"]


def test_the_engine_marks_risk_off_alert_tickers():
    card = {"ticker": "BBB", "action": "TRIM — Risk-Off", "directive": "d", "why": "w",
            "trigger": "t", "weight": 10, "pnl_pct": 1}
    r = _engine(_engine_ctx(), risk_off=[card])
    n = _by(r["exit_sighting_inputs"])
    assert n["BBB"]["risk_off"] is True and n["AAA"]["risk_off"] is False


def test_the_engine_marks_split_flagged_names_unassessed():
    ctx = _engine_ctx()
    ctx["split_flagged"] = {"AAA"}
    n = _by(_engine(ctx)["exit_sighting_inputs"])
    assert n["AAA"]["assessed"] is False and n["BBB"]["assessed"] is True


def test_a_deterioration_error_gives_a_none_key_and_so_no_rows_never_all_null_tiers():
    r = _engine(_engine_ctx(), det_exc=RuntimeError("det boom"))
    assert r["deterioration_error"] == "det boom"
    assert "exit_sighting_inputs" in r and r["exit_sighting_inputs"] is None
    assert esc.sighting_rows(r["exit_sighting_inputs"], source="cron_premarket") == []


def test_the_engine_run_clock_defaults_to_the_engines_own_et_now():
    r = _engine(_engine_ctx(), now_et=None)
    built = r["exit_sighting_inputs"]["built_at"]
    assert built.tzinfo is not None and built.utcoffset().total_seconds() in (-5 * 3600, -4 * 3600)


@pytest.fixture
def cr_mod():
    import cron_runner as cr
    return cr


def _cron_payload(**kw):
    return {"exit_sighting_inputs": _inputs(det=[{"ticker": "AAA", "tier": "TRIM",
                                                  "dd_from_peak_pct": 8.0}]), **kw}


def test_cron_capture_saves_the_rows_with_the_given_source(monkeypatch, cr_mod, capsys):
    saved = []
    monkeypatch.setattr(cr_mod.db, "save_exit_tier_sightings",
                        lambda rows: saved.append([dict(r) for r in rows]) or True)
    cr_mod._capture_exit_sightings(_cron_payload(), "cron_premarket")
    assert [r["source"] for r in saved[0]] == ["cron_premarket"]
    assert "exit_tier_sightings" in capsys.readouterr().out


@pytest.mark.parametrize("payload", [
    None, {}, {"exit_sighting_inputs": None},
    {"exit_sighting_inputs": None, "deterioration_error": "boom"},
])
def test_cron_capture_skips_without_inputs_and_logs_why(monkeypatch, cr_mod, capsys, payload):
    monkeypatch.setattr(cr_mod.db, "save_exit_tier_sightings",
                        lambda rows: pytest.fail("must not save"))
    cr_mod._capture_exit_sightings(payload, "cron_scan")
    assert "skipped" in capsys.readouterr().out


def test_cron_capture_skips_on_a_closed_day(monkeypatch, cr_mod, capsys):
    monkeypatch.setattr(cr_mod.db, "save_exit_tier_sightings",
                        lambda rows: pytest.fail("must not save"))
    payload = {"exit_sighting_inputs": _inputs(built_at=_at(2026, 12, 12, 8, 0))}
    cr_mod._capture_exit_sightings(payload, "cron_premarket")
    assert "skipped" in capsys.readouterr().out


def test_cron_capture_never_raises_on_a_false_or_raising_save(monkeypatch, cr_mod, capsys):
    monkeypatch.setattr(cr_mod.db, "save_exit_tier_sightings", lambda rows: False)
    cr_mod._capture_exit_sightings(_cron_payload(), "cron_premarket")
    assert "not a lane failure" in capsys.readouterr().out

    def _boom(rows):
        raise RuntimeError("db exploded")
    monkeypatch.setattr(cr_mod.db, "save_exit_tier_sightings", _boom)
    cr_mod._capture_exit_sightings(_cron_payload(), "cron_scan")      # must not raise


def test_a_failed_or_raising_sightings_save_does_not_change_the_premarket_lane(monkeypatch):
    from tests import test_protective_coverage_wiring as t
    outcomes = []
    for save in (lambda rows: True, lambda rows: False, _raise):
        monkeypatch.setattr(t.cr.db, "save_exit_tier_sightings", save)
        monkeypatch.setattr(t.cr.db, "save_exit_signals_batch", lambda rows: True)
        rc, sent, saved, renders, notified = t._run_pm(
            monkeypatch, t._payload(**_cron_payload()))
        outcomes.append((rc, len(sent), len(notified)))
    assert outcomes[0] == outcomes[1] == outcomes[2]
    assert outcomes[0][0] == 0


def _raise(rows):
    raise RuntimeError("db exploded")


def test_the_premarket_lane_saves_sightings_as_cron_premarket(monkeypatch):
    from tests import test_protective_coverage_wiring as t
    got = []
    monkeypatch.setattr(t.cr.db, "save_exit_tier_sightings",
                        lambda rows: got.append([dict(r) for r in rows]) or True)
    monkeypatch.setattr(t.cr.db, "save_exit_signals_batch", lambda rows: True)
    t._run_pm(monkeypatch, t._payload(**_cron_payload()))
    assert got and {r["source"] for r in got[0]} == {"cron_premarket"}


def test_the_premarket_lane_without_the_key_skips_quietly(monkeypatch):
    from tests import test_protective_coverage_wiring as t
    monkeypatch.setattr(t.cr.db, "save_exit_tier_sightings",
                        lambda rows: pytest.fail("must not save"))
    monkeypatch.setattr(t.cr.db, "save_exit_signals_batch", lambda rows: True)
    rc, *_ = t._run_pm(monkeypatch, t._payload())
    assert rc == 0


def test_the_scan_lane_wiring_saves_the_box_payload_as_cron_scan():
    src = (_ROOT / "cron_runner.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    calls = [c for c in ast.walk(tree) if isinstance(c, ast.Call)
             and isinstance(c.func, ast.Name) and c.func.id == "_capture_exit_sightings"]
    by_src = {ast.unparse(c.args[1]): ast.unparse(c.args[0]) for c in calls}
    assert by_src == {"'cron_premarket'": "payload", "'cron_scan'": "_box_payload"}
    # the scan call sits right after the protective re-check, guarded on a payload
    i = src.index("_box_payload = compute_protective_alerts(")
    j = src.index("_capture_exit_sightings(_box_payload", i)
    assert j - i < 700
    assert "if _box_payload is not None" in src[i:j]


def test_the_sightings_capture_never_touches_the_lane_failures_list():
    src = (_ROOT / "cron_runner.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "_capture_exit_sightings")
    names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
    attrs = {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)}
    assert not ({"failures", "_notify_failure", "_LAST_LANE_FAILURE_DETAIL"} & names)
    assert not any("heartbeat" in a.lower() or "failure" in a.lower() for a in attrs | names)
    assert not [n for n in ast.walk(fn) if isinstance(n, ast.Return)
                and n.value is not None and not (isinstance(n.value, ast.Constant)
                                                 and n.value.value is None)]


# ── the Brief and the app: both ends of the wiring ──────────────────────────

def test_wiring_the_brief_sets_the_key_and_the_app_reads_it_and_saves():
    brief_src = (_ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    assert '"exit_sighting_inputs"' in brief_src
    assert "sighting_inputs(" in brief_src
    # one build clock: the `now_et` the app passes, never a clock read in the Brief
    tree = ast.parse(brief_src)
    calls = [c for c in ast.walk(tree) if isinstance(c, ast.Call)
             and isinstance(c.func, ast.Attribute) and c.func.attr == "sighting_inputs"]
    assert len(calls) == 1
    kw = {k.arg: ast.unparse(k.value) for k in calls[0].keywords}
    assert kw["built_at"] == "now_et"
    assert kw["split_flagged"] == "_split_flagged"
    # the same local the result's own "deterioration_basis" key carries
    assert kw["basis"] == "_det_basis"
    assert '"deterioration_basis": _det_basis' in brief_src

    app_src = (_ROOT / "app.py").read_text(encoding="utf-8")
    assert "_exit_signal_capture.app_save_plan(" in app_src
    assert "db.save_exit_tier_sightings(" in app_src
    assert '"_exit_sighting_last_sig"' in app_src
    # the throttle is stored only after a True save
    i = app_src.index("db.save_exit_tier_sightings(")
    assert "_exit_sighting_last_sig" in app_src[i:i + 400]
    assert "if db.save_exit_tier_sightings(" in app_src
    # read-only and the offline stub are decided by the pure plan, fed from the app's flags
    seg = app_src[app_src.index("_exit_signal_capture.app_save_plan("):][:600]
    assert "readonly=db.is_readonly()" in seg.replace(" ", "")
    assert "is_offline_brief(" in seg


def test_the_app_sightings_block_sits_beside_the_exit_signals_capture():
    app_src = (_ROOT / "app.py").read_text(encoding="utf-8")
    a = app_src.index("db.save_exit_signals_batch(_exit_signals_to_save)")
    b = app_src.index("_exit_signal_capture.app_save_plan(")
    assert 0 < b - a < 1500


def test_the_throttle_key_is_not_a_coordination_cache():
    reg = (_ROOT / "stock_analyzer" / "coord_freshness.py").read_text(encoding="utf-8")
    assert "_exit_sighting_last_sig" not in reg


def test_synth_schema_ver_is_bumped_for_the_new_brief_key():
    app_src = (_ROOT / "app.py").read_text(encoding="utf-8")
    m = re.search(r"_SYNTH_SCHEMA_VER = (\d+)\s+# bumped: ([^;]*)", app_src)
    # R7 C1 bumped 62 -> 63, B1 C2 63 -> 64, B1 C3a 64 -> 65, B2 C1 65 -> 66, B2 C2 66 -> 67, #25 67 -> 68 and ReportDayAhead 68 -> 69 and batch 1d 69 -> 70 and ClusterWeightUncapped C2a 70 -> 71 and ClusterWeightUncapped C4b 71 -> 72 and RiskOffRepeatsAfterLog C1 72 -> 73 and RiskOffCompoundsAcrossSessions C2 73 -> 74 and A4 C2 74 -> 75 and FixedPctTrimRepeatsAfterLog C1 75 -> 76 and A4 C3b-1 76 -> 77;
    # the R6 C2 reason stays in the line's history under "was 62:"
    assert m and int(m.group(1)) == 93   # 92 -> 93 by D1 C6 (D2); 91 -> 92 by WatchlistHeldSetIgnoresBroker A1; 90 -> 91 by B-W1; 89 -> 90 by DisputeGraceRepeats (S2b day 2); 88 -> 89 by CondClauseNotRebased (B-F); 87 -> 88 by XcheckStraddleStop (S2b); 86 -> 87 by FallingNameEnterNow D1 C3+C4; 85 -> 86 by WithheldCompositeSellUnchecked (S1); 84 -> 85 by MacroTrimRepeatsAfterLog (S3); 83 -> 84 by BreachBuildMarginSplit (S2a); 82 -> 83 by WatchlistFitBlockHedge + GroupCapUnnamedBehindHold C3
    line = app_src[m.start():app_src.index("\n", m.start())]
    assert "#25" in line and "A4 C3b-1" in line and "FixedPctTrimRepeatsAfterLog C1" in line and "A4 C2" in line and "RiskOffCompoundsAcrossSessions C2" in line and "RiskOffRepeatsAfterLog C1" in line and "ClusterWeightUncapped C4b" in line and "ClusterWeightUncapped C2a" in line and "batch 1d" in line and "B2 C2" in line and "B2 C1" in line and "B1 C3a" in line
    assert "B1 C2" in line and "R7 C1" in line
    assert "was 62: the Brief result carries exit_sighting_inputs" in line and "R6 C2" in line
    assert "was 61:" in line


def test_the_ddl_file_carries_what_the_writer_relies_on():
    # Reads only suite inputs (docs/sql/ and stock_analyzer/), never the plan doc:
    # a test reading a non-suite-input doc makes the pre-push skip unsound
    # (test_git_hook_adapter.test_every_non_tested_repo_file_a_test_reads_is_a_suite_input).
    sql = (_ROOT / "docs" / "sql" / "exit-tier-sightings.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS public.exit_tier_sightings" in sql
    # The writer's upsert key is the table's unique constraint.
    assert "UNIQUE (source, ticker, seen_at)" in sql
    db_src = (_ROOT / "stock_analyzer" / "db.py").read_text(encoding="utf-8")
    assert 'on_conflict="source,ticker,seen_at"' in db_src
    # Every source the capture writes is allowed by the CHECK.
    assert "source IN ('app','cron_premarket','cron_scan')" in sql
    # A1b: risk_off is three-valued (NULL = couldn't check), so NOT NULL / DEFAULT go.
    assert "ALTER COLUMN risk_off DROP NOT NULL" in sql
    assert "ALTER COLUMN risk_off DROP DEFAULT" in sql
    # RLS stays on with the service-role policy (Hard Rule 2).
    assert "ENABLE ROW LEVEL SECURITY" in sql
    assert "FOR ALL TO service_role" in sql


# ── B: risk_off can say "couldn't check" (None) ─────────────────────────────

def test_an_unchecked_de_risk_check_records_none_for_every_name_not_false():
    inp = _inputs(port=_port([("AAA", 100.0), ("BBB", 50.0)]),
                  held={"AAA": {"df": _frame()}, "BBB": {"df": _frame()}},
                  risk_off_tickers={"AAA"}, risk_off_checked=False)
    assert [n["risk_off"] for n in inp["names"]] == [None, None]
    rows = esc.sighting_rows(inp, source="app")
    assert [r["risk_off"] for r in rows] == [None, None]
    assert esc.sighting_signature(rows) == (("AAA", None, None, True), ("BBB", None, None, True))


def test_a_checked_run_records_true_when_named_and_false_when_not():
    inp = _inputs(port=_port([("AAA", 100.0), ("BBB", 50.0)]),
                  held={"AAA": {"df": _frame()}, "BBB": {"df": _frame()}},
                  risk_off_tickers={"AAA"}, risk_off_checked=True)
    assert _by(inp)["AAA"]["risk_off"] is True and _by(inp)["BBB"]["risk_off"] is False
    rows = esc.sighting_rows(inp, source="app")
    assert [r["risk_off"] for r in rows] == [True, False]


def test_risk_off_checked_is_a_required_keyword():
    with pytest.raises(TypeError):
        esc.sighting_inputs(_port([("AAA", 100.0)]), {}, [], split_flagged=set(),
                            risk_off_tickers=set(), basis="full", built_at=BUILT)


def test_the_signature_tells_none_from_false_and_flipping_between_them_writes():
    a = esc.sighting_rows(_inputs(risk_off_checked=False), source="app")
    b = esc.sighting_rows(_inputs(risk_off_checked=True), source="app")
    assert esc.sighting_signature(a) != esc.sighting_signature(b)
    brief_a = {"exit_sighting_inputs": _inputs(risk_off_checked=False)}
    plan = _plan(brief_a)
    assert plan is not None
    brief_b = {"exit_sighting_inputs": _inputs(risk_off_checked=True,
                                              built_at=_at(2026, 12, 10, 10, 40))}
    assert _plan(brief_b, plan["last_sigs"]) is not None


def test_the_db_save_passes_a_none_risk_off_through_unchanged(client):
    rows = esc.sighting_rows(_inputs(risk_off_checked=False), source="app")
    assert db.save_exit_tier_sightings(rows) is True
    r, = client.calls[0][0]
    assert "risk_off" in r and r["risk_off"] is None
    rows = esc.sighting_rows(_inputs(risk_off_checked=True), source="app")
    assert db.save_exit_tier_sightings(rows) is True
    assert client.calls[1][0][0]["risk_off"] is False
    rows = esc.sighting_rows(_inputs(risk_off_tickers={"AAA"}), source="app")
    assert db.save_exit_tier_sightings(rows) is True
    assert client.calls[2][0][0]["risk_off"] is True


def test_the_brief_with_an_unchecked_de_risk_check_records_none():
    # no fragility read: the de-risk check could not have run (risk_off_unchecked is a dict)
    res = _build(_brief_port(), _held_both())
    assert isinstance(res["risk_off_unchecked"], dict)
    n = _by(res["exit_sighting_inputs"])
    assert n["AAA"]["risk_off"] is None and n["BBB"]["risk_off"] is None


def test_the_brief_with_a_checked_nothing_armed_check_records_false():
    res = _build(_brief_port(), _held_both(), fragility={"severity": "calm"})
    assert res["risk_off_unchecked"] is None
    n = _by(res["exit_sighting_inputs"])
    assert n["AAA"]["risk_off"] is False and n["BBB"]["risk_off"] is False


def test_the_brief_wires_risk_off_checked_off_its_own_unchecked_result():
    brief_src = (_ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    tree = ast.parse(brief_src)
    call, = [c for c in ast.walk(tree) if isinstance(c, ast.Call)
             and isinstance(c.func, ast.Attribute) and c.func.attr == "sighting_inputs"]
    kw = {k.arg: ast.unparse(k.value) for k in call.keywords}
    # checked = the disclosure is None AND the unranked set could be read (armed + coverage ok)
    assert kw["risk_off_checked"] == "_ro_unchecked is None and _ro_unranked_names is not None"


def test_the_engine_with_an_unchecked_de_risk_check_records_none():
    r = _engine(_engine_ctx(fragility=None))               # beta unmeasured, regime unread
    assert isinstance(r["risk_off_unchecked"], dict)
    n = _by(r["exit_sighting_inputs"])
    assert n["AAA"]["risk_off"] is None and n["BBB"]["risk_off"] is None


def test_the_engine_with_a_risk_off_error_records_none():
    r = _engine(_engine_ctx(), ro_exc=RuntimeError("ro boom"))
    assert r["risk_off_error"] == "ro boom"
    n = _by(r["exit_sighting_inputs"])
    assert n["AAA"]["risk_off"] is None and n["BBB"]["risk_off"] is None


def test_the_engine_checked_and_named_is_true_checked_and_not_named_is_false():
    card = {"ticker": "BBB", "action": "TRIM — Risk-Off", "directive": "d", "why": "w",
            "trigger": "t", "weight": 10, "pnl_pct": 1}
    r = _engine(_engine_ctx(), risk_off=[card])
    assert r["risk_off_unchecked"] is None and r["risk_off_error"] is None
    n = _by(r["exit_sighting_inputs"])
    assert n["BBB"]["risk_off"] is True and n["AAA"]["risk_off"] is False
    r = _engine(_engine_ctx())                               # nothing armed
    n = _by(r["exit_sighting_inputs"])
    assert n["AAA"]["risk_off"] is False and n["BBB"]["risk_off"] is False


def test_the_ddl_file_carries_the_a1b_alter_after_the_verbatim_block():
    sql = (_ROOT / "docs" / "sql" / "exit-tier-sightings.sql").read_text(encoding="utf-8")
    assert "A1b" in sql and "2026-12-11" in sql
    alter = ("ALTER TABLE public.exit_tier_sightings ALTER COLUMN risk_off DROP NOT NULL, "
             "ALTER COLUMN risk_off DROP DEFAULT;")
    assert alter in sql
    assert sql.index("CREATE POLICY") < sql.index("A1b") < sql.index(alter)


# ── A: the scan lane captures on EVERY run, not only email days ─────────────

def _scan_prot(tier="TRIM"):
    return {"alerts": [], "errors": [], "coverage": {"state": "full"},
            "exit_sighting_inputs": _inputs(det=[{"ticker": "AAA", "tier": tier,
                                                  "dd_from_peak_pct": 8.0}])}


def test_a_non_send_scan_run_still_captures_the_sightings(monkeypatch):
    from tests import test_one_morning_email_cron as m
    saved = []
    monkeypatch.setattr(db, "save_exit_tier_sightings",
                        lambda rows: saved.append([dict(r) for r in rows]) or True)
    r = m.Run(monkeypatch, [], [], protective=_scan_prot())
    assert r.sent == [] and r.rc == 0
    assert len(r.protective_calls) == 1
    assert len(saved) == 1 and {x["source"] for x in saved[0]} == {"cron_scan"}


def test_a_send_day_computes_the_recheck_once_and_the_box_gets_that_payload(monkeypatch):
    from tests import test_one_morning_email_cron as m
    saved, box_payloads = [], []
    monkeypatch.setattr(db, "save_exit_tier_sightings",
                        lambda rows: saved.append([dict(r) for r in rows]) or True)
    prot = _scan_prot()
    prot["alerts"] = [{"kind": "stop_breach", "ticker": "KO", "gap_pct": -1.0, "pnl_pct": -6.2}]
    real = m.cr._protective_resend.exit_box_items

    def _spy(payload, *a, **k):
        box_payloads.append(payload)
        return real(payload, *a, **k)
    monkeypatch.setattr(m.cr._protective_resend, "exit_box_items", _spy)
    r = m.Run(monkeypatch, [], [m._entry("HUBB")], protective=prot)
    assert len(r.protective_calls) == 1                        # once, not twice
    assert box_payloads == [prot] and box_payloads[0] is prot  # the box got the same payload
    assert len(saved) == 1 and {x["source"] for x in saved[0]} == {"cron_scan"}
    assert "HANDLE EXITS BEFORE ENTERING NEW POSITIONS" in r.html and "KO" in r.html
    assert r.rc == 0


def test_the_scan_sightings_save_failing_or_raising_never_moves_the_lane(monkeypatch):
    from tests import test_one_morning_email_cron as m
    for save in (lambda rows: False, _raise):
        monkeypatch.setattr(db, "save_exit_tier_sightings", save)
        r = m.Run(monkeypatch, [], [], protective=_scan_prot())
        assert r.rc == 0 and r.notified == []


def test_the_scan_lane_has_one_recheck_call_placed_before_the_send_decision():
    src = (_ROOT / "cron_runner.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "_run_scan")
    calls = [c for c in ast.walk(fn) if isinstance(c, ast.Call)
             and isinstance(c.func, ast.Name) and c.func.id == "compute_protective_alerts"]
    assert len(calls) == 1
    send_if = next(n for n in ast.walk(fn) if isinstance(n, ast.If)
                   and ast.unparse(n.test) == "not _will_send")
    assert calls[0].lineno < send_if.lineno


# ── C: the permanent evidence tables are never deleted from ─────────────────

def test_the_data_maintenance_delete_guard_refuses_exit_tier_sightings():
    from stock_analyzer import data_maintenance as dm
    assert "exit_tier_sightings" in dm._PROTECTED_TABLES
    with pytest.raises(ValueError):
        dm.assert_not_protected("exit_tier_sightings")
    with pytest.raises(ValueError):
        dm.would_delete_from("exit_tier_sightings")


# ── review follow-ups: the key can't take the Brief down; young names are not "not named" ──

def test_a_raising_sighting_inputs_still_builds_the_brief_with_a_none_key(monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError("sightings boom")
    monkeypatch.setattr("stock_analyzer.daily_briefing.exit_signal_capture.sighting_inputs",
                        _boom)
    res = _build(_brief_port(), _held_both())
    assert "exit_sighting_inputs" in res and res["exit_sighting_inputs"] is None
    assert "act_today" in res and "grow_today" in res        # the Brief itself is intact


def test_the_brief_computes_the_inputs_into_a_local_inside_a_try():
    src = (_ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "build_daily_briefing")
    tries = [t for t in ast.walk(fn) if isinstance(t, ast.Try)
             and any(isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                     and c.func.attr == "sighting_inputs" for c in ast.walk(t))]
    assert len(tries) == 1 and tries[0].handlers[0].type is not None
    assert '"exit_sighting_inputs": _exit_sighting_inputs' in src


def _young_inputs(**kw):
    port = _port([("AAA", 100.0), ("YNG", 50.0)])
    held = {"AAA": {"df": _frame()}, "YNG": {"df": _frame()}}
    args = dict(split_flagged=set(), risk_off_tickers=set(), risk_off_checked=True,
                basis="full", built_at=BUILT)
    args.update(kw)
    return esc.sighting_inputs(port, held, [], **args)


def test_an_unranked_name_reads_none_while_a_ranked_unnamed_name_reads_false():
    n = _by(_young_inputs(risk_off_unranked={"YNG"}))
    assert n["YNG"]["risk_off"] is None and n["AAA"]["risk_off"] is False


def test_a_named_name_is_true_and_an_unranked_name_is_none():
    n = _by(_young_inputs(risk_off_tickers={"AAA"}, risk_off_unranked={"YNG"}))
    assert n["AAA"]["risk_off"] is True and n["YNG"]["risk_off"] is None


def test_unranked_is_optional_empty_and_normalised():
    assert _by(_young_inputs())["YNG"]["risk_off"] is False                   # default empty
    assert _by(_young_inputs(risk_off_unranked=[]))["YNG"]["risk_off"] is False
    assert _by(_young_inputs(risk_off_unranked=[" yng "]))["YNG"]["risk_off"] is None
    assert _by(_young_inputs(risk_off_unranked=None))["YNG"]["risk_off"] is False


def test_unchecked_still_gives_none_for_all_whatever_the_unranked_set():
    n = _by(_young_inputs(risk_off_checked=False, risk_off_unranked={"YNG"}))
    assert n["AAA"]["risk_off"] is None and n["YNG"]["risk_off"] is None


def test_unranked_tickers_is_the_set_behind_the_not_ranked_caption():
    from stock_analyzer import young_coverage as yc
    assess = {"det_unassessed": [], "beta_unmeasured": [{"ticker": "YNG", "returns": 10},
                                                        {"ticker": "NEW", "returns": None}]}
    assert esc.unranked_tickers(assess, True) == {"YNG", "NEW"}
    assert yc.risk_off_unranked_text(assess, True) is not None
    # not armed: nobody is unranked (the caption is None too)
    assert esc.unranked_tickers(assess, False) == frozenset()
    assert yc.risk_off_unranked_text(assess, False) is None
    # armed, nobody unmeasured
    none_assess = {"det_unassessed": [], "beta_unmeasured": []}
    assert esc.unranked_tickers(none_assess, True) == frozenset()
    assert yc.risk_off_unranked_text(none_assess, True) is None
    # armed but the coverage read failed: unknown, never "nobody"
    assert esc.unranked_tickers(None, True) is None


_ARMED_VIX = 100.0     # a tripped VIX leg arms the regime with no trend history


def _young_held(beta_young=None):
    return {"AAA": {"df": _frame(), "atr": 2.0, "position_age_days": 200,
                    "risk_metrics": {"beta": 1.2}},
            "BBB": {"df": _frame(), "atr": 2.0, "position_age_days": 200,
                    "risk_metrics": {"beta": 1.1}},
            "YNG": {"df": _frame(), "atr": 2.0, "position_age_days": 5,
                    "risk_metrics": {"beta": beta_young}}}


def _young_port():
    return make_port_df([{"ticker": "AAA", "price": 100.0}, {"ticker": "BBB", "price": 100.0},
                         {"ticker": "YNG", "price": 100.0}])


def test_the_brief_on_an_armed_day_reads_none_for_a_beta_unmeasured_name():
    with patch("stock_analyzer.daily_briefing.exit_advisor.assess_risk_off_derisk",
               return_value=[]):
        res = _build(_young_port(), _young_held(), fragility={"severity": "caution"},
                     vix_level=_ARMED_VIX)
    assert res["risk_off_unchecked"] is None and res["risk_off_unranked"] is not None
    n = _by(res["exit_sighting_inputs"])
    assert n["YNG"]["risk_off"] is None
    assert n["AAA"]["risk_off"] is False and n["BBB"]["risk_off"] is False


def test_the_brief_on_a_calm_day_reads_false_for_everyone_including_the_young_name():
    with patch("stock_analyzer.daily_briefing.exit_advisor.assess_risk_off_derisk",
               return_value=[]):
        res = _build(_young_port(), _young_held(), fragility={"severity": "calm"})
    assert res["risk_off_unchecked"] is None and res["risk_off_unranked"] is None
    assert {x["risk_off"] for x in res["exit_sighting_inputs"]["names"]} == {False}


def test_the_brief_on_an_unchecked_day_still_reads_none_for_everyone():
    res = _build(_young_port(), _young_held())               # no fragility read at all
    assert isinstance(res["risk_off_unchecked"], dict)
    assert {x["risk_off"] for x in res["exit_sighting_inputs"]["names"]} == {None}


def test_the_brief_passes_the_unranked_set_into_the_sightings():
    src = (_ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    call, = [c for c in ast.walk(tree) if isinstance(c, ast.Call)
             and isinstance(c.func, ast.Attribute) and c.func.attr == "sighting_inputs"]
    kw = {k.arg for k in call.keywords}
    assert "risk_off_unranked" in kw and "risk_off_checked" in kw


def test_the_engine_on_an_armed_day_reads_none_for_a_beta_unmeasured_name():
    ctx = _engine_ctx(fragility={"severity": "caution"})
    ctx["vix"] = _ARMED_VIX
    ctx["port_df"] = pd.DataFrame(
        [__import__("tests.test_protective_coverage_wiring", fromlist=["_row"])._row(t, 5.0)
         for t in ("AAA", "BBB", "YNG")])
    ctx["held_data"] = {t: {**v, "stale_as_of": None, "financials": {}}
                        for t, v in _young_held().items()}
    r = _engine(ctx)
    assert r["risk_off_unchecked"] is None and r["young_coverage_armed"] is True
    n = _by(r["exit_sighting_inputs"])
    assert n["YNG"]["risk_off"] is None
    assert n["AAA"]["risk_off"] is False and n["BBB"]["risk_off"] is False


def test_the_engine_on_a_calm_day_reads_false_for_everyone():
    ctx = _engine_ctx(fragility={"severity": "calm"})
    ctx["port_df"] = pd.DataFrame(
        [__import__("tests.test_protective_coverage_wiring", fromlist=["_row"])._row(t, 5.0)
         for t in ("AAA", "BBB", "YNG")])
    ctx["held_data"] = {t: {**v, "stale_as_of": None, "financials": {}}
                        for t, v in _young_held().items()}
    r = _engine(ctx)
    assert {x["risk_off"] for x in r["exit_sighting_inputs"]["names"]} == {False}


def test_the_engine_passes_the_unranked_set_from_its_own_young_coverage():
    src = (_ROOT / "stock_analyzer" / "headless_alert_engine.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    call, = [c for c in ast.walk(tree) if isinstance(c, ast.Call)
             and isinstance(c.func, ast.Attribute) and c.func.attr == "sighting_inputs"]
    kw = {k.arg for k in call.keywords}
    assert "risk_off_unranked" in kw and "risk_off_checked" in kw


def test_the_engine_reads_null_for_everyone_when_its_young_coverage_read_raises():
    # Reviewer round 2: the engine's fallback `young, young_armed = None, False` must not
    # read as "not armed, nobody unranked" (a false "not named"). The capture records
    # NULL for every name; the email footer keeps reading young_armed False.
    with patch.object(hae.young_coverage, "assess", side_effect=RuntimeError("boom")):
        r = _engine(_engine_ctx(fragility={"severity": "calm"}))
    assert r["young_coverage"] is None and r["young_coverage_armed"] is False
    assert {x["risk_off"] for x in r["exit_sighting_inputs"]["names"]} == {None}


def test_the_engine_calm_day_control_still_reads_false_without_the_raise():
    r = _engine(_engine_ctx(fragility={"severity": "calm"}))
    assert {x["risk_off"] for x in r["exit_sighting_inputs"]["names"]} == {False}

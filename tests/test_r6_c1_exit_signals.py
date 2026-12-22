"""R6 C1 -- exit_signals honesty (ExitSignalsDepthOnlyRs + ExitSignalsCachedPrice).

(1) A deterioration payload built where relative strength could not be measured (the
    benchmark is unreadable, or the NAME has too few closes) reports `rel_strength` as
    None, not the classifier's 0.0 stand-in; the tier is exactly what it was (the
    classifier still receives 0.0). The Brief's EXIT "why" line says "not measured"
    instead of printing "+0.0pp", and the items carry the None through.
(2) A name read from a saved price copy is recorded with signal_type and composite_score
    but the five price-derived columns None (`exit_signal_capture.scrub_for_saved_copy`);
    coverage unknown scrubs nothing; the save's coalesce keeps a live same-day value.
"""
import re
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import db
from stock_analyzer import exit_signal_capture
from stock_analyzer.constants import DETERIORATION_TREND_MA, REL_STRENGTH_LOOKBACK_DAYS
from stock_analyzer.daily_briefing import _act_today, _review_list
from stock_analyzer.exit_advisor import EXIT, assess_holding, classify_deterioration_tier
from tests.conftest import find_item, make_port_df

pytestmark = pytest.mark.fast

_MA = f"SMA_{DETERIORATION_TREND_MA}"
_TODAY = date(2026, 12, 10)


def _df(closes):
    close = pd.Series([float(c) for c in closes])
    return pd.DataFrame({"Close": close, _MA: 300.0})


def _name_frame(n_closes: int):
    """n closes ending in the MRVL-shaped drop (251.65 -> 218.34 -> 196.40) under a flat MA."""
    return _df([240.0] * (n_closes - 3) + [251.65, 218.34, 196.40])


def _spy(n_closes: int = 63, last=100.0):
    return _df([100.0] * (n_closes - 1) + [last])


_KW = dict(price=196.40, atr=2.0, avg_cost=196.99, shares=8, age_days=1)


def _expected_tier_with_zero_rs():
    """The tier the classifier gives these exact inputs with the 0.0 stand-in."""
    dd = (251.65 - 196.40) / 251.65 * 100.0
    return classify_deterioration_tier(
        dd_from_peak_pct=dd, atr_pct=2.0 / 196.40 * 100.0, trend_broken_now=True,
        below_ma_count=3, rel_strength=0.0, price=196.40, avg_cost=196.99,
        dollar_pnl=(196.40 - 196.99) * 8, age_days=1,
    )


# ── (1) assess_holding ──────────────────────────────────────────────────────

def test_spy_unreadable_rs_is_none_and_tier_is_unchanged():
    out = assess_holding("MRVL", _name_frame(63), None, **_KW)
    assert out is not None
    assert out["rel_strength"] is None
    assert out["tier"] == _expected_tier_with_zero_rs() == EXIT


def test_young_name_with_too_few_closes_rs_is_none_and_tier_is_unchanged():
    assert REL_STRENGTH_LOOKBACK_DAYS == 20     # the fixture below is "<= lookback closes"
    out = assess_holding("MRVL", _name_frame(REL_STRENGTH_LOOKBACK_DAYS), _spy(), **_KW)
    assert out is not None
    assert out["rel_strength"] is None
    assert out["tier"] == _expected_tier_with_zero_rs()


def test_spy_with_too_few_closes_rs_is_none():
    out = assess_holding("MRVL", _name_frame(63), _spy(REL_STRENGTH_LOOKBACK_DAYS), **_KW)
    assert out is not None
    assert out["rel_strength"] is None


def test_measured_rs_is_still_a_number():
    out = assess_holding("MRVL", _name_frame(63), _spy(), **_KW)
    assert out is not None
    # name 196.40 vs 240.0 twenty bars back = -18.17%; flat benchmark = 0%.
    assert out["rel_strength"] == pytest.approx(-18.2, abs=0.05)
    assert out["tier"] == EXIT


def test_a_genuine_zero_rs_is_not_confused_with_unknown():
    # The benchmark's 20-bar return equals the name's, so RS is a measured 0.0 (not
    # unknown); the same EXIT-depth fixture fires a tier, so a payload IS returned.
    spy = _spy(63, last=100.0 * 196.40 / 240.0)
    out = assess_holding("MRVL", _name_frame(63), spy, **_KW)
    assert out is not None
    assert out["tier"] == EXIT
    assert out["rel_strength"] == 0.0


# ── (1) the Brief: why text and items ───────────────────────────────────────

def _item(tier, rs):
    return {
        "tier": tier, "ticker": "ABC", "shares": 10,
        "dd_from_peak_pct": 22.0, "peak": 251.65, "trend_ma": 50,
        "below_ma_count": 3, "rel_strength": rs,
        "trim_floor": 10.0, "exit_floor": 20.0,
        "pnl_pct": -5.0, "weight_pct": 2.0, "price": 196.40,
    }


def test_exit_why_says_not_measured_when_rs_is_none():
    items = _act_today(make_port_df([{"ticker": "ZZZ"}]), [], [], [], [], _TODAY,
                       deterioration=[_item("EXIT", None)])
    item = find_item(items, "ABC")
    assert item is not None
    assert "rel-strength not measured" in item["why"]
    assert "+0.0pp" not in item["why"]
    assert item["rel_strength"] is None


def test_exit_why_prints_a_measured_value():
    items = _act_today(make_port_df([{"ticker": "ZZZ"}]), [], [], [], [], _TODAY,
                       deterioration=[_item("EXIT", -2.0)])
    item = find_item(items, "ABC")
    assert "rel-strength -2.0pp" in item["why"]
    assert "not measured" not in item["why"]
    assert item["rel_strength"] == -2.0


def test_exit_why_prints_a_genuine_zero():
    items = _act_today(make_port_df([{"ticker": "ZZZ"}]), [], [], [], [], _TODAY,
                       deterioration=[_item("EXIT", 0.0)])
    item = find_item(items, "ABC")
    assert "rel-strength +0.0pp" in item["why"]
    assert item["rel_strength"] == 0.0


def test_trim_item_carries_none_through():
    items = _act_today(make_port_df([{"ticker": "ZZZ"}]), [], [], [], [], _TODAY,
                       deterioration=[_item("TRIM", None)])
    item = find_item(items, "ABC")
    assert item is not None and item["rel_strength"] is None
    assert "+0.0pp" not in item["why"]


def test_watch_item_carries_none_through():
    items = _review_list(make_port_df([{"ticker": "ZZZ"}]), [], [], {}, _TODAY,
                         portfolio_value=100_000.0, deterioration=[_item("WATCH", None)])
    item = find_item(items, "ABC")
    assert item is not None
    assert item["rel_strength"] is None


# ── (2) scrub_for_saved_copy ────────────────────────────────────────────────

_ROW = {
    "ticker": "ABC", "signal_date": "2026-12-10", "signal_type": "EXIT",
    "composite_score": 41.0, "price_at_signal": 196.4, "dd_from_peak_pct": 22.0,
    "pnl_pct": -5.0, "below_ma_count": 3, "rel_strength": -18.2,
}
_PRICE_FIELDS = ("price_at_signal", "dd_from_peak_pct", "pnl_pct", "below_ma_count", "rel_strength")


def test_cached_row_keeps_type_and_score_and_nulls_the_five_price_fields():
    out = exit_signal_capture.scrub_for_saved_copy(_ROW, True)
    assert out["signal_type"] == "EXIT"
    assert out["composite_score"] == 41.0
    assert (out["ticker"], out["signal_date"]) == ("ABC", "2026-12-10")
    for f in _PRICE_FIELDS:
        assert out[f] is None
    assert set(out) == set(_ROW)
    assert _ROW["price_at_signal"] == 196.4            # input untouched


def test_non_cached_row_is_unchanged_and_a_copy():
    out = exit_signal_capture.scrub_for_saved_copy(_ROW, False)
    assert out == _ROW
    assert out is not _ROW


def test_extra_keys_are_kept():
    out = exit_signal_capture.scrub_for_saved_copy({**_ROW, "note": "x"}, True)
    assert out["note"] == "x"


# ── (2) the cron wiring: coverage None scrubs nothing ───────────────────────

def test_cron_scrubs_only_covered_names_and_coverage_none_scrubs_nothing(monkeypatch):
    # The cron-side harness (_run_pm / _pm_payload) lives with the other premarket
    # capture tests; reuse it rather than re-stubbing the whole lane.
    import cron_runner as cr
    from tests import test_protective_coverage_wiring as t
    saved = []
    monkeypatch.setattr(cr.db, "save_exit_signals_batch",
                        lambda rows: saved.append([dict(r) for r in rows]) or True)
    det = [{"tier": "EXIT", "ticker": "ABC", "composite_score": 30, "price": 10.0,
            "dd_from_peak_pct": 22.0, "pnl_pct": -5.0, "below_ma_count": 3, "rel_strength": -3.0},
           {"tier": "TRIM", "ticker": "DEF", "composite_score": 35, "price": 11.0,
            "dd_from_peak_pct": 12.0, "pnl_pct": -2.0, "below_ma_count": 2, "rel_strength": -1.0}]
    t._run_pm(monkeypatch, t._payload(coverage=t._coverage(cached=["ABC"]),
                                         all_deterioration_signals=det))
    by = {r["ticker"]: r for r in saved[-1]}
    assert by["ABC"]["signal_type"] == "EXIT" and by["ABC"]["composite_score"] == 30
    for f in _PRICE_FIELDS:
        assert by["ABC"][f] is None
    assert by["DEF"]["price_at_signal"] == 11.0 and by["DEF"]["rel_strength"] == -1.0

    t._run_pm(monkeypatch, t._payload(coverage=None, all_deterioration_signals=det))
    by = {r["ticker"]: r for r in saved[-1]}
    assert by["ABC"]["price_at_signal"] == 10.0 and by["ABC"]["rel_strength"] == -3.0


# ── DB level: the coalesce, with a mocked client ────────────────────────────

class _Res:
    def __init__(self, data):
        self.data = data


class _Sel:
    def __init__(self, store):
        self._store, self._f, self._range = store, {}, None

    def in_(self, col, values):
        self._f[col] = {str(v) for v in values}
        return self

    def order(self, *_a, **_k):
        return self

    def range(self, start, end):
        self._range = (start, end)
        return self

    def execute(self):
        rows = [dict(r) for r in self._store.values()
                if all(str(r.get(c)) in v for c, v in self._f.items())]
        if self._range is not None:      # B3 C1: the pre-read is paged
            rows = rows[self._range[0]:self._range[1] + 1]
        return _Res(rows)


class _Up:
    def __init__(self, store, recs):
        self._store, self._recs = store, recs

    def execute(self):
        for r in self._recs:       # wholesale replace, like a real upsert
            self._store[(r["ticker"], str(r["signal_date"]), r["signal_type"])] = dict(r)
        return _Res([])


class _Table:
    def __init__(self, store):
        self._store = store

    def select(self, cols):
        return _Sel(self._store)

    def upsert(self, recs, on_conflict=None):
        return _Up(self._store, recs)


class _Client:
    def __init__(self):
        self.store = {}

    def table(self, name):
        assert name == "exit_signals"
        return _Table(self.store)


@pytest.fixture
def client(monkeypatch):
    c = _Client()
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "_CLIENT", c)
    return c


_KEY = ("ABC", "2026-12-10", "EXIT")


def test_cron_full_basis_row_then_app_depth_only_row_keeps_the_cron_rs(client):
    cron_row = {**_ROW, "rel_strength": -18.2}
    app_row = {**_ROW, "rel_strength": None}      # the app's depth-only build: RS unknown
    assert db.save_exit_signals_batch([cron_row])
    assert db.save_exit_signals_batch([app_row])
    assert client.store[_KEY]["rel_strength"] == -18.2


def test_a_scrubbed_cached_row_does_not_blank_a_live_same_day_row(client):
    assert db.save_exit_signals_batch([_ROW])
    scrubbed = exit_signal_capture.scrub_for_saved_copy({**_ROW, "price_at_signal": 99.0}, True)
    assert db.save_exit_signals_batch([scrubbed])
    row = client.store[_KEY]
    assert row["price_at_signal"] == 196.4          # the live value, not the saved copy's 99.0
    assert row["composite_score"] == 41.0


def test_a_scrubbed_cached_row_alone_is_stored_with_null_price_fields(client):
    scrubbed = exit_signal_capture.scrub_for_saved_copy(_ROW, True)
    assert db.save_exit_signals_batch([scrubbed])
    row = client.store[_KEY]
    assert row["signal_type"] == "EXIT" and row["composite_score"] == 41.0
    for f in _PRICE_FIELDS:
        assert row[f] is None


def test_a_scrubbed_row_saved_first_is_filled_by_a_live_same_day_row(client):
    scrubbed = exit_signal_capture.scrub_for_saved_copy(_ROW, True)
    assert db.save_exit_signals_batch([scrubbed])
    assert db.save_exit_signals_batch([_ROW])           # later live build of the same key
    row = client.store[_KEY]
    for f in _PRICE_FIELDS:
        assert row[f] == _ROW[f]
    assert row["composite_score"] == 41.0


# ── the 09:45 email box: a scrubbed row must never print "nan" ──────────────

def test_email_exit_box_prints_no_nan_for_a_scrubbed_row_next_to_a_priced_row(monkeypatch):
    import cron_runner as cr
    from stock_analyzer import notify, protective_resend
    today = "2026-12-10"
    frame = pd.DataFrame([
        {"ticker": "ABC", "signal_date": today, "signal_type": "TRIM", "composite_score": 41.0,
         "price_at_signal": None, "dd_from_peak_pct": None, "pnl_pct": None,
         "below_ma_count": None, "rel_strength": None},
        {"ticker": "DEF", "signal_date": today, "signal_type": "EXIT", "composite_score": 30.0,
         "price_at_signal": 11.0, "dd_from_peak_pct": 12.5, "pnl_pct": -4.0,
         "below_ma_count": 3, "rel_strength": -2.0},
    ])
    # control: the plain conversion really does produce NaN for the scrubbed row
    raw = frame.to_dict("records")
    assert raw[0]["pnl_pct"] != raw[0]["pnl_pct"]
    monkeypatch.setattr(cr.db, "load_exit_signals_or_none", lambda **_k: frame)
    rows, failed = cr._resolve_exit_alerts_for_email(today)
    assert failed is False
    by = {r["ticker"]: r for r in rows}
    assert by["ABC"]["pnl_pct"] is None and by["ABC"]["dd_from_peak_pct"] is None
    assert by["DEF"]["pnl_pct"] == -4.0

    for payload in (None, {"alerts": [], "all_deterioration_signals": [], "coverage": None,
                           "deterioration_error": None, "risk_off_error": None}):
        items, _unavail = protective_resend.exit_box_items(payload, rows, False)
        assert {i["ticker"] for i in items} == {"ABC", "DEF"}
        _subj, html = notify.render_daily_action_email(None, items, [], "2026-12-10T09:45:00")
        assert not re.search(r"\bnan\b", html, re.I), html
        assert "ABC" in html and "DEF" in html
        assert "-4.0% P&amp;L" in html or "-4.0% P&L" in html


def test_notify_exit_box_is_nan_safe_on_its_own():
    from stock_analyzer import notify
    nan = float("nan")
    _s, html = notify.render_daily_action_email(
        None, [{"ticker": "ABC", "signal_type": "TRIM", "pnl_pct": nan,
                "dd_from_peak_pct": nan}], [], "2026-12-10T09:45:00")
    assert "ABC" in html
    assert not re.search(r"\bnan\b", html, re.I)


# ── the app end: both capture loops scrub with the stale_as_of set ──────────

def test_app_exit_signals_capture_scrubs_both_loops_with_the_stale_as_of_set():
    src = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")
    assert "_es_cached = {" in src
    cached_def = src[src.index("_es_cached = {"):][:300]
    assert 'get("stale_as_of") is not None' in cached_def
    calls = [m.start() for m in re.finditer(r"_exit_signal_capture\.scrub_for_saved_copy\(", src)]
    assert len(calls) == 3      # + FixedPct C2's covered-TRIM loop, between the two
    for pos in calls:
        seg = src[pos:pos + 900]
        assert "in _es_cached" in seg
    # one for the Act-Today loop (signal_type from the item kind), one for a covered / held TRIM
    # (FixedPct C2 option (c)), one for WATCH
    assert '"signal_type":     _sig_type' in src[calls[0]:calls[0] + 400]
    assert '"signal_type":     "TRIM"' in src[calls[1]:calls[1] + 400]
    assert '"signal_type":     "WATCH"' in src[calls[2]:calls[2] + 400]
    # and both feed the one batch that is saved
    assert src.count("_exit_signals_to_save.append(_exit_signal_capture.scrub_for_saved_copy(") == 3

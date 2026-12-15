"""YahooNaN (docs/plans/history-pair-fill-time-eod-basis.md section 2, chunk C2; U-D of
docs/plans/sell-check-unread-3a-3b.md promoted 2026-12-15, option B).

Invariant: at the EOD a US held name whose last clean Yahoo bar is BEFORE the session being
recorded (`behind`) is withheld exactly like a saved-copy name (`eod_withheld`): never
written to `daily_snapshots` at the stale close, the day's `account_daily_snapshots` row is
skipped through the existing `partial_price_outage` failure (red heartbeat + re-run
instruction), `held_tickers` keeps it so the sweep never treats it as sold, and an
ALERT_FORCE re-run over earlier good rows never overwrites them. The premarket
`exit_signals` capture nulls the price fields of a behind name too.

No false reds: `not_dated` (no bar / bar after the session / no bundle) and a foreign
symbol on its own exchange calendar are never withheld; a normal day, a holiday weekday, an
early-close day, a forced Saturday run and a tz-aware index on a DST Monday read clean.
Owner Q3 (2026-12-15): a missing bar is withheld STRICTLY.
"""
import datetime
from datetime import date
from unittest.mock import patch

import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import daily_pnl, db
from stock_analyzer import exit_signal_capture
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import protective_coverage as pc
from stock_analyzer.data import is_trading_day
from stock_analyzer.write_guards import snapshot_sweep_keep
from tests.test_cron_eod_write_failure_propagation import _patch_defaults, _spy_book_writes
from tests.test_protective_coverage_wiring import (
    _coverage as _pm_coverage, _payload as _pm_payload, _run_pm)

D = date.fromisoformat
# appended when a name is more than one session behind (it may be sold / delisted / renamed)
_LONG = ", 2 sessions behind: if it was sold, delisted or renamed, record that"
TUE = D("2026-12-15")                      # a normal trading day
EOD_NOW = datetime.datetime(2026, 12, 15, 17, 30)


# ── builders ─────────────────────────────────────────────────────────────────

def _df(dates, tz=None, close=10.0, stamp="00:00"):
    idx = pd.DatetimeIndex([pd.Timestamp(f"{d} {stamp}") for d in dates])
    if tz:
        idx = idx.tz_localize(tz)
    return pd.DataFrame({"Close": [close] * len(idx)}, index=idx)


def _bundle(dates, cached=False, **kw):
    return {"df": _df(dates, **kw),
            "stale_as_of": "2026-12-14T21:00:00+00:00" if cached else None}


def _port_df(prices, shares=None):
    shares = shares or {t: 10 for t in prices}
    return pd.DataFrame([
        {"Ticker": t, "Price": p, "Shares": shares[t], "Shares Exact": float(shares[t]),
         "Market Value": p * shares[t]} for t, p in prices.items()])


def _coverage(held_data, today=TUE, prices=None):
    held = list(held_data)
    prices = prices or {t: 10.0 for t in held}
    return pc.price_coverage(held, held_data, _port_df(prices),
                             expected_session=pc.expected_session(today, lane="eod"))


def _compute_eod(held_data, prices=None, today=TUE, held=None):
    held = list(held if held is not None else held_data)
    prices = prices or {t: 10.0 for t in held}
    ctx = {"ok": True, "errors": [], "port_df": _port_df(prices), "held_data": held_data,
           "fragility": None, "spy_6mo": None, "held_tickers": held}
    with patch.object(hae.db, "load_max_trade_id_or_none", return_value=1), \
         patch.object(hae, "_build_context", return_value=ctx):
        return hae.compute_eod(today)


# ── calendar assumptions the matrix relies on ────────────────────────────────

def test_calendar_assumptions_used_by_these_tests():
    assert is_trading_day(D("2026-12-24")) and not is_trading_day(D("2026-12-25"))
    assert not is_trading_day(D("2026-12-12"))            # Saturday
    assert is_trading_day(D("2027-03-15"))                # DST Monday (spring forward 03-14)


# ── no false reds (pure: price_coverage + eod_withheld) ──────────────────────

def test_normal_day_nothing_withheld():
    cov = _coverage({"AAA": _bundle(["2026-12-14", "2026-12-15"])})
    assert cov["state"] == "full" and pc.eod_withheld(cov) == []


def test_holiday_weekday_expects_the_early_close_session_and_a_12_24_bar_is_clean():
    # Fri 12-25 is closed: a forced run expects Thu 12-24 (the 13:00 early close).
    assert pc.expected_session(D("2026-12-25"), lane="eod") == D("2026-12-24")
    cov = _coverage({"AAA": _bundle(["2026-12-23", "2026-12-24"])}, today=D("2026-12-25"))
    assert cov["expected_session"] == "2026-12-24"
    assert cov["state"] == "full" and pc.eod_withheld(cov) == []
    # a bar stamped at the 13:00 close itself is still dated 12-24
    cov = _coverage({"AAA": _bundle(["2026-12-24"], stamp="13:00", tz="America/New_York")},
                    today=D("2026-12-25"))
    assert cov["state"] == "full" and pc.eod_withheld(cov) == []


def test_the_early_close_day_itself_is_clean():
    cov = _coverage({"AAA": _bundle(["2026-12-23", "2026-12-24"])}, today=D("2026-12-24"))
    assert cov["expected_session"] == "2026-12-24"
    assert cov["state"] == "full" and pc.eod_withheld(cov) == []


def test_forced_saturday_run_expects_friday_not_saturday():
    sat = D("2026-12-12")
    cov = _coverage({"AAA": _bundle(["2026-12-10", "2026-12-11"])}, today=sat)
    assert cov["expected_session"] == "2026-12-11"
    assert cov["state"] == "full" and pc.eod_withheld(cov) == []
    # and Thursday's last bar on that Saturday is behind -> withheld (not a false red: real)
    cov = _coverage({"AAA": _bundle(["2026-12-09", "2026-12-10"])}, today=sat)
    assert pc.eod_withheld(cov) == ["AAA"]


@pytest.mark.parametrize("bundle", [
    {"df": None, "stale_as_of": None},                                   # no frame at all
    {"df": pd.DataFrame({"Close": []}, index=pd.DatetimeIndex([])), "stale_as_of": None},
    {"df": pd.DataFrame({"Close": [float("nan")]},
                        index=pd.DatetimeIndex(["2026-12-15"])), "stale_as_of": None},
    {"df": pd.DataFrame({"Close": [10.0, 11.0]}), "stale_as_of": None},  # RangeIndex: undated
])
def test_a_young_listing_with_no_dated_bar_is_not_dated_never_withheld(bundle):
    cov = _coverage({"NEWCO": bundle})
    assert cov["not_dated"] == ["NEWCO"] and cov["behind"] == []
    assert pc.eod_withheld(cov) == []


def test_a_bundle_less_priced_name_is_not_dated_never_withheld():
    cov = pc.price_coverage(["AAA"], {}, _port_df({"AAA": 10.0}),
                            expected_session=pc.expected_session(TUE, lane="eod"))
    assert cov["not_dated"] == ["AAA"] and pc.eod_withheld(cov) == []


@pytest.mark.parametrize("sym", ["SHOP.TO", "000660.KS", "7203.T"])
def test_a_foreign_symbol_with_an_old_bar_is_never_withheld(sym):
    cov = _coverage({sym: _bundle(["2026-12-09", "2026-12-10"])})
    assert cov["not_dated"] == [sym] and cov["behind"] == []
    assert pc.eod_withheld(cov) == [] and pc.stale_price_tickers(cov) == []


def test_tz_aware_new_york_index_on_a_dst_monday_is_clean():
    # Yahoo daily bars: midnight America/New_York. Mon 2027-03-15 is the first EDT session;
    # in UTC the bar is 04:00 (03-15), the Friday bar is 05:00 UTC on 03-12.
    cov = _coverage({"AAA": _bundle(["2027-03-12", "2027-03-15"], tz="America/New_York")},
                    today=D("2027-03-15"))
    assert cov["expected_session"] == "2027-03-15"
    assert cov["state"] == "full" and pc.eod_withheld(cov) == []
    # ...and the same index ending Friday IS behind on that Monday (the date math is ET)
    cov = _coverage({"AAA": _bundle(["2027-03-11", "2027-03-12"], tz="America/New_York")},
                    today=D("2027-03-15"))
    assert pc.eod_withheld(cov) == ["AAA"]
    assert cov["behind"] == [{"ticker": "AAA", "last_bar": "2027-03-12", "sessions_behind": 1}]


# ── fires (pure) ─────────────────────────────────────────────────────────────

def test_a_behind_us_name_is_withheld_with_its_own_label():
    cov = _coverage({"AAA": _bundle(["2026-12-14", "2026-12-15"]),
                     "BBB": _bundle(["2026-12-11", "2026-12-14"])})
    assert pc.eod_withheld(cov) == ["BBB"]
    assert pc.eod_withheld_reason(cov, "BBB") == "price history ends Mon Dec 14"
    assert pc.eod_withheld_reason(cov, " bbb ") == "price history ends Mon Dec 14"


def test_cached_and_behind_are_both_withheld_sorted_and_cached_keeps_its_label():
    cov = _coverage({"ZZZ": _bundle(["2026-12-14"], cached=True),
                     "AAA": _bundle(["2026-12-11"]),
                     "MMM": _bundle(["2026-12-15"])})
    assert pc.eod_withheld(cov) == ["AAA", "ZZZ"]
    assert pc.eod_withheld_reason(cov, "ZZZ") == "saved copy only"
    assert pc.eod_withheld_reason(cov, "AAA") == "price history ends Fri Dec 11" + _LONG


@pytest.mark.parametrize("cov", [None, {}, "junk", 7, {"behind": "x"}, {"behind": [None]},
                                 {"behind": [{"ticker": "A"}]}, {"cached": [{"nope": 1}]}])
def test_helpers_never_raise_on_unknown_or_garbage(cov):
    assert isinstance(pc.eod_withheld(cov), list)
    assert isinstance(pc.stale_price_tickers(cov), list)
    assert isinstance(pc.eod_withheld_reason(cov, "A"), str)


def test_unknown_coverage_withholds_nothing_and_reason_falls_back_to_the_old_wording():
    assert pc.eod_withheld(None) == [] and pc.stale_price_tickers(None) == []
    assert pc.eod_withheld_reason(None, "ABC") == "saved copy only"
    cov = _coverage({"AAA": _bundle(["2026-12-15"])})
    assert pc.eod_withheld_reason(cov, "NOTLISTED") == "saved copy only"


def test_a_behind_name_without_a_date_still_gets_a_price_history_label():
    cov = {"cached": [], "behind": [{"ticker": "AAA", "last_bar": None}]}
    assert pc.eod_withheld_reason(cov, "AAA") == "price history ends before the session"


def test_stale_price_tickers_is_cached_plus_behind_for_the_premarket_scrub():
    cov = _coverage({"CCC": _bundle(["2026-12-14"], cached=True),
                     "BBB": _bundle(["2026-12-11"]),
                     "AAA": _bundle(["2026-12-15"]),
                     "SHOP.TO": _bundle(["2026-12-01"])})
    assert pc.stale_price_tickers(cov) == ["BBB", "CCC"]
    assert pc.cached_tickers(cov) == ["CCC"], "cached_tickers itself is unchanged"


def test_the_retired_shadow_function_is_gone():
    assert not hasattr(pc, "eod_shadow_lines")


# ── halted / missing-bar holding: withheld STRICTLY (owner Q3) ───────────────

def test_a_holding_with_no_bar_for_the_session_is_withheld_every_eod():
    # delisted / cashed out / renamed on Yahoo: the frame ends days ago
    for today in (D("2026-12-15"), D("2026-12-16"), D("2026-12-17")):
        cov = _coverage({"GONE": _bundle(["2026-12-08", "2026-12-09"])}, today=today)
        assert pc.eod_withheld(cov) == ["GONE"], today


def test_a_trailing_nan_close_for_today_reads_as_behind_and_is_withheld():
    # the YahooNaN shape: today's row exists but its Close is NaN (the provider strips it)
    df = pd.DataFrame({"Close": [10.0, float("nan")]},
                      index=pd.DatetimeIndex(["2026-12-14", "2026-12-15"]))
    cov = _coverage({"AAA": {"df": df, "stale_as_of": None}})
    assert cov["behind"] == [{"ticker": "AAA", "last_bar": "2026-12-14", "sessions_behind": 1}]
    assert pc.eod_withheld(cov) == ["AAA"]


def test_a_zero_volume_bar_dated_today_is_not_behind_and_is_written_normally():
    # an all-day halt: Yahoo usually still publishes a bar dated today -> not withheld
    df = pd.DataFrame({"Close": [10.0, 10.0], "Volume": [1e6, 0]},
                      index=pd.DatetimeIndex(["2026-12-14", "2026-12-15"]))
    cov = _coverage({"HALT": {"df": df, "stale_as_of": None}})
    assert cov["state"] == "full" and pc.eod_withheld(cov) == []


# ── engine: compute_eod keeps a behind name out of every record ──────────────

def test_compute_eod_keeps_a_behind_name_out_of_rows_book_and_gross():
    r = _compute_eod({"DEF": _bundle(["2026-12-15"]), "GHI": _bundle(["2026-12-14"])},
                     prices={"DEF": 10.0, "GHI": 20.0})
    assert r["eod_withheld"] == ["GHI"]
    assert [x["ticker"] for x in r["snapshot_rows"]] == ["DEF"]
    assert r["book_positions"] == {"DEF": {"shares": 10.0, "close": 10.0}}
    assert r["gross_book"] == 100.0, "GHI's stale 200.0 is not in the gross"


def test_the_11_09_shape_every_name_behind_is_an_empty_book_not_a_zero_one():
    held = {"SPY": _bundle(["2026-12-14"]), "DEF": _bundle(["2026-12-14"]),
            "GHI": _bundle(["2026-12-11"])}
    r = _compute_eod(held)
    assert r["eod_withheld"] == ["DEF", "GHI", "SPY"]
    assert r["snapshot_rows"] == []
    assert r["book_positions"] is None, "couldn't build, never {} with gross 0.0"
    assert r["gross_book"] is None, "the Market Value fallback must not record stale closes"


def test_compute_eod_clean_book_and_foreign_symbol_unchanged():
    held = {"DEF": _bundle(["2026-12-15"]), "SHOP.TO": _bundle(["2026-12-09"])}
    r = _compute_eod(held)
    assert r["eod_withheld"] == []
    assert [x["ticker"] for x in r["snapshot_rows"]] == ["DEF", "SHOP.TO"]


# ── cron: _run_eod over a real compute_eod payload (the U-E machinery) ───────

def _run(monkeypatch, payload, *, saved_snap=None, saved_account=None):
    _patch_defaults(monkeypatch, compute_eod=lambda **_k: payload)
    calls = _spy_book_writes(monkeypatch)
    snap = [] if saved_snap is None else saved_snap
    monkeypatch.setattr(cr.db, "save_daily_snapshot",
                        lambda d, rows, held_tickers=None: snap.append((d, rows, held_tickers)) or True)
    acct = [] if saved_account is None else saved_account
    monkeypatch.setattr(cr.db, "save_account_daily_snapshot",
                        lambda *a, **_k: acct.append(a) or True)
    return cr._run_eod(EOD_NOW, force=True), calls, snap, acct


def test_one_name_behind_no_row_at_the_stale_close_account_row_skipped_held_kept(monkeypatch):
    payload = _compute_eod({"DEF": _bundle(["2026-12-15"]), "GHI": _bundle(["2026-12-14"])},
                           prices={"DEF": 10.0, "GHI": 20.0})
    rc, calls, snap, acct = _run(monkeypatch, payload)
    assert rc == 1
    detail = cr._LAST_LANE_FAILURE_DETAIL
    assert "partial_price_outage: 1 holding(s) unpriced: GHI (price history ends Mon Dec 14)" in detail
    assert "saved copy" not in detail
    assert "re-run the eod lane the same evening with ALERT_FORCE=1" in detail
    # (a) no daily_snapshots row at the stale close
    (d, rows, held), = snap
    assert [r["ticker"] for r in rows] == ["DEF"]
    # (b) the account row is skipped (never even built)
    assert calls["account"] == 0 and acct == []
    # (c) held_tickers keeps it, so the sweep never reads it as sold
    assert "GHI" in held
    assert "GHI" in snapshot_sweep_keep({r["ticker"] for r in rows}, held)


def test_the_11_09_shape_writes_no_rows_and_is_red(monkeypatch):
    held = {"SPY": _bundle(["2026-12-14"]), "DEF": _bundle(["2026-12-14"]),
            "GHI": _bundle(["2026-12-11"])}
    payload = _compute_eod(held)
    rc, calls, snap, acct = _run(monkeypatch, payload)
    assert rc == 1
    assert snap == [], "snapshot_rows is empty: the writer is never called"
    assert calls["account"] == 0 and acct == []
    detail = cr._LAST_LANE_FAILURE_DETAIL
    assert "3 holding(s) unpriced:" in detail
    assert "SPY (price history ends Mon Dec 14)" in detail
    assert "GHI (price history ends Fri Dec 11" + _LONG + ")" in detail


def test_a_cached_and_a_behind_name_each_keep_their_own_label(monkeypatch):
    payload = _compute_eod({"DEF": _bundle(["2026-12-15"]),
                            "ABC": _bundle(["2026-12-14"], cached=True),
                            "GHI": _bundle(["2026-12-14"])},
                           prices={"DEF": 10.0, "ABC": 10.0, "GHI": 10.0})
    _run(monkeypatch, payload)
    assert ("2 holding(s) unpriced: ABC (saved copy only), GHI (price history ends Mon Dec 14)"
            in cr._LAST_LANE_FAILURE_DETAIL)


def test_a_clean_book_writes_everything_and_is_green(monkeypatch):
    payload = _compute_eod({"DEF": _bundle(["2026-12-15"]), "GHI": _bundle(["2026-12-15"])})
    rc, calls, snap, _ = _run(monkeypatch, payload)
    assert rc == 0 and cr._LAST_LANE_FAILURE_DETAIL is None
    assert calls["account"] == 1 and [r["ticker"] for r in snap[0][1]] == ["DEF", "GHI"]


def test_the_shadow_log_line_is_retired(monkeypatch, capsys):
    payload = _compute_eod({"DEF": _bundle(["2026-12-15"]), "GHI": _bundle(["2026-12-14"])})
    _run(monkeypatch, payload)
    out = capsys.readouterr().out
    assert "eod price basis" not in out and "shadow, not a failure" not in out
    assert "behind=GHI(last 2026-12-14, 1 behind)" in out, "the coverage log line stays"


# ── (d) a re-run over earlier good rows never overwrites them ────────────────

class _Q:
    def __init__(self, log, table):
        self.log, self.table, self.kind, self.args = log, table, None, None
        self.not_ = self

    def upsert(self, records, on_conflict=None):
        self.kind, self.args = "upsert", records
        return self

    def delete(self):
        self.kind = "delete"
        return self

    def eq(self, col, val):
        return self

    def in_(self, col, vals):
        self.args = list(vals)
        return self

    def execute(self):
        self.log.append((self.table, self.kind, self.args))
        return self


class _Client:
    def __init__(self):
        self.log = []

    def table(self, name):
        return _Q(self.log, name)


def test_a_forced_rerun_over_earlier_good_rows_neither_overwrites_nor_sweeps_them(monkeypatch):
    # An earlier evening run wrote GHI's real 12-15 close. A later forced run inside a NaN
    # window sees GHI behind: its rows exclude GHI but held_tickers keeps it.
    payload = _compute_eod({"DEF": _bundle(["2026-12-15"]), "GHI": _bundle(["2026-12-14"])},
                           prices={"DEF": 10.0, "GHI": 20.0})
    assert payload["eod_withheld"] == ["GHI"]
    client = _Client()
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: client)
    assert db.save_daily_snapshot(TUE, payload["snapshot_rows"],
                                  held_tickers=payload["held_tickers"]) is True
    (_, _, written), (_, _, keep) = client.log
    assert [r["ticker"] for r in written] == ["DEF"], "GHI's earlier good row is not upserted"
    assert "GHI" in keep, "and it is on the sweep's keep list, so it is not deleted either"


# ── next-day P&L reads a name with no row as `unbaselined` ───────────────────

def test_the_next_day_pnl_flags_a_withheld_name_as_unbaselined():
    payload = _compute_eod({"DEF": _bundle(["2026-12-15"]), "GHI": _bundle(["2026-12-14"])},
                           prices={"DEF": 10.0, "GHI": 20.0})
    baseline = {r["ticker"]: {"shares": r["shares"], "close": r["close_price"]}
                for r in payload["snapshot_rows"]}
    held = [{"ticker": "DEF", "shares": 10, "price": 10.0},
            {"ticker": "GHI", "shares": 10, "price": 20.0}]
    out = daily_pnl.reconcile_baseline(held, baseline, [])
    assert [u["ticker"] for u in out["unbaselined"]] == ["GHI"]


# ── premarket: exit_signals price fields for a behind name ───────────────────

_DET = [{"tier": "TRIM", "ticker": "ABC", "composite_score": 40, "price": 10.0,
         "dd_from_peak_pct": -12.0, "pnl_pct": 5.0, "below_ma_count": 2, "rel_strength": -3.0},
        {"tier": "EXIT", "ticker": "DEF", "composite_score": 30, "price": 11.0,
         "dd_from_peak_pct": -20.0, "pnl_pct": -4.0, "below_ma_count": 3, "rel_strength": -9.0}]


def test_premarket_scrubs_the_price_fields_of_a_behind_name_but_keeps_the_row(monkeypatch, capsys):
    saved = []
    monkeypatch.setattr(cr.db, "save_exit_signals_batch",
                        lambda rows: saved.append([dict(r) for r in rows]) or True)
    _run_pm(monkeypatch, _pm_payload(coverage=_pm_coverage(behind=["ABC"]),
                                     all_deterioration_signals=_DET))
    by_t = {r["ticker"]: r for r in saved[0]}
    assert sorted(by_t) == ["ABC", "DEF"], "the computed exit is still recorded (U-H)"
    assert by_t["ABC"]["composite_score"] == 40
    for f in exit_signal_capture.PRICE_DERIVED_FIELDS:
        assert by_t["ABC"][f] is None, f
    assert by_t["DEF"]["price_at_signal"] == 11.0, "a fresh name keeps its price fields"
    assert "exit_signals: 1 name(s) recorded without price fields" in capsys.readouterr().out


def test_premarket_still_scrubs_a_cached_name(monkeypatch):
    saved = []
    monkeypatch.setattr(cr.db, "save_exit_signals_batch",
                        lambda rows: saved.append([dict(r) for r in rows]) or True)
    _run_pm(monkeypatch, _pm_payload(coverage=_pm_coverage(cached=["DEF"]),
                                     all_deterioration_signals=_DET))
    by_t = {r["ticker"]: r for r in saved[0]}
    assert by_t["DEF"]["price_at_signal"] is None and by_t["ABC"]["price_at_signal"] == 10.0


# ── reason wording: sessions_behind ──────────────────────────────────────────

def test_reason_adds_the_record_it_hint_only_past_one_session_behind():
    base = {"cached": []}
    one = {**base, "behind": [{"ticker": "A", "last_bar": "2026-12-09", "sessions_behind": 1}]}
    unk = {**base, "behind": [{"ticker": "A", "last_bar": "2026-12-09", "sessions_behind": None}]}
    many = {**base, "behind": [{"ticker": "A", "last_bar": "2026-12-09", "sessions_behind": 4}]}
    assert pc.eod_withheld_reason(one, "A") == "price history ends Wed Dec 9"
    assert pc.eod_withheld_reason(unk, "A") == "price history ends Wed Dec 9"
    assert pc.eod_withheld_reason(many, "A") == (
        "price history ends Wed Dec 9, 4 sessions behind: if it was sold, delisted or "
        "renamed, record that")


# ── symbol shapes through price_coverage / eod_withheld ──────────────────────

@pytest.mark.parametrize("sym", ["BRK-B", "BRK.B"])
def test_share_class_symbols_behind(sym):
    cov = _coverage({sym: _bundle(["2026-12-09", "2026-12-10"])})
    if sym == "BRK-B":
        # matches _US_SYMBOL ([A-Z]{1,5}(-[A-Z]{1,2})?): a real US name, withheld when behind
        assert [b["ticker"] for b in cov["behind"]] == ["BRK-B"]
        assert pc.eod_withheld(cov) == ["BRK-B"] and pc.stale_price_tickers(cov) == ["BRK-B"]
    else:
        # the dotted form does NOT match _US_SYMBOL (treated like a foreign symbol): not_dated,
        # never withheld or scrubbed. As-built behaviour, pinned.
        assert cov["not_dated"] == ["BRK.B"] and cov["behind"] == []
        assert pc.eod_withheld(cov) == [] and pc.stale_price_tickers(cov) == []


def test_a_crypto_pair_symbol_is_never_withheld_or_scrubbed():
    cov = _coverage({"BTC-USD": _bundle(["2026-12-01"])})
    assert cov["not_dated"] == ["BTC-USD"] and cov["behind"] == []
    assert pc.eod_withheld(cov) == [] and pc.stale_price_tickers(cov) == []


# ── the carried-stop writer: a behind name still advances (saved copy does not) ──

from tests.test_held_stop_carry_wiring import _scene, dbc, logs  # noqa: E402,F401,F811


def _cov_for(t, *, cached=(), behind=()):
    return {"state": "gaps", "expected_session": "2026-11-25", "held_count": 1,
            "fresh_count": 0, "unpriced": [],
            "cached": [{"ticker": x, "last_bar": "2026-11-24", "sessions_behind": 1}
                       for x in cached],
            "behind": [{"ticker": x, "last_bar": "2026-11-24", "sessions_behind": 1}
                       for x in behind],
            "not_dated": []}


def test_a_behind_name_on_a_partial_basis_still_advances_its_carry_row(logs, dbc):  # noqa: F811
    payload, now, *_ = _scene()
    T = next(iter(payload["held_stops"]))
    payload["held_stops"][T]["basis"] = "partial"
    payload["eod_withheld"] = [T]
    payload["coverage"] = _cov_for(T, behind=[T])
    assert cr._eod_held_stop_carry(payload, now) == []
    assert len(dbc["save"]) == 1 and [r["ticker"] for r in dbc["save"][0]] == [T]
    assert not any("saved-copy name(s)" in m for m in logs)
    assert dbc["delete"] == []


def test_a_cached_name_on_a_partial_basis_is_still_skipped(logs, dbc):  # noqa: F811
    payload, now, *_ = _scene()
    T = next(iter(payload["held_stops"]))
    payload["held_stops"][T]["basis"] = "partial"
    payload["eod_withheld"] = [T]
    payload["coverage"] = _cov_for(T, cached=[T])
    assert cr._eod_held_stop_carry(payload, now) == []
    assert dbc["save"] == []
    assert any(f"not written for saved-copy name(s): {T}" in m for m in logs)


def test_a_cached_name_on_a_full_basis_is_still_written(logs, dbc):  # noqa: F811
    payload, now, *_ = _scene()
    T = next(iter(payload["held_stops"]))
    payload["held_stops"][T]["basis"] = "full"
    payload["eod_withheld"] = [T]
    payload["coverage"] = _cov_for(T, cached=[T])
    cr._eod_held_stop_carry(payload, now)
    assert len(dbc["save"]) == 1

"""IndexReadMissingSession C2-C4 wiring (owner 2026-12-23, U1-U6 as recommended; spec
c:/tmp/yahoo_lag/index_read_planner_spec.md + ADVERSARIAL PASS). The pure module is pinned in
tests/test_index_move.py; this file pins the provider read, the orchestrator re-raise, the
trend cause, the tone / trend wording and the app wiring. app.py is never imported: the app
is pinned by AST / source. No network, no DB."""
from __future__ import annotations

import ast
import importlib.util
import pathlib
from datetime import date, datetime
from unittest import mock
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import entry_eligibility as ee
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import index_move as im
from stock_analyzer import market_trend as mt
from stock_analyzer import market_trend_fetch as mtf
from stock_analyzer import tone_freshness as tf
from stock_analyzer import trend_hold as th
from stock_analyzer.providers import orchestrator as orch
from stock_analyzer.providers import yfinance_provider as yp
from stock_analyzer.providers.base import ProviderUnavailable
from tests._ast_cache import shared_tree, source_segment
from tests.test_market_trend import AS_OF as _MT_AS_OF  # noqa: F401  (fixture module import sanity)
from tests.test_market_trend import N as _MT_N, _flat, _make, _row, _tail  # noqa: F401

pytestmark = pytest.mark.fast

ET = ZoneInfo("America/New_York")
ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")
D = date

CAUSE_1222 = "Yahoo has no S&P 500 close for Tue Dec 22"


def _et(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


def _frozen(y, m, d, hh, mm):
    now = _et(y, m, d, hh, mm)

    class _DT(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now

    return _DT


def _frame(idx, rows_by_ticker):
    cols = pd.MultiIndex.from_tuples([("Close", t) for t in rows_by_ticker])
    data = {("Close", t): list(v) for t, v in rows_by_ticker.items()}
    return pd.DataFrame(data, index=idx, columns=cols)


_NAN = float("nan")


def _idx(*days):
    return pd.DatetimeIndex(list(days), tz="America/New_York")


def _read(frame, now=(2026, 12, 23, 17, 25)):
    """market_indices() over a mocked download; returns (rows | exception, health calls)."""
    calls = []
    with mock.patch.object(yp.yf, "download", return_value=frame), \
         mock.patch.object(yp, "datetime", _frozen(*now)), \
         mock.patch.object(yp._ah, "record", side_effect=lambda *a, **k: calls.append((a, k))):
        try:
            out = yp.YFinanceProvider().market_indices()
        except Exception as e:      # noqa: BLE001 - the raise is what several tests pin
            out = e
    return out, calls


# ═════════════════════ C2: the provider ═══════════════════════════════════════
def test_the_12_23_shape_raises_the_typed_gap_and_records_empty_not_error():
    # Yahoo lists 12-22 with a NaN close for every index (keepna), so the 2d read has ONE valid bar
    f = _frame(_idx("2026-12-22", "2026-12-23"),
               {"^DJI": [_NAN, 42000.0], "^GSPC": [_NAN, 7378.44], "^IXIC": [_NAN, 25000.0]})
    out, calls = _read(f)
    assert isinstance(out, im.IndexMoveGap) and isinstance(out, ProviderUnavailable)
    assert out.cause_text == CAUSE_1222 == str(out)
    assert out.missing_by_short["S&P 500"] == (D(2026, 12, 22),)
    events = [a[1] for a, _k in calls]
    assert events == ["empty"]          # the raise is OUTSIDE the provider's own except


def test_two_valid_but_non_adjacent_bars_never_become_a_day_move():
    # the latent bug: a row deleted outright leaves 12-21 and 12-23 valid; iloc[-2] used to
    # report the two-day move as today's (+0.40 flat instead of +0.83 bull)
    f = _frame(_idx("2026-12-21", "2026-12-23"),
               {"^DJI": [41000.0, 42000.0], "^GSPC": [7349.16, 7378.44], "^IXIC": [24000.0, 25000.0]})
    out, _ = _read(f)
    assert isinstance(out, im.IndexMoveGap)
    assert out.missing_by_short["S&P 500"] == (D(2026, 12, 22),)


def test_a_partial_gap_keeps_the_other_rows_and_drops_only_the_gapped_one():
    f = _frame(_idx("2026-12-21", "2026-12-22", "2026-12-23"),
               {"^DJI": [41000.0, 41500.0, 42000.0],
                "^GSPC": [7349.16, _NAN, 7378.44],
                "^IXIC": [24000.0, 24500.0, 25000.0]})
    out, calls = _read(f)
    assert isinstance(out, list)
    assert [r["short"] for r in out] == ["DOW", "NASDAQ"]
    dow = out[0]
    assert dow["price"] == 42000.0 and dow["change"] == 500.0
    assert dow["bar_session"] == "2026-12-23" and dow["prev_bar_session"] == "2026-12-22"
    assert all(r["change_pct"] != round((7378.44 - 7349.16) / 7349.16 * 100, 2) for r in out)
    assert [a[1] for a, _k in calls] == ["success"]


def test_a_normal_frame_gives_the_rows_it_always_gave_plus_prev_bar_session():
    f = _frame(_idx("2026-12-21", "2026-12-22"),
               {"^DJI": [40000.0, 40400.0], "^GSPC": [5000.0, 5050.0], "^IXIC": [16000.0, 16160.0]})
    out, calls = _read(f, now=(2026, 12, 22, 10, 0))
    assert [r["short"] for r in out] == ["DOW", "S&P 500", "NASDAQ"]
    sp = out[1]
    assert (sp["price"], sp["change"], sp["change_pct"]) == (5050.0, 50.0, 1.0)
    assert sp["bar_session"] == "2026-12-22" and sp["prev_bar_session"] == "2026-12-21"
    assert [a[1] for a, _k in calls] == ["success"]


def test_a_flap_gapped_then_complete_carries_no_state():
    gapped = _frame(_idx("2026-12-22", "2026-12-23"),
                    {"^DJI": [_NAN, 42000.0], "^GSPC": [_NAN, 7378.44], "^IXIC": [_NAN, 25000.0]})
    full = _frame(_idx("2026-12-22", "2026-12-23"),
                  {"^DJI": [41500.0, 42000.0], "^GSPC": [7318.07, 7378.44], "^IXIC": [24500.0, 25000.0]})
    first, _ = _read(gapped)
    second, _ = _read(full)
    assert isinstance(first, im.IndexMoveGap)
    sp = next(r for r in second if r["short"] == "S&P 500")
    assert sp["change_pct"] == round((7378.44 - 7318.07) / 7318.07 * 100, 2) == 0.82


def test_just_after_the_open_a_bar_behind_never_claims_no_close_for_today():
    # 09:35 on 12-23: Yahoo hasn't rolled the day, so the only bar is 12-22. The missing session
    # is today's own: the generic cause shows, never "no close for Wed Dec 23"
    f = _frame(_idx("2026-12-22"),
               {"^DJI": [41500.0], "^GSPC": [7318.07], "^IXIC": [24500.0]})
    out, _ = _read(f, now=(2026, 12, 23, 9, 35))
    assert isinstance(out, im.IndexMoveGap)
    assert out.cause_text is None and "Dec 23" not in str(out)


def test_one_session_move_never_names_today_as_missing():
    m = im.one_session_move(pd.DatetimeIndex([pd.Timestamp("2026-12-22")]),
                            np.array([100.0]), expected=D(2026, 12, 23), today=D(2026, 12, 23))
    assert m["ok"] is False and m["missing"] == ()
    m = im.one_session_move(pd.DatetimeIndex([pd.Timestamp("2026-12-22")]),
                            np.array([100.0]), expected=D(2026, 12, 23), today=D(2026, 12, 24))
    assert m["missing"] == (D(2026, 12, 23),)


def test_the_orchestrator_and_data_reraise_the_same_type(monkeypatch):
    gapped = _frame(_idx("2026-12-22", "2026-12-23"),
                    {"^DJI": [_NAN, 42000.0], "^GSPC": [_NAN, 7378.44], "^IXIC": [_NAN, 25000.0]})
    monkeypatch.setattr(orch, "_providers_for", lambda cap: [yp.YFinanceProvider()])
    from stock_analyzer import data
    with mock.patch.object(yp.yf, "download", return_value=gapped), \
         mock.patch.object(yp, "datetime", _frozen(2026, 12, 23, 17, 25)):
        with pytest.raises(im.IndexMoveGap) as ei:
            orch.get_market_indices()
        assert str(ei.value) == CAUSE_1222
        with pytest.raises(im.IndexMoveGap):
            data.fetch_market_indices()


def test_the_provider_docstring_contract_names_the_new_key_and_the_raise():
    from stock_analyzer.providers import base
    assert "prev_bar_session" in base.__doc__ and "IndexMoveGap" in base.__doc__


# ═════════════════════ C4: the trend cause ═════════════════════════════════════
def _download_missing_1222():
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in ("2026-12-17", "2026-12-18", "2026-12-21", "2026-12-23")])
    cols = pd.MultiIndex.from_tuples([("Close", "^GSPC"), ("Close", "^IXIC")])
    return pd.DataFrame({("Close", "^GSPC"): [1.0, 2.0, 3.0, 4.0], ("Close", "^IXIC"): [1.0, 2.0, 3.0, 4.0]},
                        index=idx, columns=cols)


def _real_mtf():
    """A fresh copy of market_trend_fetch with the REAL `fetch` (conftest stubs the shared one)."""
    spec = importlib.util.spec_from_file_location("_mtf_real", ROOT / "stock_analyzer" / "market_trend_fetch.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_fetch_names_a_missing_as_of_close_and_stays_a_runtime_error(monkeypatch):
    real = _real_mtf()
    monkeypatch.setattr("yfinance.download", lambda *a, **k: _download_missing_1222())
    with pytest.raises(RuntimeError) as ei:
        real.fetch(D(2026, 12, 22))
    assert isinstance(ei.value, real.TrendUnread)
    assert ei.value.cause == {"session": D(2026, 12, 22), "last_session": D(2026, 12, 21)}
    out = real.fetch_read(D(2026, 12, 22))
    assert out["result"] is None
    assert out["cause"] == {"session": D(2026, 12, 22), "last_session": D(2026, 12, 21)}


def test_fetch_read_complete_missing_and_raising(monkeypatch):
    res = {"as_of": D(2026, 12, 23)}
    monkeypatch.setattr(mtf, "fetch", lambda as_of: res)
    assert mtf.fetch_read(D(2026, 12, 23)) == {"result": res, "cause": None}
    cause = {"session": D(2026, 12, 22), "last_session": D(2026, 12, 21)}

    def unread(as_of):
        raise mtf.TrendUnread("not computable", cause=cause)
    monkeypatch.setattr(mtf, "fetch", unread)
    assert mtf.fetch_read(D(2026, 12, 22)) == {"result": None, "cause": cause}

    def boom(as_of):
        raise RuntimeError("yahoo down")
    monkeypatch.setattr(mtf, "fetch", boom)
    assert mtf.fetch_read(D(2026, 12, 22)) == {"result": None, "cause": None}
    assert issubclass(mtf.TrendUnread, RuntimeError)


def test_fetch_or_none_is_unchanged(monkeypatch):
    monkeypatch.setattr(mtf, "fetch", lambda as_of: (_ for _ in ()).throw(RuntimeError("x")))
    assert mtf.fetch_or_none(D(2026, 12, 22)) is None


_NOW_1223 = _et(2026, 12, 23, 10, 0)
_CAUSE = {"session": D(2026, 12, 22), "last_session": D(2026, 12, 21)}


def test_state_from_with_a_matching_cause_is_unknown_never_clear_and_reason_is_unchanged():
    plain = th.state_from(None, _NOW_1223)
    withc = th.state_from(None, _NOW_1223, cause=_CAUSE)
    assert plain["state"] == withc["state"] == "unknown"
    assert withc["cause_text"] == CAUSE_1222 and "cause_text" not in plain
    assert {k: v for k, v in withc.items() if k != "cause_text"} == plain
    assert th.signature(withc) == th.signature(plain)
    # the reason strings reach ledger rows: byte-identical with and without the cause
    h0, h1 = th.entry_hold(plain), th.entry_hold(withc)
    assert h1["reason"] == h0["reason"] and h1["clears_when"] == h0["clears_when"]
    assert h1["check"] == h0["check"] == "trend_unread"
    assert h1["cause"] == CAUSE_1222 and "cause" not in h0
    g0, g1 = th.grow_hold(plain), th.grow_hold(withc)
    assert g1["reason"] == g0["reason"] and g1["clears_when"] == g0["clears_when"]
    assert g1["check"] == g0["check"]


def test_a_cause_for_another_session_or_on_a_read_state_is_ignored():
    other = {"session": D(2026, 12, 21), "last_session": D(2026, 12, 18)}
    assert "cause_text" not in th.state_from(None, _NOW_1223, cause=other)
    assert th.state_from(None, _NOW_1223, cause=other)["state"] == "unknown"
    ok = {"as_of": D(2026, 12, 22), "indices": [{"symbol": "^GSPC", "label": "steady", "reason": "x"},
                                                {"symbol": "^IXIC", "label": "steady", "reason": "x"}],
          "sectors": [], "not_checked": []}
    s = th.state_from(ok, _NOW_1223, cause=_CAUSE)
    assert s["state"] == "clear" and "cause_text" not in s


@pytest.mark.parametrize("bad", ["x", 5, [], {"session": "2026-12-22"}, {"session": None}, {}])
def test_state_from_never_raises_on_a_garbage_cause(bad):
    s = th.state_from(None, _NOW_1223, cause=bad)
    assert s["state"] == "unknown" and "cause_text" not in s


def test_the_banner_failure_line_and_details_name_the_cause():
    st = th.state_from(None, _NOW_1223, cause=_CAUSE)
    assert CAUSE_1222 in th.grow_hold(st)["banner"]
    assert "They return" not in th.grow_hold(st)["banner"]          # no promise that it will lift
    assert CAUSE_1222 in th.also_clause(st)
    assert CAUSE_1222 in th.source_line(st)
    assert CAUSE_1222 in th.banner(st, ["NVDA"])["body"]
    line = th.failure_line({"diag": {"trend_hold": st}})
    assert line.startswith("trend_unread:") and CAUSE_1222 in line
    plain = th.state_from(None, _NOW_1223)
    assert th.failure_line({"diag": {"trend_hold": plain}}) == (
        "trend_unread: the S&P 500 trend couldn't be read — no buy-list, "
        "intraday pick or Watchlist Enter Now this run")
    assert th.source_line(plain) == "The S&P 500 trend couldn't be read."


def test_the_cron_reads_the_cause_through_fetch_read(monkeypatch):
    monkeypatch.setattr(hae.market_trend_fetch, "fetch_read",
                        lambda as_of: {"result": None, "cause": _CAUSE})
    with mock.patch.object(hae, "datetime", _frozen(2026, 12, 23, 10, 0)):
        st = hae._read_trend_state()
    assert st["state"] == "unknown" and st["cause_text"] == CAUSE_1222
    monkeypatch.setattr(hae.market_trend_fetch, "fetch_read",
                        lambda as_of: (_ for _ in ()).throw(RuntimeError("x")))
    assert hae._read_trend_state()["state"] == "unknown"


# an interior hole: as_of present, the session before it missing
def test_an_interior_hole_caps_falling_at_weakening_and_rule_a_still_holds():
    a = 200.0 - 0.5 * np.arange(_MT_N)
    a[-2] = np.nan                                         # 12-22 has no close; as_of 12-23 does
    res = mt.compute_trend(_make({"^GSPC": a}, end=D(2026, 12, 23)), as_of=D(2026, 12, 23))
    row = _row(res, "^GSPC")
    assert row["label"] == "weakening"
    assert row["reason"] == "couldn't confirm: no close for Tue Dec 22"
    st = th.state_from(res, _et(2026, 12, 24, 8, 0))
    assert st["state"] == "hold" and st["as_of"] == "2026-12-23"     # held, never opened up


@pytest.mark.parametrize("now, want", [
    (_et(2026, 12, 23, 8, 0), D(2026, 12, 22)),
    (_et(2026, 12, 23, 20, 0), D(2026, 12, 22)),
    (_et(2026, 12, 24, 10, 0), D(2026, 12, 23)),
    (_et(2026, 12, 25, 10, 0), D(2026, 12, 24)),        # Christmas
    (_et(2026, 12, 26, 10, 0), D(2026, 12, 24)),        # the Saturday after
    (datetime(2026, 12, 24, 2, 30, tzinfo=ZoneInfo("UTC")), D(2026, 12, 22)),   # Wed evening ET
])
def test_as_of_session_on_the_hole_calendar(now, want):
    assert mt.as_of_session(now) == want


def test_trend_cause_never_raises_on_garbage():
    for bad in (None, "x", 5, pd.DataFrame(), pd.DataFrame({"^GSPC": ["a", "b"]})):
        assert im.trend_cause(bad, D(2026, 12, 22)) in (None, {"session": D(2026, 12, 22), "last_session": None})
    assert im.trend_cause(pd.DataFrame({"^IXIC": [1.0]}, index=pd.DatetimeIndex(["2026-12-21"])),
                          D(2026, 12, 22)) is None
    assert im.trend_cause_text({"session": "x"}) is None


# ═════════════════════ C3: tone wording ═══════════════════════════════════════
_READ_AT = _et(2026, 12, 23, 10, 0)


def _unread_ctx(**extra):
    return {"tone": "flat", "sp500_pct": 0.0, "nasdaq_pct": 0.0, "nasdaq_available": False,
            "tone_available": False, "tone_read_at": _READ_AT, **extra}


def test_the_brief_card_names_the_cause_and_says_held():
    v = tf.tone_card_view(_unread_ctx(tone_unread_cause=CAUSE_1222), _et(2026, 12, 23, 17, 25))
    assert v["tone_key"] == "unread"
    assert v["note"] == f"{CAUSE_1222}, so new picks, ETF picks and adds are held."
    plain = tf.tone_card_view(_unread_ctx(), _et(2026, 12, 23, 17, 25))["note"]
    assert plain == ("Market move couldn't be read this run — new picks, ETF picks "
                     "and adds are held until it can be.")
    for bad in (None, "", "   ", 5, ["x"]):
        got = tf.tone_card_view(_unread_ctx(tone_unread_cause=bad), _et(2026, 12, 23, 17, 25))["note"]
        assert got == plain


def test_the_unread_hold_with_a_cause_changes_only_the_banner_and_adds_cause():
    base = tf.grow_entry_hold(_unread_ctx(), D(2026, 12, 23), _et(2026, 12, 23, 10, 0))
    held = tf.grow_entry_hold(_unread_ctx(tone_unread_cause=CAUSE_1222), D(2026, 12, 23),
                              _et(2026, 12, 23, 10, 0))
    for k in ("check", "reason", "clears_when", "session"):
        assert held[k] == base[k]
    assert held["check"] == tf.CHECK_UNREAD and held["cause"] == CAUSE_1222 and "cause" not in base
    assert CAUSE_1222 in held["banner"] and "held today" not in held["banner"]
    assert "They return" not in held["banner"] and "once the S&P 500" not in held["banner"]
    assert base["banner"].endswith("They return once the S&P 500 read succeeds.")   # unchanged


@pytest.mark.parametrize("now", [_et(2026, 12, 23, 8, 0), _et(2026, 12, 23, 17, 25)])
def test_a_time_merged_unread_hold_still_holds_with_the_cause_present(now):
    # pre-open and after-close: the unread hold merges the time hold's clears and phase
    ctx = _unread_ctx(tone_unread_cause=CAUSE_1222, tone_read_at=now)
    held = tf.grow_entry_hold(ctx, D(2026, 12, 23), now)
    assert held["check"] == tf.CHECK_UNREAD and held.get("phase") in ("pre_open", "after_close")
    assert held["cause"] == CAUSE_1222 and held["clears_when"].startswith("once the S&P 500 read succeeds, and ")


def test_the_live_read_cause_reaches_the_analysis_and_watchlist_detail():
    ts = ee.resolve_tone_state(None, False, None, None, False, live_cause=CAUSE_1222)
    assert ts["available"] is False and ts["cause"] == CAUSE_1222 and ts["why"] == tf.WHY_LIVE_FAILED
    assert tf.unread_detail(ts) == f"The S&P 500 read failed: {CAUSE_1222}."
    # no cause / a junk cause: the sentence is byte-identical to today's
    for bad in (None, "", 5):
        t2 = ee.resolve_tone_state(None, False, None, None, False, live_cause=bad)
        assert "cause" not in t2 and tf.unread_detail(t2) == "The S&P 500 read failed."
    # the short reason that can reach ledger rows is unchanged
    assert ee.check_tone({"tone_state": ts})["reason"] == "the market move couldn't be read"
    # a usable live read carries no cause
    ok = ee.resolve_tone_state(None, False, None, 0.8, True, live_cause=CAUSE_1222)
    assert ok["available"] is True and "cause" not in ok


# ═════════════════════ app wiring pins (AST / source) ═════════════════════════
_TREE = shared_tree(ROOT / "app.py")


def _fn(name):
    return next(n for n in ast.walk(_TREE) if isinstance(n, ast.FunctionDef) and n.name == name)


def _calls_in(node, name):
    return [c for c in ast.walk(node) if isinstance(c, ast.Call) and ast.unparse(c.func) == name]


def test_cached_market_trend_is_unchanged_and_the_read_wrapper_sits_beside_it():
    seg = source_segment(_APP, _fn("_cached_market_trend"))
    assert seg == '''def _cached_market_trend(as_of_iso: str) -> dict | None:
    """_trend_result_ok with the failure turned into None (cached 5 min only, so a
    bad fetch retries soon). None = couldn't read; never an empty-looking result."""
    try:
        return _trend_result_ok(as_of_iso)
    except Exception as _e:
        print(f"[market_trend] trend read failed for {as_of_iso}: {type(_e).__name__}: {_e}")
        return None'''
    rd = _fn("_cached_market_trend_read")
    assert any("cache_data" in ast.dump(d) and "300" in ast.dump(d) for d in rd.decorator_list)
    assert _calls_in(rd, "_trend_result_ok")
    assert "market_trend_fetch.TrendUnread" in source_segment(_APP, rd)
    assert _APP.index("def _cached_market_trend_read") > _APP.index("def _cached_market_trend(")


def test_the_cause_is_looked_up_only_for_an_unread_trend_and_passed_to_state_from():
    seg = source_segment(_APP, _fn("_trend_state_now"))
    assert "trend_hold.state_from(_res, _now, cause=_trend_cause(_res, _as_of_iso))" in seg
    tc = source_segment(_APP, _fn("_trend_cause"))
    assert "if result is not None:" in tc and "return None" in tc
    # no comparison against a constants.py value anywhere in the new helpers
    for name in ("_trend_cause", "_trend_cause_text", "_cached_market_trend_read"):
        s = source_segment(_APP, _fn(name))
        assert "ENTRY_REGIME" not in s and "TONE_" not in s


def test_the_captions_state_the_decision_and_name_the_cause():
    chip = source_segment(_APP, _fn("_render_trend_chip_text"))
    assert "def _render_trend_chip_text(result, cause_text=None)" in chip
    assert "so new entries are held" in chip
    assert "the index and sector-fund prices couldn't be loaded, " in chip     # the generic cause stays
    assert "Trend not checked: {cause_text}, so new entries are held." in chip
    assert _APP.count("_render_trend_chip_text(_dock_trend, _dock_cause)") == 2
    assert "_dock_cause = _trend_cause_text(_dock_trend)" in _APP
    mac = _APP[_APP.index('elif page == "🌐 Macro":'):][:6000]
    assert "_mac_cause = _trend_cause_text(_trend_res)" in mac
    assert "so new entries are held. " in mac and "Trend unavailable:" in mac
    assert mac.count("_cached_market_trend(") == 1          # still ONE fetch call on the page


def test_the_dock_strip_names_the_cause_and_drops_the_zero_percent_promise():
    seg = source_segment(_APP, _fn("_index_strip"))
    assert "Index moves not shown:" in seg and "retrying every minute" in seg
    assert 'getattr(_ix_err, "cause_text", None)' in seg
    assert "no 0% day is made up" not in _APP
    assert "Market indices unavailable — retrying every minute." in seg      # the generic line stays


def _brief_block():
    """The Home Brief's market-context block: from the tone-context init to the merge."""
    i = _APP.index("        _tone_ctx = {}\n")
    j = _APP.index("        _market_context = {**_tone_ctx, **_lead_ctx}")
    return _APP[i:j]


def test_the_brief_reads_the_index_and_the_leading_sectors_in_two_independent_tries():
    blk = ast.parse("if True:\n" + _brief_block() + "        pass\n")
    tries = [n for n in ast.walk(blk) if isinstance(n, ast.Try)]
    assert len(tries) == 2
    idx_try = next(t for t in tries if _calls_in(t, "fetch_market_indices"))
    lead_try = next(t for t in tries if _calls_in(t, "leading_sectors.decide"))
    assert idx_try is not lead_try
    assert not _calls_in(idx_try, "leading_sectors.decide")
    assert not _calls_in(lead_try, "fetch_market_indices")
    # an index failure sets ONLY tone keys (so the funds stay "read"); a leading failure sets
    # ONLY leading keys (so a good tone survives)
    def _dict_keys(t):
        return {k.value for d in ast.walk(t) if isinstance(d, ast.Dict)
                for k in d.keys if isinstance(k, ast.Constant)}
    idx_handler_keys = {k.value for h in idx_try.handlers for d in ast.walk(h) if isinstance(d, ast.Dict)
                        for k in d.keys if isinstance(k, ast.Constant)}
    lead_handler_keys = {k.value for h in lead_try.handlers for d in ast.walk(h) if isinstance(d, ast.Dict)
                         for k in d.keys if isinstance(k, ast.Constant)}
    assert "tone_available" in idx_handler_keys and not any(k.startswith("leading") for k in idx_handler_keys)
    assert "leading_state" in lead_handler_keys and not lead_handler_keys & {"tone", "tone_available", "sp500_pct"}
    assert not any(k.startswith("leading") for k in _dict_keys(idx_try))
    # the named cause rides on the index failure only, from the typed exception
    assert 'getattr(_tone_err, "cause_text", None)' in _brief_block()
    assert '_tone_ctx["tone_unread_cause"] = _tone_cause' in _brief_block()
    # today's fallback tone values are kept
    for frag in ('"tone": "flat"', '"sp500_pct": 0.0', '"tone_available": False',
                 '"tone_read_at": _now_et()', '"nasdaq_available": False'):
        assert frag in _brief_block()


def test_the_analysis_and_watchlist_pass_the_live_read_cause():
    assert _APP.count('_an_live_cause = getattr(_an_le, "cause_text", None)') == 1
    assert "live_cause=_an_live_cause" in _APP
    # C4c-0: the 📋 Watchlist page's tone read moved into `_watchlist_card_inputs` (one read for the
    # page, Home's lane and the ready source), so the cause is passed there, and nowhere on the page
    (fn,) = [n for n in ast.walk(shared_tree(ROOT / "app.py"))
             if isinstance(n, ast.FunctionDef) and n.name == "_watchlist_card_inputs"]
    seg = source_segment(_APP, fn)
    assert seg.count('_live_cause = getattr(_le, "cause_text", None)') == 1
    assert "live_cause=_live_cause" in seg
    assert "_wl_live_cause" not in _APP


def test_the_cron_engine_reads_the_trend_through_fetch_read():
    seg = source_segment((ROOT / "stock_analyzer" / "headless_alert_engine.py").read_text(encoding="utf-8"),
                         next(n for n in ast.walk(shared_tree(ROOT / "stock_analyzer" / "headless_alert_engine.py"))
                              if isinstance(n, ast.FunctionDef) and n.name == "_read_trend_state"))
    assert "market_trend_fetch.fetch_read(" in seg and "cause=cause" in seg


def test_index_move_is_a_gate_file_and_the_provider_imports_it_lazily():
    import sys
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/index_move.py" in p._GATE_FILES
    src = (ROOT / "stock_analyzer" / "providers" / "yfinance_provider.py").read_text(encoding="utf-8")
    top = [n for n in ast.parse(src).body if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert "index_move" not in " ".join(ast.dump(n) for n in top)
    # the raise sits AFTER the provider's own try / except (it would swallow it as "error")
    fn = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == "market_indices")
    raises = [n for n in ast.walk(fn) if isinstance(n, ast.Raise)]
    assert len(raises) == 1
    assert not any(isinstance(t, ast.Try) and any(r is x for b in t.body for x in ast.walk(b))
                   for t in ast.walk(fn) for r in raises)


def test_the_antipattern_gate_sees_no_new_constant_comparison_in_app_py():
    # the new app code compares nothing against constants.py; the decision lives in the modules
    for frag in ("MARKET_TONE_BULL_PCT", "MARKET_TONE_BEAR_PCT"):
        assert frag not in _brief_block()


# ═════════════════════ review round 1 (lead): no "held today" over-claim ══════
# The reviewer's blocking finding: before the open a merged time hold returns entries after
# the 9:30 AM ET open (the next 2-day read is two adjacent sessions), so "held today" is false.
# The cause wording names the cause, holds, and states when the move is read again; never
# "today", never "They return" (the trend hold may also bind).

@pytest.mark.parametrize("now, when", [
    (_et(2026, 12, 24, 8, 0), "after the 9:30 AM ET open"),          # pre-open, half day
    (_et(2026, 12, 25, 10, 0), "on Mon Dec 28 after the open"),      # Christmas, closed
    (_et(2026, 12, 24, 17, 0), "on Mon Dec 28 after the open"),      # after the half-day close
])
def test_a_merged_cause_banner_never_says_today_and_states_the_reread(now, when):
    ctx = _unread_ctx(tone_unread_cause=CAUSE_1222, tone_read_at=now)
    held = tf.grow_entry_hold(ctx, now.date(), now)
    assert held["check"] == tf.CHECK_UNREAD and held["cause"] == CAUSE_1222
    b = held["banner"]
    assert "today" not in b.lower().replace("grow today", "")
    assert b.startswith(f"⏸ New picks, ETF picks and adds are held: {CAUSE_1222}, so Grow "
                        "Today can't tell a flat day from a falling one.")
    assert b.endswith(f" The market move is read again {when}.")
    assert "They return" not in b and "once the S&P 500" not in b


def test_an_unmerged_cause_banner_has_no_reread_sentence_and_no_today():
    now = _et(2026, 12, 23, 10, 0)                                   # in session: nothing merged
    held = tf.grow_entry_hold(_unread_ctx(tone_unread_cause=CAUSE_1222, tone_read_at=now),
                              now.date(), now)
    assert "phase" not in held
    assert held["banner"] == (f"⏸ New picks, ETF picks and adds are held: {CAUSE_1222}, so "
                              "Grow Today can't tell a flat day from a falling one.")


def test_the_card_notes_drop_today_and_the_generic_note_is_heads():
    v = tf.tone_card_view(_unread_ctx(tone_unread_cause=CAUSE_1222), _et(2026, 12, 24, 8, 0))
    assert v["note"] == f"{CAUSE_1222}, so new picks, ETF picks and adds are held."
    plain = tf.tone_card_view(_unread_ctx(), _et(2026, 12, 24, 8, 0))["note"]
    assert plain == ("Market move couldn't be read this run — new picks, ETF picks "
                     "and adds are held until it can be.")


def test_the_trend_cause_wording_never_says_today():
    st = th.state_from(None, _NOW_1223, cause=_CAUSE)
    g = th.grow_hold(st)["banner"]
    assert g == (f"⏸ New picks, ETF picks and adds are held: {CAUSE_1222}, so the S&P 500 "
                 f"trend couldn't be read and Grow Today can't tell whether it is "
                 f"{th._HOLD_TEXT}.")
    assert th.also_clause(st) == (f"Also held: the S&P 500 trend couldn't be read "
                                  f"({CAUSE_1222}), so new entries stay held.")
    body = th.banner(st, ["NVDA"])["body"]
    assert CAUSE_1222 in body and "today" not in body.lower()


def test_the_leading_cache_publishes_from_the_market_context_not_grow_today():
    # a held / bear Brief's grow_today carries no leading_sectors key: publishing from it
    # turned "leading read OK" into [] (checked, none leading) on those builds
    src = _APP
    i = src.index('st.session_state["_leading_sectors_cache"] = (')
    seg = src[i:i + 600]
    assert '_market_context.get("leading_sectors")' in seg
    assert '_gt_today.get("leading_sectors")' not in seg

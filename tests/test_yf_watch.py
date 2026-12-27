"""YfBatchDropsTicker C3 (F-353 step 2): the yfinance batch-drop watch.

Covers `stock_analyzer/yf_watch.py` (identity / exception passthrough, classification,
the per-call line cap, in-flight tracking, hourly counters, rollover save off the caller's
thread, synchronous flush), `db.save_yf_watch_hourly`, the `system_health._INVENTORY`
row, and an AST guard that every `<name>.download` reference in app.py, cron_runner.py and
stock_analyzer/** is the second argument of `yf_watch.watched("<site>", ...)`.
The AST trees come from `tests._ast_cache.shared_tree` inside the test functions only.
"""
from __future__ import annotations

import ast
import pathlib
import re
import threading
from datetime import datetime

import pandas as pd
import pytest

from stock_analyzer import db, market_time, yf_watch
from tests._ast_cache import shared_tree

pytestmark = [pytest.mark.fast, pytest.mark.xdist_group(name="yf_watch")]

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_NAN = float("nan")

SITES_17 = {
    "sector_returns", "factor_etfs", "scorecard_ohlc", "monthly_spy", "benchmark_mirror",
    "macro_regime", "cross_asset", "market_trend", "historical_close", "market_indices",
    "live_prices", "scanner_sectors", "scanner_movers", "stress_drawdowns",
    "stress_window", "ticker_liveness",
    "research_report",   # A8 C2-3: the 📄 Full report's move-table frames (display only, not a decision site)
}


def _et(h=9, m=30, d=21):
    return market_time.ET.localize(datetime(2026, 12, d, h, m))


class _Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def yw():
    """yf_watch reset with a fixed clock and a capturing save_fn."""
    saved: list = []
    clock = _Clock(_et())
    yf_watch._reset_for_tests(now_fn=clock, save_fn=lambda rows: saved.extend(rows) or True)
    ns = type("NS", (), {})()
    ns.saved, ns.clock = saved, clock
    yield ns
    _join_savers()
    yf_watch._reset_for_tests()


def _join_savers():
    for t in threading.enumerate():
        if t.name == "yf-watch-save":
            t.join(5)


def _idx(n=3):
    return pd.date_range("2026-12-14", periods=n)


def _mi(cols: dict, field_first=False):
    """MultiIndex Close frame from {ticker: [values]}; (ticker, field) like group_by="ticker"."""
    data = {}
    for t, vals in cols.items():
        data[("Close", t) if field_first else (t, "Close")] = vals
        data[("Open", t) if field_first else (t, "Open")] = [1.0] * len(vals)
    return pd.DataFrame(data, index=_idx(len(next(iter(cols.values())))))


def _run(site, frame, *args, **kwargs):
    return yf_watch.watched(site, lambda *a, **k: frame)(*args, **kwargs)


def _rows(yw, site=None):
    yf_watch.flush()
    return [r for r in yw.saved if site is None or r["site"] == site]


def _row(yw, site="s"):
    rows = _rows(yw, site)
    assert len(rows) == 1
    return rows[0]


# ── identity and exceptions ─────────────────────────────────────────────────
def test_returns_the_very_same_object(yw):
    frame = _mi({"AAA": [1.0, 2.0, 3.0]})
    assert _run("s", frame, ["AAA"]) is frame
    sentinel = object()
    assert yf_watch.watched("s", lambda *a, **k: sentinel)("X") is sentinel
    assert yf_watch.watched("s", lambda *a, **k: None)("X") is None


def test_passes_args_and_kwargs_through(yw):
    seen = {}

    def fn(*a, **k):
        seen["a"], seen["k"] = a, k
        return None
    yf_watch.watched("s", fn)(["A"], period="2d", progress=False)
    assert seen == {"a": (["A"],), "k": {"period": "2d", "progress": False}}


def test_reraises_the_same_exception_instance_and_counts_raised(yw):
    boom = RuntimeError("429")

    def fn(*a, **k):
        raise boom
    with pytest.raises(RuntimeError) as ei:
        yf_watch.watched("s", fn)(["AAA"])
    assert ei.value is boom
    r = _row(yw)
    assert r["calls"] == 1 and r["raised"] == 1 and r["drop_calls"] == 0
    assert r["outage_calls"] == 0 and r["isolated_calls"] == 0


def test_an_inspection_that_raises_is_swallowed(yw, monkeypatch):
    def bad(*a, **k):
        raise ValueError("inspection bug")
    monkeypatch.setattr(yf_watch, "_classify", bad)
    frame = _mi({"AAA": [1.0, 2.0, 3.0]})
    assert _run("s", frame, ["AAA"]) is frame
    assert _row(yw)["calls"] == 1


def test_a_print_that_raises_is_swallowed(yw, monkeypatch):
    def bad_print(*a, **k):
        raise OSError("stdout closed")
    monkeypatch.setattr(yf_watch, "print", bad_print, raising=False)
    frame = _mi({"AAA": [_NAN, _NAN, _NAN]})
    assert _run("s", frame, ["AAA"]) is frame
    yf_watch.flush()          # prints [yf-calls] too: must not raise


def test_never_raises_when_the_clock_fails(yw):
    yw.clock.now = None       # now.strftime -> AttributeError inside the bookkeeping
    frame = _mi({"AAA": [1.0, 2.0, 3.0]})
    assert _run("s", frame, ["AAA"]) is frame


# ── classification ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("field_first", [False, True])
def test_each_kind_for_a_multiindex_frame(yw, capsys, field_first):
    frame = _mi({"OK": [1.0, 2.0, 3.0], "NAN": [_NAN] * 3, "STALE": [1.0, 2.0, _NAN]},
                field_first=field_first)
    _run("s", frame, ["OK", "NAN", "STALE", "GONE"], group_by="ticker")
    r = _row(yw)
    assert (r["absent"], r["all_nan"], r["stale"]) == (1, 1, 1)
    assert r["tickers_req"] == 4 and r["drop_calls"] == 1
    # stale is counted by kind and shown in the lines, but it is not a drop.
    assert r["dropped_tickers"] == {"GONE": 1, "NAN": 1}
    assert r["isolated_sets"] == {} and r["outage_calls"] == 1
    out = capsys.readouterr().out
    assert "[yf-drop] site=s ticker=GONE kind=absent req=4 dropped=2" in out
    assert "ticker=NAN kind=all_nan" in out and "ticker=STALE kind=stale" in out
    assert "ticker=OK" not in out


def test_a_healthy_frame_logs_nothing_and_drops_nothing(yw, capsys):
    _run("s", _mi({"A": [1.0, 2.0, 3.0], "B": [1.0, 2.0, 3.0]}), ["A", "B"])
    assert "[yf-drop]" not in capsys.readouterr().out
    r = _row(yw)
    assert r["calls"] == 1 and r["drop_calls"] == 0 and r["dropped_tickers"] == {}


def test_a_nan_in_the_middle_is_not_stale(yw):
    _run("s", _mi({"A": [1.0, _NAN, 3.0]}), ["A"])
    assert _row(yw)["stale"] == 0


def test_flat_single_ticker_kinds(yw):
    healthy = pd.DataFrame({"Close": [1.0, 2.0, 3.0]}, index=_idx())
    allnan = pd.DataFrame({"Close": [_NAN] * 3}, index=_idx())
    noclose = pd.DataFrame({"Open": [1.0, 2.0, 3.0]}, index=_idx())
    stale = pd.DataFrame({"Close": [1.0, 2.0, _NAN]}, index=_idx())
    for f in (healthy, allnan, noclose, stale):
        _run("s", f, "AAA")
    r = _row(yw)
    assert r["calls"] == 4 and r["all_nan"] == 2 and r["stale"] == 1 and r["absent"] == 0
    assert r["dropped_tickers"] == {}              # single-ticker drops: not in the map
    assert r["drop_calls"] == 2 and r["outage_calls"] == 2   # the stale call is not a drop


@pytest.mark.parametrize("args,kwargs", [
    ((["aaa", "bbb", "ccc"],), {}),
    (("aaa bbb,ccc",), {}),
    (("aaa, bbb  ccc",), {}),
    ((), {"tickers": ("AAA", "BBB", "CCC")}),
    ((), {"tickers": "AAA BBB CCC"}),
])
def test_requested_tickers_from_strings_lists_and_the_tickers_kwarg(yw, args, kwargs):
    _run("s", _mi({"AAA": [1.0, 2.0, 3.0], "BBB": [1.0, 2.0, 3.0]}), *args, **kwargs)
    r = _row(yw)
    assert r["tickers_req"] == 3 and r["absent"] == 1
    assert r["dropped_tickers"] == {"CCC": 1}


def test_batch_empty_none_and_no_rows(yw, capsys):
    _run("s", None, ["A", "B"])
    _run("s", pd.DataFrame(), ["A", "B"])
    r = _row(yw)
    assert r["calls"] == 2 and r["batch_empty"] == 2 and r["outage_calls"] == 2
    assert r["drop_calls"] == 0 and r["isolated_calls"] == 0 and r["tickers_req"] == 4
    out = capsys.readouterr().out
    assert out.count("kind=batch_empty") == 2


def test_isolated_versus_outage_boundaries(yw):
    ok = [1.0, 2.0, 3.0]
    # 4 requested: 1 dropped -> isolated; 2 dropped (== half) -> outage.
    _run("s", _mi({"A": ok, "B": ok, "C": ok, "D": [_NAN] * 3}), ["A", "B", "C", "D"])
    _run("s", _mi({"A": ok, "B": ok, "C": [_NAN] * 3, "D": [_NAN] * 3}), ["A", "B", "C", "D"])
    # 5 requested: 2 dropped (< half) -> isolated; 3 dropped -> outage.
    five = {"A": ok, "B": ok, "C": ok, "D": ok, "E": ok}
    _run("s", _mi({**five, "D": [_NAN] * 3, "E": [_NAN] * 3}), list(five))
    _run("s", _mi({**five, "C": [_NAN] * 3, "D": [_NAN] * 3, "E": [_NAN] * 3}), list(five))
    # healthy call: not a drop call.
    _run("s", _mi(five), list(five))
    r = _row(yw)
    assert r["calls"] == 5 and r["drop_calls"] == 4
    assert r["isolated_calls"] == 2 and r["outage_calls"] == 2


def test_dropped_tickers_cap_at_100_keys_then_more(yw):
    names = [f"T{i:03d}" for i in range(105)]
    _run("s", _mi({"OK": [1.0, 2.0, 3.0]}), ["OK"] + names)
    _run("s", _mi({"OK": [1.0, 2.0, 3.0]}), ["OK", "T000", "T104"])
    r = _row(yw)
    dt = r["dropped_tickers"]
    assert len([k for k in dt if k != "+more"]) == 100
    assert dt["T000"] == 2           # an already-held key keeps counting past the cap
    assert dt["+more"] == 5 + 1      # 5 new beyond the cap in call 1, T104 again in call 2
    assert "T104" not in dt


# ── the per-call line cap ───────────────────────────────────────────────────
def test_at_most_25_drop_lines_then_one_more_line(yw, capsys):
    assert yf_watch._MAX_DROP_LINES_PER_CALL == 25
    names = [f"T{i:02d}" for i in range(40)]
    _run("s", _mi({"OK": [1.0, 2.0, 3.0]}), ["OK"] + names)
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("[yf-drop]")]
    assert len(lines) == 26
    assert lines[-1].startswith("[yf-drop] site=s ticker=+15 kind=more ")
    assert all("kind=absent" in ln for ln in lines[:25])


def test_drop_line_shape_is_ascii_and_complete(yw, capsys):
    _run("s", _mi({"OK": [1.0, 2.0, 3.0]}), ["OK", "BAD\u00e9"])
    line = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("[yf-drop]"))
    assert line.isascii()
    assert re.fullmatch(
        r"\[yf-drop\] site=s ticker=BAD\?\S* kind=absent req=2 dropped=1 inflight=1 "
        r"yf_lock_busy=[01?] ms=\d+ at=2026-12-21T09:30:00-05:00", line), line


# ── in-flight tracking ──────────────────────────────────────────────────────
def test_inflight_is_two_with_two_concurrent_downloads(yw, capsys):
    entered = threading.Semaphore(0)
    go = threading.Event()
    frame = _mi({"A": [_NAN] * 3})

    def dl(*a, **k):
        entered.release()
        assert go.wait(10)
        return frame
    w = yf_watch.watched("s", dl)
    threads = [threading.Thread(target=w, args=(["A"],)) for _ in range(2)]
    for t in threads:
        t.start()
    assert entered.acquire(timeout=10) and entered.acquire(timeout=10)
    go.set()
    for t in threads:
        t.join(10)
    out = capsys.readouterr().out
    assert out.count("inflight=2") == 2
    assert _row(yw)["inflight_max"] == 2
    assert yf_watch._active == {}


def test_a_sequential_call_has_inflight_one_and_the_active_set_drains(yw):
    _run("s", _mi({"A": [1.0, 2.0, 3.0]}), ["A"])
    assert _row(yw)["inflight_max"] == 1
    assert yf_watch._active == {}


def test_a_raising_download_still_leaves_the_active_set(yw):
    def fn(*a, **k):
        raise ValueError("x")
    with pytest.raises(ValueError):
        yf_watch.watched("s", fn)(["A"])
    assert yf_watch._active == {}


# ── hourly buckets, rollover, flush ─────────────────────────────────────────
def test_bucket_rollover_saves_the_finished_hour_off_the_callers_thread(yw, capsys):
    gate = threading.Event()
    seen = {}

    def slow_save(rows):
        seen["thread"] = threading.current_thread().name
        gate.wait(10)
        seen["rows"] = rows
        return True
    yf_watch._reset_for_tests(now_fn=yw.clock, save_fn=slow_save)
    yw.clock.now = _et(9, 59)
    frame = _mi({"A": [1.0, 2.0, 3.0]})
    _run("s", frame, ["A"])
    assert "rows" not in seen
    yw.clock.now = _et(10, 0)
    # The closure returns while the save is still blocked: the save is not on this thread.
    assert _run("s", frame, ["A"]) is frame
    assert "rows" not in seen
    gate.set()
    _join_savers()
    assert seen["thread"] == "yf-watch-save"
    r, = seen["rows"]
    assert r["hour_label"] == "2026-12-21T09-0500" and r["calls"] == 1
    assert r["hour_start"].startswith("2026-12-21T09:00:00")
    out = capsys.readouterr().out
    assert "[yf-calls] hour=2026-12-21T09-0500 site=s calls=1 raised=0 batch_empty=0 req=1 absent=0 all_nan=0 stale=0" in out


def test_calls_in_one_hour_do_not_roll_over(yw):
    frame = _mi({"A": [1.0, 2.0, 3.0]})
    _run("s", frame, ["A"])
    yw.clock.now = _et(9, 59)
    _run("s", frame, ["A"])
    _join_savers()
    assert yw.saved == []
    assert _row(yw)["calls"] == 2


def test_rollover_publishes_every_site_of_the_finished_hour_only(yw):
    frame = _mi({"A": [1.0, 2.0, 3.0]})
    _run("s1", frame, ["A"])
    _run("s2", frame, ["A"])
    yw.clock.now = _et(10, 5)
    _run("s1", frame, ["A"])
    _join_savers()
    assert sorted(r["site"] for r in yw.saved) == ["s1", "s2"]
    assert {r["hour_label"] for r in yw.saved} == {"2026-12-21T09-0500"}
    yw.saved.clear()
    yf_watch.flush()          # the new hour's row is still held until flush
    assert [(r["site"], r["hour_label"]) for r in yw.saved] == [("s1", "2026-12-21T10-0500")]


def test_dst_fall_back_hours_get_distinct_labels(yw):
    first = market_time.ET.localize(datetime(2026, 11, 1, 1, 30), is_dst=True)
    second = market_time.ET.localize(datetime(2026, 11, 1, 1, 30), is_dst=False)
    assert first.strftime("%Y-%m-%dT%H%z") != second.strftime("%Y-%m-%dT%H%z")
    frame = _mi({"A": [1.0, 2.0, 3.0]})
    yw.clock.now = first
    _run("s", frame, ["A"])
    yw.clock.now = second
    _run("s", frame, ["A"])
    _join_savers()
    assert [r["hour_label"] for r in yw.saved] == ["2026-11-01T01-0400"]


def test_flush_saves_synchronously_and_prints_calls_lines(yw, capsys):
    threads = []

    def save(rows):
        threads.append(threading.current_thread())
        yw.saved.extend(rows)
        return True
    yf_watch._reset_for_tests(now_fn=yw.clock, save_fn=save)
    _run("s", _mi({"A": [1.0, 2.0, 3.0]}), ["A"])
    yf_watch.flush()
    assert len(yw.saved) == 1                       # saved before flush() returned
    assert threads == [threading.current_thread()]  # on the caller's thread
    assert "[yf-calls] hour=2026-12-21T09-0500 site=s calls=1" in capsys.readouterr().out
    yw.saved.clear()
    yf_watch.flush()                                # nothing held: nothing saved
    assert yw.saved == []


def test_a_false_save_is_logged_and_swallowed(yw, capsys):
    yf_watch._reset_for_tests(now_fn=yw.clock, save_fn=lambda rows: False)
    _run("s", _mi({"A": [1.0, 2.0, 3.0]}), ["A"])
    yf_watch.flush()
    assert "[yf-watch] save FAILED" in capsys.readouterr().out


def test_a_raising_save_is_logged_and_swallowed_on_both_paths(yw, capsys):
    def bad(rows):
        raise RuntimeError("table missing")
    yf_watch._reset_for_tests(now_fn=yw.clock, save_fn=bad)
    frame = _mi({"A": [1.0, 2.0, 3.0]})
    _run("s", frame, ["A"])
    yf_watch.flush()
    assert capsys.readouterr().out.count("[yf-watch] save FAILED") == 1
    _run("s", frame, ["A"])
    yw.clock.now = _et(10, 1)
    assert _run("s", frame, ["A"]) is frame          # rollover save on the thread
    _join_savers()
    assert "[yf-watch] save FAILED" in capsys.readouterr().out


def test_a_save_failure_never_changes_the_callers_result(yw):
    yf_watch._reset_for_tests(now_fn=yw.clock, save_fn=lambda rows: 1 / 0)
    frame = _mi({"A": [1.0, 2.0, 3.0]})
    _run("s", frame, ["A"])
    yw.clock.now = _et(11, 0)
    assert _run("s", frame, ["A"]) is frame
    _join_savers()


# ── B1 / B2 / B3: what counts as a drop, isolated sets, eligible calls ─────
def test_a_stale_only_call_is_not_a_drop_isolated_or_outage(yw, capsys):
    ok = [1.0, 2.0, 3.0]
    _run("s", _mi({"A": [1.0, 2.0, _NAN], "B": ok, "C": ok}), ["A", "B", "C"])
    r = _row(yw)
    assert r["stale"] == 1 and r["absent"] == 0 and r["all_nan"] == 0
    assert r["drop_calls"] == 0 and r["isolated_calls"] == 0 and r["outage_calls"] == 0
    assert r["dropped_tickers"] == {} and r["isolated_sets"] == {}
    assert r["eligible_calls"] == 1
    out = capsys.readouterr().out
    assert "[yf-drop] site=s ticker=A kind=stale req=3 dropped=0 " in out


@pytest.mark.parametrize("req_n,n_drop,kind", [
    (2, 1, "isolated"), (2, 2, "outage"), (3, 1, "isolated"), (3, 2, "outage"),
    (4, 1, "isolated"), (4, 2, "outage"), (5, 2, "isolated"), (5, 3, "outage"),
    (1, 1, "outage"), (3, 3, "outage"),
])
def test_isolated_outage_boundaries(yw, req_n, n_drop, kind):
    names = [f"T{i}" for i in range(req_n)]
    ok = [1.0, 2.0, 3.0]
    cols = {t: (ok if i >= n_drop else [_NAN] * 3) for i, t in enumerate(names)}
    cols["KEEP"] = ok                      # keeps a Close level in the frame
    _run("s", _mi(cols), names)
    r = _row(yw)
    assert r["drop_calls"] == 1
    assert (r["isolated_calls"], r["outage_calls"]) == ((1, 0) if kind == "isolated" else (0, 1))
    if kind == "isolated":
        assert r["isolated_sets"] == {",".join(sorted(names[:n_drop])): 1}
    else:
        assert r["isolated_sets"] == {}


def test_isolated_sets_are_sorted_joined_and_counted_per_exact_set(yw):
    ok = [1.0, 2.0, 3.0]
    five = ["A", "B", "C", "D", "E"]

    def call(drop):
        _run("s", _mi({t: ([_NAN] * 3 if t in drop else ok) for t in five}), five)
    call({"E"})
    call({"E"})
    call({"E", "B"})
    call({"B", "E"})
    r = _row(yw)
    assert r["isolated_sets"] == {"E": 2, "B,E": 2}
    assert r["isolated_calls"] == 4 and r["dropped_tickers"] == {"E": 4, "B": 2}


def test_isolated_sets_cap_at_100_keys_then_more(yw):
    ok = [1.0, 2.0, 3.0]
    for i in range(105):
        t = f"X{i:03d}"
        _run("s", _mi({"A": ok, "B": ok, t: [_NAN] * 3}), ["A", "B", t])
    r = _row(yw)
    sets = r["isolated_sets"]
    assert len([k for k in sets if k != "+more"]) == 100 and sets["+more"] == 5
    assert r["isolated_calls"] == 105


def test_eligible_calls_need_two_requested_and_a_non_empty_frame(yw):
    ok = [1.0, 2.0, 3.0]
    _run("s", _mi({"A": ok}), ["A"])                           # 1 requested: no
    _run("s", _mi({"A": ok, "B": ok}), ["A", "B"])             # yes
    _run("s", _mi({"A": [1.0, 2.0, _NAN], "B": ok}), ["A", "B"])   # stale-only: yes
    _run("s", None, ["A", "B"])                                # empty batch: no
    _run("s", pd.DataFrame(), ["A", "B"])                      # no rows: no
    with pytest.raises(RuntimeError):
        yf_watch.watched("s", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))(["A", "B"])
    r = _row(yw)
    assert r["calls"] == 6 and r["eligible_calls"] == 2


def test_a_single_ticker_drop_is_not_in_dropped_tickers_or_eligible_calls(yw):
    _run("s", _mi({"A": [_NAN] * 3}), ["A"])
    r = _row(yw)
    assert r["drop_calls"] == 1 and r["outage_calls"] == 1 and r["all_nan"] == 1
    assert r["dropped_tickers"] == {} and r["eligible_calls"] == 0
    assert r["isolated_calls"] == 0 and r["isolated_sets"] == {}


def test_the_save_thread_is_registered_before_it_starts(yw):
    seen = []
    orig = threading.Thread.start

    def spy(self):
        if self.name == "yf-watch-save":
            seen.append(self in yf_watch._save_threads)
        return orig(self)
    frame = _mi({"A": [1.0, 2.0, 3.0]})
    yw.clock.now = _et(9, 10)
    _run("s", frame, ["A"])
    yw.clock.now = _et(10, 10)
    import unittest.mock as _m
    with _m.patch.object(threading.Thread, "start", spy):
        _run("s", frame, ["A"])
    _join_savers()
    assert seen == [True]


def test_pd_na_on_the_last_bar_reads_as_stale_not_an_error(yw):
    frame = pd.DataFrame({("A", "Close"): pd.Series([1.0, 2.0, pd.NA], dtype=object, index=_idx()),
                          ("B", "Close"): [1.0, 2.0, 3.0]}, index=_idx())
    _run("s", frame, ["A", "B"])
    flat = pd.DataFrame({"Close": pd.Series([1.0, 2.0, pd.NA], dtype=object, index=_idx())}, index=_idx())
    _run("s", flat, "C")
    r = _row(yw)
    assert r["stale"] == 2 and r["drop_calls"] == 0


# ── rollover race, flush waits for saves, stale in-flight entries ───────────
def test_a_straggler_from_an_earlier_hour_counts_into_the_current_bucket(yw):
    frame = _mi({"A": [1.0, 2.0, 3.0]})
    yw.clock.now = _et(10, 0)
    _run("s", frame, ["A"])
    yw.clock.now = _et(11, 0)
    _run("s", frame, ["A"])                    # rolls 10:00 over
    _join_savers()
    assert [(r["hour_label"], r["calls"]) for r in yw.saved] == [("2026-12-21T10-0500", 1)]
    yw.clock.now = _et(10, 30)                 # a straggler that finished late
    _run("s", frame, ["A"])
    _join_savers()
    assert len(yw.saved) == 1                  # no republish of 10:00, no second rollover
    yf_watch.flush()
    assert [(r["hour_label"], r["calls"]) for r in yw.saved] == [
        ("2026-12-21T10-0500", 1), ("2026-12-21T11-0500", 2)]   # nothing lost


def test_the_clock_is_read_inside_the_state_lock():
    tree = shared_tree(_ROOT / "stock_analyzer" / "yf_watch.py")
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_record")
    w = next(n for n in ast.walk(fn) if isinstance(n, ast.With))
    assert any(isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == "_now_fn"
               for c in ast.walk(w))
    assert not any(isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                   and c.func.id == "_now_fn"
                   for stmt in fn.body if stmt is not w for c in ast.walk(stmt))


def test_flush_waits_for_a_slow_rollover_save(yw):
    import time as _t
    done = []

    def slow(rows):
        _t.sleep(0.4)
        done.extend(rows)
        return True
    yf_watch._reset_for_tests(now_fn=yw.clock, save_fn=slow)
    frame = _mi({"A": [1.0, 2.0, 3.0]})
    yw.clock.now = _et(9, 10)
    _run("s", frame, ["A"])
    yw.clock.now = _et(10, 10)
    _run("s", frame, ["A"])                    # starts the slow thread for 09:00
    assert done == []
    yf_watch.flush()                           # saves 10:00 itself, then waits for 09:00
    assert sorted(r["hour_label"] for r in done) == ["2026-12-21T09-0500", "2026-12-21T10-0500"]
    assert yf_watch._FLUSH_JOIN_TIMEOUT_SEC > 0


def test_an_abandoned_inflight_entry_is_ignored_and_pruned(yw, monkeypatch):
    from stock_analyzer.constants import DATA_YF_REQUEST_TIMEOUT_SEC as T
    t = {"now": 1000.0}
    monkeypatch.setattr(yf_watch, "_monotonic", lambda: t["now"])
    first = yf_watch._enter()
    t["now"] += 1
    second = yf_watch._enter()                 # concurrent: both see 2
    assert yf_watch._active[first[0]][1] == 2 and yf_watch._active[second[0]][1] == 2
    t["now"] += T                              # first is now older than the timeout
    third = yf_watch._enter()
    assert first[0] not in yf_watch._active    # pruned
    assert yf_watch._active[third[0]][1] == 2  # sees second only
    assert yf_watch._leave(first) == 1         # a pruned call still leaves cleanly
    for c in (second, third):
        yf_watch._leave(c)
    assert yf_watch._active == {}


# ── row shape ───────────────────────────────────────────────────────────────
def _ddl_columns():
    text = (_ROOT / "docs" / "sql" / "yf-watch-hourly.sql").read_text(encoding="utf-8")
    body = text.split("CREATE TABLE IF NOT EXISTS public.yf_watch_hourly (", 1)[1]
    body = body.split("    CONSTRAINT", 1)[0]
    cols = set(re.findall(r"^\s{4}([a-z_]+)\s+[A-Z]", body, flags=re.M))
    # AMENDMENT B2: the ALTER TABLE ... ADD COLUMN IF NOT EXISTS columns.
    return cols | set(re.findall(r"ADD COLUMN IF NOT EXISTS\s+([a-z_]+)", text))


def test_row_keys_equal_the_ddl_columns_minus_id_and_created_at(yw):
    _run("s", _mi({"A": [1.0, 2.0, 3.0]}), ["A"])
    r = _row(yw)
    assert set(r) == _ddl_columns() - {"id", "created_at"}


def test_row_identity_fields(yw, monkeypatch):
    monkeypatch.setenv("RAILWAY_SERVICE_NAME", "cron-scan")
    _run("s", _mi({"A": [1.0, 2.0, 3.0]}), ["A"])
    r = _row(yw)
    assert r["service"] == "cron-scan"
    assert r["hour_label"] == "2026-12-21T09-0500"
    assert re.fullmatch(r"2026-12-21T09:00:00-05:00", r["hour_start"])
    assert r["site"] == "s"
    monkeypatch.delenv("RAILWAY_SERVICE_NAME")
    yw.saved.clear()
    _run("s", _mi({"A": [1.0, 2.0, 3.0]}), ["A"])
    assert _row(yw)["service"] == "local"


def test_proc_started_at_is_stable_within_a_process_and_et_aware(yw):
    frame = _mi({"A": [1.0, 2.0, 3.0]})
    _run("s", frame, ["A"])
    first = _row(yw)["proc_started_at"]
    yw.saved.clear()
    yw.clock.now = _et(14, 0)
    _run("s", frame, ["A"])
    second = _row(yw)["proc_started_at"]
    assert first == second == yf_watch._PROC_STARTED_AT.isoformat()
    assert yf_watch._PROC_STARTED_AT.tzinfo is not None


def test_counts_are_plain_ints_and_dropped_tickers_a_dict(yw):
    _run("s", _mi({"A": [_NAN] * 3, "B": [1.0, 2.0, 3.0]}), ["A", "B", "C"])
    r = _row(yw)
    assert all(type(r[k]) is int for k in yf_watch._INT_FIELDS)
    assert isinstance(r["dropped_tickers"], dict)


# ── db.save_yf_watch_hourly ─────────────────────────────────────────────────
class _Q:
    def __init__(self, c):
        self.c = c

    def upsert(self, records, **kwargs):
        self.c.calls.append((records, kwargs))
        return self

    def execute(self):
        if self.c.raises:
            raise RuntimeError("table missing")
        return object()


class _Client:
    def __init__(self, raises=False):
        self.calls, self.raises = [], raises

    def table(self, name):
        assert name == "yf_watch_hourly"
        return _Q(self)


@pytest.fixture
def client(monkeypatch):
    c = _Client()
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "_client", lambda: c)
    return c


def _good(yw):
    _run("s", _mi({"A": [_NAN] * 3, "B": [1.0, 2.0, 3.0]}), ["A", "B", "C"])
    return _rows(yw)


def test_save_upserts_with_the_unique_key_and_ignore_duplicates(yw, client):
    rows = _good(yw)
    assert db.save_yf_watch_hourly(rows) is True
    (records, kwargs), = client.calls
    assert kwargs == {"on_conflict": "service,site,hour_label,proc_started_at",
                      "ignore_duplicates": True}
    r, = records
    assert set(r) == _ddl_columns() - {"id", "created_at"}
    assert r["site"] == "s" and r["calls"] == 1 and r["dropped_tickers"] == {"A": 1, "C": 1}


def test_save_readonly_no_db_and_empty_are_false_and_never_call_the_client(yw, monkeypatch, client):
    rows = _good(yw)
    monkeypatch.setattr(db, "is_readonly", lambda: True)
    assert db.save_yf_watch_hourly(rows) is False
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "has_db", lambda: False)
    assert db.save_yf_watch_hourly(rows) is False
    monkeypatch.setattr(db, "has_db", lambda: True)
    assert db.save_yf_watch_hourly([]) is False
    assert db.save_yf_watch_hourly(None) is False
    assert client.calls == []


def test_save_drops_bad_rows_and_coerces_counts(yw, client):
    good = _good(yw)[0]
    bad = [{**good, "site": ""}, {**good, "hour_label": None}, {**good, "service": ""},
           {**good, "hour_start": None}, {**good, "proc_started_at": ""}, "x", None]
    assert db.save_yf_watch_hourly(bad) is False
    assert client.calls == []
    odd = {**good, "calls": -3, "raised": True, "absent": "2", "dropped_tickers": "nope"}
    assert db.save_yf_watch_hourly(bad + [odd]) is True
    rec, = client.calls[0][0]
    assert rec["calls"] == 0 and rec["raised"] == 0 and rec["absent"] == 0
    assert rec["dropped_tickers"] == {}


def test_a_failed_save_returns_false_records_the_error_and_never_raises(yw, monkeypatch):
    c = _Client(raises=True)
    errs = []
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "_client", lambda: c)
    monkeypatch.setattr(db, "_record_db_error", lambda m: errs.append(m))
    assert db.save_yf_watch_hourly(_good(yw)) is False
    assert len(c.calls) == 1 and errs and errs[0].startswith("yf_watch_hourly_write:")


def test_the_writer_has_no_plain_insert_path():
    tree = shared_tree(_ROOT / "stock_analyzer" / "db.py")
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "save_yf_watch_hourly")
    attrs = {c.func.attr for c in ast.walk(fn)
             if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)}
    assert "insert" not in attrs and "upsert" in attrs


def test_save_maps_isolated_sets_and_eligible_calls(yw, client):
    good = _good(yw)[0]
    row = {**good, "eligible_calls": 7,
           "isolated_sets": {"A,B": 2, 3: 1, "neg": -1, "flt": 1.5, "bool": True, "+more": 4},
           "dropped_tickers": {"A": 2, "x": "bad"}}
    assert db.save_yf_watch_hourly([row]) is True
    rec, = client.calls[0][0]
    assert rec["eligible_calls"] == 7
    assert rec["isolated_sets"] == {"A,B": 2, "3": 1, "+more": 4}
    assert rec["dropped_tickers"] == {"A": 2}
    assert db.save_yf_watch_hourly([{**good, "eligible_calls": -1, "isolated_sets": [1]}]) is True
    rec2, = client.calls[1][0]
    assert rec2["eligible_calls"] == 0 and rec2["isolated_sets"] == {}


def test_the_default_save_goes_through_db_lazily(yw, monkeypatch):
    got = []
    monkeypatch.setattr(db, "save_yf_watch_hourly", lambda rows: got.append(rows) or True)
    yf_watch._reset_for_tests(now_fn=yw.clock)        # default save_fn
    _run("s", _mi({"A": [1.0, 2.0, 3.0]}), ["A"])
    yf_watch.flush()
    assert len(got) == 1 and got[0][0]["site"] == "s"


def test_yf_watch_imports_db_only_inside_the_save_function():
    tree = shared_tree(_ROOT / "stock_analyzer" / "yf_watch.py")
    top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    names = {a.name for n in top for a in n.names} | {getattr(n, "module", "") or "" for n in top}
    assert "db" not in names and "stock_analyzer.db" not in names


# ── the inventory ───────────────────────────────────────────────────────────
def test_the_table_is_in_the_system_health_inventory():
    from stock_analyzer import system_health as sh
    st = [s for s in sh._INVENTORY if s.table == "yf_watch_hourly"]
    assert len(st) == 1
    assert st[0].unconditional is False and st[0].cadence == "daily"
    assert st[0].lane == "premarket" and st[0].label == "Yahoo batch-drop measurement"


# ── AST guard: every .download is wrapped, 17 unique sites (16 + A8 C2-3's research_report) ──────────────────
def _py_files():
    files = [_ROOT / "app.py", _ROOT / "cron_runner.py"]
    for p in sorted((_ROOT / "stock_analyzer").rglob("*.py")):
        files.append(p)
    return files


def _is_watched_call(node):
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "watched" and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "yf_watch")


def _scan(tree):
    """(sites, unwrapped): the yf_watch.watched site names in `tree`, and every other way
    of reaching yfinance's download -- an unwrapped `<x>.download` attribute, a
    `from yfinance import download` (any alias), or getattr(<x>, "download")."""
    sites, wrapped, bad = [], set(), []
    for node in ast.walk(tree):
        if _is_watched_call(node):
            assert len(node.args) == 2 and not node.keywords, node.lineno
            name, fn = node.args
            assert isinstance(name, ast.Constant) and isinstance(name.value, str)
            sites.append(name.value)
            if isinstance(fn, ast.Attribute) and fn.attr == "download":
                wrapped.add(id(fn))
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "download" \
                and id(node) not in wrapped:
            bad.append(f"line {node.lineno}: .download")
        elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "yfinance" \
                and any(a.name == "download" for a in node.names):
            bad.append(f"line {node.lineno}: from yfinance import download")
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
              and node.func.id == "getattr" and len(node.args) >= 2
              and isinstance(node.args[1], ast.Constant) and node.args[1].value == "download"):
            bad.append(f"line {node.lineno}: getattr(..., 'download')")
    return sites, bad


def test_every_download_reference_is_wrapped_and_the_17_sites_are_exact():
    sites, unwrapped = [], []
    for path in _py_files():
        if path.name != "app.py":
            text = path.read_text(encoding="utf-8-sig")
            if ".download" not in text and "import download" not in text \
                    and "\"download\"" not in text and "'download'" not in text:
                continue
        found, bad = _scan(shared_tree(path))
        sites += found
        unwrapped += [f"{path.name}: {b}" for b in bad]
    assert unwrapped == [], f"unwrapped yfinance download reference(s): {unwrapped}"
    assert len(sites) == len(set(sites)) == 17, sorted(sites)
    assert set(sites) == SITES_17


def test_the_guard_flags_every_unwrapped_form():
    ok = ast.parse('yf_watch.watched("a", yf.download)(1)\n')
    assert _scan(ok) == (["a"], [])
    for src in ("yf.download(1)\n",
                "_retry(yf.download, 1)\n",
                "from yfinance import download\n",
                "from yfinance import download as dl\n",
                "from yfinance.multi import download\n",
                'getattr(yf, "download")(1)\n',
                'yf_watch.watched("a", other)(yf.download)\n'):
        assert _scan(ast.parse(src))[1], src
    # an 18th wrapped site would break the exact-17 assertion above (names unique and exact)
    assert _scan(ast.parse('yf_watch.watched("eighteen", yf.download)(1)\n'))[0] == ["eighteen"]


def test_cron_main_finally_flushes_after_the_llm_health_flush_and_before_the_disarm():
    tree = shared_tree(_ROOT / "cron_runner.py")
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")

    def calls(body, name, owner=None):
        out = []
        for c in ast.walk(ast.Module(body=body, type_ignores=[])):
            if isinstance(c, ast.Call):
                f = c.func
                if isinstance(f, ast.Attribute) and f.attr == name and (
                        owner is None or (isinstance(f.value, ast.Name) and f.value.id == owner)):
                    out.append(c)
                elif isinstance(f, ast.Name) and f.id == name and owner is None:
                    out.append(c)
        return out
    tries = [n for n in ast.walk(main) if isinstance(n, ast.Try) and n.finalbody
             and calls(n.finalbody, "_disarm_sigterm")]
    assert len(tries) == 1
    final = tries[0].finalbody
    flush = calls(final, "flush", "yf_watch")
    assert len(flush) == 1
    assert calls(final, "_flush_llm_health")[0].lineno < flush[0].lineno
    assert flush[0].lineno < calls(final, "_disarm_sigterm")[0].lineno
    # in its own try that swallows Exception
    own = [t for t in ast.walk(ast.Module(body=final, type_ignores=[]))
           if isinstance(t, ast.Try) and calls(t.body, "flush", "yf_watch")]
    assert len(own) == 1 and own[0].handlers
    assert not [n for n in ast.walk(ast.Module(body=final, type_ignores=[]))
                if isinstance(n, (ast.Return, ast.Raise))]


def test_yf_watch_takes_only_the_request_timeout_from_constants():
    tree = shared_tree(_ROOT / "stock_analyzer" / "yf_watch.py")
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                and n.module == "stock_analyzer.constants" for a in n.names}
    assert imported == {"DATA_YF_REQUEST_TIMEOUT_SEC"}

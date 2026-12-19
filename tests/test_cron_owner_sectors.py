"""SectorSetInApp chunk C4 (docs/plans/sector-set-in-app.md sections 2, 5 scenarios 6 / 7 /
15, 6 "C4"): the cron side of the owner-set sector copy.

Pinned here:
  * `cron_runner._install_owner_sectors`: one read, one install + pin, never raises, a failed
    read logs READ FAILED and is NOT a lane failure (T-A2 order in `main()`, off-day never
    reads);
  * the two renderers' `owner_sectors_line` kwarg: None is byte-identical to not passing it
    (T-E1), a line renders escaped, above the picks (T-E2);
  * `_owner_sectors_email_line` (scope, fallbacks, never raises) and its wiring into the three
    lanes: premarket (footer line), scan and intraday (the kwarg), with a firing control each.
"""
import ast
import datetime
from pathlib import Path

import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import notify, owner_sectors
from tests._ast_cache import shared_tree

_ROOT = Path(__file__).resolve().parent.parent
NOW = cr._ET.localize(datetime.datetime(2026, 10, 16, 9, 50))        # a Friday
EARLIER = cr._ET.localize(datetime.datetime(2026, 10, 15, 15, 58))


def _snap(kind):
    """An installed-copy state: "no_copy" / "stale_copy" / "ok" (an empty but readable table)."""
    if kind == "no_copy":
        return owner_sectors.next_snapshot(owner_sectors.EMPTY, None, NOW)
    if kind == "stale_copy":
        good = owner_sectors.next_snapshot(
            owner_sectors.EMPTY, {"ZZHELD": {"sector": "Semiconductors"}}, EARLIER)
        return owner_sectors.next_snapshot(good, None, NOW)
    return owner_sectors.next_snapshot(owner_sectors.EMPTY, {}, NOW)


def _holdings(*rows):
    return pd.DataFrame({"Ticker": [r[0] for r in rows], "Asset Type": [r[1] for r in rows]})


@pytest.fixture
def logs(monkeypatch):
    out = []
    monkeypatch.setattr(cr, "_log", lambda msg, *a, **k: out.append(msg))
    return out


# ── T-A2: where main() installs the copy ─────────────────────────────────────

def _main_fn():
    tree = shared_tree(_ROOT / "cron_runner.py")
    return next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")


def _first_call_line(fn, name):
    lines = [n.lineno for n in ast.walk(fn)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == name]
    return min(lines) if lines else None


def test_main_installs_after_the_off_day_return_and_before_the_thesis_branch_and_the_job():
    fn = _main_fn()
    install = _first_call_line(fn, "_install_owner_sectors")
    job = _first_call_line(fn, "_job_fn")
    assert install is not None and job is not None
    # exactly one call, as a top-level statement of main() (not inside a branch)
    calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Name) and n.func.id == "_install_owner_sectors"]
    assert len(calls) == 1
    assert any(isinstance(s, ast.Expr) and s.value is calls[0] for s in fn.body), \
        "the install must run on every lane, not inside a branch"
    # the off-day early return: the `if not cron_fire_day.counts_as_run(...)` block
    off_day = [n for n in ast.walk(fn) if isinstance(n, ast.If) and any(
        isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr == "counts_as_run"
        for c in ast.walk(n.test))]
    assert len(off_day) == 1
    assert off_day[0].end_lineno < install, "an off-day run must return before reading the DB"
    # the thesis branch: `if mode == "thesis":`
    thesis = [n for n in ast.walk(fn) if isinstance(n, ast.If)
              and isinstance(n.test, ast.Compare) and isinstance(n.test.left, ast.Name)
              and n.test.left.id == "mode"
              and any(isinstance(c, ast.Constant) and c.value == "thesis" for c in n.test.comparators)]
    assert len(thesis) == 1
    assert install < thesis[0].lineno
    assert install < job


@pytest.mark.parametrize("lane", ["_run_premarket", "_run_scan", "_run_intraday"])
def test_each_buy_or_protective_lane_computes_the_line_through_the_one_helper(lane):
    tree = shared_tree(_ROOT / "cron_runner.py")
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == lane)
    assert _first_call_line(fn, "_owner_sectors_email_line") is not None


def test_scan_and_intraday_forward_the_kwarg_only_when_there_is_a_line():
    """The idiom of the other optional email notes: the kwarg is added to the shared kwargs
    dict inside an `if line:` block, so a run without one calls the renderer exactly as before."""
    src = (_ROOT / "cron_runner.py").read_text(encoding="utf-8")
    assert '_unpriced_kw["owner_sectors_line"]' in src
    assert '_id_unpriced_kw["owner_sectors_line"]' in src


# ── the install ──────────────────────────────────────────────────────────────

def test_install_success_logs_the_row_count_and_installs_and_pins(monkeypatch, logs):
    rows = {"ZZONE": {"sector": "Energy"}, "ZZTWO": {"sector": "Financials"}}
    monkeypatch.setattr(cr.db, "load_owner_sectors_or_none", lambda: rows)
    snap = cr._install_owner_sectors(NOW)
    assert owner_sectors.status(snap) == "ok"
    assert owner_sectors.snapshot() is snap
    assert owner_sectors.current_map() == {"ZZONE": "Energy", "ZZTWO": "Financials"}
    assert "owner_sectors: 2 row(s)" in logs
    assert not any("READ FAILED" in m for m in logs)


def test_install_empty_table_is_a_successful_empty_copy(monkeypatch, logs):
    monkeypatch.setattr(cr.db, "load_owner_sectors_or_none", lambda: {})
    snap = cr._install_owner_sectors(NOW)
    assert owner_sectors.status(snap) == "ok" and snap.owner_map == {}
    assert "owner_sectors: 0 row(s)" in logs


def test_install_failed_read_logs_read_failed_and_leaves_no_copy(monkeypatch, logs):
    monkeypatch.setattr(cr.db, "load_owner_sectors_or_none", lambda: None)
    snap = cr._install_owner_sectors(NOW)
    assert owner_sectors.status(snap) == "no_copy"
    assert owner_sectors.snapshot() is snap
    assert owner_sectors.current_map() is None          # the provider-label chain, as before
    assert "owner_sectors: READ FAILED — provider labels used" in logs


def test_install_a_raising_loader_never_raises_and_installs_no_copy(monkeypatch, logs):
    def _boom():
        raise RuntimeError("table exploded")
    monkeypatch.setattr(cr.db, "load_owner_sectors_or_none", _boom)
    snap = cr._install_owner_sectors(NOW)          # must not raise
    assert owner_sectors.status(snap) == "no_copy"
    assert owner_sectors.snapshot() is snap
    assert any("READ FAILED" in m for m in logs)


def test_install_a_failed_read_keeps_an_earlier_copy(monkeypatch, logs):
    owner_sectors.install(owner_sectors.Snapshot(
        owner_map={"ZZHELD": "Semiconductors"}, rows={"ZZHELD": {"sector": "Semiconductors"}},
        last_read_ok=True, good_read_at=EARLIER, attempted_at=EARLIER))
    monkeypatch.setattr(cr.db, "load_owner_sectors_or_none", lambda: None)
    snap = cr._install_owner_sectors(NOW)
    assert owner_sectors.status(snap) == "stale_copy"
    assert snap.owner_map == {"ZZHELD": "Semiconductors"}


def test_install_survives_a_failing_install_step(monkeypatch, logs):
    monkeypatch.setattr(cr.db, "load_owner_sectors_or_none", lambda: {})

    def _bad(_s):
        raise RuntimeError("holder broke")
    monkeypatch.setattr(cr.owner_sectors, "install", _bad)
    cr._install_owner_sectors(NOW)                 # must not raise
    assert any("install failed" in m for m in logs)


# ── main(): off-day never reads, a failed read is not a lane failure ─────────

def _pin_clock(monkeypatch, iso):
    class _Fixed(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            naive = datetime.datetime.fromisoformat(iso)
            return tz.localize(naive) if tz is not None else naive
    monkeypatch.setattr(cr, "datetime", _Fixed)


def _main_env(monkeypatch, iso, mode, loader):
    reads, beats = [], []
    _pin_clock(monkeypatch, iso)
    monkeypatch.setenv("ALERT_RUN_MODE", mode)
    monkeypatch.delenv("ALERT_TEST_EMAIL", raising=False)
    monkeypatch.delenv("ALERT_FORCE", raising=False)
    monkeypatch.setattr(cr, "_record_heartbeat",
                        lambda lane, _n, status="ok", detail=None: beats.append((lane, status)))
    monkeypatch.setattr(cr.healthcheck_ping, "ping", lambda *a, **k: "sent")
    monkeypatch.setattr(cr.db, "save_cron_heartbeat", lambda *a, **k: True)
    monkeypatch.setattr(cr, "_notify_failure", lambda *_a, **_k: None)
    monkeypatch.setattr(cr, "_log", lambda msg: None)
    monkeypatch.setattr(cr.db, "load_owner_sectors_or_none",
                        lambda: (reads.append("read"), loader())[1])
    return reads, beats


def test_an_off_day_run_never_reads_the_owner_table(monkeypatch):
    reads, beats = _main_env(monkeypatch, "2026-12-07T07:42:00", "thesis", lambda: {})  # a Monday
    monkeypatch.setattr(cr, "_run_thesis", lambda *_a: 0)
    assert cr.main() == 0
    assert reads == [] and beats == []


def test_a_counted_run_reads_once_before_the_lane_and_a_failed_read_is_not_a_failure(monkeypatch):
    reads, beats = _main_env(monkeypatch, "2026-12-26T10:00:00", "maintenance", lambda: None)
    seen = []
    monkeypatch.setattr(cr, "_run_maintenance",
                        lambda *_a: seen.append((list(reads), owner_sectors.current_map())) or 0)
    assert cr.main() == 0                                    # return code unchanged
    assert reads == ["read"]
    assert seen == [(["read"], None)]                        # read BEFORE the lane; no copy in force
    assert beats == [("maintenance", "ok")]                  # the heartbeat stays green


def test_a_successful_read_is_in_force_when_the_lane_runs(monkeypatch):
    _main_env(monkeypatch, "2026-12-26T10:00:00", "maintenance",
              lambda: {"ZZONE": {"sector": "Energy"}})
    seen = []
    monkeypatch.setattr(cr, "_run_maintenance",
                        lambda *_a: seen.append(owner_sectors.current_map()) or 0)
    assert cr.main() == 0
    assert seen == [{"ZZONE": "Energy"}]


# ── the renderers: T-E1 / T-E2 ───────────────────────────────────────────────

def _sizing():
    return {"shares": 10, "total_cost": 1000.0, "stop": 94.0, "stop_pct": 6.0, "port_pct": 7.0,
            "entry_lo": 99.0, "entry_hi": 101.0}


def _pick(tk="AAA", comp=80):
    return {"ticker": tk, "composite_score": comp, "score": 70.0, "price": 100.0,
            "sector": "Tech", "thesis": "t", "asset_type": "stock", "sizing": _sizing()}


def _entries():
    return [{"ticker": "AAA", "composite_score": 80, "sector": "Tech", "sizing": _sizing(),
             "intraday_drop_pct": -2.0, "current_price": 98.0, "open_price": 100.0,
             "stop": 94.0, "stop_distance_pct": 4.0}]


def test_te1_morning_email_none_is_byte_identical():
    args = (_pick(), [], [_pick("BBB", 70)], "2026-10-16T09:45:00")
    assert (notify.render_daily_action_email(*args, owner_sectors_line=None)
            == notify.render_daily_action_email(*args))
    assert (notify.render_daily_action_email(*args, owner_sectors_line="")
            == notify.render_daily_action_email(*args))


def test_te1_morning_email_none_is_byte_identical_in_the_one_email_layout():
    kw = dict(watchlist_entries=[], still_ready=[], watchlist_state="ok",
              list_label="this email", book_unpriced_line="x sector unpriced")
    args = (_pick(), [], [], "2026-10-16T09:45:00")
    assert (notify.render_daily_action_email(*args, owner_sectors_line=None, **kw)
            == notify.render_daily_action_email(*args, **kw))


def test_te1_intraday_email_none_is_byte_identical():
    args = (_entries(), -0.5, "2026-10-16")
    assert (notify.render_intraday_entry_email(*args, owner_sectors_line=None)
            == notify.render_intraday_entry_email(*args))
    assert (notify.render_intraday_entry_email(*args, owner_sectors_line="  ")
            == notify.render_intraday_entry_email(*args))


def test_te2_morning_email_renders_the_line_escaped_above_the_pick():
    line = "Your own sector settings couldn't be read. <b>ZZ</b> & co falls back."
    _, html = notify.render_daily_action_email(
        _pick(), [], [], "2026-10-16T09:45:00", owner_sectors_line=line)
    assert "&lt;b&gt;ZZ&lt;/b&gt; &amp; co falls back." in html
    assert "<b>ZZ</b>" not in html
    assert notify._OWNER_SECTORS_BOX_TITLE in html
    assert html.index(notify._OWNER_SECTORS_BOX_TITLE) < html.index("TOP SCAN PICK")


def test_te2_intraday_email_renders_the_line_escaped_above_the_cards():
    line = "Your own sector settings couldn't be read. <i>x</i>"
    _, html = notify.render_intraday_entry_email(
        _entries(), -0.5, "2026-10-16", owner_sectors_line=line)
    assert "&lt;i&gt;x&lt;/i&gt;" in html and "<i>x</i>" not in html
    assert html.index(notify._OWNER_SECTORS_BOX_TITLE) < html.index("PULLBACK ENTRY WINDOW")


# ── the line helper ──────────────────────────────────────────────────────────

@pytest.fixture
def book(monkeypatch):
    """One uncurated stock, one fund, one curated name; no Yahoo sector in the cache."""
    df = _holdings(("ZZHELD", "stock"), ("ZZFUND", "etf"), ("AAPL", "stock"))
    reads = []
    monkeypatch.setattr(cr.db, "load_holdings_or_none", lambda: reads.append("holdings") or df)
    monkeypatch.setattr(cr.db, "load_sector_cache", lambda t: reads.append(("cache", t)) or None)
    return reads


def test_helper_ok_copy_is_none_and_reads_nothing(book):
    owner_sectors.install(_snap("ok"))
    assert cr._owner_sectors_email_line(NOW) is None
    assert book == []


def test_helper_not_loaded_is_none_and_reads_nothing(book):
    assert cr._owner_sectors_email_line(NOW) is None          # nothing was ever attempted
    assert book == []


def test_helper_no_copy_names_the_uncurated_held_name_not_the_fund_or_the_curated_one(book):
    owner_sectors.install(_snap("no_copy"))
    line = cr._owner_sectors_email_line(NOW)
    assert line is not None
    assert "couldn't be read" in line and "no earlier copy" in line
    assert "ZZHELD" in line
    assert "ZZFUND" not in line and "AAPL" not in line
    assert ("cache", "ZZHELD") in book and ("cache", "AAPL") not in book   # cache only for uncurated


def test_helper_no_copy_includes_an_uncurated_buy_candidate(book):
    owner_sectors.install(_snap("no_copy"))
    line = cr._owner_sectors_email_line(
        NOW, candidates=[{"ticker": "zzbuy", "asset_type": "stock"}, {"ticker": "NVDA"},
                         {"ticker": "ZZETF", "asset_type": "etf"}])
    assert "ZZBUY" in line and "ZZHELD" in line
    assert "NVDA" not in line and "ZZETF" not in line


def test_helper_uses_the_lanes_own_frame_and_bundles_without_a_holdings_read(book):
    owner_sectors.install(_snap("no_copy"))
    line = cr._owner_sectors_email_line(
        NOW, holdings_df=_holdings(("ZZMINE", "stock")),
        held_data={"ZZMINE": {"sector": "Airlines", "industry": "Airlines"}})
    assert "ZZMINE" in line and "ZZHELD" not in line
    assert "holdings" not in book                      # the frame was given, no second read
    assert ("cache", "ZZMINE") not in book             # the bundle's sector was usable


def test_helper_stale_copy_says_the_copy_is_in_use_and_names_what_it_placed(book):
    owner_sectors.install(_snap("stale_copy"))
    line = cr._owner_sectors_email_line(NOW)
    assert "using the copy it read at" in line
    assert "ZZHELD Semiconductors" in line


def test_helper_only_curated_and_fund_names_in_scope_is_none(monkeypatch):
    owner_sectors.install(_snap("no_copy"))
    monkeypatch.setattr(cr.db, "load_holdings_or_none",
                        lambda: _holdings(("AAPL", "stock"), ("ZZFUND", "etf")))
    monkeypatch.setattr(cr.db, "load_sector_cache", lambda t: None)
    assert cr._owner_sectors_email_line(NOW) is None


def test_helper_unreadable_holdings_still_speaks_for_the_candidates(monkeypatch):
    owner_sectors.install(_snap("no_copy"))
    monkeypatch.setattr(cr.db, "load_holdings_or_none", lambda: None)
    monkeypatch.setattr(cr.db, "load_sector_cache", lambda t: None)
    line = cr._owner_sectors_email_line(NOW, candidates=[{"ticker": "ZZBUY"}])
    assert line is not None and "ZZBUY" in line


def test_helper_never_raises_a_failure_reads_as_no_line_and_is_logged(monkeypatch, logs):
    owner_sectors.install(_snap("no_copy"))

    def _boom():
        raise RuntimeError("holdings exploded")
    monkeypatch.setattr(cr.db, "load_holdings_or_none", _boom)
    assert cr._owner_sectors_email_line(NOW) is None
    assert any("email line skipped" in m and "RuntimeError" in m for m in logs)


# ── per-lane wiring (real lanes, only I/O mocked) ────────────────────────────

def _capture(monkeypatch, name):
    """Record every kwargs dict a renderer is called with, still calling the real one."""
    calls, real = [], getattr(cr, name)

    def _wrap(*a, **k):
        calls.append(k)
        return real(*a, **k)
    monkeypatch.setattr(cr, name, _wrap)
    return calls


def _held(monkeypatch):
    monkeypatch.setattr(cr.db, "load_holdings_or_none",
                        lambda: _holdings(("ZZHELD", "stock"), ("AAPL", "stock")))
    monkeypatch.setattr(cr.db, "load_sector_cache", lambda t: None)


def _scan(monkeypatch):
    from tests.test_cron_daily_budget import Scan, _entry, _pick as _bpick
    calls = _capture(monkeypatch, "render_daily_action_email")
    scan = Scan(monkeypatch, [_bpick("ZZPICK", 80)], [_entry("ZZWL", 70)])
    return scan, calls


def test_scan_lane_passes_a_line_when_the_copy_is_missing(monkeypatch):
    _held(monkeypatch)
    owner_sectors.install(_snap("no_copy"))
    scan, calls = _scan(monkeypatch)
    assert scan.rc == 0 and len(calls) == 1
    line = calls[0].get("owner_sectors_line")
    assert line and "ZZHELD" in line and "ZZPICK" in line and "ZZWL" in line
    assert notify._OWNER_SECTORS_BOX_TITLE in scan.emails["morning-action"]


def test_scan_lane_passes_no_line_when_the_copy_is_ok(monkeypatch):
    _held(monkeypatch)
    owner_sectors.install(_snap("ok"))
    scan, calls = _scan(monkeypatch)
    assert scan.rc == 0 and len(calls) == 1
    assert calls[0].get("owner_sectors_line") is None
    assert notify._OWNER_SECTORS_BOX_TITLE not in scan.emails["morning-action"]


def test_scan_lane_a_failing_line_never_costs_the_email_or_the_lane(monkeypatch):
    _held(monkeypatch)
    owner_sectors.install(_snap("no_copy"))
    monkeypatch.setattr(cr.sector_coverage, "classify_held",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("classify broke")))
    scan, calls = _scan(monkeypatch)
    assert scan.rc == 0
    assert scan.sent == ["morning-action"]
    assert calls[0].get("owner_sectors_line") is None


def _intraday(monkeypatch):
    from tests.test_cron_daily_budget import _run_intraday as run, _pick as _bpick
    calls = _capture(monkeypatch, "render_intraday_entry_email")
    rc, emails, _written, _n = run(monkeypatch, [_bpick("ZZPICK", 80)], allocations={})
    return rc, emails, calls


def test_intraday_lane_passes_a_line_when_the_copy_is_missing(monkeypatch):
    _held(monkeypatch)
    owner_sectors.install(_snap("no_copy"))
    rc, emails, calls = _intraday(monkeypatch)
    assert rc == 0 and len(calls) == 1
    line = calls[0].get("owner_sectors_line")
    assert line and "ZZHELD" in line and "ZZPICK" in line
    assert notify._OWNER_SECTORS_BOX_TITLE in emails["intraday-entry"]


def test_intraday_lane_passes_no_line_when_the_copy_is_ok(monkeypatch):
    _held(monkeypatch)
    owner_sectors.install(_snap("ok"))
    rc, emails, calls = _intraday(monkeypatch)
    assert rc == 0 and len(calls) == 1
    assert calls[0].get("owner_sectors_line") is None
    assert notify._OWNER_SECTORS_BOX_TITLE not in emails["intraday-entry"]


def _premarket(monkeypatch):
    footers = []
    payload = {"alerts": [{"kind": "stop_breach", "ticker": "AAPL"}], "built_at": "x", "errors": []}
    monkeypatch.setattr(cr, "compute_protective_alerts", lambda **_k: payload)
    monkeypatch.setattr(cr.db, "load_exit_signals_or_none", lambda **_k: None)
    monkeypatch.setattr(cr.db, "load_alert_state", lambda *_a, **_k: {})
    monkeypatch.setattr(cr.db, "save_alert_state", lambda *a, **_k: True)
    monkeypatch.setattr(cr, "render_alert_email",
                        lambda *_a, footer_lines=None, **_k: footers.append(list(footer_lines or []))
                        or ("subj", "<p/>"))
    monkeypatch.setattr(cr, "_send_email", lambda *a, **_k: True)
    monkeypatch.setattr(cr, "_notify_failure", lambda *a, **_k: None)
    rc = cr._run_premarket(NOW, force=True)
    return rc, footers


def test_premarket_lane_adds_the_line_to_the_footer_when_the_copy_is_missing(monkeypatch):
    _held(monkeypatch)
    owner_sectors.install(_snap("no_copy"))
    rc, footers = _premarket(monkeypatch)
    assert rc == 0                                           # not a lane failure
    assert len(footers) == 1
    assert [f for f in footers[0] if "own sector settings couldn't be read" in f and "ZZHELD" in f]


def test_premarket_lane_has_no_line_when_the_copy_is_ok(monkeypatch):
    _held(monkeypatch)
    owner_sectors.install(_snap("ok"))
    rc, footers = _premarket(monkeypatch)
    assert rc == 0 and len(footers) == 1
    assert not [f for f in footers[0] if "sector settings" in f]

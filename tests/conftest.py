# Regression tests for stock_analyzer/ pure-logic modules — no Streamlit, no
# Supabase, no live network. See docs/plans/test-automation.md for scope and
# batch order.
import ast
import sys
from pathlib import Path

import pandas as pd
import pytest

# ── Guard: no test parses app.py the slow way ───────────────────────────────
# app.py is ~3 MB; a plain ast.parse costs 15-90 s per xdist worker, and the
# commit hook gives the whole suite _PYTEST_TIMEOUT_SEC (.claude/hooks/pre_tool_checks.py;
# 450 s when it timed out 3x on 2026-10-20, 900 s from 2026-10-27, 1500 s from 2026-12-11, 2400 s since 2026-12-17).
# Tests must use tests._ast_cache.parse_file_cached / source_segment instead.
# Fires only when a TEST FILE calls ast.parse / ast.get_source_segment
# DIRECTLY on a huge source: production code (e.g. check_antipatterns parsing
# app.py), pytest internals and _ast_cache itself are untouched.  pytest.fail
# raises a BaseException, so a test's own `except Exception` can't swallow it.
_HUGE_SOURCE_CHARS = 1_000_000   # app.py ~3.0M; next-largest (db.py) ~0.33M
_TESTS_DIR = Path(__file__).resolve().parent
_AST_CACHE_PY = _TESTS_DIR / "_ast_cache.py"
_real_parse = ast.parse
_real_get_source_segment = ast.get_source_segment


def _forbid_slow_app_parse(source, fn_name):
    if not isinstance(source, (str, bytes)) or len(source) <= _HUGE_SOURCE_CHARS:
        return
    try:
        caller = Path(sys._getframe(2).f_code.co_filename).resolve()
    except Exception:
        return
    if caller.parent == _TESTS_DIR and caller != _AST_CACHE_PY:
        pytest.fail(
            f"{caller.name} calls ast.{fn_name} on a {len(source):,}-char source "
            "(app.py) directly -- use tests._ast_cache.parse_file_cached(path) "
            "/ source_segment(src, node) so the commit hook stays under its _PYTEST_TIMEOUT_SEC.",
            pytrace=False,
        )


def _guarded_parse(source, *args, **kwargs):
    _forbid_slow_app_parse(source, "parse")
    return _real_parse(source, *args, **kwargs)


def _guarded_get_source_segment(source, node, *args, **kwargs):
    _forbid_slow_app_parse(source, "get_source_segment")
    return _real_get_source_segment(source, node, *args, **kwargs)


# A test that MUST compare against the stdlib on app.py (the cache's own parity
# test) opts out visibly via `ast.get_source_segment.__wrapped__`.
_guarded_parse.__wrapped__ = _real_parse
_guarded_get_source_segment.__wrapped__ = _real_get_source_segment
ast.parse = _guarded_parse
ast.get_source_segment = _guarded_get_source_segment


# ── Warm the AST cache once, before xdist workers start ─────────────────────
# See tests/_ast_cache.warm: without this, every worker's first app.py test
# raced a cold ~37 s parse, the losers parsed it themselves after _WAIT_S,
# and 8 parallel 3 MB parses paged the laptop past the hook's timeout.
# Controller (or plain single-process run) only; workers carry `workerinput`.
_WARM_MIN_BYTES = 150_000   # app.py, cron_runner.py, db.py, daily_briefing.py …


def pytest_configure(config):
    if hasattr(config, "workerinput"):
        return
    try:
        from tests import _ast_cache
        root = _TESTS_DIR.parent
        big = [p for d in ("stock_analyzer", "scripts") for p in sorted((root / d).glob("*.py"))
               if p.stat().st_size >= _WARM_MIN_BYTES]
        _ast_cache.prune()
        _ast_cache.warm([root / "app.py", root / "cron_runner.py", *big])
    except Exception:
        pass   # best effort: workers fall back to parsing on demand


# ── Guard: shared parsed trees are read-only ────────────────────────────────
# tests._ast_cache.shared_tree hands every caller in a process THE SAME tree
# (one ~83 MB app.py tree instead of one per test module). A test that mutated
# it would poison every later test, so each tree is fingerprinted at build time
# and re-checked once here (~0.7 s per app.py-sized tree). An xdist worker has
# its own trees, so it reports its findings to the controller through
# workeroutput; the controller (or a plain run) prints them and fails the run.
_SHARED_TREE_CHANGES: list = []


def pytest_sessionfinish(session, exitstatus):
    try:
        from tests import _ast_cache
        changed = _ast_cache.verify_shared_trees()
    except Exception:
        return   # best effort: the guard must never break a run itself
    workeroutput = getattr(session.config, "workeroutput", None)
    if workeroutput is not None:
        workeroutput["shared_tree_changed"] = changed
        return   # worker: the controller prints and sets the exit status
    changed = sorted(set(changed) | set(_SHARED_TREE_CHANGES))
    if changed:
        print(
            "\n!!! SHARED AST TREE MUTATED: " + ", ".join(changed) + "\n"
            "!!! A test changed a tree returned by tests._ast_cache.shared_tree "
            "(read-only by contract). Make that test call parse_file_cached for a "
            "private copy.",
            file=sys.stderr,
        )
        session.exitstatus = 1


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node, error):
    """xdist controller: collect each worker's shared-tree findings."""
    out = getattr(node, "workeroutput", None) or {}
    _SHARED_TREE_CHANGES.extend(out.get("shared_tree_changed") or [])


# ── Guard: streamlit's one-time "run it with `streamlit run`" check ─────────
# The first st.<element>() call in a bare-mode process runs
# delta_generator._maybe_print_use_warning -> env_util.is_repl ->
# inspect.stack(), which resolves a module for every frame and realpath()s a
# big slice of sys.modules: ~1.3 s idle, minutes under 9 loaded xdist workers.
# Whichever test happens to call st.error / st.warning first in each worker was
# charged for it (e.g. test_db_asset_type_backfill's read-failure test, 84 s in
# the 2026-11-17 run). The only output is one log line nothing asserts on, so
# mark it already shown. Test-only; the headless-log test runs a subprocess.
try:
    import streamlit.delta_generator as _st_dg
    _st_dg._use_warning_has_been_displayed = True
except Exception:
    pass


@pytest.fixture(autouse=True)
def _no_real_yfinance_network(monkeypatch):
    """No test may make a real Yahoo HTTP request (held-stop C3: the long-history
    fetch must be monkeypatched). yfinance routes every request through
    YfData._make_request; a test that needs it patches the provider or this
    attribute itself. pytest.fail is a BaseException, so a swallowing
    `except Exception` in the code under test cannot hide it."""
    try:
        from yfinance import data as _yfd
    except Exception:
        return

    def _blocked(self, url, request_method=None, *a, **k):
        pytest.fail(f"real yfinance network call in a test: {url}", pytrace=False)

    monkeypatch.setattr(_yfd.YfData, "_make_request", _blocked, raising=False)


@pytest.fixture(autouse=True)
def _no_real_supabase_network(monkeypatch):
    """No test may make a real Supabase (httpx) request. A test that patches
    `db.has_db` to True but leaves a `db` read unmocked (e.g. the maintenance
    lane's `reference_data.resolve_universe` -> `db.load_reference_table`) builds
    a REAL client on a machine that has `.streamlit/secrets.toml` or SUPABASE_*
    env set, and then sits in `socket.getaddrinfo` / connect for ~33 s per read
    (2026-11-24 suite measurement: 14 maintenance-lane tests at ~100 s each).
    CI and Railway have no creds, so `has_db()` is False there and nothing is
    sent: this makes a developer laptop behave the same.

    Raises `httpx.ConnectError` (an ordinary Exception), the same failure an
    offline box produces, so every `load_*` read degrades to its own offline
    sentinel exactly as it does in CI. Patched at the transport, so httpx
    `MockTransport` based tests are unaffected; a test that needs another
    behaviour patches `db._client` / the loader itself (monkeypatch stacks)."""
    try:
        import httpx
    except Exception:
        return

    def _blocked(self, request, *a, **k):
        raise httpx.ConnectError(
            f"real network request in a test: {request.url}", request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _blocked)


@pytest.fixture(autouse=True)
def _no_real_risk_free_fetch(monkeypatch):
    """`fetch_risk_free_rate` swallows its own network failure and falls back to
    4.5%, so several morning-picks tests silently hit Yahoo (^IRX) for years. With
    the network guard above they would fail, so stub it to its own fallback value:
    the same number the offline path returns. A test that needs another value
    patches it itself (monkeypatch stacks). Only modules already imported are
    touched, so this never forces a heavy import."""
    import sys
    for _mod, _attr in (("stock_analyzer.data", "fetch_risk_free_rate"),
                        ("stock_analyzer.headless_alert_engine", "fetch_risk_free_rate")):
        m = sys.modules.get(_mod)
        if m is not None and hasattr(m, _attr):
            monkeypatch.setattr(m, _attr, lambda fallback=0.045: fallback)


@pytest.fixture(autouse=True)
def _no_real_finnhub_quote(monkeypatch):
    """PremarketBehindPrevCloseGuard: the headless engine asks Finnhub for a quote only for a
    held name one session behind, and only when a key is set. A developer laptop with a key in
    `.streamlit/secrets.toml` would then make a real HTTP call from any engine test whose held
    frame ends early. Read "not set up" everywhere (the guard says `source_not_configured` and
    fetches nothing); the guard's own tests inject their fetchers and patch the readiness
    themselves (monkeypatch stacks; their patch is applied later, so it wins)."""
    import importlib
    for _mod in ("stock_analyzer.data", "stock_analyzer.headless_alert_engine"):
        # imported here (not only when already loaded), so a test that imports the engine
        # later can't see the real `finnhub_quote_ready`
        m = importlib.import_module(_mod)
        monkeypatch.setattr(m, "finnhub_quote_ready", lambda: False)


@pytest.fixture(autouse=True)
def _no_real_room_history_fetch(monkeypatch):
    """BuyWindowSplit Part 2 C3b-8b: the cron budget pass's room-link pass fetches ONE price history for
    a name it has no bundle for (`headless_alert_engine._room_history_bundle`, through
    `fetch_price_history`). That goes to a provider, so a cron-lane test that holds an allocation or an
    emailed Watchlist entry would make a real call. Read "no history" (the pair reads unmeasured =
    linked, the safe direction); a test that needs a frame patches it itself (monkeypatch stacks)."""
    import importlib
    m = importlib.import_module("stock_analyzer.headless_alert_engine")
    monkeypatch.setattr(m, "fetch_price_history", lambda *_a, **_k: None)


@pytest.fixture(autouse=True)
def _no_real_price_crosscheck(monkeypatch):
    """XcheckGrowTodaySize C2: the headless engine reads one price cross-check per run (Grow
    Today's batch and each Watchlist ENTER_NOW name). `data.crosscheck_prices` goes out to Finnhub
    / Yahoo through plain `requests`, which the yfinance guard above does not stop, so an engine
    test that reaches a pick would make a real call. Read "nothing came back" (every name reads
    "couldn't be checked": sized, with the note), the safe direction; a test that needs a row
    patches it itself (monkeypatch stacks; the later patch wins)."""
    from stock_analyzer import data as _data
    monkeypatch.setattr(_data, "crosscheck_prices", lambda tickers: {})


@pytest.fixture(autouse=True)
def _clear_market_trend_read(monkeypatch):
    """Entry-holds Batch A1: the headless engine reads the S&P 500 trend through
    `market_trend_fetch.fetch_or_none` (one network read per run). With the network
    guard above that read would fail, and a failed read is the `unknown` state (it HOLDS
    every entry), so every pre-A1 morning-picks / Watchlist test would turn into a held
    day. Stub the network leaf, `fetch`, to a clear (Steady) S&P 500 result for whatever
    session is asked for (`fetch_or_none` stays real, so its own failure handling is
    still testable): the trend hold stays out of the way unless a test patches the read
    itself (monkeypatch stacks; `mock.patch` on the same name wins inside its block)."""
    from stock_analyzer import market_trend_fetch

    def _steady(as_of):
        return {"as_of": as_of, "sectors": [], "not_checked": [],
                "indices": [{"symbol": "^GSPC", "label": "steady", "reason": "stubbed"},
                            {"symbol": "^IXIC", "label": "steady", "reason": "stubbed"}]}

    monkeypatch.setattr(market_trend_fetch, "fetch", _steady)


@pytest.fixture(autouse=True)
def _watchlist_run_row_reads_as_no_row(monkeypatch):
    """BuyWindowSplit Part 2 C2: the scan lane reads its Watchlist run record back through
    `db.load_alert_state_strict` before writing it. With no DB that read is None ("couldn't
    read"), which (correctly) stops a not-ok run from writing and reddens the lane, so every
    older scan-lane test that patches only `save_alert_state` would turn red for a reason that
    is not what it tests. Only the run-record row (13) reads "a reachable table with no row"
    (`{}`); every other row goes to the real reader. The record's own tests
    (tests/test_watchlist_lane.py) patch the read themselves (monkeypatch stacks)."""
    import importlib
    db = importlib.import_module("stock_analyzer.db")
    _real = db.load_alert_state_strict
    monkeypatch.setattr(
        db, "load_alert_state_strict",
        lambda row_id: {} if row_id == 13 else _real(row_id))


@pytest.fixture(autouse=True)
def _clear_llm_model_env(monkeypatch):
    """N13: a DRISHTA_LLM_MODEL_* variable in the developer's shell must never
    change which model a test resolves."""
    import os
    for k in [k for k in os.environ if k.startswith("DRISHTA_LLM_MODEL_")]:
        monkeypatch.delenv(k, raising=False)


@pytest.fixture(autouse=True)
def _no_real_snaptrade_connections_call(monkeypatch):
    """#34c C1: `_run_broker` now makes one extra SnapTrade GET per run
    (`list_connections`). Tests that drive the lane patch `has_snaptrade` to True,
    so without this a developer shell holding real SnapTrade credentials would
    reach the live API. None = "couldn't read the connections"; a test that needs
    a payload patches it itself (monkeypatch stacks)."""
    from stock_analyzer import snaptrade_client
    monkeypatch.setattr(snaptrade_client, "list_connections", lambda: None)


@pytest.fixture(autouse=True)
def _no_real_fmp_earnings_calendar(monkeypatch):
    """Buy-check C3a: `bundle_loader.load_bundle` asks `earnings_xcheck.calendar_index`
    for the FMP earnings calendar. No test may make that real call: `_fetch_rows` (the
    one network seam) raises an ordinary Exception, which the index turns into a FAILED
    index exactly as an FMP outage would (never an empty "ok" one). The process-wide
    cache is reset before and after every test so one test's index never leaks into the
    next. A test that wants a calendar patches `earnings_xcheck._fetch_rows` itself
    (monkeypatch stacks on this). `_pause` (the retry pause) is a no-op too, so no test
    ever sleeps on a transient-error retry."""
    from stock_analyzer import earnings_xcheck

    def _blocked(from_date, to_date):
        raise RuntimeError(
            f"real FMP earnings-calendar call in a test: {from_date}..{to_date}")

    monkeypatch.setattr(earnings_xcheck, "_fetch_rows", _blocked)
    monkeypatch.setattr(earnings_xcheck, "_pause", lambda seconds: None)
    earnings_xcheck.reset_cache()
    yield
    earnings_xcheck.reset_cache()


@pytest.fixture(autouse=True)
def _clear_healthchecks_key(monkeypatch):
    """A HEALTHCHECKS_PING_KEY in the developer's shell must never let a test
    that runs cron_runner._record_heartbeat ping the owner's real checks."""
    monkeypatch.delenv("HEALTHCHECKS_PING_KEY", raising=False)


@pytest.fixture(autouse=True)
def _stub_llm_settings_loader(monkeypatch):
    """N13: no test may ever read a real App Settings model row."""
    from stock_analyzer import llm_decision_settings, llm_settings, llm_usage
    monkeypatch.setattr(llm_settings, "_default_loader", lambda: ("no_row", None))
    monkeypatch.setattr(llm_decision_settings, "_default_loader",
                        lambda: ("no_row", None))
    llm_settings.invalidate()
    llm_decision_settings.invalidate()
    llm_usage.reset()
    yield
    llm_settings.invalidate()
    llm_decision_settings.invalidate()
    llm_usage.reset()


@pytest.fixture(autouse=True)
def _reset_owner_sectors(monkeypatch):
    """SectorSetInApp: the owner-set sector map is a process holder plus a per-run
    ContextVar pin (`owner_sectors`). Clear both before and after every test so one
    test's installed map never leaks into the next, and stub the table read to
    "read OK, empty" so no test reads a real `owner_sectors` table (a `{}` map
    resolves exactly as before the feature). `raising=False`: `db` gains the loader
    in a later chunk. A test that needs rows installs a snapshot itself."""
    from stock_analyzer import db, owner_sectors
    owner_sectors.reset_for_tests()
    monkeypatch.setattr(db, "load_owner_sectors_or_none", lambda: {}, raising=False)
    yield
    owner_sectors.reset_for_tests()


@pytest.fixture(autouse=True)
def _no_llm_monitor_run(monkeypatch):
    """LLM-1 item 1 (F-352): `_run_maintenance` ends with the monthly decision-role check
    (`cron_runner._run_llm_monitor_subjob`), which reads `llm_role_monitor_runs` first and
    spends LLM calls only when that read succeeds. Read it as "couldn't read" (None) so every
    existing maintenance test skips the check with no spend and no network, and the same for an
    app page render. A test of the check itself patches the loader (monkeypatch stacks).
    `raising=False`: harmless before `db` has the loader."""
    from stock_analyzer import db
    monkeypatch.setattr(db, "load_llm_role_monitor_latest_or_none",
                        lambda roles=None: None, raising=False)


def make_risk_advisor_inputs(
    rows,
    *,
    portfolio_value: float = 100_000.0,
    gate_denom: float | None = None,
    beta: float | None = 1.0,
    ann_volatility: float | None = 15.0,
    sharpe: float | None = 1.2,
    sortino: float | None = 1.0,
    var_95_pct: float | None = None,
    cvar_95_pct: float | None = None,
    max_drawdown: float | None = -5.0,
):
    """Build (port_df, held_data, port_risk, h_rets, portfolio_value, gate_denom)
    for stock_analyzer.risk_advisor.build_risk_advisor_recommendations().

    `rows` is a list of dicts, each describing one held ticker. Any field not
    given falls back to a "safe" default so a test can vary only the field(s)
    relevant to the recommendation it's checking, without triggering unrelated
    branches. Defaults for the top-level port_risk metrics (beta/sharpe/vol/
    drawdown) are likewise all "safe" (no rec expected) unless overridden.

    Per-row fields: ticker, weight (%), market_value ($), price, pnl_pct, shares (optional),
    score, sector, signal, beta, sharpe, sortino, max_drawdown, var_95, ret_6mo.
    """
    defaults = dict(
        weight=10.0, market_value=10_000.0, price=100.0, pnl_pct=0.0, score=60.0,
        sector="Tech", signal="Hold", beta=1.0, sharpe=1.0, sortino=1.0,
        max_drawdown=-5.0, var_95=-2.0, ret_6mo=0.0,
    )
    filled = []
    for r in rows:
        row = {**defaults, **r}
        filled.append(row)

    port_df = pd.DataFrame([
        {
            "Ticker": r["ticker"],
            "Weight (%)": r["weight"],
            "Market Value": r["market_value"],
            "Price": r["price"],
            "P&L (%)": r["pnl_pct"],
            "Score": r["score"],
            "Signal": r["signal"],
            "Sector": r["sector"],
            # Optional (BriefSkipSizeBlind B-C3): a row may give its share count.
            **({"Shares": r["shares"]} if "shares" in r else {}),
        }
        for r in filled
    ])
    held_data = {
        r["ticker"]: {
            "risk_metrics": {
                "beta": r["beta"],
                "sharpe": r["sharpe"],
                "sortino": r["sortino"],
                "max_drawdown": r["max_drawdown"],
                "var_95": r["var_95"],
            }
        }
        for r in filled
    }
    h_rets = {r["ticker"]: r["ret_6mo"] for r in filled}
    port_risk = {
        "beta": beta,
        "ann_volatility": ann_volatility,
        "sharpe": sharpe,
        "sortino": sortino,
        "var_95_pct": var_95_pct,
        "cvar_95_pct": cvar_95_pct,
        "max_drawdown": max_drawdown,
    }
    return port_df, held_data, port_risk, h_rets, portfolio_value, gate_denom


def find_rec(recs, rec_type):
    """First rec dict of the given `type`, or None."""
    return next((r for r in recs if r["type"] == rec_type), None)


def make_port_df(rows):
    """Build a port_df for stock_analyzer.daily_briefing's _grow_today()/
    _review_list() — a "safe" default row (no gate/suppression triggered)
    unless a field is overridden. `_gate_wt`/`_gate_wt_col` fall back to
    "Weight (%)" when "Gate Weight (%)" is absent, so it's omitted here.

    Per-row fields: ticker, weight (%), score, signal, price, sector, pnl_pct,
    gap_to_stop (%), shares, mom_1m, stop, market_value (S-D: defaults to
    shares * price, the holding's value the add loop sizes against).
    """
    defaults = dict(
        weight=10.0, score=50.0, signal="Hold", price=100.0, sector="Tech",
        pnl_pct=0.0, gap_to_stop=None, shares=10, mom_1m=0.0, stop=90.0,
        market_value=None,
    )
    filled = [{**defaults, **r} for r in rows]
    data = [
        {
            "Ticker": r["ticker"],
            "Weight (%)": r["weight"],
            "Score": r["score"],
            "Signal": r["signal"],
            "Price": r["price"],
            "Sector": r["sector"],
            "P&L (%)": r["pnl_pct"],
            "Gap to Stop (%)": r["gap_to_stop"],
            "Shares": r["shares"],
            "1M Momentum": r["mom_1m"],
            "Stop": r["stop"],
            "Market Value": (r["market_value"] if r["market_value"] is not None
                             else r["shares"] * r["price"]),
        }
        for r in filled
    ]
    return pd.DataFrame(data)


def make_port_df_with_book(rows, pv=100_000.0):
    """`make_port_df` plus one weightless "Other" filler holding that brings the frame's market
    value to `pv` (RiskAdvisorElevatedVsRoom: G-16 / sector_fit read the RAW market-value share of
    the frame, so a one-row test frame with a default market value would otherwise read as a
    100% sector). A row that needs a sector at or over the cap gives its own `market_value`."""
    df = make_port_df(rows)
    if "Market Value" not in df.columns:
        return df
    filler = make_port_df([{
        "ticker": "ZZFILL", "weight": 0.0, "sector": "Other", "score": 50.0, "signal": "Hold",
        "shares": 1, "price": 1.0, "gap_to_stop": None,
        "market_value": max(0.0, pv - float(df["Market Value"].sum())),
    }])
    return pd.concat([df, filler], ignore_index=True)


def find_item(items, ticker):
    """First item dict for `ticker` (case-insensitive), or None."""
    ticker = str(ticker).upper()
    return next((i for i in items if str(i.get("ticker", "")).upper() == ticker), None)


def fresh_home_kw(read_at=None, now_et=None):
    """`home_ctx=` / `now_et=` kwargs for `sizing_path.held_add_verdict` (HomeBundleAddAge):
    Home's market context read 5 minutes before `now_et` (a Tuesday morning session),
    so the add call is current unless a test says otherwise."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    now = now_et or datetime(2026, 10, 20, 10, 5, tzinfo=ZoneInfo("America/New_York"))
    read = read_at or (now - timedelta(minutes=5))
    return {
        "home_ctx": {"tone": "bull", "sp500_pct": 1.0, "tone_available": True,
                     "tone_read_at": read},
        "now_et": now,
    }

"""Tests for stock_analyzer/system_health.py — System Proprioception Phase 1
(owner-only pipeline-trust diagnostic; INFORMS ONLY, changes no decision).

Focus of the contract:
  • the DDL-catcher — a provably-missing data store must read as "down"/"missing"
    (this is the exact 2026-08-07 model_predictions bug the feature exists for);
  • never-raises — every check swallows its own errors and returns structure;
  • the offline/unknown distinction — silence (no calls, no heartbeat, DB
    offline) is NEVER counted as degraded, only a proven failure is.
"""
from datetime import timedelta

from stock_analyzer import system_health as sh
from stock_analyzer import db, api_health, market_time
import pytest

pytestmark = pytest.mark.fast


# ── fakes (mirror test_db_model_predictions.py style) ─────────────────────────
class _FakeExecResult:
    def __init__(self, data):
        self.data = data


class _FakeQueryBuilder:
    def __init__(self, rows=None, exc=None):
        self._rows = rows if rows is not None else []
        self._exc = exc

    def select(self, *_a, **_kw):
        return self

    def order(self, *_a, **_kw):
        return self

    def limit(self, *_a, **_kw):
        return self

    def eq(self, *_a, **_kw):
        return self

    def execute(self):
        if self._exc is not None:
            raise self._exc
        return _FakeExecResult(self._rows)


class _FakeClient:
    def __init__(self, rows=None, exc=None):
        self._rows = rows
        self._exc = exc

    def table(self, _name):
        return _FakeQueryBuilder(self._rows, self._exc)


# ── _is_missing_table (the DDL-catcher's core) ────────────────────────────────
def test_is_missing_table_detects_postgrest_and_postgres_markers():
    assert sh._is_missing_table(Exception("Could not find the table 'public.foo' in the schema cache"))
    assert sh._is_missing_table(Exception('relation "public.foo" does not exist'))
    assert sh._is_missing_table(Exception("PGRST205"))
    assert sh._is_missing_table(Exception("42P01"))


def test_is_missing_table_ignores_unrelated_errors():
    assert not sh._is_missing_table(Exception("connection timed out"))
    assert not sh._is_missing_table(Exception("row-level security policy violation"))


# ── ② data stores: the DDL-catcher end to end ─────────────────────────────────
def test_missing_table_reads_as_down(monkeypatch):
    """A relation-does-not-exist error → severity 'down', state 'missing'."""
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(
        db, "_client",
        lambda: _FakeClient(exc=Exception("Could not find the table 'public.x' in the schema cache")),
    )
    rows = sh.check_data_stores()
    assert rows, "inventory must not be empty"
    assert all(r["severity"] == "down" and r["state"] == "missing" for r in rows)


def test_db_offline_reads_as_unknown_not_down(monkeypatch):
    """DB unreachable is NOT a pipeline failure — it must be 'unknown', never 'down'."""
    monkeypatch.setattr(db, "has_db", lambda: False)
    rows = sh.check_data_stores()
    assert rows
    assert all(r["severity"] == "unknown" and r["state"] == "offline" for r in rows)


def test_unconditional_daily_fresh_row_is_ok(monkeypatch):
    """An unconditional daily store whose latest row is today reads 'ok'."""
    today = market_time.today_et().isoformat()
    monkeypatch.setattr(db, "has_db", lambda: True)
    # every probed table returns a single row carrying every possible date col = today
    row = {"regime_date": today, "snapshot_date": today, "made_at": today, "scan_date": today}
    monkeypatch.setattr(db, "_client", lambda: _FakeClient(rows=[row]))
    stores = {r["table"]: r for r in sh.check_data_stores()}
    for tbl in ("daily_regime", "daily_snapshots", "model_predictions", "scanner_cache"):
        assert stores[tbl]["severity"] == "ok", f"{tbl} should be fresh"


def test_unconditional_daily_missing_row_is_warn(monkeypatch):
    """Table exists but empty → the unconditional dailies are amber (warn), never red."""
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: _FakeClient(rows=[]))
    stores = {r["table"]: r for r in sh.check_data_stores()}
    assert stores["daily_regime"]["severity"] == "warn"
    # a conditional store that's empty is entirely normal → unknown, not warn
    assert stores["exit_signals"]["severity"] == "unknown"


# ── 2026-08-30 audit: 7 previously-unregistered data stores ───────────────────
def test_new_inventory_entries_registered_existence_only():
    """A data-integrity audit found 7 tables cron/the app actively write to
    that `_INVENTORY` never checked — any could silently stop being written
    with zero visibility anywhere, not even 'unknown'. Lock their registration:
    existence-only (unconditional=False), daily cadence, correct writer lane."""
    stores = {s.table: s for s in sh._INVENTORY}
    expected_lanes = {
        "gate_suppressions":         "scan",
        "account_cash":              "broker",
        "account_flows":             "broker",
        "snaptrade_pending_imports": "broker",
        "snaptrade_income_events":   "broker",
        "snaptrade_config":          "broker",
        "judgment_grades":           "interactive",  # no cron lane — manual button only
    }
    for table, lane in expected_lanes.items():
        assert table in stores, f"{table} missing from _INVENTORY"
        assert stores[table].lane == lane
        assert stores[table].unconditional is False
        assert stores[table].cadence == "daily"


def test_judgment_grades_missing_table_reads_as_down(monkeypatch):
    """judgment_grades ('The Judge' F-227 grading harness) was confirmed
    MISSING from production entirely on 2026-08-30 — the exact DDL-not-applied
    class this check exists to catch. It must read 'down'/'missing' in
    isolation, without dragging a sibling existence-only store down with it."""
    monkeypatch.setattr(db, "has_db", lambda: True)
    missing_exc = Exception('relation "public.judgment_grades" does not exist')

    class _PerTableClient:
        def table(self, name):
            if name == "judgment_grades":
                return _FakeQueryBuilder(exc=missing_exc)
            return _FakeQueryBuilder(rows=[])

    monkeypatch.setattr(db, "_client", lambda: _PerTableClient())
    stores = {r["table"]: r for r in sh.check_data_stores()}
    assert stores["judgment_grades"]["severity"] == "down"
    assert stores["judgment_grades"]["state"] == "missing"
    # a sibling existence-only store that's merely empty must not be affected
    assert stores["exit_signals"]["severity"] == "unknown"


# ── ① cron liveness ───────────────────────────────────────────────────────────
def test_cron_liveness_none_heartbeats_is_unknown(monkeypatch):
    """Heartbeat store unavailable (offline or DDL unapplied) → all lanes unknown."""
    monkeypatch.setattr(db, "load_cron_heartbeats", lambda: None)
    lanes = sh.check_cron_liveness()
    assert lanes and all(x["severity"] == "unknown" for x in lanes)


def test_cron_liveness_fresh_ok_and_failed_down(monkeypatch):
    now = market_time.now_et()
    fresh = (now - timedelta(hours=1)).isoformat()
    monkeypatch.setattr(db, "load_cron_heartbeats", lambda: [
        {"lane": "eod", "last_run_at": fresh, "status": "ok"},
        {"lane": "scan", "last_run_at": fresh, "status": "failed", "detail": "boom"},
    ])
    lanes = {x["key"]: x for x in sh.check_cron_liveness()}
    assert lanes["eod"]["severity"] == "ok"
    assert lanes["scan"]["severity"] == "down"          # ran and failed
    assert lanes["premarket"]["severity"] == "unknown"  # no row yet → not a fault


def test_cron_liveness_stale_daily_is_warn_then_down(monkeypatch):
    now = market_time.now_et()
    monkeypatch.setattr(db, "load_cron_heartbeats", lambda: [
        # premarket fires every day; eod / intraday are weekdays_only (#32) and
        # skip the weekend, so a wall-clock "2 days ago" eod row reads ok on a
        # Sunday or Monday. Use an every-day lane so this test isn't weekday-bound.
        {"lane": "premarket", "last_run_at": (now - timedelta(days=2)).isoformat(),  "status": "ok"},
        {"lane": "scan", "last_run_at": (now - timedelta(days=9)).isoformat(),  "status": "ok"},
    ])
    lanes = {x["key"]: x for x in sh.check_cron_liveness()}
    assert lanes["premarket"]["severity"] == "warn"   # 2d: late but not dead
    assert lanes["scan"]["severity"] == "down"  # 9d: dead


# ── ③ providers ───────────────────────────────────────────────────────────────
def test_providers_zero_calls_is_unknown():
    api_health.reset()
    provs = {p["source"]: p for p in sh.check_providers()}
    assert provs["finnhub"]["severity"] == "unknown"


def test_providers_success_is_ok():
    api_health.reset()
    api_health.record("finnhub", "success")
    provs = {p["source"]: p for p in sh.check_providers()}
    assert provs["finnhub"]["severity"] == "ok"


def test_providers_recovered_rate_limit_burst_regrades_to_warn():
    # rate_limits >= 3 makes api_health.get_health() report "red" for the rest
    # of the session (that counter never decays) — but if the most recent call
    # actually succeeded, the diagnostic must not keep flagging it as currently
    # down. This is the exact 2026-08-10 live case: Finnhub hit 429s, Yahoo
    # failover covered it, and a later Finnhub call itself succeeded.
    api_health.reset()
    api_health.record("finnhub", "rate_limit")
    api_health.record("finnhub", "rate_limit")
    api_health.record("finnhub", "rate_limit")
    api_health.record("finnhub", "success")
    assert api_health.get_health("finnhub")["level"] == "red"  # underlying counter still red
    provs = {p["source"]: p for p in sh.check_providers()}
    assert provs["finnhub"]["severity"] == "warn"
    assert "recovered" in provs["finnhub"]["detail"]


def test_providers_still_erroring_stays_down():
    api_health.reset()
    for _ in range(5):
        api_health.record("finnhub", "error", "boom")  # consecutive_errors >= 5 → red, last call is NOT a success
    provs = {p["source"]: p for p in sh.check_providers()}
    assert provs["finnhub"]["severity"] == "down"


def test_providers_quota_only_regrades_to_warn():
    # FMP's free tier restricts live quotes to a small symbol allowlist — any
    # other ticker 402s ("Payment Required") every call, forever. That's a
    # permanent plan boundary, not a fixable incident, so it must never read
    # the same "down" as a misconfigured key or an active rate-limit burst.
    api_health.reset()
    for _ in range(6):
        api_health.record("fmp", "quota", "402 Client Error: Payment Required")
    assert api_health.get_health("fmp")["level"] == "red"  # underlying counter still red
    provs = {p["source"]: p for p in sh.check_providers()}
    assert provs["fmp"]["severity"] == "warn"
    assert "plan/quota limit" in provs["fmp"]["detail"]


def test_providers_quota_then_success_recovers_without_quota_wording():
    # A session that 402'd repeatedly and then had a call actually succeed:
    # the success resets consecutive_errors to 0, so api_health's OWN level
    # computation drops straight to "yellow" (quotas >= 1) — it never reaches
    # "red" at all once a success has landed, so neither "down"-gated re-grade
    # (recovered / quota_only) fires. There is no real scenario where a
    # quota-only history is BOTH "down" and has a trailing success — the two
    # re-grades can't collide in practice, only in a code review's imagination.
    api_health.reset()
    for _ in range(5):
        api_health.record("fmp", "quota", "402 Client Error: Payment Required")
    api_health.record("fmp", "success")
    assert api_health.get_health("fmp")["level"] == "yellow"
    provs = {p["source"]: p for p in sh.check_providers()}
    assert provs["fmp"]["severity"] == "warn"
    assert "recovered" not in provs["fmp"]["detail"]
    assert "plan/quota limit" not in provs["fmp"]["detail"]


def test_providers_quota_mixed_with_real_error_stays_down():
    # A genuinely mixed fault (quota 402s AND a real error/auth/rate-limit
    # class) must NOT be swallowed by the quota-only exemption — only a
    # session where EVERY recorded failure is quota qualifies.
    api_health.reset()
    for _ in range(3):
        api_health.record("fmp", "quota", "402 Client Error: Payment Required")
    for _ in range(3):
        api_health.record("fmp", "error", "boom")
    provs = {p["source"]: p for p in sh.check_providers()}
    assert provs["fmp"]["severity"] == "down"


# ── ④ caches ──────────────────────────────────────────────────────────────────
def test_caches_none_is_unknown_value_is_ok():
    container = {"_port_df_enriched": object(), "_risk_advisor_recs_cache": None}
    caches = {c["key"]: c for c in sh.check_caches(container)}
    assert caches["_port_df_enriched"]["severity"] == "ok"
    assert caches["_risk_advisor_recs_cache"]["severity"] == "unknown"


# ── ⑥ write outcomes ─────────────────────────────────────────────────────────
def test_write_outcome_absent_key_is_unknown():
    """Key never written this session (Grow Today hasn't built yet) → 'unknown',
    NEVER 'ok' — absence must not be mistaken for a confirmed-clean run."""
    outcomes = {r["key"]: r for r in sh.check_write_outcomes({})}
    assert outcomes["_rec_log_save_result"]["severity"] == "unknown"
    assert outcomes["_gate_ledger_save_result"]["severity"] == "unknown"
    assert outcomes["_overflow_rec_save_result"]["severity"] == "unknown"
    # _wl_rec_save_result is written on 📋 Watchlist, not Grow Today — "unknown"
    # here is the EXPECTED common case on any session that hasn't visited it yet.
    assert outcomes["_wl_rec_save_result"]["severity"] == "unknown"
    # Roadmap B2 (2026-09-13) — same reasoning for the 3 new per-page gate-
    # ledger capture keys: each is "unknown" until that specific page is visited.
    assert outcomes["_wl_gate_ledger_save_result"]["severity"] == "unknown"
    assert outcomes["_rb_gate_ledger_save_result"]["severity"] == "unknown"
    assert outcomes["_an_gate_ledger_save_result"]["severity"] == "unknown"
    # C3b-6: Home's Watchlist-lane capture is "unknown" on any session where Home built no lane card.
    assert outcomes["_wl_lane_gate_ledger_save_result"]["severity"] == "unknown"


def test_write_outcome_watchlist_enter_now_error_is_down():
    """Same grading contract as the other two write-outcome keys, applied to
    the new Watchlist ENTER_NOW capture (2026-09-09)."""
    container = {"_wl_rec_save_result": {"attempted": 2, "saved": 0, "error": "boom"}}
    outcomes = {r["key"]: r for r in sh.check_write_outcomes(container)}
    assert outcomes["_wl_rec_save_result"]["severity"] == "down"


def test_write_outcome_watchlist_enter_now_full_save_is_ok():
    container = {"_wl_rec_save_result": {"attempted": 3, "saved": 3, "error": None}}
    outcomes = {r["key"]: r for r in sh.check_write_outcomes(container)}
    assert outcomes["_wl_rec_save_result"]["severity"] == "ok"


def test_write_outcome_watchlist_enter_now_nothing_to_record_is_ok():
    """No ENTER_NOW cards this session (attempted=0) → 'ok', distinct from the
    absent-key 'unknown' case — Watchlist ran and confirmed nothing to log."""
    container = {"_wl_rec_save_result": {"attempted": 0, "saved": 0, "error": None}}
    outcomes = {r["key"]: r for r in sh.check_write_outcomes(container)}
    assert outcomes["_wl_rec_save_result"]["severity"] == "ok"


def test_write_outcome_gate_ledger_b2_keys_error_is_down():
    """The 3 new roadmap-B2 per-page gate-ledger capture keys (2026-09-13)
    follow the identical grading contract as every other write-outcome key —
    added proactively so a silent failure on any of the 3 new capture sites
    (Watchlist/Rebalancer/Analysis) is never a dead diagnostic."""
    container = {
        "_wl_gate_ledger_save_result": {"attempted": 2, "saved": 0, "error": "boom"},
        "_rb_gate_ledger_save_result": {"attempted": 1, "saved": 0, "error": "boom"},
        "_an_gate_ledger_save_result": {"attempted": 1, "saved": 0, "error": "boom"},
    }
    outcomes = {r["key"]: r for r in sh.check_write_outcomes(container)}
    assert outcomes["_wl_gate_ledger_save_result"]["severity"] == "down"
    assert outcomes["_rb_gate_ledger_save_result"]["severity"] == "down"
    assert outcomes["_an_gate_ledger_save_result"]["severity"] == "down"


def test_write_outcome_gate_ledger_b2_keys_nothing_to_record_is_ok():
    """attempted=0 (no suppressed cards that page-visit) → 'ok', not 'unknown' —
    confirms the 3 new keys share the same nothing-to-record-is-ok contract as
    every existing write-outcome key, not a special case."""
    container = {
        "_wl_gate_ledger_save_result": {"attempted": 0, "saved": 0, "error": None},
        "_rb_gate_ledger_save_result": {"attempted": 0, "saved": 0, "error": None},
        "_an_gate_ledger_save_result": {"attempted": 0, "saved": 0, "error": None},
    }
    outcomes = {r["key"]: r for r in sh.check_write_outcomes(container)}
    assert outcomes["_wl_gate_ledger_save_result"]["severity"] == "ok"
    assert outcomes["_rb_gate_ledger_save_result"]["severity"] == "ok"
    assert outcomes["_an_gate_ledger_save_result"]["severity"] == "ok"


def test_write_outcome_error_is_down():
    """A caught exception string in `error` → 'down', and the detail carries
    the actual error text (not just a generic failure label)."""
    container = {"_rec_log_save_result": {"attempted": 3, "saved": 0,
                                           "error": "duplicate key value violates constraint"}}
    outcomes = {r["key"]: r for r in sh.check_write_outcomes(container)}
    row = outcomes["_rec_log_save_result"]
    assert row["severity"] == "down"
    assert "duplicate key value violates constraint" in row["detail"]


def test_write_outcome_partial_save_is_warn():
    """error is None but saved < attempted → 'warn' (partial upsert; some rows
    silently dropped without raising)."""
    container = {"_gate_ledger_save_result": {"attempted": 5, "saved": 2, "error": None}}
    outcomes = {r["key"]: r for r in sh.check_write_outcomes(container)}
    assert outcomes["_gate_ledger_save_result"]["severity"] == "warn"


def test_write_outcome_full_save_is_ok():
    """error is None, saved == attempted > 0 → clean confirmed save → 'ok'."""
    container = {"_gate_ledger_save_result": {"attempted": 4, "saved": 4, "error": None}}
    outcomes = {r["key"]: r for r in sh.check_write_outcomes(container)}
    assert outcomes["_gate_ledger_save_result"]["severity"] == "ok"


def test_write_outcome_nothing_to_record_is_ok_but_distinct_from_absent():
    """attempted == 0, saved == 0, error is None → 'ok', 'nothing to record' —
    a CONFIRMED-clean run. This must be distinguishable from the absent-key
    'unknown' case above (same severity is not enough; the WHOLE point of this
    check is that a clean no-op and a swallowed failure must never look alike,
    and by extension a clean no-op and 'never even attempted' must not either)."""
    container = {"_rec_log_save_result": {"attempted": 0, "saved": 0, "error": None}}
    present = {r["key"]: r for r in sh.check_write_outcomes(container)}
    absent = {r["key"]: r for r in sh.check_write_outcomes({})}
    assert present["_rec_log_save_result"]["severity"] == "ok"
    assert absent["_rec_log_save_result"]["severity"] == "unknown"
    assert present["_rec_log_save_result"]["detail"] != absent["_rec_log_save_result"]["detail"]


def test_write_outcome_malformed_container_never_raises():
    """A container whose .get() raises must degrade gracefully to 'unknown',
    never propagate — matching this module's never-raises contract."""
    class _BoomContainer:
        def get(self, *_a, **_kw):
            raise RuntimeError("boom")

    outcomes = sh.check_write_outcomes(_BoomContainer())
    assert outcomes
    assert all(r["severity"] == "unknown" for r in outcomes)


# ── freshness "due" gating (DST-blindness regression) ─────────────────────────
def test_freshness_does_not_expect_todays_row_before_lane_due_hour(monkeypatch):
    """The blocking bug the Opus review caught: `expected_hour_et` must gate
    "today is due" AFTER the lane's actual fire+write time, or the check
    false-ambers daily. Lock the contract: before the due hour on a trading
    day, the most-recent-expected date is the PRIOR trading day (so today's
    not-yet-written row is NOT flagged stale); after it, today is expected."""
    import datetime as dt
    import pytz
    from stock_analyzer import data as sdata
    et = pytz.timezone("America/New_York")
    monkeypatch.setattr(sdata, "is_trading_day", lambda d: d.weekday() < 5)

    # Wed 2026-08-05 11:00 ET, eod store due at 19:00 → not due yet → expect Tue.
    before = et.localize(dt.datetime(2026, 8, 5, 11, 0))
    monkeypatch.setattr(market_time, "now_et", lambda: before)
    monkeypatch.setattr(market_time, "today_et", lambda: before.date())
    assert sh._last_expected_daily_date(19) < before.date()

    # Same day 20:00 ET → past the due hour → today is expected.
    after = et.localize(dt.datetime(2026, 8, 5, 20, 0))
    monkeypatch.setattr(market_time, "now_et", lambda: after)
    monkeypatch.setattr(market_time, "today_et", lambda: after.date())
    assert sh._last_expected_daily_date(19) == after.date()


# ── expected-fire tightening (2026-08-21: closes the "row survives a total DB
# outage" gap — see check_cron_liveness's docstring and the block comment above
# _LANES) ───────────────────────────────────────────────────────────────────────
def test_last_expected_weekly_date_due_hour_boundary(monkeypatch):
    """Unit-level lock on `_last_expected_weekly_date`: before the lane's
    fire_weekday+hour this week, expected = last week's occurrence; at/after,
    expected = this week's. 2026-08-22 is a Saturday (weekday 5). Self-derives
    ET "now" via market_time.now_et() (mirrors _last_expected_daily_date) —
    monkeypatch that, don't pass `now` as an argument."""
    import datetime as dt
    import pytz
    et = pytz.timezone("America/New_York")

    before = et.localize(dt.datetime(2026, 8, 22, 9, 0))   # before the 10am fire hour
    monkeypatch.setattr(market_time, "now_et", lambda: before)
    assert sh._last_expected_weekly_date(5, 10) == dt.date(2026, 8, 15)

    after = et.localize(dt.datetime(2026, 8, 22, 11, 0))   # after the 10am fire hour
    monkeypatch.setattr(market_time, "now_et", lambda: after)
    assert sh._last_expected_weekly_date(5, 10) == dt.date(2026, 8, 22)


def test_last_expected_weekly_date_returns_none_on_internal_error(monkeypatch):
    """Never raises — a `market_time.now_et()` that blows up must yield None,
    not a crash, mirroring `_last_expected_daily_date`'s fail-safe style."""
    def _boom():
        raise RuntimeError("clock unavailable")
    monkeypatch.setattr(market_time, "now_et", _boom)
    assert sh._last_expected_weekly_date(5, 10) is None


def test_cron_liveness_weekly_outage_regression(monkeypatch):
    """The motivating bug: a DB outage during Saturday's `maintenance` fire
    means the heartbeat write itself never happened, so last week's row
    survives. Age alone (7d4h) is still inside the weekly OK band (8 days),
    but the row predates THIS week's expected fire — must downgrade to warn,
    not read green."""
    import datetime as dt
    import pytz
    et = pytz.timezone("America/New_York")

    now = et.localize(dt.datetime(2026, 8, 22, 15, 0))   # this Saturday, 5h past the 10am fire
    ran = et.localize(dt.datetime(2026, 8, 15, 11, 0))   # LAST week's Saturday fire (only good row)
    monkeypatch.setattr(market_time, "now_et", lambda: now)
    monkeypatch.setattr(db, "load_cron_heartbeats", lambda: [
        {"lane": "maintenance", "last_run_at": ran.isoformat(), "status": "ok"},
    ])
    lanes = {x["key"]: x for x in sh.check_cron_liveness()}
    assert lanes["maintenance"]["severity"] == "warn"
    assert "expected" in lanes["maintenance"]["detail"]
    # The warn names both ways a run can vanish without a row (ThesisLaneKilledByDeploy):
    assert "a DB outage, or the run was killed, e.g. by a redeploy" in lanes["maintenance"]["detail"]
    assert "Railway Deploy Logs" in lanes["maintenance"]["detail"]


def test_cron_liveness_daily_missed_fire_warns_past_due_hour(monkeypatch):
    """Daily equivalent of the regression above: an `eod` row dated yesterday
    reads 'warn' once today's 19:00 ET due hour has passed, but stays 'ok'
    before it — not-yet-due must never amber."""
    import datetime as dt
    import pytz
    from stock_analyzer import data as sdata
    et = pytz.timezone("America/New_York")
    monkeypatch.setattr(sdata, "is_trading_day", lambda d: d.weekday() < 5)

    # 2026-08-20 (Thu) 20:00 ET is the last good row; 2026-08-21 (Fri) is "today".
    ran = et.localize(dt.datetime(2026, 8, 20, 20, 0))
    monkeypatch.setattr(db, "load_cron_heartbeats", lambda: [
        {"lane": "eod", "last_run_at": ran.isoformat(), "status": "ok"},
    ])

    past_due = et.localize(dt.datetime(2026, 8, 21, 20, 0))   # after 19:00 ET
    monkeypatch.setattr(market_time, "now_et", lambda: past_due)
    monkeypatch.setattr(market_time, "today_et", lambda: past_due.date())
    lanes = {x["key"]: x for x in sh.check_cron_liveness()}
    assert lanes["eod"]["severity"] == "warn"

    not_due = et.localize(dt.datetime(2026, 8, 21, 18, 0))    # before 19:00 ET
    monkeypatch.setattr(market_time, "now_et", lambda: not_due)
    monkeypatch.setattr(market_time, "today_et", lambda: not_due.date())
    lanes = {x["key"]: x for x in sh.check_cron_liveness()}
    assert lanes["eod"]["severity"] == "ok"   # not yet due — must never false-amber


def test_cron_liveness_broker_multi_fire_uses_max_hour(monkeypatch):
    """broker fires twice a day (14, 19) — grading must use max()=19, NOT
    min()=14. A missed weekday fire (last-good row is the prior trading day,
    now is past 19:00 ET today) reads warn."""
    import datetime as dt
    import pytz
    from stock_analyzer import data as sdata
    et = pytz.timezone("America/New_York")
    monkeypatch.setattr(sdata, "is_trading_day", lambda d: d.weekday() < 5)

    ran = et.localize(dt.datetime(2026, 8, 20, 20, 0))   # prior trading day (Thu)
    monkeypatch.setattr(db, "load_cron_heartbeats", lambda: [
        {"lane": "broker", "last_run_at": ran.isoformat(), "status": "ok"},
    ])
    now = et.localize(dt.datetime(2026, 8, 21, 20, 0))   # Fri, past 19:00 ET
    monkeypatch.setattr(market_time, "now_et", lambda: now)
    monkeypatch.setattr(market_time, "today_et", lambda: now.date())
    lanes = {x["key"]: x for x in sh.check_cron_liveness()}
    assert lanes["broker"]["severity"] == "warn"


def test_cron_liveness_broker_between_fires_stays_ok(monkeypatch):
    """The discriminating case: at Fri 15:00 ET — past the 14:00 fire but
    BEFORE the 19:00 one — a last-good row from Thu must still read 'ok'.
    grading against min()=14 would false-amber here; only max()=19 is correct
    (a healthy day where only the later fire has written yet is not a miss)."""
    import datetime as dt
    import pytz
    from stock_analyzer import data as sdata
    et = pytz.timezone("America/New_York")
    monkeypatch.setattr(sdata, "is_trading_day", lambda d: d.weekday() < 5)

    ran = et.localize(dt.datetime(2026, 8, 20, 20, 0))   # prior trading day (Thu)
    monkeypatch.setattr(db, "load_cron_heartbeats", lambda: [
        {"lane": "broker", "last_run_at": ran.isoformat(), "status": "ok"},
    ])
    now = et.localize(dt.datetime(2026, 8, 21, 15, 0))   # Fri, between the 14:00 and 19:00 fires
    monkeypatch.setattr(market_time, "now_et", lambda: now)
    monkeypatch.setattr(market_time, "today_et", lambda: now.date())
    lanes = {x["key"]: x for x in sh.check_cron_liveness()}
    assert lanes["broker"]["severity"] == "ok"


def test_cron_liveness_tightening_error_leaves_severity_unchanged(monkeypatch):
    """If `_last_expected_weekly_date` itself blows up, the tightening block's
    own try/except must swallow it and leave the base age-window severity
    untouched — never a worse default than before this feature existed."""
    def _boom(*_a, **_kw):
        raise RuntimeError("boom")
    monkeypatch.setattr(sh, "_last_expected_weekly_date", _boom)
    now = market_time.now_et()
    fresh = (now - timedelta(hours=1)).isoformat()
    monkeypatch.setattr(db, "load_cron_heartbeats", lambda: [
        {"lane": "maintenance", "last_run_at": fresh, "status": "ok"},
    ])
    lanes = {x["key"]: x for x in sh.check_cron_liveness()}
    assert lanes["maintenance"]["severity"] == "ok"   # base age-window result, untouched


def test_cron_liveness_tightening_never_overrides_down_or_unknown(monkeypatch):
    """ok→warn is the ONLY transition this tightening can ever make. A fresh
    'failed' row stays down, an already-stale (past the daily OK window) row
    stays whatever the base age-window logic already gave it (no double
    grading), and a lane with no heartbeat row at all stays unknown."""
    now = market_time.now_et()
    monkeypatch.setattr(db, "load_cron_heartbeats", lambda: [
        {"lane": "eod",  "last_run_at": (now - timedelta(hours=1)).isoformat(), "status": "failed", "detail": "boom"},
        {"lane": "scan", "last_run_at": (now - timedelta(days=2)).isoformat(),  "status": "ok"},
        # broker: no row at all.
    ])
    lanes = {x["key"]: x for x in sh.check_cron_liveness()}
    assert lanes["eod"]["severity"] == "down"      # fresh but FAILED — tightening never runs
    assert lanes["scan"]["severity"] == "warn"     # 2d stale — base logic's own answer, not re-graded
    assert lanes["broker"]["severity"] == "unknown"  # no row at all — never touched


# ── rollup + never-raises ─────────────────────────────────────────────────────
def test_worst_severity_ranking():
    assert sh._worst("ok", "unknown") == "ok"
    assert sh._worst("ok", "warn", "unknown") == "warn"
    assert sh._worst("warn", "down") == "down"


def test_caches_excluded_from_chip_rollup(monkeypatch):
    """An offline cache must NOT push the chip to degraded (cold-load safety)."""
    monkeypatch.setattr(db, "has_db", lambda: True)
    today = market_time.today_et().isoformat()
    row = {"regime_date": today, "snapshot_date": today, "made_at": today, "scan_date": today}
    monkeypatch.setattr(db, "_client", lambda: _FakeClient(rows=[row]))
    now = market_time.now_et()
    monkeypatch.setattr(db, "load_cron_heartbeats", lambda: [
        {"lane": ln, "last_run_at": (now - timedelta(hours=1)).isoformat(), "status": "ok"}
        for ln in ("premarket", "scan", "intraday", "eod", "thesis")
    ])
    api_health.reset()
    api_health.record("finnhub", "success")
    health = sh.compute_health(session_state={"_port_df_enriched": None})  # cache offline
    assert health["chip_severity"] == "ok"  # cache offline did NOT degrade the chip


def test_compute_health_never_raises_and_has_keys(monkeypatch):
    def _boom():
        raise RuntimeError("db exploded")
    monkeypatch.setattr(db, "has_db", _boom)
    monkeypatch.setattr(db, "load_cron_heartbeats", _boom)
    health = sh.compute_health(session_state={})
    for key in ("lanes", "stores", "providers", "caches", "writes", "chip_severity", "n_down", "n_warn"):
        assert key in health


# ── ⑥ write outcomes DO drive the chip (opposite of ④/⑤'s exclusion) ──────────
def test_write_outcome_failure_escalates_chip_to_down(monkeypatch):
    """Positive-inclusion test: unlike check ④ (caches) and ⑤ (reference data),
    which are deliberately excluded from the chip rollup, a swallowed write
    failure surfaced by check ⑥ MUST escalate chip_severity to 'down' — that
    is the entire point of this check existing. Quiet every other check so
    only the write-outcome failure can be driving the result."""
    monkeypatch.setattr(sh, "check_cron_liveness", lambda: [])
    monkeypatch.setattr(sh, "check_data_stores", lambda: [])
    monkeypatch.setattr(sh, "check_providers", lambda: [])
    monkeypatch.setattr(sh, "check_caches", lambda _s=None: [])
    monkeypatch.setattr(sh, "check_reference_data", lambda: [])

    container = {"_gate_ledger_save_result": {"attempted": 3, "saved": 0, "error": "boom"}}
    health = sh.compute_health(session_state=container)
    assert health["chip_severity"] == "down"
    assert health["n_down"] == 1


# ── ⑦ data quality: hot-path exclusion (2026-10-02 review M3) ────────────────

def test_compute_health_skips_check_7_by_default(monkeypatch):
    """Home's hot-path call (no args) must never pay for check ⑦'s DB scan —
    quality must be None, and check_data_quality must not even be called."""
    def _boom(_session_state=None):
        raise AssertionError("check_data_quality must not run when include_quality=False")
    monkeypatch.setattr(sh, "check_data_quality", _boom)
    health = sh.compute_health(session_state={})
    assert health["quality"] is None


def test_compute_health_runs_check_7_when_requested(monkeypatch):
    monkeypatch.setattr(sh, "check_data_quality", lambda _s=None: [
        {"key": "orphan_cache_bundle_cache", "severity": "ok"},
    ])
    health = sh.compute_health(session_state={}, include_quality=True)
    assert health["quality"] == [{"key": "orphan_cache_bundle_cache", "severity": "ok"}]


def test_get_health_cache_built_without_quality_recomputes_when_requested(monkeypatch):
    """A cache entry Home built (include_quality=False, so quality=None) must
    not be served to System Trust's include_quality=True call within the
    same TTL window -- that would silently starve check ⑦ for the rest of
    the cache lifetime."""
    calls = {"n": 0}

    def _quality(_s=None):
        calls["n"] += 1
        return [{"key": "orphan_cache_bundle_cache", "severity": "ok"}]
    monkeypatch.setattr(sh, "check_data_quality", _quality)
    monkeypatch.setattr(sh, "check_cron_liveness", lambda: [])
    monkeypatch.setattr(sh, "check_data_stores", lambda: [])
    monkeypatch.setattr(sh, "check_providers", lambda: [])
    monkeypatch.setattr(sh, "check_caches", lambda _s=None: [])
    monkeypatch.setattr(sh, "check_reference_data", lambda: [])
    monkeypatch.setattr(sh, "check_write_outcomes", lambda _s=None: [])

    import sys
    import types
    fake_st = types.SimpleNamespace(session_state={})
    monkeypatch.setitem(sys.modules, "streamlit", fake_st)

    home_call = sh.get_health()  # Home: include_quality defaults False
    assert home_call["quality"] is None
    assert calls["n"] == 0
    assert "_system_health_cache" in fake_st.session_state

    systrust_call = sh.get_health(include_quality=True)  # same TTL window
    assert systrust_call["quality"] == [{"key": "orphan_cache_bundle_cache", "severity": "ok"}]
    assert calls["n"] == 1

    # A later Home call within the same TTL window must REUSE the now-
    # quality-bearing cache entry, not recompute -- the reverse direction
    # (cheap call after expensive) must never pay twice either.
    home_again = sh.get_health()
    assert home_again["quality"] == [{"key": "orphan_cache_bundle_cache", "severity": "ok"}]
    assert calls["n"] == 1

    # And a second System Trust call must not loop/recompute either.
    systrust_again = sh.get_health(include_quality=True)
    assert systrust_again["quality"] == [{"key": "orphan_cache_bundle_cache", "severity": "ok"}]
    assert calls["n"] == 1


def test_check_data_quality_propagates_none_roster_not_empty_set(monkeypatch):
    """Wiring test for the system_health.py site of 2026-10-02 review M1 --
    a failed holdings read must reach check_orphan_cache_rows as None, not a
    collapsed empty set, or a held ticker with an aging cache row would be
    silently misreported as an undisclosed orphan."""
    from stock_analyzer import db as real_db
    from stock_analyzer import reference_data as real_rd

    monkeypatch.setattr(real_db, "load_holdings_or_none", lambda: None)
    monkeypatch.setattr(real_db, "load_watchlist_or_none", lambda: set())
    monkeypatch.setattr(real_rd, "resolve_universe_or_none", lambda name: ({}, "fresh", None))

    captured = {}

    def _spy(held, watchlist, discovery, **_sector_kw):
        captured["held"] = held
        captured["watchlist"] = watchlist
        captured["discovery"] = discovery
        return [{"key": "orphan_cache_bundle_cache", "severity": "unknown"}]
    monkeypatch.setattr(
        "stock_analyzer.data_maintenance.run_all_checks", _spy,
    )

    rows = sh.check_data_quality({})

    assert captured["held"] is None
    assert rows == [{"key": "orphan_cache_bundle_cache", "severity": "unknown"}]


def test_overflow_write_outcome_is_graded_independently_of_the_buy_log():
    container = {
        "_rec_log_save_result": {"attempted": 2, "saved": 2, "error": None},
        "_overflow_rec_save_result": {"attempted": 3, "saved": 0, "error": "boom"},
    }
    out = {r["key"]: r for r in sh.check_write_outcomes(container)}
    assert out["_rec_log_save_result"]["severity"] == "ok"           # control
    assert out["_overflow_rec_save_result"]["severity"] == "down"
    assert out["_overflow_rec_save_result"]["label"] == "Also-cleared (overflow) log"


# ── weekday-only lanes (intraday / eod) are not "late" over a weekend ─────────
def _et_dt(y, m, d, h=12, mi=0):
    import datetime as dt
    return market_time.ET.localize(dt.datetime(y, m, d, h, mi))


def _grade(monkeypatch, lane, ran, now):
    from stock_analyzer import data as sdata
    monkeypatch.setattr(sdata, "is_trading_day", lambda d: d.weekday() < 5)
    monkeypatch.setattr(market_time, "now_et", lambda: now)
    monkeypatch.setattr(market_time, "today_et", lambda: now.date())
    monkeypatch.setattr(db, "load_cron_heartbeats", lambda: [
        {"lane": lane, "last_run_at": ran.isoformat(), "status": "ok"},
    ])
    return {x["key"]: x for x in sh.check_cron_liveness()}[lane]


@pytest.mark.parametrize("lane", ["eod", "intraday"])
@pytest.mark.parametrize("now_args", [(2026, 8, 22, 12), (2026, 8, 23, 20), (2026, 8, 24, 9)])
def test_weekday_lane_ok_across_weekend(monkeypatch, lane, now_args):
    ran = _et_dt(2026, 8, 21, 17, 30)   # Friday
    r = _grade(monkeypatch, lane, ran, _et_dt(*now_args))
    assert r["severity"] == "ok"


def test_weekday_lane_weekend_note_in_detail(monkeypatch):
    r = _grade(monkeypatch, "eod", _et_dt(2026, 8, 21, 17, 30), _et_dt(2026, 8, 23, 20))
    assert "weekend not counted" in r["detail"]


@pytest.mark.parametrize("lane", ["eod", "intraday"])
def test_weekday_lane_missed_monday_run_warns(monkeypatch, lane):
    r = _grade(monkeypatch, lane, _et_dt(2026, 8, 21, 17, 30), _et_dt(2026, 8, 24, 20))
    assert r["severity"] == "warn"


@pytest.mark.parametrize("lane", ["eod", "intraday"])
def test_weekday_lane_friday_failure_warns_over_weekend(monkeypatch, lane):
    # Last good run Thu 17:30; the Friday run failed without recording. The
    # weekday age on Sunday is only ~26.5h ("ok" on age alone), so the
    # fire_hours_et tightening (expected Friday) is what must turn it amber.
    r = _grade(monkeypatch, lane, _et_dt(2026, 8, 20, 17, 30), _et_dt(2026, 8, 23, 20))
    assert r["severity"] == "warn"


def test_non_weekday_lane_unchanged_on_weekend(monkeypatch):
    # premarket fires daily: Fri 10:00 -> Sun 20:00 is 58h, genuinely late.
    r = _grade(monkeypatch, "premarket", _et_dt(2026, 8, 21, 10), _et_dt(2026, 8, 23, 20))
    assert r["severity"] == "warn"
    assert "weekend not counted" not in r["detail"]


def test_weekday_lane_dst_weekend_ok(monkeypatch):
    import datetime as dt
    import pytz
    ran = pytz.utc.localize(dt.datetime(2026, 10, 30, 21, 30))   # Fri 17:30 EDT
    now = _et_dt(2026, 11, 1, 19)                                 # Sun evening EST
    assert _grade(monkeypatch, "eod", ran, now)["severity"] == "ok"


def test_weekday_lane_dead_a_week_reads_down(monkeypatch):
    r = _grade(monkeypatch, "eod", _et_dt(2026, 8, 14, 17, 30), _et_dt(2026, 8, 21, 20))
    assert r["severity"] == "down"


def test_weekday_age_unit_cases():
    from datetime import timedelta
    f = sh._weekday_age
    # Weekday-only interval: untouched.
    assert f(_et_dt(2026, 8, 20, 12), _et_dt(2026, 8, 19, 12)) == timedelta(hours=24)
    # Fri 17:30 -> Mon 09:00: 63.5h minus a full weekend (48h).
    assert f(_et_dt(2026, 8, 24, 9), _et_dt(2026, 8, 21, 17, 30)) == timedelta(hours=15.5)
    # Ran on a Saturday noon, checked Sunday noon: all weekend -> 0.
    assert f(_et_dt(2026, 8, 23, 12), _et_dt(2026, 8, 22, 12)) == timedelta(0)
    # Ran Saturday noon, checked Monday 06:00: 18h Mon..., = 6h.
    assert f(_et_dt(2026, 8, 24, 6), _et_dt(2026, 8, 22, 12)) == timedelta(hours=6)
    # DST weekend (25h Sunday): Fri 17:30 EDT -> Mon 09:00 EST = 64.5h - 49h.
    assert f(_et_dt(2026, 11, 2, 9), _et_dt(2026, 10, 30, 17, 30)) == timedelta(hours=15.5)
    # Never negative.
    assert f(_et_dt(2026, 8, 20, 12), _et_dt(2026, 8, 21, 12)) == timedelta(0)

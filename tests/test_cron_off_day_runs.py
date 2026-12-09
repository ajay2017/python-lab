"""main(): an off-day run of a weekly lane writes NOTHING (owner 2026-12-08).

A thesis run on a Monday (or maintenance on a Friday) without ALERT_FORCE=1 used
to dispatch the sub-jobs (each skipped on its own weekday guard) and then record
an "ok" heartbeat and ping healthchecks, so a missed Sunday read as healthy.
Now main() returns 0 before any dispatch / heartbeat / ping. Daily lanes keep
their skip-still-counts behaviour.
"""
import datetime as _dt

import pytest

pytestmark = pytest.mark.fast


def _pin_clock(monkeypatch, cr, iso):
    class _Fixed(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            naive = _dt.datetime.fromisoformat(iso)
            return tz.localize(naive) if tz is not None else naive

    monkeypatch.setattr(cr, "datetime", _Fixed)


class _Rec:
    def __init__(self):
        self.heartbeats, self.pings, self.calls, self.logs, self.db_beats = [], [], [], [], []


def _setup(monkeypatch, cr, iso, mode, force):
    rec = _Rec()
    _pin_clock(monkeypatch, cr, iso)
    monkeypatch.setenv("ALERT_RUN_MODE", mode)
    monkeypatch.delenv("ALERT_TEST_EMAIL", raising=False)
    if force:
        monkeypatch.setenv("ALERT_FORCE", "1")
    else:
        monkeypatch.delenv("ALERT_FORCE", raising=False)
    monkeypatch.setattr(cr, "_record_heartbeat",
                        lambda lane, _n, status="ok", detail=None:
                        rec.heartbeats.append((lane, status)))
    monkeypatch.setattr(cr.healthcheck_ping, "ping",
                        lambda *a, **k: rec.pings.append(a) or "sent")
    monkeypatch.setattr(cr.db, "save_cron_heartbeat",
                        lambda *a, **k: rec.db_beats.append(a) or True)
    monkeypatch.setattr(cr, "_notify_failure", lambda *_a, **_k: None)
    monkeypatch.setattr(cr, "_log", lambda msg: rec.logs.append(msg))
    for name in ("_run_thesis", "_run_debrief", "_run_monthly_report", "_run_maintenance"):
        monkeypatch.setattr(cr, name,
                            lambda *_a, _n=name, **_k: rec.calls.append(_n) or 0)
    return rec


def test_thesis_monday_without_force_writes_nothing(monkeypatch):
    import cron_runner as cr
    rec = _setup(monkeypatch, cr, "2026-12-07T07:42:00", "thesis", force=False)
    assert cr.main() == 0
    assert rec.heartbeats == [] and rec.pings == [] and rec.db_beats == []
    assert rec.calls == []
    assert any("off-day run (Mon ET) without ALERT_FORCE=1" in m for m in rec.logs)


def test_thesis_sunday_without_force_runs_all_three_and_records_ok(monkeypatch):
    import cron_runner as cr
    rec = _setup(monkeypatch, cr, "2026-12-06T18:02:00", "thesis", force=False)
    assert cr.main() == 0
    assert rec.calls == ["_run_thesis", "_run_debrief", "_run_monthly_report"]
    assert rec.heartbeats == [("thesis", "ok")]


def test_thesis_monday_with_force_records_a_heartbeat(monkeypatch):
    import cron_runner as cr
    rec = _setup(monkeypatch, cr, "2026-12-07T07:42:00", "thesis", force=True)
    assert cr.main() == 0
    assert rec.heartbeats == [("thesis", "ok")]
    assert rec.calls == ["_run_thesis", "_run_debrief", "_run_monthly_report"]


def test_maintenance_friday_without_force_writes_nothing(monkeypatch):
    import cron_runner as cr
    rec = _setup(monkeypatch, cr, "2026-12-25T10:00:00", "maintenance", force=False)
    assert cr.main() == 0
    assert rec.heartbeats == [] and rec.pings == []
    assert rec.calls == []


def test_maintenance_saturday_runs_and_records(monkeypatch):
    import cron_runner as cr
    rec = _setup(monkeypatch, cr, "2026-12-26T10:00:00", "maintenance", force=False)
    assert cr.main() == 0
    assert rec.calls == ["_run_maintenance"]
    assert rec.heartbeats == [("maintenance", "ok")]


def test_premarket_on_a_non_trading_saturday_still_records_ok(monkeypatch):
    """A DAILY lane's skip is still proof the scheduler fired."""
    import cron_runner as cr
    rec = _setup(monkeypatch, cr, "2026-12-05T08:30:00", "premarket", force=False)
    monkeypatch.delenv("ALERT_RUN_MODE", raising=False)   # premarket is hour-derived
    assert cr.main() == 0
    assert rec.heartbeats == [("premarket", "ok")]
    assert any("not an ET trading day" in m for m in rec.logs)

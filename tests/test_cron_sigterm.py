"""cron_runner SIGTERM handling (ThesisLaneKilledByDeploy, owner 2026-12-08).

Railway stops a running cron container with SIGTERM on a redeploy. The Sun
2026-12-06 thesis run died silently (no email, no heartbeat). Now main() arms a
handler: a mid-run SIGTERM emails, pings /log and writes ONE status="failed"
heartbeat in parallel under a time budget, then exits 143. A SIGTERM during the
end-of-run reporting is ignored so the final heartbeat completes.
"""
import datetime as _dt
import signal
import sys
import threading
import time

import pytest

pytestmark = pytest.mark.fast


def _now(cr):
    return cr._ET.localize(_dt.datetime(2026, 12, 6, 18, 2))


@pytest.fixture
def cr_mod(monkeypatch):
    import cron_runner as cr
    prev_handler = signal.getsignal(signal.SIGTERM)
    emails, beats, exits = [], [], []
    monkeypatch.setattr(cr, "_notify_failure",
                        lambda lane, detail: emails.append((lane, detail)) or True)
    monkeypatch.setattr(cr, "_record_heartbeat",
                        lambda lane, n, status="ok", detail=None:
                        beats.append((lane, status, detail)))
    monkeypatch.setattr(cr, "_hard_exit", lambda code: exits.append(code))
    cr._test_rec = (emails, beats, exits)
    yield cr
    cr._RUN_STATE = None
    signal.signal(signal.SIGTERM, prev_handler)
    del cr._test_rec


def _armed_thesis(cr, step="thesis", done=()):
    cr._arm_sigterm("thesis", _now(cr))
    cr._RUN_STATE["step"] = step
    cr._RUN_STATE["done"].extend(done)


def test_thesis_kill_emails_once_writes_one_failed_heartbeat_and_exits_143(cr_mod):
    cr = cr_mod
    emails, beats, exits = cr._test_rec
    _armed_thesis(cr)
    cr._on_sigterm(signal.SIGTERM, None)
    assert len(emails) == 1 and emails[0][0] == "thesis"
    assert len(beats) == 1 and beats[0][:2] == ("thesis", "failed")
    detail = beats[0][2]
    assert emails[0][1] == detail
    assert "SIGTERM" in detail
    assert "in progress: thesis" in detail
    assert "not run: debrief, monthly" in detail
    assert "started 18:02 ET" in detail
    assert len(detail) <= 200
    assert exits == [143]


def test_mid_debrief_kill_names_what_is_left(cr_mod):
    cr = cr_mod
    emails, beats, exits = cr._test_rec
    _armed_thesis(cr, step="debrief", done=("thesis",))
    cr._on_sigterm(signal.SIGTERM, None)
    detail = beats[0][2]
    assert "in progress: debrief" in detail and "not run: monthly" in detail
    assert "done: thesis" in detail


def test_other_lane_detail_says_the_run_did_not_finish(cr_mod):
    cr = cr_mod
    emails, beats, exits = cr._test_rec
    cr._arm_sigterm("premarket", _now(cr))
    cr._on_sigterm(signal.SIGTERM, None)
    assert "the premarket run did not finish" in beats[0][2]
    assert beats[0][0] == "premarket" and exits == [143]


def test_second_call_is_a_no_op(cr_mod):
    cr = cr_mod
    emails, beats, exits = cr._test_rec
    _armed_thesis(cr)
    cr._on_sigterm(signal.SIGTERM, None)
    cr._on_sigterm(signal.SIGTERM, None)
    assert len(emails) == 1 and len(beats) == 1 and exits == [143]


def test_unarmed_handler_does_nothing(cr_mod):
    cr = cr_mod
    emails, beats, exits = cr._test_rec
    cr._RUN_STATE = None
    cr._on_sigterm(signal.SIGTERM, None)
    assert emails == [] and beats == [] and exits == []


def test_finished_run_lets_the_final_heartbeat_complete(cr_mod):
    cr = cr_mod
    emails, beats, exits = cr._test_rec
    _armed_thesis(cr)
    cr._RUN_STATE["finished"] = True
    cr._on_sigterm(signal.SIGTERM, None)
    assert emails == [] and beats == [] and exits == []


def test_normal_thesis_run_records_one_ok_and_never_notifies(cr_mod, monkeypatch):
    cr = cr_mod
    emails, beats, exits = cr._test_rec
    monkeypatch.setenv("ALERT_RUN_MODE", "thesis")
    monkeypatch.setenv("ALERT_FORCE", "1")
    monkeypatch.delenv("ALERT_TEST_EMAIL", raising=False)
    seen = {}
    def _job(name):
        def _f(*_a, **_k):
            seen[name] = cr._RUN_STATE["step"]
            return 0
        return _f
    monkeypatch.setattr(cr, "_run_thesis", _job("_run_thesis"))
    monkeypatch.setattr(cr, "_run_debrief", _job("_run_debrief"))
    monkeypatch.setattr(cr, "_run_monthly_report", _job("_run_monthly_report"))
    before = signal.getsignal(signal.SIGTERM)
    assert cr.main() == 0
    assert [(b[0], b[1]) for b in beats] == [("thesis", "ok")]
    assert emails == [] and exits == []
    assert seen == {"_run_thesis": "thesis", "_run_debrief": "debrief",
                    "_run_monthly_report": "monthly"}
    assert signal.getsignal(signal.SIGTERM) == before
    assert cr._RUN_STATE is None


def test_handler_restored_when_a_thesis_subjob_raises(cr_mod, monkeypatch):
    cr = cr_mod
    emails, beats, exits = cr._test_rec
    monkeypatch.setenv("ALERT_RUN_MODE", "thesis")
    monkeypatch.setenv("ALERT_FORCE", "1")
    monkeypatch.delenv("ALERT_TEST_EMAIL", raising=False)
    def _boom(*_a, **_k):
        raise RuntimeError("boom")
    monkeypatch.setattr(cr, "_run_thesis", _boom)
    monkeypatch.setattr(cr, "_run_debrief", lambda *_a, **_k: 0)
    monkeypatch.setattr(cr, "_run_monthly_report", lambda *_a, **_k: 0)
    before = signal.getsignal(signal.SIGTERM)
    assert cr.main() == 1
    assert signal.getsignal(signal.SIGTERM) == before
    assert [(b[0], b[1]) for b in beats] == [("thesis", "failed")]
    assert len(emails) == 1            # the ordinary crash email, not a SIGTERM one
    assert cr._RUN_STATE is None


def test_handler_restored_when_a_single_job_raises(cr_mod, monkeypatch):
    cr = cr_mod
    emails, beats, exits = cr._test_rec
    monkeypatch.setenv("ALERT_RUN_MODE", "scan")
    monkeypatch.delenv("ALERT_TEST_EMAIL", raising=False)
    def _boom(*_a, **_k):
        raise RuntimeError("boom")
    monkeypatch.setattr(cr, "_run_scan", _boom)
    before = signal.getsignal(signal.SIGTERM)
    with pytest.raises(RuntimeError):
        cr.main()
    assert signal.getsignal(signal.SIGTERM) == before
    assert cr._RUN_STATE is None
    assert [(b[0], b[1]) for b in beats] == [("scan", "failed")]


def test_report_budget_bounds_the_wait(cr_mod, monkeypatch):
    cr = cr_mod
    emails, beats, exits = cr._test_rec
    release = threading.Event()
    monkeypatch.setattr(cr, "_SIGTERM_REPORT_BUDGET_S", 0.2)
    monkeypatch.setattr(cr, "_record_heartbeat",
                        lambda *_a, **_k: release.wait(30))
    _armed_thesis(cr)
    t0 = time.monotonic()
    try:
        cr._on_sigterm(signal.SIGTERM, None)
        elapsed = time.monotonic() - t0
    finally:
        release.set()
    assert exits == [143]
    assert elapsed < 2.0
    assert len(emails) == 1            # the email thread ran in parallel


def test_email_failure_does_not_stop_the_heartbeat(cr_mod, monkeypatch):
    cr = cr_mod
    emails, beats, exits = cr._test_rec
    def _boom(*_a, **_k):
        raise RuntimeError("smtp down")
    monkeypatch.setattr(cr, "_notify_failure", _boom)
    _armed_thesis(cr)
    cr._on_sigterm(signal.SIGTERM, None)
    assert len(beats) == 1 and exits == [143]


def test_heartbeat_failure_does_not_stop_the_email(cr_mod, monkeypatch):
    cr = cr_mod
    emails, beats, exits = cr._test_rec
    def _boom(*_a, **_k):
        raise RuntimeError("db down")
    monkeypatch.setattr(cr, "_record_heartbeat", _boom)
    _armed_thesis(cr)
    cr._on_sigterm(signal.SIGTERM, None)
    assert len(emails) == 1 and exits == [143]


def test_last_lane_failure_detail_is_appended_only_when_set(cr_mod, monkeypatch):
    cr = cr_mod
    emails, beats, exits = cr._test_rec
    monkeypatch.setattr(cr, "_LAST_LANE_FAILURE_DETAIL", "thesis_blind: x")
    _armed_thesis(cr)
    cr._on_sigterm(signal.SIGTERM, None)
    assert "thesis_blind: x" in beats[0][2]


def test_arm_off_the_main_thread_carries_on_unarmed(cr_mod):
    cr = cr_mod
    out = {}
    def _go():
        out["prev"] = cr._arm_sigterm("scan", _now(cr))
        out["state"] = cr._RUN_STATE
    t = threading.Thread(target=_go)
    t.start()
    t.join()
    assert out["prev"] is None and out["state"] is None


@pytest.mark.skipif(sys.platform == "win32", reason="os.kill(SIGTERM) is POSIX-only")
def test_real_sigterm_runs_the_handler_and_disarm_restores(cr_mod):
    import os
    cr = cr_mod
    emails, beats, exits = cr._test_rec
    before = signal.getsignal(signal.SIGTERM)
    prev = cr._arm_sigterm("thesis", _now(cr))
    os.kill(os.getpid(), signal.SIGTERM)
    time.sleep(0.2)
    assert len(emails) == 1 and len(beats) == 1 and exits == [143]
    cr._disarm_sigterm(prev)
    assert signal.getsignal(signal.SIGTERM) == before

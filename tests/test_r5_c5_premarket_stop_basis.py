"""R5 C5 (SlidingStopTidy item 4): the premarket lane's Stop-basis block must not be
able to kill the alert email. If anything in it raises, the lane records
`held_stop_basis: notice failed (<ExcType>)`, the block's rows / drops are empty, the
computed alerts are still emailed and dedup state is still saved; the lane ends red.
A run where nothing raises is unchanged."""
import datetime

import cron_runner as cr

NOW = datetime.datetime(2026, 10, 30, 8, 30)
_ALERT = {"kind": "stop_breach", "ticker": "AAPL"}


def _run_pm(monkeypatch, payload):
    monkeypatch.setattr(cr, "compute_protective_alerts", lambda **_k: payload)
    monkeypatch.setattr(cr.db, "load_exit_signals_or_none", lambda **_k: None)
    monkeypatch.setattr(cr.db, "load_alert_state", lambda *_a, **_k: {})
    saved = []
    monkeypatch.setattr(cr.db, "save_alert_state", lambda *a, **_k: saved.append(a) or True)
    sent = []
    monkeypatch.setattr(cr, "render_alert_email", lambda *_a, **_k: ("subj", "<p/>"))
    monkeypatch.setattr(cr, "_send_email", lambda *a, **_k: sent.append(a) or True)
    notified = []
    monkeypatch.setattr(cr, "_notify_failure", lambda lane, detail: notified.append((lane, detail)))
    rc = cr._run_premarket(NOW, force=True)
    return rc, sent, notified, saved


def _payload():
    return {"alerts": [_ALERT], "built_at": "x", "errors": [],
            "manual_stops_unreadable": False}


def _boom(*_a, **_k):
    raise KeyError("bad row")


def test_raising_rows_still_sends_email_and_goes_red(monkeypatch):
    monkeypatch.setattr(cr._stop_basis_notice, "rows", _boom)
    rc, sent, notified, saved = _run_pm(monkeypatch, _payload())
    assert rc == 1
    assert "held_stop_basis: notice failed (KeyError)" in cr._LAST_LANE_FAILURE_DETAIL
    assert len(notified) == 1
    assert len(sent) == 1, "a computed breach must still be emailed"
    assert len([s for s in saved if s[2] == cr._PROTECTIVE_ROW]) == 1
    assert saved[0][1] == cr._fingerprint([_ALERT])


def test_raising_drop_rows_still_sends_email_and_goes_red(monkeypatch):
    monkeypatch.setattr(cr._stop_basis_notice, "drop_rows", _boom)
    rc, sent, notified, _saved = _run_pm(monkeypatch, _payload())
    assert rc == 1
    assert "held_stop_basis: notice failed (KeyError)" in cr._LAST_LANE_FAILURE_DETAIL
    assert len(sent) == 1


def test_raising_lane_failure_still_sends_email_and_goes_red(monkeypatch):
    monkeypatch.setattr(cr._stop_basis_notice, "lane_failure", _boom)
    rc, sent, notified, _saved = _run_pm(monkeypatch, _payload())
    assert rc == 1
    assert "held_stop_basis: notice failed (KeyError)" in cr._LAST_LANE_FAILURE_DETAIL
    assert len(sent) == 1


def test_raising_email_lines_still_sends_email_and_goes_red(monkeypatch):
    monkeypatch.setattr(cr._stop_basis_notice, "email_lines", _boom)
    rc, sent, notified, _saved = _run_pm(monkeypatch, _payload())
    assert rc == 1
    assert "held_stop_basis: notice failed (KeyError)" in cr._LAST_LANE_FAILURE_DETAIL
    assert len(sent) == 1


def test_raising_row_log_still_sends_email_and_goes_red(monkeypatch):
    # The per-row log formats r['ticker'] / r['tier']: a row without 'tier' used to raise
    # AFTER the try, before the email. It is inside the try now (same recorded failure).
    monkeypatch.setattr(cr._stop_basis_notice, "rows", lambda *_a, **_k: [{"ticker": "AAPL"}])
    monkeypatch.setattr(cr._stop_basis_notice, "drop_rows", lambda *_a, **_k: [])
    monkeypatch.setattr(cr._stop_basis_notice, "lane_failure", lambda *_a, **_k: None)
    monkeypatch.setattr(cr._stop_basis_notice, "email_lines", lambda *_a, **_k: [])
    rc, sent, notified, saved = _run_pm(monkeypatch, _payload())
    assert rc == 1
    assert "held_stop_basis: notice failed (KeyError)" in cr._LAST_LANE_FAILURE_DETAIL
    assert len(sent) == 1, "a computed breach must still be emailed"
    assert len([s for s in saved if s[2] == cr._PROTECTIVE_ROW]) == 1


def test_nothing_raises_is_green_and_unchanged(monkeypatch):
    rc, sent, notified, _saved = _run_pm(monkeypatch, _payload())
    assert rc == 0 and notified == []
    assert len(sent) == 1
    assert "notice failed" not in (cr._LAST_LANE_FAILURE_DETAIL or "")

"""#34c C2b: the wiring of the SnapTrade connection alarm (cron email + app surfaces).

The decision itself is tested in test_broker_connection_alarm.py. Here: the cron
helper `_record_broker_connection_status` reads the previous row BEFORE the insert,
decides on the in-memory row, then emails (deduped on alert_state row 12), and can
never change the lane's rc; and app.py wiring pinned by AST (no test imports app.py).
"""
import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import cron_runner as cr
from stock_analyzer import broker_connection as bc
from tests._ast_cache import shared_tree, source_segment

pytestmark = pytest.mark.fast

_REPO = Path(__file__).resolve().parent.parent
UTC = timezone.utc


# ── fixtures: accounts / connections that decide() reads as clean / flagged ───
def _accounts(hours_ago=3.0):
    """Two linked accounts refreshed `hours_ago` before now; fills a day behind."""
    stamp = datetime.now(UTC) - timedelta(hours=hours_ago)
    txn = (stamp.date() - timedelta(days=1)).isoformat()
    one = {"id": "a", "brokerage_authorization": "auth-1",
           "sync_status": {"holdings": {"holdings_unavailable": None,
                                        "last_successful_sync": stamp.isoformat()},
                           "transactions": {"last_successful_sync": txn}}}
    return [one, dict(one, id="b")]


_CLEAN_CONN = [{"id": "auth-1", "disabled": False}]
_DISABLED_CONN = [{"id": "auth-1", "disabled": True, "disabled_date": "2026-12-19"}]


def _row_for(*, accounts=None, connections=_CLEAN_CONN, checked=None, read_ok=True, saved=True):
    checked = checked or datetime.now(UTC) - timedelta(hours=1)
    return bc.summarize_status(
        accounts=_accounts() if accounts is None else accounts, connections=connections,
        run_started_at=checked - timedelta(minutes=1), checked_at=checked,
        positions_read_ok=read_ok, snapshot_saved=saved, positions_sig="abc", error=None)


class _Env:
    def __init__(self):
        self.events = []        # ordered record of the calls that matter
        self.emails = []        # (label, subject, html)
        self.alert_saves = []   # dicts
        self.rows = []
        self.logs = []
        self.prev_row = None
        self.prev_raises = False
        self.state = None       # what load_alert_state returns
        self.state_raises = False
        self.save_alert_raises = False
        self.send_result = True
        self.send_raises = False


@pytest.fixture
def env(monkeypatch):
    e = _Env()

    def _load_prev():
        e.events.append("load_prev")
        if e.prev_raises:
            raise RuntimeError("db down")
        return e.prev_row

    def _save_row(row):
        e.events.append("insert")
        e.rows.append(row)
        return True

    def _load_state(row_id=1):
        e.events.append(f"load_state:{row_id}")
        if e.state_raises:
            raise RuntimeError("alert_state read failed")
        return e.state

    def _save_state(emailed_date, fingerprint, row_id=1):
        e.events.append("save_state")
        if e.save_alert_raises:
            raise RuntimeError("alert_state write failed")
        e.alert_saves.append({"date": emailed_date, "fp": fingerprint, "row_id": row_id})
        return True

    def _send(label, subject, html):
        e.events.append("send")
        if e.send_raises:
            raise RuntimeError("resend exploded")
        e.emails.append((label, subject, html))
        return e.send_result

    monkeypatch.setattr(cr.db, "load_latest_broker_connection_status", _load_prev)
    monkeypatch.setattr(cr.db, "save_broker_connection_status", _save_row)
    monkeypatch.setattr(cr.db, "load_alert_state", _load_state)
    monkeypatch.setattr(cr.db, "save_alert_state", _save_state)
    monkeypatch.setattr(cr, "_send_email", _send)
    monkeypatch.setattr(cr, "_log", lambda m, *a, **k: e.logs.append(str(m)))
    return e


def _record(env, monkeypatch, *, accounts=None, connections=_CLEAN_CONN, accounts_none=False,
            read_ok=True, saved=True):
    """Run the real helper with the SnapTrade connections stubbed. Returns None."""
    monkeypatch.setattr(cr.snaptrade_client, "list_connections", lambda: connections)
    cr._record_broker_connection_status(
        cr.datetime.now(cr._ET),
        accounts=None if accounts_none else (_accounts() if accounts is None else accounts),
        positions_read_ok=read_ok, snapshot_saved=saved, positions_sig="abc")


# ── email on a flagged verdict ───────────────────────────────────────────────
def test_flagged_with_email_reasons_sends_and_saves_the_fingerprint_after_delivery(env, monkeypatch):
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    assert len(env.emails) == 1
    label, subject, html = env.emails[0]
    assert label == "broker-connection" and subject == bc.EMAIL_SUBJECT
    assert "disabled" in html and html.startswith("<p>")
    assert env.alert_saves == [{"date": cr.datetime.now(cr._ET).date().isoformat(),
                                "fp": "disabled", "row_id": cr._BROKER_CONN_ROW}]
    assert env.events.index("send") < env.events.index("save_state")


def test_row_12_is_the_dedup_lane_and_is_unique():
    assert cr._BROKER_CONN_ROW == 12
    taken = [v for k, v in vars(cr).items() if k.endswith("_ROW") and isinstance(v, int)
             and k != "_BROKER_CONN_ROW"]
    assert 12 not in taken


def test_an_undelivered_email_saves_nothing_so_the_next_run_retries(env, monkeypatch):
    env.send_result = False
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    assert len(env.emails) == 1
    assert env.alert_saves == []
    assert any("not delivered" in m for m in env.logs)


def test_a_raising_send_saves_nothing_and_does_not_raise(env, monkeypatch):
    env.send_raises = True
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    assert env.alert_saves == []
    assert env.rows, "the status row is still inserted"


# ── nothing to send ──────────────────────────────────────────────────────────
def test_unknown_accounts_none_path_sends_nothing_and_saves_nothing(env, monkeypatch):
    _record(env, monkeypatch, accounts_none=True)
    assert env.emails == [] and env.alert_saves == []
    assert len(env.rows) == 1


def test_partial_read_only_sends_nothing_and_saves_nothing(env, monkeypatch):
    _record(env, monkeypatch, read_ok=False, saved=False)
    v = bc.decide(env.rows[0], now=bc.parse_holdings_stamp(env.rows[0]["checked_at"]))
    assert v["state"] == "flagged" and v["email_reasons"] == []
    assert env.emails == [] and env.alert_saves == []


def test_clean_saves_clear_once_with_no_email(env, monkeypatch):
    env.prev_row = _row_for()
    env.state = {"last_fingerprint": "disabled"}
    _record(env, monkeypatch)
    assert env.emails == []
    assert [s["fp"] for s in env.alert_saves] == ["clear"]
    assert env.alert_saves[0]["row_id"] == cr._BROKER_CONN_ROW


def test_clean_when_already_clear_saves_nothing(env, monkeypatch):
    env.prev_row = _row_for()
    env.state = {"last_fingerprint": "clear"}
    _record(env, monkeypatch)
    assert env.emails == [] and env.alert_saves == []


# ── dedup ────────────────────────────────────────────────────────────────────
def test_same_fingerprint_and_previous_row_flagged_the_same_is_suppressed(env, monkeypatch):
    env.prev_row = _row_for(connections=_DISABLED_CONN)
    env.state = {"last_fingerprint": "disabled"}
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    assert env.emails == [] and env.alert_saves == []
    assert any("suppressed" in m for m in env.logs)


def test_same_fingerprint_but_previous_row_clean_sends_again(env, monkeypatch):
    env.prev_row = _row_for()
    env.state = {"last_fingerprint": "disabled"}
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    assert len(env.emails) == 1


def test_previous_row_none_sends_even_with_a_matching_fingerprint(env, monkeypatch):
    env.prev_row = None          # missing / unreadable: must SEND, not read as "unknown"
    env.state = {"last_fingerprint": "disabled"}
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    assert len(env.emails) == 1


def test_previous_row_unknown_with_matching_fingerprint_is_suppressed(env, monkeypatch):
    env.prev_row = _row_for(accounts=[])   # no accounts -> unknown
    assert bc.decide(env.prev_row, now=bc.parse_holdings_stamp(env.prev_row["checked_at"]))["state"] == "unknown"
    env.state = {"last_fingerprint": "disabled"}
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    assert env.emails == []


def test_a_reason_change_sends(env, monkeypatch):
    env.prev_row = _row_for(connections=_DISABLED_CONN)
    env.state = {"last_fingerprint": "disabled"}
    stale = _accounts(hours_ago=60.0)
    _record(env, monkeypatch, accounts=stale, connections=_DISABLED_CONN)
    assert len(env.emails) == 1
    assert env.alert_saves[0]["fp"] == "disabled|holdings_stale"


# ── ordering ─────────────────────────────────────────────────────────────────
def test_previous_row_is_read_before_the_insert(env, monkeypatch):
    _record(env, monkeypatch)
    assert env.events.index("load_prev") < env.events.index("insert")


def test_email_step_runs_after_the_insert(env, monkeypatch):
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    assert env.events.index("insert") < env.events.index("load_state:12") < env.events.index("send")


def test_email_step_runs_even_when_the_insert_raises(env, monkeypatch):
    def _boom(_row):
        env.events.append("insert")
        raise RuntimeError("write exploded")
    monkeypatch.setattr(cr.db, "save_broker_connection_status", _boom)
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    assert len(env.emails) == 1
    assert any("connection status NOT saved" in m for m in env.logs)


def test_email_step_runs_when_the_insert_returns_false(env, monkeypatch):
    monkeypatch.setattr(cr.db, "save_broker_connection_status", lambda _r: False)
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    assert len(env.emails) == 1


# ── never raises, never changes rc ───────────────────────────────────────────
@pytest.mark.parametrize("which", ["state_raises", "save_alert_raises", "send_raises", "prev_raises"])
def test_nothing_raises_out_of_the_helper(env, monkeypatch, which):
    setattr(env, which, True)
    _record(env, monkeypatch, connections=_DISABLED_CONN)      # must not raise
    assert len(env.rows) == 1


def test_a_failed_previous_row_read_sends_like_a_missing_one(env, monkeypatch):
    env.prev_raises = True
    env.state = {"last_fingerprint": "disabled"}
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    assert len(env.emails) == 1


def test_a_failed_alert_state_read_still_sends(env, monkeypatch):
    env.state_raises = True
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    assert len(env.emails) == 1      # unreadable stored state sends, like a None


def test_unreadable_stored_state_none_sends(env, monkeypatch):
    env.state = None
    env.prev_row = _row_for(connections=_DISABLED_CONN)
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    assert len(env.emails) == 1


def test_lane_rc_is_unchanged_by_the_email_path(env, monkeypatch):
    """Drive the whole lane: rc with the connection email on == rc with the status
    helper swapped for a no-op, for a flagged run whose email raises."""
    real = cr._record_broker_connection_status

    def _drive(helper):
        monkeypatch.setattr(cr.snaptrade_client, "has_snaptrade", lambda: True)
        monkeypatch.setattr(cr.snaptrade_client, "list_accounts", lambda: _accounts())
        monkeypatch.setattr(cr.snaptrade_client, "list_connections", lambda: _DISABLED_CONN)
        monkeypatch.setattr(cr.snaptrade_client, "get_account_positions", lambda _a: [])
        monkeypatch.setattr(cr.snaptrade_client, "get_account_balance", lambda _a: None)
        monkeypatch.setattr(cr.snaptrade_client, "get_account_activities", lambda *_a, **_k: None)
        monkeypatch.setattr(cr.db, "save_broker_position_snapshot", lambda *_a, **_k: True)
        monkeypatch.setattr(cr.db, "save_account_cash", lambda *_a, **_k: True)
        monkeypatch.setattr(cr, "_db_unavailable_detail", lambda: None)
        monkeypatch.setattr(cr, "_notify_broker_failure", lambda *_a, **_k: None)
        monkeypatch.setattr(cr, "_record_broker_connection_status", helper)
        return cr._run_broker(cr.datetime.now(cr._ET), force=True)

    env.send_raises = True
    rc_off = _drive(lambda *_a, **_k: None)
    rc_on = _drive(real)
    assert rc_on == rc_off


# ── dedup state not saved after a delivered email ────────────────────────────
def test_sent_but_dedup_state_returned_false_logs_the_resend_warning(env, monkeypatch):
    monkeypatch.setattr(cr.db, "save_alert_state", lambda *_a, **_k: False)
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    assert len(env.emails) == 1
    assert any("sent but the dedup state was not saved" in m and "may re-send" in m for m in env.logs)
    assert not any(m.startswith("broker: connection email sent (") for m in env.logs)


def test_sent_but_dedup_state_raised_logs_the_resend_warning(env, monkeypatch):
    env.save_alert_raises = True
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    assert len(env.emails) == 1
    assert any("sent but the dedup state was not saved" in m for m in env.logs)


def test_sent_and_saved_logs_the_plain_sent_line(env, monkeypatch):
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    assert any(m.startswith("broker: connection email sent (disabled)") for m in env.logs)


def test_clear_not_saved_is_logged_as_not_recorded(env, monkeypatch):
    env.prev_row = _row_for()
    env.state = {"last_fingerprint": "disabled"}
    monkeypatch.setattr(cr.db, "save_alert_state", lambda *_a, **_k: False)
    _record(env, monkeypatch)
    assert env.emails == []
    assert any("clear was not recorded" in m for m in env.logs)
    assert not any("clear recorded" in m for m in env.logs)


# ── escaping at the HTML sink ────────────────────────────────────────────────
def test_the_email_html_escapes_every_line(env, monkeypatch):
    monkeypatch.setattr(cr.broker_connection, "email_content",
                        lambda _v: {"subject": "s", "body": "a <b>x</b> & y\nsecond <script>"})
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    html = env.emails[0][2]
    assert "<b>" not in html and "<script>" not in html
    assert "&lt;b&gt;" in html and "&amp;" in html and "&lt;script&gt;" in html
    assert html == "<p>" + html[3:-4] + "</p>" and "<br>" in html


def test_the_real_email_body_survives_escaping(env, monkeypatch):
    _record(env, monkeypatch, connections=_DISABLED_CONN)
    html = env.emails[0][2]
    assert "disabled" in html and "No figure was changed" in html


# ── app.py wiring, pinned by AST (no test imports app.py) ────────────────────
_APP = shared_tree(_REPO / "app.py")


def _func(name):
    for node in ast.walk(_APP):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"{name} not found in app.py")


def _calls_named(tree, attr):
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            f = n.func
            if (isinstance(f, ast.Attribute) and f.attr == attr) or (isinstance(f, ast.Name) and f.id == attr):
                out.append(n)
    return out


def test_cached_broker_connection_status_is_cache_data_ttl_120():
    fn = _func("_cached_broker_connection_status")
    ok = False
    for d in fn.decorator_list:
        if (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
                and d.func.attr == "cache_data"):
            kw = {k.arg: k.value for k in d.keywords}
            ok = isinstance(kw.get("ttl"), ast.Constant) and kw["ttl"].value == 120
    assert ok, "must be @st.cache_data(ttl=120, ...)"


def test_home_applies_caveat_drift_before_the_banner_and_the_published_cache():
    # WatchlistHeldSetIgnoresBroker A1: `caveat_drift` is laid over the verdict inside
    # `broker_held.drift_verdict`; Home takes the verdict from `_buy_held_now` (which calls
    # `broker_held.held_state`), so the overlay is still applied before the banner and the publish
    assert not _calls_named(_APP, "caveat_drift")
    assert _calls_named(ast.parse((_REPO / "stock_analyzer" / "broker_held.py").read_text(encoding="utf-8")),
                        "caveat_drift")
    assert _calls_named(_func("_buy_held_now"), "held_state")
    caveat = [c.lineno for c in _calls_named(_APP, "_buy_held_now")
              if c.args and isinstance(c.args[0], ast.Name) and c.args[0].id == "_hd_trades"]
    assert len(caveat) == 1
    render = [c.lineno for c in _calls_named(_APP, "_render_broker_drift")]
    assert render, "Home calls _render_broker_drift"
    assert caveat[0] < min(render)
    publish = [n.lineno for n in ast.walk(_APP)
               if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)
                       and t.slice.value == "_broker_drift_cache" for t in n.targets)]
    assert publish and caveat[0] < min(publish)


def test_render_broker_drift_checks_connection_flagged_before_is_stale():
    fn = _func("_render_broker_drift")
    flagged = [n.lineno for n in ast.walk(fn)
               if isinstance(n, ast.Constant) and n.value == "connection_flagged"]
    stale = [n.lineno for n in ast.walk(fn)
             if isinstance(n, ast.Constant) and n.value == "is_stale"]
    assert flagged and stale and min(flagged) < min(stale)


def test_render_broker_drift_returns_a_caption_tier_for_connection_flagged():
    fn = _func("_render_broker_drift")
    src = source_segment((_REPO / "app.py").read_text(encoding="utf-8"), fn)
    i = src.index('verdict.get("reason") == "connection_flagged"')
    assert 'return "caption"' in src[i:i + 600]


def test_app_compares_no_policy_value_in_the_connection_wiring():
    """Only state strings are compared: the verdict helper and the renderers name
    no constants."""
    for name in ("_broker_connection_verdict", "_render_broker_conn_caveat"):
        for n in ast.walk(_func(name)):
            if isinstance(n, ast.Name):
                assert not n.id.startswith("SNAPTRADE_"), (name, n.id)


def test_the_connection_verdict_helper_never_raises_by_construction():
    fn = _func("_broker_connection_verdict")
    assert any(isinstance(s, ast.Try) for s in fn.body)


def test_render_broker_conn_caveat_delegates_the_choice_to_the_pure_function():
    fn = _func("_render_broker_conn_caveat")
    assert _calls_named(fn, "drift_branch_caveat")
    assert not _calls_named(fn, "drift_caveat_sentence")


def test_connection_flagged_branch_uses_the_never_empty_sentence():
    fn = _func("_render_broker_drift")
    assert _calls_named(fn, "flagged_clean_sentence")
    assert not _calls_named(fn, "drift_caveat_sentence")


def test_net_capital_caveat_is_gated_on_the_frame_state_ok():
    src = (_REPO / "app.py").read_text(encoding="utf-8")
    i = src.index('comparison_caveat_sentence(_conn_v, "this net capital check")')
    window = src[max(0, i - 400):i]
    assert "broker_frame.STATE_OK" in window and "_bf_frame" in window

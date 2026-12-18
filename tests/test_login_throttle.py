"""N1 C3 (LoginThrottle): the login throttle is a process-level store keyed by
client, with an overall backstop, instead of a per-browser-session counter.

The bug: the count lived in st.session_state, so a new browser session started
the count again and the public login rested on password strength alone.
Every value is imported from constants (no threshold literals here).
"""
import threading

import pytest

from stock_analyzer import login_throttle as lt
from stock_analyzer.constants import (
    LOGIN_DELAY_AFTER_FAILS,
    LOGIN_DELAY_SEC,
    LOGIN_GLOBAL_LOCK_AFTER_FAILS,
    LOGIN_GLOBAL_LOCK_SEC,
    LOGIN_GLOBAL_WINDOW_SEC,
    LOGIN_LOCK_AFTER_FAILS,
    LOGIN_LOCK_SEC,
)

T0 = 1_000_000.0


@pytest.fixture(autouse=True)
def _clean_store():
    lt.reset()
    yield
    lt.reset()


def _fail_n(key, n, now=T0, step=0.0):
    res = None
    for i in range(n):
        res = lt.record_failure(key, now + i * step)
    return res


# ── per-client rules (today's values, now per client key) ───────────────────

def test_fresh_client_is_not_locked():
    out = lt.check("1.1.1.1", T0)
    assert out["locked"] is False
    assert out["scope"] is None
    assert out["retry_in"] == 0


def test_no_delay_before_the_delay_threshold():
    res = _fail_n("1.1.1.1", LOGIN_DELAY_AFTER_FAILS - 1)
    assert res["delay_sec"] == 0
    assert res["locked"] is False


def test_delay_starts_at_the_delay_threshold_and_continues():
    res = _fail_n("1.1.1.1", LOGIN_DELAY_AFTER_FAILS)
    assert res["delay_sec"] == LOGIN_DELAY_SEC
    assert res["locked"] is False
    res = lt.record_failure("1.1.1.1", T0)
    assert res["delay_sec"] == LOGIN_DELAY_SEC


def test_lock_at_the_lock_threshold_not_before():
    res = _fail_n("1.1.1.1", LOGIN_LOCK_AFTER_FAILS - 1)
    assert res["locked"] is False
    assert lt.check("1.1.1.1", T0)["locked"] is False
    res = lt.record_failure("1.1.1.1", T0)
    assert res["locked"] is True
    assert res["scope"] == "client"
    assert res["delay_sec"] == 0          # locked: no sleep, the lock speaks
    chk = lt.check("1.1.1.1", T0)
    assert chk == {"locked": True, "retry_in": LOGIN_LOCK_SEC, "scope": "client"}


def test_client_lock_counts_down_and_expires():
    _fail_n("1.1.1.1", LOGIN_LOCK_AFTER_FAILS)
    mid = lt.check("1.1.1.1", T0 + 100)
    assert mid["locked"] is True
    assert mid["retry_in"] == LOGIN_LOCK_SEC - 100
    # last second still locked, then released at exactly the lock time
    assert lt.check("1.1.1.1", T0 + LOGIN_LOCK_SEC - 1)["locked"] is True
    assert lt.check("1.1.1.1", T0 + LOGIN_LOCK_SEC)["locked"] is False


def test_count_restarts_after_a_client_lock_expires():
    _fail_n("1.1.1.1", LOGIN_LOCK_AFTER_FAILS)
    later = T0 + LOGIN_LOCK_SEC
    res = lt.record_failure("1.1.1.1", later)
    assert res["locked"] is False
    assert res["delay_sec"] == 0          # 1st failure of the new round


def test_the_bug_a_new_session_same_client_stays_locked():
    """The old code kept the count in st.session_state: a new session reset
    it. The store is keyed by the client, not the session, so there is no
    per-session state to reset."""
    _fail_n("9.9.9.9", LOGIN_LOCK_AFTER_FAILS)
    # "new browser session": nothing but the key is passed to the store
    assert lt.check("9.9.9.9", T0 + 1)["locked"] is True


def test_a_different_client_is_independent():
    _fail_n("1.1.1.1", LOGIN_LOCK_AFTER_FAILS)
    assert lt.check("2.2.2.2", T0)["locked"] is False
    res = lt.record_failure("2.2.2.2", T0)
    assert res["delay_sec"] == 0 and res["locked"] is False


def test_failure_while_locked_does_not_extend_the_lock():
    _fail_n("1.1.1.1", LOGIN_LOCK_AFTER_FAILS)
    res = lt.record_failure("1.1.1.1", T0 + 100)
    assert res["locked"] is True
    assert res["retry_in"] == LOGIN_LOCK_SEC - 100
    assert lt.check("1.1.1.1", T0 + LOGIN_LOCK_SEC)["locked"] is False


# ── success reset ────────────────────────────────────────────────────────────

def test_success_clears_only_that_clients_count():
    _fail_n("1.1.1.1", LOGIN_LOCK_AFTER_FAILS - 1)
    _fail_n("2.2.2.2", LOGIN_LOCK_AFTER_FAILS - 1)
    lt.record_success("1.1.1.1")
    # 1.1.1.1 starts over; 2.2.2.2 locks on its very next failure
    assert lt.record_failure("1.1.1.1", T0)["locked"] is False
    assert lt.record_failure("2.2.2.2", T0)["locked"] is True


def test_success_does_not_clear_the_global_window():
    # spread over distinct keys so no client lock fires first
    for i in range(LOGIN_GLOBAL_LOCK_AFTER_FAILS - 1):
        lt.record_failure(f"10.0.0.{i}", T0)
    lt.record_success("10.0.0.0")
    res = lt.record_failure("10.9.9.9", T0)
    assert res["locked"] is True and res["scope"] == "global"


def test_success_for_unknown_key_is_harmless():
    lt.record_success("never-seen")
    assert lt.check("never-seen", T0)["locked"] is False


# ── global backstop ──────────────────────────────────────────────────────────

def test_global_lock_at_threshold_across_many_keys():
    for i in range(LOGIN_GLOBAL_LOCK_AFTER_FAILS - 1):
        res = lt.record_failure(f"10.0.0.{i}", T0 + i)
        assert res["locked"] is False
    res = lt.record_failure("10.8.8.8", T0 + LOGIN_GLOBAL_LOCK_AFTER_FAILS)
    assert res["locked"] is True
    assert res["scope"] == "global"
    # any key, even one never seen, is now locked
    chk = lt.check("brand-new", T0 + LOGIN_GLOBAL_LOCK_AFTER_FAILS)
    assert chk["locked"] is True and chk["scope"] == "global"
    assert chk["retry_in"] == LOGIN_GLOBAL_LOCK_SEC


def test_global_lock_expires_and_restarts_the_window():
    for i in range(LOGIN_GLOBAL_LOCK_AFTER_FAILS):
        lt.record_failure(f"10.0.0.{i}", T0)
    assert lt.check("x", T0 + LOGIN_GLOBAL_LOCK_SEC - 1)["locked"] is True
    assert lt.check("x", T0 + LOGIN_GLOBAL_LOCK_SEC)["locked"] is False
    # window starts fresh: one failure is not a lock
    res = lt.record_failure("y", T0 + LOGIN_GLOBAL_LOCK_SEC)
    assert res["locked"] is False


def test_global_window_is_sliding_old_failures_age_out():
    # one failure short of the threshold, then the window passes
    for i in range(LOGIN_GLOBAL_LOCK_AFTER_FAILS - 1):
        lt.record_failure(f"10.0.0.{i}", T0)
    later = T0 + LOGIN_GLOBAL_WINDOW_SEC + 1
    res = lt.record_failure("fresh", later)
    assert res["locked"] is False
    assert lt.check("fresh", later)["locked"] is False


def test_global_window_boundary_failures_inside_window_count():
    for i in range(LOGIN_GLOBAL_LOCK_AFTER_FAILS - 1):
        lt.record_failure(f"10.0.0.{i}", T0)
    inside = T0 + LOGIN_GLOBAL_WINDOW_SEC - 1
    res = lt.record_failure("edge", inside)
    assert res["locked"] is True and res["scope"] == "global"


def test_global_lock_takes_precedence_in_check_over_client_lock():
    # a client lock on 1.1.1.1 and then the global lock: the global message
    # (the longer, form-wide pause) is what the visitor sees
    _fail_n("1.1.1.1", LOGIN_LOCK_AFTER_FAILS)
    for i in range(LOGIN_GLOBAL_LOCK_AFTER_FAILS):
        lt.record_failure(f"10.0.0.{i}", T0)
    assert lt.check("1.1.1.1", T0 + 1)["scope"] == "global"


def test_failure_during_global_lock_does_not_extend_it():
    for i in range(LOGIN_GLOBAL_LOCK_AFTER_FAILS):
        lt.record_failure(f"10.0.0.{i}", T0)
    res = lt.record_failure("late", T0 + 100)
    assert res["locked"] is True and res["scope"] == "global"
    assert lt.check("late", T0 + LOGIN_GLOBAL_LOCK_SEC)["locked"] is False


def test_spoofed_rotating_keys_still_hit_the_global_cap():
    """The per-client limit is useless against an attacker who rotates the key
    (spoofed header); the overall cap still stops them."""
    locked = False
    for i in range(LOGIN_GLOBAL_LOCK_AFTER_FAILS * 2):
        res = lt.record_failure(f"spoof-{i}", T0 + i)
        if res["locked"]:
            locked = True
            break
    assert locked is True
    assert i + 1 == LOGIN_GLOBAL_LOCK_AFTER_FAILS


# ── pruning / bounded memory ─────────────────────────────────────────────────

def test_stale_client_entries_are_pruned():
    for i in range(5):
        lt.record_failure(f"old-{i}", T0)
    assert lt.store_size() >= 5
    horizon = max(LOGIN_LOCK_SEC, LOGIN_GLOBAL_WINDOW_SEC, LOGIN_GLOBAL_LOCK_SEC)
    lt.check("anyone", T0 + horizon + 1)
    assert lt.store_size() == 0


def test_active_client_lock_is_not_pruned_before_it_expires():
    _fail_n("1.1.1.1", LOGIN_LOCK_AFTER_FAILS)
    lt.check("other", T0 + LOGIN_LOCK_SEC - 1)
    assert lt.check("1.1.1.1", T0 + LOGIN_LOCK_SEC - 1)["locked"] is True


def test_global_failure_list_is_pruned():
    for i in range(5):
        lt.record_failure(f"old-{i}", T0)
    lt.check("anyone", T0 + LOGIN_GLOBAL_WINDOW_SEC + 1)
    assert lt.global_failure_count() == 0


# ── clock injection ──────────────────────────────────────────────────────────

def test_no_hidden_clock_now_is_a_parameter():
    # the same far-future / far-past `now` values behave deterministically
    _fail_n("1.1.1.1", LOGIN_LOCK_AFTER_FAILS, now=0.0)
    assert lt.check("1.1.1.1", 1.0)["locked"] is True
    assert lt.check("1.1.1.1", float(LOGIN_LOCK_SEC))["locked"] is False


# ── thread safety ────────────────────────────────────────────────────────────

def test_concurrent_failures_are_all_counted():
    n_threads = 8
    per_thread = 3
    barrier = threading.Barrier(n_threads)

    def worker(i):
        barrier.wait()
        for _ in range(per_thread):
            lt.record_failure(f"thread-key-{i}", T0)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # distinct keys, 3 each: every failure landed in the global window (24
    # is below the global threshold), none lost to a race
    assert LOGIN_GLOBAL_LOCK_AFTER_FAILS > n_threads * per_thread
    assert lt.global_failure_count() == n_threads * per_thread
    assert lt.store_size() == n_threads


def test_concurrent_failures_on_one_key_lock_exactly_once_threshold_reached():
    n = LOGIN_LOCK_AFTER_FAILS
    barrier = threading.Barrier(n)
    results = []

    def worker():
        barrier.wait()
        results.append(lt.record_failure("shared", T0))

    threads = [threading.Thread(target=worker) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(1 for r in results if r["locked"]) == 1
    assert lt.check("shared", T0)["locked"] is True


# ── client_key: header precedence, spoofing, missing headers ────────────────

def test_client_key_prefers_x_real_ip():
    h = {"X-Real-IP": "5.5.5.5", "X-Forwarded-For": "6.6.6.6, 7.7.7.7"}
    assert lt.client_key(h, "8.8.8.8") == "5.5.5.5"


def test_client_key_uses_rightmost_forwarded_entry():
    # the right-most hop is the one our proxy appended; the left-most is
    # whatever the client sent
    h = {"X-Forwarded-For": "6.6.6.6, 7.7.7.7"}
    assert lt.client_key(h, "8.8.8.8") == "7.7.7.7"


def test_client_key_spoofed_leftmost_xff_does_not_change_the_key():
    real = lt.client_key({"X-Forwarded-For": "203.0.113.9"}, None)
    spoofed = lt.client_key({"X-Forwarded-For": "1.2.3.4, 203.0.113.9"}, None)
    assert real == spoofed == "203.0.113.9"


def test_client_key_header_names_are_case_insensitive():
    assert lt.client_key({"x-real-ip": "5.5.5.5"}, None) == "5.5.5.5"
    assert lt.client_key({"X-FORWARDED-FOR": "a, 7.7.7.7"}, None) == "7.7.7.7"


def test_client_key_falls_back_to_fallback_ip():
    assert lt.client_key({}, "8.8.8.8") == "8.8.8.8"
    assert lt.client_key(None, "8.8.8.8") == "8.8.8.8"


def test_client_key_unknown_when_nothing_available():
    assert lt.client_key(None, None) == "unknown"
    assert lt.client_key({}, None) == "unknown"
    assert lt.client_key({}, "") == "unknown"


def test_client_key_blank_headers_are_skipped():
    h = {"X-Real-IP": "  ", "X-Forwarded-For": " , 7.7.7.7 , "}
    assert lt.client_key(h, "8.8.8.8") == "7.7.7.7"
    assert lt.client_key({"X-Real-IP": "", "X-Forwarded-For": ""}, "8.8.8.8") == "8.8.8.8"


def test_client_key_values_are_stripped():
    assert lt.client_key({"X-Real-IP": " 5.5.5.5 "}, None) == "5.5.5.5"


def test_client_key_non_string_values_do_not_raise():
    assert lt.client_key({"X-Real-IP": None, "X-Forwarded-For": 5}, "8.8.8.8") == "8.8.8.8"


def test_client_key_headers_object_that_raises_does_not_raise():
    class Boom:
        def items(self):
            raise RuntimeError("no headers on this runtime")

    assert lt.client_key(Boom(), "8.8.8.8") == "8.8.8.8"


# ── app.py wiring (parse inside the test; never at module level) ────────────

def _check_password_source():
    import ast
    from pathlib import Path

    from tests._ast_cache import shared_tree, source_segment

    path = Path(__file__).resolve().parent.parent / "app.py"
    tree = shared_tree(path)
    src = path.read_bytes().decode("utf-8-sig")
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_check_password":
            return source_segment(src, node)
    raise AssertionError("_check_password not found in app.py")


def test_cookie_validation_runs_before_the_throttle_check():
    seg = _check_password_source()
    cookie_at = seg.index("_validate_auth_cookie(")
    check_at = seg.index("login_throttle.check(")
    assert cookie_at < check_at, (
        "a locked form must never log out a cookie-authenticated owner: the "
        "cookie path has to run BEFORE the throttle lock check")


def test_check_password_uses_the_store_not_session_counters():
    seg = _check_password_source()
    for needle in ("login_throttle.check(", "login_throttle.record_failure(",
                   "login_throttle.record_success(", "login_throttle.client_key("):
        assert needle in seg, needle
    assert "_login_fails" not in seg
    assert "_login_locked_until" not in seg


def test_check_password_has_no_threshold_literals():
    seg = _check_password_source()
    assert "time.sleep(300" not in seg
    assert ">= 10" not in seg and ">= 3" not in seg
    assert "+ 300" not in seg

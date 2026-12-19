"""LLM-1 Part B item 2: per-role LLM health from the cron lanes.

Pure logic (`stock_analyzer/llm_health.py`), the by-model tally in `llm_usage`, the two
`db` helpers for `llm_role_health`, the cron flush, and AST pins on BOTH ends of the wiring
(producer: `cron_runner.main()`'s finally; consumer: the System Trust section of app.py).
The AST trees come from `tests._ast_cache.shared_tree` inside the test functions only.
"""
from __future__ import annotations

import ast
import pathlib
from datetime import date, datetime

import pytest

from stock_analyzer import constants as C
from stock_analyzer import db, llm, llm_health, llm_usage, market_time
from tests._ast_cache import shared_tree

pytestmark = [pytest.mark.fast, pytest.mark.xdist_group(name="llm_health")]

_ROOT = pathlib.Path(__file__).resolve().parent.parent


def _et(y, m, d, hh=9, mm=45):
    return market_time.ET.localize(datetime(y, m, d, hh, mm))


def _res(**kw):
    base = dict(text="t", stop_reason="end_turn", error=None, model="m-served",
                usage=None, requested_model="m-asked")
    base.update(kw)
    return llm.LLMResult(**base)


@pytest.fixture(autouse=True)
def _clean_usage():
    llm_usage.reset()
    yield
    llm_usage.reset()


# ── classify ────────────────────────────────────────────────────────────────

def test_classify_ok_reply_is_all_zero():
    assert llm_health.classify(_res()) == {
        "errors": 0, "refused": 0, "cut_off": 0, "api_errors": 0, "fell_back": 0}


def test_classify_refusal():
    f = llm_health.classify(_res(text=None, stop_reason="refusal", error="refused"))
    assert f["errors"] == 1 and f["refused"] == 1 and f["api_errors"] == 0


def test_classify_max_tokens_json_is_an_error_and_cut_off():
    f = llm_health.classify(_res(text=None, stop_reason="max_tokens",
                                 error="reply cut off at max_tokens", truncated=True))
    assert f["errors"] == 1 and f["cut_off"] == 1 and f["api_errors"] == 0


def test_classify_max_tokens_narrative_is_ok_but_cut_off():
    f = llm_health.classify(_res(stop_reason="max_tokens", truncated=True))
    assert f["errors"] == 0 and f["cut_off"] == 1


def test_classify_exception_and_no_key_are_api_errors():
    boom = _res(text=None, stop_reason=None, error="APITimeoutError: slow")
    nokey = _res(text=None, stop_reason=None, error="no API key")
    for r in (boom, nokey):
        f = llm_health.classify(r)
        assert f["errors"] == 1 and f["api_errors"] == 1 and f["refused"] == 0


def test_classify_fell_back():
    assert llm_health.classify(_res(fell_back=True))["fell_back"] == 1


@pytest.mark.parametrize("junk", [None, object(), "x", 5, {"ok": False}])
def test_classify_a_non_result_never_raises(junk):
    assert llm_health.classify(junk) == {
        "errors": 0, "refused": 0, "cut_off": 0, "api_errors": 0, "fell_back": 0}


# ── rows_for_run ────────────────────────────────────────────────────────────

def _c(calls=3, **kw):
    base = {"calls": calls, "errors": 0, "refused": 0, "cut_off": 0, "api_errors": 0,
            "fell_back": 0, "input_tokens": 10, "output_tokens": 4, "last_error": None}
    base.update(kw)
    return base


def test_rows_skip_zero_call_keys_and_sort_by_role_model():
    tally = {("score", "m2"): _c(2), ("fast", "m1"): _c(0), ("deep", "m9"): _c(5),
             ("score", "m1"): _c(1)}
    rows = llm_health.rows_for_run(tally, lane="eod", ran_at=_et(2026, 12, 18, 16, 30))
    assert [(r["role"], r["model"]) for r in rows] == [
        ("deep", "m9"), ("score", "m1"), ("score", "m2")]
    r = rows[0]
    assert set(r) == {"ran_at", "run_date", "lane", "role", "model", "calls", "errors",
                      "refused", "cut_off", "api_errors", "fell_back", "input_tokens",
                      "output_tokens", "last_error"}
    assert r["lane"] == "eod" and r["calls"] == 5 and r["last_error"] is None


def test_run_date_is_the_et_date_across_utc_midnight():
    ran = _et(2026, 12, 20, 20, 30)          # Sunday 20:30 ET == 2026-12-21 01:30 UTC
    assert ran.astimezone(market_time.pytz.UTC).date() == date(2026, 12, 21)
    r, = llm_health.rows_for_run({("fast", "m"): _c()}, lane="thesis", ran_at=ran)
    assert r["run_date"] == "2026-12-20"
    assert r["ran_at"] == ran.isoformat()


def test_a_dst_change_day_run():
    ran = _et(2027, 3, 14, 9, 45)            # spring-forward Sunday, 09:45 EDT
    r, = llm_health.rows_for_run({("fast", "m"): _c()}, lane="scan", ran_at=ran)
    assert r["run_date"] == "2027-03-14" and r["ran_at"].endswith("-04:00")


def test_last_error_is_truncated_and_model_none_becomes_unknown():
    long = "E" * 1000
    rows = llm_health.rows_for_run(
        {("fast", None): _c(1, errors=1, last_error=long), ("deep", ""): _c(1)},
        lane="eod", ran_at=_et(2026, 12, 18))
    by_role = {r["role"]: r for r in rows}
    assert len(by_role["fast"]["last_error"]) == llm_health.LAST_ERROR_MAX_CHARS == 300
    assert by_role["fast"]["model"] == "unknown" and by_role["deep"]["model"] == "unknown"


def test_counts_are_never_negative_ints():
    r, = llm_health.rows_for_run(
        {("fast", "m"): _c(2, errors=-5, input_tokens=-1, output_tokens=None)},
        lane="eod", ran_at=_et(2026, 12, 18))
    assert r["errors"] == 0 and r["input_tokens"] == 0 and r["output_tokens"] == 0


@pytest.mark.parametrize("bad", [None, [], "x", 5, {"k": 1}, {("fast", "m"): "x"},
                                 {("fast",): _c()}])
def test_bad_tally_gives_empty(bad):
    assert llm_health.rows_for_run(bad, lane="eod", ran_at=_et(2026, 12, 18)) == []


def test_naive_or_missing_clock_gives_empty():
    t = {("fast", "m"): _c()}
    assert llm_health.rows_for_run(t, lane="eod", ran_at=datetime(2026, 12, 18, 9, 0)) == []
    assert llm_health.rows_for_run(t, lane="eod", ran_at=None) == []
    assert llm_health.rows_for_run(t, lane="", ran_at=_et(2026, 12, 18)) == []


# ── summarize ───────────────────────────────────────────────────────────────

TODAY = date(2026, 12, 19)


def _row(day, calls=20, errors=0, role="score", lane="eod", model="m", hh=16, **kw):
    ran = _et(day.year, day.month, day.day, hh, 30)
    base = {"ran_at": ran.isoformat(), "run_date": day.isoformat(), "lane": lane,
            "role": role, "model": model, "calls": calls, "errors": errors, "refused": 0,
            "cut_off": 0, "api_errors": 0, "fell_back": 0, "input_tokens": 100,
            "output_tokens": 50, "last_error": None}
    base.update(kw)
    return base


def test_none_is_none_and_empty_is_empty():
    assert llm_health.summarize(None, today=TODAY) is None
    assert llm_health.summarize([], today=TODAY) == []


def test_window_boundary():
    n = C.LLM_HEALTH_WINDOW_DAYS
    from datetime import timedelta
    inside = TODAY - timedelta(days=n - 1)
    outside = TODAY - timedelta(days=n)
    s = llm_health.summarize([_row(inside, calls=21), _row(outside, calls=99),
                              _row(TODAY, calls=1)], today=TODAY)
    g, = s
    assert g["calls"] == 22 and g["runs"] == 2


def _level(calls, errors):
    g, = llm_health.summarize([_row(TODAY, calls=calls, errors=errors)], today=TODAY)
    return g["level"]


def test_warn_boundaries():
    assert C.LLM_HEALTH_MIN_CALLS == 20 and C.LLM_HEALTH_ERROR_WARN_PCT == 5.0
    assert _level(19, 19) == "few"          # 100% errors but too few calls
    assert _level(20, 1) == "warn"          # exactly 5.0%
    assert _level(20, 0) == "ok"
    assert _level(21, 1) == "ok"            # 4.76%
    assert _level(21, 2) == "warn"


def test_grouping_by_role_lane_model_and_sort_warn_first():
    rows = [_row(TODAY, role="score", lane="eod", errors=0),
            _row(TODAY, role="score", lane="scan", model="m2", errors=0),
            _row(TODAY, role="filter", lane="eod", errors=5)]
    s = llm_health.summarize(rows, today=TODAY)
    assert [(g["role"], g["lane"], g["model"], g["level"]) for g in s] == [
        ("filter", "eod", "m", "warn"), ("score", "eod", "m", "ok"),
        ("score", "scan", "m2", "ok")]


def test_sums_and_last_error_from_the_latest_row_that_has_one():
    from datetime import timedelta
    d1, d2, d3 = TODAY - timedelta(days=2), TODAY - timedelta(days=1), TODAY
    rows = [_row(d1, errors=1, last_error="old", refused=1, fell_back=2),
            _row(d2, errors=2, last_error="newer", cut_off=3, api_errors=1),
            _row(d3, errors=0, last_error=None)]
    g, = llm_health.summarize(rows, today=TODAY)
    assert g["last_error"] == "newer"
    assert (g["calls"], g["errors"], g["refused"], g["cut_off"], g["api_errors"],
            g["fell_back"], g["runs"]) == (60, 3, 1, 3, 1, 2, 3)
    assert (g["input_tokens"], g["output_tokens"]) == (300, 150)
    assert g["error_pct"] == pytest.approx(5.0)
    assert g["last_ran_at"] == _et(d3.year, d3.month, d3.day, 16, 30)


def test_malformed_rows_are_skipped_silently():
    rows = [_row(TODAY, calls=20), {"role": "x"}, "junk", None,
            _row(TODAY, run_date="not-a-date")]
    g, = llm_health.summarize(rows, today=TODAY)
    assert g["calls"] == 20 and g["runs"] == 1


# ── status_line ─────────────────────────────────────────────────────────────

def test_status_unknown():
    assert llm_health.status_line(None) == (
        "unknown", "Couldn't read the cron LLM health table (llm_role_health), so cron "
                   "model errors are not checked here.")


def test_status_info_when_empty():
    n = C.LLM_HEALTH_WINDOW_DAYS
    assert llm_health.status_line([]) == (
        "info", f"No cron LLM calls recorded in the last {n} days. If a lane ran and "
                "called a model, check its log for 'llm_role_health: write FAILED'.")


def test_status_warn_names_each_group_once_and_the_rule():
    n, pct, mn = C.LLM_HEALTH_WINDOW_DAYS, C.LLM_HEALTH_ERROR_WARN_PCT, C.LLM_HEALTH_MIN_CALLS
    s = llm_health.summarize([_row(TODAY, role="filter", lane="scan", model="mm",
                                   calls=40, errors=4),
                              _row(TODAY, role="score", errors=0)], today=TODAY)
    level, text = llm_health.status_line(s)
    assert level == "warn"
    assert (f"filter on the scan lane (mm): 4 of 40 calls failed (10.0%) in the last {n} days."
            in text)
    assert "score on the eod lane" not in text
    assert text.endswith(f"Warns at {pct:g}% with at least {mn} calls.")
    assert text.count("Warns at") == 1


def test_status_ok_still_names_an_unjudged_failing_role():
    # x fails 3 of 3 but is below the call floor: never judged, never read as clean.
    n, pct, mn = C.LLM_HEALTH_WINDOW_DAYS, C.LLM_HEALTH_ERROR_WARN_PCT, C.LLM_HEALTH_MIN_CALLS
    s = llm_health.summarize([_row(TODAY, errors=0), _row(TODAY, role="x", calls=3, errors=3)],
                             today=TODAY)
    assert llm_health.status_line(s) == (
        "ok", f"Cron LLM calls, last {n} days: no role with at least {mn} calls is at or "
              f"above {pct:g}% errors. Too few calls to judge: x on the eod lane "
              f"(3 of 3 failed).")


def test_status_ok_clean():
    n, pct, mn = C.LLM_HEALTH_WINDOW_DAYS, C.LLM_HEALTH_ERROR_WARN_PCT, C.LLM_HEALTH_MIN_CALLS
    s = llm_health.summarize([_row(TODAY, errors=0), _row(TODAY, role="x", calls=3, errors=0)],
                             today=TODAY)
    assert llm_health.status_line(s) == (
        "ok", f"Cron LLM calls, last {n} days: no role with at least {mn} calls is at or "
              f"above {pct:g}% errors.")


def test_status_when_no_role_reaches_the_floor_says_none_is_judged():
    n, mn = C.LLM_HEALTH_WINDOW_DAYS, C.LLM_HEALTH_MIN_CALLS
    s = llm_health.summarize([_row(TODAY, calls=mn - 1, errors=0)], today=TODAY)
    assert llm_health.status_line(s) == (
        "ok", f"Cron LLM calls, last {n} days: no role has {mn} or more calls yet, "
              f"so none is judged.")
    s = llm_health.summarize([_row(TODAY, calls=2, errors=1)], today=TODAY)
    assert llm_health.status_line(s)[1].endswith(
        "Too few calls to judge: score on the eod lane (1 of 2 failed).")


def test_status_warn_also_names_unjudged_failing_roles():
    s = llm_health.summarize([_row(TODAY, calls=40, errors=4),
                              _row(TODAY, role="x", lane="scan", calls=2, errors=2)],
                             today=TODAY)
    level, text = llm_health.status_line(s)
    assert level == "warn"
    assert text.endswith("Too few calls to judge: x on the scan lane (2 of 2 failed).")


# ── table_rows ──────────────────────────────────────────────────────────────

def test_table_rows_shape_and_labels():
    s = llm_health.summarize(
        [_row(TODAY, calls=20, errors=2, last_error="APIError: x", api_errors=2,
              input_tokens=1234567, output_tokens=89),
         _row(TODAY, role="fast", calls=3, errors=0)], today=TODAY)
    t = llm_health.table_rows(s)
    warn, few = t[0], t[1]
    assert list(warn) == ["Role", "Lane", "Model", "Runs", "Calls", "Errors", "Error %",
                          "Refused", "Cut off", "No reply", "Fallbacks", "Tokens in/out",
                          "Last error", "Last run (ET)", "Status"]
    assert warn["Error %"] == "10.0%" and warn["No reply"] == 2
    assert warn["Tokens in/out"] == "1,234,567 / 89"
    assert warn["Last error"] == "APIError: x" and warn["Last run (ET)"] == "2026-12-19 16:30"
    assert warn["Status"] == "⚠️ warn"
    assert few["Status"] == "too few calls" and few["Last error"] == "—"
    assert llm_health.table_rows(None) == [] and llm_health.table_rows([]) == []


# ── llm_usage: the by-model tally ───────────────────────────────────────────

def test_by_model_keys_on_requested_model_and_counts_flags():
    llm_usage.record("score", _res(usage={"input_tokens": 10, "output_tokens": 4}))
    llm_usage.record("score", _res(text=None, stop_reason=None, error="Timeout: x",
                                   usage=None))
    llm_usage.record("score", _res(text=None, stop_reason="refusal", error="refused",
                                   fell_back=True))
    llm_usage.record("fast", _res(requested_model=None, model="only-served"))
    llm_usage.record("fast", _res(requested_model=None, model=None))
    by = llm_usage.snapshot_by_model()
    s = by[("score", "m-asked")]
    assert (s["calls"], s["errors"], s["api_errors"], s["refused"], s["fell_back"]) == (3, 2, 1, 1, 1)
    assert (s["input_tokens"], s["output_tokens"]) == (10, 4)
    assert s["last_error"] == "refused"
    assert by[("fast", "only-served")]["calls"] == 1
    assert by[("fast", "unknown")]["calls"] == 1


def test_per_role_snapshot_is_unchanged_and_by_model_is_a_copy():
    llm_usage.record("fast", _res(usage={"input_tokens": 5, "output_tokens": 2}))
    per_role = llm_usage.snapshot()["fast"]
    assert per_role["calls"] == 1 and per_role["last_model"] == "m-served"
    assert set(per_role) == {"calls", "errors", "last_error", "last_error_at",
                             "input_tokens", "output_tokens", "fell_back", "last_model"}
    snap = llm_usage.snapshot_by_model()
    snap[("fast", "m-asked")]["calls"] = 99
    assert llm_usage.snapshot_by_model()[("fast", "m-asked")]["calls"] == 1


def test_reset_clears_both_tallies_and_record_never_raises():
    llm_usage.record("fast", _res())
    llm_usage.record("fast", None)
    llm_usage.record("fast", object())
    assert llm_usage.snapshot_by_model()[("fast", "m-asked")]["calls"] == 1
    llm_usage.reset()
    assert llm_usage.snapshot() == {} and llm_usage.snapshot_by_model() == {}


# ── db: save / load ─────────────────────────────────────────────────────────

class _Res:
    def __init__(self, data):
        self.data = data


class _Q:
    def __init__(self, client):
        self.c = client
        self.start = 0

    # writer
    def upsert(self, records, **kwargs):
        self.c.calls.append((records, kwargs))
        if self.c.raises:
            raise RuntimeError("boom")
        return self

    # reader
    def select(self, cols):
        self.c.selects.append(cols)
        return self

    def gte(self, col, val):
        self.c.filters.append((col, val))
        return self

    def order(self, col):
        self.c.orders.append(col)
        return self

    def range(self, a, b):
        self.start = a
        return self

    def execute(self):
        if self.c.raises:
            raise RuntimeError("table missing")
        if self.start == 0 and self.c.data is not None:
            return _Res(self.c.data)
        return _Res([] if self.c.data is not None else self.c.data)


class _Client:
    def __init__(self, raises=False, data=None):
        self.calls, self.raises, self.data = [], raises, data
        self.selects, self.filters, self.orders = [], [], []

    def table(self, name):
        assert name == "llm_role_health"
        return _Q(self)


def _good():
    return llm_health.rows_for_run({("score", "m"): _c(5, errors=1, last_error="x")},
                                   lane="eod", ran_at=_et(2026, 12, 18, 16, 30))


@pytest.fixture
def client(monkeypatch):
    c = _Client()
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "_client", lambda: c)
    return c


def test_save_upserts_with_the_unique_key_and_ignore_duplicates(client):
    assert db.save_llm_role_health(_good()) is True
    (records, kwargs), = client.calls
    assert kwargs == {"on_conflict": "lane,ran_at,role,model", "ignore_duplicates": True}
    r, = records
    assert r["lane"] == "eod" and r["role"] == "score" and r["model"] == "m"
    assert r["calls"] == 5 and r["errors"] == 1 and r["last_error"] == "x"
    assert r["run_date"] == "2026-12-18" and r["ran_at"].startswith("2026-12-18T16:30")


def test_save_readonly_no_db_and_empty_are_false_and_never_call_the_client(monkeypatch, client):
    monkeypatch.setattr(db, "is_readonly", lambda: True)
    assert db.save_llm_role_health(_good()) is False
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "has_db", lambda: False)
    assert db.save_llm_role_health(_good()) is False
    monkeypatch.setattr(db, "has_db", lambda: True)
    assert db.save_llm_role_health([]) is False
    assert db.save_llm_role_health(None) is False
    assert client.calls == []


def test_save_drops_bad_rows_and_is_false_when_none_are_left(client):
    good = _good()[0]
    bad = [{**good, "lane": ""}, {**good, "ran_at": None}, {**good, "run_date": None},
           {**good, "role": ""}, {**good, "model": ""}, {**good, "calls": 0}, "x", None]
    assert db.save_llm_role_health(bad) is False
    assert client.calls == []
    assert db.save_llm_role_health(bad + [good]) is True
    assert len(client.calls[0][0]) == 1


def test_a_failed_save_returns_false_records_the_error_and_never_raises(monkeypatch):
    c = _Client(raises=True)
    errs = []
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "_client", lambda: c)
    monkeypatch.setattr(db, "_record_db_error", lambda m: errs.append(m))
    assert db.save_llm_role_health(_good()) is False
    assert len(c.calls) == 1 and errs and errs[0].startswith("llm_role_health_write:")


def test_the_writer_has_no_plain_insert_path():
    tree = shared_tree(_ROOT / "stock_analyzer" / "db.py")
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "save_llm_role_health")
    attrs = {c.func.attr for c in ast.walk(fn)
             if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)}
    assert "insert" not in attrs and "upsert" in attrs


def test_load_returns_rows_filtered_by_since_date(monkeypatch):
    c = _Client(data=[{"id": 1, "run_date": "2026-12-18"}, {"id": 2, "run_date": "2026-12-19"}])
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: c)
    out = db.load_llm_role_health_or_none("2026-12-13")
    assert [r["id"] for r in out] == [1, 2]
    assert ("run_date", "2026-12-13") in c.filters and c.orders[0] == "ran_at"


def test_load_empty_table_is_an_empty_list_not_none(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: _Client(data=[]))
    assert db.load_llm_role_health_or_none("2026-12-13") == []


def test_load_failure_and_no_db_are_none(monkeypatch):
    errs = []
    monkeypatch.setattr(db, "_record_db_error", lambda m: errs.append(m))
    monkeypatch.setattr(db, "has_db", lambda: False)
    assert db.load_llm_role_health_or_none("2026-12-13") is None
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: _Client(raises=True))
    assert db.load_llm_role_health_or_none("2026-12-13") is None
    assert errs and errs[0].startswith("llm_role_health_read:")


def test_the_table_is_in_the_system_health_inventory():
    from stock_analyzer import system_health as sh
    st = [s for s in sh._INVENTORY if s.table == "llm_role_health"]
    assert len(st) == 1 and st[0].unconditional is False


# ── cron: _flush_llm_health ─────────────────────────────────────────────────

@pytest.fixture
def cr_mod():
    import cron_runner as cr
    return cr


def test_flush_logs_skipped_when_the_run_made_no_llm_call(monkeypatch, cr_mod, capsys):
    monkeypatch.setattr(cr_mod.db, "save_llm_role_health",
                        lambda rows: pytest.fail("must not save"))
    cr_mod._flush_llm_health("eod", _et(2026, 12, 18, 16, 30))
    assert "llm_role_health: skipped (no LLM calls this run)." in capsys.readouterr().out


def test_flush_saves_the_run_tally_and_logs_the_row_count(monkeypatch, cr_mod, capsys):
    llm_usage.record("score", _res())
    llm_usage.record("fast", _res())
    saved = []
    monkeypatch.setattr(cr_mod.db, "save_llm_role_health",
                        lambda rows: saved.append(rows) or True)
    cr_mod._flush_llm_health("eod", _et(2026, 12, 18, 16, 30))
    assert [r["role"] for r in saved[0]] == ["fast", "score"]
    assert {r["lane"] for r in saved[0]} == {"eod"}
    assert "llm_role_health: 2 row(s) saved." in capsys.readouterr().out


def test_flush_logs_a_failed_write(monkeypatch, cr_mod, capsys):
    llm_usage.record("score", _res())
    monkeypatch.setattr(cr_mod.db, "save_llm_role_health", lambda rows: False)
    cr_mod._flush_llm_health("eod", _et(2026, 12, 18, 16, 30))
    assert ("llm_role_health: write FAILED (table missing or DB error; lane unaffected)."
            in capsys.readouterr().out)


def test_flush_never_raises_when_the_db_or_the_tally_raises(monkeypatch, cr_mod, capsys):
    llm_usage.record("score", _res())

    def _boom(*a, **k):
        raise RuntimeError("db exploded")
    monkeypatch.setattr(cr_mod.db, "save_llm_role_health", _boom)
    cr_mod._flush_llm_health("eod", _et(2026, 12, 18, 16, 30))       # must not raise
    out = capsys.readouterr().out
    assert "llm_role_health: UNCAUGHT — RuntimeError (ignored — lane unaffected)" in out

    monkeypatch.setattr(cr_mod.llm_usage, "snapshot_by_model", _boom)
    cr_mod._flush_llm_health("eod", _et(2026, 12, 18, 16, 30))       # must not raise
    assert "UNCAUGHT — RuntimeError" in capsys.readouterr().out


# ── wiring: both ends pinned ────────────────────────────────────────────────

def _calls_named(node, name):
    out = []
    for c in ast.walk(node):
        if isinstance(c, ast.Call):
            f = c.func
            fn = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else None)
            if fn == name:
                out.append(c)
    return out


def test_main_flushes_in_the_finally_after_every_heartbeat_and_before_the_disarm():
    tree = shared_tree(_ROOT / "cron_runner.py")
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    tries = [n for n in ast.walk(main) if isinstance(n, ast.Try) and n.finalbody
             and _calls_named(ast.Module(body=n.finalbody, type_ignores=[]), "_disarm_sigterm")]
    assert len(tries) == 1
    t = tries[0]
    final = ast.Module(body=t.finalbody, type_ignores=[])
    flush = _calls_named(final, "_flush_llm_health")
    disarm = _calls_named(final, "_disarm_sigterm")
    assert len(flush) == 1 and len(disarm) == 1
    assert flush[0].lineno < disarm[0].lineno
    # The flush is wrapped so nothing in it reaches the lane's outcome, and the finally
    # never returns or raises (it must not replace rc or the exception in flight).
    assert not [n for n in ast.walk(final) if isinstance(n, (ast.Return, ast.Raise))]
    # Every heartbeat call in main() sits inside the try body, i.e. runs before the finally.
    body = ast.Module(body=t.body, type_ignores=[])
    assert len(_calls_named(body, "_record_heartbeat")) >= 3
    assert not _calls_named(final, "_record_heartbeat")
    args = [a.id for a in flush[0].args if isinstance(a, ast.Name)]
    assert args == ["_lane", "now_et"]


def test_flush_is_the_producer_end():
    tree = shared_tree(_ROOT / "cron_runner.py")
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "_flush_llm_health")
    assert _calls_named(fn, "rows_for_run") and _calls_named(fn, "snapshot_by_model")
    assert _calls_named(fn, "save_llm_role_health")


def test_app_py_is_the_consumer_end():
    tree = shared_tree(_ROOT / "app.py")
    assert _calls_named(tree, "load_llm_role_health_or_none")
    for name in ("summarize", "status_line", "table_rows", "window_start", "heading"):
        assert any(isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name)
                   and c.func.value.id == "_llm_health"
                   for c in _calls_named(tree, name)), name
    # The loaded rows are what summarize() is fed (not a stale / other source).
    assert any(isinstance(a, ast.Call) and _calls_named(a, "load_llm_role_health_or_none")
               for c in _calls_named(tree, "summarize") for a in c.args)


def test_window_start_and_heading():
    from datetime import timedelta
    n = C.LLM_HEALTH_WINDOW_DAYS
    assert llm_health.window_start(TODAY) == TODAY - timedelta(days=n - 1)
    assert llm_health.heading() == f"Cron lanes, last {n} days"


def test_user_guide_numbers_match_the_constants():
    # The User Guide line is a plain literal (not an f-string): pin it to the constants
    # so a value change fails here instead of leaving the guide stale.
    pct, mn = C.LLM_HEALTH_ERROR_WARN_PCT, C.LLM_HEALTH_MIN_CALLS
    app_src = (_ROOT / "app.py").read_text(encoding="utf-8")
    assert f"fails at least {pct:g}% of {mn}+ calls on one lane and model" in app_src


def test_app_py_has_no_constants_alias_for_the_health_window():
    # The window math and heading come from llm_health, not an attribute-form
    # constants alias the POLICY_DECISION_IN_RENDER ratchet can't see.
    app_src = (_ROOT / "app.py").read_text(encoding="utf-8")
    assert "_llm_health_consts" not in app_src

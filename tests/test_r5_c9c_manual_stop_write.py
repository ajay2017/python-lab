"""R5 C9c (ManualStopSplit, write side): the compare-and-set that persists a split-adjusted
manual stop, the loader / save changes, the gate module's write helpers and wording, and the
app.py wiring (Apply, the Save button, the flash, the badge, the fetch cache).
Spec: docs/plans/r5-c9-manual-stop-split.md section 2 "Write side (C9c)" and section 3.
"""
import ast
import re
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import db
from stock_analyzer import manual_stop_split as m
from stock_analyzer import stop_breach_timing as sbt
from tests._ast_cache import parse_file_cached

_ROOT = Path(__file__).resolve().parent.parent
_APP = (_ROOT / "app.py").read_text(encoding="utf-8")
ET = "America/New_York"
TODAY = date(2026, 12, 9)


def _splits(*pairs):
    return pd.Series([r for _d, r in pairs],
                     index=pd.DatetimeIndex([pd.Timestamp(d, tz=ET) for d, _r in pairs]))


def _row(price=100.0, set_at="2026-12-01T15:00:00+00:00", **extra):
    return {"stop_price": price, "set_at": set_at, "note": "", "source_action": "", **extra}


# ── a fake supabase chain ────────────────────────────────────────────────────

class _Exec:
    def __init__(self, data): self.data = data


class _Builder:
    def __init__(self, client, table):
        self.c, self.table, self.op, self.payload, self.filters = client, table, None, None, []

    def select(self, cols="*"):
        self.op, self.payload = "select", cols
        return self

    def update(self, payload):
        self.op, self.payload = "update", payload
        return self

    def upsert(self, payload, on_conflict=None):
        self.op, self.payload = "upsert", dict(payload)
        return self

    def eq(self, col, val):
        self.filters.append((col, val))
        return self

    def execute(self):
        self.c.calls.append((self.table, self.op, self.payload, list(self.filters)))
        exc = self.c.raise_for(self.op, self.payload)
        if exc is not None:
            raise exc
        if self.op == "select":
            return _Exec(self.c.rows)
        if self.op == "update":
            return _Exec(self.c.update_rows)
        return _Exec([self.payload])


class _Client:
    def __init__(self, rows=None, update_rows=None, raiser=None):
        self.rows, self.update_rows, self.calls = rows or [], update_rows or [], []
        self._raiser = raiser

    def raise_for(self, op, payload):
        return self._raiser(op, payload) if self._raiser else None

    def table(self, name):
        return _Builder(self, name)


def _patch(monkeypatch, client, *, has=True, readonly=False):
    monkeypatch.setattr(db, "has_db", lambda: has)
    monkeypatch.setattr(db, "is_readonly", lambda: readonly)
    monkeypatch.setattr(db, "_client", lambda: client)
    monkeypatch.setattr(db, "_record_db_error", lambda *_a, **_k: None)


# ── db.adjust_manual_stop_for_split ──────────────────────────────────────────

def test_compare_and_set_true_when_a_row_matched(monkeypatch):
    c = _Client(update_rows=[{"ticker": "AAA"}])
    _patch(monkeypatch, c)
    assert db.adjust_manual_stop_for_split("aaa", 100.0, 50.0, date(2026, 12, 3)) is True
    table, op, payload, filters = c.calls[0]
    assert (table, op) == ("manual_stops", "update")
    assert payload == {"stop_price": 50.0, "split_adjusted_through": "2026-12-03",
                       "split_adjusted_from": 100.0}
    # set_at / note / source_action are never written
    assert not {"set_at", "note", "source_action"} & set(payload)
    assert filters == [("ticker", "AAA"), ("stop_price", 100.0)]


def test_compare_and_set_false_when_no_row_matched(monkeypatch):
    _patch(monkeypatch, _Client(update_rows=[]))
    assert db.adjust_manual_stop_for_split("AAA", 100.0, 50.0, date(2026, 12, 3)) is False


def test_compare_and_set_none_on_a_failed_write(monkeypatch):
    def boom(op, payload):
        return RuntimeError("down")
    _patch(monkeypatch, _Client(raiser=boom))
    assert db.adjust_manual_stop_for_split("AAA", 100.0, 50.0, date(2026, 12, 3)) is None


def test_compare_and_set_none_for_the_readonly_viewer_and_without_a_db(monkeypatch):
    c = _Client(update_rows=[{"ticker": "AAA"}])
    _patch(monkeypatch, c, readonly=True)
    assert db.adjust_manual_stop_for_split("AAA", 100.0, 50.0, date(2026, 12, 3)) is None
    _patch(monkeypatch, c, has=False)
    assert db.adjust_manual_stop_for_split("AAA", 100.0, 50.0, date(2026, 12, 3)) is None
    assert c.calls == []                         # nothing was sent either time


@pytest.mark.parametrize("args", [
    ("", 100.0, 50.0, date(2026, 12, 3)), ("AAA", 0, 50.0, date(2026, 12, 3)),
    ("AAA", 100.0, -1, date(2026, 12, 3)), ("AAA", "x", 50.0, date(2026, 12, 3)),
    ("AAA", 100.0, float("nan"), date(2026, 12, 3)), ("AAA", 100.0, 50.0, None),
    ("AAA", 100.0, 50.0, "garbage"),
])
def test_compare_and_set_none_for_bad_arguments(monkeypatch, args):
    c = _Client(update_rows=[{"ticker": "AAA"}])
    _patch(monkeypatch, c)
    assert db.adjust_manual_stop_for_split(*args) is None and c.calls == []


# ── db.load_manual_stops_or_none ─────────────────────────────────────────────

def test_loader_selects_star_and_reads_the_new_columns(monkeypatch):
    c = _Client(rows=[{"ticker": "aaa", "stop_price": 50, "set_at": "x", "note": None,
                       "source_action": None, "split_adjusted_through": "2026-12-03",
                       "split_adjusted_from": "100.0"}])
    _patch(monkeypatch, c)
    out = db.load_manual_stops_or_none()
    assert c.calls[0][2] == "*"
    assert out["AAA"]["split_adjusted_through"] == date(2026, 12, 3)
    assert out["AAA"]["split_adjusted_from"] == 100.0
    assert out["AAA"]["stop_price"] == 50.0 and out["AAA"]["note"] == ""


def test_loader_without_the_columns_reads_none(monkeypatch):      # the DDL not run
    _patch(monkeypatch, _Client(rows=[{"ticker": "AAA", "stop_price": 5, "set_at": "x"}]))
    r = db.load_manual_stops_or_none()["AAA"]
    assert r["split_adjusted_through"] is None and r["split_adjusted_from"] is None


@pytest.mark.parametrize("bad", ["garbage", "", 12, "2026-13-45", None])
def test_loader_a_malformed_date_never_fails_the_load(monkeypatch, bad):
    _patch(monkeypatch, _Client(rows=[
        {"ticker": "AAA", "stop_price": 5, "set_at": "x", "split_adjusted_through": bad,
         "split_adjusted_from": "nope"},
        {"ticker": "BBB", "stop_price": 6, "set_at": "x"}]))
    out = db.load_manual_stops_or_none()
    assert set(out) == {"AAA", "BBB"}
    assert out["AAA"]["split_adjusted_through"] is None and out["AAA"]["split_adjusted_from"] is None


def test_loader_keeps_its_three_states(monkeypatch):
    _patch(monkeypatch, _Client(rows=[]))
    assert db.load_manual_stops_or_none() == {}
    _patch(monkeypatch, _Client(), has=False)
    assert db.load_manual_stops_or_none() is None


# ── db.save_manual_stop ──────────────────────────────────────────────────────

def test_save_nulls_the_audit_columns(monkeypatch):
    c = _Client()
    _patch(monkeypatch, c)
    assert db.save_manual_stop("aaa", 48.0, note="n", source_action="manual") is True
    payload = c.calls[0][2]
    assert payload["split_adjusted_through"] is None and payload["split_adjusted_from"] is None
    assert payload["ticker"] == "AAA" and payload["stop_price"] == 48.0


def test_save_retries_once_without_the_columns_when_they_are_unknown(monkeypatch):
    def raiser(op, payload):
        if "split_adjusted_through" in payload:
            return RuntimeError("Could not find the 'split_adjusted_from' column of "
                                "'manual_stops' in the schema cache")
        return None
    c = _Client(raiser=raiser)
    _patch(monkeypatch, c)
    assert db.save_manual_stop("AAA", 48.0) is True
    assert len(c.calls) == 2
    assert "split_adjusted_through" not in c.calls[1][2] and "split_adjusted_from" not in c.calls[1][2]
    assert c.calls[1][2]["stop_price"] == 48.0


def test_save_does_not_retry_for_an_unrelated_failure(monkeypatch, capsys):
    errs = []
    monkeypatch.setattr(db.st, "error", lambda msg, *a, **k: errs.append(msg))
    c = _Client(raiser=lambda op, p: RuntimeError("connection reset"))
    _patch(monkeypatch, c)
    assert db.save_manual_stop("AAA", 48.0) is False
    assert len(c.calls) == 1 and errs            # one try, the old error shown


def test_save_fails_when_the_retry_fails_too(monkeypatch):
    monkeypatch.setattr(db.st, "error", lambda *a, **k: None)
    c = _Client(raiser=lambda op, p: RuntimeError(
        "Could not find the 'split_adjusted_through' column of 'manual_stops' in the schema "
        "cache (PGRST204)"))
    _patch(monkeypatch, c)
    assert db.save_manual_stop("AAA", 48.0) is False and len(c.calls) == 2


def test_save_readonly_is_a_no_op(monkeypatch):
    c = _Client()
    _patch(monkeypatch, c, readonly=True)
    assert db.save_manual_stop("AAA", 48.0) is False and c.calls == []


# ── write_values + idempotence ───────────────────────────────────────────────

def _screen(row, splits, today=TODAY):
    return m.screen({"AAA": row}, {"AAA": splits}, today)


def test_write_values_feed_the_compare_and_set_keyword_for_keyword():
    r = _screen(_row(101.0), _splits(("2026-12-03", 2.0)))
    wv = m.write_values(r["adjusted"][0])
    assert wv == {"ticker": "AAA", "expected_price": 101.0, "new_price": 50.5,
                  "adjusted_through": date(2026, 12, 3)}
    # the expected price IS the number the loader returned, and the read-side audit key
    assert wv["expected_price"] == r["stops"]["AAA"]["split_read_from"]
    import inspect
    assert set(wv) == set(inspect.signature(db.adjust_manual_stop_for_split).parameters)


def _saved(row, wv):
    """The DB row after a successful compare-and-set."""
    return {**row, "stop_price": wv["new_price"], "split_adjusted_through": wv["adjusted_through"],
            "split_adjusted_from": wv["expected_price"]}


def test_read_write_read_is_clean_idempotent():
    splits = _splits(("2026-12-03", 2.0))
    row = _row(100.0)
    wv = m.write_values(_screen(row, splits)["adjusted"][0])
    after = _screen(_saved(row, wv), splits)
    assert after["adjusted"] == [] and after["unchecked"] == []
    assert after["stops"]["AAA"]["stop_price"] == 50.0
    assert "split_read_from" not in after["stops"]["AAA"]


def test_a_later_split_still_counts_after_a_saved_adjustment():
    row = _row(100.0)
    wv = m.write_values(_screen(row, _splits(("2026-12-03", 2.0)))["adjusted"][0])
    both = _splits(("2026-12-03", 2.0), ("2026-12-08", 5.0))
    r = _screen(_saved(row, wv), both)
    assert r["stops"]["AAA"]["stop_price"] == 10.0
    assert r["adjusted"][0]["n_splits"] == 1 and r["adjusted"][0]["saved"] == 50.0


def test_re_apply_after_a_save_has_nothing_to_write():
    splits = _splits(("2026-12-03", 2.0))
    row = _row(100.0)
    wv = m.write_values(_screen(row, splits)["adjusted"][0])
    again = _screen(_saved(row, wv), splits)
    assert m.write_values(m.adjusted_for(again, "AAA")) is None


def test_owner_resets_the_stop_after_the_split_then_applies_no_write():
    # set again on 12-05 (after the 12-03 split): post-split units, the audit columns nulled
    r = _screen(_row(48.0, "2026-12-05T15:00:00+00:00", split_adjusted_through=None,
                     split_adjusted_from=None), _splits(("2026-12-03", 2.0)))
    assert m.adjusted_for(r, "AAA") is None and r["stops"]["AAA"]["stop_price"] == 48.0
    assert m.write_values(m.adjusted_for(r, "AAA")) is None


def test_adjusted_for_matches_case_and_survives_garbage():
    r = _screen(_row(100.0), _splits(("2026-12-03", 2.0)))
    assert m.adjusted_for(r, " aaa ")["ticker"] == "AAA"
    assert m.adjusted_for(r, "BBB") is None
    for bad in (None, {}, "x", {"adjusted": None}, {"adjusted": ["x"]}):
        assert m.adjusted_for(bad, "AAA") is None


# ── the read-side key rename ─────────────────────────────────────────────────

def test_the_read_side_key_is_split_read_from_and_no_reader_uses_the_old_one():
    row = _screen(_row(100.0), _splits(("2026-12-03", 2.0)))["stops"]["AAA"]
    assert row["split_read_from"] == 100.0 and "split_adjusted_from" not in row
    assert "split_adjusted_from" not in _APP        # the badge reads split_read_from
    for f in (_ROOT / "stock_analyzer").glob("*.py"):
        if f.name in ("db.py", "manual_stop_split.py"):
            continue
        assert "split_adjusted_from" not in f.read_text(encoding="utf-8"), f.name
    src = (_ROOT / "stock_analyzer" / "manual_stop_split.py").read_text(encoding="utf-8")
    assert '["split_adjusted_from"]' not in src and '"split_adjusted_from":' not in src


# ── wording ──────────────────────────────────────────────────────────────────

def test_the_year_is_added_only_when_it_isnt_the_current_et_year():
    r = _screen(_row(100.0, "2025-12-01T15:00:00+00:00"), _splits(("2025-12-03", 2.0)))
    assert m.plain_line(r["adjusted"][0]).count("split on Dec 3, 2025;") == 1
    r = _screen(_row(100.0), _splits(("2026-12-03", 2.0)))
    assert "split on Dec 3;" in m.plain_line(r["adjusted"][0])
    # the clock is the caller's `today`, not the machine's
    r = _screen(_row(100.0), _splits(("2026-12-03", 2.0)), date(2027, 1, 4))
    assert "split on Dec 3, 2026;" in m.plain_line(r["adjusted"][0])
    r = _screen(_row(120.0, "2025-12-01T15:00:00+00:00"),
                _splits(("2025-12-03", 2.0), ("2026-01-05", 3.0)))
    assert "the latest on Jan 5);" in m.plain_line(r["adjusted"][0])


def _unchecked(reason_row):
    return reason_row["unchecked"][0]


def test_a_split_unknown_reason_keeps_the_if_it_split_tail():
    tail = "if this stock split after you set it, the stop may be wrong."
    read = _screen(_row(80.0), None)
    set_at = _screen(_row(80.0, None), _splits(("2026-12-03", 2.0)))
    dated = _screen(_row(80.0), pd.Series([2.0], index=pd.Index(["not-a-date"])))
    for res, why in ((read, "the split data didn't load"),
                     (set_at, "the date you set it couldn't be read"),
                     (dated, "a split's date couldn't be read")):
        line = m.unchecked_line(_unchecked(res))
        assert why in line and line.endswith(tail), line
        assert m.home_markdown(_unchecked(res)).endswith(tail)


def test_a_known_split_says_so_plainly_without_the_if_tail():
    ratio = _unchecked(_screen(_row(80.0), _splits(("2026-12-03", float("nan")))))
    assert m.unchecked_line(ratio) == (
        "AAA: a stock split was found after you set your manual stop, but its ratio couldn't "
        "be read, so the stop is used as saved ($80.00) and may be in pre-split prices.")
    price = _unchecked(_screen(_row(0.05), _splits(("2026-12-03", 10.0))))
    assert m.unchecked_line(price) == (
        "AAA: a stock split was found after you set your manual stop, but the adjusted stop "
        "would be under one cent, so it is used as saved ($0.05).")
    for u in (ratio, price):
        assert "if this stock split" not in m.unchecked_line(u)
        assert "\\$" in m.home_markdown(u) and "\\" not in m.unchecked_line(u)


def test_an_internal_fault_has_its_own_reason_not_the_data_didnt_load():
    r = m.screen({"AAA": _row(100.0)}, {"AAA": _splits(("2026-12-03", 2.0))}, None)
    u = _unchecked(r)
    assert u["reason"] == m.WHY_INTERNAL
    assert "(the split check failed)" in m.unchecked_line(u)
    assert "didn't load" not in m.unchecked_line(u)
    assert _unchecked(m.screen({"AAA": _row(1.0)}, None, TODAY))["reason"] == m.WHY_READ


# ── saved_adjusted_note ──────────────────────────────────────────────────────

def test_saved_adjusted_note_boundaries():
    base = {"set_at": "2026-12-01T15:00:00+00:00", "split_adjusted_from": 100.0}
    assert m.saved_adjusted_note({**base, "split_adjusted_through": date(2026, 12, 3)}) == (
        "split-adjusted from $100.00 for the Dec 3 split")
    # through == the ET date of set_at: counts
    assert m.saved_adjusted_note({**base, "split_adjusted_through": date(2026, 12, 1)}) is not None
    # through before set_at: the owner re-typed the stop later
    assert m.saved_adjusted_note({**base, "split_adjusted_through": date(2026, 11, 30)}) is None
    # ET date, not the UTC date: set 12-02 02:00Z = 12-01 21:00 ET
    r = {"set_at": "2026-12-02T02:00:00+00:00", "split_adjusted_from": 100.0,
         "split_adjusted_through": date(2026, 12, 1)}
    assert m.saved_adjusted_note(r) is not None
    assert m.saved_adjusted_note({**r, "split_adjusted_through": date(2026, 11, 30)}) is None
    assert m.saved_adjusted_note({**base, "split_adjusted_through": "2026-12-03"}) is not None
    assert "for the Dec 3, 2026 split" in m.saved_adjusted_note(
        {**base, "split_adjusted_through": date(2026, 12, 3)}, date(2027, 1, 4))


@pytest.mark.parametrize("row", [
    None, {}, "x", {"set_at": "2026-12-01T15:00:00+00:00"},
    {"set_at": "2026-12-01T15:00:00+00:00", "split_adjusted_from": 100.0},
    {"set_at": "2026-12-01T15:00:00+00:00", "split_adjusted_through": date(2026, 12, 3)},
    {"set_at": None, "split_adjusted_from": 100.0, "split_adjusted_through": date(2026, 12, 3)},
    {"set_at": "2026-12-01T15:00:00+00:00", "split_adjusted_from": 0,
     "split_adjusted_through": date(2026, 12, 3)},
])
def test_saved_adjusted_note_none_for_anything_incomplete(row):
    assert m.saved_adjusted_note(row) is None


# ── the flash text ───────────────────────────────────────────────────────────

_WV = {"ticker": "AAA", "expected_price": 100.0, "new_price": 50.0,
       "adjusted_through": date(2026, 12, 3)}


def test_write_flash_wording_for_each_outcome():
    assert m.write_flash(_WV, True) == (
        "success", "Manual stop for AAA saved as $50.00 in today's share prices (was $100.00).")
    lvl, txt = m.write_flash(_WV, False)
    assert lvl == "warning" and txt.startswith(
        "Manual stop for AAA changed or was cleared since this page loaded, so it was not "
        "adjusted; check it in ")
    assert m.write_flash(_WV, None) == (
        "warning", "Manual stop for AAA couldn't be saved adjusted; it is read as $50.00 while "
                   "the split data loads. Try Save adjusted stop again later.")
    assert m.unread_flash("aaa")[0] == "warning" and "AAA" in m.unread_flash("aaa")[1]
    assert m.write_flash(None, True)[0] == "success"            # never raises


# ── breach_cause with the adjusted stop (plan section 3) ─────────────────────

def _cause(close):
    return sbt.breach_cause(
        stop=50.0, last_close=close, last_session=date(2026, 12, 4),
        expected_session=date(2026, 12, 4), stop_type="Manual", auto_stop=None,
        manual_set_at="2026-12-01T15:00:00+00:00", stop_since=None, today=date(2026, 12, 7))


def test_breach_cause_with_the_adjusted_stop_reads_close_and_intraday_correctly():
    assert _cause(49.0)["cause"] == sbt.CLOSE          # closed below the adjusted $50
    assert _cause(52.0)["cause"] == sbt.INTRADAY       # above it: not a close breach
    # the unadjusted $100 stop would have read CLOSE for the $52 close: the bug this fixes
    assert sbt.breach_cause(
        stop=100.0, last_close=52.0, last_session=date(2026, 12, 4),
        expected_session=date(2026, 12, 4), stop_type="Manual", auto_stop=None,
        manual_set_at="2026-12-01T15:00:00+00:00", stop_since=None,
        today=date(2026, 12, 7))["cause"] == sbt.CLOSE


# ── app.py wiring (text / AST pins) ──────────────────────────────────────────

def _apply_block():
    i = _APP.index('if st.button(f"✅ Apply Adjustment"')
    j = _APP.index('with _sp_c2:', i)
    return _APP[i:j]


def test_apply_calls_the_compare_and_set_after_the_split_row_and_before_the_rerun():
    b = _apply_block()
    i_row = b.index("db.save_trade(_sp_rec)")   # R7 C8: the record is built first, the return checked
    i_cas = b.index("db.adjust_manual_stop_for_split(**_sp_ms_wv)")
    i_flash = b.index('st.session_state["_split_apply_flash"] = _sp_flash')
    i_rerun = b.rindex("st.rerun()")          # the call (the first mention is a comment)
    assert i_row < i_cas < i_flash < i_rerun
    assert b.index("db.save_holdings(_hdf)") < i_row
    # the three messages st.rerun() used to eat now go to the flash, not to st.warning/success
    assert "st.warning(" not in b[:i_rerun] and "st.success(" not in b[:i_rerun]
    assert b.count("_sp_flash.append(") >= 4
    assert "unread_flash(" in b and "adjusted_for(_ms_split_screen" in b
    # only on a successful holdings write: the failure branch keeps its error and no rerun
    assert 'st.error("Failed to save — check Supabase connection.")' in b


def test_the_flash_is_rendered_and_popped_at_the_top_of_the_split_section():
    i = _APP.index("with _alert_ph_split.container():")
    seg = _APP[i:_APP.index("if _pending_splits:\n            _home_notice", i)]   # R7 C8 adds the unsaved-row notice between
    assert '_render_split_flash("_split_apply_flash")' in seg
    d = _APP.index("def _render_split_flash(")
    body = _APP[d:d + 1500]
    assert "st.session_state.pop(key, None)" in body and "md_dollars" in body
    assert d < _APP.index("def _render_held_stop_notices(") or d < i


def test_the_save_button_is_per_ticker_disabled_for_the_viewer_and_reruns():
    i = _APP.index('for _ms_row in _ms_split_screen["adjusted"]:')
    seg = _APP[i:_APP.index('for _ms_row in _ms_split_screen["unchecked"]:', i)]
    assert "_manual_stop_split.SAVE_LABEL" in seg
    assert "key=f\"_ms_split_save_{_ms_wv['ticker']}\"" in seg
    assert 'disabled=st.session_state.get("_readonly", False)' in seg
    assert "db.adjust_manual_stop_for_split(**_ms_wv)" in seg
    assert seg.index('st.session_state["_split_save_flash"]') < seg.index("st.rerun()")
    assert seg.index("st.info(_manual_stop_split.home_markdown(_ms_row))") < seg.index("st.button(")
    # the flash it leaves is rendered right before the notices, outside the adjusted loop
    f = _APP.rfind('_render_split_flash("_split_save_flash")', 0, i)
    assert f != -1 and i - f < 1500
    assert m.SAVE_LABEL == "Save adjusted stop"


def test_the_brief_badge_reads_split_read_from_and_the_saved_note():
    i = _APP.index("# R5 C9c: say when the number shown is in today's share prices")
    seg = _APP[i:i + 3000]
    assert '_ms_for_item.get("split_read_from")' in seg
    assert '" (split-adjusted)"' in seg
    assert "_manual_stop_split.saved_adjusted_note(" in seg
    assert seg.count("{_ms_split_tag}") == 2        # both badge variants


def test_the_fetch_cache_is_short_and_a_failed_fetch_is_remembered():
    tree = parse_file_cached(_ROOT / "app.py")
    consts = {n.targets[0].id: eval(ast.unparse(n.value), {})   # arithmetic on literals
              for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
              and n.targets[0].id in ("_MS_SPLIT_FETCH_TTL_S", "_MS_SPLIT_FAIL_MEMO_S")}
    assert consts == {"_MS_SPLIT_FETCH_TTL_S": 900, "_MS_SPLIT_FAIL_MEMO_S": 300}
    assert "@st.cache_data(ttl=_MS_SPLIT_FETCH_TTL_S, show_spinner=False)" in _APP
    d = _APP.index("def _manual_stop_split_fetch(")
    body = _APP[d:_APP.index("def _render_split_flash(", d)]
    assert "_ms_split_fail_memo()" in body and "time.monotonic()" in body
    assert "return None" in body                     # a failed fetch stays unchecked
    assert "_MS_SPLIT_FAIL_MEMO_S" in body
    # plumbing, not policy: nothing new in constants.py
    cs = (_ROOT / "stock_analyzer" / "constants.py").read_text(encoding="utf-8")
    assert "MS_SPLIT" not in cs and "MANUAL_STOP_SPLIT" not in cs


def test_a_failed_fetch_is_memoised_and_not_retried(monkeypatch):
    """Run the app's two functions as written (extracted from source), with stubs."""
    d = _APP.index("def _manual_stop_split_fetch(")
    src = _APP[d:_APP.index("def _render_split_flash(", d)]
    ns = {"time": __import__("time"), "_MS_SPLIT_FAIL_MEMO_S": 300, "_memo": {},
          "_ms_split_fail_memo": lambda: ns["_memo"],
          "_today_et": lambda: date(2026, 12, 9), "calls": []}

    def cached(t, since, et):
        ns["calls"].append(t)
        raise RuntimeError("yahoo down")
    ns["_cached_manual_stop_splits"] = cached
    exec(compile(src, "app_snippet", "exec"), ns)
    fetch = ns["_manual_stop_split_fetch"]
    assert fetch("aaa", date(2026, 12, 1)) is None
    assert fetch("AAA", date(2026, 12, 1)) is None and ns["calls"] == ["aaa"]   # memoised
    ns["_memo"][("AAA", "2026-12-09")] -= 301                                   # window over
    assert fetch("AAA", date(2026, 12, 1)) is None and len(ns["calls"]) == 2
    ns["_cached_manual_stop_splits"] = lambda t, s, e: "series"
    ns["_memo"].clear()
    assert fetch("BBB", date(2026, 12, 1)) == "series"


# ── review follow-ups ────────────────────────────────────────────────────────

def test_the_save_retry_needs_a_missing_column_error_that_names_the_new_columns(monkeypatch):
    # an unrelated failure that merely echoes the payload (it contains "split_adjusted")
    monkeypatch.setattr(db.st, "error", lambda *a, **k: None)
    c = _Client(raiser=lambda op, p: RuntimeError(
        "connection reset; payload {'split_adjusted_through': None, 'split_adjusted_from': None}"))
    _patch(monkeypatch, c)
    assert db.save_manual_stop("AAA", 48.0) is False and len(c.calls) == 1
    # a missing-column error for some OTHER column does not retry either
    c = _Client(raiser=lambda op, p: RuntimeError(
        "Could not find the 'other_col' column of 'manual_stops' in the schema cache"))
    _patch(monkeypatch, c)
    assert db.save_manual_stop("AAA", 48.0) is False and len(c.calls) == 1
    # the real PostgREST wording (code PGRST204 naming the column) does retry
    class _E(Exception):
        code = "PGRST204"
    c = _Client(raiser=lambda op, p: (_E("column split_adjusted_from") if "split_adjusted_from" in p else None))
    _patch(monkeypatch, c)
    assert db.save_manual_stop("AAA", 48.0) is True and len(c.calls) == 2


def _render_ns(entries):
    d = _APP.index("def _render_split_flash(")
    src = _APP[d:_APP.index("\n\n\n", d)]
    shown = []

    class _St:
        session_state = {"k": entries}
        success = staticmethod(lambda t: shown.append(("success", t)))
        warning = staticmethod(lambda t: shown.append(("warning", t)))
        error = staticmethod(lambda t: shown.append(("error", t)))
        info = staticmethod(lambda t: shown.append(("info", t)))

    class _Y:
        md_dollars = staticmethod(lambda t: str(t).replace("$", "\\$"))
    ns = {"st": _St, "_young_holding_stop": _Y}
    exec(compile(src, "app_snippet", "exec"), ns)
    ns["_render_split_flash"]("k")
    return shown, _St.session_state


def test_render_split_flash_skips_malformed_entries_and_never_raises():
    shown, ss = _render_ns([("success", "ok $1"), None, "x", ("warning",), ("a", "b", "c"),
                            (1, "t"), ("info", 5), ["warning", "w"], ("weird", "z")])
    assert shown == [("success", "ok \\$1"), ("warning", "w"), ("info", "z")]
    assert "k" not in ss                                   # popped
    assert _render_ns("not a list")[0] == [] and _render_ns(None)[0] == []


def test_render_split_flash_survives_a_renderer_that_raises():
    d = _APP.index("def _render_split_flash(")
    body = _APP[d:_APP.index("\n\n\n", d)]
    assert "try:" in body and "except Exception:" in body and "isinstance(_entry[1], str)" in body


def _awaiting(stops_rows, unchecked, ticker="AAA", split_date=date(2026, 12, 3)):
    return m.stop_awaiting_split({"stops": stops_rows, "adjusted": [], "unchecked": unchecked},
                                 ticker, split_date)


def test_awaiting_split_only_for_a_stop_this_run_could_not_adjust():
    old, new = _row(100.0, "2026-12-01T15:00:00+00:00"), _row(48.0, "2026-12-05T15:00:00+00:00")
    # clean because Yahoo hasn't listed the split yet: set before the split -> say so
    assert _awaiting({"AAA": old}, []) is True
    # unchecked (the read failed): say so
    assert _awaiting({"AAA": old}, [{"ticker": "AAA", "status": "unchecked"}]) is True
    # the owner re-set the stop after the split: nothing to adjust, no line
    assert _awaiting({"AAA": new}, []) is False
    # no manual stop for the ticker: never
    assert _awaiting({"BBB": old}, [{"ticker": "BBB", "status": "unchecked"}]) is False
    assert _awaiting({}, []) is False
    for bad in (None, {}, {"stops": None}, "x"):
        assert m.stop_awaiting_split(bad, "AAA", date(2026, 12, 3)) is False
    # an unreadable split date can't rule it out
    assert m.stop_awaiting_split({"stops": {"AAA": old}, "unchecked": []}, "AAA", None) is True


def test_not_yet_flash_wording():
    assert m.not_yet_flash("aaa") == (
        "info", "Your manual stop for AAA couldn't be checked for this split yet; once it "
                "reads, use Save adjusted stop on Home.")


def test_apply_adds_the_not_yet_line_only_for_a_ticker_with_an_unadjusted_stop():
    b = _apply_block()
    i = b.index("elif _manual_stop_split.stop_awaiting_split(")
    # B3 C1 added refusal flashes earlier in the Apply block: anchor on the success flash set
    assert b.index("if _sp_ms_wv:") < i < b.index('st.session_state["_split_apply_flash"] = _sp_flash')
    assert "not_yet_flash(_sp[\"ticker\"])" in b[i:] and '_sp.get("split_date")' in b[i:i + 200]

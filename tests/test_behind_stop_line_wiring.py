"""YahooCloseLagNoFallback C2: the per-name behind / gap stop line, end to end.

The pure view is pinned in tests/test_behind_stop_line.py on synthetic Home dicts. Here the
input is the REAL `build_held_stops` result (a frame with no 12-22 bar, a saved floor row and
a saved carry row), so a field the line reads that stops surviving the builder fails here.
Also: the boundary of the gap shadow, the time-context matrix over real results, the cron
footer / fingerprint, and the AST pins on app.py, cron_runner and the engine."""
from __future__ import annotations

import ast
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import behind_stop_line as bsl
from stock_analyzer import constants as C
from stock_analyzer import data
from stock_analyzer import held_stop as hs
from stock_analyzer import held_stop_carry as hc
from stock_analyzer import held_stop_floor as hf
from stock_analyzer import held_stop_wiring as hw
from stock_analyzer import market_time
from stock_analyzer import portfolio as pf
from stock_analyzer import stale_history_refetch as shr
from stock_analyzer import young_holding_stop as yhs
from tests._ast_cache import shared_tree, source_segment
from tests.test_behind_stop_line import _gap
from tests.test_protective_resend import _pm_payload, _run_pm

D = date
T = "AAA"
START = D(2026, 8, 3)
N = C.HELD_STOP_GAP_SHADOW_BARS
_ROOT = Path(__file__).resolve().parent.parent
_APP_PATH = _ROOT / "app.py"
_APP = _APP_PATH.read_text(encoding="utf-8")
_CRON_PATH = _ROOT / "cron_runner.py"
_CRON = _CRON_PATH.read_text(encoding="utf-8")
_ENGINE_PATH = _ROOT / "stock_analyzer" / "headless_alert_engine.py"
_ENGINE = _ENGINE_PATH.read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def early_trail(monkeypatch):
    # trailing / ratchet from the start of the synthetic history (as the other wiring tests)
    monkeypatch.setattr(C, "HELD_TRAIL_START", "2025-01-01")


# ── builders ─────────────────────────────────────────────────────────────────
def _sessions(a, z):
    return [d for d in pd.date_range(a, z) if data.is_trading_day(d.date())]


def _frame(last, skip=(), first="2026-01-02"):
    gone = {pd.Timestamp(s) for s in skip}
    idx = pd.DatetimeIndex([d for d in _sessions(first, last) if d not in gone])
    close = 100 * np.exp(np.cumsum(np.full(len(idx), 0.002)))
    return pd.DataFrame({"Open": close, "High": close * 1.005, "Low": close * 0.995,
                         "Close": close}, index=idx)


def _px(df):
    return float(df.loc[pd.Timestamp(START), "Close"])


def _trades(px, extra=()):
    rows = [("BUY", 10.0, px, START)] + list(extra)
    return pd.DataFrame([{"id": i + 1, "ticker": T, "action": a, "shares": sh, "price": p,
                          "traded_at": f"{d.isoformat()}T14:00:00+00:00"}
                         for i, (a, sh, p, d) in enumerate(rows)])


def _holdings(px, shares=10.0):
    return [{"Ticker": T, "Shares": int(shares), "Shares Exact": shares, "Avg Cost ($)": px}]


def _build(df, as_of, *, floors=None, carry=None, trades=None, shares=10.0):
    px = _px(df)
    return hw.build_held_stops(
        _holdings(px, shares), {}, _trades(px) if trades is None else trades, as_of,
        fetch_history=lambda t, p: df.copy(), floors={} if floors is None else floors,
        carry={} if carry is None else carry)[T]


def _shape(row):
    """A saved row as the db readers hand it back (ISO strings -> dates)."""
    r = dict(row)
    for c in ("episode_start", "as_of", "stop_set_on", "last_buy", "ref_session", "bind_session"):
        if r.get(c) is not None:
            r[c] = date.fromisoformat(r[c])
    return r


def _saved_floor(df_clean, as_of):
    res = _build(df_clean, as_of)
    rows = hf.rows_to_write({T: res}, as_of)
    assert len(rows) == 1
    return {T: {START: _shape(rows[0])}}


def _saved_carry(df_clean, as_of):
    res = _build(df_clean, as_of)
    assert res["basis"] == "partial"
    rows = hc.rows_to_write({T: res}, as_of, journal_sigs={T: hc.journal_buy_sig(
        _trades(_px(df_clean)), T)}, avg_costs={T: _px(df_clean)}, prior_rows={},
        session_closes={T: float(df_clean["Close"].iloc[-1]) + 5}, journal_readable=True,
        carry_readable=True)
    assert len(rows) == 1
    return {T: _shape(rows[0])}


GAPPED = _frame("2026-12-23", skip=("2026-12-22",))       # no 12-22 bar, ends 12-23
CLEAN_1221 = _frame("2026-12-21")
THU_1224 = D(2026, 12, 24)


def _pipeline(as_of=THU_1224, df=GAPPED):
    floors = _saved_floor(CLEAN_1221, D(2026, 12, 22))
    carry = _saved_carry(CLEAN_1221, D(2026, 12, 23))
    return _build(df, as_of, floors=floors, carry=carry)


def _port(res, manual=None, price=170.0):
    loaded = {T: {"current_price": price, "stop": 1.0, "sector": "Technology",
                  "rec": {"icon": "G", "label": "Buy"}, "total": 70}}
    ms = {T: {"stop_price": manual}} if manual is not None else None
    return pf.build_portfolio_df(_holdings(_px(GAPPED)), loaded, manual_stops=ms,
                                 held_stops={T: res}).iloc[0]


# ── the pipeline ─────────────────────────────────────────────────────────────
def test_gap_fields_survive_the_builder_and_the_line_is_held():
    res = _pipeline()
    assert res["basis"] == "partial" and res["episode_status"] == "ok"
    assert res["gap_held"] is True and res["gap_days"] == (D(2026, 12, 22),)
    assert res["gap_sessions_left"] == N
    assert res["floor"]["state"] in (hf.APPLIED, hf.NOT_BINDING)
    v = bsl.split({T: res}, {}, THU_1224)
    row = v["rows"][0]
    assert row["causes"] == frozenset({"gap"}) and row["kind"] == "held"
    assert row["gap_days"] == (D(2026, 12, 22),) and row["gap_sessions_left"] == N
    assert v["tier"] == "info" and v["missing"] is None and v["rest"] == []
    assert f"within {N} more sessions" in bsl.home_markdown(v)


def test_shown_dollar_is_the_stop_home_uses_including_manual_wins():
    res = _pipeline()
    port = _port(res)
    v = bsl.split({T: res}, {}, THU_1224)
    assert v["rows"][0]["stop"] == port["Stop"] and v["rows"][0]["is_manual"] is False
    assert f"**{T}** \\${port['Stop']:.2f}" in bsl.home_markdown(v)
    manual = round(float(port["Stop"]) + 5.0, 2)
    port_m = _port(res, manual=manual)
    assert port_m["Stop"] == manual and port_m["Stop Type"] == "Manual"
    vm = bsl.split({T: res}, {T: {"stop_price": manual}}, THU_1224)
    assert vm["rows"][0]["stop"] == port_m["Stop"] and vm["rows"][0]["is_manual"] is True
    assert f"**{T}** \\${manual:.2f} (your stop)" in bsl.home_markdown(vm)


def test_gap_days_equal_the_dates_the_gap_note_names():
    res = _pipeline()
    named = re.search(r"missing ([0-9, -]+) \(", res["note"]).group(1)
    assert named == ", ".join(g.isoformat() for g in res["gap_days"])
    assert res["gap_days"] == res["history_gaps"]            # one gap in this frame
    # a result with no live gap carries none; the unavailable result never does
    assert hs._result(None, "unavailable", None, "x")["gap_days"] == ()
    assert hw.unavailable_result(T, "x")["gap_days"] == ()
    assert _build(_frame("2026-12-23"), THU_1224)["gap_days"] == ()


def test_prior_session_gap_stays_in_the_per_row_banner():
    # a journal that disagrees (10 shares logged, 7 held) is a prior_session result
    res = _build(GAPPED, THU_1224, shares=7.0)
    assert res["basis"] == "prior_session" and res["gap_held"] is True
    assert res["gap_days"] == (D(2026, 12, 22),)
    v = bsl.split({T: res}, {}, THU_1224)
    assert v["rows"] == [] and [r[0] for r in v["rest"]] == [T]


# ── the shadow boundary ──────────────────────────────────────────────────────
_GAP_DAY = D(2026, 9, 15)
_S = _sessions("2026-01-02", "2026-12-31")
_GI = [d.date() for d in _S].index(_GAP_DAY)


def _after_gap(k, backfilled=False):
    last, as_of = _S[_GI + k], _S[_GI + k + 1].date()
    df = _frame(last, skip=() if backfilled else (_GAP_DAY.isoformat(),))
    return _build(df, as_of), as_of


def test_the_30th_bar_after_the_gap_gives_a_line_and_the_31st_none():
    res, as_of = _after_gap(N)
    assert res["gap_held"] is True and res["gap_sessions_left"] == 1
    v = bsl.split({T: res}, {}, as_of)
    assert [r["causes"] for r in v["rows"]] == [frozenset({"gap"})]
    assert "within 1 more session." in bsl.home_markdown(v)
    res, as_of = _after_gap(N + 1)
    assert res["gap_held"] is False and res["gap_days"] == ()
    assert bsl.split({T: res}, {}, as_of)["rows"] == []


def test_a_backfilled_frame_gives_no_line():
    res, as_of = _after_gap(N, backfilled=True)
    assert res["gap_held"] is False and res["history_gaps"] == ()
    assert bsl.split({T: res}, {}, as_of)["rows"] == []


# ── the time-context matrix, over real results ───────────────────────────────
@pytest.mark.parametrize("as_of, last, label", [
    (D(2026, 12, 23), "2026-12-21", "Tue Dec 22"),     # Wed, history stops a session short
    (D(2026, 12, 24), "2026-12-22", "Wed Dec 23"),     # Thu pre-market, 12-23 missing
    (D(2026, 12, 25), "2026-12-23", "Thu Dec 24"),     # Fri holiday: M is Thu
    (D(2026, 12, 26), "2026-12-23", "Thu Dec 24"),     # Sat
    (D(2026, 12, 28), "2026-12-23", "Thu Dec 24"),     # Mon
])
def test_behind_rows_name_the_right_missing_session(as_of, last, label):
    res = _build(_frame(last), as_of)
    assert res["basis"] == "partial"
    v = bsl.split({T: res}, {}, as_of)
    assert [r["causes"] for r in v["rows"]] == [frozenset({"behind"})]
    assert f"no daily bar for {label}" in bsl.home_markdown(v)


def test_after_hours_with_history_to_the_previous_session_gives_no_line():
    # Wed 12-23 evening: the frame ends 12-22 == M, so there is nothing behind
    assert bsl.split({T: _build(_frame("2026-12-22"), D(2026, 12, 23))}, {},
                     D(2026, 12, 23))["rows"] == []


def test_monday_after_christmas_has_both_causes_on_one_name():
    res = _build(GAPPED, D(2026, 12, 28))             # 12-22 missing, frame ends 12-23
    v = bsl.split({T: res}, {}, D(2026, 12, 28))
    assert v["rows"][0]["causes"] == frozenset({"behind", "gap"})
    md = bsl.home_markdown(v)
    assert "Stops today for 1 holding: Yahoo's daily price history is incomplete." in md
    assert "No daily bar for Thu Dec 24 in: AAA" in md and "Tue Dec 22 missing in: AAA" in md


@pytest.mark.parametrize("as_of, left", [(D(2026, 12, 24), N), (D(2026, 12, 26), N - 1)])
def test_gap_sessions_left_by_day(as_of, left):
    df = GAPPED if as_of == THU_1224 else _frame("2026-12-24", skip=("2026-12-22",))
    res = _build(df, as_of)
    assert res["gap_sessions_left"] == left
    assert f"within {left} more sessions" in bsl.home_markdown(
        bsl.split({T: res}, {}, as_of))


def test_a_late_buy_voids_the_saved_floor_and_a_late_partial_sell_keeps_it():
    floors = _saved_floor(CLEAN_1221, D(2026, 12, 22))
    px = _px(GAPPED)
    buy = _trades(px, [("BUY", 10.0, 170.0, D(2026, 12, 23))])
    res = _build(GAPPED, THU_1224, floors=floors, trades=buy, shares=20.0)
    row = bsl.split({T: res}, {}, THU_1224)["rows"][0]
    assert res["floor"]["state"] == hf.INVALID
    assert row["kind"] == "short" and "your trades in this position changed" in row["reason"]
    sell = _trades(px, [("SELL", 5.0, 170.0, D(2026, 12, 23))])
    res = _build(GAPPED, THU_1224, floors=floors, trades=sell, shares=5.0)
    assert res["floor"]["state"] in (hf.APPLIED, hf.NOT_BINDING)
    assert bsl.split({T: res}, {}, THU_1224)["rows"][0]["kind"] == "held"


# ── read times from the real C1 state ────────────────────────────────────────
@pytest.mark.parametrize("day", [D(2027, 3, 12), D(2027, 3, 15), D(2026, 11, 2)])
def test_read_times_from_the_real_state_across_dst(day):
    now = market_time.ET.localize(datetime(day.year, day.month, day.day, 10, 0)).timestamp()
    stale = _frame((day - timedelta(days=20)).isoformat())   # long before as_of: stale
    state = {}
    shr.get_history(state, (T, "3y"), day, now, lambda bucket: stale)
    rt = bsl.read_times(state, frozenset({T}), day, now + 60)
    assert (rt["last"].hour, rt["last"].minute) == (10, 0)
    assert (rt["next"].hour, rt["next"].minute) == (10, 15)
    # a fresh read (the frame has the missing bar) is no longer listed
    fresh = _frame(data.previous_trading_day(day).isoformat())
    state2 = {}
    shr.get_history(state2, (T, "3y"), day, now, lambda bucket: fresh)
    assert bsl.read_times(state2, frozenset({T}), day, now + 60) is None


# ── AST pins: app.py ─────────────────────────────────────────────────────────
def _fn(name):
    for node in ast.walk(shared_tree(_APP_PATH)):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return source_segment(_APP, node)
    raise AssertionError(name)


def test_app_renders_the_line_then_the_rest_banner():
    src = _fn("_render_held_stop_notices")
    for needle in ("split_stop_rows(", "_behind_stop_line.split(", "home_markdown(",
                   '_held_stops_banner_text(_lag["rest"])', "_behind_stop_line.read_times("):
        assert needle in src, needle
    assert src.index("_behind_stop_line.split(") < src.index("home_markdown(") \
        < src.index('_held_stops_banner_text(_lag["rest"])')
    assert "check them against your broker" not in _APP
    assert "Some stops are not on a full price history" not in _APP
    assert "in force today on a limited basis" in _fn("_held_stops_banner_text")


def test_app_decides_nothing_about_the_line_itself():
    code = ast.unparse(ast.parse(_fn("_render_held_stop_notices")))
    assert "missing_session" not in code and "is_behind" not in code
    assert "HELD_STOP" not in code                     # no constants.py comparison lands in app.py


# ── AST pins: cron and engine ────────────────────────────────────────────────
def _premarket_assigns():
    tree = ast.parse(_CRON)
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
              and n.name == "_run_premarket")
    return {t.id: ast.unparse(n) for n in ast.walk(fn) if isinstance(n, ast.Assign)
            for t in n.targets if isinstance(t, ast.Name)}


def test_cron_fingerprint_inputs_never_name_the_footer_lines_key():
    a = _premarket_assigns()
    for name in ("_footer_items", "_fp_input"):
        assert name in a and "held_stop_footer_lines" not in a[name], name
    assert "held_stop_notes" in a["_footer_items"]
    assert "held_stop_footer_lines" in a["_footer_lines"] and "held_stop_notes" in a["_footer_lines"]


def _engine_calls():
    tree = ast.parse(_ENGINE)
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
              and n.name == "_build_context")
    out = {}
    for n in ast.walk(fn):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            out.setdefault(n.func.attr, n)
    return out


def test_engine_footer_lines_get_the_same_arguments_as_plain_notes():
    calls = _engine_calls()
    base, new = calls["plain_notes"], calls["email_footer_lines"]
    assert [ast.unparse(a) for a in new.args[:2]] == [ast.unparse(a) for a in base.args]
    assert ast.unparse(new.args[2]) == "today"
    assert 'held_stop_footer_lines' in _ENGINE


# ── the premarket footer and fingerprint ─────────────────────────────────────
def _gap_payloads():
    held = {"META": _gap()}                           # a 12-24 gap row (see test_behind_stop_line)
    notes = yhs.plain_notes(held, {})
    lines = bsl.email_footer_lines(held, {}, THU_1224)
    assert lines and lines != notes
    return (_pm_payload([], held_stop_notes=notes),
            _pm_payload([], held_stop_notes=notes, held_stop_footer_lines=lines), lines)


def test_the_fingerprint_and_subject_inputs_are_identical_with_and_without_the_key(monkeypatch):
    without, with_key, lines = _gap_payloads()
    _rc, sent_a, saved_a, renders_a, _n = _run_pm(monkeypatch, without)
    _rc, sent_b, saved_b, renders_b, _n = _run_pm(monkeypatch, with_key)
    assert len(sent_a) == len(sent_b) == 1
    fp = lambda saved: [s for s in saved if s[2] == 1][0][1]       # noqa: E731
    assert fp(saved_a) == fp(saved_b)
    assert renders_a[0]["footer_tickers"] == renders_b[0]["footer_tickers"] == ["META"]
    # the footer itself prints the new lines, and only when the key is there
    assert any(str(x).startswith("Stops today for ") for x in renders_b[0]["footer_lines"])
    assert not any(str(x).startswith("Stops today for ") for x in renders_a[0]["footer_lines"])
    # the same payload the next day is not re-sent: the fingerprint is stable across both shapes
    states = {1: {"last_emailed_date": "2026-11-23", "last_fingerprint": fp(saved_a)}}
    _rc, sent_c, _s, _r, _n = _run_pm(monkeypatch, with_key, states=states)
    assert sent_c == []


def test_a_payload_without_the_key_falls_back_to_the_notes(monkeypatch):
    _rc, _sent, _saved, renders, _n = _run_pm(
        monkeypatch, _pm_payload([], held_stop_notes=["ANT (No Stop Yet): ten more sessions"]))
    assert any(str(x).startswith("ANT (No Stop Yet)") for x in renders[0]["footer_lines"])


def test_a_non_list_key_falls_back_to_the_notes(monkeypatch):
    _rc, _sent, _saved, renders, _n = _run_pm(
        monkeypatch, _pm_payload([], held_stop_notes=["ANT (No Stop Yet): n"],
                                 held_stop_footer_lines="oops"))
    assert any(str(x).startswith("ANT (No Stop Yet)") for x in renders[0]["footer_lines"])


def test_the_engine_copies_the_key_only_when_the_context_has_it():
    assert re.search(r'isinstance\(ctx\.get\("held_stop_footer_lines"\), list\)', _ENGINE)

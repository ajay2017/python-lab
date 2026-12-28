"""A8 C3 (c:/tmp/a8_handoff/c3_spec.md): the 📄 Full report's price chart, `stock_analyzer/report_chart.py`.

Synthetic frames, no network. The as-of dates come from `market_trend.as_of_session` (never hand-picked),
and the sessions of every frame from the NYSE calendar, so a weekend visit, a half-day Friday and a DST
Sunday are the real ones.
"""
from __future__ import annotations

import logging
import math
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import market_trend, report_chart as rc
from stock_analyzer.data import is_trading_day

pytestmark = pytest.mark.fast

ET = ZoneInfo("America/New_York")
T = "NEWT"
AS_OF = date(2026, 12, 18)                       # a Friday session
SCRIPT = '<script>alert("x")</script>'


# ───────────────────────────── fixtures ─────────────────────────────
def _sessions(end: date, n: int) -> list:
    """The last `n` NYSE sessions ON or BEFORE `end`, oldest first."""
    out, d = [], end
    while len(out) < n:
        if is_trading_day(d):
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def _frame(end: date, n: int = 300, base: float = 100.0, step: float = 0.1, after: int = 0) -> pd.DataFrame:
    """`n` sessions through `end`, a rising Close; `after` extra rows dated after `end`."""
    days = _sessions(end, n)
    if after:
        d = end
        extra = []
        while len(extra) < after:
            d += timedelta(days=1)
            if is_trading_day(d):
                extra.append(d)
        days = days + extra
    return pd.DataFrame({"Close": [base + step * i for i in range(len(days))]}, index=pd.DatetimeIndex(days))


def _trades(*rows) -> pd.DataFrame:
    """(action, shares, price, traded_at) rows in T, plus a thesis carrying a script tag."""
    return pd.DataFrame([
        {"id": i + 1, "ticker": T, "action": a, "shares": s, "price": p, "traded_at": d,
         "realized_pnl": None, "user_thesis": SCRIPT, "notes": SCRIPT}
        for i, (a, s, p, d) in enumerate(rows)])


LEVELS_OK = {"state": "ok", "entry_zone": None, "entry_zone_why": "No entry zone: you hold NEWT."}


def _b(**over) -> dict:
    kw = dict(ticker=T, frame=_frame(AS_OF), index_frame=_frame(AS_OF, base=4000.0, step=2.0), as_of=AS_OF,
              core={}, evidence={"levels": LEVELS_OK}, home_row=None, trades_df=pd.DataFrame(),
              today=AS_OF + timedelta(days=3), show_trades=True)
    kw.update(over)
    return rc.build(**kw)


def _fig(**over):
    out = _b(**over)
    assert out["state"] == "ok", out
    return out["fig"]


def _trace(fig, name):
    hit = [t for t in fig.data if t.name == name]
    assert len(hit) == 1, (name, [t.name for t in fig.data])
    return hit[0]


def _names(fig) -> list:
    return [t.name for t in fig.data]


def _menus(fig) -> list:
    return [m.to_plotly_json() for m in fig.layout.updatemenus]


def _range_buttons(fig) -> list:
    m = _menus(fig)
    return m[0]["buttons"] + m[1]["buttons"]


def _toggle_buttons(fig) -> list:
    m = _menus(fig)
    return m[2]["buttons"] if len(m) > 2 else []


def _stop_core(stop=120.0):
    return {"risk": {"state": "ok", "stop": stop}}


def _held_ev(state="ok"):
    return {"position": {"state": state}, "levels": LEVELS_OK}


# ═══════════════ 1. ranges ═══════════════
def test_1_six_buttons_in_order_the_first_one_skips_and_is_greyed_the_rest_relayout():
    fig = _fig()
    btns = _range_buttons(fig)
    assert [b["label"] for b in btns] == ["1D (later)", "1W", "1M", "3M", "6M", "1Y"]
    assert btns[0]["method"] == "skip"
    assert all(b["method"] == "relayout" for b in btns[1:])
    first = _menus(fig)[0]
    assert len(first["buttons"]) == 1 and first["font"]["color"] == "#9ca3af"
    assert rc.RANGES == (("1W", 5), ("1M", 21), ("3M", 63), ("6M", 126), ("1Y", 252))


def test_1_each_window_is_the_last_n_sessions_through_as_of():
    frame = _frame(AS_OF, n=300)
    days = [d.date() for d in frame.index]
    fig = _fig(frame=frame)
    for b, (_lab, n) in zip(_range_buttons(fig)[1:], rc.RANGES):
        rng = b["args"][0]["xaxis.range"]
        assert rng == [days[-n].isoformat(), AS_OF.isoformat()], n
        lo, hi = b["args"][0]["yaxis.range"]
        win = frame["Close"].iloc[-n:]
        assert lo < win.min() and hi > win.max()


def test_1_a_window_is_clamped_to_the_first_session_of_a_short_frame():
    frame = _frame(AS_OF, n=30)
    first = frame.index[0].date().isoformat()
    fig = _fig(frame=frame)
    by = {b["label"]: b["args"][0]["xaxis.range"] for b in _range_buttons(fig)[1:]}
    assert by["1W"][0] == frame.index[-5].date().isoformat()
    assert by["1M"][0] == frame.index[-21].date().isoformat()
    for lab in ("3M", "6M", "1Y"):
        assert by[lab] == [first, AS_OF.isoformat()]


def test_1_the_default_view_is_3m_and_marks_that_button():
    fig = _fig()
    assert rc.DEFAULT_RANGE == "3M"
    b3 = next(b for b in _range_buttons(fig) if b["label"] == "3M")
    assert list(fig.layout.xaxis.range) == b3["args"][0]["xaxis.range"]
    assert list(fig.layout.yaxis.range) == pytest.approx(b3["args"][0]["yaxis.range"])
    assert _menus(fig)[1]["active"] == 2 and _menus(fig)[1]["buttons"][2]["label"] == "3M"


def test_1_the_y_range_always_holds_the_stop_and_the_zone_and_pads_5_percent():
    core = _stop_core(stop=60.0)                 # far below the 3M closes
    ev = {"levels": {**LEVELS_OK, "entry_zone": {"lo": 150.0, "hi": 190.0}}}   # far above them
    fig = _fig(core=core, evidence=ev)
    lo, hi = fig.layout.yaxis.range
    span = 190.0 - 60.0
    assert lo == pytest.approx(60.0 - span * 0.05) and hi == pytest.approx(190.0 + span * 0.05)


# ═══════════════ 2. averages ═══════════════
def test_2_no_200_day_trace_for_a_150_session_frame_and_the_note_is_exact():
    out = _b(frame=_frame(AS_OF, n=150))
    assert "200-day average" not in _names(out["fig"]) and "50-day average" in _names(out["fig"])
    assert "No 200-day average: NEWT has 150 sessions of prices." in out["notes"]
    assert not [n for n in out["notes"] if "50-day" in n]


def test_2_the_50_day_starts_at_session_50_and_the_200_day_at_session_200():
    frame = _frame(AS_OF, n=300)
    fig = _fig(frame=frame)
    ma50, ma200 = _trace(fig, "50-day average"), _trace(fig, "200-day average")
    assert pd.Timestamp(ma50.x[0]) == frame.index[49] and len(ma50.x) == 300 - 49
    assert pd.Timestamp(ma200.x[0]) == frame.index[199] and len(ma200.x) == 300 - 199
    assert ma50.y[0] == pytest.approx(frame["Close"].iloc[:50].mean())


def test_2_a_30_session_frame_has_neither_average_and_both_notes():
    out = _b(frame=_frame(AS_OF, n=30))
    assert out["notes"][:2] == ["No 50-day average: NEWT has 30 sessions of prices.",
                                "No 200-day average: NEWT has 30 sessions of prices."]
    assert not [b for b in _toggle_buttons(out["fig"]) if b["label"] == "50 / 200-day"]


# ═══════════════ 3. as_of rules ═══════════════
def test_3_a_frame_ending_before_as_of_is_unavailable_with_a_why():
    out = _b(frame=_frame(AS_OF - timedelta(days=7)))
    assert out == {"state": "unavailable", "why": "NEWT's prices couldn't be read", "fig": None, "notes": []}


def test_3_a_missing_frame_a_frame_without_a_finite_close_and_a_garbage_frame_are_unavailable():
    nan = _frame(AS_OF)
    nan["Close"] = float("nan")
    inf = _frame(AS_OF)
    inf["Close"] = math.inf
    for fr in (None, nan, inf, pd.DataFrame(), pd.DataFrame({"Open": [1.0]}), "x", 5):
        out = _b(frame=fr)
        assert out["state"] == "unavailable" and out["why"] == "NEWT's prices couldn't be read", fr


def test_3_rows_after_as_of_are_ignored():
    frame = _frame(AS_OF, n=300, after=3)
    assert frame.index[-1].date() > AS_OF
    fig = _fig(frame=frame)
    close = _trace(fig, T)
    assert pd.Timestamp(close.x[-1]).date() == AS_OF and len(close.x) == 300
    assert _range_buttons(fig)[1]["args"][0]["xaxis.range"][1] == AS_OF.isoformat()


def test_3_a_last_row_with_no_finite_close_on_as_of_is_unavailable():
    frame = _frame(AS_OF)
    frame.iloc[-1, 0] = float("nan")
    assert _b(frame=frame)["state"] == "unavailable"


def test_3_a_naive_clock_or_no_clock_is_unavailable():
    assert _b(as_of=None)["why"] == "the clock couldn't be read"
    assert _b(as_of="2026-12-18")["state"] == "unavailable"
    # a datetime as-of reads as its day
    assert _b(as_of=datetime(2026, 12, 18, 9, 0))["state"] == "ok"


@pytest.mark.parametrize("now", [
    datetime(2026, 12, 19, 11, 0, tzinfo=ET),     # a Saturday visit
    datetime(2026, 12, 21, 11, 0, tzinfo=ET),     # Monday 11 AM
    datetime(2026, 12, 21, 17, 0, tzinfo=ET),     # Monday 5 PM
    datetime(2026, 11, 30, 11, 0, tzinfo=ET),     # the Monday after Thanksgiving: as-of is the half-day Friday
    datetime(2026, 11, 27, 11, 0, tzinfo=ET),     # Thanksgiving Friday itself
    datetime(2026, 3, 8, 11, 0, tzinfo=ET),       # the DST Sunday
    datetime(2026, 3, 8, 17, 0, tzinfo=ET),
    datetime(2026, 12, 26, 11, 0, tzinfo=ET),     # after Christmas: the 24th
])
def test_3_as_of_outputs_draw_through_exactly_that_session(now):
    as_of = market_trend.as_of_session(now)
    frame = _frame(as_of, n=300, after=2)
    out = _b(frame=frame, index_frame=_frame(as_of, base=4000.0), as_of=as_of, today=now.date())
    assert out["state"] == "ok"
    close = _trace(out["fig"], T)
    assert pd.Timestamp(close.x[-1]).date() == as_of
    assert _range_buttons(out["fig"])[1]["args"][0]["xaxis.range"][1] == as_of.isoformat()
    # a frame whose last row is the session before is the Yahoo-lag gap: no chart
    lag = _frame(_sessions(as_of, 2)[0], n=300)
    assert _b(frame=lag, as_of=as_of)["state"] == "unavailable"


# ═══════════════ 4. the stop line ═══════════════
def test_4_a_held_name_with_an_ok_position_and_no_usable_stop_draws_no_line():
    for stop in (0, 0.0, -1.0, float("nan"), None, "x"):
        out = _b(core=_stop_core(99.0), evidence=_held_ev(), home_row={"Stop": stop, "Stop Type": "Manual"})
        assert not [n for n in _names(out["fig"]) if "stop" in n.lower()], stop


def test_4_a_held_stop_is_labelled_with_its_own_noun_and_the_money():
    for stop_type, label in (("Trailing Stop", "Your trailing stop $95.50"), ("Manual", "Your manual stop $95.50"),
                             (None, "Your stop $95.50")):
        fig = _fig(evidence=_held_ev(), home_row={"Stop": 95.5, "Stop Type": stop_type})
        line = _trace(fig, label)
        assert list(line.y) == [95.5, 95.5] and line.line.dash == "dash"


def test_4_a_held_row_with_no_stop_takes_no_line_from_the_risk_section_but_a_position_not_ok_defers_to_it():
    fig = _fig(core=_stop_core(99.0), evidence=_held_ev(), home_row={"Stop": 0})
    assert not [n for n in _names(fig) if "stop" in n.lower()]
    fig = _fig(core=_stop_core(99.0), evidence=_held_ev("unavailable"), home_row={"Stop": 90.0})
    assert [n for n in _names(fig) if "stop" in n.lower()] == ["The stop the app would use $99.00"]


def test_4_a_not_held_buy_states_the_stop_the_app_would_use():
    fig = _fig(core=_stop_core(120.0), evidence={"position": {"state": "not_applicable"}, "levels": LEVELS_OK})
    line = _trace(fig, "The stop the app would use $120.00")
    assert list(line.y) == [120.0, 120.0]


def test_4_no_stop_line_when_the_risk_section_has_no_stop_or_isnt_ok():
    for core in ({"risk": {"state": "not_applicable", "stop": 120.0}}, {"risk": {"state": "unavailable"}},
                 {"risk": {"state": "ok", "stop": float("nan")}}, {"risk": {"state": "ok"}},
                 {"risk": "x"}, {}, None):
        out = _b(core=core)
        assert not [n for n in _names(out["fig"]) if "stop" in n.lower()], core
        assert not [n for n in out["notes"] if "stop" in n.lower()], core      # no line and no note


def test_4_a_breached_held_stop_still_draws():
    # the Position row states the breach; the line is the same figure
    fig = _fig(evidence=_held_ev(), home_row={"Stop": 140.0, "Stop Type": "Trailing Stop"})
    assert _trace(fig, "Your trailing stop $140.00")


# ═══════════════ 5. the entry zone ═══════════════
def test_5_a_zone_is_one_shape_no_toggle_no_note_and_is_inside_the_y_range():
    ev = {"levels": {**LEVELS_OK, "entry_zone": {"lo": 128.0, "hi": 132.0, "text": "Entry zone $128.00 to $132.00"},
                     "entry_zone_why": None}}
    out = _b(evidence=ev)
    shapes = out["fig"].layout.shapes
    assert len(shapes) == 1 and (shapes[0].y0, shapes[0].y1) == (128.0, 132.0)
    assert not [n for n in out["notes"] if "entry zone" in n]
    # not in any toggle's traces: the shape isn't a trace at all
    assert len(out["fig"].layout.annotations) == 1 and "Entry zone $128.00 to $132.00" in out["fig"].layout.annotations[0].text


def test_5_no_zone_relays_the_reports_own_reason_with_the_lead_in_stripped():
    ev = {"levels": {**LEVELS_OK, "entry_zone": None, "entry_zone_why": "No entry zone: the decision above isn't Buy today."}}
    out = _b(evidence=ev)
    assert "No entry zone is shaded: the decision above isn't Buy today." in out["notes"]
    assert len(out["fig"].layout.shapes) == 0
    out = _b(evidence={"levels": {**LEVELS_OK, "entry_zone_why": "No entry zone: you hold NEWT."}})
    assert "No entry zone is shaded: you hold NEWT." in out["notes"]


def test_5_a_zone_that_cant_be_read_is_a_note_not_a_shape():
    for zone in ({"lo": 140.0, "hi": 130.0}, {"lo": float("nan"), "hi": 1.0}, {"lo": 1.0}, "x"):
        out = _b(evidence={"levels": {**LEVELS_OK, "entry_zone": zone, "entry_zone_why": None}})
        assert len(out["fig"].layout.shapes) == 0
        assert "No entry zone is shaded: the entry band couldn't be read." in out["notes"], zone


def test_5_levels_not_ok_or_missing_is_the_levels_note():
    for ev in ({"levels": {"state": "unavailable", "why": "w"}}, {}, {"levels": "x"}, None):
        out = _b(evidence=ev)
        assert "No entry zone is shaded: the price levels couldn't be read." in out["notes"], ev
        assert len(out["fig"].layout.shapes) == 0


# ═══════════════ 6. support / resistance ═══════════════
def test_6_only_finite_levels_draw_as_dotted_labelled_lines():
    sr = {"supports": [110.0, float("nan"), None, "abc", True, 105.5], "resistances": [160.0, math.inf, [1]]}
    fig = _fig(sr=sr)
    names = _names(fig)
    assert [n for n in names if n.startswith("Low turning point")] == ["Low turning point $110.00", "Low turning point $105.50"]
    assert [n for n in names if n.startswith("High turning point")] == ["High turning point $160.00"]
    for n in ("Low turning point $110.00", "High turning point $160.00"):
        assert _trace(fig, n).line.dash == "dot"


def test_6_levels_not_ok_draws_none_and_garbage_sr_never_raises():
    sr = {"supports": [110.0], "resistances": [160.0]}
    fig = _fig(sr=sr, evidence={"levels": {"state": "unavailable"}})
    assert not [n for n in _names(fig) if n.startswith(("Low turning point", "High turning point"))]
    for bad in (None, "x", {"supports": "x"}, {"supports": None, "resistances": 5}):
        assert _b(sr=bad)["state"] == "ok"


# ═══════════════ 7. your trades ═══════════════
def test_7_each_fill_sits_on_the_close_line_at_the_session_on_or_before_its_day():
    frame = _frame(AS_OF, n=300)
    closes = frame["Close"]
    tdf = _trades(("BUY", 10, 111.0, "2026-12-14"),               # a Monday
                  ("SELL", 4, 120.0, "2026-12-16"))
    fig = _fig(frame=frame, trades_df=tdf)
    tr = _trace(fig, "Your trades")
    xs = [pd.Timestamp(x) for x in tr.x]
    assert xs == [pd.Timestamp("2026-12-14"), pd.Timestamp("2026-12-16")]
    assert list(tr.y) == [closes[pd.Timestamp("2026-12-14")], closes[pd.Timestamp("2026-12-16")]]
    assert tr.marker.symbol == ("triangle-up", "triangle-down")


def test_7_a_saturday_dated_fill_lands_on_fridays_close_and_a_late_evening_et_fill_on_its_own_day():
    frame = _frame(AS_OF, n=300)
    tdf = _trades(("BUY", 5, 99.0, "2026-12-12"),                  # a Saturday
                  ("BUY", 5, 99.0, "2026-12-10T19:30:00-05:00"))   # 19:30 EST is still 12-10 in ET
    tr = _trace(_fig(frame=frame, trades_df=tdf), "Your trades")
    xs = sorted(pd.Timestamp(x) for x in tr.x)
    assert xs == [pd.Timestamp("2026-12-10"), pd.Timestamp("2026-12-11")]
    assert "Sat Dec 12" in "".join(tr.hovertext) and "Thu Dec 10" in "".join(tr.hovertext)


def test_7_a_fill_after_as_of_is_a_note_and_no_marker():
    tdf = _trades(("BUY", 5, 99.0, "2026-12-21"))
    out = _b(trades_df=tdf)
    assert "Your trades" not in _names(out["fig"])
    assert "A trade after Fri Dec 18 shows once that session's close is in." in out["notes"]
    # beside a fill that does draw: the marker stays, the note rides along
    out = _b(trades_df=_trades(("BUY", 5, 99.0, "2026-12-17"), ("SELL", 5, 101.0, "2026-12-21")))
    assert len(_trace(out["fig"], "Your trades").x) == 1
    assert "A trade after Fri Dec 18 shows once that session's close is in." in out["notes"]


def test_7_a_fill_before_the_frames_first_session_is_dropped_silently():
    frame = _frame(AS_OF, n=40)
    out = _b(frame=frame, trades_df=_trades(("BUY", 5, 50.0, "2025-01-06"), ("SELL", 5, 55.0, "2025-02-03")))
    assert "Your trades" not in _names(out["fig"])
    assert not [n for n in out["notes"] if "trade" in n.lower()]


def test_7_show_trades_false_draws_none_and_says_so_only_when_fills_exist():
    tdf = _trades(("BUY", 5, 99.0, "2026-12-17"))
    out = _b(trades_df=tdf, show_trades=False)
    assert "Your trades" not in _names(out["fig"])
    assert "Your trades are hidden while Hide values is on." in out["notes"]
    other = tdf.assign(ticker="OTHR")                     # fills, but none in NEWT
    later = _trades(("BUY", 5, 99.0, "2026-12-21"))       # a fill that would not draw (after as_of)
    for df in (other, pd.DataFrame(), later):
        out = _b(trades_df=df, show_trades=False)
        assert not [n for n in out["notes"] if "trade" in n.lower()]


def test_7_an_unreadable_journal_is_the_couldnt_be_read_note_and_an_empty_one_nothing():
    for bad in (None, "x", pd.DataFrame({"a": [1]})):
        for show in (True, False):
            out = _b(trades_df=bad, show_trades=show)
            assert "Your trades couldn't be read." in out["notes"], (bad, show)
            assert "Your trades" not in _names(out["fig"])
    out = _b(trades_df=pd.DataFrame())
    assert not [n for n in out["notes"] if "trade" in n.lower()]
    assert "Your trades" not in _names(out["fig"])


def test_7_the_hover_is_numbers_and_dates_only_never_journal_text():
    tdf = _trades(("BUY", 10, 111.0, "2026-12-14"), ("SELL", 2.5, 120.25, "2026-12-16"))
    tr = _trace(_fig(trades_df=tdf), "Your trades")
    assert tr.hovertext == ("Bought 10 shares at $111.00 on Mon Dec 14", "Sold 2.5 shares at $120.25 on Wed Dec 16")
    assert tr.hoverinfo == "text"
    blob = repr(tr.to_plotly_json())
    assert "script" not in blob and "alert" not in blob
    one = _trace(_fig(trades_df=_trades(("BUY", 1, 99.0, "2026-12-14"))), "Your trades")
    assert one.hovertext == ("Bought 1 share at $99.00 on Mon Dec 14",)


def test_7_the_chart_json_and_html_carry_no_journal_text_at_all():
    out = _b(trades_df=_trades(("BUY", 10, 111.0, "2026-12-14")))
    assert "alert" not in out["fig"].to_json() and "script" not in out["fig"].to_json()


# ═══════════════ 8. toggles ═══════════════
def _trace_indices(fig, names):
    return [i for i, t in enumerate(fig.data) if t.name in names]


def test_8_each_toggle_restyles_only_its_own_traces_and_starts_in_the_right_state():
    tdf = _trades(("BUY", 10, 111.0, "2026-12-14"))
    fig = _fig(core=_stop_core(120.0), evidence={"position": {"state": "not_applicable"}, "levels": LEVELS_OK},
               sr={"supports": [110.0], "resistances": [160.0]}, trades_df=tdf)
    want = {
        "vs S&P 500": (["S&P 500"], False),
        "50 / 200-day": (["50-day average", "200-day average"], True),
        "Stop + turning points": (["The stop the app would use $120.00", "Low turning point $110.00",
                                         "High turning point $160.00"], True),
        "Your trades": (["Your trades"], True),
    }
    btns = {b["label"]: b for b in _toggle_buttons(fig)}
    assert list(btns) == list(want)
    seen = set()
    for label, (names, on) in want.items():
        b = btns[label]
        idxs = _trace_indices(fig, names)
        if label == "vs S&P 500":      # an update: the traces and the right-hand axis move together
            assert b["method"] == "update"
            assert b["args"] == [{"visible": True}, {"yaxis2.visible": True}, idxs]
            assert b["args2"] == [{"visible": False}, {"yaxis2.visible": False}, idxs]
        else:
            assert b["method"] == "restyle" and b["args"][1] == idxs and b["args2"][1] == idxs
        assert not seen & set(idxs)
        seen |= set(idxs)
        first, second = b["args"][0]["visible"], b["args2"][0]["visible"]
        assert (first, second) == ((False, True) if on else (True, False))
        for i in idxs:   # the trace starts in the state the first click undoes
            assert (fig.data[i].visible is not False) == on, (label, i)
    # the close line belongs to no toggle
    assert 0 not in seen and fig.data[0].name == T


def test_8_the_trades_toggle_is_absent_without_a_trades_trace():
    for kw in (dict(trades_df=pd.DataFrame()), dict(trades_df=None), dict(show_trades=False,
               trades_df=_trades(("BUY", 1, 99.0, "2026-12-17")))):
        labels = [b["label"] for b in _toggle_buttons(_fig(**kw))]
        assert "Your trades" not in labels, kw


def test_8_the_sp500_toggle_and_axis_are_absent_without_an_index_frame_and_a_note_says_why():
    for bad in (None, _frame(AS_OF - timedelta(days=7), base=4000.0), pd.DataFrame(), "x"):
        out = _b(index_frame=bad)
        assert "S&P 500" not in _names(out["fig"]), bad
        assert "vs S&P 500" not in [b["label"] for b in _toggle_buttons(out["fig"])]
        assert "The S&P 500 comparison couldn't be read." in out["notes"]
        assert "yaxis2" not in out["fig"].to_plotly_json()["layout"]
        assert not [b for b in _range_buttons(out["fig"])[1:] if "yaxis2.range" in b["args"][0]]


def test_8_the_sp500_has_its_own_right_axis_and_range_per_window_and_starts_hidden():
    fig = _fig()
    sp = _trace(fig, "S&P 500")
    assert sp.yaxis == "y2" and sp.visible is False
    assert fig.layout.yaxis2.side == "right" and fig.layout.yaxis2.overlaying == "y"
    assert fig.layout.yaxis2.visible is False            # no tick labels while the S&P line is hidden
    index = _frame(AS_OF, base=4000.0, step=2.0)["Close"]
    for b, (_lab, n) in zip(_range_buttons(fig)[1:], rc.RANGES):
        lo, hi = b["args"][0]["yaxis2.range"]
        assert lo < index.iloc[-n:].min() and hi > index.iloc[-n:].max()


def test_8_no_toggle_for_an_overlay_that_isnt_drawn():
    labels = [b["label"] for b in _toggle_buttons(_fig(frame=_frame(AS_OF, n=30), index_frame=None))]
    assert labels == []                                  # no S&P, no averages, no levels, no trades


# ═══════════════ 9. the layout, failure, html ═══════════════
def test_9_the_layout_matches_the_report_look():
    fig = _fig()
    lay = fig.layout
    assert lay.height == 420 and lay.showlegend is True and lay.hovermode == "x unified"
    assert lay.title.text is None
    assert lay.paper_bgcolor == "rgba(0,0,0,0)" and lay.plot_bgcolor == "rgba(0,0,0,0)"
    assert lay.template.layout.paper_bgcolor == "rgb(17,17,17)"          # plotly_dark


def test_9_build_never_raises_and_a_failure_is_the_unavailable_dict():
    out = rc.build(ticker=T, frame="x", index_frame=None, as_of=AS_OF, core=None, evidence=None, home_row=None,
                   trades_df=None, today=None, show_trades=True)
    assert out["state"] == "unavailable" and out["fig"] is None and out["notes"] == []
    for g in (None, "x", 5, [], {}, float("nan")):
        out = rc.build(ticker=g, frame=g, index_frame=g, as_of=g, core=g, evidence=g, home_row=g, trades_df=g,
                       today=g, show_trades=g, sr=g)
        assert out["state"] == "unavailable" and out["fig"] is None
        out = rc.build(ticker=T, frame=_frame(AS_OF), index_frame=g, as_of=AS_OF, core=g, evidence=g,
                       home_row=g, trades_df=g, today=g, show_trades=g, sr=g)
        assert out["state"] == "ok"


def test_9_an_internal_failure_logs_and_says_the_chart_couldnt_be_drawn(monkeypatch, caplog):
    monkeypatch.setattr(rc, "_closes", lambda *a, **k: 1 / 0)
    with caplog.at_level(logging.WARNING):
        out = _b()
    assert out == {"state": "unavailable", "why": "an error while drawing it", "fig": None, "notes": []}
    assert any("couldn't be drawn" in r.getMessage() for r in caplog.records)


def test_9_fetch_start_reaches_730_days_back():
    assert rc.FETCH_CALENDAR_DAYS == 730
    assert rc.fetch_start(AS_OF) == AS_OF - timedelta(days=730)
    assert rc.MA_SESSIONS == (50, 200)


# ═══════════════ 9b. owner screenshot fixes (display) ═══════════════
def _full_fig():
    return _fig(core=_stop_core(120.0), evidence={"position": {"state": "not_applicable"}, "levels": LEVELS_OK},
                sr={"supports": [110.0, 105.0], "resistances": [160.0]},
                trades_df=_trades(("BUY", 10, 111.0, "2026-12-14")))


def test_9b_every_menu_has_explicit_colours_and_dark_text_so_the_fixed_active_highlight_is_legible():
    menus = _menus(_full_fig())
    assert len(menus) == 3
    disabled, rng, toggles = menus
    assert (disabled["bgcolor"], disabled["bordercolor"]) == ("#111827", "#374151")
    assert disabled["font"]["color"] == "#9ca3af"
    for m in (rng, toggles):
        assert (m["bgcolor"], m["bordercolor"]) == ("#d1d5db", "#374151")
        assert m["font"] == {"color": "#111827", "size": 12}
    # plotly.js paints the active / hovered button a fixed #F4FAFF (no updatemenu activecolor exists), so the
    # text must be dark: a light font there is the white-on-white defect
    assert int(rng["font"]["color"][1:3], 16) < 0x40
    assert rng["showactive"] is True and toggles["showactive"] is False


def test_9b_the_sp500_toggle_is_an_update_with_only_its_own_indices_and_the_axis_starts_invisible():
    fig = _full_fig()
    btn = next(b for b in _toggle_buttons(fig) if b["label"] == "vs S&P 500")
    idx = [i for i, t in enumerate(fig.data) if t.name == "S&P 500"]
    assert btn["method"] == "update" and len(idx) == 1
    assert btn["args"] == [{"visible": True}, {"yaxis2.visible": True}, idx]
    assert btn["args2"] == [{"visible": False}, {"yaxis2.visible": False}, idx]
    assert fig.layout.yaxis2.visible is False
    for b in _toggle_buttons(fig):
        if b["label"] != "vs S&P 500":
            assert b["method"] == "restyle"
    # the range buttons still set the right-hand range
    assert all("yaxis2.range" in b["args"][0] for b in _range_buttons(fig)[1:])


def test_9b_turning_points_draw_no_on_chart_text_but_keep_name_and_hover_and_the_stop_keeps_its_text():
    fig = _full_fig()
    for name in ("Low turning point $110.00", "Low turning point $105.00", "High turning point $160.00"):
        tr = _trace(fig, name)
        assert tr.mode == "lines" and tr.text is None, name
        assert name in tr.hovertemplate
    stop = _trace(fig, "The stop the app would use $120.00")
    assert stop.mode == "lines+text" and list(stop.text) == ["", "The stop the app would use $120.00"]


def test_9b_the_legend_is_a_key_only_and_no_level_line_is_in_it():
    fig = _full_fig()
    lg = fig.layout.legend
    assert fig.layout.showlegend is True
    assert (lg.orientation, lg.x, lg.y, lg.xanchor, lg.yanchor) == ("h", 0, -0.12, "left", "top")
    assert lg.itemclick is False and lg.itemdoubleclick is False and lg.font.size == 11
    assert fig.layout.margin.b == 60
    for t in fig.data:
        is_level = t.name.startswith(("Low turning point", "High turning point", "The stop", "Your trailing"))
        if is_level:
            assert t.showlegend is False, t.name
        else:
            assert t.showlegend is not False, t.name
    keyed = [t.name for t in fig.data if t.showlegend is not False]
    assert keyed == [T, "50-day average", "200-day average", "S&P 500", "Your trades"]


# ═══════════════ 10. html ═══════════════
def test_10_html_embeds_plotly_and_is_a_fragment():
    out = rc.html(_fig())
    assert "plotly" in out and "<html" not in out.lower() and "<body" not in out.lower()
    assert "displaylogo" in out


def test_10_the_module_is_pure_and_reads_no_clock():
    import ast
    from pathlib import Path
    src = (Path(rc.__file__)).read_text(encoding="utf-8")
    tree = ast.parse(src)
    mods = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not {m for m in mods if m and m.split(".")[0] in {"streamlit", "requests", "yfinance", "supabase"}}
    assert "stock_analyzer.db" not in mods and "stock_analyzer.constants" not in mods
    assert "utcnow" not in src and "date.today" not in src and "now_et" not in src and "today_et" not in src

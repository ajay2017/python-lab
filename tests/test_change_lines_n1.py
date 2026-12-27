"""A8 C2-1 (N1): 📈 Analysis's "What would change the call?" expander and the 📄 report's change
section are ONE code path (`research_report.change_lines`, fed by `research_report.home_inputs`).

Pinned here: `sell_signal_trim.full_exit_window` (Act Today's own full-exit window test), the home
reading (`home_inputs`: the frame, the row, Home's build clock, the window read at THAT clock), every
branch of `change_lines` with its exact "why" text, the identity of the report's `_change` section with
`change_lines`, the rules the lines describe (add / trim / exit), and the app.py wiring (source pins
only: no test imports app.py). Pure: no network, no DB.
"""
from __future__ import annotations

import ast
import datetime as dt
import pathlib
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import daily_briefing as dbr
from stock_analyzer import report_window as rw
from stock_analyzer import research_report as rr
from stock_analyzer import scoring, sell_card_owner, sell_signal_trim
from stock_analyzer import stale_withhold as sw
from stock_analyzer import verdict_distance as vd
from stock_analyzer.constants import (
    ADD_WINNER_MIN_GAP_PCT,
    COMPOSITE_BUY,
    COMPOSITE_HOLD,
    COMPOSITE_SELL,
    COMPOSITE_STRONG_BUY,
    EARNINGS_IMMINENT_DAYS,
)
from tests import test_research_report as TR

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
ET = ZoneInfo("America/New_York")
T = TR.T
D0 = dt.date(2026, 12, 21)
BUILT = dt.datetime(2026, 12, 21, 10, 42, tzinfo=ET)
BUILT_ISO = BUILT.isoformat()
SCORE = 70.0


def _iso_in(days, base=D0):
    return (base + dt.timedelta(days=days)).isoformat()


def _held_entry(days=1, state="date", base=D0):
    return {"earnings": _iso_in(days, base), "earnings_resolved": {"state": state}}


def _view_entry(days=1, state="date", now=BUILT):
    v = sell_signal_trim.read_view({T: _held_entry(days, state, now.date())}, now.date(), now)
    return v[T]


def _pdf():
    return pd.DataFrame({"Ticker": [f" {T.lower()} ", "MSFT"], "Score": [SCORE, 50.0],
                         "Shares": [10.0, 5.0]})


_OK_ROW = {"frame_shares_ok": True, "state": "current", "book": {"state": "current", "touched": frozenset()}}


def _hi(**over):
    k = dict(memo={"built_at_iso": BUILT_ISO}, port_df=_pdf(), held_data={T: _held_entry()},
             ticker=T, read_row=dict(_OK_ROW))
    k.update(over)
    return rr.home_inputs(**k)


def _home(window=None, frame="ok", score=SCORE, built=BUILT_ISO):
    return {"home_row": ({"Score": score} if frame == "ok" else None), "home_built_at": built,
            "in_earnings_window": window, "frame": frame}


def _cl(**over):
    k = dict(held=True, unpriced=False, ticker=T, bundle={"total": 60.0}, basis="equity",
             home=_home(), today=D0)
    k.update(over)
    return rr.change_lines(**k)


# ═══════════════ sell_signal_trim.full_exit_window ═══════════════════════════════════════
def test_full_exit_window_true_in_the_window_and_not_maybe():
    assert sell_signal_trim.full_exit_window(_view_entry(days=1)) is True
    assert sell_signal_trim.full_exit_window(_view_entry(days=EARNINGS_IMMINENT_DAYS)) is True


def test_full_exit_window_false_in_the_maybe_state():
    e = {"days": 0, "iso": D0.isoformat(), "resolved_state": "date", "report": {"state": rw.MAYBE}}
    assert sell_signal_trim._window(e)[0] is True and sell_signal_trim._window(e)[1] is True
    assert sell_signal_trim.full_exit_window(e) is False


def test_full_exit_window_false_outside_the_window():
    assert sell_signal_trim.full_exit_window(_view_entry(days=EARNINGS_IMMINENT_DAYS + 1)) is False
    assert sell_signal_trim.full_exit_window(_view_entry(days=-1)) is False


def test_full_exit_window_none_on_a_failed_date_read():
    assert sell_signal_trim.full_exit_window(_view_entry(days=1, state="failed")) is None


@pytest.mark.parametrize("bad", [None, "x", 3, [], ()])
def test_full_exit_window_none_for_a_non_dict(bad):
    assert sell_signal_trim.full_exit_window(bad) is None


def test_full_exit_window_none_when_window_raises(monkeypatch):
    def boom(_e):
        raise RuntimeError("x")
    monkeypatch.setattr(sell_signal_trim, "_window", boom)
    assert sell_signal_trim.full_exit_window({"days": 1}) is None


def test_full_exit_window_agrees_with_decide_s_exit_mode():
    # `decide` sells all exactly when full_exit_window is True and the score is a Strong Sell
    row = {"Ticker": T, "Shares": 10.0, "Score": COMPOSITE_SELL - 1}
    for days, want in ((1, "exit"), (EARNINGS_IMMINENT_DAYS + 1, None)):
        e = _view_entry(days=days)
        d = sell_signal_trim.decide(T, row, e, None, BUILT)
        assert (d.get("mode") == sell_signal_trim.MODE_EXIT) == (want == "exit")
        assert sell_signal_trim.full_exit_window(e) is (want == "exit")


# ═══════════════ the rules the lines describe ═════════════════════════════════════════════
def test_the_add_line_stays_true_for_strong_buy_only():
    def row(signal):
        return {"Signal": signal, "Score": COMPOSITE_STRONG_BUY, "Gap to Stop (%)": ADD_WINNER_MIN_GAP_PCT}
    assert dbr._add_entry_ok(row("Buy")) is False
    assert dbr._add_entry_ok(row("Strong Buy")) is True


def test_the_trim_and_exit_bounds_are_the_constants_the_lines_name():
    assert sell_signal_trim.bucket(COMPOSITE_SELL - 0.01) == "strong"
    assert sell_signal_trim.bucket(COMPOSITE_SELL) == "sell"
    assert scoring.recommendation(COMPOSITE_HOLD)["label"] == "Hold"
    under = scoring.recommendation(COMPOSITE_HOLD - 0.01)["label"]
    assert sell_card_owner.is_sell_signal(under) is True


# ═══════════════ home_inputs ═════════════════════════════════════════════════════════════
def test_home_inputs_frame_ok_with_the_row_present():
    out = _hi()
    assert set(out) == {"home_row", "home_built_at", "in_earnings_window", "frame"}
    assert out["frame"] == "ok" and out["home_row"]["Score"] == SCORE
    assert out["home_built_at"] == BUILT_ISO


def test_home_inputs_ticker_absent_from_the_frame_is_no_row():
    out = _hi(port_df=pd.DataFrame({"Ticker": ["MSFT"], "Score": [50.0]}))
    assert out["frame"] == "ok" and out["home_row"] is None


@pytest.mark.parametrize("pdf", [None, "x", pd.DataFrame(), pd.DataFrame({"Score": [1.0]})])
def test_home_inputs_unusable_frame_is_no_row(pdf):
    assert _hi(port_df=pdf)["home_row"] is None


def _book(state, touched):
    return {"state": state, "touched": touched, "sold": frozenset(), "built_at": "10:42"}


def _real_row(state, touched=frozenset(), *, frame_current=False, t=T):
    """A row from the REAL `stale_withhold.analysis_read` over a hand-built Act Today read."""
    read = {"view": None, "why": "stale", "book": _book(state, touched), "partial": None}
    return sw.analysis_read(read, None, t, decision={"held": True, "label": "Hold", "basis": "ok"},
                            frame_current=frame_current)


def test_home_inputs_current_book_is_ok_with_the_row():
    out = _hi(read_row=_real_row(sw.CURRENT))
    assert out["frame"] == "ok" and out["home_row"]["Score"] == SCORE


@pytest.mark.parametrize("frame_current", [False, True])
def test_home_inputs_changed_with_this_name_touched_is_traded_even_after_a_refresh(frame_current):
    # frame_current True (a post-trade refresh) makes frame_shares_ok True for the row, but Home
    # never scored this name on the new book: the frame must read "traded", not "ok".
    row = _real_row(sw.CHANGED, frozenset({T}), frame_current=frame_current)
    assert row["frame_shares_ok"] is frame_current
    out = _hi(read_row=row)
    assert out["frame"] == "traded" and out["home_row"] is None


@pytest.mark.parametrize("touched", [None, "AAPL", 5])
@pytest.mark.parametrize("frame_current", [False, True])
def test_home_inputs_changed_with_touched_unreadable_is_traded(touched, frame_current):
    out = _hi(read_row=_real_row(sw.CHANGED, touched, frame_current=frame_current))
    assert out["frame"] == "traded" and out["home_row"] is None


@pytest.mark.parametrize("touched", [frozenset({"MSFT"}), {"msft"}, [" msft "], ("MSFT",), frozenset()])
def test_home_inputs_changed_with_this_name_untouched_is_ok_with_the_row(touched):
    row = {"state": "changed", "book": _book("changed", touched)}
    out = _hi(read_row=row)
    assert out["frame"] == "ok" and out["home_row"]["Score"] == SCORE


def test_home_inputs_changed_untouched_through_analysis_read_is_ok():
    out = _hi(read_row=_real_row(sw.CHANGED, frozenset({"MSFT"})))
    assert out["frame"] == "ok" and out["home_row"]["Score"] == SCORE


def test_home_inputs_changed_with_no_book_or_a_blank_ticker_is_traded():
    assert _hi(read_row={"state": "changed"})["frame"] == "traded"
    assert _hi(read_row={"state": "changed", "book": "x"})["frame"] == "traded"
    blank = _hi(ticker="  ", read_row={"state": "changed", "book": _book("changed", frozenset())})
    assert blank["frame"] == "traded"


@pytest.mark.parametrize("state", [sw.UNREAD, sw.OFFLINE])
@pytest.mark.parametrize("frame_current", [False, True])
def test_home_inputs_unread_and_offline_are_unread_even_with_frame_shares_ok(state, frame_current):
    # Home's check isn't today's (UNREAD) or its Brief build failed (OFFLINE): the row is withheld
    # on the page, so no frame, whatever `frame_shares_ok` says.
    row = _real_row(state, None, frame_current=frame_current)
    assert row["frame_shares_ok"] is frame_current and row["withheld"] is True
    out = _hi(read_row=row)
    assert out["frame"] == "unread" and out["home_row"] is None


@pytest.mark.parametrize("rrow", [None, "offline", 3, {}, {"frame_shares_ok": True},
                                  {"frame_shares_ok": True, "state": "weird"},
                                  {"frame_shares_ok": False, "state": "offline"}])
def test_home_inputs_unread_frame_is_no_row(rrow):
    out = _hi(read_row=rrow)
    assert out["frame"] == "unread" and out["home_row"] is None


@pytest.mark.parametrize("memo", [None, {}, {"built_at_iso": None}, {"built_at_iso": "  "},
                                  {"built_at_iso": 5}, "x"])
def test_home_inputs_no_build_clock_reads_no_window(memo):
    out = _hi(memo=memo)
    assert out["home_built_at"] is None and out["in_earnings_window"] is None


def test_home_inputs_an_unparsable_build_clock_reads_no_window():
    out = _hi(memo={"built_at_iso": "not a time"})
    assert out["home_built_at"] == "not a time" and out["in_earnings_window"] is None


@pytest.mark.parametrize("held", [None, {}, {"MSFT": _held_entry()}, {T: "x"}, "x"])
def test_home_inputs_name_absent_from_the_held_bundles_reads_no_window(held):
    assert _hi(held_data=held)["in_earnings_window"] is None


def test_home_inputs_window_is_read_at_the_build_clock():
    assert _hi()["in_earnings_window"] is True
    # the same entry, with Home built a few days later: the earnings date is past, so outside
    later = (BUILT + dt.timedelta(days=EARNINGS_IMMINENT_DAYS + 3)).isoformat()
    assert _hi(memo={"built_at_iso": later})["in_earnings_window"] is False
    # a failed date read is unread, never False
    assert _hi(held_data={T: _held_entry(state="failed")})["in_earnings_window"] is None


def test_home_inputs_finds_the_name_under_its_raw_or_upper_key():
    assert _hi(held_data={T: _held_entry()}, ticker=T.lower())["in_earnings_window"] is True
    assert _hi(held_data={T.lower(): _held_entry()}, ticker=T.lower())["in_earnings_window"] is True


def test_home_inputs_a_utc_stamp_converts_to_the_et_day():
    # 02:30Z on Dec 22 is 9:30 PM ET on Dec 21. Earnings imminent+1 days after the ET day: outside
    # the window at the ET clock; read on the UTC date it would be exactly on the window's edge.
    utc = "2026-12-22T02:30:00+00:00"
    held = {T: _held_entry(days=EARNINGS_IMMINENT_DAYS + 1, base=D0)}
    assert _hi(memo={"built_at_iso": utc}, held_data=held)["in_earnings_window"] is False
    on_utc_day = {T: _held_entry(days=EARNINGS_IMMINENT_DAYS, base=dt.date(2026, 12, 22))}
    assert _hi(memo={"built_at_iso": utc}, held_data=on_utc_day)["in_earnings_window"] is False
    held_et = {T: _held_entry(days=EARNINGS_IMMINENT_DAYS, base=D0)}
    assert _hi(memo={"built_at_iso": utc}, held_data=held_et)["in_earnings_window"] is True


def test_home_inputs_a_naive_stamp_is_read_as_et_wall_time():
    naive = "2026-12-21T10:42:00"
    assert _hi(memo={"built_at_iso": naive})["in_earnings_window"] is True


@pytest.mark.parametrize("bad", [None, "x", 3, [], {}, pd.DataFrame(), object()])
def test_home_inputs_never_raises_on_junk(bad):
    out = rr.home_inputs(memo=bad, port_df=bad, held_data=bad, ticker=bad, read_row=bad)
    assert out == {"home_row": None, "home_built_at": None, "in_earnings_window": None,
                   "frame": "unread"}


# ═══════════════ change_lines ═════════════════════════════════════════════════════════════
def test_change_lines_holdings_unread_is_not_applicable():
    out = _cl(held=None)
    assert out == {"state": "not_applicable",
                   "why": "your holdings couldn't be read, so no distance is shown"}


def test_change_lines_unpriced_holding_is_not_applicable():
    out = _cl(held=True, unpriced=True)
    assert out == {"state": "not_applicable",
                   "why": f"your {T} holding couldn't be priced, so no distance is shown"}


@pytest.mark.parametrize("held", [True, False])
def test_change_lines_a_book_changed_since_home_built_is_unavailable(held):
    # A not-held name is covered too: a buy after Home's build leaves the name out of Home's book,
    # so "not held" would be out of date and the Buy line would be measured for a name you hold.
    out = _cl(held=held, home=_home(frame="traded"))
    assert out == {"state": "unavailable",
                   "why": f"🏠 Home's figures for {T} are from before your latest trade, so no "
                          f"distance is shown"}


def test_change_lines_not_held_reads_the_buy_line_when_the_frame_is_unread():
    # "unread" (no book state read) leaves a not-held name's Buy line alone: that line reads only
    # the page's own score, and Home's held set already decided "not held".
    out = _cl(held=False, home=_home(frame="unread"))
    assert out["state"] == "ok" and out["lines"] == [
        vd.buy_line(vd.buy_boundary({"total": 60.0}, "equity"), T)]


def test_change_lines_held_on_an_unread_frame_has_its_own_reason():
    out = _cl(home=_home(frame="unread"))
    assert out == {"state": "unavailable",
                   "why": f"🏠 Home hasn't checked {T} for today's book, so no distance is shown"}


def test_change_lines_held_on_a_traded_frame_keeps_the_traded_reason():
    assert "latest trade" in _cl(home=_home(frame="traded"))["why"]


@pytest.mark.parametrize("home", [None, {}, _home(score=None),
                                  _home(score=float("nan")), _home(score="x")])
def test_change_lines_held_with_no_readable_score_is_unavailable(home):
    out = _cl(home=home)
    assert out == {"state": "unavailable",
                   "why": f"🏠 Home's score for {T} couldn't be read, so no distance is shown"}


def test_change_lines_held_ok_is_the_add_and_trim_lines_with_home_s_stamp():
    out = _cl(home=_home(window=False))
    want = vd.held_lines(vd.held_boundaries(SCORE, in_earnings_window=False), T)
    assert out["state"] == "ok" and out["why"] is None and out["lines"] == want
    assert len(out["lines"]) == 2
    assert out["source"] == f"Score {SCORE:.1f} from 🏠 Home (built 10:42 AM ET)"


def test_change_lines_held_in_the_exit_window_adds_the_third_line():
    out = _cl(home=_home(window=True))
    assert len(out["lines"]) == 3
    assert out["lines"] == vd.held_lines(vd.held_boundaries(SCORE, in_earnings_window=True), T)
    for w in (False, None, "yes", 1):
        assert len(_cl(home=_home(window=w))["lines"]) == 2, w


def test_change_lines_held_without_a_build_clock_says_so():
    out = _cl(home=_home(built=None))
    assert out["state"] == "ok" and out["source"].endswith("(build time not recorded)")


def test_change_lines_held_never_repeats_clears_when_or_the_old_levers():
    text = " ".join(_cl(home=_home(window=True))["lines"] + _cl(held=False)["lines"])
    for needle in ("Clears when", "To reach", "most impactful", "pillar", "Technical"):
        assert needle not in text, needle


def test_change_lines_not_held_is_the_buy_line_only():
    out = _cl(held=False)
    want = vd.buy_line(vd.buy_boundary({"total": 60.0}, "equity"), T)
    assert out == {"state": "ok", "why": None, "lines": [want], "source": None}
    assert "Strong Buy" not in want


def test_change_lines_not_held_unreadable_score_is_unavailable():
    for bundle in ({}, {"total": None}, {"total": float("nan")}, None, "x"):
        out = _cl(held=False, bundle=bundle)
        assert out == {"state": "unavailable",
                       "why": f"{T}'s score couldn't be read, so no distance is shown"}, bundle


def test_change_lines_an_etf_reads_etf_total():
    out = _cl(held=False, basis="etf", bundle={"etf_total": COMPOSITE_BUY + 3, "total": 1.0})
    assert out["state"] == "ok" and f"{COMPOSITE_BUY + 3:.1f}" in out["lines"][0]
    assert _cl(held=False, basis="withheld")["state"] == "unavailable"


def test_change_lines_a_blank_ticker_reads_this_name():
    assert _cl(held=None, ticker="")["why"] == "your holdings couldn't be read, so no distance is shown"
    assert "this name" in _cl(held=True, unpriced=True, ticker="  ")["why"]


@pytest.mark.parametrize("bad", [None, "x", 3, [], {}, object()])
def test_change_lines_never_raises_on_junk(bad):
    for held in (True, False, None, bad):
        out = rr.change_lines(held=held, unpriced=bad, ticker=bad, bundle=bad, basis=bad,
                              home=bad, today=bad)
        assert out["state"] in rr.SECTION_STATES


# ═══════════════ the report's change section is change_lines ══════════════════════════════
def test_the_report_change_section_equals_change_lines_for_a_held_name():
    for w in (True, False, None):
        sec = TR._build(TR._held_rl(), home_row=dict(TR.HOME_ROW), home_built_at=TR.HOME_AT,
                        in_earnings_window=w)["change"]
        cl = rr.change_lines(held=True, unpriced=False, ticker=T, bundle={}, basis="equity",
                             home={"home_row": dict(TR.HOME_ROW), "home_built_at": TR.HOME_AT,
                                   "in_earnings_window": w, "frame": "ok"},
                             today=TR.TB.TODAY)
        assert sec["lines"] == cl["lines"] and sec["source"] == cl["source"]
        assert sec["clears_when"] is None


def test_the_report_change_section_equals_change_lines_for_a_not_held_name():
    sec = TR._build(TR._buy_rl())["change"]
    cl = rr.change_lines(held=False, unpriced=False, ticker=T, bundle=TR._kw()["bundle"],
                         basis="equity", home=None, today=TR.TB.TODAY)
    assert sec["state"] == "ok" and sec["lines"] == cl["lines"]
    assert "source" not in sec


# ═══════════════ the module stays a relay ═════════════════════════════════════════════════
def test_the_new_functions_call_no_decision_function():
    tree = ast.parse((_ROOT / "stock_analyzer" / "research_report.py").read_text(encoding="utf-8"))
    seen = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.FunctionDef) and n.name in ("home_inputs", "change_lines"):
            seen.add(n.name)
            for c in ast.walk(n):
                if isinstance(c, ast.Call):
                    f = c.func
                    name = f.id if isinstance(f, ast.Name) else getattr(f, "attr", "")
                    assert name not in TR.FORBIDDEN_CALLS, (n.name, name)
    assert seen == {"home_inputs", "change_lines"}


# ═══════════════ app.py wiring (source pins) ══════════════════════════════════════════════
def _app():
    return (_ROOT / "app.py").read_text(encoding="utf-8")


def test_app_expander_is_titled_what_would_change_the_call():
    src = _app()
    assert 'st.expander("📈 What would change the call?"' in src
    assert "What would change this signal" not in src


def test_app_reads_the_two_shared_functions_inside_the_analysis_page():
    src = _app()
    page = src[src.index("# N1 (A8 C2-1): what would change the call"):]
    page = page[:page.index("# Source links")]
    assert "research_report.home_inputs(" in page
    assert "research_report.change_lines(" in page
    assert 'stale_withhold.analysis_read(' in page
    assert '_get_or_offline(st.session_state, "_last_held_data")' in page
    assert '_an_bk["memo"]' in page


def test_app_no_longer_has_the_old_tier_ladder_expander():
    src = _app()
    assert "_verdict_distance" not in src
    assert "verdict_distance.compute" not in src
    assert "most impactful" not in src
    assert "To reach" not in src
    assert "_downgrade_info" not in src and "_upgrade_info" not in src


def test_app_escapes_dollar_signs_in_the_lines():
    src = _app()
    page = src[src.index("# N1 (A8 C2-1): what would change the call"):]
    page = page[:page.index("# Source links")]
    assert '_cx_line.replace("$", chr(92) + "$")' in page


def test_the_user_guide_describes_the_new_expander():
    src = _app()
    assert 'The **"📈 What would change the call?" expander**' in src
    assert "The **verdict upgrade/downgrade expander**" not in src

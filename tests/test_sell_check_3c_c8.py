"""Sell-check batch 3C, chunk C8 (BenchmarkBarAge, owner decision U6; spec
docs/plans/sell-check-unread-3c.md "C8").

A risk-off regime leg (the S&P 500 trend, VIX) whose last bar is older than the previous
trading session must not read as a CLEAR leg today: a stale clear leg is dropped (it reads
unread), a stale tripped leg is kept with a "check today's value" note. Arming never
changes (`risk_off_regime(effective)[0] == risk_off_regime(raw)[0]` on the full grid).
`stock_analyzer/benchmark_age.py` is pure (the clock is a parameter); app.py / cron are
pinned by AST and source. No network, no DB, no clock.
"""
from __future__ import annotations

import ast
import importlib
import pathlib
import sys
from datetime import date
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

for _mod in ("streamlit", "vaderSentiment", "vaderSentiment.vaderSentiment"):
    if _mod not in sys.modules:
        try:
            importlib.import_module(_mod)
        except ImportError:
            sys.modules[_mod] = MagicMock()

from stock_analyzer import benchmark_age as ba
from stock_analyzer import exit_advisor, protective_coverage, regime_read, risk_off_check, sell_check_notice
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer.constants import RISK_OFF_TREND_MA, RISK_OFF_VIX_LEVEL
from tests._ast_cache import shared_tree, source_segment

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")
_H = "stock_analyzer.headless_alert_engine."

TODAY = date(2026, 12, 4)           # a Friday; previous trading day = Thu 2026-12-03
FRESH = date(2026, 12, 3)
STALE = date(2026, 12, 2)           # Wed: 1 session older than the anchor


# ───────────────────────────── helpers ──────────────────────────────────────────────
def _spy(last, state="clear", n=RISK_OFF_TREND_MA + 50, tz=None):
    """A dated daily frame ending on `last` (ET date). state: tripped | clear | short."""
    if state == "short":
        n = 100
    idx = pd.bdate_range(end=last, periods=n)
    if tz:
        # bar stamped late in the ET day, i.e. the NEXT UTC date (02:00Z)
        idx = (idx + pd.Timedelta(days=1, hours=2)).tz_localize(tz)
    close = [100.0] * n
    if state == "tripped":
        close[-1] = 50.0
    elif state == "clear":
        close[-1] = 120.0
    return pd.DataFrame({"Close": close}, index=idx)


def _vix(state):
    return {"above": RISK_OFF_VIX_LEVEL + 5.0, "below": RISK_OFF_VIX_LEVEL - 10.0, None: None}[state]


def _eff(spy, vix, vix_bar, today=TODAY):
    return ba.regime_inputs(spy, vix, vix_bar, today=today)


def _armed(spy, vix):
    return exit_advisor.risk_off_regime(
        spy, vix, trend_ma=RISK_OFF_TREND_MA, vix_threshold=RISK_OFF_VIX_LEVEL)[0]


# ═════════════════════ sessions_old: the time-context matrix ════════════════════════
@pytest.mark.parametrize("today,last_bar,expected", [
    (date(2026, 11, 30), date(2026, 11, 27), 0),    # Mon premarket / Fri (a half day)
    (date(2026, 11, 27), date(2026, 11, 25), 0),    # Fri after Thanksgiving / Wed
    (date(2027, 1, 19), date(2027, 1, 15), 0),      # Tue after a Monday holiday / Fri
    (date(2026, 12, 5), date(2026, 12, 4), 0),      # Saturday / Friday
    (date(2026, 12, 6), date(2026, 12, 3), 1),      # Sunday / Thursday
    (date(2026, 12, 2), date(2026, 12, 1), 0),      # a trading day / yesterday
    (date(2026, 12, 2), date(2026, 12, 2), 0),      # a trading day / today
    (date(2026, 12, 3), date(2026, 12, 1), 1),      # one session behind
    (date(2026, 12, 4), date(2026, 11, 30), 3),     # three sessions behind
    (date(2026, 12, 2), date(2026, 12, 9), 0),      # a bar dated after today is never stale
])
def test_sessions_old_time_context_matrix(today, last_bar, expected):
    assert ba.sessions_old(last_bar, today) == expected


def test_sessions_old_none_when_undated_and_never_raises():
    assert ba.sessions_old(None, TODAY) is None
    assert ba.sessions_old("not a date", TODAY) is None
    assert ba.sessions_old(FRESH, None) is None
    assert ba.sessions_old(object(), object()) is None


def test_dst_change_day_uses_et_dates_for_tz_aware_bars():
    # 2027-03-14 is the spring-forward Sunday. A bar stamped 02:00Z belongs to the PREVIOUS
    # ET evening (Fri 03-12 in EST, Mon 03-15 in EDT): the UTC calendar date is a day later.
    before = _spy(date(2027, 3, 12), tz="UTC")
    after = _spy(date(2027, 3, 15), tz="UTC")
    assert protective_coverage.last_bar_session(before) == date(2027, 3, 12)
    assert protective_coverage.last_bar_session(after) == date(2027, 3, 15)
    # Wed 03-17: the anchor is Tue 03-16; a Mon 03-15 (ET) bar is 1 session old. Reading the
    # UTC stamp (03-16) would have called it fresh.
    out = ba.regime_inputs(after, None, None, today=date(2027, 3, 17))
    assert [(s["leg"], s["sessions_old"]) for s in out["stale"]] == [("spy", 1)]
    # Tue 03-16: the same bar IS the anchor session: fresh.
    assert ba.regime_inputs(after, None, None, today=date(2027, 3, 16))["stale"] == []


def test_range_index_frame_is_undated_and_never_flagged():
    flat = pd.DataFrame({"Close": [100.0] * (RISK_OFF_TREND_MA + 10)})
    assert not isinstance(flat.index, pd.DatetimeIndex)
    out = _eff(flat, _vix("above"), None)
    assert out["stale"] == []
    assert out["spy"] is flat and out["vix"] == _vix("above")


def test_vix_with_no_date_is_never_flagged():
    out = _eff(None, _vix("below"), None)
    assert out["stale"] == [] and out["vix"] == _vix("below")


# ═════════════════════ regime_inputs: drop clear, keep tripped ══════════════════════
def test_stale_clear_spy_leg_is_dropped_and_reads_unread():
    spy = _spy(STALE, "clear")
    out = _eff(spy, _vix("below"), FRESH)
    assert out["spy"] is None
    assert out["vix"] == _vix("below")
    assert out["stale"] == [{"leg": "spy", "last_bar": STALE, "sessions_old": 1, "kept": False}]
    assert regime_read.read_regime(out["spy"], out["vix"])["trend"] == "unread"


def test_stale_clear_vix_leg_is_dropped_and_reads_unread():
    out = _eff(_spy(FRESH, "clear"), _vix("below"), STALE)
    assert out["vix"] is None
    assert out["stale"] == [{"leg": "vix", "last_bar": STALE, "sessions_old": 1, "kept": False}]
    assert regime_read.read_regime(out["spy"], out["vix"])["vix"] == "unread"


def test_stale_tripped_legs_are_kept_with_the_flag():
    spy = _spy(STALE, "tripped")
    out = _eff(spy, _vix("above"), STALE)
    assert out["spy"] is spy and out["vix"] == _vix("above")
    assert [(s["leg"], s["kept"]) for s in out["stale"]] == [("spy", True), ("vix", True)]
    assert regime_read.read_regime(out["spy"], out["vix"])["state"] == "risk_off"


def test_stale_unread_legs_are_not_listed():
    # short history and no VIX: nothing to drop, nothing to caveat
    out = _eff(_spy(STALE, "short"), None, STALE)
    assert out["stale"] == []


def test_fresh_inputs_pass_through_untouched():
    spy = _spy(FRESH, "clear")
    out = _eff(spy, _vix("below"), FRESH)
    assert out == {"spy": spy, "vix": _vix("below"), "stale": []} or (
        out["spy"] is spy and out["vix"] == _vix("below") and out["stale"] == [])


def test_vix_last_bar_accepts_a_datetime_or_an_iso_string():
    stamp = pd.Timestamp("2026-12-02 16:00")
    assert _eff(None, _vix("below"), stamp)["stale"][0]["last_bar"] == STALE
    assert _eff(None, _vix("below"), "2026-12-02")["stale"][0]["last_bar"] == STALE
    assert _eff(None, _vix("below"), "garbage")["stale"] == []


@pytest.mark.parametrize("spy_state", ["tripped", "clear", "short", None])
@pytest.mark.parametrize("vix_state", ["above", "below", None])
@pytest.mark.parametrize("spy_stale", [False, True])
@pytest.mark.parametrize("vix_stale", [False, True])
def test_arming_never_changes_on_the_full_grid(spy_state, vix_state, spy_stale, vix_stale):
    spy = None if spy_state is None else _spy(STALE if spy_stale else FRESH, spy_state)
    vix = _vix(vix_state)
    out = _eff(spy, vix, STALE if vix_stale else FRESH)
    assert _armed(out["spy"], out["vix"]) == _armed(spy, vix)
    # the effective inputs never invent a tripped leg
    raw_read = regime_read.read_regime(spy, vix)
    eff_read = regime_read.read_regime(out["spy"], out["vix"])
    for leg in ("trend", "vix"):
        if raw_read[leg] == "tripped":
            assert eff_read[leg] == "tripped"
        if eff_read[leg] == "tripped":
            assert raw_read[leg] == "tripped"


def test_regime_inputs_never_raises_and_returns_the_raw_inputs():
    boom = object()
    out = ba.regime_inputs(boom, 20.0, "2026-12-02", today=None)
    assert out == {"spy": boom, "vix": 20.0, "stale": []}
    out = ba.regime_inputs(None, None, None, today=TODAY)
    assert out == {"spy": None, "vix": None, "stale": []}


def test_regime_inputs_failure_inside_read_regime_returns_raw(monkeypatch):
    def _bad(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(ba.regime_read, "read_regime", _bad)
    spy = _spy(STALE, "clear")
    assert ba.regime_inputs(spy, 10.0, STALE, today=TODAY) == {"spy": spy, "vix": 10.0, "stale": []}


# ═════════════════════ note(): wording ══════════════════════════════════════════════
def _entry(leg, last_bar, n, kept):
    return {"leg": leg, "last_bar": last_bar, "sessions_old": n, "kept": kept}


def test_note_dropped_vix_one_session():
    assert ba.note([_entry("vix", date(2026, 12, 2), 1, False)]) == (
        "⚠ VIX's last close is from Wed Dec 2 (1 trading session old), so it isn't counted "
        "as clear today: the risk-off de-risk check treats it as unread.")


def test_note_dropped_spy_two_sessions():
    assert ba.note([_entry("spy", date(2026, 11, 30), 2, False)]) == (
        "⚠ The S&P 500's last close is from Mon Nov 30 (2 trading sessions old), so it isn't "
        "counted as clear today: the risk-off de-risk check treats it as unread.")


def test_note_kept_both_legs_joined_with_a_space():
    text = ba.note([_entry("spy", date(2026, 11, 30), 2, True),
                    _entry("vix", date(2026, 12, 2), 1, True)])
    assert text == (
        "⚠ The S&P 500's last close is from Mon Nov 30 (2 trading sessions old) and reads "
        "risk-off; that reading counts today. "
        "⚠ VIX's last close is from Wed Dec 2 (1 trading session old) and reads risk-off; "
        "that reading counts today.")


def test_note_is_plain_text():
    text = ba.note([_entry("spy", date(2026, 11, 30), 2, False), _entry("vix", FRESH, 1, True)])
    assert "$" not in text and "**" not in text and "<" not in text


def test_note_without_the_icon():
    text = ba.note([_entry("vix", date(2026, 12, 2), 1, False)], icon=False)
    assert text.startswith("VIX's last close is from Wed Dec 2")
    assert "⚠" not in text


@pytest.mark.parametrize("bad", [None, [], (), "x", 3, [None], [{}], [{"leg": "gold", "last_bar": FRESH,
                                                                     "sessions_old": 1, "kept": False}]])
def test_note_is_none_for_an_empty_or_bad_list(bad):
    assert ba.note(bad) is None


def test_kept_short_names_only_the_kept_legs():
    assert ba.kept_short([_entry("vix", FRESH, 1, True)]) == "de-risk check read old VIX data"
    assert ba.kept_short([_entry("spy", FRESH, 1, True)]) == "de-risk check read old S&P 500 data"
    assert ba.kept_short([_entry("vix", FRESH, 1, True), _entry("spy", FRESH, 1, True)]) ==         "de-risk check read old S&P 500 and VIX data"
    # a dropped leg is not a kept leg
    assert ba.kept_short([_entry("spy", FRESH, 1, False), _entry("vix", FRESH, 1, True)]) ==         "de-risk check read old VIX data"
    assert ba.kept_short([_entry("spy", FRESH, 1, False)]) is None
    assert ba.kept_short([]) is None and ba.kept_short(None) is None and ba.kept_short("x") is None


def test_split_separates_dropped_from_kept_and_never_raises():
    d, k = _entry("vix", FRESH, 1, False), _entry("spy", FRESH, 1, True)
    assert ba.split([d, k]) == ([d], [k])
    assert ba.split(None) == ([], []) and ba.split("junk") == ([], []) and ba.split([None, {}]) == ([], [])


def test_module_reads_no_clock_and_has_no_number_literal_but_0_and_1():
    src = (ROOT / "stock_analyzer" / "benchmark_age.py").read_text(encoding="utf-8")
    for token in ("datetime.now", "date.today", "now_et", "today_et", "time.time", "utcnow"):
        assert token not in src, token
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) \
                and not isinstance(n.value, bool):
            assert n.value in (0, 1), f"unexpected number literal {n.value}"


def test_public_alias_is_the_same_function():
    assert protective_coverage.last_bar_session is protective_coverage._last_bar


# ═════════════════════ sell_check_notice ════════════════════════════════════════════
_VIX_DROPPED = [_entry("vix", date(2026, 12, 2), 1, False)]
_SPY_KEPT = [_entry("spy", date(2026, 11, 30), 2, True)]


_RO = {"text": "Risk-off de-risk check couldn't run: x.", "short": "de-risk check couldn't fully run"}


def test_a_dropped_leg_with_a_risk_off_item_adds_no_item_and_extends_its_text():
    its = sell_check_notice.items({"risk_off_unchecked": dict(_RO), "benchmark_stale": _VIX_DROPPED})
    assert len(its) == 1 and its[0]["kind"] == "risk_off"
    assert its[0]["short"] == _RO["short"]                 # the short is unchanged
    assert its[0]["text"] == _RO["text"] + " " + ba.note(_VIX_DROPPED, icon=False)
    assert its[0]["text"].endswith(ba.note(_VIX_DROPPED, icon=False))
    assert sell_check_notice.header_short(its) == _RO["short"]    # never "2 sell checks ..."


def test_a_dropped_leg_without_a_risk_off_item_adds_nothing():
    # a calm book: derisk_unchecked is None because the check could not have fired
    assert sell_check_notice.items({"risk_off_unchecked": None, "benchmark_stale": _VIX_DROPPED}) == []
    assert sell_check_notice.items({"benchmark_stale": _VIX_DROPPED}) == []
    assert sell_check_notice.items(
        {"benchmark_stale": _VIX_DROPPED, "risk_off_armed": True}) == []


def test_the_input_brief_is_not_mutated():
    brief = {"risk_off_unchecked": dict(_RO), "benchmark_stale": _VIX_DROPPED + _SPY_KEPT}
    sell_check_notice.items(brief)
    assert brief["risk_off_unchecked"]["text"] == _RO["text"]


def test_a_kept_leg_with_a_real_beta_unmeasured_disclosure_is_one_item_not_two():
    # a kept tripped VIX makes the regime risk_off; with the book beta unmeasured the real
    # derisk_unchecked returns beta_unmeasured. The note joins that item: no double count.
    ro = risk_off_check.derisk_unchecked(None, None, _vix("above"))
    assert ro is not None and ro["kind"] == "beta_unmeasured"
    stale = [_entry("vix", date(2026, 12, 2), 1, True)]
    its = sell_check_notice.items({"risk_off_unchecked": ro, "benchmark_stale": stale})
    assert len(its) == 1 and its[0]["kind"] == "risk_off"
    assert its[0]["short"] == ro["short"]
    assert its[0]["text"] == ro["text"] + " " + ba.note(stale, icon=False, trims_armed=False)
    assert its[0]["text"].endswith("and reads risk-off; that reading counts today.")
    # B-W1: the decision sentence is said once (the beta-unmeasured text owns it).
    assert its[0]["text"].lower().count("no de-risk trim is decided today") == 1
    assert sell_check_notice.header_short(its) == ro["short"]


def test_dropped_plus_kept_plus_a_risk_off_item_is_one_item():
    stale = _SPY_KEPT + _VIX_DROPPED
    its = sell_check_notice.items({"risk_off_unchecked": dict(_RO), "benchmark_stale": stale,
                                   "risk_off_armed": True})
    assert len(its) == 1 and its[0]["kind"] == "risk_off"
    assert its[0]["text"] == _RO["text"] + " " + ba.note(
        _VIX_DROPPED + _SPY_KEPT, icon=False, trims_armed=False)
    assert sell_check_notice.header_short(its) == _RO["short"]


def test_a_kept_leg_on_a_calm_book_says_nothing():
    # no trim exists, so no "today's de-risk trims are decided" line and no amber Signals head
    brief = {"risk_off_unchecked": None, "risk_off_armed": False, "benchmark_stale": _SPY_KEPT}
    assert sell_check_notice.items(brief) == []
    head = {"kind": "clear", "text": "ok", "note": None}
    assert sell_check_notice.signals_head(head, sell_check_notice.items(brief), "ok") == head


def test_a_brief_without_the_armed_key_reads_as_not_armed():
    assert sell_check_notice.items({"benchmark_stale": _SPY_KEPT}) == []
    assert sell_check_notice.items({"benchmark_stale": _SPY_KEPT, "risk_off_armed": None}) == []
    assert sell_check_notice.items({"benchmark_stale": _SPY_KEPT, "risk_off_armed": "yes"}) == []


def test_a_kept_leg_with_trims_and_no_risk_off_item_is_one_benchmark_item():
    its = sell_check_notice.items({"benchmark_stale": _SPY_KEPT, "risk_off_armed": True})
    assert its == [{"kind": "benchmark_stale", "short": "de-risk check read old S&P 500 data",
                    "text": ba.note(_SPY_KEPT, icon=False, trims_armed=True)}]


def test_items_without_the_key_or_with_an_empty_list_say_nothing_extra():
    assert sell_check_notice.items({}) == []
    assert sell_check_notice.items({"benchmark_stale": []}) == []
    assert sell_check_notice.items({"benchmark_stale": None}) == []
    assert sell_check_notice.items({"benchmark_stale": "junk"}) == []


def test_kept_plus_deterioration_is_two_items_in_order():
    its = sell_check_notice.items({"deterioration_basis": "depth_only", "benchmark_stale": _SPY_KEPT,
                                   "risk_off_armed": True})
    assert [i["kind"] for i in its] == ["deterioration_depth_only", "benchmark_stale"]
    # (1b, U6) one couldn't run, one read old data: the mixed wording
    assert sell_check_notice.header_short(its) == "1 sell check couldn't fully run, 1 read old data"


def test_items_order_is_depth_only_then_risk_off_with_the_note_inside_the_risk_off_text():
    its = sell_check_notice.items({
        "deterioration_basis": "depth_only",
        "risk_off_unchecked": dict(_RO),
        "benchmark_stale": _SPY_KEPT,
        "risk_off_armed": True,
    })
    assert [i["kind"] for i in its] == ["deterioration_depth_only", "risk_off"]
    assert its[1]["text"].endswith(ba.note(_SPY_KEPT, icon=False, trims_armed=False))
    assert sell_check_notice.header_short(its) == "2 sell checks couldn't fully run"


def test_header_and_lines_read_well_for_a_lone_kept_item():
    its = sell_check_notice.items({"benchmark_stale": _SPY_KEPT, "risk_off_armed": True})
    assert sell_check_notice.header_short(its) == "de-risk check read old S&P 500 data"
    assert sell_check_notice.heading(its) == "De-risk check read old S&P 500 data"
    warn = sell_check_notice.warning_lines(its)
    assert len(warn) == 1 and warn[0].startswith("⚠️ The S&P 500's last close")
    assert warn[0].count("⚠") == 1                      # no doubled warning icon
    cap = sell_check_notice.no_trade_caption(its)
    assert cap == ("No trade calls today, but this is not an all-clear: the de-risk check read "
                   "old S&P 500 data (see above).")
    summ = sell_check_notice.summary_lines(its, has_act=False)
    assert summ[0].startswith("⚠️ No trade calls today, but this is not an all-clear: The S&P 500's")
    assert summ[0].count("⚠") == 1
    head = sell_check_notice.signals_head({"kind": "clear", "text": "ok", "note": None}, its, "ok")
    assert head["kind"] == "unchecked"
    assert head["text"] == ("⚠️ No signal-driven actions, but this is not an all-clear: today's "
                            "Brief says the de-risk check read old S&P 500 data (see 🏠 Home).")
    assert sell_check_notice.texts(its) == [ba.note(_SPY_KEPT, icon=False, trims_armed=True)]
    lines = sell_check_notice.snapshot_lines(its)
    assert lines[1] == "- " + ba.note(_SPY_KEPT, icon=False, trims_armed=True)
    na = sell_check_notice.no_alerts_note(("success", "ok"), its, "unchecked")
    assert na["tone"] == "neutral"


# ═════════════════════ Brief: daily_briefing carries the key ════════════════════════
def _brief(**kw):
    from stock_analyzer import daily_briefing as dbr
    from tests.conftest import make_port_df
    args = dict(port_df=make_port_df([{"ticker": "AAA", "weight": 10.0, "sector": "Tech",
                                        "shares": 10, "price": 100.0, "score": 70.0}]),
                alert_list=[], risk_recs=[], news_items=[], macro_events=[], held_data={},
                scanner_results=None, portfolio_value=100_000.0, today=date(2026, 12, 3),
                market_context={"tone": "bull"})
    args.update(kw)
    return dbr.build_daily_briefing(**args)


def test_brief_carries_benchmark_stale_when_given():
    assert _brief(benchmark_stale=_VIX_DROPPED)["benchmark_stale"] == _VIX_DROPPED


def test_brief_benchmark_stale_is_none_by_default():
    assert _brief()["benchmark_stale"] is None


def test_brief_risk_off_armed_is_false_on_a_calm_book():
    assert _brief()["risk_off_armed"] is False


def test_brief_risk_off_armed_mirrors_whether_the_derisk_check_produced_trims(monkeypatch):
    from stock_analyzer import daily_briefing as dbr
    card = {"ticker": "AAA", "action": "TRIM - Risk-Off", "directive": "d", "why": "w",
            "trigger": "t", "weight": 10.0, "pnl_pct": 1.0, "trim_shares": 1}
    monkeypatch.setattr(dbr.exit_advisor, "assess_risk_off_derisk", lambda *a, **k: [dict(card)])
    assert _brief()["risk_off_armed"] is True
    monkeypatch.setattr(dbr.exit_advisor, "assess_risk_off_derisk", lambda *a, **k: [])
    assert _brief()["risk_off_armed"] is False


# ═════════════════════ headless engine ══════════════════════════════════════════════
def _fetch_vix_frame(last, close=18.0):
    idx = pd.bdate_range(end=last, periods=5)
    return pd.DataFrame({"Close": [close] * 5}, index=idx)


def test_vix_read_returns_value_and_et_date_of_the_last_close():
    with patch(_H + "fetch_vix", return_value=_fetch_vix_frame(STALE, 19.5)):
        assert hae._vix_read() == (19.5, STALE)


def test_vix_read_skips_a_trailing_nan_close_for_the_date_too():
    f = _fetch_vix_frame(FRESH, 19.5)
    f.iloc[-1, 0] = float("nan")
    with patch(_H + "fetch_vix", return_value=f):
        value, bar = hae._vix_read()
    assert value == 19.5 and bar == f.index[-2].date()


def test_vix_read_undated_frame_has_no_date():
    with patch(_H + "fetch_vix", return_value=pd.DataFrame({"Close": [17.0, 18.0]})):
        assert hae._vix_read() == (18.0, None)


@pytest.mark.parametrize("ret", [None, pd.DataFrame(), pd.DataFrame({"Open": [1.0]})])
def test_vix_read_none_none_on_unusable_frames(ret):
    with patch(_H + "fetch_vix", return_value=ret):
        assert hae._vix_read() == (None, None)


def test_vix_read_none_none_on_exception_and_vix_level_wrapper_agrees():
    with patch(_H + "fetch_vix", side_effect=RuntimeError("x")):
        assert hae._vix_read() == (None, None)
        assert hae._vix_level() is None
    with patch(_H + "fetch_vix", return_value=_fetch_vix_frame(FRESH, 21.0)):
        assert hae._vix_level() == 21.0


def _holdings_book():
    holdings = pd.DataFrame({"Ticker": ["AAA", "BBB"]})
    port = pd.DataFrame([{"Ticker": t, "Sector": "Healthcare", "Weight (%)": 50.0,
                          "Market Value": 5000.0, "Price": 100.0} for t in ("AAA", "BBB")])
    bundles = {t: {"df": _spy(FRESH, "clear"), "beta": 1.4} for t in ("AAA", "BBB")}
    return holdings, port, bundles


def _build_ctx(spy_frame, vix_value, vix_bar, today=TODAY):
    holdings, port, bundles = _holdings_book()
    with patch(_H + "db.has_db", return_value=True), \
         patch(_H + "db.load_holdings_or_none", return_value=holdings), \
         patch(_H + "db.load_trades_or_none", return_value=None), \
         patch(_H + "_held_stop_wiring.build_held_stops", return_value={}), \
         patch(_H + "_young_holding_stop.plain_notes", return_value=[]), \
         patch(_H + "db.load_held_stop_floors_or_none", return_value={}), \
         patch(_H + "db.load_held_stop_carry_or_none", return_value={}), \
         patch(_H + "db.load_manual_stops_or_none", return_value={}), \
         patch(_H + "fetch_risk_free_rate", return_value=0.045), \
         patch(_H + "fetch_spy", return_value=spy_frame), \
         patch(_H + "_vix_read", return_value=(vix_value, vix_bar)), \
         patch(_H + "load_bundle", side_effect=lambda t, *a, **k: dict(bundles[t])), \
         patch(_H + "_build_open_lots", return_value=[]), \
         patch("stock_analyzer.exit_advisor.material_add_window_days", return_value=None), \
         patch(_H + "build_portfolio_df", return_value=port):
        return hae._build_context(today)


def test_build_context_carries_effective_inputs_and_the_stale_list():
    ctx = _build_ctx(_spy(STALE, "clear"), _vix("below"), FRESH)
    assert ctx["spy_1y"] is None                      # stale + clear: dropped
    assert ctx["vix"] == _vix("below")
    assert [(s["leg"], s["kept"]) for s in ctx["benchmark_stale"]] == [("spy", False)]


def test_build_context_keeps_a_stale_tripped_leg():
    spy = _spy(STALE, "tripped")
    ctx = _build_ctx(spy, _vix("above"), STALE)
    assert ctx["spy_1y"] is not None and ctx["vix"] == _vix("above")
    assert [(s["leg"], s["kept"]) for s in ctx["benchmark_stale"]] == [("spy", True), ("vix", True)]


def test_build_context_fresh_inputs_report_no_stale_legs():
    ctx = _build_ctx(_spy(FRESH, "clear"), _vix("below"), FRESH)
    assert ctx["benchmark_stale"] == [] and ctx["vix"] == _vix("below")


def test_derisk_armed_and_assess_risk_off_derisk_receive_identical_inputs():
    ctx = _build_ctx(_spy(STALE, "clear"), _vix("below"), STALE)
    assert ctx["spy_1y"] is None and ctx["vix"] is None       # both dropped
    seen = {}
    real_assess = exit_advisor.assess_risk_off_derisk
    real_armed = hae.young_coverage.derisk_armed

    def _assess(*a, **k):
        seen["assess"] = (k.get("spy_trend_df"), k.get("vix_level"))
        return real_assess(*a, **k)

    def _armed_spy(fragility, spy, vix):
        seen["armed"] = (spy, vix)
        return real_armed(fragility, spy, vix)

    with patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", side_effect=_assess), \
         patch(_H + "young_coverage.derisk_armed", side_effect=_armed_spy), \
         patch(_H + "db.load_gate_holds_on_day_or_none", return_value={}), \
         patch(_H + "db.load_recommendations_or_none", return_value=pd.DataFrame()):
        payload = hae.compute_protective_alerts(TODAY, ctx=ctx)
    assert "assess" in seen and "armed" in seen
    assert seen["assess"][0] is seen["armed"][0] and seen["assess"][1] == seen["armed"][1]
    assert payload["benchmark_stale"] == ctx["benchmark_stale"]
    assert regime_read.log_text(payload["regime_read"]).endswith("trend=unread vix=unread")


def test_headless_source_wires_the_effective_inputs_once():
    src = (ROOT / "stock_analyzer" / "headless_alert_engine.py").read_text(encoding="utf-8")
    assert "benchmark_age.regime_inputs(" in src
    assert src.count("benchmark_age.regime_inputs(") == 1
    assert '"benchmark_stale"' in src


def test_cron_logs_the_benchmark_age_and_footers_the_note_without_a_fingerprint_item():
    src = (ROOT / "cron_runner.py").read_text(encoding="utf-8")
    assert "benchmark age: " in src
    assert "benchmark_age.note(" in src
    tree = shared_tree(ROOT / "cron_runner.py")
    # the note joins _footer_lines (the email footer), never _footer_items (the fingerprint)
    hits = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and getattr(n.func, "attr", None) in ("append", "extend")
            and getattr(getattr(n.func, "value", None), "id", None) in ("_footer_lines", "_footer_items")
            and "_bm_note" in ast.unparse(n)]
    assert hits and all(n.func.value.id == "_footer_lines" for n in hits)


def test_cron_brief_call_passes_the_stale_list_so_the_kwarg_stays_in_parity():
    tree = shared_tree(ROOT / "stock_analyzer" / "headless_alert_engine.py")
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and getattr(n.func, "id", getattr(n.func, "attr", None)) == "build_daily_briefing"]
    assert len(calls) == 1
    assert "benchmark_stale" in {k.arg for k in calls[0].keywords}


# ═════════════════════ app.py wiring (AST / source) ═════════════════════════════════
def _tree():
    return shared_tree(ROOT / "app.py")


def _calls(tree, callee):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and getattr(n.func, "id", getattr(n.func, "attr", None)) == callee]


def _fn(tree, name):
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def test_app_defines_the_dated_vix_read_and_the_one_helper():
    tree = _tree()
    # R7 C10: the raising reader (30 min, success only) plus a 5-minute (None, None) wrapper.
    ok = _fn(tree, "_cached_vix_read_ok")
    assert any("cache_data" in ast.unparse(d) for d in ok.decorator_list)
    assert "last_bar_session" in source_segment(_APP, ok)
    fn = _fn(tree, "_cached_vix_read")
    assert any("cache_data" in ast.unparse(d) for d in fn.decorator_list)
    seg = source_segment(_APP, fn)
    assert "_cached_vix_read_ok" in seg
    assert "return None, None" in seg or "return (None, None)" in seg
    helper = _fn(tree, "_regime_inputs")
    hseg = source_segment(_APP, helper)
    assert "_cached_vix_read()" in hseg and "benchmark_age.regime_inputs(" in hseg
    assert "_today_et()" in hseg


def test_no_raw_cached_vix_call_remains_in_app():
    # every regime-deciding site goes through _regime_inputs; a raw VIX read would skip the age check
    assert _calls(_tree(), "_cached_vix") == []


def test_no_regime_call_takes_a_raw_vix_or_the_raw_home_spy_frame():
    tree = _tree()
    for callee in ("read_regime", "_ro_regime", "_sm_ro_regime"):
        for call in _calls(tree, callee):
            text = ast.unparse(call)
            assert "_cached_vix" not in text, text
            assert "_synth_regime_spy" not in text, text


def test_both_brief_builds_pass_the_effective_inputs_and_the_stale_list():
    briefs = _calls(_tree(), "build_daily_briefing")
    assert len(briefs) == 2
    for call in briefs:
        kw = {k.arg: ast.unparse(k.value) for k in call.keywords}
        assert kw["spy_trend_df"] == "_regime_eff['spy']"
        assert kw["vix_level"] == "_regime_eff['vix']"
        assert kw["benchmark_stale"] == "_regime_eff['stale']"
        assert kw["spy_df"] == "_home_spy_6mo"      # the 6-month leg is disclose-only, untouched


def test_home_computes_the_effective_inputs_once_and_the_memo_signature_carries_them():
    assert _APP.count("    _regime_eff = _regime_inputs(") == 1
    assert "    _sm_regime_eff = _regime_inputs(" in _APP    # the Summary's own, a different name
    sig = _APP[_APP.index("    _synth_sig = ("):]
    sig = sig[:sig.index("\n    )\n")]
    assert "regime_read.read_regime(_regime_eff[\"spy\"], _regime_eff[\"vix\"])" in sig \
        or "regime_read.read_regime(_regime_eff['spy'], _regime_eff['vix'])" in sig
    assert "_regime_eff[\"stale\"]" in sig or "_regime_eff['stale']" in sig


def test_summary_and_risk_analysis_read_the_effective_inputs_and_render_the_note():
    assert _APP.count("benchmark_age.note(") >= 2
    for name in ("_sm_regime_read", "_ro_read"):
        # the variable is initialised to None before its try; some assignment reads the helper
        # result (the effective inputs), never a raw `_cached_spy` / `_cached_vix` pair
        texts = [ast.unparse(n) for n in ast.walk(_tree()) if isinstance(n, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]
        assert any("read_regime(" in t for t in texts), name
        assert all("_cached_" not in t for t in texts), name
    for name in ("_sm_spy", "_ro_spy"):
        texts = [ast.unparse(n) for n in ast.walk(_tree()) if isinstance(n, ast.Assign)
                 and any(name in ast.unparse(t) for t in n.targets)]
        assert any("_eff[" in t for t in texts), name


def test_forward_sim_gets_the_effective_vix_and_the_raw_spy_frame():
    sims = [c for c in _calls(_tree(), "simulate") if "vix_level" in {k.arg for k in c.keywords}]
    assert len(sims) == 1
    kw = {k.arg: ast.unparse(k.value) for k in sims[0].keywords}
    assert kw["spy_trend_df"] == "_cached_spy('1y')"
    assert "_regime_inputs(" in kw["vix_level"] and kw["vix_level"].endswith("['vix']")


def test_synth_schema_is_54():
    i = _APP.index("_SYNTH_SCHEMA_VER = ")
    line = _APP[i:_APP.index("\n", i)]
    assert line.startswith("_SYNTH_SCHEMA_VER = 91  # bumped: ")
    assert "; was 53: the Brief result carries risk_off_unranked" in line


# ═════════════════════ cron premarket: log, footer, failure line ════════════════════
import datetime as _dt  # noqa: E402

import cron_runner as cr  # noqa: E402

_NOW = _dt.datetime(2026, 12, 4, 8, 30)
_CALM_READ = {"state": "calm", "trend": "clear", "vix": "clear", "reasons": [],
              "unread": [], "trend_unread_why": None, "vix_value": 16.0}
_COVERAGE = {"state": "full", "expected_session": "2026-12-03", "held_count": 4,
             "fresh_count": 4, "unpriced": [], "cached": [], "behind": [], "not_dated": []}
_BREACH = {"kind": "stop_breach", "ticker": "AAPL", "why": "w"}
_RO_ALERT = {"kind": "risk_off_derisk", "ticker": "AAPL", "why": "w"}


def _payload(alerts=(), **extra):
    p = {"alerts": list(alerts), "built_at": "x", "errors": [],
         "held_stops_failed": None, "held_stop_notes": [], "manual_stops_unreadable": False,
         "coverage": dict(_COVERAGE), "deterioration_basis": "full",
         "deterioration_error": None, "risk_off_error": None, "regime_read": _CALM_READ}
    p.update(extra)
    return p


def _run_pm(monkeypatch, payload):
    monkeypatch.setattr(cr, "compute_protective_alerts", lambda **_k: payload)
    monkeypatch.setattr(cr.db, "load_exit_signals_or_none", lambda **_k: None)
    monkeypatch.setattr(cr.db, "load_alert_state", lambda *_a, **_k: {})
    saved, sent, renders, notified = [], [], [], []
    monkeypatch.setattr(cr.db, "save_alert_state", lambda *a, **_k: saved.append(a) or True)

    def _render(*a, **k):
        renders.append((a, k))
        return ("subj", "<p/>")
    monkeypatch.setattr(cr, "render_alert_email", _render)
    monkeypatch.setattr(cr, "_send_email", lambda *a, **_k: sent.append(a) or True)
    monkeypatch.setattr(cr, "_notify_failure", lambda lane, detail: notified.append((lane, detail)))
    rc = cr._run_premarket(_NOW, force=True)
    return rc, sent, renders, notified


def test_cron_logs_fresh_when_nothing_is_stale_and_logs_nothing_for_an_older_payload(monkeypatch, capsys):
    _run_pm(monkeypatch, _payload(benchmark_stale=[]))
    assert "benchmark age: fresh" in capsys.readouterr().out
    _run_pm(monkeypatch, _payload())
    assert "benchmark age" not in capsys.readouterr().out


def test_cron_log_lists_dropped_and_kept_and_skips_a_malformed_entry(monkeypatch, capsys):
    stale = [{"leg": "vix", "last_bar": date(2026, 12, 2), "sessions_old": 1, "kept": False},
             {"leg": "spy"},                                         # malformed: no crash
             "junk",
             {"leg": "spy", "last_bar": date(2026, 11, 30), "sessions_old": 2, "kept": True}]
    rc, *_ = _run_pm(monkeypatch, _payload(benchmark_stale=stale))
    out = capsys.readouterr().out
    assert rc == 0
    assert ("benchmark age: vix last bar 2026-12-02 (1 sessions old, dropped); "
            "spy last bar 2026-11-30 (2 sessions old, kept)") in out


def test_footer_note_rides_with_a_risk_off_trim_alert(monkeypatch):
    rc, sent, renders, notified = _run_pm(
        monkeypatch, _payload(alerts=[_RO_ALERT], benchmark_stale=_SPY_KEPT))
    assert rc == 0 and len(sent) == 1
    assert ba.note(_SPY_KEPT) in renders[0][1]["footer_lines"]
    assert renders[0][1]["footer_tickers"] is None             # never a fingerprint item


def test_footer_note_is_left_out_when_no_de_risk_item_exists(monkeypatch):
    # a stop breach sends an email, but no de-risk trim and no disclosure: the note stays out
    rc, sent, renders, notified = _run_pm(
        monkeypatch, _payload(alerts=[_BREACH], benchmark_stale=_VIX_DROPPED))
    assert len(sent) == 1
    assert ba.note(_VIX_DROPPED) not in renders[0][1]["footer_lines"]


def test_footer_note_rides_with_a_risk_off_unchecked_disclosure(monkeypatch):
    ro = {"text": "Risk-off de-risk check couldn't run: x.", "short": "de-risk check couldn't run"}
    rc, sent, renders, notified = _run_pm(
        monkeypatch, _payload(alerts=[_BREACH], risk_off_unchecked=ro, benchmark_stale=_VIX_DROPPED))
    foot = renders[0][1]["footer_lines"]
    assert ro["text"] in foot and ba.note(_VIX_DROPPED) in foot


def test_the_red_lane_failure_line_names_a_dropped_leg(monkeypatch):
    ro = {"text": "Risk-off de-risk check couldn't run: VIX couldn't be read.",
          "short": "de-risk check couldn't run"}
    rc, sent, renders, notified = _run_pm(
        monkeypatch, _payload(alerts=[_BREACH], risk_off_unchecked=ro, benchmark_stale=_VIX_DROPPED))
    assert rc != 0 and notified
    detail = str(notified[0][1])
    assert "risk_off_unchecked -- " + ro["text"] + " " + ba.note(_VIX_DROPPED, icon=False) in detail


def test_the_failure_line_is_unchanged_without_a_dropped_leg(monkeypatch):
    ro = {"text": "Risk-off de-risk check couldn't run: x.", "short": "de-risk check couldn't run"}
    rc, sent, renders, notified = _run_pm(
        monkeypatch, _payload(alerts=[_BREACH], risk_off_unchecked=ro, benchmark_stale=_SPY_KEPT))
    detail = str(notified[0][1])
    assert "risk_off_unchecked -- " + ro["text"] in detail
    assert "last close is from" not in detail

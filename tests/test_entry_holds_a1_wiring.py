"""Entry holds, batch A1, PASS 2: the wiring (docs/plans/entry-holds-batch-a.md A1-1 app half,
A1-5 render, A1-6 app half, A1-7).

app.py is never imported: the app wiring is pinned by AST / source (both ends of each
wiring). The cron producers and consumers are run for real with their I/O mocked.
No network, no DB.
"""
from __future__ import annotations

import ast
import json
import pathlib
from contextlib import ExitStack
from datetime import date, datetime
from unittest import mock
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import hold_reasons, redeploy_buy_check, trend_hold as th
from stock_analyzer import entry_posture
from tests._ast_cache import shared_tree, source_segment
from tests.test_trend_hold_a1 import (
    CLEAR_S, HOLD_F, HOLD_S, UNKNOWN_S, _result, _state,
)
from tests.test_entry_hold_c4b import _run_intraday, _run_scan

pytestmark = pytest.mark.fast


@pytest.fixture(autouse=True)
def _no_group_read(monkeypatch):
    # C3: this module's fake ctx has no held prices (or no held_tickers), so the real group read
    # would be unread and hold every buy; the group read is tested in test_group_cap_c3.py.
    monkeypatch.setattr(hae.group_cap_surfaces, "read_for_ctx",
                        lambda ctx, today: {"state": "not_applicable"})

ET = ZoneInfo("America/New_York")
ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")


def _fn(tree, name):
    return next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == name)


def _calls(tree, callee):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and getattr(n.func, "id", getattr(n.func, "attr", None)) == callee]


def _kw(call):
    return {k.arg: k.value for k in call.keywords}


# ═════════════════════ hold_reasons: no "until the market opens" on a trend hold ═════
def test_adds_paused_label_names_the_trend_hold():
    hold = th.grow_hold(HOLD_S)
    assert hold_reasons.adds_paused_label("flat", 3, hold) == "Adds held — market trend (3)"
    unread = th.grow_hold(UNKNOWN_S)
    assert hold_reasons.adds_paused_label("flat", 2, unread) == \
        "Adds held — market trend couldn't be read (2)"
    for h in (hold, unread):
        assert "market opens" not in hold_reasons.adds_paused_label("flat", 1, h)


def test_adds_paused_label_other_holds_are_unchanged():
    pre = {"check": "tone_not_today", "clears_when": "after the 9:30 AM ET open"}
    assert hold_reasons.adds_paused_label("flat", 2, pre) == "Adds held until the market opens (2)"


def test_the_other_hold_wordings_say_the_trend_reason_not_the_open():
    hold = th.grow_hold(HOLD_F)
    note = hold_reasons.leads_note("flat", hold)
    assert "S&P 500 trend is Falling" in note and "open" not in note.lower()
    assert "Resumes on the first day after an S&P 500 close" in note
    adds = hold_reasons.adds_paused_note(["AAA"], hold)
    assert "S&P 500 trend is Falling" in adds and "open" not in adds.lower()


def test_header_and_count_and_sizing_wording_cover_a_trend_hold():
    from stock_analyzer import tone_freshness as tf
    grow = {"entry_hold": th.grow_hold(HOLD_S), "new_picks": [], "add_positions": []}
    assert tf.grow_count_text(grow) == "Grow Today held"
    view = tf.grow_header_view(grow, "bull")
    assert view["held"] is True and "S&P 500 trend is Weakening" in view["subtitle"]
    assert "open" not in view["subtitle"].lower()


# ═════════════════════ redeploy buy check ═════════════════════════════════════════
from tests.test_redeploy_buy_check import (  # noqa: E402
    SEC as _SEC, T as _T, TODAY as _RB_TODAY, _OPEN, _decide as _rb_decide, _headline,
)


def _decide(**kw):
    return _rb_decide(**kw)


def test_redeploy_decide_trend_param_defaults_to_not_wired():
    import inspect
    assert inspect.signature(redeploy_buy_check.decide).parameters["trend_state"].default is None
    r = _decide()
    assert not [h for h in r["holds"] if h["check"].startswith("trend")]


def test_redeploy_trend_hold_leg():
    r = _decide(trend_state=HOLD_S)
    legs = {h["check"]: h for h in r["holds"]}
    assert "trend" in legs and r["state"] == "held" and r["binding"]["check"] == "trend"
    s = legs["trend"]["sentence"]
    assert "Weakening" in s and "$" not in s and "**" not in s
    assert legs["trend"]["clears_when"].startswith("on the first day after an S&P 500 close")


def test_redeploy_unknown_trend_is_an_abstention_that_a_policy_hold_outranks():
    r = _decide(trend_state=UNKNOWN_S)
    assert r["binding"]["check"] == "trend_unread"
    assert "couldn't be read" in r["binding"]["sentence"]
    both = _decide(trend_state=UNKNOWN_S, macro_map={"sectors": {_SEC},
                                                     "reasons": {_SEC: "CPI — 3d away"}})
    assert both["binding"]["check"] == "macro"


def test_redeploy_clear_and_unwired_pass():
    assert _decide(trend_state=CLEAR_S)["state"] == "pass"
    assert _decide()["state"] == "pass"


def test_redeploy_checks_list_ends_with_check_trend():
    src = (ROOT / "stock_analyzer" / "redeploy_buy_check.py").read_text(encoding="utf-8")
    assert "entry_eligibility.check_trend" in src and "trend_state=trend_state" in src


def test_redeploy_grow_day_hold_returns_a_trend_hold_when_the_brief_is_today():
    grow = {"entry_hold": th.grow_hold(HOLD_S)}
    kw = dict(brief_date="2026-11-24", today="2026-11-24", brief_epoch=3, epoch=3)
    assert redeploy_buy_check.grow_day_hold(grow, **kw)["check"] == "trend"
    assert redeploy_buy_check.grow_day_hold(grow, **{**kw, "epoch": 4}) is None
    note = ee.journal_hold_note("AAA", None, "2026-11-24",
                                grow_entry_hold=redeploy_buy_check.grow_day_hold(grow, **kw))
    assert "holding new buys today" in note and "S&P 500 trend is Weakening" in note


def test_redeploy_headline_defers_to_a_trend_hold_without_promising_the_open():
    call = entry_posture.redeploy_call(_headline(), _OPEN, grow_hold=th.grow_hold(HOLD_S))
    assert call["entry_called"] is False and call["icon"] == "⏸"
    assert "Grow Today holds new entries: S&P 500 trend is Weakening" in call["text"]
    assert "They return on the first day after an S&P 500 close that reads Steady or Rising."         in call["text"]
    assert "market opens" not in call["text"] and "after the 9:30" not in call["text"]


# ═════════════════════ cron_runner ═══════════════════════════════════════════════
def test_cron_entry_hold_text_trend_branches():
    assert cr._entry_hold_text("trend") == (
        "S&P 500 trend is Weakening or Falling — new picks held (G-37g)")
    assert cr._entry_hold_text("trend_unread") == (
        "S&P 500 trend couldn't be read — new picks held (G-34)")
    # the existing fallbacks are untouched
    assert "isn't today's session" in cr._entry_hold_text("tone_not_today")
    assert "market move couldn't be read" in cr._entry_hold_text("tone_unread")


def test_cron_entry_trend_line():
    line = cr._entry_trend_line({"diag": {"trend_hold": HOLD_F}})
    assert line == "entry trend: state=hold label=falling as_of=2026-11-23"
    assert cr._entry_trend_line({"diag": {"trend_hold": UNKNOWN_S}}) == \
        "entry trend: state=unknown label=n/a as_of=2026-11-23"
    assert cr._entry_trend_line({"diag": {"trend_hold": CLEAR_S}}) == \
        "entry trend: state=clear label=steady as_of=2026-11-23"
    for bad in (None, {}, {"diag": {}}, {"diag": {"trend_hold": None}}, "junk",
                {"diag": {"trend_hold": "junk"}}):
        assert cr._entry_trend_line(bad) is None


def test_cron_scan_trend_hold_logs_but_does_not_redden_the_lane_and_sends_no_email(
        monkeypatch, capsys):
    diag = {"tone": "bull", "sp500_pct": 0.8, "bar": None, "entry_hold": "trend",
            "trend_hold": HOLD_S}
    rc, emails, notified = _run_scan(monkeypatch, diag)
    out = capsys.readouterr().out
    assert "S&P 500 trend is Weakening or Falling — new picks held (G-37g)" in out
    assert "entry trend: state=hold label=weakening as_of=2026-11-23" in out
    assert rc == 0 and notified == []
    assert "morning-action" not in emails and "watchlist-entries" not in emails


def test_cron_scan_unknown_trend_lane_goes_red_with_the_failure_line(monkeypatch, capsys):
    diag = {"tone": "bull", "sp500_pct": 0.8, "bar": None, "entry_hold": "trend_unread",
            "trend_hold": UNKNOWN_S}
    rc, emails, notified = _run_scan(monkeypatch, diag)
    out = capsys.readouterr().out
    assert "S&P 500 trend couldn't be read — new picks held (G-34)" in out
    assert "TREND UNREAD" in out
    assert rc == 1 and notified and notified[0][0] == "scan"
    assert any(f.startswith("trend_unread:") for f in notified[0][1])
    assert "morning-action" not in emails


def test_pin_cron_lanes_call_trend_failure_line_beside_the_macro_one():
    src = (ROOT / "cron_runner.py").read_text(encoding="utf-8")
    assert "trend_hold.failure_line(payload, _wle_run)" in src          # scan: Grow + Watchlist run
    assert "trend_hold.failure_line(payload)" in src                    # intraday
    assert src.index("macro_read.failure_line(payload.get(\"entry_context\"), _wle_run)") <         src.index("trend_hold.failure_line(payload, _wle_run)")
    assert "failures.append(_trend_fail)" in src and "_id_failures.append(_id_trend_fail)" in src


def test_cron_intraday_trend_hold_logs_line_without_failing(monkeypatch, capsys):
    rc, emails, notified = _run_intraday(
        monkeypatch, {"entry_hold": "trend", "trend_hold": HOLD_S})
    out = capsys.readouterr().out
    assert "intraday: S&P 500 trend is Weakening or Falling — new picks held (G-37g)" in out
    assert "entry trend: state=hold label=weakening as_of=2026-11-23" in out
    assert rc == 0 and notified == [] and emails == {}


def test_cron_intraday_unknown_trend_reddens_the_lane(monkeypatch, capsys):
    rc, emails, notified = _run_intraday(
        monkeypatch, {"entry_hold": "trend_unread", "trend_hold": UNKNOWN_S})
    out = capsys.readouterr().out
    assert "TREND UNREAD" in out
    assert rc == 1 and emails == {}
    assert notified[0][0] == "intraday"
    assert any(f.startswith("trend_unread:") for f in notified[0][1])


def test_cron_intraday_a_clear_trend_logs_the_line_and_nothing_else(monkeypatch, capsys):
    rc, _, notified = _run_intraday(
        monkeypatch, {"entry_hold": None, "trend_hold": CLEAR_S})
    assert "entry trend: state=clear label=steady as_of=2026-11-23" in capsys.readouterr().out
    assert rc == 0 and notified == []


def test_cron_watchlist_checks_held_line_names_trend_unread():
    line = cr._watchlist_checks_held_line({"checks_held": {"trend_unread": ["AAA", "BBB"]}})
    assert line == "watchlist: 2 held, a check couldn't run (trend_unread: AAA, BBB)"


# ═════════════════════ headless_alert_engine ═══════════════════════════════════════
def _clear_result(as_of):
    return _result(as_of, "steady")


def _morning(trend_fn, brief=None, extra_ctx=None):
    ctx = {
        "ok": True, "errors": [],
        "port_df": pd.DataFrame({"Ticker": ["AAPL"], "Market Value": [1000.0]}),
        "held_data": {"AAPL": {}}, "fragility": None, "spy_6mo": None,
        "spy_1y": None, "vix": None, "holdings_df": pd.DataFrame({"Ticker": ["AAPL"]}),
        # WatchlistHeldSetIgnoresBroker: the held set reads today's journal buys; a real ctx always
        # carries the (strict, readable) frame
        "trades_df": pd.DataFrame(), "trades_read": True,
    }
    ctx.update(extra_ctx or {})
    scanner = pd.DataFrame([{"Ticker": "NVDA", "Score": 90.0, "Price": 100.0, "Signal": "Buy",
                             "Sector": "Technology", "RSI": 60.0, "1M Momentum": 5.0,
                             "Trend": "Up"}])
    P = mock.patch
    with ExitStack() as st:
        st.enter_context(P("stock_analyzer.headless_alert_engine._build_context", return_value=ctx))
        st.enter_context(P("stock_analyzer.headless_alert_engine._read_market_context",
                           return_value={"tone": "bull", "sp500_pct": 0.8, "nasdaq_pct": 1.0,
                                         "leading_sectors": [], "tone_available": True,
                                         "tone_read_at": datetime(2026, 10, 16, 10, 0, tzinfo=ET)}))
        st.enter_context(P("stock_analyzer.headless_alert_engine.load_bundle", return_value={}))
        st.enter_context(P("stock_analyzer.data.curate_news_items", return_value=[]))
        st.enter_context(P("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]))
        # the engine reads the trend through `fetch_read` (IndexReadMissingSession C4: it carries
        # the cause); a trend_fn that raises propagates into `_read_trend_state`'s own try
        fetch = st.enter_context(P(
            "stock_analyzer.market_trend_fetch.fetch_read",
            side_effect=lambda as_of: {"result": trend_fn(as_of), "cause": None}))
        if brief is not None:
            st.enter_context(P("stock_analyzer.headless_alert_engine.build_daily_briefing", brief))
        out = hae.compute_morning_picks(date(2026, 10, 16), scanner_results=scanner)
    return out, fetch


def _hold_fetch(as_of):
    return _result(as_of, "falling")


def test_morning_picks_fetches_the_trend_once_and_feeds_all_three_places():
    brief = mock.MagicMock(return_value={"grow_today": {"tone": "bull", "new_picks": []}})
    out, fetch = _morning(_hold_fetch, brief=brief)
    assert fetch.call_count == 1
    ts = brief.call_args.kwargs["trend_state"]
    assert ts["state"] == "hold" and ts["spx_label"] == "falling"
    assert out["entry_context"]["trend_state"] is ts
    assert out["diag"]["trend_hold"] is ts
    assert "corr_gate_wired" not in brief.call_args.kwargs      # the cron never arms it
    assert json.loads(json.dumps(out["diag"]["trend_hold"]))["state"] == "hold"


def test_morning_picks_a_trend_hold_empties_the_pick_list_end_to_end():
    out, _ = _morning(_hold_fetch)
    assert out["picks"] == []
    assert out["diag"]["entry_hold"] == "trend" and out["diag"]["bar"] is None
    assert out["grow"]["entry_hold"]["check"] == "trend"
    assert th.failure_line(out) is None                          # a hold is not a failure


def test_morning_picks_unreadable_trend_is_unknown_and_holds_the_day():
    out, _ = _morning(lambda as_of: None)
    assert out["diag"]["trend_hold"]["state"] == "unknown"
    assert out["diag"]["entry_hold"] == "trend_unread" and out["picks"] == []
    assert th.failure_line(out).startswith("trend_unread:")


def test_morning_picks_a_raising_fetch_is_unknown_not_a_crash():
    def boom(as_of):
        raise RuntimeError("yahoo down")
    out, _ = _morning(boom)
    assert out["diag"]["trend_hold"]["state"] == "unknown"
    assert out["diag"]["entry_hold"] == "trend_unread"


def test_morning_picks_a_clear_trend_does_not_hold():
    out, _ = _morning(_clear_result)
    assert out["diag"]["entry_hold"] is None
    assert out["diag"]["trend_hold"]["state"] == "clear"


def test_morning_picks_failed_brief_still_carries_the_trend_in_the_entry_context():
    brief = mock.MagicMock(side_effect=RuntimeError("boom"))
    out, _ = _morning(_hold_fetch, brief=brief)
    assert out["entry_context"]["trend_state"]["state"] == "hold"


def test_live_entry_context_carries_a_trend_state(monkeypatch):
    monkeypatch.setattr("stock_analyzer.market_trend_fetch.fetch_read",
                        lambda as_of: {"result": _result(as_of, "weakening"), "cause": None})
    with mock.patch.object(hae, "_read_market_context", return_value={"tone_available": False}), \
            mock.patch("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]):
        ec = hae._live_entry_context(date(2026, 10, 16), None)
    assert ec["trend_state"]["state"] == "hold"


# ── the Watchlist lane ───────────────────────────────────────────────────────────────
from tests.test_sold_today_leak_b1 import _wle   # noqa: E402
from tests.test_watchlist_entry_cron import FLAT_CTX, SEMIS   # noqa: E402


def test_watchlist_lane_trend_hold_holds_the_name_and_carries_the_state():
    r, save, spy = _wle(entry_context={**FLAT_CTX, "trend_state": HOLD_S})
    card = spy[0][3]
    assert card["action"] == "ENTRY_HELD" and card["hold_kind"] == "trend"
    assert card["suppression_kind"] == "entry_trend"
    assert r["entries"] == [] and not save.called            # no Ready-to-Enter email, no capture
    assert r["entry_run"]["trend_state"] is HOLD_S
    assert [x["gate_id"] for x in r["gate_ledger_rows"]] == ["G-37"]
    lines = ee.email_footer_lines(r["entry_run"])
    assert any("Market trend" in ln and "no name is listed" in ln for ln in lines)


def test_watchlist_lane_unknown_trend_is_an_abstention_reported_in_checks_held():
    r, save, spy = _wle(entry_context={**FLAT_CTX, "trend_state": UNKNOWN_S})
    assert spy[0][3]["hold_kind"] == "trend_unread"
    assert r["checks_held"]["trend_unread"] == [SEMIS]
    assert r["gate_ledger_rows"] == [] and not save.called
    assert th.failure_line({}, r["entry_run"]).startswith("trend_unread:")


def test_watchlist_lane_without_a_trend_state_is_not_wired_and_calls_the_name():
    r, save, spy = _wle(entry_context=FLAT_CTX)
    assert spy[0][3]["action"] == "ENTER_NOW" and save.called
    assert r["entry_run"]["trend_state"] is None
    assert r["checks_held"]["trend_unread"] == []


def test_watchlist_lane_clear_trend_still_calls_the_name():
    r, _save, spy = _wle(entry_context={**FLAT_CTX, "trend_state": CLEAR_S})
    assert spy[0][3]["action"] == "ENTER_NOW"


# ═════════════════════ AST wiring pins: producers ═══════════════════════════════════
def test_pin_every_production_build_daily_briefing_caller_passes_trend_state():
    sites = []
    for path in ("stock_analyzer/headless_alert_engine.py", "app.py", "cron_runner.py"):
        tree = shared_tree(ROOT / path)
        for c in _calls(tree, "build_daily_briefing"):
            sites.append((path, _kw(c)))
    assert [p for p, _ in sites].count("app.py") == 2
    assert [p for p, _ in sites].count("stock_analyzer/headless_alert_engine.py") == 1
    for path, kw in sites:
        assert "trend_state" in kw, path


def test_pin_app_passes_corr_gate_wired_true_at_both_brief_calls_and_the_cron_never():
    app_calls = _calls(shared_tree(ROOT / "app.py"), "build_daily_briefing")
    assert len(app_calls) == 2
    for c in app_calls:
        v = _kw(c)["corr_gate_wired"]
        assert isinstance(v, ast.Constant) and v.value is True
    for path in ("stock_analyzer/headless_alert_engine.py", "cron_runner.py"):
        text = (ROOT / path).read_text(encoding="utf-8")
        assert "corr_gate_wired" not in text, path


def test_pin_app_brief_trend_state_is_state_from_the_cached_read():
    seg = _APP[_APP.index("def _trend_state_now"):]
    seg = seg[:seg.index("\n\n\n")]
    assert "trend_hold.state_from(" in seg and "_cached_market_trend(" in seg
    # one clock read feeds both the as-of and state_from (Opus review A1: two reads
    # could straddle midnight and give one spurious unknown)
    assert "_now = _now_et()" in seg and seg.count("_now_et()") == 1
    # IndexReadMissingSession C4: the cached read is held in `_res` so the cause is looked up
    # only for an unread trend; the as-of string and the clock are still the ONE `_now`
    assert "as_of_session(_now).isoformat()" in seg
    assert "_res = _cached_market_trend(_as_of_iso)" in seg
    assert "trend_hold.state_from(_res, _now, cause=" in seg
    for c in _calls(shared_tree(ROOT / "app.py"), "build_daily_briefing"):
        v = _kw(c)["trend_state"]
        assert isinstance(v, ast.Name) and v.id == "_brief_trend_state"
    assert "_brief_trend_state = _trend_state_now()" in _APP


def test_pin_every_production_watchlist_run_ctx_caller_passes_trend_state():
    n = 0
    for path in ("stock_analyzer/headless_alert_engine.py", "app.py"):
        for c in _calls(shared_tree(ROOT / path), "watchlist_run_ctx"):
            n += 1
            assert "trend_state" in _kw(c), path
    assert n == 4                       # analysis, watchlist, headless, Home's Watchlist lane (C3b-4)


def test_pin_every_production_entry_check_caller_without_an_explicit_list_passes_trend_state():
    for path in ("stock_analyzer/watchlist_advisor.py", "stock_analyzer/redeploy_buy_check.py",
                 "stock_analyzer/daily_briefing.py", "app.py", "cron_runner.py",
                 "stock_analyzer/headless_alert_engine.py",
                 "stock_analyzer/entry_eligibility.py"):   # analysis_entry_decision (Opus review A1)
        for c in _calls(shared_tree(ROOT / path), "entry_check"):
            kw = _kw(c)
            dump = ast.dump(kw["checks"]) if "checks" in kw else ""
            if "checks" not in kw or "check_trend" in dump:
                assert "trend_state" in kw, path


def test_pin_trend_fetch_is_one_call_site_per_run_in_the_engine():
    tree = shared_tree(ROOT / "stock_analyzer" / "headless_alert_engine.py")
    fetches = [c for c in ast.walk(tree) if isinstance(c, ast.Call)
               and getattr(c.func, "attr", None) == "fetch_read"]
    assert len(fetches) == 1            # one helper, called from the three entry points
    assert 'market_trend_fetch.fetch_read(' in (
        ROOT / "stock_analyzer" / "headless_alert_engine.py").read_text(encoding="utf-8")
    morning = _fn(tree, "compute_morning_picks")
    assert _calls(morning, "_read_trend_state")
    assert _calls(_fn(tree, "_live_entry_context"), "_read_trend_state")
    keys = [k.value for d in ast.walk(morning) if isinstance(d, ast.Dict)
            for k in d.keys if isinstance(k, ast.Constant)]
    assert keys.count("trend_state") >= 2 and "trend_hold" in keys


# ═════════════════════ AST wiring pins: app.py ═══════════════════════════════════════
def test_pin_trend_result_ok_is_a_thin_cache_wrapper_over_the_shared_fetch():
    tree = shared_tree(ROOT / "app.py")
    fn = _fn(tree, "_trend_result_ok")
    src = source_segment(_APP, fn)
    assert "market_trend_fetch.fetch(" in src
    assert "yf.download" not in src and "import yfinance" not in src
    assert any("cache_data" in ast.dump(d) for d in fn.decorator_list)
    assert "date.fromisoformat(as_of_iso)" in src
    cached = source_segment(_APP, _fn(tree, "_cached_market_trend"))
    assert "_trend_result_ok(as_of_iso)" in cached and "return None" in cached
    assert "market_trend_fetch.fetch(" not in cached


def test_pin_synth_signature_carries_the_trend_and_the_schema_is_50():
    i = _APP.index("_SYNTH_SCHEMA_VER = ")
    line = _APP[i:_APP.index("\n", i)]
    assert line.startswith("_SYNTH_SCHEMA_VER = 91  # bumped: ")   # 85 -> 86 by WithheldCompositeSellUnchecked (S1); 84 -> 85 by MacroTrimRepeatsAfterLog (S3); 83 -> 84 by BreachBuildMarginSplit (S2a); 58 -> 59 by StopBreachNextOpenInSession (57 -> 58 by R4 C8 (56 -> 57 by R4 C7 (55 -> 56 by R4 C3 (54 -> 55 by (1b) SellInputsNotice C3 (53 -> 54 by sell-check 3C C8 (52 -> 53 by sell-check 3C C5 (51 -> 52 by sell-check 3C C4b (50 -> 51 by sell-check 3C C2b, 49 -> 50 by round (b) C3, 48 -> 49 was C1))
    assert "trend" in line and "; was 47: a deterioration EXIT outranks" in line
    assert "; was 48: Grow Today may be held by the S&P 500 trend" in line
    sig = _APP[_APP.index("    _synth_sig = ("):]
    sig = sig[:sig.index("\n    )\n")]
    assert "trend_hold.signature(_brief_trend_state)" in sig
    # the state is read BEFORE the signature that folds it
    assert _APP.index("_brief_trend_state = _trend_state_now()") < _APP.index("    _synth_sig = (")


def test_pin_redeploy_buy_check_wrapper_passes_the_state():
    fn = _fn(shared_tree(ROOT / "app.py"), "_redeploy_buy_check")
    decide = [c for c in _calls(fn, "decide")]
    assert len(decide) == 1 and "trend_state" in _kw(decide[0])
    assert "_trend_state_now()" in source_segment(_APP, fn)


def test_pin_analysis_passes_the_state_to_the_run_context_banner_and_tiles():
    tree = shared_tree(ROOT / "app.py")
    for callee in ("analysis_hold_banner", "analysis_gate_tiles"):
        calls = _calls(tree, callee)
        assert calls, callee
        for c in calls:
            assert "trend_state" in _kw(c), callee
    assert "_an_trend_state = _trend_state_now()" in _APP
    # the held-Buy add (Q3) needs the state even when no not-held Buy needs the check
    assert _APP.index("_an_trend_state = _trend_state_now()") < _APP.index(
        "_an_run_ctx = {\"tone_state\": _an_tone_state, \"macro_map\": None")


def test_pin_watchlist_page_passes_the_state_to_the_run_context_banner_and_ledger():
    tree = shared_tree(ROOT / "app.py")
    banner = _calls(tree, "watchlist_banner")
    assert len(banner) == 1 and "trend_state" in _kw(banner[0])
    ledger = _calls(tree, "build_watchlist_suppression_rows")
    assert ledger and all("now_et" in _kw(c) for c in ledger)
    # C4c-0: the page's trend read moved into `_watchlist_card_inputs`; the page binds it from there
    assert "_trend_state = _trend_state_now()" in _APP
    assert '_wl_trend_state = _wl_in["trend_state"]' in _APP
    assert '_wl_banner["trend"]' in _APP


def test_pin_grow_today_render_lists_trend_held_names_without_a_size_or_trade_button():
    tree = shared_tree(ROOT / "app.py")
    helper = source_segment(_APP, _fn(tree, "_render_grow_trend_held"))
    assert "trend_held_picks" in helper and "trend_held_adds" in helper
    # round (b) C3: the greyed cards replaced the bordered box; the one trend box is the
    # `st.info` of the hold banner, so the helper no longer prints `trend_hold.banner`
    assert "trend_hold.banner(" not in helper
    assert "entry_day_view.held_card_view(" in helper
    assert "sizing" not in helper and "Record" not in helper and "shares" not in helper
    assert "_safe_text(" in helper or "_safe_html" in helper or "replace(\"$\"" in helper
    render = source_segment(_APP, _fn(tree, "_render_grow_today"))
    i_hold = render.index('grow.get("entry_hold")')
    i_bear = render.index("if bear_msg:")
    block = render[i_hold:i_bear]
    assert "_render_grow_trend_held(grow)" in block
    assert block.index("st.info(") < block.index("_render_grow_trend_held(grow)")
    assert block.index("_render_grow_trend_held(grow)") < block.index("_render_grow_pacing_disclosures")


def test_pin_corr_rewording_goes_through_the_pure_helpers_and_the_old_literals_are_gone():
    assert 'corr_add_unread.unchecked_caption("cluster", tone)' in _APP
    assert 'corr_add_unread.unchecked_caption("pair", tone)' in _APP
    assert "corr_add_unread.structural_unverified_text(_cluster_add_blocks)" in _APP
    assert "(couldn't check for new correlation pauses this run)" not in _APP
    assert "(couldn't check for correlated-pair add pauses this run)" not in _APP
    assert "Couldn't verify which, if any, add-to-winner suggestions" not in _APP


def test_pin_app_adds_no_new_session_state_cache_for_the_trend():
    for key in ("_trend_state_cache", "_brief_trend_cache", "_trend_hold_cache"):
        assert key not in _APP
    seg = _APP[_APP.index("def _trend_state_now"):]
    seg = seg[:seg.index("\n\n\n")]
    assert "session_state" not in seg


def test_pin_app_never_compares_against_a_constant_for_the_trend():
    seg = _APP[_APP.index("def _trend_state_now"):]
    seg = seg[:seg.index("\n\n\n")]
    assert "ENTRY_REGIME" not in seg and "==" not in seg and "<" not in seg


def test_a_not_today_hold_that_the_trend_also_holds_does_not_say_until_the_open():
    from stock_analyzer.daily_briefing import _grow_today  # noqa: F401  (import sanity)
    from tests.test_entry_hold_c4b import _PREOPEN_READ, _read, _scn
    from tests.test_trend_hold_a1 import _run
    g = _run(_scn(), _read(_PREOPEN_READ))
    merged = th.apply_to_grow(g, HOLD_S)["entry_hold"]
    assert merged["check"] == "tone_not_today" and merged["also_check"] == "trend"
    assert hold_reasons.adds_paused_label("flat", 2, merged) == "Adds held — market trend (2)"
    unk = th.apply_to_grow(g, UNKNOWN_S)["entry_hold"]
    assert hold_reasons.adds_paused_label("flat", 2, unk) == \
        "Adds held — market trend couldn't be read (2)"
    # without the trend the same hold still says it
    assert hold_reasons.adds_paused_label("flat", 2, g["entry_hold"]) == \
        "Adds held until the market opens (2)"


# ═════════════════════ price on a trend-held add (the G-06g source) ═════════════════════
def test_trend_held_adds_carry_the_held_rows_price_like_the_g06g_adds():
    from stock_analyzer import gate_ledger
    from tests.test_trend_hold_a1 import TODAY, _build
    out = _build(HOLD_S)
    g = out["grow_today"]
    assert g["trend_held_adds"], "the scenario must have held adds"
    for it in g["trend_held_adds"]:
        assert it["price"] == 100.0, it            # the held row's Price (make_port_df default)
    rows = gate_ledger.build_suppression_rows(g, rec_date=TODAY, source="app",
                                              tone="bull", sp500_pct=0.8)
    adds = [r for r in rows if r["gate_id"] == "G-37g" and r["lane"] == "add_winner"]
    assert adds and all(r["price_at_suppress"] == 100.0 for r in adds)


def test_apply_to_grow_without_a_price_map_leaves_an_add_price_none_and_never_invents_one():
    grow = {"tone": "bull", "entry_hold": None, "new_picks": [],
            "add_positions": [{"ticker": "AAA", "score": 80.0, "sector": "Tech"}],
            "overflow_picks": [], "flat_day_held": []}
    assert th.apply_to_grow(grow, HOLD_S)["trend_held_adds"][0]["price"] is None
    got = th.apply_to_grow(grow, HOLD_S, add_prices={"AAA": 12.5})["trend_held_adds"][0]
    assert got["price"] == 12.5
    bad = th.apply_to_grow(grow, HOLD_S, add_prices={"AAA": float("nan")})["trend_held_adds"][0]
    assert bad["price"] is None

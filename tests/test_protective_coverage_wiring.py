"""Sell-check-unread C4 (docs/plans/sell-check-unread-3a-3b.md): the premarket
protective lane wires `protective_coverage` / `regime_read`.

Invariant: a held name or a check the scan did not really run never reads as a clean
scan (red heartbeat + failure email, a footer line, a per-alert note), while every
protective alert that WAS computed is still sent (U-H, never hide a sell).  A total
price outage keeps its own single `price_outage` line, and a payload without the new
keys (older shape in other tests) keeps its old outcome.
"""
import ast
import datetime
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd

import cron_runner as cr
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import protective_coverage as pc
from stock_analyzer import regime_read as rr
from tests._ast_cache import parse_file_cached

_ROOT = Path(__file__).resolve().parent.parent
NOW = datetime.datetime(2026, 12, 1, 8, 30)       # after the go-live footer window
ENGINE_TODAY = date(2026, 11, 30)                  # Monday: expected session = Fri 11-27

_CALM = {"state": "calm", "trend": "clear", "vix": "clear", "reasons": [],
         "unread": [], "trend_unread_why": None, "vix_value": 16.0}


def _coverage(unpriced=(), cached=(), behind=(), not_dated=()):
    n_gap = len(unpriced) + len(cached) + len(behind)
    return {
        "state": "gaps" if n_gap else "full", "expected_session": "2026-11-27",
        "held_count": 4, "fresh_count": 4 - n_gap,
        "unpriced": [{"ticker": t, "reason": "bundle_failed"} for t in unpriced],
        "cached": [{"ticker": t, "last_bar": "2026-11-25", "sessions_behind": 1}
                   for t in cached],
        "behind": [{"ticker": t, "last_bar": "2026-11-25", "sessions_behind": 1}
                   for t in behind],
        "not_dated": list(not_dated),
    }


def _payload(alerts=(), coverage="full", basis="full", det_err=None, ro_err=None, **extra):
    p = {"alerts": list(alerts), "built_at": "x", "errors": [],
         "held_stops_failed": None, "held_stop_notes": [],
         "manual_stops_unreadable": False,
         "coverage": _coverage() if coverage == "full" else coverage,
         "deterioration_basis": basis, "deterioration_error": det_err,
         "risk_off_error": ro_err, "regime_read": _CALM}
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
    rc = cr._run_premarket(NOW, force=True)
    return rc, sent, saved, renders, notified


_BREACH = {"kind": "stop_breach", "ticker": "AAPL", "why": "w"}
_NOTHING = "nothing to act on — no email."


# ── lane: held names ─────────────────────────────────────────────────────────

def test_one_cached_name_and_no_alerts_is_red_not_a_clean_scan(monkeypatch, capsys):
    rc, sent, saved, renders, notified = _run_pm(
        monkeypatch, _payload(coverage=_coverage(cached=["ABC"])))
    out = capsys.readouterr().out
    assert rc == 1
    assert cr._LAST_LANE_FAILURE_DETAIL.startswith("held_cached --")
    assert "ABC (Wed Nov 25, 1 session old)" in cr._LAST_LANE_FAILURE_DETAIL
    assert len(notified) == 1 and sent == []
    assert _NOTHING not in out
    assert "no protective alert — a check didn't run, see the failure above." in out
    assert "held coverage: 3 of 4 not flagged; cached=ABC(last 2026-11-25, 1 behind)" in out


def test_all_cached_book_lists_every_name_and_still_sends_the_computed_alert(monkeypatch):
    names = ["AAPL", "MSFT", "NVDA", "TGT"]
    rc, sent, saved, renders, notified = _run_pm(
        monkeypatch, _payload(alerts=[_BREACH], coverage=_coverage(cached=names)))
    assert rc == 1
    detail = cr._LAST_LANE_FAILURE_DETAIL
    assert detail.startswith("held_cached --")
    assert all(n in detail for n in names)
    assert len(sent) == 1, "a computed alert is still emailed (U-H)"
    (args, kwargs) = renders[0]
    assert args[0] == [_BREACH]
    footer = kwargs["footer_lines"]
    for n in names:
        assert any(ln.startswith(f"{n} was checked against a saved copy") for ln in footer)


def test_dropped_bundle_name_is_a_held_unchecked_line(monkeypatch):
    rc, sent, saved, renders, notified = _run_pm(
        monkeypatch, _payload(alerts=[_BREACH], coverage=_coverage(unpriced=["ZZZ"])))
    assert rc == 1
    assert cr._LAST_LANE_FAILURE_DETAIL.startswith("held_unchecked --")
    assert "ZZZ (no price from any provider)" in cr._LAST_LANE_FAILURE_DETAIL
    assert len(sent) == 1
    assert any(ln.startswith("Not checked this morning: ZZZ.") for ln in renders[0][1]["footer_lines"])


def test_a_behind_name_goes_red(monkeypatch):
    rc, *_rest = _run_pm(monkeypatch, _payload(coverage=_coverage(behind=["GHI"])))
    assert rc == 1
    assert cr._LAST_LANE_FAILURE_DETAIL.startswith("held_price_behind --")


def test_coverage_none_in_a_real_payload_is_unverified_red(monkeypatch):
    rc, *_rest = _run_pm(monkeypatch, _payload(coverage=None))
    assert rc == 1
    assert cr._LAST_LANE_FAILURE_DETAIL.startswith("held_coverage_unverified --")


# ── lane: checks that did not run ────────────────────────────────────────────

def test_spy_6mo_unreadable_is_a_red_depth_only_line_and_alerts_still_go(monkeypatch):
    rc, sent, saved, renders, notified = _run_pm(
        monkeypatch, _payload(alerts=[_BREACH], basis="depth_only"))
    assert rc == 1
    assert cr._LAST_LANE_FAILURE_DETAIL.startswith("deterioration_depth_only --")
    assert len(sent) == 1
    assert any(ln.startswith("Deterioration exits were checked on drawdown depth only")
               for ln in renders[0][1]["footer_lines"])


def test_raised_deterioration_engine_is_red(monkeypatch):
    rc, *_rest = _run_pm(monkeypatch, _payload(det_err="boom " * 40))
    assert rc == 1
    assert cr._LAST_LANE_FAILURE_DETAIL.startswith("deterioration_failed --")
    assert "boom" in cr._LAST_LANE_FAILURE_DETAIL


def test_raised_risk_off_engine_is_red(monkeypatch):
    rc, *_rest = _run_pm(monkeypatch, _payload(ro_err="kaboom"))
    assert rc == 1
    assert cr._LAST_LANE_FAILURE_DETAIL.startswith("risk_off_failed --")
    assert "kaboom" in cr._LAST_LANE_FAILURE_DETAIL


def test_empty_message_error_still_counts_as_raised(monkeypatch):
    rc, *_rest = _run_pm(monkeypatch, _payload(det_err=""))
    assert rc == 1
    assert cr._LAST_LANE_FAILURE_DETAIL.startswith("deterioration_failed --")


# ── lane: regressions (clean day, outage, older payload shape) ───────────────

def test_clean_day_adds_no_failure_and_keeps_the_nothing_to_act_on_log(monkeypatch, capsys):
    rc, sent, saved, renders, notified = _run_pm(monkeypatch, _payload())
    out = capsys.readouterr().out
    assert rc == 0 and notified == [] and sent == []
    assert cr._LAST_LANE_FAILURE_DETAIL is None
    assert _NOTHING in out
    assert "a check didn't run" not in out
    assert "held coverage: 4 of 4 not flagged" in out
    assert "risk-off regime: state=calm trend=clear vix=clear (book unmeasured)" in out


def test_regime_log_line_names_the_book_severity(monkeypatch, capsys):
    _run_pm(monkeypatch, _payload(fragility_severity="caution"))
    assert "(book caution)" in capsys.readouterr().out


def test_total_outage_keeps_only_the_old_price_outage_line(monkeypatch, capsys):
    payload = {"alerts": [], "built_at": "x", "errors": ["no holdings could be loaded"],
               "reason": "no_bundles"}
    rc, *_rest = _run_pm(monkeypatch, payload)
    out = capsys.readouterr().out
    assert rc == 1
    assert cr._LAST_LANE_FAILURE_DETAIL.startswith("price_outage:")
    assert "held_" not in cr._LAST_LANE_FAILURE_DETAIL
    assert "deterioration_" not in cr._LAST_LANE_FAILURE_DETAIL
    assert "held coverage" not in out and "risk-off regime" not in out


def test_total_outage_ignores_coverage_keys_even_if_present(monkeypatch):
    payload = _payload(coverage=None, basis="depth_only", reason="no_bundles")
    rc, *_rest = _run_pm(monkeypatch, payload)
    assert rc == 1
    assert cr._LAST_LANE_FAILURE_DETAIL.startswith("price_outage:")
    assert "held_coverage_unverified" not in cr._LAST_LANE_FAILURE_DETAIL
    assert "deterioration_depth_only" not in cr._LAST_LANE_FAILURE_DETAIL


def test_payload_without_the_new_keys_keeps_its_old_outcome(monkeypatch, capsys):
    legacy = {"alerts": [], "built_at": "x", "errors": [], "manual_stops_unreadable": False}
    rc, sent, saved, renders, notified = _run_pm(monkeypatch, legacy)
    out = capsys.readouterr().out
    assert rc == 0 and notified == []
    assert _NOTHING in out
    assert "held coverage" not in out and "risk-off regime" not in out
    # and an alert-carrying older payload: footer untouched, fingerprint = the alert only
    rc, sent, saved, renders, notified = _run_pm(
        monkeypatch, {"alerts": [_BREACH], "built_at": "x", "errors": []})
    assert rc == 0 and len(sent) == 1
    assert renders[0][1]["footer_lines"] == []
    assert saved[0][1] == cr._fingerprint([_BREACH])


# ── lane: dedup fingerprint ──────────────────────────────────────────────────

def test_fingerprint_includes_coverage_gap_so_a_later_slot_that_reprices_resends(monkeypatch):
    rc, sent, saved, *_rest = _run_pm(
        monkeypatch, _payload(alerts=[_BREACH], coverage=_coverage(cached=["ABC"])))
    gap_fp = cr._fingerprint([_BREACH, {"kind": "coverage_gap", "ticker": "ABC"}])
    assert saved[0][1] == gap_fp
    assert gap_fp != cr._fingerprint([_BREACH]), "a re-priced name must change the fingerprint"
    # the same alert with the name now fresh is a different set, so it would send again
    rc, sent, saved, *_rest = _run_pm(monkeypatch, _payload(alerts=[_BREACH]))
    assert saved[0][1] == cr._fingerprint([_BREACH])


def test_gap_only_run_saves_the_gap_fingerprint(monkeypatch):
    rc, sent, saved, *_rest = _run_pm(
        monkeypatch, _payload(coverage=_coverage(behind=["GHI"])))
    assert sent == []
    assert saved[0][1] == cr._fingerprint([{"kind": "coverage_gap", "ticker": "GHI"}])


# ── engine ───────────────────────────────────────────────────────────────────

def _frame(last, rows=5):
    idx = pd.DatetimeIndex(pd.bdate_range(end=last, periods=rows))
    return pd.DataFrame({"Close": [10.0] * rows}, index=idx)


def _row(ticker, gap):
    return {"Ticker": ticker, "Gap to Stop (%)": gap, "Price": 10.0, "Shares": 5, "Stop": 11.0,
            "Weight (%)": 10.0, "P&L (%)": 1.0, "Stop Type": "Trailing", "Score": 60.0}


def _ctx(spy_6mo=None, spy_1y=None, vix=None, fragility=None):
    return {
        "ok": True, "errors": [],
        "port_df": pd.DataFrame([_row("AAA", -2.0), _row("BBB", 5.0)]),
        "held_data": {
            "AAA": {"df": _frame("2026-11-25"), "stale_as_of": "2026-11-25", "financials": {}},
            "BBB": {"df": _frame("2026-11-27"), "stale_as_of": None, "financials": {}},
        },
        "fragility": fragility, "spy_6mo": spy_6mo, "spy_1y": spy_1y, "vix": vix,
        "held_tickers": ["AAA", "BBB"],
    }


def _engine(ctx, det=None, risk_off=None, det_exc=None, ro_exc=None):
    det_kw = {"side_effect": det_exc} if det_exc else {"return_value": det or []}
    ro_kw = {"side_effect": ro_exc} if ro_exc else {"return_value": risk_off or []}
    with patch.object(hae, "_build_context", return_value=ctx), \
         patch.object(hae, "deterioration_signals", **det_kw), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", **ro_kw):
        return hae.compute_protective_alerts(ENGINE_TODAY)


def test_engine_returns_coverage_basis_regime_and_error_fields():
    r = _engine(_ctx(fragility={"severity": "caution"}))
    assert r["coverage"]["state"] == "gaps"
    assert [c["ticker"] for c in r["coverage"]["cached"]] == ["AAA"]
    assert r["deterioration_basis"] == "depth_only"          # spy_6mo None
    assert r["deterioration_error"] is None and r["risk_off_error"] is None
    assert r["regime_read"]["state"] == "unread"             # spy_1y and vix both None
    assert r["fragility_severity"] == "caution"


def test_engine_fragility_severity_none_when_fragility_is_not_a_dict():
    assert _engine(_ctx(fragility=None))["fragility_severity"] is None


def test_engine_deterioration_basis_full_with_a_long_spy_history():
    spy = pd.DataFrame({"Close": [100.0 + i for i in range(400)]},
                       index=pd.bdate_range(end="2026-11-27", periods=400))
    assert _engine(_ctx(spy_6mo=spy))["deterioration_basis"] == "full"


def test_engine_cached_breach_keeps_its_alert_and_gains_the_note():
    r = _engine(_ctx())
    breach = [a for a in r["alerts"] if a["kind"] == "stop_breach"]
    assert [a["ticker"] for a in breach] == ["AAA"], "the alert is never hidden (U-H)"
    note = pc.alert_note(r["coverage"], "AAA")
    assert note and note.startswith("Priced from a saved copy")
    assert breach[0]["why"].endswith(" " + note)
    assert breach[0]["why"].startswith("Price $10.00 is below the Trailing stop")


def test_engine_note_reaches_deterioration_exit_and_risk_off_cards_too():
    det = [{"tier": "EXIT", "ticker": "AAA", "dd_from_peak_pct": 30, "trend_ma": 50,
            "exit_floor": 25, "pnl_pct": -5, "weight_pct": 10}]
    ctx = _ctx()
    ctx["port_df"] = pd.DataFrame([_row("AAA", 4.0), _row("BBB", 5.0)])   # no breach
    r = _engine(ctx, det=det)
    exit_alert = next(a for a in r["alerts"] if a["kind"] == "deterioration_exit")
    assert exit_alert["why"].endswith(pc.alert_note(r["coverage"], "AAA"))
    card = {"ticker": "AAA", "action": "TRIM — Risk-Off", "directive": "d", "why": "beta",
            "trigger": "t", "weight": 10, "pnl_pct": 1}
    r2 = _engine(ctx, risk_off=[card])
    ro_alert = next(a for a in r2["alerts"] if a["kind"] == "risk_off_derisk")
    assert ro_alert["why"].startswith("beta ") and "Priced from a saved copy" in ro_alert["why"]
    # a fresh name's alert carries no note
    card_b = dict(card, ticker="BBB")
    r3 = _engine(ctx, risk_off=[card_b])
    assert next(a for a in r3["alerts"] if a["ticker"] == "BBB")["why"] == "beta"


def test_engine_keeps_the_raised_messages_and_the_engine_notes():
    r = _engine(_ctx(), det_exc=RuntimeError("det boom"))
    assert r["deterioration_error"] == "det boom"
    assert "deterioration_signals failed: det boom" in r["errors"]
    assert r["risk_off_error"] is None
    r = _engine(_ctx(), ro_exc=RuntimeError("ro boom"))
    assert r["risk_off_error"] == "ro boom"
    assert "assess_risk_off_derisk failed: ro boom" in r["errors"]
    assert r["deterioration_error"] is None
    assert [a["kind"] for a in r["alerts"]] == ["stop_breach"], "computed alerts survive"


def test_engine_helpers_never_raise_the_engine():
    with patch.object(hae.protective_coverage, "price_coverage", side_effect=RuntimeError("x")), \
         patch.object(hae.protective_coverage, "deterioration_basis", side_effect=RuntimeError("x")), \
         patch.object(hae.regime_read, "read_regime",
                      side_effect=[RuntimeError("x"), rr.read_regime(None, None)]):
        r = _engine(_ctx())
    assert r["coverage"] is None
    assert r["deterioration_basis"] == "depth_only"
    assert r["regime_read"]["state"] == "unread"
    assert [a["ticker"] for a in r["alerts"]] == ["AAA"]


def test_engine_ctx_not_ok_early_return_is_unchanged():
    r = _engine({"ok": False, "errors": ["no holdings could be loaded"], "reason": "no_bundles"})
    assert r["reason"] == "no_bundles"
    for k in ("coverage", "deterioration_basis", "regime_read"):
        assert k not in r


def test_engine_payload_through_the_lane_is_red_and_still_sends_the_noted_alert(monkeypatch):
    payload = _engine(_ctx())
    rc, sent, saved, renders, notified = _run_pm(monkeypatch, payload)
    assert rc == 1 and len(sent) == 1
    assert "held_cached --" in cr._LAST_LANE_FAILURE_DETAIL
    assert "deterioration_depth_only --" in cr._LAST_LANE_FAILURE_DETAIL
    sent_alerts = renders[0][0][0]
    assert "Priced from a saved copy" in sent_alerts[0]["why"]


def test_build_context_logs_a_failed_spy_1y_fetch():
    from tests.test_headless_alert_engine import _patch_context_deps, _run_build_context
    cfg = _patch_context_deps()
    cfg["fetch_spy_side_effect"] = [cfg["fetch_spy_6mo"], RuntimeError("spy 1y down")]
    result = _run_build_context(cfg)
    assert result["ok"] is True
    assert "SPY 1y fetch failed" in result["errors"]
    assert "SPY 6mo fetch failed" not in result["errors"]
    assert result["spy_1y"] is None


# ── AST pins (both ends) ─────────────────────────────────────────────────────

def _func(path, name):
    tree = parse_file_cached(path)
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def _attr_calls(fn, module, attr):
    return [c for c in ast.walk(fn) if isinstance(c, ast.Call)
            and isinstance(c.func, ast.Attribute) and c.func.attr == attr
            and isinstance(c.func.value, ast.Name) and c.func.value.id == module]


def test_engine_builds_coverage_from_price_coverage_and_returns_it():
    fn = _func(_ROOT / "stock_analyzer" / "headless_alert_engine.py", "compute_protective_alerts")
    assert len(_attr_calls(fn, "protective_coverage", "price_coverage")) == 1
    assert len(_attr_calls(fn, "protective_coverage", "deterioration_basis")) == 1
    assert len(_attr_calls(fn, "regime_read", "read_regime")) >= 1
    assert len(_attr_calls(fn, "protective_coverage", "alert_note")) == 1
    keys = {k.value for r in ast.walk(fn) if isinstance(r, ast.Return)
            and isinstance(r.value, ast.Dict)
            for k in r.value.keys if isinstance(k, ast.Constant)}
    assert {"coverage", "deterioration_basis", "deterioration_error", "risk_off_error",
            "regime_read", "fragility_severity"} <= keys


def test_premarket_lane_extends_failures_with_lane_failures_and_footer_with_email_lines():
    fn = _func(_ROOT / "cron_runner.py", "_run_premarket")
    lf = _attr_calls(fn, "protective_coverage", "lane_failures")
    assert len(lf) == 1
    assert any(kw.arg == "lane" and isinstance(kw.value, ast.Constant) and kw.value.value == "premarket"
               for kw in lf[0].keywords)
    # the lane_failures result is what failures.extend receives
    assigned = [n for n in ast.walk(fn) if isinstance(n, ast.Assign) and n.value is lf[0]]
    assert assigned and isinstance(assigned[0].targets[0], ast.Name)
    var = assigned[0].targets[0].id
    extends = [c for c in ast.walk(fn) if isinstance(c, ast.Call)
               and isinstance(c.func, ast.Attribute) and c.func.attr == "extend"
               and isinstance(c.func.value, ast.Name) and c.func.value.id == "failures"
               and c.args and isinstance(c.args[0], ast.Name) and c.args[0].id == var]
    assert len(extends) == 1
    ee = [c for c in ast.walk(fn) if isinstance(c, ast.Call)
          and isinstance(c.func, ast.Attribute) and c.func.attr == "extend"
          and isinstance(c.func.value, ast.Name) and c.func.value.id == "_footer_lines"
          and c.args and isinstance(c.args[0], ast.Call)
          and isinstance(c.args[0].func, ast.Attribute)
          and c.args[0].func.attr == "email_lines"
          and isinstance(c.args[0].func.value, ast.Name)
          and c.args[0].func.value.id == "protective_coverage"]
    assert len(ee) == 1
    assert len(_attr_calls(fn, "protective_coverage", "log_lines")) == 1
    assert len(_attr_calls(fn, "regime_read", "log_text")) == 1
    assert len(_attr_calls(fn, "protective_coverage", "gap_tickers")) == 1


def test_eod_lane_is_wired_in_c5():
    """C4 left the EOD leg alone; C5 wires it (tests/test_protective_coverage_eod.py
    pins the behaviour). `compute_eod` builds the eod-lane coverage and returns
    `eod_withheld`; `_run_eod` reads it into `_unpriced`."""
    fn = _func(_ROOT / "cron_runner.py", "_run_eod")
    assert "protective_coverage" in ast.unparse(fn)
    assert "eod_withheld" in ast.unparse(fn)
    eod = _func(_ROOT / "stock_analyzer" / "headless_alert_engine.py", "compute_eod")
    assert len(_attr_calls(eod, "protective_coverage", "price_coverage")) == 1
    assert "'eod_withheld'" in ast.unparse(eod)


# ═══ PremarketBehindPrevCloseGuard C3: the engine, the lane and the wiring ═══════════════════
#
# 12-16 shape: Yahoo's history ends Mon 12-14, the missing session M is Tue 12-15, the run is
# Wed 12-16 08:00 ET.  CRWD's old close (235.80) is above its 233.00 stop (gap +1.2); Finnhub's
# last Tue trade (231.75, inside Yahoo's 228.10-236.40) is below it.

import copy                                                   # noqa: E402
from datetime import datetime as _dt                          # noqa: E402

import pytest                                                 # noqa: E402

from stock_analyzer import behind_close_guard as bcg          # noqa: E402
from stock_analyzer import stop_breach_timing as sbtm         # noqa: E402
from stock_analyzer.market_time import ET as _ET              # noqa: E402

G_TODAY = date(2026, 12, 16)
G_NOW = _ET.localize(_dt(2026, 12, 16, 8, 0))
G_RANGE = {"low": 228.10, "high": 236.40}


def _stamp(y, m, d, hh, mm=0):
    return _ET.localize(_dt(y, m, d, hh, mm)).timestamp()


def _quote(t_stamp, c=231.75, pc=229.00):
    return {"c": c, "pc": pc, "t": t_stamp, "h": 236.4, "l": 228.1, "o": 229.0}


LAST_TRADE_Q = _quote(_stamp(2026, 12, 15, 16, 0))


def _grow(ticker="CRWD", price=235.80, stop=233.0, gap=1.2, **extra):
    r = {"Ticker": ticker, "Gap to Stop (%)": gap, "Price": price, "Shares": 5, "Stop": stop,
         "Weight (%)": 10.0, "P&L (%)": 1.0, "Stop Type": "Trailing", "Score": 60.0}
    r.update(extra)
    return r


def _gctx(rows, frames, held_tickers=None):
    return {
        "ok": True, "errors": [], "port_df": pd.DataFrame(rows),
        "held_data": {t: {"df": _frame(last), "stale_as_of": None, "financials": {}}
                      for t, last in frames.items()},
        "fragility": None, "spy_6mo": None, "spy_1y": None, "vix": None,
        "held_tickers": held_tickers or list(frames),
        "held_stops": {t: {"stop": 233.0} for t in frames},
    }


def _exit_det(t="CRWD"):
    return {"tier": "EXIT", "ticker": t, "shares": 5, "dd_from_peak_pct": 22.0, "peak": 300.0,
            "trend_ma": 50, "below_ma_count": 3, "rel_strength": -4.0, "trim_floor": 10.0,
            "exit_floor": 20.0, "pnl_pct": -5.0, "weight_pct": 14.0, "price": 235.8,
            "dollar_risk": 1000.0, "peak_basis": "entry"}


def _risk_off_card(t="CRWD"):
    return {"ticker": t, "action": "TRIM — Risk-Off", "directive": "d", "why": "beta",
            "trigger": "t", "weight": 10, "pnl_pct": 1, "trim_shares": 2}


class _Calls:
    def __init__(self):
        self.q, self.r = [], []


def _gengine(ctx, *, quote=LAST_TRADE_Q, rng=G_RANGE, ready=True, det=(), cards=(),
             today=G_TODAY, now=G_NOW, guard=None, calls=None):
    calls = calls if calls is not None else _Calls()

    def fq(t):
        calls.q.append(t)
        return quote(t) if callable(quote) else quote

    def fr(t, m):
        calls.r.append((t, m))
        return rng

    def ro(*a, exclude_tickers=(), **k):
        return [dict(c) for c in cards if c["ticker"] not in set(exclude_tickers)]

    guard_ctx = (patch.object(hae._behind_close_guard, "check_behind", side_effect=guard)
                 if guard is not None else patch.object(hae, "finnhub_quote_ready",
                                                        return_value=ready))
    with patch.object(hae, "_build_context", return_value=ctx), \
         patch.object(hae, "deterioration_signals", return_value=[dict(d) for d in det]), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", side_effect=ro), \
         patch.object(hae.db, "load_broker_position_snapshot", return_value=None), \
         guard_ctx:
        return hae.compute_protective_alerts(today, now_et=now, fetch_quote=fq, fetch_range=fr)


def _crwd_ctx(**row_extra):
    return _gctx([_grow(**row_extra), _grow("SNOW", 100.0, 90.0, 10.0)],
                 {"CRWD": "2026-12-14", "SNOW": "2026-12-15"})


def _by(alerts, kind, t="CRWD"):
    return [a for a in alerts if a.get("kind") == kind and a.get("ticker") == t]


def test_guard_12_16_run_names_the_breach_on_the_finnhub_price_and_nothing_else_moves():
    ctx = _crwd_ctx()
    port_before, stops_before = ctx["port_df"].copy(deep=True), copy.deepcopy(ctx["held_stops"])
    calls = _Calls()
    r = _gengine(ctx, det=[_exit_det()], cards=[_risk_off_card()], calls=calls)
    breach = _by(r["alerts"], "stop_breach")
    assert len(breach) == 1
    a = breach[0]
    assert a["price_basis"] == "finnhub_last_trade" and a["judged_session"] == "2026-12-15"
    assert a["breach_timing"]["when"] == sbtm.TODAY_OPEN
    assert a["gap_pct"] == -0.5 and a["action"] == "SELL — Stop Breached"
    assert a["why"].startswith("Price $231.75 is below the Trailing stop")
    assert a["why"].endswith(bcg.alert_note(r["behind_close_checks"]["CRWD"], "2026-12-14"))
    assert "only if CRWD is still at or below" in a["directive"]    # the email's live re-check
    # a guarded breach claims the name exactly like a normal one
    assert _by(r["alerts"], "deterioration_exit") == []
    assert _by(r["alerts"], "risk_off_derisk") == []
    # nothing else moved, and no other name was touched
    pd.testing.assert_frame_equal(ctx["port_df"], port_before)
    assert r["held_stops"] == stops_before
    assert [x["ticker"] for x in r["alerts"]] == ["CRWD"]
    assert calls.q == ["CRWD"] and calls.r == [("CRWD", date(2026, 12, 15))]
    # the lane stays red and says what was done
    fails = pc.lane_failures(r["coverage"], lane="premarket", deterioration_basis="full",
                             deterioration_error=None, risk_off_error=None,
                             close_checks=r["behind_close_checks"])
    assert fails[0].startswith("held_price_behind --")
    assert "stop checked on Finnhub's last Tue Dec 15 trade $231.75" in fails[0]


def test_guard_official_close_when_finnhub_has_rolled():
    quote = _quote(_stamp(2026, 12, 16, 7, 59), c=240.0, pc=231.75)
    r = _gengine(_crwd_ctx(), quote=quote)
    a = _by(r["alerts"], "stop_breach")[0]
    assert a["price_basis"] == "finnhub_official_close"
    assert "Judged on Finnhub's Tue Dec 15 close ($231.75)" in a["why"]


def test_guard_used_but_above_the_stop_adds_no_alert_and_says_so_in_the_failure():
    r = _gengine(_crwd_ctx(), quote=_quote(_stamp(2026, 12, 15, 16, 0), c=235.0))
    assert r["alerts"] == []
    assert r["behind_close_checks"]["CRWD"]["state"] == bcg.USED
    fails = pc.lane_failures(r["coverage"], lane="premarket", deterioration_basis="full",
                             deterioration_error=None, risk_off_error=None,
                             close_checks=r["behind_close_checks"])
    assert fails[0].startswith("held_price_behind --")
    assert "stop checked on Finnhub's last Tue Dec 15 trade $235.00" in fails[0]


def test_guard_not_behind_never_fetches_and_changes_nothing():
    ctx = _gctx([_grow("SNOW", 100.0, 90.0, 10.0), _grow("AAA", 10.0, 11.0, -2.0)],
                {"SNOW": "2026-12-15", "AAA": "2026-12-15"})
    calls = _Calls()
    r = _gengine(ctx, calls=calls)
    assert r["behind_close_checks"] == {} and calls.q == [] and calls.r == []
    off = _gengine(ctx, guard=RuntimeError("x"))
    assert r["alerts"] == off["alerts"]
    kw = dict(lane="premarket", deterioration_basis="full", deterioration_error=None,
              risk_off_error=None)
    base = pc.lane_failures(r["coverage"], **kw)
    assert pc.lane_failures(r["coverage"], close_checks=None, **kw) == base
    assert pc.lane_failures(r["coverage"], close_checks={}, **kw) == base
    assert pc.lane_failures(r["coverage"], close_checks=r["behind_close_checks"], **kw) == base
    ekw = dict(lane="premarket", deterioration_basis="full")
    ebase = pc.email_lines(r["coverage"], **ekw)
    assert pc.email_lines(r["coverage"], close_checks={}, **ekw) == ebase
    assert pc.email_lines(r["coverage"], close_checks=None, **ekw) == ebase


def test_guard_only_adds_an_existing_breach_is_identical_with_or_without_it():
    ctx = _gctx([_grow(price=231.0, gap=-0.9)], {"CRWD": "2026-12-14"})
    on = _gengine(ctx, det=[_exit_det()], cards=[_risk_off_card()])
    off = _gengine(ctx, det=[_exit_det()], cards=[_risk_off_card()], guard=RuntimeError("x"))
    assert on["alerts"] == off["alerts"]
    assert "price_basis" not in on["alerts"][0]
    assert on["alerts"][0]["why"].endswith(pc.alert_note(on["coverage"], "CRWD"))


@pytest.mark.parametrize("guard_c", [235.0, 225.0])       # the guard's price above / below the stop
def test_guard_old_close_breach_is_never_contradicted_by_a_guard_line(guard_c):
    # old close 231.00 is already below the 233.00 stop (gap -0.9): the engine never consults the
    # guard for it, so neither the footer nor the failure line may mention a Finnhub price
    ctx = _gctx([_grow(price=231.0, gap=-0.9)], {"CRWD": "2026-12-14"})
    calls = _Calls()
    r = _gengine(ctx, quote=_quote(_stamp(2026, 12, 15, 16, 0), c=guard_c), calls=calls,
                 det=[_exit_det()], cards=[_risk_off_card()])
    off = _gengine(ctx, det=[_exit_det()], cards=[_risk_off_card()], guard=RuntimeError("x"))
    assert calls.q == [] and calls.r == []
    assert r["behind_close_checks"]["CRWD"]["reason"] == "breached_on_older_close"
    assert r["alerts"] == off["alerts"]
    assert [a["kind"] for a in r["alerts"]] == ["stop_breach"]
    assert "price_basis" not in r["alerts"][0]
    kw = dict(lane="premarket", deterioration_basis="full", deterioration_error=None,
              risk_off_error=None)
    fails = pc.lane_failures(r["coverage"], close_checks=r["behind_close_checks"], **kw)
    assert fails == pc.lane_failures(r["coverage"], close_checks=None, **kw)
    ekw = dict(lane="premarket", deterioration_basis="full")
    foot = pc.email_lines(r["coverage"], close_checks=r["behind_close_checks"], **ekw)
    assert foot == pc.email_lines(r["coverage"], close_checks=None, **ekw)
    assert not any("Finnhub" in x for x in fails + foot)


def test_guard_block_that_raises_reads_as_none_and_the_output_is_the_old_output():
    ctx = _crwd_ctx()
    r = _gengine(ctx, guard=RuntimeError("guard blew up"))
    assert r["behind_close_checks"] is None
    assert r["alerts"] == []            # no breach on the old close: exactly today's behaviour
    kw = dict(lane="premarket", deterioration_basis="full", deterioration_error=None,
              risk_off_error=None)
    assert pc.lane_failures(r["coverage"], close_checks=None, **kw)[0].endswith(
        "its stop was checked against an old close (protective alerts that were computed "
        "were still sent)")


def test_guard_source_not_configured_fetches_nothing_and_the_footer_says_so():
    calls = _Calls()
    r = _gengine(_crwd_ctx(), ready=False, calls=calls)
    assert calls.q == [] and calls.r == []
    assert r["behind_close_checks"]["CRWD"]["reason"] == "source_not_configured"
    foot = pc.email_lines(r["coverage"], lane="premarket", deterioration_basis="full",
                          close_checks=r["behind_close_checks"])
    assert foot[0].endswith("A second source couldn't confirm the Tue Dec 15 close "
                            "(Finnhub isn't set up for this job).")


def test_guard_manual_stop_set_after_the_missing_close_is_a_watch_the_close():
    # set 17:00 ET on M (after its close); the stop that stood at M's close was the auto stop
    # 220.00, below Finnhub's price: only today's live price is below the manual stop
    extra = dict(**{"Stop Type": "Manual", "Manual Stop Set At": "2026-12-15T22:00:00+00:00",
                    "Auto Stop": 220.0})
    r = _gengine(_crwd_ctx(**extra))
    a = _by(r["alerts"], "stop_breach")[0]
    assert a["breach_timing"]["when"] == sbtm.WATCH_CLOSE
    assert a["action"].startswith("WATCH THE CLOSE")
    assert a["price_basis"] == "finnhub_last_trade"
    # a conditional stop sells nothing today: it does not claim the name, so the EXIT is built
    # and carries the stop's sentence
    r2 = _gengine(_crwd_ctx(**extra), det=[_exit_det()])
    assert [a["kind"] for a in r2["alerts"]] == ["deterioration_exit"]
    assert "stop_watch" in r2["alerts"][0]


def test_guard_forced_saturday_reads_next_open():
    ctx = _gctx([_grow()], {"CRWD": "2026-12-17"})          # history ends Thu; M is Fri 12-18
    sat = _ET.localize(_dt(2026, 12, 19, 8, 0))
    r = _gengine(ctx, quote=_quote(_stamp(2026, 12, 18, 16, 0)), today=date(2026, 12, 19), now=sat)
    a = _by(r["alerts"], "stop_breach")[0]
    assert a["breach_timing"]["when"] == sbtm.NEXT_OPEN
    assert a["judged_session"] == "2026-12-18"


def test_guard_breach_hashes_like_a_normal_stop_breach():
    r = _gengine(_crwd_ctx())
    a = _by(r["alerts"], "stop_breach")[0]
    assert cr._fingerprint([a]) == cr._fingerprint([{"kind": "stop_breach", "ticker": "CRWD"}])


def test_guard_never_fetches_a_non_us_name_and_an_etf_behaves_like_a_stock():
    ctx = _gctx([_grow("SHOP.TO", 100.0, 90.0, 10.0), _grow("QQQ", 235.80, 233.0, 1.2,
                                                            Sector="ETF")],
                {"SHOP.TO": "2026-12-14", "QQQ": "2026-12-14"})
    calls = _Calls()
    r = _gengine(ctx, calls=calls)
    assert calls.q == ["QQQ"]                          # SHOP.TO is not "behind" (not_dated)
    assert set(r["behind_close_checks"]) == {"QQQ"}
    assert [a["ticker"] for a in _by(r["alerts"], "stop_breach", "QQQ")] == ["QQQ"]
    assert _by(r["alerts"], "stop_breach", "SHOP.TO") == []


def test_guard_class_share_with_no_quote_is_unchecked_and_the_footer_says_so():
    ctx = _gctx([_grow("BRK-B", 235.80, 233.0, 1.2)], {"BRK-B": "2026-12-14"})
    r = _gengine(ctx, quote=None)
    assert r["alerts"] == []
    assert r["behind_close_checks"]["BRK-B"]["reason"] == "quote_unavailable"
    foot = pc.email_lines(r["coverage"], lane="premarket", deterioration_basis="full",
                          close_checks=r["behind_close_checks"])
    assert foot[0].endswith("A second source couldn't confirm the Tue Dec 15 close "
                            "(Finnhub's quote couldn't be read).")


def test_guard_two_sessions_behind_is_not_used_and_makes_no_fetch():
    ctx = _gctx([_grow()], {"CRWD": "2026-12-11"})          # Fri 12-11: M and 12-14 both missing
    calls = _Calls()
    r = _gengine(ctx, calls=calls)
    assert r["behind_close_checks"]["CRWD"]["reason"] == "too_far_behind"
    assert calls.q == [] and r["alerts"] == []


# ── through the premarket lane ───────────────────────────────────────────────

def test_guard_engine_payload_through_the_lane_is_red_and_words_the_guard(monkeypatch, capsys):
    r = _gengine(_crwd_ctx())
    rc, sent, saved, renders, notified = _run_pm(monkeypatch, r)
    out = capsys.readouterr().out
    assert rc == 1 and len(sent) == 1
    detail = cr._LAST_LANE_FAILURE_DETAIL
    assert detail.startswith("held_price_behind --")
    assert "stop checked on Finnhub's last Tue Dec 15 trade $231.75" in detail
    footer = renders[0][1]["footer_lines"]
    assert any(ln.startswith("CRWD's price history ends Mon Dec 14, 1 session before the Tue "
                             "Dec 15 close this check needs. Its stop was checked on Finnhub's "
                             "last Tue Dec 15 trade") for ln in footer)
    assert not any("so its stop was checked against an old close" in ln for ln in footer)
    assert "behind-close guard: CRWD state=used reason=- basis=last_trade price=231.75" in out
    sent_alert = renders[0][0][0][0]
    assert sent_alert["kind"] == "stop_breach" and sent_alert["price_basis"] == "finnhub_last_trade"
    assert saved[0][1] == cr._fingerprint([sent_alert, {"kind": "coverage_gap", "ticker": "CRWD"}])


def test_guard_payload_without_the_key_keeps_the_old_lane_output(monkeypatch, capsys):
    cov = {"state": "gaps", "expected_session": "2026-12-15", "held_count": 2, "fresh_count": 1,
           "unpriced": [], "cached": [], "not_dated": [],
           "behind": [{"ticker": "GHI", "last_bar": "2026-12-14", "sessions_behind": 1}]}
    rc, sent, saved, renders, notified = _run_pm(monkeypatch, _payload(coverage=cov))
    out = capsys.readouterr().out
    assert rc == 1
    assert cr._LAST_LANE_FAILURE_DETAIL == (
        "held_price_behind -- price history ends before the Tue Dec 15 close: GHI (ends Mon "
        "Dec 14, 1 session behind); its stop was checked against an old close (protective "
        "alerts that were computed were still sent)")
    assert "behind-close guard" not in out


# ── AST wiring, both ends ────────────────────────────────────────────────────

def test_engine_runs_the_guard_and_applies_its_breach_view_and_note():
    fn = _func(_ROOT / "stock_analyzer" / "headless_alert_engine.py", "compute_protective_alerts")
    assert len(_attr_calls(fn, "_behind_close_guard", "check_behind")) == 1
    assert len(_attr_calls(fn, "_behind_close_guard", "breach_view")) == 1
    assert len(_attr_calls(fn, "_behind_close_guard", "alert_note")) == 1
    keys = {k.value for r in ast.walk(fn) if isinstance(r, ast.Return)
            and isinstance(r.value, ast.Dict)
            for k in r.value.keys if isinstance(k, ast.Constant)}
    assert "behind_close_checks" in keys
    args = {a.arg for a in fn.args.kwonlyargs}
    assert {"fetch_quote", "fetch_range"} <= args


def test_premarket_lane_passes_the_guard_checks_into_both_calls_and_logs_them():
    fn = _func(_ROOT / "cron_runner.py", "_run_premarket")
    for name in ("lane_failures", "email_lines"):
        calls = _attr_calls(fn, "protective_coverage", name)
        assert len(calls) == 1, name
        kws = {k.arg: ast.unparse(k.value) for k in calls[0].keywords}
        assert kws.get("close_checks") == "payload.get('behind_close_checks')", name
    assert len(_attr_calls(fn, "behind_close_guard", "log_lines")) == 1


def test_the_guard_module_is_a_gate_file():
    import sys
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as ptc
    assert "stock_analyzer/behind_close_guard.py" in ptc._GATE_FILES

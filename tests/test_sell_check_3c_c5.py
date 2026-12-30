"""Sell-check batch 3C, chunk C5 (YoungUnprotected; spec docs/plans/sell-check-unread-3c.md).

A young holding (too little price history) is silently unassessed by two sell checks:
  * the 50-session trend-break / lagging-the-market deterioration exit (the SMA column
    is missing or its last value is NaN, the `exit_advisor.assess_holding` rule), and
  * the risk-off de-risk trim pool (a per-ticker beta is None under BETA_MIN_RETURNS).
`stock_analyzer/young_coverage.py` names those holdings and words the disclosure.

Calm posture (owner U4 / U5): a young holding alone never sends an email, never changes
the premarket fingerprint and never turns the lane red; the "not ranked" line shows only
while the de-risk check is armed. app.py / cron_runner.py are pinned by AST / source.
No network, no DB, no clock.
"""
from __future__ import annotations

import ast
import datetime
import pathlib
from datetime import date

import numpy as np
import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import daily_briefing as dbr
from stock_analyzer import exit_advisor
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import market_time
from stock_analyzer import regime_read
from stock_analyzer import risk
from stock_analyzer import young_coverage as yc
from stock_analyzer.constants import (
    BETA_MIN_RETURNS,
    DETERIORATION_TREND_MA,
    RISK_OFF_NAME_MIN_BETA,
    RISK_OFF_TREND_MA,
    RISK_OFF_VIX_LEVEL,
    TECHNICAL_MIN_BARS,
)
from tests._ast_cache import shared_tree, source_segment
from tests.conftest import make_port_df

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")
_MA = f"SMA_{DETERIORATION_TREND_MA}"
_N = DETERIORATION_TREND_MA
_B = BETA_MIN_RETURNS


def _frame(n, *, crash=False):
    """An indicator frame with `n` bars and the trend-MA column (NaN until `_N` bars).
    `crash`: the last close is far below its own history (a trend break once assessed)."""
    idx = pd.bdate_range("2026-06-01", periods=n)
    close = pd.Series([100.0 + (i % 3) for i in range(n)], index=idx)
    if crash and n:
        close.iloc[-1] = 40.0
    return pd.DataFrame({"Close": close, _MA: close.rolling(_N).mean()})


def _port(*rows):
    return make_port_df([{"ticker": t, "weight": w} for t, w in rows])


def _held(**frames):
    return {t: {"df": df, "risk_metrics": {"beta": 1.5}} for t, df in frames.items()}


# ═════════════════════ the 49 / 50 bar boundary (deterioration leg) ════════════════
def test_49_bars_is_unassessed_and_50_is_assessed():
    port = _port(("ANT", 8.0), ("OLD", 8.0))
    held = _held(ANT=_frame(_N - 1), OLD=_frame(_N))
    a = yc.assess(held, port)
    assert a["det_unassessed"] == [{"ticker": "ANT", "bars": _N - 1}]


def test_assess_holding_returns_none_on_a_49_bar_crash_but_not_at_50():
    # the predicate IS the exit rule: a crash on a 49-bar frame is invisible to the exit
    # check (so the name must be listed), and visible at 50 bars (so it must not be).
    kw = dict(price=40.0, atr=2.0, avg_cost=100.0, shares=10, pnl_pct=-60.0,
              weight_pct=8.0, age_days=30)
    short = _frame(_N - 1, crash=True)
    full = _frame(_N, crash=True)
    assert exit_advisor.assess_holding("ANT", short, None, **kw) is None
    assert exit_advisor.assess_holding("ANT", full, None, **kw) is not None
    port = _port(("ANT", 8.0))
    assert [i["ticker"] for i in yc.assess(_held(ANT=short), port)["det_unassessed"]] == ["ANT"]
    assert yc.assess(_held(ANT=full), port)["det_unassessed"] == []


def test_a_missing_sma_column_is_unassessed_with_its_bar_count():
    df = pd.DataFrame({"Close": [100.0] * 30})
    a = yc.assess(_held(ANT=df), _port(("ANT", 8.0)))
    assert a["det_unassessed"] == [{"ticker": "ANT", "bars": 30}]


def test_a_name_with_no_frame_is_not_called_young():
    # no price history at all is a different cause (the price-coverage check names it)
    held = {"ANT": {"risk_metrics": {"beta": 1.5}}, "OLD": {"df": _frame(_N), "risk_metrics": {"beta": 1.0}}}
    a = yc.assess(held, _port(("ANT", 8.0), ("OLD", 8.0)))
    assert a["det_unassessed"] == []
    assert yc.assess(held, _port(("GONE", 8.0)))["det_unassessed"] == []


def test_bars_come_from_the_frame_and_a_nan_close_is_not_a_bar():
    df = _frame(30)
    df.iloc[5, df.columns.get_loc("Close")] = np.nan
    a = yc.assess(_held(ANT=df), _port(("ANT", 8.0)))
    assert a["det_unassessed"] == [{"ticker": "ANT", "bars": 29}]


def test_trend_ma_and_the_technical_floor_stay_pinned_together():
    # util.py's Home disclosure keys on TECHNICAL_MIN_BARS; this module on the average.
    assert TECHNICAL_MIN_BARS >= DETERIORATION_TREND_MA


# ═════════════════════ the 19 / 20 return boundary (beta leg) ══════════════════════
def _spy(n):
    rng = np.random.default_rng(7)
    return pd.DataFrame({"Close": 100.0 + np.cumsum(rng.normal(0, 1, n))},
                        index=pd.bdate_range("2026-06-01", periods=n))


def _stock(n):
    rng = np.random.default_rng(11)
    return pd.DataFrame({"Close": 50.0 + np.cumsum(rng.normal(0, 1, n))},
                        index=pd.bdate_range("2026-06-01", periods=n))


def _held_with_real_beta(n):
    df = _stock(n)
    beta = risk.beta_vs_market(df, _spy(n))
    return {"ANT": {"df": df, "risk_metrics": {"beta": beta}}}, beta


def test_19_returns_is_unmeasured_and_20_is_measured_against_the_real_beta():
    port = _port(("ANT", 8.0))
    held19, beta19 = _held_with_real_beta(_B)          # _B bars = _B - 1 returns
    held20, beta20 = _held_with_real_beta(_B + 1)      # _B + 1 bars = _B returns
    assert beta19 is None and beta20 is not None
    assert yc.assess(held19, port)["beta_unmeasured"] == [{"ticker": "ANT", "returns": _B - 1}]
    assert yc.assess(held20, port)["beta_unmeasured"] == []


def test_a_zero_weight_name_is_not_in_the_beta_list_like_the_pool_skips_it():
    held, _ = _held_with_real_beta(_B)
    assert yc.assess(held, _port(("ANT", 0.0)))["beta_unmeasured"] == []


def test_beta_none_with_enough_returns_is_listed_with_an_unknown_cause():
    held = {"ANT": {"df": _frame(_N + 5), "risk_metrics": {"beta": None}}}
    a = yc.assess(held, _port(("ANT", 8.0)))
    assert a["beta_unmeasured"] == [{"ticker": "ANT", "returns": None}]
    held = {"ANT": {"df": _frame(_N + 5)}}          # no risk_metrics at all: the pool skips it too
    assert yc.assess(held, _port(("ANT", 8.0)))["beta_unmeasured"] == [{"ticker": "ANT", "returns": None}]


def test_assess_on_unusable_inputs_is_none_never_raises():
    assert yc.assess(None, _port(("ANT", 8.0))) is None
    assert yc.assess({}, None) is None
    assert yc.assess({}, pd.DataFrame()) is None
    assert yc.assess(_held(ANT=_frame(10)), pd.DataFrame({"x": [1]})) is None


# ═════════════════════ arming invariant ════════════════════════════════════════════
def _spy_frames():
    short = pd.DataFrame({"Close": [100.0] * (RISK_OFF_TREND_MA - 5)})
    below = pd.DataFrame({"Close": [200.0 - i for i in range(RISK_OFF_TREND_MA + 10)]})
    above = pd.DataFrame({"Close": [100.0 + i for i in range(RISK_OFF_TREND_MA + 10)]})
    return [None, short, below, above]


_FRAGS = [None, {}, {"severity": "calm"}, {"severity": "caution"}, {"severity": "fragile"},
          {"severity": None}, "junk"]
_VIXES = [None, 14.0, RISK_OFF_VIX_LEVEL - 0.1, RISK_OFF_VIX_LEVEL, RISK_OFF_VIX_LEVEL + 15.0,
          float("nan")]


def test_derisk_armed_equals_a_non_empty_pool_on_the_whole_grid():
    beta = RISK_OFF_NAME_MIN_BETA + 0.5
    port = _port(("QQQ", 20.0))
    held = {"QQQ": {"risk_metrics": {"beta": beta}, "atr": 2.0}}
    seen = set()
    for frag in _FRAGS:
        for spy in _spy_frames():
            for vix in _VIXES:
                try:
                    pool = exit_advisor.assess_risk_off_derisk(
                        port, held, fragility=frag, spy_trend_df=spy, vix_level=vix)
                except Exception:
                    continue      # a non-dict fragility raises in the pool itself; not a grid point
                armed = yc.derisk_armed(frag, spy, vix)
                assert armed is bool(pool), (frag, spy is None, vix)
                seen.add(armed)
    assert seen == {True, False}


def test_derisk_armed_reads_the_regime_through_regime_read():
    below = _spy_frames()[2]
    assert regime_read.read_regime(below, None)["state"] == "risk_off"
    assert yc.derisk_armed({"severity": "caution"}, below, None) is True
    assert yc.derisk_armed({"severity": "calm"}, below, None) is False
    assert yc.derisk_armed(None, below, None) is False
    assert yc.derisk_armed({"severity": "fragile"}, None, None) is False


# ═════════════════════ wording ═════════════════════════════════════════════════════
_A1 = {"det_unassessed": [{"ticker": "ANT", "bars": 11}],
       "beta_unmeasured": [{"ticker": "ANT", "returns": 10}]}
_A2 = {"det_unassessed": [{"ticker": "ANT", "bars": 11}, {"ticker": "XYZ", "bars": 30}],
       "beta_unmeasured": [{"ticker": "ANT", "returns": 10}, {"ticker": "XYZ", "returns": 29}]}
_NONE = {"det_unassessed": [], "beta_unmeasured": []}


def test_email_one_name_is_the_plan_wording():
    lines = yc.email_lines(_A1, True)
    assert lines == [
        "ANT: 11 sessions of price history, fewer than the 50 the deterioration exit check "
        "needs, so no trend-break or lagging-the-market exit can fire on it yet.",
        "Not ranked for today's de-risk trim: ANT (10 daily returns; a beta needs 20). "
        "Review it yourself alongside the de-risk cards.",
    ]


def test_email_several_names_pluralise():
    lines = yc.email_lines(_A2, True)
    assert lines[0] == (
        "ANT (11 sessions), XYZ (30 sessions): fewer than the 50 sessions the deterioration "
        "exit check needs, so no trend-break or lagging-the-market exit can fire on them yet.")
    assert lines[1] == (
        "Not ranked for today's de-risk trim: ANT (10 daily returns; a beta needs 20), "
        "XYZ (29 daily returns; a beta needs 20). "
        "Review them yourself alongside the de-risk cards.")


def test_one_session_and_one_return_use_the_singular():
    a = {"det_unassessed": [{"ticker": "ANT", "bars": 1}],
         "beta_unmeasured": [{"ticker": "ANT", "returns": 1}]}
    lines = yc.email_lines(a, True)
    assert lines[0].startswith("ANT: 1 session of price history,")
    assert "ANT (1 daily return; a beta needs 20)" in lines[1]


def test_unknown_cause_variant():
    a = {"det_unassessed": [], "beta_unmeasured": [{"ticker": "ANT", "returns": None}]}
    assert yc.risk_off_unranked_text(a, True) == (
        "Not ranked for today's de-risk trim: ANT (its beta couldn't be measured). "
        "Review it yourself alongside the de-risk cards.")


def test_unranked_line_only_when_armed_and_someone_is_unranked():
    assert yc.risk_off_unranked_text(_A1, False) is None
    assert yc.risk_off_unranked_text(_A1, True).startswith("Not ranked for today's de-risk trim: ANT")
    assert yc.risk_off_unranked_text({"det_unassessed": _A1["det_unassessed"], "beta_unmeasured": []}, True) is None
    assert yc.risk_off_unranked_text(None, True) is None
    # not armed: the email still carries the deterioration line, never the unranked one
    assert len(yc.email_lines(_A1, False)) == 1
    assert yc.email_lines(_NONE, True) == []
    assert yc.email_lines(None, True) == []


def test_a_name_whose_average_could_not_be_computed_does_not_claim_a_short_history():
    a = {"det_unassessed": [{"ticker": "ANT", "bars": _N + 3}], "beta_unmeasured": []}
    (line,) = yc.email_lines(a, False)
    assert "fewer than" not in line and "sessions of price history" not in line
    assert line.startswith("ANT: its 50-session average couldn't be computed")


def test_log_line_forms():
    assert yc.log_line(_A1) == ("young coverage: deterioration_unassessed=ANT(11/50) "
                                "beta_unmeasured=ANT(10/20)")
    assert yc.log_line(_NONE) == "young coverage: none"
    assert yc.log_line({"det_unassessed": [{"ticker": "ANT", "bars": 11}],
                        "beta_unmeasured": []}) == "young coverage: deterioration_unassessed=ANT(11/50)"
    assert yc.log_line({"det_unassessed": [], "beta_unmeasured": [{"ticker": "ANT", "returns": None}]}) \
        == "young coverage: beta_unmeasured=ANT(?/20)"
    assert yc.log_line(None) == "young coverage: not checked"


def test_no_dollar_sign_no_markup_in_any_text():
    for text in yc.email_lines(_A2, True) + [yc.log_line(_A2)]:
        assert "$" not in text and "**" not in text and "<" not in text


def test_counts_come_from_constants_not_literals():
    src = (ROOT / "stock_analyzer" / "young_coverage.py").read_text(encoding="utf-8")
    for name in ("DETERIORATION_TREND_MA", "BETA_MIN_RETURNS"):
        assert name in src
    tree = ast.parse(src)
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) \
                and not isinstance(n.value, bool):
            assert n.value in (0, 1), f"unexpected number literal {n.value}"


# ═════════════════════ time context: no clock, no calendar ═════════════════════════
def test_a_saturday_visit_does_not_change_the_bar_count(monkeypatch):
    # Opus C5 review note 8: the module reads no clock, so this patch is belt-and-braces;
    # the real guard is test_module_never_reads_a_clock below. The count comes only from
    # the frame: Home (which may hold today's partial bar) and the 08:00 email can differ
    # by one, each true for its own data.
    port = _port(("ANT", 8.0))
    held = _held(ANT=_frame(11))
    weekday = yc.assess(held, port)

    class _Sat(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 5, 11, 0, tzinfo=tz)       # a Saturday

    monkeypatch.setattr(market_time, "now_et", lambda: _Sat.now())
    monkeypatch.setattr(market_time, "today_et", lambda: date(2026, 12, 5))
    assert yc.assess(held, port) == weekday == {"det_unassessed": [{"ticker": "ANT", "bars": 11}],
                                                "beta_unmeasured": []}


def test_module_never_reads_a_clock():
    src = (ROOT / "stock_analyzer" / "young_coverage.py").read_text(encoding="utf-8")
    for token in ("datetime", "date.today", "now_et", "today_et", "time.time", "utcnow"):
        assert token not in src, token


# ═════════════════════ Brief: risk_off_unranked ════════════════════════════════════
def _brief(**kw):
    held = {"AAA": {"df": _frame(11), "risk_metrics": {"beta": None}}}
    args = dict(port_df=make_port_df([{"ticker": "AAA", "weight": 10.0, "sector": "Tech",
                                        "shares": 10, "price": 100.0, "score": 70.0}]),
                alert_list=[], risk_recs=[], news_items=[], macro_events=[], held_data=held,
                scanner_results=None, portfolio_value=100_000.0, today=date(2026, 12, 3),
                market_context={"tone": "bull"})
    args.update(kw)
    return dbr.build_daily_briefing(**args)


def test_brief_key_is_text_when_armed_and_a_name_is_unranked():
    b = _brief(fragility={"severity": "caution"}, vix_level=RISK_OFF_VIX_LEVEL + 10)
    assert b["risk_off_unranked"] == (
        "Not ranked for today's de-risk trim: AAA (10 daily returns; a beta needs 20). "
        "Review it yourself alongside the de-risk cards.")


def test_brief_key_is_none_when_not_armed_or_nobody_is_unranked():
    assert _brief(fragility={"severity": "calm"}, vix_level=RISK_OFF_VIX_LEVEL + 10)["risk_off_unranked"] is None
    assert _brief(fragility=None, vix_level=RISK_OFF_VIX_LEVEL + 10)["risk_off_unranked"] is None
    assert _brief(fragility={"severity": "caution"}, vix_level=14.0)["risk_off_unranked"] is None
    ranked = {"AAA": {"df": _frame(60), "risk_metrics": {"beta": RISK_OFF_NAME_MIN_BETA + 1}}}
    b = _brief(held_data=ranked, fragility={"severity": "caution"}, vix_level=RISK_OFF_VIX_LEVEL + 10)
    assert b["risk_off_unranked"] is None


def test_brief_does_not_change_its_act_today_for_the_new_key():
    # no qualifying name (beta None), so arming adds no card: Act Today is the same armed or not
    on = _brief(fragility={"severity": "caution"}, vix_level=RISK_OFF_VIX_LEVEL + 10)
    off = _brief(fragility={"severity": "caution"}, vix_level=14.0)
    assert on["act_today"] == off["act_today"]


# ═════════════════════ wiring: AST pins at both ends ═══════════════════════════════
def _func(path, name):
    tree = shared_tree(path)
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def test_brief_produces_the_key_through_the_module():
    fn = _func(ROOT / "stock_analyzer" / "daily_briefing.py", "build_daily_briefing")
    text = ast.unparse(fn)
    assert "'risk_off_unranked'" in text
    assert "young_coverage.risk_off_unranked_text(" in text
    assert "young_coverage.derisk_armed(fragility, spy_trend_df, vix_level)" in text
    assert "young_coverage.assess(held_data, port_df)" in text


def test_home_renders_the_key_as_a_caption_with_the_shield_prefix():
    i = _APP.index("_ro_unr = _get_or_offline(_daily_brief, \"risk_off_unranked\")")
    block = _APP[i:i + 400]
    assert "st.caption(" in block and "🛡️ " in block
    # never raw HTML: the sink is st.caption (markdown, plain text), not unsafe_allow_html
    assert "unsafe_allow_html" not in block
    # under Act Today: before the header's empty / calm branches
    assert i < _APP.index("✅ Nothing to act on — you're set for today.")
    assert i > _APP.index("_sc_items = sell_check_notice.items(_daily_brief, owned=_wh_owned)")


def test_engine_payload_carries_young_coverage_and_the_armed_flag():
    fn = _func(ROOT / "stock_analyzer" / "headless_alert_engine.py", "compute_protective_alerts")
    ret = [n for n in ast.walk(fn) if isinstance(n, ast.Return) and isinstance(n.value, ast.Dict)
           and any(isinstance(k, ast.Constant) and k.value == "risk_off_unchecked"
                   for k in n.value.keys)][0]
    keys = {k.value for k in ret.value.keys if isinstance(k, ast.Constant)}
    assert {"young_coverage", "young_coverage_armed"} <= keys
    text = ast.unparse(fn)
    assert "young_coverage.assess(port_df, " not in text      # the arg order is (held_data, port_df)
    assert "young_coverage.assess(held_data, port_df)" in text
    assert "young_coverage.derisk_armed(fragility, spy_1y, vix)" in text


def _leaf_statements_mentioning(fn, needle):
    out = []
    for n in ast.walk(fn):
        if isinstance(n, (ast.If, ast.For, ast.While, ast.Try, ast.With, ast.FunctionDef)):
            continue
        if isinstance(n, ast.stmt) and needle in ast.unparse(n):
            out.append(n)
    return out


def test_premarket_young_lines_reach_only_the_footer_and_the_log():
    fn = _func(ROOT / "cron_runner.py", "_run_premarket")
    leaves = _leaf_statements_mentioning(fn, "young_coverage")
    assert leaves, "the premarket lane must use young_coverage"
    footer = log = 0
    for st_ in leaves:
        text = ast.unparse(st_)
        # never a fingerprint item, a failure, or the send decision
        for bad in ("_footer_items", "failures", "_fp_input", "_nothing_to_send", "lane_failures"):
            assert bad not in text, (bad, text)
        if isinstance(st_, ast.Expr) and isinstance(st_.value, ast.Call):
            f = st_.value.func
            if isinstance(f, ast.Attribute) and f.attr == "extend" \
                    and isinstance(f.value, ast.Name) and f.value.id == "_footer_lines":
                assert "young_coverage.email_lines(" in text
                footer += 1
                continue
            if isinstance(f, ast.Name) and f.id == "_log":
                assert "young_coverage.log_line(" in text
                log += 1
                continue
        assert isinstance(st_, ast.Assign) and all(
            isinstance(t, ast.Name) and t.id.startswith("_young") for t in st_.targets), text
    assert footer == 1 and log == 1


def test_footer_items_and_the_fingerprint_inputs_never_name_the_module():
    fn = _func(ROOT / "cron_runner.py", "_run_premarket")
    for n in ast.walk(fn):
        if isinstance(n, ast.Assign):
            names = [t.id for t in n.targets if isinstance(t, ast.Name)]
            if "_footer_items" in names or "_fp_input" in names:
                assert "young" not in ast.unparse(n.value)


# ═════════════════════ behaviour: a young-only premarket is calm ═══════════════════
NOW = datetime.datetime(2026, 12, 1, 8, 30)
_CALM = {"state": "calm", "trend": "clear", "vix": "clear", "reasons": [],
         "unread": [], "trend_unread_why": None, "vix_value": 16.0}
_COVERAGE = {"state": "full", "expected_session": "2026-11-27", "held_count": 4,
             "fresh_count": 4, "unpriced": [], "cached": [], "behind": [], "not_dated": []}
_BREACH = {"kind": "stop_breach", "ticker": "AAPL", "why": "w"}


def _payload(alerts=(), **extra):
    p = {"alerts": list(alerts), "built_at": "x", "errors": [],
         "held_stops_failed": None, "held_stop_notes": [], "manual_stops_unreadable": False,
         "coverage": dict(_COVERAGE), "deterioration_basis": "full",
         "deterioration_error": None, "risk_off_error": None, "regime_read": _CALM}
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


_YOUNG = {"det_unassessed": [{"ticker": "ANT", "bars": 11}],
          "beta_unmeasured": [{"ticker": "ANT", "returns": 10}]}


def test_a_young_only_premarket_sends_nothing_and_stays_green(monkeypatch, capsys):
    rc, sent, saved, renders, notified = _run_pm(
        monkeypatch, _payload(young_coverage=_YOUNG, young_coverage_armed=True))
    out = capsys.readouterr().out
    assert rc == 0 and notified == []
    assert sent == [] and renders == []
    assert "nothing to act on — no email." in out
    assert "young coverage: deterioration_unassessed=ANT(11/50) beta_unmeasured=ANT(10/20)" in out


def test_young_names_never_change_the_fingerprint(monkeypatch):
    _rc, _s, saved_with, _r, _n = _run_pm(
        monkeypatch, _payload(alerts=[_BREACH], young_coverage=_YOUNG, young_coverage_armed=True))
    _rc, _s, saved_without, _r, _n = _run_pm(monkeypatch, _payload(alerts=[_BREACH]))
    assert saved_with and saved_without
    assert saved_with[0][1] == saved_without[0][1]


def test_the_footer_carries_the_young_lines_when_an_email_goes_for_another_reason(monkeypatch):
    rc, sent, saved, renders, notified = _run_pm(
        monkeypatch, _payload(alerts=[_BREACH], young_coverage=_YOUNG, young_coverage_armed=True))
    assert rc == 0 and len(sent) == 1
    kwargs = renders[0][1]
    foot = kwargs["footer_lines"]
    assert foot == yc.email_lines(_YOUNG, True)
    assert kwargs["footer_tickers"] is None            # not a footer item


def test_not_armed_drops_the_unranked_line_from_the_footer(monkeypatch):
    rc, sent, saved, renders, notified = _run_pm(
        monkeypatch, _payload(alerts=[_BREACH], young_coverage=_YOUNG, young_coverage_armed=False))
    assert renders[0][1]["footer_lines"] == yc.email_lines(_YOUNG, False)
    assert len(renders[0][1]["footer_lines"]) == 1


def test_log_says_none_when_nobody_is_young_and_not_checked_when_assess_failed(monkeypatch, capsys):
    _run_pm(monkeypatch, _payload(young_coverage={"det_unassessed": [], "beta_unmeasured": []},
                                  young_coverage_armed=False))
    assert "young coverage: none" in capsys.readouterr().out
    _run_pm(monkeypatch, _payload(young_coverage=None, young_coverage_armed=False))
    assert "young coverage: not checked" in capsys.readouterr().out


def test_an_older_payload_without_the_key_logs_nothing_and_does_not_fail(monkeypatch, capsys):
    rc, sent, *_rest = _run_pm(monkeypatch, _payload())
    assert rc == 0 and sent == []
    assert "young coverage" not in capsys.readouterr().out


# ═════════════════════ gate-file registration ══════════════════════════════════════
def test_young_coverage_is_a_gate_file():
    import sys
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/young_coverage.py" in p._GATE_FILES


# ═════════════════════ schema bump ═════════════════════════════════════════════════
def test_synth_schema_is_53_and_keeps_the_c4b_clause_under_was_52():
    i = _APP.index("_SYNTH_SCHEMA_VER = ")
    line = _APP[i:_APP.index("\n", i)]
    assert line.startswith("_SYNTH_SCHEMA_VER = 89  # bumped: ")
    assert "risk_off_unranked" in line.split("; was 52:")[0]
    assert "; was 52: the Brief result carries deterioration_basis" in line
    assert "; was 51: the memo bundle carries _concentration_recs" in line

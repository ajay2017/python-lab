"""
Tests for stock_analyzer/debrief_advisor.py — Portfolio Debrief Advisor (F-3
AI Intelligence Layer), now on the period_attribution engine (C7, 2026-10-20):
the weekly retrospective data-package builder (from the engine's `core`
dict + rec/trade frames), prompt formatting, response parsing and the LLM call.

The numbers come from the REAL engine (`period_inputs.compute_period_core`)
over synthetic books built with `tests.test_period_attribution.world`, so the
package is exercised end-to-end, not against hand-written recon dicts.
`build_debrief_package`'s two enrichment blocks (behavioral fingerprint,
decision quality) locally import their helpers at call time, so they are
monkeypatched directly on `stock_analyzer.behavioral_fingerprint` /
`stock_analyzer.decision_quality`. `generate_debrief`'s real Anthropic call
is exercised via a fake `sys.modules["anthropic"]` module.
"""
import sys
import types
from datetime import date, timedelta

import pandas as pd
import pytest

from stock_analyzer import db
from stock_analyzer import debrief_advisor as da
from stock_analyzer import market_time
from stock_analyzer import period_attribution as pa
from stock_analyzer import period_inputs as pi
from stock_analyzer import performance_review as prv
from tests.test_performance_review import _base_kwargs as _review_kwargs
from tests.test_period_attribution import FRI, INT_EV, MON, D, week_world, world

pytestmark = pytest.mark.fast


# ─── fake anthropic module helper ────────────────────────────────────────────

class _FakeBlock:
    type = "text"
    def __init__(self, text):
        self.text = text


class _FakeResponse:
    def __init__(self, text):
        self.content = [_FakeBlock(text)]


class _FakeMessages:
    def __init__(self, response_text=None, raise_exc=None, calls=None):
        self._response_text = response_text
        self._raise_exc = raise_exc
        self._calls = calls

    def create(self, **kwargs):
        if self._calls is not None:
            self._calls.append(kwargs)
        if self._raise_exc is not None:
            raise self._raise_exc
        return _FakeResponse(self._response_text)


class _FakeClient:
    def __init__(self, response_text=None, raise_exc=None, calls=None, **kwargs):
        self.messages = _FakeMessages(response_text, raise_exc, calls)
        self.beta = self   # Sonnet 5.5 (deep / extract default) goes through client.beta.messages


def _install_fake_anthropic(response_text=None, raise_exc=None, calls=None, constructed=None):
    fake_mod = types.ModuleType("anthropic")

    def _ctor(**kwargs):
        if constructed is not None:
            constructed.append(1)
        return _FakeClient(response_text, raise_exc, calls)
    fake_mod.Anthropic = _ctor
    sys.modules["anthropic"] = fake_mod


@pytest.fixture(autouse=True)
def _cleanup_fake_anthropic():
    yield
    sys.modules.pop("anthropic", None)


_RAW = (
    "**What happened**\nFacts text.\n\n"
    "**Decisions you made**\nDecisions text.\n\n"
    "**Patterns this week**\nPatterns text.\n\n"
    "**One thing to watch**\nWatch text."
)


# ─── _pct ──────────────────────────────────────────────────────────────────────

def test_pct_none_returns_na():
    assert da._pct(None) == "N/A"


def test_pct_nan_returns_na():
    assert da._pct(float("nan")) == "N/A"


def test_pct_normal_float_signed_one_decimal():
    assert da._pct(3.14159) == "+3.1%"
    assert da._pct(-2.5) == "-2.5%"


# ─── shape / escape helpers ───────────────────────────────────────────────────

@pytest.mark.parametrize("s0,s1,b,s,expected", [
    (10, 0, 0, 500, "closed"),
    (0, 4, 200, 0, "opened"),
    (0, 0, 200, 180, "round_trip"),
    (0, 0, 0, 0, None),
    (10, 10, 100, 100, "traded"),
    (10, 6, 0, 400, "trimmed"),
    (10, 14, 400, 0, "added"),
    (10, 10, 0, 0, "held"),
    (1e-9, 5, 0, 0, "opened"),     # float noise at the start is not a holding
    (10, 1e-9, 0, 50, "closed"),   # float noise at the end is not a holding
])
def test_shape_classification(s0, s1, b, s, expected):
    assert da.shape(s0, s1, b, s) == expected


def test_escape_md_dollars_escapes_and_is_idempotent():
    assert da.escape_md_dollars("lost $5 and $6") == "lost \\$5 and \\$6"
    once = da.escape_md_dollars("a $5")
    assert da.escape_md_dollars(once) == once
    assert da.escape_md_dollars("already \\$5 and $6") == "already \\$5 and \\$6"
    assert da.escape_md_dollars(None) == ""


def test_method_is_current():
    assert da.method_is_current(2) is True
    assert da.method_is_current(2.0) is True
    assert da.method_is_current(1) is False
    assert da.method_is_current(None) is False
    assert da.method_is_current(float("nan")) is False


# ─── the synthetic week (spec test 1) ─────────────────────────────────────────

SUN = D("2026-10-18")


def _inputs(trades, acct, daily, flows=(), income=()):
    return {
        "trades_df": trades, "account_snapshots_df": acct, "daily_snapshots_df": daily,
        "flows": None if flows is None else list(flows),
        "income_events": None if income is None else list(income),
    }


def _spy(d0, d1, p0=100.0, p1=101.0):
    return {d0: p0, d1: p1}


def _week_core(**kw):
    t, a, dl = week_world()
    inp = _inputs(t, a, dl, flows=[], income=INT_EV)
    for k, v in kw.items():
        inp[k] = v
    spy = {FRI: 100.0, MON: 101.0}
    return pi.compute_period_core(inp, D("2026-10-12"), SUN, spy_prices_by_date=spy,
                                  leverage_limit=2.0), (t, a, dl)


def test_synthetic_week_package():
    core, (t, _a, _dl) = _week_core()
    pkg = da.build_debrief_package(SUN, core, None, t)
    assert pkg["metrics_version"] == 2
    assert pkg["narratable"] is True
    assert pkg["d0"] == "2026-10-09" and pkg["d1"] == "2026-10-12"
    assert pkg["d1_short_of_period_end"] is True
    assert pkg["result_status"] == "ok"
    # equity 1000 -> 885, no flows: -11.5 (real value of account_return on these inputs)
    assert pkg["performance_pct"] == pytest.approx(-11.5)
    assert pkg["spy_pct"] == pytest.approx(1.0)
    assert pkg["alpha_pct"] == pytest.approx(-12.5)
    assert pkg["equity_change"] == pytest.approx(-115)
    assert pkg["dates_agree"] is True
    assert pkg["contributors"] == []
    # the four legs: A held -20, B sold -50, C bought -20, D round trip -20
    allrows = {r["ticker"]: r for r in pkg["detractors"]}
    assert allrows["B"]["pnl"] == pytest.approx(-50) and allrows["B"]["shape"] == "closed"
    # D was bought and sold inside the week: a round trip, NOT a closed
    # position (it was never held going into the week)
    assert pkg["closed_positions"] == ["B"]
    assert da.shape(0.0, 0.0, 100.0, 80.0) == "round_trip"
    assert all(r["pnl"] != pytest.approx(180) for r in pkg["detractors"])
    wf = pkg["waterfall"]
    assert wf["held_through"] == pytest.approx(-20) and wf["sold_leg"] == pytest.approx(-50)
    assert wf["bought_leg"] == pytest.approx(-20) and wf["round_trip"] == pytest.approx(-20)
    assert wf["interest"] == pytest.approx(-5)
    assert wf["unexplained"] == pytest.approx(0, abs=1e-9)


def test_synthetic_week_all_four_legs_and_shapes():
    core, (t, _a, _dl) = _week_core()
    pkg = da.build_debrief_package(SUN, core, None, t)
    # detractors are capped at 3: A(-20), C(-20), D(-20) tie behind B(-50); ties by ticker
    assert [r["ticker"] for r in pkg["detractors"]] == ["B", "A", "C"]
    shapes = {r["ticker"]: r["shape"] for r in pkg["detractors"]}
    assert shapes == {"B": "closed", "A": "held", "C": "opened"}
    # D is the 4th (round trip); verify it via the numbers-behind helper
    behind = da.numbers_behind(pkg, core)
    legs = {l["ticker"]: l for l in behind["legs"]}
    assert legs["D"]["shape"] == "round_trip" and legs["D"]["total"] == pytest.approx(-20)
    assert legs["A"]["shape"] == "held" and legs["C"]["shape"] == "opened"
    assert behind["legs_match"] is True
    assert behind["legs_sum"] == pytest.approx(behind["pos_total"])


def test_held_name_carries_price_pct_other_shapes_do_not():
    core, (t, _a, _dl) = _week_core()
    pkg = da.build_debrief_package(SUN, core, None, t)
    a = next(r for r in pkg["detractors"] if r["ticker"] == "A")
    assert a["price_pct"] == pytest.approx((98 / 100 - 1) * 100)
    assert next(r for r in pkg["detractors"] if r["ticker"] == "B")["price_pct"] is None


# ─── agreement with Reports (spec test 2) ─────────────────────────────────────

def test_package_agrees_with_reports_account_return_and_recon():
    t, a, dl = week_world()
    spy = {FRI: 100.0, MON: 101.0}
    inp = _inputs(t, a, dl, flows=[], income=INT_EV)
    core = pi.compute_period_core(inp, D("2026-10-12"), SUN, spy_prices_by_date=spy,
                                  leverage_limit=2.0)
    pkg = da.build_debrief_package(SUN, core, None, t)
    direct = pa.reconcile_period(
        period_start=D("2026-10-12"), period_end=SUN, trades_df=t, account_snapshots_df=a,
        daily_snapshots_df=dl, flows=[], income_events=INT_EV, historical_closes=None)
    assert core["recon"] == direct
    assert pkg["equity_change"] == direct["equity_change"]
    kw = _review_kwargs(today=D("2026-10-19"), account_snapshots_df=a,
                        account_return_snapshots_df=a, account_flows_rows=[],
                        spy_prices_by_date=spy)
    ar = prv.build_review(period_start=D("2026-10-12"), period_end=SUN, **kw)["account_return"]
    assert ar["status"] == "ok"
    assert pkg["performance_pct"] == ar["return_pct"]
    assert pkg["spy_pct"] == ar["spy_return_pct"]


# ─── sentinels (spec test 3) ──────────────────────────────────────────────────

def _fake_client_never_called():
    constructed, calls = [], []
    _install_fake_anthropic(_RAW, calls=calls, constructed=constructed)
    return constructed, calls


def test_core_none_is_not_narratable_and_generate_never_calls_client():
    constructed, calls = _fake_client_never_called()
    pkg = da.build_debrief_package(SUN, None, None, None)
    assert pkg["narratable"] is False and pkg["result_status"] == "offline"
    assert da.generate_debrief(pkg, api_key="k") is None
    assert not constructed and not calls


def test_trades_none_is_not_narratable_and_generate_never_calls_client():
    constructed, calls = _fake_client_never_called()
    _t, a, dl = week_world()
    core = pi.compute_period_core(_inputs(None, a, dl, flows=[], income=INT_EV), D("2026-10-12"), SUN,
                                  spy_prices_by_date=None, leverage_limit=2.0)
    pkg = da.build_debrief_package(SUN, core, None, None)
    assert pkg["narratable"] is False
    assert da.generate_debrief(pkg, api_key="k") is None
    assert not constructed and not calls


def test_pre_coverage_week_is_still_narrated_without_a_headline_number():
    t, a, dl = week_world()
    a2 = a[a["snapshot_date"] != FRI.isoformat()]   # no valid start record
    core = pi.compute_period_core(_inputs(t, a2, dl, flows=[], income=INT_EV), D("2026-10-12"), SUN,
                                  spy_prices_by_date={FRI: 100.0, MON: 101.0}, leverage_limit=2.0)
    pkg = da.build_debrief_package(SUN, core, None, t)
    assert pkg["narratable"] is True and pkg["result_status"] == "pre_coverage"
    assert pkg["performance_pct"] is None and pkg["spy_pct"] is None and pkg["alpha_pct"] is None
    assert pkg["result_reason"] == pa.pre_coverage_reason_text(core["recon"])
    assert pkg["equity_change"] is None
    # holdings-only contributors/detractors are still there
    assert pkg["detractors"]
    prompt = da._format_prompt(pkg)
    assert "Account result: unknown" in prompt and pkg["result_reason"] in prompt
    assert "Account change:" not in prompt and "SPY over the same dates" not in prompt


def test_flows_none_makes_account_return_offline_but_contributors_remain():
    t, a, dl = week_world()
    core = pi.compute_period_core(_inputs(t, a, dl, flows=None, income=INT_EV), D("2026-10-12"), SUN,
                                  spy_prices_by_date={FRI: 100.0, MON: 101.0}, leverage_limit=2.0)
    pkg = da.build_debrief_package(SUN, core, None, t)
    assert core["account_return"]["status"] == "offline"
    assert pkg["performance_pct"] is None
    assert pkg["narratable"] is True and pkg["detractors"]


def test_income_none_makes_interest_unknown():
    t, a, dl = week_world()
    core = pi.compute_period_core(_inputs(t, a, dl, flows=[], income=None), D("2026-10-12"), SUN,
                                  spy_prices_by_date={FRI: 100.0, MON: 101.0}, leverage_limit=2.0)
    pkg = da.build_debrief_package(SUN, core, None, t)
    wf = pkg["waterfall"]
    assert wf["interest"] is None and wf["dividends"] is None and wf["fees"] is None
    assert "Margin interest posted: unknown" in da._format_prompt(pkg)


def test_spy_missing_d1_withholds_spy_and_alpha_and_marks_pending():
    t, a, dl = week_world()
    core = pi.compute_period_core(_inputs(t, a, dl, flows=[], income=INT_EV), D("2026-10-12"), SUN,
                                  spy_prices_by_date={FRI: 100.0}, leverage_limit=2.0)
    pkg = da.build_debrief_package(SUN, core, None, t)
    assert pkg["spy_pct"] is None and pkg["alpha_pct"] is None and pkg["spy_pending"] is True
    assert pkg["performance_pct"] == pytest.approx(-11.5)
    assert "not posted yet" in da._format_prompt(pkg)


def test_dates_disagree_withholds_dollar_change_keeps_percent():
    core, (t, _a, _dl) = _week_core()
    core["account_return"] = dict(core["account_return"], d1=D("2026-10-09"))
    pkg = da.build_debrief_package(SUN, core, None, t)
    assert pkg["dates_agree"] is False
    assert pkg["equity_change"] is None and pkg["equity_start"] is None
    assert pkg["performance_pct"] == pytest.approx(-11.5)
    prompt = da._format_prompt(pkg)
    assert "Account change: -11.5%" in prompt and "($" not in prompt.split("Account change:")[1].splitlines()[0]


def test_nan_spy_close_on_d1_reads_as_pending_never_a_return():
    """A NaN close is dropped by spy_closes_by_date, so d1 is missing from the SPY map and the
    package shows SPY as not posted yet -- never a NaN return or a stale-reuse +0.00%."""
    t, a, dl = week_world()
    hist = pd.DataFrame({"Close": [100.0, float("nan")]}, index=pd.to_datetime(["2026-10-09", "2026-10-12"]))
    spy = pi.spy_closes_by_date(hist)
    assert spy == {FRI: 100.0}
    core = pi.compute_period_core(_inputs(t, a, dl, flows=[], income=INT_EV), D("2026-10-12"), SUN,
                                  spy_prices_by_date=spy, leverage_limit=2.0)
    pkg = da.build_debrief_package(SUN, core, None, t)
    assert pkg["spy_pct"] is None and pkg["alpha_pct"] is None and pkg["spy_pending"] is True


def test_pre_coverage_secondary_figure_is_never_promoted_to_the_headline():
    t, a, dl = week_world()
    core = pi.compute_period_core(_inputs(t, a, dl, flows=[], income=INT_EV), D("2026-10-12"), SUN,
                                  spy_prices_by_date={FRI: 100.0, MON: 101.0}, leverage_limit=2.0)
    core["recon"] = dict(core["recon"], status="pre_coverage", pre_coverage_reason="no_start_record")
    core["account_return"] = {"status": "pre_coverage", "earliest_valid_date": D("2026-10-01"),
                              "secondary": {"d0": D("2026-10-01"), "d1": D("2026-10-12"),
                                            "return_pct": 7.7, "spy_return_pct": 3.3,
                                            "max_leverage": 2.0, "spy_d1_price_pending": False}}
    pkg = da.build_debrief_package(SUN, core, None, t)
    assert pkg["performance_pct"] is None and pkg["spy_pct"] is None and pkg["alpha_pct"] is None
    assert pkg["max_leverage"] is None and pkg["return_d0"] is None
    prompt = da._format_prompt(pkg)
    assert "7.7" not in prompt and "3.3" not in prompt
    assert "Position P&L (account result unknown):" in prompt
    assert "Where the account change came from" not in prompt


def test_known_result_keeps_the_waterfall_title_and_the_returns_own_dates():
    core, (t, _a, _dl) = _week_core()
    pkg = da.build_debrief_package(SUN, core, None, t)
    prompt = da._format_prompt(pkg)
    assert "Where the account change came from:" in prompt
    assert pkg["return_d0"] == "2026-10-09" and pkg["return_d1"] == "2026-10-12"


def test_percent_label_uses_account_returns_dates_when_they_differ_from_the_recon():
    core, (t, _a, _dl) = _week_core()
    core["account_return"] = dict(core["account_return"], d0=D("2026-10-02"), d1=D("2026-10-09"))
    pkg = da.build_debrief_package(SUN, core, None, t)
    assert pkg["dates_agree"] is False
    prompt = da._format_prompt(pkg)
    assert "Account change measured 2026-10-02 close to 2026-10-09 close" in prompt


def test_leverage_line_uses_reports_endpoint_figure_and_only_above_one_x():
    core, (t, _a, _dl) = _week_core()
    pkg = da.build_debrief_package(SUN, core, None, t)
    assert pkg["max_leverage"] == core["account_return"]["max_leverage"]
    assert f"Leverage: up to {pkg['max_leverage']:.1f}x at the week's endpoints" in da._format_prompt(pkg)
    pkg["max_leverage"] = 1.0
    assert "Leverage:" not in da._format_prompt(pkg)


# ─── unknown-result reason branches / signal window ───────────────────────────

def test_unknown_reason_flows_unreadable():
    t, a, dl = week_world()
    core = pi.compute_period_core(_inputs(t, a, dl, flows=None, income=INT_EV), D("2026-10-12"), SUN,
                                  spy_prices_by_date=None, leverage_limit=2.0)
    assert core["recon"]["status"] != "pre_coverage"
    pkg = da.build_debrief_package(SUN, core, None, t)
    assert "deposit/withdrawal history couldn't be read" in pkg["result_reason"]
    assert "deposit/withdrawal history couldn't be read" in da._format_prompt(pkg)


def test_unknown_reason_pre_coverage_recon_uses_the_engine_text():
    r = {"status": "pre_coverage", "pre_coverage_reason": "no_start_record", "d0": D("2026-10-09")}
    assert da.unknown_result_reason(r, {"status": "pre_coverage"}) == pa.pre_coverage_reason_text(r)


def test_unknown_reason_account_return_uncomputable_while_recon_ok():
    msg = da.unknown_result_reason({"status": "ok"}, {"status": "pre_coverage", "secondary": None})
    assert "return couldn't be computed" in msg


def test_unknown_reason_generic_fallback_last():
    assert "couldn't be measured" in da.unknown_result_reason({"status": "ok"}, {"status": "ok"})
    assert "couldn't be measured" in da.unknown_result_reason(None, None)


def test_unknown_reason_offline_takes_precedence_over_pre_coverage_recon():
    r = {"status": "pre_coverage", "pre_coverage_reason": "no_start_record"}
    assert "deposit/withdrawal" in da.unknown_result_reason(r, {"status": "offline"})


def test_signal_days_back_reaches_the_weeks_first_day():
    ws = D("2026-07-20")
    assert da.signal_days_back(D("2026-07-26"), ws) == 7     # Sunday run
    assert da.signal_days_back(D("2026-07-24"), ws) == 5     # Friday click
    assert da.signal_days_back(D("2026-08-01"), ws) == 13    # Saturday retry a week later
    assert da.signal_days_back(D("2026-07-01"), ws) == 1     # never below 1


# ─── unpriced / journal-inconsistent names (spec test 4) ──────────────────────

def test_unmeasured_name_with_a_partial_nonzero_total_is_never_ranked():
    """AAA loses its close on ONE interior day, so the engine leaves that interval out
    (status partial, unpriced) but AAA still carries a partial NON-ZERO per_ticker total.
    Only the `tk in unmeasured` guard keeps it out of the ranked lists -- a vacuous
    fixture (no per_ticker entry, or a zero total) would pass without it."""
    t, a, dl = _generic_world()
    dl2 = dl[~((dl["ticker"] == "AAA") & (dl["snapshot_date"] == "2026-07-22"))]
    spy = {d: 100.0 + i for i, d in enumerate(_DATES)}
    core = pi.compute_period_core(_inputs(t, a, dl2, flows=[], income=[]), D("2026-07-20"),
                                  WEEK_ENDING, spy_prices_by_date=spy, leverage_limit=2.0)
    assert core["recon"]["status"] == "partial"
    assert ("AAA", D("2026-07-22")) in core["recon"]["unpriced"]
    assert abs(core["recon"]["per_ticker"]["AAA"]["total"]) > 1   # a real partial P&L, not 0
    pkg = da.build_debrief_package(WEEK_ENDING, core, None, t)
    assert "AAA" in pkg["unmeasured"]
    assert "AAA" not in [r["ticker"] for r in pkg["contributors"] + pkg["detractors"]]
    # the other legs are untouched (DDD +50 still leads)
    assert pkg["contributors"][0]["ticker"] == "DDD"
    assert "Not measured (P&L not included above): AAA" in da._format_prompt(pkg)


def test_journal_inconsistent_names_are_unmeasured():
    t, a, dl = week_world()
    bad = pd.concat([t, pd.DataFrame([{
        "id": 99, "ticker": "Z", "action": "SELL", "shares": 5, "price": 10,
        "traded_at": "2026-10-12T19:00:00+00:00"}])], ignore_index=True)   # oversell, never bought
    core = pi.compute_period_core(_inputs(bad, a, dl, flows=[], income=INT_EV), D("2026-10-12"), SUN,
                                  spy_prices_by_date=None, leverage_limit=2.0)
    assert core["recon"]["journal_inconsistent"]
    pkg = da.build_debrief_package(SUN, core, None, bad)
    assert "Z" in pkg["unmeasured"]
    assert "Z" not in [r["ticker"] for r in pkg["contributors"] + pkg["detractors"]]


# ─── generic week fixture: contributors / detractors / ties (spec test 5) ─────

WEEK_ENDING = date(2026, 7, 26)  # Mon 07-20 .. Sun 07-26; d0 = Fri 07-17
_DATES = [D("2026-07-17"), D("2026-07-20"), D("2026-07-21"), D("2026-07-22"),
          D("2026-07-23"), D("2026-07-24")]


def _generic_closes():
    path = {
        "AAA": [100, 101, 102, 103, 104, 105],      # +50
        "DDD": [50, 51, 52, 53, 54, 55],            # +50  (ties AAA)
        "FFF": [50, 50.4, 50.8, 51.2, 51.6, 52],    # +20
        "GGG": [50, 50.1, 50.2, 50.3, 50.4, 50.5],  # +5
        "BBB": [200, 196, 192, 188, 184, 180],      # -100
        "EEE": [50, 49.4, 48.8, 48.2, 47.6, 47],    # -30
        "HHH": [50, 49.8, 49.6, 49.4, 49.2, 49],    # -10
        "III": [50, 49.9, 49.8, 49.7, 49.6, 49.5],  # -5
        "CCC": [30, 30, 30, 30, 30, 30],
    }
    closes = {}
    for i, d in enumerate(_DATES):
        closes[d] = {t: v[i] for t, v in path.items()}
    # CCC is sold on 07-22 -> not held (no close needed) from 07-22 on
    for d in _DATES[3:]:
        del closes[d]["CCC"]
    return closes


def _generic_world():
    init = [("AAA", 10, 100), ("DDD", 10, 50), ("FFF", 10, 50), ("GGG", 10, 50), ("BBB", 5, 200),
            ("EEE", 10, 50), ("HHH", 10, 50), ("III", 10, 50), ("CCC", 8, 30)]
    steps = {_DATES[0]: {"cash": 3000.0},
             D("2026-07-22"): {"trades": [("CCC", "SELL", 8, 31)]}}
    return world(init, steps, _generic_closes(), init_date=D("2026-07-01"))


def _generic_core(flows=(), income=()):
    t, a, dl = _generic_world()
    spy = {d: 100.0 + i for i, d in enumerate(_DATES)}
    core = pi.compute_period_core(_inputs(t, a, dl, flows=flows, income=income),
                                  D("2026-07-20"), WEEK_ENDING, spy_prices_by_date=spy,
                                  leverage_limit=2.0)
    return core, t


_MISSING = object()


def _generic_pkg(recs_df=_MISSING, trades_extra=None, **kw):
    # default = a SUPPLIED empty frame (a genuinely quiet week); pass recs_df=None
    # explicitly for the unreadable case (DebRecs)
    if recs_df is _MISSING:
        recs_df = pd.DataFrame()
    core, t = _generic_core()
    tr = t if trades_extra is None else pd.concat([t, pd.DataFrame(trades_extra)], ignore_index=True)
    return da.build_debrief_package(WEEK_ENDING, core, recs_df, tr, **kw)


def test_generic_week_is_clean_ok():
    core, _t = _generic_core()
    assert core["recon"]["status"] == "ok" and core["recon"]["d0"] == date(2026, 7, 17)
    assert core["recon"]["d1"] == date(2026, 7, 24)


def test_contributors_sorted_descending_capped_at_3_with_deterministic_tie_break():
    pkg = _generic_pkg()
    # AAA and DDD both +50 -> alphabetical; then FFF +20; CCC (+8) / GGG (+5) fall off the cap
    assert [c["ticker"] for c in pkg["contributors"]] == ["AAA", "DDD", "FFF"]


def test_tie_break_is_stable_across_repeated_builds():
    first = [c["ticker"] for c in _generic_pkg()["contributors"]]
    for _ in range(3):
        assert [c["ticker"] for c in _generic_pkg()["contributors"]] == first


def test_detractors_sorted_ascending_most_negative_first_capped_at_3():
    pkg = _generic_pkg()
    assert [d["ticker"] for d in pkg["detractors"]] == ["BBB", "EEE", "HHH"]


def test_closed_position_is_listed_and_may_appear_with_its_real_move():
    pkg = _generic_pkg()
    assert pkg["closed_positions"] == ["CCC"]
    # CCC's real +$8 sold leg is a real number, not a -100% artifact; it just didn't make the top 3
    behind = da.numbers_behind(pkg, _generic_core()[0])
    ccc = next(l for l in behind["legs"] if l["ticker"] == "CCC")
    assert ccc["shape"] == "closed" and ccc["total"] == pytest.approx(8)


# ─── recs (ported) ────────────────────────────────────────────────────────────

def test_recs_surfaced_dedup_times_surfaced_and_dominant_verdict():
    recs_df = pd.DataFrame([
        {"ticker": "AAA", "rec_date": "2026-07-20", "rec_type": "new_pick", "verdict": "Confirmed"},
        {"ticker": "AAA", "rec_date": "2026-07-22", "rec_type": "new_pick", "verdict": "Confirmed"},
        {"ticker": "AAA", "rec_date": "2026-07-23", "rec_type": "new_pick", "verdict": "Weakening"},
    ])
    package = _generic_pkg(recs_df)
    entry = next(r for r in package["recs_surfaced"] if r["ticker"] == "AAA")
    assert entry["times_surfaced"] == 3
    assert entry["verdict"] == "Confirmed"


def test_recs_surfaced_acted_flag_from_trades():
    recs_df = pd.DataFrame([
        {"ticker": "AAA", "rec_date": "2026-07-20", "rec_type": "new_pick", "verdict": "Confirmed"},
        {"ticker": "DDD", "rec_date": "2026-07-20", "rec_type": "new_pick", "verdict": "Confirmed"},
    ])
    package = _generic_pkg(recs_df, trades_extra=[
        {"ticker": "AAA", "action": "BUY", "traded_at": "2026-07-21T14:00:00+00:00"}])
    aaa = next(r for r in package["recs_surfaced"] if r["ticker"] == "AAA")
    ddd = next(r for r in package["recs_surfaced"] if r["ticker"] == "DDD")
    assert aaa["acted"] is True
    assert ddd["acted"] is False
    assert [r["ticker"] for r in package["signals_ignored"]] == ["DDD"]


def test_recs_surfaced_acted_excludes_fill_before_week_start_et():
    """A fill whose raw UTC timestamp date-slices to week_start's own date but whose
    ET wall-clock time is the PRIOR evening (Sunday 23:30 ET) must NOT count."""
    recs_df = pd.DataFrame([
        {"ticker": "DDD", "rec_date": "2026-07-20", "rec_type": "new_pick", "verdict": "Confirmed"},
    ])
    package = _generic_pkg(recs_df, trades_extra=[
        {"ticker": "DDD", "action": "BUY", "traded_at": "2026-07-20T03:30:00+00:00"}])
    ddd = next(r for r in package["recs_surfaced"] if r["ticker"] == "DDD")
    assert ddd["acted"] is False


def test_end_week_pct_is_the_price_move_and_none_for_closed_position():
    recs_df = pd.DataFrame([
        {"ticker": "CCC", "rec_date": "2026-07-20", "rec_type": "new_pick", "verdict": "Confirmed"},
        {"ticker": "AAA", "rec_date": "2026-07-20", "rec_type": "new_pick", "verdict": "Confirmed"},
        {"ticker": "ZZZ", "rec_date": "2026-07-20", "rec_type": "new_pick", "verdict": "Confirmed"},
    ])
    package = _generic_pkg(recs_df)
    by = {r["ticker"]: r for r in package["recs_surfaced"]}
    assert by["CCC"]["end_week_pct"] is None            # closed: never a -100% artifact
    assert by["AAA"]["end_week_pct"] == pytest.approx(5.0)   # 100 -> 105 price, not position value
    assert by["ZZZ"]["end_week_pct"] is None            # not held, not traded: unknown, never 0


def test_rec_type_filtered_to_new_pick_and_add_winner():
    recs_df = pd.DataFrame([
        {"ticker": "AAA", "rec_date": "2026-07-20", "rec_type": "new_pick", "verdict": "Confirmed"},
        {"ticker": "DDD", "rec_date": "2026-07-20", "rec_type": "buy_candidate", "verdict": "Confirmed"},
    ])
    package = _generic_pkg(recs_df)
    tickers = [r["ticker"] for r in package["recs_surfaced"]]
    assert "AAA" in tickers
    assert "DDD" not in tickers


# ─── entry calls on the shared rule (acted-rule C3b) ─────────────────────────

def _call(ticker, rec_date, rec_type="new_pick", **kw):
    row = {"ticker": ticker, "rec_date": rec_date, "rec_type": rec_type,
           "verdict": "Confirmed"}
    row.update(kw)
    return row


def test_enter_now_is_listed_and_buy_candidate_is_not():
    pkg = _generic_pkg(pd.DataFrame([
        _call("AAA", "2026-07-20", "enter_now"),
        _call("DDD", "2026-07-20", "buy_candidate"),
        _call("FFF", "2026-07-20", "overflow_pick")]))
    assert [r["ticker"] for r in pkg["recs_surfaced"]] == ["AAA"]
    assert pkg["recs_surfaced"][0]["rec_types"] == ["enter_now"]


def test_a_sell_of_the_name_never_credits_a_call_ccc_not_acted():
    # CCC is SOLD on 07-22 in the generic world; a sell is not a buy of the call
    pkg = _generic_pkg(pd.DataFrame([_call("CCC", "2026-07-20")]))
    ccc = pkg["recs_surfaced"][0]
    assert ccc["status"] == "not_acted" and ccc["acted"] is False
    assert [r["ticker"] for r in pkg["signals_ignored"]] == ["CCC"]
    assert pkg["entry_follow"]["share_pct"] == 0


def test_a_call_still_inside_its_window_is_open_and_not_a_signal_ignored():
    # Fri 07-24 call: its window (2 sessions) ends Tue 07-28, past the week's end
    pkg = _generic_pkg(pd.DataFrame([_call("DDD", "2026-07-24")]))
    ddd = pkg["recs_surfaced"][0]
    assert ddd["status"] == "still_open" and ddd["acted"] is False
    assert pkg["signals_ignored"] == []
    assert pkg["entry_follow"]["n_still_open"] == 1 and pkg["entry_follow"]["share_pct"] is None


def test_a_prior_week_open_call_is_carried_over_and_counted_in_the_share():
    # Fri 07-17 call, window ends Tue 07-21, BUY Tue 07-21: still open at last
    # Sunday, acted by this week's end -> carried over, counted (UD-1)
    pkg = _generic_pkg(
        pd.DataFrame([_call("AAA", "2026-07-17"), _call("DDD", "2026-07-21")]),
        trades_extra=[{"ticker": "AAA", "action": "BUY",
                       "traded_at": "2026-07-21T14:00:00+00:00"}])
    assert [r["ticker"] for r in pkg["entry_carried_over"]] == ["AAA"]
    assert pkg["entry_carried_over"][0]["status"] == "acted"
    assert pkg["entry_follow"]["n_carried"] == 1 and pkg["entry_follow"]["n_acted"] == 1
    assert [r["ticker"] for r in pkg["recs_surfaced"]] == ["DDD"]     # this week's call only
    assert pkg["entry_window_days"] == 2 and pkg["entry_judge_state"] == "ok"
    assert pkg["acted_rule_version"] == 2


def test_module_failure_reads_as_unavailable_never_a_quiet_week(monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr("stock_analyzer.debrief_entry_calls.weekly_entry_calls", _boom)
    pkg = _generic_pkg(_one_rec())
    assert pkg["recs_status"] == "unavailable" and pkg["recs_surfaced"] == []
    assert pkg["entry_follow"] is None and pkg["entry_error"] == "RuntimeError"
    assert da.RECS_UNAVAILABLE_PROMPT_LINE in da._format_prompt(pkg)
    # the read worked, so the note must not blame the database
    assert da.recs_unavailable_note(pkg) == da.RECS_ENTRY_ERROR_NOTE
    assert "couldn't be loaded" in da.RECS_ENTRY_ERROR_NOTE and "not the database" in da.RECS_ENTRY_ERROR_NOTE


def test_module_failure_on_a_failed_recs_read_never_says_not_the_database(monkeypatch):
    """Double fault: the recs read failed AND the module raised. The note must
    not claim the database was fine."""
    def _boom(*a, **k):
        raise KeyError("boom")
    monkeypatch.setattr("stock_analyzer.debrief_entry_calls.weekly_entry_calls", _boom)
    pkg = _generic_pkg(None, recs_unavailable=True)
    assert pkg["recs_status"] == "unavailable" and pkg["entry_error"] is None
    assert da.recs_unavailable_note(pkg) == da.RECS_UNAVAILABLE_NOTE
    assert "not the database" not in da.recs_unavailable_note(pkg)


def test_recs_frame_missing_its_columns_is_unavailable():
    pkg = _generic_pkg(pd.DataFrame([{"ticker": "AAA", "rec_type": "new_pick"}]))
    assert pkg["recs_status"] == "unavailable"
    assert pkg["entry_error"] is None and da.recs_unavailable_note(pkg) == da.RECS_UNAVAILABLE_NOTE


# ─── protective_signals (WATCH/TRIM/EXIT) ─────────────────────────────────────

def _exit_sig(ticker, signal_date, signal_type, pnl_pct=-5.0, dd_from_peak_pct=-8.0):
    return {"ticker": ticker, "signal_date": signal_date, "signal_type": signal_type,
            "pnl_pct": pnl_pct, "dd_from_peak_pct": dd_from_peak_pct}


def test_protective_signals_escalates_to_most_severe_tier_seen():
    sig_df = pd.DataFrame([
        _exit_sig("AAA", "2026-07-20", "WATCH"),
        _exit_sig("AAA", "2026-07-22", "EXIT"),
    ])
    package = _generic_pkg(exit_signals_df=sig_df)
    entry = next(s for s in package["protective_signals"] if s["ticker"] == "AAA")
    assert entry["tier"] == "EXIT"
    assert entry["times_surfaced"] == 2


def test_protective_signal_figures_carry_the_date_of_the_row_they_came_from():
    # WATCH 07-20 then EXIT 07-22: the kept figures are the EXIT's, so the
    # date must be the EXIT's too
    sig_df = pd.DataFrame([
        _exit_sig("AAA", "2026-07-20", "WATCH", pnl_pct=-2.0, dd_from_peak_pct=5.0),
        _exit_sig("AAA", "2026-07-22", "EXIT", pnl_pct=-12.9, dd_from_peak_pct=14.1),
    ])
    entry = next(s for s in _generic_pkg(exit_signals_df=sig_df)["protective_signals"]
                 if s["ticker"] == "AAA")
    assert (entry["signal_date"], entry["pnl_pct"], entry["dd_from_peak_pct"]) == ("2026-07-22", -12.9, 14.1)


def test_protective_signal_line_is_unsigned_dated_and_called_a_snapshot():
    # 2026-10-20 live: dd_from_peak_pct is a positive size ("Down 14.1% from its
    # peak"); the prompt printed "+14.1% from peak" and the model mislabelled it.
    s = da._signal_snapshot_str({"dd_from_peak_pct": 14.1, "pnl_pct": -12.9, "signal_date": "2026-10-15"})
    assert s == ("; when it fired on 2026-10-15: 14.1% below its peak, P&L -12.9% vs its cost"
                 " (a snapshot then, not the week-end)")
    assert "+14.1" not in s
    assert "14.1% below its peak" in da._signal_snapshot_str({"dd_from_peak_pct": -14.1})   # either sign stored
    assert da._signal_snapshot_str({}) == ""
    assert "when it fired:" in da._signal_snapshot_str({"pnl_pct": -1.0})                    # no date → no invented one
    prompt = da._format_prompt(_base_package(protective_signals=[{
        "ticker": "HOOD", "tier": "EXIT", "times_surfaced": 1, "sold": False,
        "pnl_pct": -12.9, "dd_from_peak_pct": 14.1, "signal_date": "2026-10-15"}]))
    assert "HOOD: EXIT signal — held — NOT acted on; when it fired on 2026-10-15: 14.1% below its peak" in prompt
    assert "from peak" not in prompt.split("HOOD:")[1].splitlines()[0]
    assert "never present them as the week-end figure" in da._SYSTEM_PROMPT


def test_protective_signals_does_not_downgrade_from_a_later_lower_tier():
    sig_df = pd.DataFrame([
        _exit_sig("AAA", "2026-07-20", "EXIT"),
        _exit_sig("AAA", "2026-07-22", "WATCH"),
    ])
    package = _generic_pkg(exit_signals_df=sig_df)
    entry = next(s for s in package["protective_signals"] if s["ticker"] == "AAA")
    assert entry["tier"] == "EXIT"


def test_protective_signals_excludes_a_closed_position():
    sig_df = pd.DataFrame([_exit_sig("CCC", "2026-07-21", "EXIT")])
    package = _generic_pkg(exit_signals_df=sig_df)
    assert "CCC" in package["closed_positions"]
    assert "CCC" not in [s["ticker"] for s in package["protective_signals"]]


def test_protective_signals_sold_flag_true_when_sell_trade_coincides():
    sig_df = pd.DataFrame([
        _exit_sig("AAA", "2026-07-21", "TRIM"),
        _exit_sig("DDD", "2026-07-21", "TRIM"),
    ])
    package = _generic_pkg(exit_signals_df=sig_df, trades_extra=[
        {"ticker": "AAA", "action": "SELL", "traded_at": "2026-07-21T14:00:00+00:00"}])
    aaa = next(s for s in package["protective_signals"] if s["ticker"] == "AAA")
    ddd = next(s for s in package["protective_signals"] if s["ticker"] == "DDD")
    assert aaa["sold"] is True
    assert ddd["sold"] is False


def test_protective_signals_sold_flag_true_for_late_sunday_et_fill():
    """A SELL executed 23:30 ET on the week's LAST calendar day (Sun 07-26)
    serializes to UTC as 2026-07-27T03:30 -- still this week in ET."""
    sig_df = pd.DataFrame([_exit_sig("AAA", "2026-07-21", "TRIM")])
    package = _generic_pkg(exit_signals_df=sig_df, trades_extra=[
        {"ticker": "AAA", "action": "SELL", "traded_at": "2026-07-27T03:30:00+00:00"}])
    aaa = next(s for s in package["protective_signals"] if s["ticker"] == "AAA")
    assert aaa["sold"] is True


def test_protective_signals_empty_when_none_or_outside_window():
    assert _generic_pkg(exit_signals_df=None)["protective_signals"] == []
    sig_df = pd.DataFrame([
        _exit_sig("AAA", "2026-07-21", "HOLD"),
        _exit_sig("DDD", "2026-06-01", "EXIT"),
    ])
    assert _generic_pkg(exit_signals_df=sig_df)["protective_signals"] == []


# ─── Deb: a failed protective-signal read is disclosed, never a quiet week ────

_QUIET_LINE = "No protective (WATCH/TRIM/EXIT) signals fired this week."

# What the app itself writes at the top of "Decisions you made" for a supplied,
# empty recommendations frame (a genuinely quiet week).
_ENTRY_QUIET_BLOCK = (
    "Entry signals this week:\n"
    "• No entry signals (new positions, adds to winners, Enter Now) were surfaced "
    "this week.")


def test_unavailable_protective_read_sets_status_prompt_line_and_note():
    pkg = _generic_pkg(exit_signals_df=None, exit_signals_unavailable=True)
    assert pkg["protective_signals_status"] == "unavailable"
    assert pkg["protective_signals"] == []
    prompt = da._format_prompt(pkg)
    assert ("Protective signals (WATCH/TRIM/EXIT) couldn't be loaded for this week; "
            "do not say there were none.") in prompt
    assert _QUIET_LINE not in prompt                     # never claims a quiet week
    assert da.protective_unavailable_note(pkg) == (
        "Protective signals couldn't be loaded for this week, so this section is "
        "missing (not a quiet week).")


def test_unavailable_flag_wins_over_a_supplied_frame():
    sig_df = pd.DataFrame([_exit_sig("AAA", "2026-07-21", "TRIM")])
    pkg = _generic_pkg(exit_signals_df=sig_df, exit_signals_unavailable=True)
    assert pkg["protective_signals_status"] == "unavailable"
    assert pkg["protective_signals"] == []


def test_empty_frame_is_a_genuine_quiet_week_with_no_disclosure_line():
    pkg = _generic_pkg(exit_signals_df=pd.DataFrame(columns=["ticker", "signal_date", "signal_type"]),
                       exit_signals_unavailable=False)
    assert pkg["protective_signals_status"] == "ok"
    prompt = da._format_prompt(pkg)
    assert _QUIET_LINE in prompt and "couldn't be loaded" not in prompt
    assert da.protective_unavailable_note(pkg) is None


def test_not_supplied_protective_input_is_disclosed_never_a_quiet_week():
    # Deb review follow-up: no frame and no flag used to print "none fired"
    pkg = _generic_pkg()                                  # no exit-signal kwargs at all
    assert pkg["protective_signals_status"] == "not_supplied"   # status value stays distinct
    assert pkg["protective_signals"] == []
    prompt = da._format_prompt(pkg)
    assert _QUIET_LINE not in prompt
    assert da.PROTECTIVE_UNAVAILABLE_PROMPT_LINE in prompt
    assert da.protective_unavailable_note(pkg) == da.PROTECTIVE_UNAVAILABLE_NOTE
    assert da.protective_unavailable_note({}) is None     # a handwritten package, no key
    assert da.protective_unavailable_note(None) is None


def test_populated_frame_still_lists_signals_and_status_ok():
    sig_df = pd.DataFrame([_exit_sig("AAA", "2026-07-21", "TRIM")])
    pkg = _generic_pkg(exit_signals_df=sig_df)
    assert pkg["protective_signals_status"] == "ok"
    prompt = da._format_prompt(pkg)
    assert "AAA: TRIM signal" in prompt and "couldn't be loaded" not in prompt


def test_generated_debrief_carries_the_note_in_the_saved_decisions_text():
    core, (t, _a, _dl) = _week_core()
    pkg = da.build_debrief_package(SUN, core, pd.DataFrame(), t, exit_signals_unavailable=True)
    _install_fake_anthropic(_RAW)
    result = da.generate_debrief(pkg, api_key="fake-key")
    # the app's own entry block (a supplied empty frame = a quiet week) leads
    assert result["section_decisions"] == (
        _ENTRY_QUIET_BLOCK + "\n\n" + da.AI_DECISIONS_HEADING + "\nDecisions text.\n\n"
        + da.PROTECTIVE_UNAVAILABLE_NOTE)
    assert "$" not in da.PROTECTIVE_UNAVAILABLE_NOTE and "**" not in da.PROTECTIVE_UNAVAILABLE_NOTE
    assert set(result) <= set(db._WEEKLY_DEBRIEF_COLS)    # every key has a column
    # a reply with an empty Decisions section still shows the line
    _install_fake_anthropic("**What happened**\nFacts text.")
    only_facts = da.generate_debrief(pkg, api_key="fake-key")
    assert only_facts["section_decisions"] == (
        _ENTRY_QUIET_BLOCK + "\n\n" + da.PROTECTIVE_UNAVAILABLE_NOTE)


def test_generated_debrief_without_failure_has_no_note():
    core, (t, _a, _dl) = _week_core()
    for kw in ({"exit_signals_df": pd.DataFrame()},):
        pkg = da.build_debrief_package(SUN, core, pd.DataFrame(), t, **kw)
        _install_fake_anthropic(_RAW)
        result = da.generate_debrief(pkg, api_key="fake-key")
        assert result["section_decisions"] == (
            _ENTRY_QUIET_BLOCK + "\n\n" + da.AI_DECISIONS_HEADING + "\nDecisions text.")
        assert "couldn't be loaded" not in result["section_decisions"]


def test_email_body_shows_the_unavailable_line():
    from stock_analyzer import notify
    core, (t, _a, _dl) = _week_core()
    pkg = da.build_debrief_package(SUN, core, pd.DataFrame(), t, exit_signals_unavailable=True)
    _install_fake_anthropic(_RAW)
    result = da.generate_debrief(pkg, api_key="fake-key")
    html = notify.render_debrief_email(result, period=pkg)
    assert "so this section is missing (not a quiet week)." in html
    quiet = da.build_debrief_package(SUN, core, pd.DataFrame(), t, exit_signals_df=pd.DataFrame())
    _install_fake_anthropic(_RAW)
    html_ok = notify.render_debrief_email(da.generate_debrief(quiet, api_key="fake-key"), period=quiet)
    assert "not a quiet week" not in html_ok


# ─── DebRecs: a failed recommendations read is disclosed, never a quiet week ──

_NO_SIGNALS_LINE = "No entry signals were surfaced this week (the app has written that line)."
_OLD_NO_SIGNALS_LINE = "No actionable signals were surfaced this week."


def _quiet_protective(**kw):
    # protective input supplied + empty, so only the entry-signal input varies
    return _generic_pkg(exit_signals_df=pd.DataFrame(), **kw)


def _one_rec():
    return pd.DataFrame([{"ticker": "AAA", "rec_type": "new_pick", "rec_date": "2026-07-21",
                          "verdict": "Buy", "conviction": "Buy"}])


def test_recs_status_helper_contract():
    assert da.recs_status(None) == "unavailable"
    assert da.recs_status(None, unavailable=True) == "unavailable"
    assert da.recs_status(pd.DataFrame()) == "ok"
    assert da.recs_status(_one_rec(), unavailable=True) == "unavailable"
    assert da.recs_status(_one_rec()) == "ok"


def test_none_recs_frame_is_unavailable_never_zero_signals():
    pkg = _quiet_protective(recs_df=None)
    assert pkg["recs_status"] == "unavailable"
    assert pkg["recs_surfaced"] == []
    prompt = da._format_prompt(pkg)
    assert da.RECS_UNAVAILABLE_PROMPT_LINE in prompt
    assert _NO_SIGNALS_LINE not in prompt and _OLD_NO_SIGNALS_LINE not in prompt
    assert da.recs_unavailable_note(pkg) == (
        "Entry signals (new positions / adds to winners / Enter Now) couldn't be "
        "loaded for this week, so this section is missing (not a quiet week).")
    assert da.RECS_UNAVAILABLE_PROMPT_LINE == (
        "Entry signals (new positions / adds to winners / Enter Now) couldn't be "
        "loaded for this week; do not say there were none.")
    assert da._entry_bullet_lines(pkg) == []       # no Python block: the note discloses it


def test_recs_unavailable_flag_wins_over_a_supplied_frame():
    ok = _quiet_protective(recs_df=_one_rec())
    assert [r["ticker"] for r in ok["recs_surfaced"]] == ["AAA"]   # control: the frame is readable
    pkg = _quiet_protective(recs_df=_one_rec(), recs_unavailable=True)
    assert pkg["recs_status"] == "unavailable"
    assert pkg["recs_surfaced"] == [] and pkg["signals_ignored"] == []
    prompt = da._format_prompt(pkg)
    assert da.RECS_UNAVAILABLE_PROMPT_LINE in prompt and _NO_SIGNALS_LINE not in prompt


def test_empty_recs_frame_is_a_genuine_quiet_week():
    pkg = _quiet_protective(recs_df=pd.DataFrame(), recs_unavailable=False)
    assert pkg["recs_status"] == "ok"
    prompt = da._format_prompt(pkg)
    assert _NO_SIGNALS_LINE in prompt and "couldn't be loaded" not in prompt
    assert da.recs_unavailable_note(pkg) is None
    assert da.recs_unavailable_note({}) is None and da.recs_unavailable_note(None) is None


def test_populated_recs_still_listed_with_status_ok():
    pkg = _quiet_protective(recs_df=_one_rec())
    assert pkg["recs_status"] == "ok"
    prompt = da._format_prompt(pkg)
    assert "AAA: New position" in prompt and da.RECS_UNAVAILABLE_PROMPT_LINE not in prompt


def test_generated_debrief_carries_the_recs_note_alone():
    core, (t, _a, _dl) = _week_core()
    pkg = da.build_debrief_package(SUN, core, None, t, exit_signals_df=pd.DataFrame())
    _install_fake_anthropic(_RAW)
    result = da.generate_debrief(pkg, api_key="fake-key")
    assert result["section_decisions"] == "Decisions text.\n\n" + da.RECS_UNAVAILABLE_NOTE
    assert "$" not in da.RECS_UNAVAILABLE_NOTE and "**" not in da.RECS_UNAVAILABLE_NOTE
    assert set(result) <= set(db._WEEKLY_DEBRIEF_COLS)


def test_generated_debrief_carries_both_notes_protective_first():
    core, (t, _a, _dl) = _week_core()
    pkg = da.build_debrief_package(SUN, core, None, t, exit_signals_unavailable=True,
                                   recs_unavailable=True)
    _install_fake_anthropic(_RAW)
    result = da.generate_debrief(pkg, api_key="fake-key")
    assert result["section_decisions"] == (
        "Decisions text.\n\n" + da.PROTECTIVE_UNAVAILABLE_NOTE + "\n\n" + da.RECS_UNAVAILABLE_NOTE)
    # a reply with an empty Decisions section still shows both
    _install_fake_anthropic("**What happened**\nFacts text.")
    only_facts = da.generate_debrief(pkg, api_key="fake-key")
    assert only_facts["section_decisions"] == (
        da.PROTECTIVE_UNAVAILABLE_NOTE + "\n\n" + da.RECS_UNAVAILABLE_NOTE)


def test_system_prompt_forbids_none_claim_for_an_unloaded_signal_kind():
    assert "couldn't be loaded" in da._SYSTEM_PROMPT


def test_system_prompt_leaves_the_entry_bullets_to_the_app_and_never_restates():
    sp = da._SYSTEM_PROMPT
    assert ("The app writes the entry-signal bullets itself (new positions, adds to winners "
            "and Enter Now calls: acted on, not acted on, still open or not judged) and "
            "places them at the top of this section. Do NOT write a bullet for an entry "
            "signal, and never restate or contradict whether one was acted on. Write bullets "
            "only for the protective WATCH/TRIM/EXIT signals and the closed positions below.") in sp
    assert "Example (entry)" not in sp and "conviction tier (Strong Buy / Buy) is given" not in sp
    assert "No protective signals fired this week." in sp
    assert "No actionable signals were surfaced this week." not in sp
    assert ("Signal follower: the entry-signal follow-through line shows ≥80% (it already "
            "leaves out still-open and not-judged signals; never count them yourself)") in sp
    assert "and no entry signal is still open or not judged" in sp


def _generate_for(pkg, reply):
    _install_fake_anthropic(reply)
    return da.generate_debrief(pkg, api_key="fake-key")


_ENTRY_REPLY = (
    "**What happened**\nFacts text.\n\n"
    "**Decisions you made**\n"
    "• AAA: Strong Buy new position signal. You did not act.\n"
    "• BBB: TRIM signal (surfaced 2×). You held — not acted on.\n"
    "• CCC: Position closed this week.\n"
    "• A TRIM signal on DDD fired.\n\n"
    "**Patterns this week**\n• AAA: 3 of 4 buys were above the 50-day average.\n\n"
    "**One thing to watch**\nWatch text.")


def test_generate_puts_the_app_entry_bullets_first_and_strips_the_ai_entry_bullets():
    sigs = pd.DataFrame([_exit_sig("BBB", "2026-07-21", "TRIM")])
    pkg = _generic_pkg(
        pd.DataFrame([_call("AAA", "2026-07-20"), _call("BBB", "2026-07-20"),
                      _call("CCC", "2026-07-20")]),
        trades_extra=[{"ticker": "AAA", "action": "BUY",
                       "traded_at": "2026-07-21T14:00:00+00:00"}],
        exit_signals_df=sigs)
    result = _generate_for(pkg, _ENTRY_REPLY)
    dec = result["section_decisions"]
    assert dec.startswith("Entry signals this week:\n• AAA: New position call (Confirmed) on "
                          "Mon Jul 20. Acted on: you bought on Tue Jul 21. Ended the week +5.0%.")
    # the model's bullet for an entry name is gone; protective / closed names keep theirs
    assert "You did not act" not in dec
    assert "• BBB: TRIM signal (surfaced 2×)" in dec and "• CCC: Position closed this week." in dec
    assert "• A TRIM signal on DDD fired." in dec                  # prose, not a ticker bullet
    # order: app entry block, then the model's text
    assert dec.index("Entry signals this week:") < dec.index("• BBB: TRIM signal")
    # Patterns is never stripped of a measured, number-bearing line; the app's verdict leads it
    assert result["section_patterns"] == (
        "No process decision this week — the track record couldn't be read.\n"
        "• AAA: 3 of 4 buys were above the 50-day average.")
    assert result["acted_rule_version"] == 2
    assert set(result) <= set(db._WEEKLY_DEBRIEF_COLS)
    assert "acted_rule_version" in db._WEEKLY_DEBRIEF_COLS


def test_generate_entry_block_survives_an_empty_model_decisions_section():
    pkg = _generic_pkg(pd.DataFrame([_call("DDD", "2026-07-20")]),
                       exit_signals_df=pd.DataFrame())
    result = _generate_for(pkg, "**What happened**\nFacts text.")
    assert result["section_decisions"].startswith("Entry signals this week:\n• DDD: New position call")
    assert "Not acted on: no buy on the call day or the 2 trading days after it" in result["section_decisions"]


def test_generate_cut_off_note_survives_when_the_last_bullet_is_stripped(monkeypatch):
    pkg = _generic_pkg(pd.DataFrame([_call("AAA", "2026-07-20")]), exit_signals_df=pd.DataFrame())
    monkeypatch.setattr(_FakeResponse, "stop_reason", "max_tokens", raising=False)
    result = _generate_for(
        pkg, "**What happened**\nFacts text.\n\n**Decisions you made**\n• AAA: model bullet")
    monkeypatch.setattr(_FakeResponse, "stop_reason", "end_turn", raising=False)
    assert "model bullet" not in result["section_decisions"]
    assert "(cut off — the debrief hit its length limit)" in result["section_decisions"]


def test_generate_with_unavailable_recs_has_no_entry_block_and_still_stamps_the_rule():
    core, (t, _a, _dl) = _week_core()
    pkg = da.build_debrief_package(SUN, core, None, t, exit_signals_df=pd.DataFrame())
    result = _generate_for(pkg, _RAW)
    assert "Entry signals this week:" not in result["section_decisions"]
    assert result["acted_rule_version"] == 2


# ─── DebriefHeading: the AI's bullets get their own header under the entry block ──

def _carried_pkg():
    """AAA carried over from last week (acted Tue 07-21), DDD this week."""
    return _generic_pkg(
        pd.DataFrame([_call("AAA", "2026-07-17"), _call("DDD", "2026-07-21")]),
        trades_extra=[{"ticker": "AAA", "action": "BUY",
                       "traded_at": "2026-07-21T14:00:00+00:00"}],
        exit_signals_df=pd.DataFrame([_exit_sig("BBB", "2026-07-21", "TRIM")]))


_HEADING_REPLY = (
    "**What happened**\nFacts text.\n\n"
    "**Decisions you made**\n"
    "• BBB: TRIM signal (surfaced 2×). You held — not acted on.\n"
    "• CCC: Position closed this week.\n\n"
    "**Patterns this week**\nPatterns text.")


def test_heading_sits_after_the_carried_over_bullets_and_directly_above_the_ai_bullets():
    result = _generate_for(_carried_pkg(), _HEADING_REPLY)
    dec = result["section_decisions"]
    assert dec.count(da.AI_DECISIONS_HEADING) == 1
    lines = dec.split("\n")
    h = lines.index(da.AI_DECISIONS_HEADING)
    carried_hdr = lines.index("Carried over from last week:")
    last_carried_bullet = max(i for i, ln in enumerate(lines)
                              if ln.startswith("• AAA:"))
    assert carried_hdr < last_carried_bullet < h
    assert lines[h + 1] == "• BBB: TRIM signal (surfaced 2×). You held — not acted on."
    assert lines[h + 2] == "• CCC: Position closed this week."
    assert lines[h - 1] == ""                       # one blank line before the heading


def test_heading_appears_between_the_entry_block_and_the_ai_text_with_no_carried_over():
    pkg = _generic_pkg(pd.DataFrame([_call("DDD", "2026-07-20")]),
                       exit_signals_df=pd.DataFrame())
    assert not pkg["entry_carried_over"]
    dec = _generate_for(pkg, _RAW)["section_decisions"]
    assert "Carried over from last week:" not in dec
    assert dec.count(da.AI_DECISIONS_HEADING) == 1
    assert dec.index("Entry signals this week:") < dec.index(da.AI_DECISIONS_HEADING)
    assert dec.endswith(da.AI_DECISIONS_HEADING + "\nDecisions text.")


def test_no_heading_without_an_entry_block():
    core, (t, _a, _dl) = _week_core()
    pkg = da.build_debrief_package(SUN, core, None, t, exit_signals_df=pd.DataFrame())
    dec = _generate_for(pkg, _RAW)["section_decisions"]
    assert da.AI_DECISIONS_HEADING not in dec
    assert dec == "Decisions text.\n\n" + da.recs_unavailable_note(pkg)


def test_no_heading_when_the_ai_decisions_section_is_empty():
    pkg = _generic_pkg(pd.DataFrame([_call("DDD", "2026-07-20")]),
                       exit_signals_df=pd.DataFrame())
    dec = _generate_for(pkg, "**What happened**\nFacts text.")["section_decisions"]
    assert da.AI_DECISIONS_HEADING not in dec
    assert dec.startswith("Entry signals this week:")


def test_email_carries_the_ai_decisions_heading():
    from stock_analyzer import notify
    pkg = _carried_pkg()
    result = _generate_for(pkg, _HEADING_REPLY)
    html = notify.render_debrief_email(result, period=pkg)
    assert da.AI_DECISIONS_HEADING in html
    # the bug showed in the rendering: the carried-over list must close before
    # the heading, which is its own paragraph, not a list item
    head_at = html.index(da.AI_DECISIONS_HEADING)
    assert "</ul>" in html[:head_at]
    assert html.rfind("<p", 0, head_at) > html.rfind("</ul>", 0, head_at)
    assert html.rfind("<li", 0, head_at) < html.rfind("</ul>", 0, head_at)


def test_reports_markdown_renders_the_heading_as_its_own_paragraph():
    from stock_analyzer import report_display
    result = _generate_for(_carried_pkg(), _HEADING_REPLY)
    md = report_display.report_markdown(result["section_decisions"])
    assert "\n\n" + da.AI_DECISIONS_HEADING + "\n\n- BBB" in md
    assert "- " + da.AI_DECISIONS_HEADING not in md


# ─── behavioral / decision-quality enrichment ─────────────────────────────────

def test_behavioral_enrichment_populates_package(monkeypatch):
    fake_momentum = {"high": {"n": 10, "n_acted": 5, "action_rate": 50.0},
                     "low": {"n": 10, "n_acted": 2, "action_rate": 20.0},
                     "delta_pp": 30.0, "direction": "chases"}
    fake_conviction = {"strong_buy": {"n": 10, "n_acted": 8, "action_rate": 80.0},
                       "buy": {"n": 10, "n_acted": 3, "action_rate": 30.0},
                       "delta_pp": 50.0}
    monkeypatch.setattr("stock_analyzer.behavioral_fingerprint.momentum_recency_pattern",
                        lambda matched, min_n, meaningful_delta_pp=5.0: fake_momentum)
    monkeypatch.setattr("stock_analyzer.behavioral_fingerprint.conviction_tier_pattern",
                        lambda matched, strong_buy_floor, min_n: fake_conviction)
    recs_df = pd.DataFrame([
        {"ticker": "AAA", "rec_type": "new_pick", "rec_date": "2026-07-20",
         "momentum_score": 80.0, "composite_score": 78.0},
    ])
    package = _generic_pkg(recs_df, trades_extra=[
        {"ticker": "AAA", "action": "BUY", "traded_at": "2026-07-21T14:00:00+00:00"}],
        all_recs_df=recs_df)
    assert package["behavioral"]["momentum"] == fake_momentum
    assert package["behavioral"]["conviction"] == fake_conviction


def test_behavioral_enrichment_exception_caught_stays_default(monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr("stock_analyzer.behavioral_fingerprint.momentum_recency_pattern", _boom)
    recs_df = pd.DataFrame([
        {"ticker": "AAA", "rec_type": "new_pick", "rec_date": "2026-07-20",
         "momentum_score": 80.0, "composite_score": 78.0},
    ])
    package = _generic_pkg(recs_df, trades_extra=[
        {"ticker": "AAA", "action": "BUY", "traded_at": "2026-07-21T14:00:00+00:00"}],
        all_recs_df=recs_df)
    assert package["behavioral"] == {}


def test_behavioural_input_follows_the_shared_rule_and_leaves_out_still_open(monkeypatch):
    seen = {}

    def _mrp(matched, min_n, meaningful_delta_pp=5.0):
        seen["matched"] = list(matched)
        seen["delta"] = meaningful_delta_pp
        return None
    monkeypatch.setattr("stock_analyzer.behavioral_fingerprint.momentum_recency_pattern", _mrp)
    hist = pd.DataFrame([
        _call("AAA", "2026-07-20", momentum_score=80.0, composite_score=78.0),   # bought 07-21: acted
        _call("DDD", "2026-07-20", momentum_score=60.0, composite_score=60.0),   # never bought: not acted
        _call("EEE", "2026-07-24", momentum_score=50.0, composite_score=50.0),   # window runs on: still open
        _call("FFF", "2026-07-28", momentum_score=40.0, composite_score=40.0),   # after the week: not read
    ])
    _generic_pkg(hist.iloc[:3], trades_extra=[
        {"ticker": "AAA", "action": "BUY", "traded_at": "2026-07-21T14:00:00+00:00"}],
        all_recs_df=hist)
    assert [m["acted_on"] for m in seen["matched"]] == [True, False]
    assert [m["momentum_score"] for m in seen["matched"]] == [80.0, 60.0]
    from stock_analyzer.constants import BEHAVIORAL_MEANINGFUL_ACTION_RATE_DELTA_PP as _D
    assert seen["delta"] == _D


def test_behavioural_block_keeps_its_skip_on_an_empty_trade_journal(monkeypatch):
    called = []     # (a raise would be swallowed by the block's own try/except)
    monkeypatch.setattr("stock_analyzer.behavioral_fingerprint.momentum_recency_pattern",
                        lambda *a, **k: called.append(1))
    core, (_t, _a, _dl) = _week_core()
    hist = pd.DataFrame([_call("AAA", "2026-10-12")])
    pkg = da.build_debrief_package(SUN, core, hist, pd.DataFrame(), all_recs_df=hist)
    assert pkg["behavioral"] == {} and not called      # an empty journal would read every call not acted on


def test_decision_quality_populates_current_month(monkeypatch):
    cur_month = str(WEEK_ENDING)[:7]
    fake_grades = [{
        "month_str": cur_month, "grade_letter": "B", "composite_score": 72.0,
        "trade_count": 8, "win_rate": 0.6, "profit_factor": 1.8,
    }]
    monkeypatch.setattr("stock_analyzer.decision_quality.build_monthly_grades",
                        lambda trades_df, spy_monthly_returns=None: fake_grades)
    package = _generic_pkg()
    assert package["decision_quality_month"] == {
        "month_str": cur_month, "grade_letter": "B", "composite_score": 72.0,
        "trade_count": 8, "win_rate": 0.6, "profit_factor": 1.8,
    }


def test_decision_quality_exception_caught_stays_none(monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr("stock_analyzer.decision_quality.build_monthly_grades", _boom)
    assert _generic_pkg()["decision_quality_month"] is None


# ─── holiday weeks / week anchoring (spec tests 6, 7) ─────────────────────────

def test_thanksgiving_week_four_sessions_is_narratable():
    d0, mon, tue, wed, fri = D("2026-11-20"), D("2026-11-23"), D("2026-11-24"), D("2026-11-25"), D("2026-11-27")
    closes = {d: {"A": 100 + i} for i, d in enumerate([d0, mon, tue, wed, fri])}
    t, a, dl = world([("A", 10, 100)], {d0: {"cash": 500.0}}, closes, init_date=D("2026-11-02"))
    core = pi.compute_period_core(_inputs(t, a, dl, flows=[], income=[]), D("2026-11-23"), D("2026-11-29"),
                                  spy_prices_by_date={d: 400.0 + i for i, d in enumerate([d0, mon, tue, wed, fri])},
                                  leverage_limit=2.0)
    pkg = da.build_debrief_package(D("2026-11-29"), core, None, t)
    assert core["recon"]["coverage"]["trading_days"] == 4
    assert pkg["narratable"] is True and pkg["result_status"] == "ok"
    assert pkg["d0"] == "2026-11-20" and pkg["d1"] == "2026-11-27"
    assert pkg["d1_short_of_period_end"] is False
    assert pkg["performance_pct"] is not None


def test_labor_day_week_starts_from_the_prior_friday_close():
    fri_before, tue, wed = D("2026-09-04"), D("2026-09-08"), D("2026-09-09")
    closes = {d: {"A": 100 + i} for i, d in enumerate([fri_before, tue, wed])}
    t, a, dl = world([("A", 10, 100)], {fri_before: {"cash": 500.0}}, closes, init_date=D("2026-08-03"))
    core = pi.compute_period_core(_inputs(t, a, dl, flows=[], income=[]), D("2026-09-07"), D("2026-09-13"),
                                  spy_prices_by_date=None, leverage_limit=2.0)
    pkg = da.build_debrief_package(D("2026-09-13"), core, None, t)
    assert pkg["d0"] == "2026-09-04"
    assert pkg["narratable"] is True


def test_resolve_period_week_matches_most_recent_sunday_every_day():
    start = date(2026, 10, 5)
    for i in range(14):
        d = start + timedelta(days=i)
        ps, pe = pa.resolve_period("last_week", d)
        assert pe == market_time.most_recent_sunday(d)
        assert ps == pe - timedelta(days=6)
        pkg = da.build_debrief_package(pe, None, None, None)
        assert pkg["week_ending"] == str(pe) and pkg["week_start"] == str(ps)


# ─── prompt (spec test 8) ─────────────────────────────────────────────────────

def test_v2_prompts_no_legacy_framing():
    pkg = _generic_pkg()
    text = da._format_prompt(pkg)
    for banned in ("equity positions", "Mon–Fri", "these already exclude closed positions"):
        assert banned not in text
        assert banned not in da._SYSTEM_PROMPT
    assert "Positions fully closed (sold) this week: CCC" in text
    assert "NEVER as a price loss" in da._SYSTEM_PROMPT and "−100%" in da._SYSTEM_PROMPT
    assert "never estimate" in da._SYSTEM_PROMPT
    assert "Do not speculate about the unexplained remainder" in da._SYSTEM_PROMPT


def test_prompt_states_the_account_result_with_dates_and_leverage():
    core, (t, _a, _dl) = _week_core()
    text = da._format_prompt(da.build_debrief_package(SUN, core, None, t))
    assert "Account change measured 2026-10-09 close to 2026-10-12 close" in text
    assert "Account change: -11.5% (-$115)" in text
    assert "SPY over the same dates: +1.0%" in text
    assert "Account vs SPY: -12.5 percentage points" in text
    assert "Margin interest posted: -$5" in text
    assert "latest account record in the week is 2026-10-12" in text


def test_prompt_lists_interest_gap_months(monkeypatch):
    core, (t, _a, _dl) = _week_core()
    core["recon"]["income"]["interest_coverage_gap_months"] = ["2026-09"]
    text = da._format_prompt(da.build_debrief_package(SUN, core, None, t))
    assert "Margin interest not recorded for: 2026-09" in text


def test_generate_debrief_round_trip_is_stamped_v2_and_save_ready():
    core, (t, _a, _dl) = _week_core()
    pkg = da.build_debrief_package(SUN, core, None, t)
    _install_fake_anthropic(_RAW)
    result = da.generate_debrief(pkg, api_key="fake-key")
    assert result["metrics_version"] == 2
    assert result["week_ending"] == str(SUN)
    assert result["performance_pct"] == pytest.approx(-11.5)
    assert result["section_facts"] == "Facts text." and result["email_sent"] is False
    assert set(result) <= set(db._WEEKLY_DEBRIEF_COLS)


def test_generated_et_date_uses_the_new_york_day():
    # 2026-10-20 21:30 ET is already 10-21 in UTC
    assert da.generated_et_date("2026-10-21T01:30:00+00:00") == "2026-10-20"
    assert da.generated_et_date("2026-10-21T15:00:00+00:00") == "2026-10-21"
    for bad in (None, "", "not a date", float("nan")):
        assert da.generated_et_date(bad) == "—"


def test_app_debrief_caption_uses_the_et_date_helper():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")
    assert "_dba.generated_et_date(_wd.get('generated_at'))" in src
    assert "str(_wd.get('generated_at', ''))[:10]" not in src


def test_generate_debrief_discloses_a_reply_cut_off_at_the_token_limit(monkeypatch):
    # 2026-10-18 live: the reply hit max_tokens=700 and "One thing to watch"
    # ended mid-sentence with nothing saying so.
    core, (t, _a, _dl) = _week_core()
    pkg = da.build_debrief_package(SUN, core, None, t)
    calls = []
    _install_fake_anthropic(_RAW, calls=calls)
    monkeypatch.setattr(_FakeResponse, "stop_reason", "max_tokens", raising=False)
    cut = da.generate_debrief(pkg, api_key="fake-key")
    # _RAW still writes an old section 4, so the cut fell inside it (discarded): no note
    assert not any("cut off" in (cut[k] or "")
                   for k in ("section_facts", "section_patterns", "section_watchnext"))
    assert calls[0]["max_tokens"] >= 1500
    # a three-section reply cut off: the note lands on Patterns, naming the model's text
    _install_fake_anthropic(_RAW.split("\n\n**One thing to watch**")[0])
    cut3 = da.generate_debrief(pkg, api_key="fake-key")
    assert cut3["section_patterns"].endswith(
        "(the model's Patterns text was cut off — the debrief hit its length limit)")
    assert not any("cut off" in (cut3[k] or "") for k in ("section_facts", "section_watchnext"))
    monkeypatch.setattr(_FakeResponse, "stop_reason", "end_turn", raising=False)
    whole = da.generate_debrief(pkg, api_key="fake-key")
    assert not any("cut off" in (whole[k] or "")
                   for k in ("section_facts", "section_patterns", "section_watchnext"))


# ─── _format_prompt blocks carried over (handwritten packages) ────────────────

def _base_package(**overrides):
    package = {
        "week_start": "2026-07-20", "week_ending": "2026-07-26",
        "d0": "2026-07-17", "d1": "2026-07-24",
        "performance_pct": None, "spy_pct": None, "alpha_pct": None,
        "contributors": [], "detractors": [],
        "recs_surfaced": [], "closed_positions": [], "broken_theses": [],
        "behavioral": {}, "decision_quality_month": None,
    }
    package.update(overrides)
    return package


def test_format_prompt_unknown_result_fallback_line():
    text = da._format_prompt(_base_package())
    assert "Account result: unknown" in text


def test_format_prompt_contributors_detractors_format_dollars_shape_and_pct():
    package = _base_package(
        contributors=[{"ticker": "AAA", "pnl": 100.0, "shape": "held", "price_pct": 5.0}],
        detractors=[{"ticker": "BBB", "pnl": -50.0, "shape": "closed", "price_pct": None}],
    )
    text = da._format_prompt(package)
    assert "AAA: +$100 (held all week; price +5.0%)" in text
    assert "BBB: -$50 (position sold this week — the move up to the sale)" in text


def _erow(ticker, status, **kw):
    """One debrief_entry_calls row, as the package carries it."""
    row = {"ticker": ticker, "status": status, "reason": None,
           "rec_types": ["new_pick"], "conviction": "", "verdict": "",
           "times_surfaced": 1, "call_dates": ["2026-07-20"], "window_end": "2026-07-22",
           "matched_trade_date": None, "matched_trade_id": None,
           "end_week_pct": None, "acted": status == "acted"}
    row.update(kw)
    return row


_FOLLOW0 = {"n_acted": 0, "n_not_acted": 0, "n_still_open": 0, "n_unknown": 0,
            "n_carried": 0, "share_pct": None}


def _entry_package(this_week=(), carried=(), follow=None, judge_state="ok", **kw):
    return _base_package(
        recs_status="ok", recs_surfaced=list(this_week), entry_carried_over=list(carried),
        entry_follow=dict(_FOLLOW0 if follow is None else follow),
        entry_judge_state=judge_state, entry_n_undated=0, entry_window_days=2, **kw)


def test_format_prompt_recs_surfaced_times_suffix_only_when_greater_than_1():
    package = _entry_package(
        [_erow("AAA", "acted", matched_trade_date="2026-07-21"),
         _erow("BBB", "not_acted", verdict="Confirmed", times_surfaced=3)],
        follow={**_FOLLOW0, "n_acted": 1, "n_not_acted": 1, "share_pct": 50})
    text = da._format_prompt(package)
    assert "AAA" in text and "surfaced" not in text.split("BBB")[0].split("AAA")[-1]
    assert "(surfaced 3× this week)" in text


def test_format_prompt_entry_block_names_each_status_and_tells_the_model_not_to_restate():
    package = _entry_package(
        [_erow("AAA", "acted", rec_types=["enter_now"], conviction="Strong Buy",
               verdict="Confirmed", matched_trade_date="2026-07-21", end_week_pct=3.1),
         _erow("BBB", "not_acted"),
         _erow("CCC", "still_open", window_end="2026-07-28"),
         _erow("DDD", "unknown", reason="trade_date_unreadable")],
        follow={**_FOLLOW0, "n_acted": 1, "n_not_acted": 1, "n_still_open": 1,
                "n_unknown": 1, "share_pct": 50})
    text = da._format_prompt(package)
    assert ("Entry signals this week (new positions, adds to winners, Enter Now; 4 name(s)). "
            "The app has already written one bullet per name at the top of "
            "\"Decisions you made\". Do not write entry-signal bullets and do not restate "
            "whether they were acted on; use these for Patterns only:") in text
    assert ("  AAA: Enter Now (Strong Buy) [Confirmed] — acted on (bought 2026-07-21); "
            "ended week +3.1%") in text
    assert "  BBB: New position — not acted on" in text
    assert "  CCC: New position — still open (decision window ends 2026-07-28)" in text
    assert "  DDD: New position — not judged (a buy of this name has a date that couldn't be read)" in text
    assert ("Entry-signal follow-through this week (by name, including 0 carried over; "
            "acted = a buy on the call day or within 2 trading days): acted on 1 of 2 "
            "judged (50%); 1 still open and 1 not judged are not counted.") in text
    assert _OLD_NO_SIGNALS_LINE not in text


def test_format_prompt_follow_through_counts_carried_names_and_lists_them():
    package = _entry_package(
        [_erow("AAA", "acted", matched_trade_date="2026-07-21")],
        carried=[_erow("ZZZ", "acted", matched_trade_date="2026-07-20",
                       call_dates=["2026-07-17"], carried_from="still_open")],
        follow={**_FOLLOW0, "n_acted": 2, "n_carried": 1, "share_pct": 100})
    text = da._format_prompt(package)
    assert "by name, including 1 carried over;" in text
    assert "acted on 2 of 2 judged (100%)" in text
    assert "Carried over from last week (already written by the app):" in text
    assert "  ZZZ: New position — acted on (bought 2026-07-20)" in text


def test_format_prompt_trades_unavailable_forbids_a_share_and_a_verdict():
    package = _entry_package(
        [_erow("AAA", "unknown", reason="trades_unavailable")],
        follow={**_FOLLOW0, "n_unknown": 1}, judge_state="trades_unavailable")
    text = da._format_prompt(package)
    assert ("Whether these were acted on couldn't be checked (the trade journal couldn't "
            "be read); do not say they were or weren't, and do not compute a follow-through "
            "share.") in text
    assert "follow-through this week" not in text


def test_format_prompt_quiet_entry_week_and_package_without_entry_info():
    quiet = da._format_prompt(_entry_package())
    assert "No entry signals were surfaced this week (the app has written that line)." in quiet
    assert "couldn't be loaded" not in quiet
    # a package with no entry-call info reads "unavailable", never "none"
    bare = da._format_prompt(_base_package())
    assert da.RECS_UNAVAILABLE_PROMPT_LINE in bare
    assert "No entry signals were surfaced" not in bare and _OLD_NO_SIGNALS_LINE not in bare
    assert da._entry_bullet_lines(_base_package()) == []


def test_format_prompt_behavioural_headers_state_the_acted_rule():
    package = _base_package(entry_window_days=2, behavioral={
        "momentum": {"high": {"n": 10, "n_acted": 5, "action_rate": 50.0},
                     "low": {"n": 10, "n_acted": 2, "action_rate": 20.0},
                     "delta_pp": 30.0, "direction": "chases"},
        "conviction": {"strong_buy": {"n": 10, "n_acted": 8, "action_rate": 80.0},
                       "buy": {"n": 10, "n_acted": 3, "action_rate": 30.0},
                       "delta_pp": 50.0}})
    text = da._format_prompt(package)
    basis = ("all-time entry-signal history; acted = a buy within 2 trading days of the "
             "call; still-open calls not counted")
    assert f"Behavioral pattern — momentum tendency ({basis}):" in text
    assert f"Behavioral pattern — conviction tier ({basis}):" in text


def test_format_prompt_closed_positions_note_only_when_nonempty():
    assert "fully closed" not in da._format_prompt(_base_package())
    text_present = da._format_prompt(_base_package(closed_positions=["CCC"]))
    assert "Positions fully closed (sold) this week: CCC" in text_present


def test_format_prompt_broken_theses_line_only_when_nonempty():
    assert "BROKEN thesis" not in da._format_prompt(_base_package())
    assert "Positions with BROKEN thesis: XYZ" in da._format_prompt(_base_package(broken_theses=["XYZ"]))


def test_format_prompt_momentum_block_only_when_truthy():
    assert "momentum tendency" not in da._format_prompt(_base_package())
    package = _base_package(behavioral={"momentum": {
        "high": {"n": 10, "n_acted": 5, "action_rate": 50.0},
        "low": {"n": 10, "n_acted": 2, "action_rate": 20.0},
        "delta_pp": 30.0, "direction": "chases",
    }})
    text_present = da._format_prompt(package)
    assert "momentum tendency" in text_present
    assert "High-momentum signals: 10 surfaced, 5 acted on (50% rate)" in text_present


def test_format_prompt_conviction_block_only_when_truthy():
    assert "conviction tier" not in da._format_prompt(_base_package())
    package = _base_package(behavioral={"conviction": {
        "strong_buy": {"n": 10, "n_acted": 8, "action_rate": 80.0},
        "buy": {"n": 10, "n_acted": 3, "action_rate": 30.0},
        "delta_pp": 50.0,
    }})
    text_present = da._format_prompt(package)
    assert "conviction tier" in text_present
    assert "Strong Buy signals: 10 surfaced, 8 acted on (80% rate)" in text_present


def test_format_prompt_decision_quality_block_only_when_truthy():
    assert "Decision quality" not in da._format_prompt(_base_package())
    package = _base_package(decision_quality_month={
        "month_str": "2026-07", "grade_letter": "B", "composite_score": 72.0,
        "trade_count": 8, "win_rate": 60.0, "profit_factor": 1.8,
    })
    text_present = da._format_prompt(package)
    assert "Decision quality — 2026-07 month to date (8 trades):" in text_present
    assert "Grade: B (composite 72/100)" in text_present
    assert "Win rate: 60%" in text_present
    assert "Profit factor: 1.80" in text_present


def test_format_prompt_win_rate_is_percent_not_multiplied():
    """decision_quality.win_rate is already in percent (16.7 = 16.7%); the
    prompt must read "17%", never "1670%"."""
    package = _base_package(decision_quality_month={
        "month_str": "2026-07", "grade_letter": "C", "composite_score": 50.0,
        "trade_count": 6, "win_rate": 16.7, "profit_factor": 0.5,
    })
    text = da._format_prompt(package)
    assert "Win rate: 17%" in text
    assert "1670%" not in text


# ─── _parse_response ──────────────────────────────────────────────────────────

def test_parse_response_all_4_sections_split_correctly():
    sections = da._parse_response(_RAW)
    assert sections["section_facts"] == "Facts text."
    assert sections["section_decisions"] == "Decisions text."
    assert sections["section_patterns"] == "Patterns text."
    assert sections["section_watchnext"] == "Watch text."


def test_parse_response_missing_section_stays_empty():
    sections = da._parse_response("**What happened**\nOnly this section.")
    assert sections["section_facts"] == "Only this section."
    assert sections["section_decisions"] == ""
    assert sections["section_patterns"] == ""
    assert sections["section_watchnext"] == ""


def test_parse_response_discards_text_before_first_header():
    sections = da._parse_response("Preamble that should be discarded.\n**What happened**\nReal text.")
    assert "Preamble" not in sections["section_facts"]
    assert sections["section_facts"] == "Real text."


# ─── generate_debrief guards ──────────────────────────────────────────────────

def test_generate_debrief_no_api_key_returns_none():
    assert da.generate_debrief({"narratable": True}, api_key="") is None


def test_generate_debrief_not_narratable_returns_none():
    assert da.generate_debrief({"narratable": False}, api_key="fake-key") is None
    assert da.generate_debrief({}, api_key="fake-key") is None


def test_generate_debrief_llm_failure_returns_none():
    _install_fake_anthropic(raise_exc=RuntimeError("down"))
    core, (t, _a, _dl) = _week_core()
    pkg = da.build_debrief_package(SUN, core, None, t)
    assert da.generate_debrief(pkg, api_key="fake-key") is None


def test_classify_snapshot_read_is_retired():
    assert not hasattr(da, "classify_snapshot_read")


def test_prompt_uses_the_same_plain_reason_words_as_the_bullets_never_a_code():
    import re
    from stock_analyzer import debrief_entry_calls as dec
    reasons = {
        "trades_unavailable": "the trade journal couldn't be read",
        "trades_unreadable": "the trade journal couldn't be read",
        "trade_date_unreadable": "a buy of this name has a date that couldn't be read",
        "no_call_date": "the call has no readable date",
    }
    for code, words in reasons.items():
        assert dec.unknown_reason_text(code) == words
        row = _erow("AAA", "unknown", reason=code)
        bullet = dec.entry_signal_lines({
            "recs_status": "ok", "judge_state": "ok", "this_week": [row], "carried_over": [],
            "n_undated": 0, "follow": dict(_FOLLOW0, n_unknown=1), "window_trading_days": 2})
        assert any(f"Not judged: {words}." in ln for ln in bullet)
        text = da._format_prompt(_entry_package(
            [row], follow=dict(_FOLLOW0, n_unknown=1)))
        assert f"not judged ({words})" in text
        entry_lines = [ln for ln in text.splitlines() if ln.startswith("  AAA:")]
        assert entry_lines and not any(re.search(r"[a-z]+_[a-z_]+", ln) for ln in entry_lines)
    # an unknown code falls back to plain words too
    assert dec.unknown_reason_text("something_new") == "the call couldn't be judged"
    assert dec.unknown_reason_text(None) == "the call couldn't be judged"


# ─── batch 1b C2a: section 4 and the Patterns verdict are the app's words ────

_STANDING_OK = {"kind": "ok", "lines": ["As of the week's last recorded protective check (Thu Dec 24 9:45 AM ET):",
                                        "AAA: no sell from its WATCH tier; it exits if it closes "
                                        "below its held stop ($100.00 on Thu Dec 24)."]}


def test_prompt_asks_for_three_sections_and_never_for_a_watch_item_or_interpretation():
    p = da._SYSTEM_PROMPT
    assert "three sections" in p and "End after the three sections." in p
    assert "four sections" not in p
    assert "ONE THING TO WATCH" not in p and "**One thing to watch**" not in p
    assert "suggests" not in p and "what that suggests" not in p
    assert ("State tendencies as measured facts with numbers; do not interpret them, give "
            "advice, or write a verdict — the app writes the verdict.") in p
    assert "One thing to watch" not in da._entry_prompt_lines.__doc__


def test_package_carries_the_standing_decisions_and_the_track_but_not_in_the_prompt():
    bare = _generic_pkg()
    assert bare["standing"] == {"kind": "not_supplied"} and bare["track"] is None
    track = {"state": "app_better", "a": 7, "n": 10, "b": 2, "m": 8}
    pkg = _generic_pkg(standing_inputs={"track": track, "holdings": None, "L": date(2026, 7, 24),
                                        "N": date(2026, 7, 27)})
    assert pkg["track"] == track
    assert pkg["standing"]["lines"] == [
        "No decision — the holdings at Fri Jul 24 couldn't be read."]
    text = da._format_prompt(pkg)
    assert "holdings at" not in text and "app_better" not in text and "7/10" not in text


def test_generate_overwrites_an_ai_written_section_4_with_the_apps_standing_text():
    pkg = _generic_pkg()
    pkg["standing"] = _STANDING_OK
    result = _generate_for(pkg, _RAW)
    assert result["section_watchnext"] == "\n".join("• " + x for x in _STANDING_OK["lines"])
    assert "Watch text" not in result["section_watchnext"]
    assert result["decision_sections_version"] == 1
    assert set(result) <= set(db._WEEKLY_DEBRIEF_COLS)


def test_generate_with_no_standing_inputs_states_not_supplied_never_the_ai_text():
    result = _generate_for(_generic_pkg(), _RAW)
    assert result["section_watchnext"] == (
        "• No decision — this debrief was generated without the protective check.")


def test_generate_opens_patterns_with_the_track_verdict_and_keeps_only_number_bearing_facts():
    pkg = _generic_pkg()
    pkg["track"] = {"state": "judgment_better", "a": 3, "n": 10, "b": 8, "m": 10}
    reply = ("**What happened**\nFacts.\n\n**Decisions you made**\nNone.\n\n"
             "**Patterns this week**\n• This suggests you lean toward chasing momentum.\n"
             "• You bought 3 of 4 names above their 50-day average.\n")
    got = _generate_for(pkg, reply)["section_patterns"]
    assert got == ("No process change: your own entry calls are winning more often (8/10 vs 3/10).\n"
                   "• You bought 3 of 4 names above their 50-day average.")

"""A4 C3a-iii (docs/plans/tuneup-sell.md "C3 build spec"; owner Q3 / Q5 2026-12-22): the
⚖️ Rebalancer sizes no sale. Every overweight row, and every in-tolerance row 🏠 Act Today sells
or that sits above the 18% single-name trim trigger, carries ONE decision,
`single_name_decision.decide(..., surface="rebalancer")`: the Act Today sale it relays, or why
there is no trim today, or "no decision" when the check couldn't run. No share count, no dollar
size, no "Sell ..." line, no institutional-lens advice, no trim totals. The underweight (add)
side is unchanged. Plus the app.py wiring greps (app.py has no unit tests)."""
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import rebalancer as reb
from stock_analyzer import single_name_decision as snd
from stock_analyzer.constants import (
    SINGLE_NAME_CEILING,
    SINGLE_NAME_TRIM_TRIGGER,
    TOLERANCE_OK,
)
from tests.test_rebalancer import _drift_row

pytestmark = pytest.mark.fast

_TOTAL = 100_000.0
EXIT = {"exit": True, "shares": None}


def cov(shares):
    return {"exit": False, "shares": shares}


def _book(*rows):
    """The enriched book: (ticker, weight, shares) rows."""
    return pd.DataFrame([{"Ticker": t, "Weight (%)": w, "Shares": s, "Shares Exact": s}
                         for t, w, s in rows])


def _plan(rows, **kw):
    kw.setdefault("act_sell_cover", {})
    return reb.build_rebalance_plan(pd.DataFrame(rows), _TOTAL, **kw)


def _row(plan, t):
    hit = [r for r in plan["overweight"] if r["ticker"] == t]
    assert len(hit) == 1, plan["overweight"]
    return hit[0]


_SALE_KEYS = ("shares_delta", "action_detail", "institutional_lens", "urgency", "priority",
              "drift_val", "price", "act_cover_note", "act_partial", "earnings_note")


# -- plan shape -----------------------------------------------------------------------------

_PLAN_KEYS = {
    "overweight", "overweight_count", "adds", "ok", "above_trigger", "refresh",
    "news_blocked_adds", "risk_blocked_adds", "risk_blocked_adds_count",
    "reduce_blocked_adds", "reduce_blocked_adds_count",
    "grow_paused_adds", "grow_paused_adds_count",
}


def test_the_empty_plan_has_the_relay_shape_and_no_trim_totals():
    plan = reb.build_rebalance_plan(pd.DataFrame(), _TOTAL)
    assert set(plan) == _PLAN_KEYS
    assert plan["overweight"] == [] and plan["overweight_count"] == 0
    assert plan["refresh"] is False and plan["above_trigger"] is None


def test_a_plan_never_carries_a_trim_total_or_a_deferral_list():
    plan = _plan([_drift_row("AAA", "OVERWEIGHT", 8.0, 8_000.0, current=18.0, target=10.0)],
                 port_df=_book(("AAA", 18.0, 180)))
    assert set(plan) == _PLAN_KEYS
    for k in ("trims", "total_trim_value", "trim_pct", "trim_action_needed",
              "deferred_trims", "deferred_trims_count", "act_partial_count", "rebalance_pct"):
        assert k not in plan


# -- every overweight row states one decision, never a sale --------------------------------

def test_an_overweight_row_relays_the_shared_single_name_decision_and_sizes_nothing():
    plan = _plan([_drift_row("AAA", "OVERWEIGHT", 6.0, 6_000.0, current=12.0, target=6.0)],
                 port_df=_book(("AAA", 12.0, 120), ("BBB", 6.0, 60)))
    r = _row(plan, "AAA")
    assert r["decision"] == snd.decide("AAA", 12.0, 120, {}, earnings_days=None, n_positions=2,
                                       conditional=None, unread=False, surface="rebalancer")
    assert r["decision"]["state"] == snd.STATE_NONE
    assert r["decision"]["text"].startswith("No trim today: AAA is under the")
    for k in _SALE_KEYS:
        assert k not in r
    assert plan["adds"] == [] and plan["ok"] == []


@pytest.mark.parametrize("cover, conditional, unread, days, w, state", [
    ({"AAA": EXIT}, None, False, None, 20.0, snd.STATE_ACT_SELLS),
    ({"AAA": cov(3)}, None, False, None, 12.0, snd.STATE_ACT_SELLS),
    ({"AAA": {"exit": False, "shares": 4, "risk_off": True}}, None, False, None, 12.0,
     snd.STATE_ACT_SELLS),
    ({}, ["AAA"], False, None, 20.0, snd.STATE_CONDITIONAL),
    ({}, None, True, None, 20.0, snd.STATE_UNREAD),
    (None, None, False, None, 20.0, snd.STATE_UNCHECKED),
    ({}, None, False, None, 20.0, snd.STATE_UNCHECKED),      # over 18%, no Act trim: mismatch
    ({}, None, False, 3, 20.0, None),                        # earnings week: whatever decide says
    ({}, None, False, None, 16.0, snd.STATE_NONE),           # 15-18%: no trim, adds held
])
def test_the_row_decision_is_exactly_decide_over_the_book_inputs(cover, conditional, unread,
                                                                  days, w, state):
    book = _book(("AAA", w, 100), ("BBB", 5.0, 50), ("CCC", 5.0, 50))
    plan = _plan([_drift_row("AAA", "OVERWEIGHT", w - 5.0, 5_000.0, current=w, target=5.0)],
                 act_sell_cover=cover, conditional=conditional, act_unread=unread,
                 earnings_days={} if days is None else {"AAA": days}, port_df=book)
    d = _row(plan, "AAA")["decision"]
    assert d == snd.decide("AAA", w, 100, cover, earnings_days=days, n_positions=3,
                           conditional=conditional, unread=unread, surface="rebalancer")
    if state is not None:
        assert d["state"] == state
    assert plan["refresh"] is bool(d["refresh"])


def test_the_weight_comes_from_the_book_not_the_rounded_drift_column():
    # 18.04% rounds to 18.0 in the drift row; the book says it is over the 18% trigger, so with
    # no Act Today trim the row must fail closed (mismatch), never say "No trim today".
    plan = _plan([_drift_row("AAA", "OVERWEIGHT", 8.0, 8_000.0, current=18.0, target=10.0)],
                 port_df=_book(("AAA", 18.04, 1000)))
    d = _row(plan, "AAA")["decision"]
    assert d["state"] == snd.STATE_UNCHECKED and d["reason"] == "mismatch" and d["refresh"] is True
    assert plan["refresh"] is True


def test_exactly_at_the_trigger_is_no_trim_with_the_add_hold():
    plan = _plan([_drift_row("AAA", "OVERWEIGHT", 8.0, 8_000.0, current=18.0, target=10.0)],
                 port_df=_book(("AAA", SINGLE_NAME_TRIM_TRIGGER, 1000)))
    d = _row(plan, "AAA")["decision"]
    assert d["state"] == snd.STATE_NONE and d["hold_line"]
    assert f"{SINGLE_NAME_CEILING:.0f}%" in d["hold_line"]


def test_no_book_means_the_weight_is_unread_never_no_trim():
    plan = _plan([_drift_row("AAA", "OVERWEIGHT", 8.0, 8_000.0, current=18.0, target=10.0)],
                 port_df=None)
    d = _row(plan, "AAA")["decision"]
    assert d["state"] == snd.STATE_UNCHECKED and d["reason"] == "weight_unread"
    assert plan["above_trigger"] is None


def test_an_act_today_sale_still_wins_when_the_book_is_unread():
    plan = _plan([_drift_row("AAA", "OVERWEIGHT", 8.0, 8_000.0, current=18.0, target=10.0)],
                 act_sell_cover={"AAA": EXIT}, port_df=None)
    assert _row(plan, "AAA")["decision"]["state"] == snd.STATE_ACT_SELLS


# -- which rows carry a decision ------------------------------------------------------------

def test_a_drifting_row_carries_a_decision_too():
    plan = _plan([_drift_row("AAA", "DRIFTING", 3.0, 3_000.0, current=13.0, target=10.0)],
                 port_df=_book(("AAA", 13.0, 130)))
    assert _row(plan, "AAA")["status"] == "DRIFTING"
    assert plan["overweight_count"] == 1


def test_an_in_tolerance_row_act_today_sells_is_shown_with_its_decision_not_as_ok():
    plan = _plan([_drift_row("AAA", "OK", 1.0, 1_000.0, current=11.0, target=10.0)],
                 act_sell_cover={"AAA": cov(5)}, port_df=_book(("AAA", 11.0, 110)))
    assert plan["ok"] == []
    assert _row(plan, "AAA")["decision"]["state"] == snd.STATE_ACT_SELLS
    assert plan["overweight_count"] == 0          # counts only rows past the tolerance


def test_an_in_tolerance_row_above_the_trigger_is_shown_with_its_decision():
    # a custom 20% target: in tolerance, but above the 18% trigger -> Act Today's call is relayed
    plan = _plan([_drift_row("AAA", "OK", 1.0, 1_000.0, current=21.0, target=20.0)],
                 act_sell_cover={"AAA": cov(30)}, port_df=_book(("AAA", 21.0, 210)))
    assert plan["ok"] == [] and _row(plan, "AAA")["decision"]["state"] == snd.STATE_ACT_SELLS


def test_a_plain_in_tolerance_row_stays_ok_with_no_decision():
    plan = _plan([_drift_row("AAA", "OK", 1.0, 1_000.0, current=11.0, target=10.0)],
                 port_df=_book(("AAA", 11.0, 110)))
    assert plan["ok"] == ["AAA"] and plan["overweight"] == []


def test_an_in_tolerance_row_is_never_called_sold_when_the_cover_is_unread():
    plan = _plan([_drift_row("AAA", "OK", 1.0, 1_000.0, current=11.0, target=10.0)],
                 act_sell_cover=None, port_df=_book(("AAA", 11.0, 110)))
    assert plan["ok"] == ["AAA"] and plan["overweight"] == []


def test_an_underweight_row_never_carries_a_single_name_decision():
    plan = _plan([_drift_row("AAA", "UNDERWEIGHT", -6.0, -6_000.0, current=4.0, target=10.0)],
                 act_sell_cover={}, port_df=_book(("AAA", 4.0, 40)))
    assert plan["overweight"] == [] and [a["ticker"] for a in plan["adds"]] == ["AAA"]
    assert "decision" not in plan["adds"][0]


def test_rows_are_ordered_by_drift_largest_first_then_ticker():
    rows = [_drift_row("BBB", "OVERWEIGHT", 6.0, 6_000.0, current=16.0, target=10.0),
            _drift_row("AAA", "OVERWEIGHT", 6.0, 6_000.0, current=16.0, target=10.0),
            _drift_row("CCC", "OVERWEIGHT", 9.0, 9_000.0, current=19.0, target=10.0)]
    plan = _plan(rows, port_df=_book(("AAA", 16.0, 1), ("BBB", 16.0, 1), ("CCC", 19.0, 1)))
    assert [r["ticker"] for r in plan["overweight"]] == ["CCC", "AAA", "BBB"]


# -- the row's measurement text and render hints --------------------------------------------

_ADVICE = ("Sell ", "sell ", "Trim ", "trim ", "Recycle", "Keep the core", "double risk",
           "conviction is broken", "Priority", "$", "**")


@pytest.mark.parametrize("signal, score, avail", [
    ("Sell", 38.0, True), ("Hold", 55.0, True), ("Buy", 72.0, True), ("", 60.0, True),
    ("Hold", 0.0, False),
])
def test_the_rationale_is_measurement_only(signal, score, avail):
    row = _drift_row("AAA", "OVERWEIGHT", 7.0, 7_000.0, current=17.0, target=10.0,
                     signal=signal, score=score)
    row["Score Available"] = avail
    r = _row(_plan([row], port_df=_book(("AAA", 17.0, 170))), "AAA")
    txt = r["rationale"]
    assert "17.0%" in txt and "10.0%" in txt and "+7.0pp" in txt
    for bad in _ADVICE:
        assert bad not in txt, (bad, txt)
    if not avail:
        assert "withheld" in txt and "0/100" not in txt


def test_the_row_carries_render_hints_from_the_module():
    plan = _plan([_drift_row("AAA", "OVERWEIGHT", 8.0, 8_000.0, current=18.0, target=10.0),
                  _drift_row("BBB", "DRIFTING", 3.0, 3_000.0, current=13.0, target=10.0),
                  _drift_row("CCC", "OK", 1.0, 1_000.0, current=11.0, target=10.0)],
                 act_sell_cover={"AAA": EXIT, "CCC": cov(2)},
                 port_df=_book(("AAA", 18.0, 1), ("BBB", 13.0, 1), ("CCC", 11.0, 1)))
    a, b, c = _row(plan, "AAA"), _row(plan, "BBB"), _row(plan, "CCC")
    assert a["icon"] == "🏠" and a["expanded"] is True
    assert b["icon"] == "⚖️" and b["expanded"] is False
    assert a["drift_label"] == "+8.0pp over target"
    assert c["drift_label"] == f"within ±{TOLERANCE_OK:.0f}pp of target"
    for r in (a, b, c):
        assert "**" not in r["drift_label"] and "$" not in r["drift_label"]


def test_an_unchecked_or_unread_row_opens_with_the_grey_icon():
    plan = _plan([_drift_row("AAA", "OVERWEIGHT", 8.0, 8_000.0, current=18.0, target=10.0)],
                 act_sell_cover=None, port_df=_book(("AAA", 18.0, 1)))
    r = _row(plan, "AAA")
    assert r["icon"] == "⚪" and r["expanded"] is True


# -- the KPI: holdings above the 18% trigger ------------------------------------------------

def test_above_trigger_is_strict_sorted_and_over_the_whole_book():
    book = _book(("CCC", 25.0, 1), ("AAA", 18.01, 1), ("BBB", SINGLE_NAME_TRIM_TRIGGER, 1),
                 ("DDD", 3.0, 1))
    plan = _plan([_drift_row("DDD", "OK", 0.5, 500.0, current=3.0, target=2.5)], port_df=book)
    assert plan["above_trigger"] == ["AAA", "CCC"]


def test_above_trigger_is_none_when_a_weight_cannot_be_read():
    book = pd.DataFrame([{"Ticker": "AAA", "Weight (%)": float("nan"), "Shares": 1}])
    plan = _plan([_drift_row("AAA", "OK", 0.5, 500.0)], port_df=book)
    assert plan["above_trigger"] is None


# -- the drift chart status words -----------------------------------------------------------

def test_compute_drift_status_words_name_the_drift_not_a_trade():
    df = pd.DataFrame([
        {"Ticker": "AAA", "Weight (%)": 20.0, "Market Value": 20_000.0, "Price": 100.0,
         "Shares": 200, "Score": 60.0, "Signal": "Hold", "Sector": "Tech"},
        {"Ticker": "BBB", "Weight (%)": 2.0, "Market Value": 2_000.0, "Price": 100.0,
         "Shares": 20, "Score": 60.0, "Signal": "Hold", "Sector": "Tech"},
    ])
    out = reb.compute_drift(df, {"AAA": 10.0, "BBB": 10.0}, _TOTAL)
    assert set(out["Status"]) == {"OVERWEIGHT", "UNDERWEIGHT"}


# -- app.py wiring (render only) ------------------------------------------------------------

def _app_src():
    return Path(__file__).resolve().parents[1].joinpath("app.py").read_text(encoding="utf-8")


def _rb_page():
    src = _app_src()
    start = src.index("### ⚖️ Rebalancing Advisor")
    return src[start:src.index("# ── Sentiment Velocity", start)]


def test_the_rebalancer_reads_one_verified_act_today_read_and_passes_the_book():
    seg = _rb_page()
    assert "_rb_read = _verified_act_today_read()" in seg
    assert "act_sell_cover.view_sell_cover(_rb_view)" in seg
    assert "act_sell_cover.conditional_trim_tickers(_rb_view)" in seg
    assert '_rb_read["why"] == "stale"' in seg
    for kw in ("act_sell_cover=_rb_sells", "port_df=port_df", "conditional=_rb_cond",
               "act_unread=_rb_unread", "earnings_days=_rb_earn_days"):
        assert kw in seg, kw
    assert "_verified_act_today_sell_cover()" not in seg
    assert 'unverified_caption("rebalancer")' not in seg


def test_the_rebalancer_page_sizes_no_sale():
    seg = _rb_page()
    for gone in ("Trims would move", "Trim needed", "Action required", "$ to Trim",
                 "Recommended Action", "Why this matters", "institutional_lens", "shares_delta",
                 "broker_qty_check.standing_line", "Trim Actions", "deferred_trims",
                 "act_cover_note", "earnings_note", "(trim)", "Action needed", "±2%",
                 "pp action"):
        assert gone not in seg, gone


def test_the_rebalancer_rows_state_todays_decision():
    seg = _rb_page()
    assert 'for _ow in _rb_plan["overweight"]:' in seg
    assert "Today's decision" in seg
    assert '_safe_html(_ow["decision"]["text"])' in seg
    assert '_ow["decision"]["hold_line"]' in seg
    assert '_ow["icon"]' in seg and '_ow["drift_label"]' in seg and '_ow["expanded"]' in seg
    # one refresh button per page run, offered only when a row's read was stale / mismatched
    assert 'if _rb_plan["refresh"]:' in seg
    assert seg.count('_render_stale_refresh("rb_unread")') == 1
    # the one button, and its _pending_page routing, live in `_render_stale_refresh`
    assert 'st.button("🔄 Refresh from Home"' not in seg


def test_the_rebalancer_kpis_name_overweight_and_the_trigger_from_the_constants():
    seg = _rb_page()
    assert '"Overweight"' in seg and '_rb_plan["overweight_count"]' in seg
    assert "Above the {SINGLE_NAME_TRIM_TRIGGER:.0f}% trigger" in seg
    assert '_rb_plan["above_trigger"]' in seg
    assert "{TOLERANCE_OK:.0f}" in seg and "{TOLERANCE_WATCH:.0f}" in seg


def test_the_empty_state_reads_the_relay_rows():
    seg = _rb_page()
    assert 'if not (_rb_plan["overweight"] or _rb_plan["adds"]' in seg


def test_the_user_guide_says_the_rebalancer_sizes_no_sale():
    src = _app_src()
    assert ("The ⚖️ Rebalancer sizes no sale of its own: each overweight row states today's "
            "decision from 🏠 Act Today") in src
    assert "The ⚖️ Rebalancer doesn't add a second sell on a name Act Today already sells" not in src


# -- ported from the retired tests/test_rebalancer_defer.py: the real Brief + Act Today view ------
# (the deferral concept is gone; the same end-to-end reads now decide the row's relayed state)

def _book_plan(book, sells, cond=None, days=None):
    drift = reb.compute_drift(book, reb.equal_weights(book), _TOTAL)
    return reb.build_rebalance_plan(
        drift, _TOTAL, act_sell_cover=sells, port_df=book, conditional=cond,
        earnings_days=({"AAA": days} if days is not None else None))


def test_an_earnings_trim_on_a_name_makes_that_row_relay_act_todays_sale():
    from stock_analyzer import act_sell_cover
    from stock_analyzer.act_today_view import act_today_view
    from stock_analyzer.constants import STOP_RECOVERY_MARGIN_PCT
    from stock_analyzer.daily_briefing import build_daily_briefing
    from tests.test_earnings_week_consistency import (
        _book as _ew_book, _held, _sn_rec, _PNLS, _TODAY)

    book = _ew_book(19.0, 8, _PNLS[1], shares=380)
    book["Market Value"] = 19_000.0
    brief = build_daily_briefing(
        port_df=book, alert_list=[], risk_recs=[_sn_rec(19.0)], news_items=[],
        macro_events=[], held_data=_held(3), scanner_results=None,
        portfolio_value=100_000.0, today=_TODAY, market_context={"tone": "bull"})
    view = act_today_view(brief, False, book, {}, STOP_RECOVERY_MARGIN_PCT)
    sells = act_sell_cover.view_sell_cover(view)
    assert set(sells) == {"AAA"}
    plan = _book_plan(book, sells, act_sell_cover.conditional_trim_tickers(view), days=3)
    d = _row(plan, "AAA")["decision"]
    assert d["state"] == snd.STATE_ACT_SELLS and plan["refresh"] is False
    # the same book with an unverified view (None cover) never says "sold": it says no decision
    shown = _book_plan(book, None, days=3)
    d = _row(shown, "AAA")["decision"]
    assert d["state"] == snd.STATE_UNCHECKED and d["reason"] == "view"


def test_a_recovered_stop_breach_is_not_a_sale_the_row_relays():
    from stock_analyzer import act_sell_cover
    from tests.test_earnings_week_consistency import _breach_book, _breach_brief, _live_view
    from stock_analyzer.constants import STOP_RECOVERY_MARGIN_PCT

    # at the single-name trim trigger (above it, the restored Brief still sells the name down
    # to the ceiling, so a recovered breach would leave a sale)
    brief = _breach_brief(SINGLE_NAME_TRIM_TRIGGER)
    book = _breach_book(SINGLE_NAME_TRIM_TRIGGER)
    active = act_sell_cover.view_sell_cover(_live_view(brief, -11.0))
    assert set(active) == {"AAA"}
    assert _row(_book_plan(book, active), "AAA")["decision"]["state"] == snd.STATE_ACT_SELLS
    recovered = act_sell_cover.view_sell_cover(_live_view(brief, STOP_RECOVERY_MARGIN_PCT + 5.0))
    assert recovered == {}
    d = _row(_book_plan(book, recovered), "AAA")["decision"]
    assert d["state"] == snd.STATE_NONE


def test_a_risk_attribution_item_alone_is_not_a_sale_the_row_relays():
    from stock_analyzer import act_sell_cover
    from tests.test_earnings_week_consistency import _book as _ew_book, _PNLS

    view = {"state": "act", "resolved": [], "aware": [], "n_active": 1,
            "active": [{"kind": "risk", "ticker": "AAA"}]}
    sells = act_sell_cover.view_sell_cover(view)
    assert sells == {}
    # 19% is over the 18% trigger with no Act Today trim: the row fails closed, never "sold"
    d = _row(_book_plan(_ew_book(19.0, 8, _PNLS[1]), sells), "AAA")["decision"]
    assert d["state"] == snd.STATE_UNCHECKED and d["reason"] == "mismatch"


# -- Opus review follow-ups (C3a-iii): the relay-row boundary on every side of the target ----

def test_an_in_tolerance_row_at_exactly_the_trigger_stays_ok_and_just_above_relays():
    at = _plan([_drift_row("AAA", "OK", 1.0, 1_000.0, current=18.0, target=17.0)],
               port_df=_book(("AAA", SINGLE_NAME_TRIM_TRIGGER, 180)))
    assert at["ok"] == ["AAA"] and at["overweight"] == []
    above = _plan([_drift_row("AAA", "OK", 1.0, 1_000.0, current=18.0, target=17.0)],
                  port_df=_book(("AAA", 18.01, 180)))
    assert above["ok"] == [] and _row(above, "AAA")["ticker"] == "AAA"


def test_an_in_tolerance_row_under_target_that_act_today_sells_is_relayed():
    plan = _plan([_drift_row("AAA", "OK", -1.0, -1_000.0, current=9.0, target=10.0)],
                 act_sell_cover={"AAA": EXIT}, port_df=_book(("AAA", 9.0, 90)))
    r = _row(plan, "AAA")
    assert plan["ok"] == [] and r["decision"]["state"] == snd.STATE_ACT_SELLS
    assert r["drift_label"] == f"within ±{TOLERANCE_OK:.0f}pp of target"


def test_an_underweight_row_act_today_sells_is_relayed_not_an_add_or_a_banner_row():
    plan = _plan([_drift_row("AAA", "UNDERWEIGHT", -6.0, -6_000.0, current=4.0, target=10.0)],
                 act_sell_cover={"AAA": EXIT}, reduce_call_set={"AAA"},
                 port_df=_book(("AAA", 4.0, 40)))
    r = _row(plan, "AAA")
    assert r["decision"]["state"] == snd.STATE_ACT_SELLS and r["drift_label"] == "6.0pp under target"
    assert plan["adds"] == [] and plan["reduce_blocked_adds"] == []
    assert plan["overweight_count"] == 0


def test_an_underweight_row_above_the_trigger_is_relayed():
    # a custom 30% target: 22% reads under target, but it is above the 18% trigger
    plan = _plan([_drift_row("AAA", "UNDERWEIGHT", -8.0, -8_000.0, current=22.0, target=30.0)],
                 port_df=_book(("AAA", 22.0, 220)))
    r = _row(plan, "AAA")
    assert plan["adds"] == [] and r["decision"]["reason"] == "mismatch"


def test_an_in_tolerance_row_with_a_report_day_conditional_trim_relays_it():
    plan = _plan([_drift_row("AAA", "OK", 1.0, 1_000.0, current=11.0, target=10.0)],
                 conditional=["aaa"], port_df=_book(("AAA", 11.0, 110)))
    assert plan["ok"] == []
    assert _row(plan, "AAA")["decision"]["state"] == snd.STATE_CONDITIONAL

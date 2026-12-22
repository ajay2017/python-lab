"""B1 C3a (docs/plans/b1-conditional-exit.md): the cover map. A "watch the close" stop (a breach
below the stop only on today's live price, the last completed close above it) sells nothing
today, so no reader of "is this name sold today?" may count it: `act_sell_cover.item_covers`,
`held_trim_owner.brief_sell_names_ticker`, `risk_off_pool.full_exit_names`, and everything that
reads them (the risk-off pick, the macro pre-event trim, the sector-cap netting, the Tune-up /
Risk Analysis / Rebalancer deferral, the Review lane's earnings-week and weak-large trims,
`act_name_collapse`, the macro "Affected" list). Unknown / missing / malformed timing, NO_CLOCK,
CHECK_CLOSE, TODAY_OPEN, NEXT_OPEN and SELL_NOW stay a sale everywhere.

Also pins `breach_recovery.alternates_for(conditional=)`: a recovered conditional stop restores
only the awareness cards it hid (deterioration WATCH, news WATCH, critical news), never a
duplicate of the earnings-week / weak-large trim that is now built beside it; and the Home /
email risk-off exclude-set parity the C2 review required.

Mon 2026-12-07 is a trading day (previous trading day Fri 12-04)."""
import copy
import pathlib
import re
from datetime import date, datetime, timedelta
from unittest.mock import patch

import pandas as pd
import pytest

import stock_analyzer.daily_briefing as db
from stock_analyzer import act_sell_cover as asc
from stock_analyzer import act_sell_mention as asm
from stock_analyzer import breach_recovery as br
from stock_analyzer import conditional_exit as ce
from stock_analyzer import coord_freshness as cf
from stock_analyzer import decision_bucket as dbk
from stock_analyzer import exit_advisor
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import held_news_check
from stock_analyzer import held_trim_owner as hto
from stock_analyzer import macro_trim_target as mtt
from stock_analyzer import risk_off_pool as rop
from stock_analyzer import sector_cap_cover as scc
from stock_analyzer import stop_breach_timing as sbt
from stock_analyzer import tuneup_cover as tc
from stock_analyzer.act_today_view import act_today_view
from stock_analyzer.constants import (
    NEWS_CRITICAL_MAX_TIER,
    NEWS_CRITICAL_MIN_HEADLINES,
    NEWS_SENTIMENT_CRITICAL,
    NEWS_SENTIMENT_WARN,
    SINGLE_NAME_TRIM_TRIGGER,
    STOP_RECOVERY_MARGIN_PCT,
)
from stock_analyzer.macro_calendar import HIGH as MC_HIGH
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 7)
FRI = "2026-12-04"
M = STOP_RECOVERY_MARGIN_PCT


def _at(y, m, d, hh, mm=0):
    return ET.localize(datetime(y, m, d, hh, mm))


MON_10 = _at(2026, 12, 7, 10, 30)
_DEC15 = datetime(2026, 12, 15, 10, 30, tzinfo=ET)


def _decide(now, *, last_close, last_session, stop=100.0):
    return sbt.decide(now, stop=stop, last_close=last_close, last_session=last_session,
                      stop_type="Auto", auto_stop=stop, stop_since="2026-01-05")


def _d15(h, m, **kw):
    return _decide(datetime(2026, 12, 15, h, m, tzinfo=ET), last_session="2026-12-14", **kw)


# Tue 2026-12-15: the previous trading day is Mon 2026-12-14.
WATCH = _d15(10, 30, last_close=105.0)
WATCH_PRE = _d15(8, 0, last_close=105.0)
SELL_NOW = _d15(10, 30, last_close=99.0)
TODAY_OPEN = _d15(8, 0, last_close=99.0)
NEXT_OPEN = _d15(16, 30, last_close=105.0)
CHECK = _decide(_DEC15, last_close=105.0, last_session="2026-12-11")
NO_CLOCK = sbt.decide(datetime(2026, 12, 15, 10, 30), stop=100.0, last_close=105.0,
                      last_session="2026-12-14")
CHECK_CLOSED = dict(CHECK, phase="after_close")

_DEFINITE = [SELL_NOW, TODAY_OPEN, NEXT_OPEN, CHECK, CHECK_CLOSED, NO_CLOCK,
             None, {}, {"when": "junk"}, "watch_close"]
EXIT = {"exit": True, "shares": None}


def _stop(tk="AAA", timing=WATCH, **kw):
    d = {"kind": "stop_breach", "ticker": tk, "action": "x", "trigger": "t0", "shares": 10,
         "priority": "critical", "icon": "x", "directive": "d", "why": "w",
         "weight": 10.0, "pnl_pct": 0.0}
    if timing is not None:
        d["breach_timing"] = timing
    d.update(kw)
    return d


def _act(kind, tk="AAA", **kw):
    return {"kind": kind, "ticker": tk, "directive": "x", "why": "w", **kw}


def _rev(atype="TRIM_TO_TARGET", tk="AAA", shares=2, **action):
    return {"icon": "🔍", "ticker": tk, "headline": "h", "why": "w", "trigger": "t",
            "priority": "high", "action": {"type": atype, "trim_shares": shares, **action}}


def test_fixture_timings_are_what_we_think():
    assert WATCH["when"] == WATCH_PRE["when"] == sbt.WATCH_CLOSE
    assert SELL_NOW["when"] == sbt.SELL_NOW and TODAY_OPEN["when"] == sbt.TODAY_OPEN
    assert NEXT_OPEN["when"] == sbt.NEXT_OPEN and CHECK["when"] == sbt.CHECK_CLOSE
    assert NO_CLOCK["when"] == sbt.NO_CLOCK


# ── 1. act_sell_cover.item_covers and its readers ────────────────────────────

@pytest.mark.parametrize("timing", [WATCH, WATCH_PRE])
def test_item_covers_is_empty_for_a_conditional_stop(timing):
    assert asc.item_covers(_stop(timing=timing)) == {}


@pytest.mark.parametrize("timing", _DEFINITE)
def test_item_covers_is_an_exit_for_a_definite_or_unknown_timing_stop(timing):
    assert asc.item_covers(_stop(timing=timing)) == {"AAA": EXIT}


def test_a_stop_with_no_timing_key_is_still_an_exit():
    assert asc.item_covers({"kind": "stop_breach", "ticker": "aaa"}) == {"AAA": EXIT}


def test_summary_and_view_cover_do_not_count_a_conditional_stop():
    assert asc.sell_cover_summary([_stop()], []) == {}
    assert asc.view_sell_cover({"state": "act", "active": [_stop()]}) == {}
    # still online (an empty map = "checked, nothing is sold"), never None
    assert asc.view_sell_cover({"state": "act", "active": [_stop()]}) is not None
    mixed = [_stop("AAA"), _stop("BBB", timing=SELL_NOW), _act("sell_signal", "CCC")]
    assert set(asc.sell_cover_summary(mixed, [])) == {"BBB", "CCC"}


def test_a_conditional_stop_beside_a_real_sell_does_not_change_the_cover():
    alone = asc.sell_cover_summary([_act("deterioration_trim", trim_shares=3)], [])
    both = asc.sell_cover_summary([_stop(), _act("deterioration_trim", trim_shares=3)], [])
    assert alone == both == {"AAA": {"exit": False, "shares": 3}}


def test_verified_sell_cover_and_sells_leave_a_conditional_name_out():
    view = {"state": "act", "active": [_stop("AAA"), _stop("BBB", timing=SELL_NOW)]}
    kw = dict(reduce_state="ready", session_brief_offline=False, freshness=cf.FRESH,
              built_date=TODAY.isoformat(), today=TODAY, view=view)
    assert asm.verified_sell_cover(**kw) == {"BBB": EXIT}
    assert asm.verified_sells(**kw) == {"BBB"}


def test_held_trim_owner_membership_equals_item_covers_including_conditional():
    items = ([_stop(timing=t) for t in [WATCH, WATCH_PRE] + _DEFINITE]
             + [{"kind": "stop_breach", "ticker": "AAA"},
                _act("deterioration_exit"), _act("sell_signal"), _act("risk")]
             + [_stop("BBB")])
    for it in items:
        for t in ("AAA", "BBB", "CCC"):
            assert hto.brief_sell_names_ticker(it, t) == (t in asc.item_covers(it)), (it, t)
    assert hto.brief_sell_names_ticker(_stop(), "AAA") is False
    assert hto.brief_sell_names_ticker(_stop(timing=SELL_NOW), "AAA") is True
    assert hto.brief_sell_names_ticker(_stop(timing=None), "AAA") is True
    assert hto.brief_sell_tickers(items, []) == set(asc.sell_cover_summary(items, []))


def test_view_sell_tickers_leaves_a_conditional_name_out():
    view = {"state": "act", "active": [_stop("AAA"), _stop("BBB", timing=SELL_NOW)]}
    assert hto.view_sell_tickers(view) == {"BBB"}


# ── 2. risk_off_pool.full_exit_names ─────────────────────────────────────────

def test_full_exit_names_skips_a_conditional_stop_only():
    items = [_stop("AAA"), _stop("BBB", timing=SELL_NOW), _stop("CCC", timing=None),
             {"kind": "deterioration_exit", "ticker": "DDD"}]
    assert rop.full_exit_names(items, None) == frozenset({"BBB", "CCC", "DDD"})


@pytest.mark.parametrize("timing", _DEFINITE)
def test_full_exit_names_keeps_every_definite_or_unknown_timing_stop(timing):
    assert rop.full_exit_names([_stop(timing=timing)], None) == frozenset({"AAA"})


def test_a_conditional_stop_and_an_exit_tier_payload_on_the_same_name_is_still_a_full_exit():
    det = [{"ticker": "aaa", "tier": exit_advisor.EXIT}]
    assert rop.full_exit_names([_stop("AAA")], det) == frozenset({"AAA"})


def test_settle_brief_reads_a_conditional_stop_as_no_sale_beside_a_risk_off_card():
    card = {"kind": "risk_off_derisk", "ticker": "AAA", "trim_shares": 4, "why": "w"}
    cards, _ = rop.settle_brief([card], [_stop("AAA")], [])
    assert cards[0]["why"] == "w"                              # no "also has a sell" note
    cards, _ = rop.settle_brief([card], [_stop("AAA", timing=SELL_NOW)], [])
    assert asc.beside_note("covered", "AAA", "trim") in cards[0]["why"]


# ── 3. act_name_collapse (via the view) ──────────────────────────────────────

def _ro(t="AAA", shares=2):
    return {"kind": "risk_off_derisk", "ticker": t, "trim_shares": shares,
            "directive": "De-risk", "why": "market in risk-off"}


def test_risk_off_stands_beside_a_conditional_stop_and_folds_into_a_definite_one():
    cond = act_today_view({"act_today": [_stop("AAA"), _ro("AAA")], "review_list": []},
                          False, None, {}, M)
    assert cond["collapsed"] == []
    assert sorted(i["kind"] for i in cond["active"]) == ["risk_off_derisk", "stop_breach"]
    defin = act_today_view({"act_today": [_stop("AAA", timing=SELL_NOW), _ro("AAA")],
                            "review_list": []}, False, None, {}, M)
    assert [i["kind"] for i in defin["active"]] == ["stop_breach"]
    assert len(defin["collapsed"]) == 1


# ── 4. sector_cap_cover.decide ───────────────────────────────────────────────

def _flag():
    return {"sector": "Tech", "sector_value": 5000.0, "trim_target_denom": 10000.0,
            "trim_basis": "cash_equity", "trim_target_dollar": 900, "trim_target_pp": 9.0,
            "sector_members": [{"ticker": "AAA", "market_value": 2000.0},
                               {"ticker": "BBB", "market_value": 3000.0}],
            "trim_candidates": [{"ticker": "AAA"}, {"ticker": "BBB"}],
            "trim_excluded_recent": []}


def _view(items):
    return {"state": "act", "active": list(items)}


def test_sector_cap_cover_does_not_net_a_conditional_member():
    cond = scc.decide(_flag(), asc.view_sell_cover(_view([_stop("AAA")])))
    assert cond["exited"] == [] and cond["also_selling"] == []
    assert cond["netted"] is False and cond["covered"] is False
    assert cond["line"] is None
    assert [c["ticker"] for c in cond["candidates"]] == ["AAA", "BBB"]
    assert cond["net_target_dollar"] == 900


def test_sector_cap_cover_nets_a_definite_member_as_before():
    defin = scc.decide(_flag(), asc.view_sell_cover(_view([_stop("AAA", timing=SELL_NOW)])))
    assert defin["exited"] == ["AAA"] and defin["netted"] is True
    assert [c["ticker"] for c in defin["candidates"]] == ["BBB"]
    assert defin["line"]


# ── 5. Tune-up / Risk Analysis / Rebalancer deferral ─────────────────────────

def test_a_single_name_ceiling_card_is_not_deferred_to_a_conditional_stop():
    cond = hto.tuneup_single_name_disposition(
        "AAA", asc.sell_cover_summary([_stop()], []), {}, 19.0, 8, 100, 5)
    assert cond["state"] == "show"
    defin = hto.tuneup_single_name_disposition(
        "AAA", asc.sell_cover_summary([_stop(timing=SELL_NOW)], []), {}, 19.0, 8, 100, 5)
    assert defin["state"] == "brief_owns"


def test_the_rebalancer_row_and_risk_analysis_line_are_not_deferred_to_a_conditional_stop():
    cond = asc.sell_cover_summary([_stop()], [])
    defin = asc.sell_cover_summary([_stop(timing=SELL_NOW)], [])
    assert hto.rebalancer_trim_disposition(
        "AAA", cond, True, {}, "Trim AAA", 5)["state"] == "show"
    assert hto.rebalancer_trim_disposition(
        "AAA", defin, True, {}, "Trim AAA", 5)["state"] == "brief_owns"
    assert hto.risk_analysis_single_name_line(
        "AAA", cond, {}, 19.0, 8, 100, 5)["state"] == "show"
    assert hto.risk_analysis_single_name_line(
        "AAA", defin, {}, 19.0, 8, 100, 5)["state"] == "brief_owns"


def test_the_beta_card_is_kept_beside_a_conditional_stop_and_dropped_beside_a_definite_one():
    card = {"type": "beta", "priority": "HIGH", "title": "Portfolio Beta 1.8", "problem": "p",
            "recommendation": "Sell 50% of AAA", "tickers": ["AAA", "BBB"], "subject": "AAA",
            "trim_shares": 10}
    kept = tc.reconcile_trim_drivers([card], asc.view_sell_cover(_view([_stop()])))
    assert kept["cards"] == [card] and kept["notes"] == []
    dropped = tc.reconcile_trim_drivers(
        [card], asc.view_sell_cover(_view([_stop(timing=SELL_NOW)])))
    assert dropped["cards"] == [] and len(dropped["notes"]) == 1


# ── 6. the macro pre-event trim and its "Affected" list ─────────────────────

_PRICE = 50.0


def _row(t, w, *, score=70.0, pnl=0.0, gap=10.0, shares=100, sector="Tech", signal="Hold"):
    return {"Ticker": t, "Sector": sector, "Weight (%)": w, "Score": score,
            "Score Available": True, "P&L (%)": pnl, "Price": _PRICE, "Shares": shares,
            "Stop": _PRICE * 0.9, "Gap to Stop (%)": gap, "Stop Type": "ATR Stop",
            "Signal": signal, "Market Value": shares * _PRICE}


@pytest.fixture(autouse=True)
def _tech_is_the_affected_sector(monkeypatch):
    monkeypatch.setattr("stock_analyzer.macro_calendar.affected_sectors", lambda _c: {"Tech"})


def _macro_trims(act_today):
    rows = [_row("AAA", 12.9, score=50.0), _row("BBB", 20.0)]
    rows += [_row(f"F{i}", 5.0, sector="Energy") for i in range(6)]
    df = pd.DataFrame(rows)
    pv = 100 * _PRICE / 0.129
    events = [{"date": (TODAY + timedelta(days=2)).isoformat(), "impact": MC_HIGH,
               "category": "Inflation", "event": "CPI", "affected_tickers": ["AAA", "BBB"]}]
    out = db._review_list(df, [], events, {}, TODAY, portfolio_value=pv, act_today=act_today)
    return [i["action"].get("trim_ticker") for i in out if i["action"].get("trim_ticker")]


def test_the_macro_trim_lands_on_a_conditional_name_and_passes_over_a_definite_one():
    assert _macro_trims([]) == ["AAA"]                                  # the natural pick
    assert _macro_trims([_stop("AAA")]) == ["AAA"]                      # a conditional stop: not passed over
    assert _macro_trims([_stop("AAA", timing=SELL_NOW)]) == ["BBB"]     # a sale: passed over


def test_macro_trim_target_pick_reads_a_conditional_stop_as_no_cover():
    rows = [{"ticker": "AAA", "score": 50.0, "score_available": True, "weight": 12.9, "price": 50.0},
            {"ticker": "BBB", "score": 70.0, "score_available": True, "weight": 20.0, "price": 50.0}]
    cond = mtt.pick(rows, asc.sell_cover_summary([_stop("AAA")], []), 38760.0)
    assert cond["target"]["ticker"] == "AAA" and not cond["skipped_ahead"]
    defin = mtt.pick(rows, asc.sell_cover_summary([_stop("AAA", timing=SELL_NOW)], []), 38760.0)
    assert defin["target"]["ticker"] == "BBB" and defin["skipped_ahead"]


def test_the_macro_affected_list_keeps_a_conditional_name_and_strips_a_definite_one():
    def card():
        return {"kind": "macro", "ticker": "", "_affected_all": ["AAA", "BBB"],
                "_event_category": "Inflation", "why": "x"}

    def affected(stops):
        act = [*stops, card()]
        db._rewrite_macro_affected(act, set(asc.sell_cover_summary(act, [])), [])
        return act[-1]["why"]

    assert "AAA" in affected([_stop("AAA")])
    assert "AAA" not in affected([_stop("AAA", timing=SELL_NOW)])


# ── 7. the Review lane: earnings-week and weak-large trims ───────────────────

def _book(gap=-1.0, *, w=17.4, score=50.0, signal="Hold", extra=()):
    rows = [_row("AAA", w, score=score, gap=gap, signal=signal), _row("BBB", 20.0)]
    rows += [_row(f"F{i}", 5.0, sector="Energy") for i in range(6)]
    rows += list(extra)
    return pd.DataFrame(rows), 100 * _PRICE / (w / 100.0)


def _det(tier, ticker="AAA", shares=100):
    return {"tier": tier, "ticker": ticker, "shares": shares, "dd_from_peak_pct": -12.0,
            "peak": 60.0, "trend_ma": 50, "below_ma_count": 3, "rel_strength": -2.0,
            "trim_floor": 10.0, "exit_floor": 20.0, "pnl_pct": -5.0, "weight_pct": 17.4,
            "price": _PRICE, "dollar_risk": 500.0}


def _review(act_today, *, earnings_days=3, det=()):
    df, pv = _book()
    held = ({"AAA": {"earnings": (TODAY + timedelta(days=earnings_days)).isoformat()}}
            if earnings_days is not None else {})
    return db._review_list(df, [], [], held, TODAY, portfolio_value=pv,
                           act_today=copy.deepcopy(act_today), deterioration=list(det))


def _trims(review, t="AAA"):
    return [i for i in review if str(i.get("ticker")).upper() == t
            and (i.get("action") or {}).get("type") in dbk._ACT_REVIEW_TYPES]


def test_the_earnings_week_trim_is_built_on_a_conditional_name_and_skipped_on_a_definite_one():
    assert _trims(_review([]))                                          # the no-stop baseline
    assert _trims(_review([_stop("AAA")]))                              # conditional: built
    assert not _trims(_review([_stop("AAA", timing=SELL_NOW)]))         # definite: skipped
    assert not _trims(_review([_stop("AAA", timing=None)]))             # unknown timing: skipped
    assert not _trims(_review([_stop("AAA", timing=CHECK)]))            # CHECK_CLOSE: skipped


def test_the_weak_large_trim_is_built_on_a_conditional_name_and_skipped_on_a_definite_one():
    cond = _trims(_review([_stop("AAA")], earnings_days=None))
    assert cond                                                         # no earnings: the weak-large trim
    assert not _trims(_review([_stop("AAA", timing=SELL_NOW)], earnings_days=None))


# ── 8. risk-off pick on the real Brief ───────────────────────────────────────

_SPY_DOWN = pd.DataFrame({"Close": [200.0 - i * 0.5 for i in range(250)]})
_RO_ROWS = [("AAA", 20.0, 2.0), ("BBB", 18.0, 1.9), ("CCC", 15.0, 1.8),
            ("DDD", 12.0, 1.7), ("EEE", 10.0, 1.6), ("FFF", 8.0, 1.5)]


def _held():
    return {t: {"risk_metrics": {"beta": b}} for t, _w, b in _RO_ROWS}


def _ro_port(last_close, *, signal="Hold", score=60.0, aaa_weight=None):
    # `aaa_weight` (A4 C3b-1): AAA's 20% is above the single-name trim trigger, so a real build also
    # carries a concentration trim on it, which the view folds the risk-off card into (one sale).
    # The restored-Watch tests below pin the risk-off / conditional-stop mechanics, so they hold AAA
    # at the trigger (no trim); the concentration interplay is pinned in test_concentration_trim_brief.
    rows = []
    for i, (t, w, _b) in enumerate(_RO_ROWS):
        rows.append({"Ticker": t, "Weight (%)": aaa_weight if (t == "AAA" and aaa_weight is not None) else w, "Price": 100.0, "Shares": 10.0 + i * 7,
                     "P&L (%)": 5.0, "Gap to Stop (%)": -2.0 if t == "AAA" else 10.0,
                     "Stop": 100.0 if t == "AAA" else 90.0, "Stop Type": "Trailing",
                     "Score": score if t == "AAA" else 60.0,
                     "Signal": signal if t == "AAA" else "Hold",
                     "Avg Cost": 80.0, "Sector": f"S{i}", "1M Momentum": 0.0,
                     "Market Value": (10.0 + i * 7) * 100.0, "Shares Exact": 10.0 + i * 7})
    df = pd.DataFrame(rows)
    df["Stop Last Close"] = last_close
    df["Stop Last Session"] = FRI
    return df


def _home(df, det, *, spy=None):
    """Home's risk-off path through the real `_act_today` / `build_daily_briefing`. Returns
    (brief, the exclude set passed to the de-risk assessment)."""
    seen = {}
    real = exit_advisor.assess_risk_off_derisk

    def _spy(*a, **k):
        seen["exclude"] = set(k["exclude_tickers"])
        return real(*a, **k)

    with patch.object(db, "deterioration_signals", lambda *a, **k: copy.deepcopy(det)), \
         patch.object(db, "_grow_today", lambda *a, **k: {}), \
         patch.object(db.exit_advisor, "assess_risk_off_derisk", _spy):
        brief = db.build_daily_briefing(
            df.copy(), [], [], [], [], _held(), None, 10000.0, TODAY,
            fragility={"severity": "fragile"}, spy_trend_df=_SPY_DOWN, vix_level=14.0,
            now_et=MON_10)
    return brief, seen["exclude"]


def _email(df, det):
    ctx = {"ok": True, "errors": [], "port_df": df.copy(), "held_data": _held(),
           "fragility": {"severity": "fragile"}, "spy_6mo": None, "spy_1y": _SPY_DOWN,
           "vix": 14.0}
    seen = {}
    real = exit_advisor.assess_risk_off_derisk

    def _spy(*a, **k):
        seen["exclude"] = set(k["exclude_tickers"])
        return real(*a, **k)

    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals",
               return_value=copy.deepcopy(det)), \
         patch("stock_analyzer.headless_alert_engine.db.load_broker_position_snapshot",
               return_value=None), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", side_effect=_spy):
        res = hae.compute_protective_alerts(TODAY, now_et=MON_10)
    return res["alerts"], seen["exclude"]


def _ro_tickers(brief):
    return [i["ticker"] for i in brief["act_today"] if i.get("kind") == "risk_off_derisk"]


def test_the_risk_off_trim_lands_on_a_conditional_top_beta_name():
    brief, excl = _home(_ro_port(105.0), [])
    assert "AAA" not in excl
    assert _ro_tickers(brief) == ["AAA", "BBB", "CCC"]
    # the stop card is still there, beside the trim (not folded into it)
    assert [i["kind"] for i in brief["act_today"] if i["ticker"] == "AAA"] == [
        "stop_breach", "risk_off_derisk"]


def test_a_definite_stop_still_shifts_the_risk_off_trim_to_the_next_name():
    brief, excl = _home(_ro_port(95.0), [])
    assert "AAA" in excl
    assert _ro_tickers(brief) == ["BBB", "CCC", "DDD"]


def test_a_conditional_stop_still_blocks_nothing_it_did_not_before():
    brief, _ = _home(_ro_port(105.0), [])
    stop = next(i for i in brief["act_today"] if i["kind"] == "stop_breach")
    assert ce.is_conditional(stop)


# ── 9. Home and the email name the same risk-off exclude set ─────────────────

_SELL = dict(signal="Sell", score=28.0)


@pytest.mark.parametrize("label,last_close,det,port_kw", [
    ("conditional stop alone", 105.0, [], {}),
    ("conditional stop on a Sell-only name", 105.0, [], _SELL),
    ("conditional stop on a deterioration-TRIM-only name", 105.0, [_det("TRIM")], {}),
    ("conditional stop on a deterioration-EXIT name", 105.0, [_det("EXIT")], {}),
    ("conditional stop on a Sell and TRIM name", 105.0, [_det("TRIM")], _SELL),
    ("definite stop alone", 95.0, [], {}),
    ("definite stop on a deterioration-EXIT name", 95.0, [_det("EXIT")], {}),
    ("no stop breach at all, EXIT tier", 105.0, [_det("EXIT", "BBB")], {}),
])
def test_home_and_the_email_exclude_the_same_names(label, last_close, det, port_kw):
    df = _ro_port(last_close, **port_kw)
    _brief, home_excl = _home(df, det)
    _alerts, email_excl = _email(df, det)
    assert home_excl == email_excl, label


def test_the_exclude_set_parity_cases_are_not_vacuous():
    df = _ro_port(105.0)
    assert _home(df, [])[1] == _email(df, [])[1] == set()
    assert _home(df, [_det("EXIT")])[1] == _email(df, [_det("EXIT")])[1] == {"AAA"}
    assert _home(_ro_port(95.0), [])[1] == _email(_ro_port(95.0), [])[1] == {"AAA"}
    sell = _ro_port(105.0, **_SELL)
    # Home folds the stop into the Sell card; the engine keeps the stop alert: still equal
    alerts, _ = _email(sell, [])
    assert [a["kind"] for a in alerts if a["ticker"] == "AAA" and a["kind"] != "risk_off_derisk"] == [
        "stop_breach"]
    brief, _ = _home(sell, [])
    assert [i["kind"] for i in brief["act_today"] if i["ticker"] == "AAA"
            and i["kind"] != "risk_off_derisk"] == ["sell_signal"]


# ── 10. BriefBreachRestore: a recovered conditional stop restores no duplicate ─

def _alt_act(kind, t="AAA", **kw):
    return {"ticker": t, "kind": kind, "priority": "high", "icon": "x", "action": "A",
            "directive": "d", "why": "w", "trigger": "t", "weight": 10.0, "pnl_pct": 0.0, **kw}


def _det_watch(t="AAA"):
    return {"ticker": t, "icon": "👁️", "headline": "h", "why": "w", "trigger": "t",
            "priority": "low", "action": {"type": "DETERIORATION_WATCH"}}


def _news_watch(t="AAA"):
    return {"ticker": t, "icon": "📰", "headline": "h", "why": "w", "trigger": "t",
            "priority": "low", "watch_kind": "news", "action": {"type": "WATCH"}}


def _earn_watch(t="AAA"):
    return {"ticker": t, "icon": "📅", "headline": "h", "why": "w", "trigger": "t",
            "priority": "low", "action": {"type": "WATCH"}}


def _alt_inputs():
    act = [_alt_act("critical_news"), _alt_act("sell_signal"), _alt_act("deterioration_trim"),
           _alt_act("stop_breach"), _alt_act("risk"), _alt_act("macro"), _alt_act("risk_off_derisk")]
    review = [_rev("TRIM_TO_TARGET"), _rev("TRIM_AND_TIGHTEN"), _rev("PROTECTIVE_TRIM"),
              _det_watch(), _news_watch(), _earn_watch(),
              _rev("TRIM_TO_TARGET", trim_ticker="ZZZ")]
    return act, review


def _kinds(items):
    return [i.get("kind") or (i.get("action") or {}).get("type") for i in items]


def test_alternates_for_defaults_to_the_old_behaviour():
    act, review = _alt_inputs()
    old = br.alternates_for({"AAA"}, act, review)
    assert old == br.alternates_for({"AAA"}, act, review, conditional=frozenset())
    assert old == br.alternates_for({"AAA"}, act, review, conditional=None)
    assert _kinds(old["AAA"]["act"]) == ["critical_news", "sell_signal", "deterioration_trim"]
    assert len(old["AAA"]["review"]) == 6


def test_alternates_for_a_conditional_ticker_keeps_only_the_awareness_cards_the_stop_hid():
    act, review = _alt_inputs()
    out = br.alternates_for({"AAA"}, act, review, conditional=frozenset({"AAA"}))
    assert _kinds(out["AAA"]["act"]) == ["critical_news"]
    assert _kinds(out["AAA"]["review"]) == ["DETERIORATION_WATCH", "WATCH"]
    assert [r.get("watch_kind") for r in out["AAA"]["review"]] == [None, "news"]


def test_alternates_for_leaves_a_definite_ticker_beside_a_conditional_one_alone():
    act = [_alt_act("sell_signal", "AAA"), _alt_act("sell_signal", "BBB")]
    review = [_rev("TRIM_TO_TARGET", "AAA"), _rev("TRIM_TO_TARGET", "BBB")]
    out = br.alternates_for({"AAA", "BBB"}, act, review, conditional=frozenset({"AAA"}))
    assert out["AAA"] == {"act": [], "review": []}
    assert _kinds(out["BBB"]["act"]) == ["sell_signal"] and len(out["BBB"]["review"]) == 1


def test_alternates_for_conditional_match_is_case_insensitive_and_copies_items():
    act, review = _alt_inputs()
    out = br.alternates_for({"aaa"}, act, review, conditional={"aAa"})
    assert _kinds(out["AAA"]["act"]) == ["critical_news"]
    out["AAA"]["act"][0]["why"] = "changed"
    assert act[0]["why"] == "w"


def test_a_recovered_conditional_stop_shows_exactly_one_of_each_card():
    """The BriefBreachRestore no-duplicate invariant: the main lists already carry the
    earnings-week trim (built beside a conditional stop); the alternates carry only the cards
    the stop hid; a recovery shows one of each."""
    main_act = [_stop("AAA")]
    main_review = [_rev("TRIM_TO_TARGET", "AAA")]                       # the earnings-week trim
    alt_act, alt_review = _alt_inputs()
    alts = br.alternates_for({"AAA"}, alt_act, alt_review + [_rev("TRIM_TO_TARGET", "AAA")],
                             conditional=frozenset({"AAA"}))
    brief = {"act_today": main_act, "review_list": main_review, br.ALTERNATES_KEY: alts}
    pe = pd.DataFrame({"Ticker": ["AAA"], "Stop": [90.0], "Gap to Stop (%)": [M + 5.0]})
    v = act_today_view(brief, False, pe, {}, M)
    assert v["restored"] == ["AAA"]
    everything = list(v["active"]) + list(v["aware"])
    mine = [i for i in everything if str(i.get("ticker")).upper() == "AAA"]
    assert sum(1 for i in mine if (i.get("action") or {}).get("type") in dbk._ACT_REVIEW_TYPES) == 1
    assert sum(1 for i in mine if (i.get("action") or {}).get("type") == "DETERIORATION_WATCH") == 1
    assert sum(1 for i in mine if i.get("watch_kind") == "news") == 1
    assert not [i for i in mine if i.get("kind") in ("sell_signal", "deterioration_trim")]
    assert [i["kind"] for i in v["resolved"]] == ["stop_breach"]


def test_a_recovered_conditional_stop_restores_its_hidden_critical_news_once():
    alt_act, alt_review = _alt_inputs()
    alts = br.alternates_for({"AAA"}, alt_act, alt_review, conditional=frozenset({"AAA"}))
    brief = {"act_today": [_stop("AAA")], "review_list": [], br.ALTERNATES_KEY: alts}
    pe = pd.DataFrame({"Ticker": ["AAA"], "Stop": [90.0], "Gap to Stop (%)": [M + 5.0]})
    v = act_today_view(brief, False, pe, {}, M)
    mine = _of(list(v["active"]) + list(v["aware"]))
    assert sum(1 for i in mine if i.get("kind") == "critical_news") == 1


def _scene(*, det=(), w=17.4, score=50.0, earnings_days=3, news=()):
    df, pv = _book(-1.0, w=w, score=score)
    df["Stop Last Close"] = 105.0
    df["Stop Last Session"] = FRI
    held = ({"AAA": {"earnings": (TODAY + timedelta(days=earnings_days)).isoformat()}}
            if earnings_days is not None else {})
    return dict(port_df=df, alert_list=[], risk_recs=[], news_items=list(news), macro_events=[],
                held_data=held, scanner_results=None, portfolio_value=pv, today=TODAY,
                market_context={"tone": "bull"}, now_et=MON_10), list(det)


def _build(**kw):
    kwargs, det = _scene(**kw)
    with patch.object(db, "deterioration_signals", lambda *a, **k: copy.deepcopy(det)):
        return db.build_daily_briefing(**kwargs)


def _recovered_view(brief):
    pe = pd.DataFrame({"Ticker": ["AAA"], "Stop": [90.0], "Gap to Stop (%)": [M + 5.0]})
    return act_today_view(brief, False, pe, {}, M)


def _of(items, t="AAA"):
    return [i for i in items if str(i.get("ticker")).upper() == t]


def test_real_build_conditional_stop_has_its_earnings_trim_and_a_recovery_adds_no_second():
    brief = _build(det=[_det("WATCH")])
    assert [i["kind"] for i in _of(brief["act_today"])] == ["stop_breach"]
    assert ce.is_conditional(_of(brief["act_today"])[0])
    main_trims = _trims(brief["review_list"])
    assert len(main_trims) >= 1                                          # built beside the stop
    assert not [i for i in _of(brief["review_list"])
                if (i.get("action") or {}).get("type") == "DETERIORATION_WATCH"]
    alt = brief["breach_alternates"]["AAA"]
    assert _kinds(alt["review"]) == ["DETERIORATION_WATCH"]              # only what the stop hid
    assert alt["act"] == []
    v = _recovered_view(brief)
    mine = _of(list(v["active"]) + list(v["aware"]))
    assert len(_trims(mine)) == len(main_trims)                          # no second trim
    assert sum(1 for i in mine if (i.get("action") or {}).get("type") == "DETERIORATION_WATCH") == 1


def test_real_build_conditional_stop_with_news_restores_one_news_watch():
    start = held_news_check.news_window_start(TODAY).timestamp()
    news = [{"ticker": "AAA", "compound": NEWS_SENTIMENT_WARN - 0.05, "tier": NEWS_CRITICAL_MAX_TIER,
             "ts": start + 3600, "title": "AAA headline"}]
    assert NEWS_SENTIMENT_WARN - 0.05 > NEWS_SENTIMENT_CRITICAL
    brief = _build(news=news, earnings_days=None, w=10.0, score=70.0)
    alt = brief["breach_alternates"]["AAA"]
    assert [i.get("watch_kind") for i in alt["review"]] == ["news"]
    v = _recovered_view(brief)
    mine = _of(list(v["active"]) + list(v["aware"]))
    assert sum(1 for i in mine if i.get("watch_kind") == "news") == 1


def test_real_build_definite_stop_alternates_are_unchanged():
    kwargs, det = _scene()
    kwargs["port_df"]["Stop Last Close"] = 40.0               # a close below the 45 stop: SELL_NOW, definite
    with patch.object(db, "deterioration_signals", lambda *a, **k: []):
        brief = db.build_daily_briefing(**kwargs)
    assert not ce.is_conditional(_of(brief["act_today"])[0])
    assert not _trims(brief["review_list"])                   # hidden behind the sale
    assert _trims(brief["breach_alternates"]["AAA"]["review"])  # restored on a recovery, as before


# ── 11. wiring and the memo schema version ───────────────────────────────────

def test_synth_schema_version_is_65_with_the_b1_c3a_clause_first():
    src = (_ROOT / "app.py").read_text(encoding="utf-8")
    line = next(ln for ln in src.splitlines()
                if "_SYNTH_SCHEMA_VER = " in ln and "bumped:" in ln)
    assert line.strip().startswith("_SYNTH_SCHEMA_VER = 77  # bumped: ")
    head = line.split("was 64:", 1)[0]
    assert "watch-the-close stop" in head and "B1 C3a" in head and "StopIntradayHidesExit" in head
    assert re.search(r"was 64: a watch-the-close stop \(below the stop only on today's live price",
                     line)


def test_the_breach_alternate_pass_hands_the_conditional_set_to_alternates_for():
    src = (_ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    seg = src[src.index("def _breach_alternate_pass"):src.index("def build_daily_briefing")]
    assert "conditional=_cond" in seg


@pytest.mark.parametrize("name", ["act_sell_cover", "held_trim_owner", "risk_off_pool",
                                  "breach_recovery"])
def test_the_readers_route_through_conditional_exit_not_their_own_timing_test(name):
    src = (_ROOT / "stock_analyzer" / f"{name}.py").read_text(encoding="utf-8")
    assert "conditional_exit" in src
    assert "is_watch_close" not in src and "WATCH_CLOSE" not in src


# ── 12. C3a review fix: a restored WATCH beside a same-day sale reads "covered by" ─────────
# An owner-less conditional stop now lets a risk-off / macro trim land on its name while the
# name's deterioration WATCH and news WATCH stay hidden behind the stop. On a recovery the
# alternates restore those WATCHes: beside that trim they must carry `covered_by` (the same
# key and value shape `risk_off_pool.settle_brief` writes), never a plain "wait for
# confirmation" Watch next to the trim. A news WATCH is covered the same way: `_fmt_action`
# renders `covered_by` for any action of type WATCH (generic, not DETERIORATION_WATCH only).

def test_alternates_for_sold_marks_the_restored_watches_covered_by():
    act, review = _alt_inputs()
    out = br.alternates_for({"AAA"}, act, review, conditional=frozenset({"AAA"}),
                            sold=frozenset({"AAA"}))
    rev = out["AAA"]["review"]
    assert _kinds(rev) == ["DETERIORATION_WATCH", "WATCH"]
    assert [r["action"].get("covered_by") for r in rev] == ["AAA", "AAA"]
    assert [r["action"]["type"] for r in rev] == ["DETERIORATION_WATCH", "WATCH"]   # type kept
    assert [r.get("watch_kind") for r in rev] == [None, "news"]
    assert _kinds(out["AAA"]["act"]) == ["critical_news"]


@pytest.mark.parametrize("sold", [None, (), frozenset(), set(), {}, frozenset({"BBB"}), ["ZZZ"]])
def test_alternates_for_not_sold_is_unchanged(sold):
    act, review = _alt_inputs()
    base = br.alternates_for({"AAA"}, act, review, conditional=frozenset({"AAA"}))
    got = br.alternates_for({"AAA"}, act, review, conditional=frozenset({"AAA"}), sold=sold)
    assert got == base
    assert not [r for r in got["AAA"]["review"] if r["action"].get("covered_by")]


def test_alternates_for_sold_default_is_none_and_old_calls_still_work():
    act, review = _alt_inputs()
    assert (br.alternates_for({"AAA"}, act, review)
            == br.alternates_for({"AAA"}, act, review, sold=None))


def test_alternates_for_sold_is_case_insensitive_and_accepts_a_mapping():
    act, review = _alt_inputs()
    for sold in ({"aaa"}, {" Aaa "}, {"AAA": {"exit": False, "shares": None}}):
        out = br.alternates_for({"aaa"}, act, review, conditional={"aAa"}, sold=sold)
        assert [r["action"].get("covered_by") for r in out["AAA"]["review"]] == ["AAA", "AAA"]


def test_alternates_for_sold_leaves_a_definite_stop_alone():
    act, review = _alt_inputs()
    base = br.alternates_for({"AAA"}, act, review)
    got = br.alternates_for({"AAA"}, act, review, conditional=frozenset(),
                            sold=frozenset({"AAA"}))
    assert got == base
    assert not [r for r in got["AAA"]["review"] if r["action"].get("covered_by")]


def test_alternates_for_sold_only_marks_the_conditional_sold_names():
    act = [_alt_act("critical_news", "AAA"), _alt_act("critical_news", "BBB")]
    review = [_det_watch("AAA"), _det_watch("BBB"), _news_watch("BBB")]
    out = br.alternates_for({"AAA", "BBB"}, act, review, conditional=frozenset({"AAA", "BBB"}),
                            sold=frozenset({"BBB"}))
    assert [r["action"].get("covered_by") for r in out["AAA"]["review"]] == [None]
    assert [r["action"].get("covered_by") for r in out["BBB"]["review"]] == ["BBB", "BBB"]


def test_alternates_for_sold_never_mutates_its_inputs_and_copies():
    act, review = _alt_inputs()
    before_a, before_r = copy.deepcopy(act), copy.deepcopy(review)
    out = br.alternates_for({"AAA"}, act, review, conditional={"AAA"}, sold={"AAA"})
    assert act == before_a and review == before_r
    assert "covered_by" not in review[3]["action"]
    out["AAA"]["review"][0]["action"]["covered_by"] = "X"
    assert "covered_by" not in review[3]["action"]


def test_alternates_for_keeps_an_existing_covered_by():
    review = [{**_det_watch(), "action": {"type": "DETERIORATION_WATCH", "covered_by": "AAA"}}]
    out = br.alternates_for({"AAA"}, [], review, conditional={"AAA"}, sold={"AAA"})
    assert out["AAA"]["review"][0]["action"] == {"type": "DETERIORATION_WATCH",
                                                 "covered_by": "AAA"}


def test_restored_tag_is_neutral_about_what_hid_the_call():
    tag = br.restored_tag({**_alt_act("deterioration_exit", "aaa"), br.RESTORED_KEY: True})
    assert tag == ("↩️ Shown because AAA's stop breach recovered (live price back above the "
                   "stop); this call was in today's Brief behind that stop card.")


def _watch_news(t="AAA"):
    start = held_news_check.news_window_start(TODAY).timestamp()
    return [{"ticker": t, "compound": NEWS_SENTIMENT_WARN - 0.05, "tier": NEWS_CRITICAL_MAX_TIER,
             "ts": start + 3600, "title": f"{t} headline"}]


def _home_ro(df, det, news):
    with patch.object(db, "deterioration_signals", lambda *a, **k: copy.deepcopy(det)), \
         patch.object(db, "_grow_today", lambda *a, **k: {}):
        return db.build_daily_briefing(
            df.copy(), [], [], list(news), [], _held(), None, 10000.0, TODAY,
            fragility={"severity": "fragile"}, spy_trend_df=_SPY_DOWN, vix_level=14.0,
            now_et=MON_10)


def _recovered(brief, t="AAA"):
    pe = pd.DataFrame({"Ticker": [t], "Stop": [90.0], "Gap to Stop (%)": [M + 5.0]})
    return act_today_view(brief, False, pe, {}, M)


def _watches(items, t="AAA"):
    """The deterioration / news WATCH cards on `t` (an earnings or weak-large WATCH is not one)."""
    return [i for i in _of(items, t)
            if isinstance(i.get("action"), dict)
            and (i["action"].get("type") == "DETERIORATION_WATCH" or i.get("watch_kind") == "news")]


# A name's deterioration WATCH and news WATCH never coexist in one build (a deterioration WATCH
# counts as an actioned card, so the news WATCH is suppressed), so each is its own scenario.
_WATCH_CASES = [("deterioration WATCH", [_det("WATCH")], False, ("DETERIORATION_WATCH", None)),
                ("news WATCH", [], True, ("WATCH", "news"))]


@pytest.mark.parametrize("label,det,news,want", _WATCH_CASES, ids=[c[0] for c in _WATCH_CASES])
def test_real_build_risk_off_trim_on_a_conditional_name_covers_its_restored_watch(
        label, det, news, want):
    brief = _home_ro(_ro_port(105.0, aaa_weight=SINGLE_NAME_TRIM_TRIGGER), det,
                     _watch_news() if news else [])
    assert _ro_tickers(brief)[0] == "AAA"                              # risk-off lands on the stop's name
    assert [i["kind"] for i in _of(brief["act_today"])] == ["stop_breach", "risk_off_derisk"]
    assert not _watches(brief["review_list"])                          # the WATCH is hidden behind the stop
    alt = brief["breach_alternates"]["AAA"]
    assert [(r["action"]["type"], r.get("watch_kind")) for r in alt["review"]] == [want]
    assert alt["review"][0]["action"].get("covered_by") == "AAA"
    v = _recovered(brief)
    assert v["restored"] == ["AAA"]
    assert "risk_off_derisk" in [i.get("kind") for i in _of(v["active"])]
    w = _watches(list(v["active"]) + list(v["aware"]))
    assert [(i["action"]["type"], i.get("watch_kind")) for i in w] == [want]
    assert w[0]["action"].get("covered_by") == "AAA"                   # never a plain Watch beside the trim
    from stock_analyzer import brief_trim_merge
    assert "covered by today's Act Today trim of AAA" in brief_trim_merge.covered_action_text(
        w[0]["action"])


def test_real_build_critical_news_beside_a_risk_off_trim_on_a_conditional_name_folds_into_it():
    start = held_news_check.news_window_start(TODAY).timestamp()
    crit = [{"ticker": "AAA", "compound": NEWS_SENTIMENT_CRITICAL - 0.1,
             "tier": NEWS_CRITICAL_MAX_TIER, "ts": start + 3600 + i, "title": f"AAA headline {i}"}
            for i in range(NEWS_CRITICAL_MIN_HEADLINES)]
    brief = _home_ro(_ro_port(105.0, aaa_weight=SINGLE_NAME_TRIM_TRIGGER), [], crit)
    assert _ro_tickers(brief)[0] == "AAA"
    v = _recovered(brief)
    mine = _of(list(v["active"]) + list(v["aware"]))
    # the restored "hold for now" news card must not sit beside the trim as its own card
    assert not [i for i in mine if i.get("kind") == "critical_news"]
    assert [i["kind"] for i in mine if i.get("kind") == "risk_off_derisk"] == ["risk_off_derisk"]


def _macro_scene(news):
    rows = [_row("AAA", 12.9, score=65.0, gap=-1.0), _row("BBB", 20.0)]
    rows += [_row(f"F{i}", 5.0, sector="Energy") for i in range(6)]
    df = pd.DataFrame(rows)
    df["Stop Last Close"] = 105.0
    df["Stop Last Session"] = FRI
    events = [{"date": (TODAY + timedelta(days=2)).isoformat(), "impact": MC_HIGH,
               "category": "Inflation", "event": "CPI", "affected_tickers": ["AAA", "BBB"]}]
    return dict(port_df=df, alert_list=[], risk_recs=[],
                news_items=_watch_news() if news else [],
                macro_events=events, held_data={}, scanner_results=None,
                portfolio_value=100 * _PRICE / 0.129, today=TODAY,
                market_context={"tone": "bull"}, now_et=MON_10)


@pytest.mark.parametrize("label,det,news,want", _WATCH_CASES, ids=[c[0] for c in _WATCH_CASES])
def test_real_build_macro_trim_on_a_conditional_name_covers_its_restored_watch(
        label, det, news, want):
    with patch.object(db, "deterioration_signals", lambda *a, **k: copy.deepcopy(det)):
        brief = db.build_daily_briefing(**_macro_scene(news))
    assert ce.is_conditional(_of(brief["act_today"])[0])
    assert [i for i in brief["review_list"]
            if (i.get("action") or {}).get("trim_ticker") == "AAA"]     # the macro trim landed on AAA
    assert not _watches(brief["review_list"])
    alt = brief["breach_alternates"]["AAA"]
    assert [(r["action"]["type"], r.get("watch_kind")) for r in alt["review"]] == [want]
    assert alt["review"][0]["action"].get("covered_by") == "AAA"
    v = _recovered(brief)
    w = _watches(list(v["active"]) + list(v["aware"]))
    assert [(i["action"]["type"], i.get("watch_kind")) for i in w] == [want]
    assert w[0]["action"].get("covered_by") == "AAA"


def test_real_build_conditional_name_with_no_trim_keeps_its_plain_restored_watches():
    # nothing sells AAA besides the stop: the WATCHes come back as they always did
    brief = _build(det=[_det("WATCH")], earnings_days=None, w=10.0, score=70.0)
    alt = brief["breach_alternates"]["AAA"]
    assert _kinds(alt["review"]) == ["DETERIORATION_WATCH"]
    assert not alt["review"][0]["action"].get("covered_by")


def test_real_build_definite_stop_alternates_carry_no_covered_by():
    brief = _home_ro(_ro_port(95.0, aaa_weight=SINGLE_NAME_TRIM_TRIGGER), [_det("WATCH")],
                     _watch_news())
    alt = brief["breach_alternates"]["AAA"]
    assert alt["review"] or alt["act"]
    assert not [r for r in alt["review"] if r["action"].get("covered_by")]


def test_the_breach_alternate_pass_reads_the_final_lists_after_risk_off_and_macro():
    src = (_ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    body = src[src.index("def build_daily_briefing"):]
    assert (body.index("act = act + _risk_off") < body.index("_breach_alts = _breach_alternate_pass(")
            < body.index("_result = {"))
    call = body[body.index("_breach_alts = _breach_alternate_pass("):]
    call = call[:call.index(")\n")]
    assert "review=review" in call
    seg = src[src.index("def _breach_alternate_pass"):src.index("def build_daily_briefing")]
    assert "act_sell_cover.sell_cover_summary(act, review)" in seg and "sold=" in seg

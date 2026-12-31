"""B2 chunk 1 (docs/plans/b2-brief-news-pass.md, "Chunk 1"): the Brief's news / watch pass.

Rows: CriticalNewsHidesDetWatch (a critical-news Act card carries the hidden deterioration
Watch's state), DetWatchSilencesNews (a deterioration Watch no longer hides the same name's
negative-news Watch, the headline folds onto it), NewsWatchStopAdvice (the news card states the
stop already in force, never advises a tighter one), PremortemNewsHoldWording (a name with a
fired premortem is not told "Hold for now"). Pure text lives in `news_card_text`.

Every figure that decides something is read from `constants.py` or computed from the inputs;
no network, no DB."""
import copy
import re
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import daily_briefing as db
from stock_analyzer import decision_bucket as dbk
from stock_analyzer import exit_advisor, exit_signal_capture, news_card_text as nct
from stock_analyzer import risk_off_pool, sell_card_owner
from stock_analyzer.act_today_view import act_today_view
from stock_analyzer.constants import (
    NEWS_CRITICAL_MAX_TIER, NEWS_CRITICAL_MIN_HEADLINES, NEWS_SENTIMENT_CRITICAL,
    NEWS_SENTIMENT_WARN, POSITION_SETTLING_DAYS, STOP_RECOVERY_MARGIN_PCT,
)
# the drawdown that sits in the WATCH band is the floor itself (a constants read, not a number)
from stock_analyzer.constants import DETERIORATION_WATCH_DD_PCT as DD_FOR_WATCH
from tests.conftest import make_port_df

pytestmark = pytest.mark.fast

_ROOT = Path(__file__).resolve().parent.parent
_APP = (_ROOT / "app.py").read_text(encoding="utf-8")

TODAY = date(2024, 1, 15)
_TS = 4_000_000_000.0          # a dated item, far inside any window
_WINDOW_START = 1.0
_LABEL = "Mon Jan 1"
_WARN_COMPOUND = (NEWS_SENTIMENT_WARN + NEWS_SENTIMENT_CRITICAL) / 2   # warning, not critical


# -- fixtures -------------------------------------------------------------------------

def _port(gap=None, stop=90.0, stop_type=None):
    df = make_port_df([{"ticker": "XXX", "score": 80.0, "weight": 5.0, "gap_to_stop": gap,
                        "stop": stop},
                       {"ticker": "YYY", "score": 80.0, "weight": 5.0}])
    if stop_type is not None:
        df["Stop Type"] = stop_type
    return df


def _det(ticker="XXX", **kw):
    d = {"ticker": ticker, "tier": "WATCH", "dd_from_peak_pct": 12.0, "peak": 120.0,
         "price": 105.6, "trend_ma": 50, "weight_pct": 10.0, "pnl_pct": 4.0,
         "below_ma_count": 1, "rel_strength": -2.5, "peak_basis": sell_card_owner.BASIS_ENTRY}
    d.update(kw)
    return d


def _crit(ticker="XXX", n=NEWS_CRITICAL_MIN_HEADLINES):
    return [{"ticker": ticker, "title": f"{ticker} bad headline {i}",
             "compound": NEWS_SENTIMENT_CRITICAL - 0.2, "tier": NEWS_CRITICAL_MAX_TIER,
             "ts": _TS + i, "label": "Negative"} for i in range(n)]


def _warn(ticker="XXX", n=1, compound=_WARN_COMPOUND):
    return [{"ticker": ticker, "title": f"{ticker} mild headline {i}", "compound": compound,
             "tier": 3, "ts": _TS + i, "label": "Negative"} for i in range(n)]


def _act(port=None, news=None, det=None, trig=None):
    return db._act_today(port if port is not None else _port(), [], [], news or [], [], TODAY,
                         deterioration=det, premortem_triggers=trig,
                         news_window_start_ts=_WINDOW_START, news_window_label=_LABEL)


def _review(act, port=None, news=None, det=None, held=None):
    return db._review_list(port if port is not None else _port(), news or [], [], held or {},
                           TODAY, portfolio_value=10000.0, act_today=act, deterioration=det,
                           news_window_start_ts=_WINDOW_START, news_window_label=_LABEL)


def _news_card(act, t="XXX"):
    return next((a for a in act if a.get("ticker") == t and a.get("kind") == "critical_news"),
                None)


def _dets(review, t="XXX"):
    return [i for i in review if i.get("ticker") == t
            and (i.get("action") or {}).get("type") == "DETERIORATION_WATCH"]


def _news_watches(review, t="XXX"):
    return [i for i in review if i.get("ticker") == t and i.get("watch_kind") == "news"]


def _pmt(ticker="XXX"):
    return [{"ticker": ticker, "direction": "below", "trigger_price": 90.0,
             "first_breach_date": date(2024, 1, 10), "days_since": 5, "current_price": 85.0}]


# =====================================================================================
# news_card_text: the pure text
# =====================================================================================

# -- stop_fact: every branch ------------------------------------------------------------

@pytest.mark.parametrize("stop", [None, 0, 0.0, -3.0, float("nan")])
def test_stop_fact_no_stop_in_force(stop):
    t = nct.stop_fact(stop, 5.0, "Manual")
    assert "no stop is in force" in t.lower()
    assert "$" not in t


def test_stop_fact_stop_unavailable_label_means_no_stop():
    assert "no stop is in force" in nct.stop_fact(75.0, 5.0, "Stop Unavailable").lower()


def test_stop_fact_gap_above_zero_states_the_stop_and_the_gap():
    t = nct.stop_fact(75.0, 0.5, "Manual")
    assert "your manual stop" in t.lower() and "$75.00" in t and "0.5% below" in t


def test_stop_fact_uses_the_stop_noun_of_the_stop_card():
    assert "your trailing stop" in nct.stop_fact(80.0, 4.0, "Trailing Stop").lower()
    assert "your stop" in nct.stop_fact(80.0, 4.0, None).lower()
    assert "your stop" in nct.stop_fact(80.0, 4.0, float("nan")).lower()   # a NaN label is no label


def test_stop_fact_gap_unmeasured_gives_the_price_only():
    t = nct.stop_fact(75.0, None, "Manual")
    assert "$75.00" in t and "could not be measured" in t
    assert "below" not in t
    assert "could not be measured" in nct.stop_fact(75.0, float("nan"), "Manual")


@pytest.mark.parametrize("gap", [0.0, -0.01, -4.0])
def test_stop_fact_gap_at_or_below_zero_is_time_neutral(gap):
    t = nct.stop_fact(75.0, gap, "Manual")
    assert "at or below your manual stop ($75.00) when this Brief was built" in t
    assert "now" not in t.lower().split() and "currently" not in t.lower()


@pytest.mark.parametrize("args", [(75.0, 0.5, "Manual"), (None, None, None), (75.0, None, "x"),
                                  (75.0, 0.0, "Manual"), (75.0, -2.0, "Trailing Stop")])
def test_stop_fact_never_advises_tightening(args):
    t = nct.stop_fact(*args).lower()
    assert "tighten" not in t and "tighter" not in t and "raise" not in t


# -- directive ---------------------------------------------------------------------------

def test_directive_keeps_the_hold_lead_and_the_stop_fact():
    d = nct.directive("Your stop: $90.00, 10.0% below the price.")
    assert d.startswith("Hold for now.")
    assert "Your stop: $90.00" in d and "Re-evaluate the thesis" in d
    assert "tighter" not in d


def test_directive_for_a_premortem_name_names_the_card_above_and_drops_hold():
    d = nct.directive("Your stop: $90.00, 10.0% below the price.", premortem=True)
    assert "Hold for now" not in d
    assert "this news may be what changed" in d.lower() and "🎯 card for this name" in d
    assert "Your stop: $90.00" in d                      # the stop fact stays


def test_news_card_text_source_never_says_tighten_your_stop():
    src = (_ROOT / "stock_analyzer" / "news_card_text.py").read_text(encoding="utf-8")
    assert "tighten your stop" not in src
    assert "consider setting a tighter manual stop" not in src


# -- det_watch_line / payload -------------------------------------------------------------

def test_det_watch_line_reads_the_payload_trend_not_a_literal():
    d = _det(trend_ma=63)
    line = nct.det_watch_line(d)
    assert "12.0%" in line and "$120.00 peak" in line and "63-day trend" in line
    assert "50" not in line
    assert "2-of-3" in line and "TRIM" in line
    assert line.count("$") == 1                          # one `$`: no LaTeX pair in one field


def test_det_watch_line_appends_the_peak_caveat_on_a_fallback_basis():
    d = _det(peak_basis=sell_card_owner.BASIS_NO_BUY)
    assert sell_card_owner.peak_caveat(sell_card_owner.BASIS_NO_BUY, "XXX") in nct.det_watch_line(d)
    assert "journal" not in nct.det_watch_line(_det(peak_basis=sell_card_owner.BASIS_ENTRY))
    assert "journal" not in nct.det_watch_line(_det(peak_basis=None))   # legacy bundle


@pytest.mark.parametrize("bad", [None, {}, "x", {"tier": "WATCH"}, {"dd_from_peak_pct": 12.0}])
def test_det_watch_line_is_empty_on_a_malformed_payload(bad):
    assert nct.det_watch_line(bad) == ""


def test_det_watch_payload_carries_the_capture_keys():
    p = nct.det_watch_payload(_det())
    assert set(p) == {"dd_from_peak_pct", "peak", "trend_ma", "price", "pnl_pct",
                      "below_ma_count", "rel_strength", "peak_basis"}
    assert p["dd_from_peak_pct"] == 12.0 and p["rel_strength"] == -2.5


# -- det_news_note / without_note -----------------------------------------------------------

def test_det_news_note_wording_singular_and_plural():
    one = nct.det_news_note("bad one", -0.31, 1, _LABEL)
    assert "one negative headline" in one.lower() and "-0.31" in one and "bad one" in one
    many = nct.det_news_note("bad one", -0.31, 3, _LABEL)
    assert "3 negative headlines" in many and "worst -0.31" in many
    assert _LABEL in one and _LABEL in many


def test_without_note_removes_the_note_and_nothing_else():
    note = nct.det_news_note("h", -0.3, 1, _LABEL)
    why = f"Early deterioration. Not an action yet. {note}"
    assert nct.without_note(why, note) == "Early deterioration. Not an action yet."
    assert nct.without_note("plain", note) == "plain"
    assert nct.without_note("plain", "") == "plain"


# -- point_to_stop_card -----------------------------------------------------------------------

def _crit_card(t="XXX"):
    return {"kind": "critical_news", "ticker": t, "directive": "Hold for now. X.",
            "why": "w", "reason": "Hold for now. X. w"}


@pytest.mark.parametrize("typ", ["TIGHTEN_ONLY", "TRIM_AND_TIGHTEN"])
def test_pointer_added_beside_a_same_name_stop_card(typ):
    act = [_crit_card()]
    nct.point_to_stop_card(act, [{"ticker": "XXX", "action": {"type": typ}}])
    assert "📍 stop card" in act[0]["directive"]
    assert "📍 stop card" in act[0]["reason"]          # `reason` follows the directive


@pytest.mark.parametrize("review", [
    [], [{"ticker": "YYY", "action": {"type": "TIGHTEN_ONLY"}}],
    [{"ticker": "XXX", "action": {"type": "WATCH"}}],
    [{"ticker": "XXX", "action": {"type": "DETERIORATION_WATCH"}}],
    [{"ticker": "XXX", "action": {"type": "TRIM_TO_TARGET"}}],
])
def test_no_pointer_without_a_same_name_stop_card(review):
    act = [_crit_card()]
    before = copy.deepcopy(act)
    nct.point_to_stop_card(act, review)
    assert act == before


def test_pointer_is_added_once_and_only_on_news_cards():
    act = [_crit_card(), {"kind": "stop_breach", "ticker": "XXX", "directive": "d"}]
    rv = [{"ticker": "XXX", "action": {"type": "TIGHTEN_ONLY"}}]
    nct.point_to_stop_card(act, rv)
    nct.point_to_stop_card(act, rv)
    assert act[0]["directive"].count("📍 stop card") == 1
    assert act[1]["directive"] == "d"


def test_pointer_survives_junk_inputs():
    nct.point_to_stop_card(None, None)
    nct.point_to_stop_card([None, "x", {}], [None, "x", {"action": "str"}])


# =====================================================================================
# CriticalNewsHidesDetWatch
# =====================================================================================

def test_news_card_trigger_carries_the_det_watch_line_and_keys():
    card = _news_card(_act(news=_crit(), det=[_det()]))
    assert card is not None
    assert nct.det_watch_line(_det()) in card["trigger"]
    assert card["trigger"].startswith("Price")            # the existing trigger stays first
    assert set(card["det_watch"]) == {"dd_from_peak_pct", "peak", "trend_ma", "price",
                                      "pnl_pct", "below_ma_count", "rel_strength", "peak_basis"}
    assert card["det_watch"]["dd_from_peak_pct"] == 12.0


def test_no_det_watch_means_no_line_and_no_key():
    card = _news_card(_act(news=_crit(), det=None))
    assert "det_watch" not in card and "early-deterioration watch" not in card["trigger"]
    card2 = _news_card(_act(news=_crit(), det=[_det("YYY")]))      # another name's Watch
    assert "det_watch" not in card2


def test_fallback_peak_basis_caveat_rides_on_the_news_card_trigger():
    det = [_det(peak_basis=sell_card_owner.BASIS_NO_BUY)]
    card = _news_card(_act(news=_crit(), det=det))
    assert sell_card_owner.peak_caveat(sell_card_owner.BASIS_NO_BUY, "XXX") in card["trigger"]


def test_act_count_is_unchanged_with_or_without_the_det_watch():
    def n_active(det):
        a = _act(news=_crit(), det=det)
        return act_today_view({"act_today": a, "review_list": []}, False, None, {},
                              STOP_RECOVERY_MARGIN_PCT)["n_active"]
    assert n_active([_det()]) == n_active(None) == 1


def test_review_list_still_has_no_det_watch_for_the_name():
    act = _act(news=_crit(), det=[_det()])
    assert _dets(_review(act, det=[_det()])) == []        # one card per name (owner 12-09)


@pytest.mark.parametrize("tier", ["TRIM", "EXIT"])
def test_a_trim_or_exit_tier_builds_its_own_card_and_no_news_card_or_line(tier):
    det = [_det(tier=tier, shares=100.0, trim_floor=8.0, exit_floor=15.0, atr_pct=2.0,
                dollar_pnl=-100.0, sma=110.0)]
    act = _act(news=_crit(), det=det)
    assert _news_card(act) is None
    assert not any("det_watch" in a for a in act)


def test_a_settling_name_gets_no_watch_payload_and_so_no_line():
    # the guard needs no code of its own: the classifier returns no WATCH for a settling name
    kw = dict(dd_from_peak_pct=DD_FOR_WATCH, atr_pct=1.0, trend_broken_now=True,
              below_ma_count=1, rel_strength=-1.0, price=100.0, avg_cost=90.0,
              dollar_pnl=100.0)
    assert exit_advisor.classify_deterioration_tier(
        age_days=POSITION_SETTLING_DAYS - 1, **kw) is None
    assert exit_advisor.classify_deterioration_tier(
        age_days=POSITION_SETTLING_DAYS, **kw) == exit_advisor.WATCH
    assert exit_advisor.classify_deterioration_tier(age_days=None, **kw) == exit_advisor.WATCH
    # ... and with no payload (settling) the news card has no line
    assert "det_watch" not in _news_card(_act(news=_crit(), det=[]))


def test_det_watch_line_never_lands_on_a_trim_card_via_critical_news_as_risk():
    card = {"kind": "critical_news", "ticker": "XXX", "directive": "d", "why": "w",
            "trigger": "t", "news_headline": "h", "news_compound": -0.5,
            "det_watch": nct.det_watch_payload(_det()),
            "risk_flags": [{"title": "Sector", "recommendation": "Trim."}]}
    assert "det_watch" in dbk._NEWS_ONLY_KEYS
    out = dbk.critical_news_as_risk(card)
    assert out is not None and "det_watch" not in out and "trigger" not in out


def test_reconcile_act_drops_the_whole_news_card_beside_a_reduce_call():
    card = {"_source": "act", "kind": "critical_news", "ticker": "XXX", "directive": "d",
            "why": "w", "trigger": "TRIGGER-LINE", "det_watch": nct.det_watch_payload(_det())}
    trim = {"_source": "act", "kind": "deterioration_trim", "ticker": "XXX", "why": "trim why"}
    out = dbk._reconcile_act([card, trim])
    assert [i["kind"] for i in out] == ["deterioration_trim"]
    assert "TRIGGER-LINE" not in str(out) and "det_watch" not in str(out)


# -- the risk-off fold (build_daily_briefing) ------------------------------------------------

_SPY_DOWN = pd.DataFrame({"Close": [200.0 - i * 0.5 for i in range(250)]})
_RO_TICKERS = [("AAA", 20.0, 2.0), ("BBB", 18.0, 1.9), ("CCC", 15.0, 1.8), ("DDD", 12.0, 1.7)]


def _ro_port():
    return pd.DataFrame([
        {"Ticker": t, "Weight (%)": w, "Price": 100.0, "Shares": 10.0 + i * 7, "P&L (%)": 5.0,
         "Gap to Stop (%)": 10.0, "Stop": 90.0, "Stop Type": "Trailing Stop", "Score": 60.0,
         "Avg Cost": 80.0} for i, (t, w, _b) in enumerate(_RO_TICKERS)])


def _ro_held():
    return {t: {"risk_metrics": {"beta": b}} for t, _w, b in _RO_TICKERS}


def _ro_brief(monkeypatch, act=(), review=()):
    monkeypatch.setattr(db, "_act_today", lambda *a, **k: copy.deepcopy(list(act)))
    monkeypatch.setattr(db, "_review_list", lambda *a, **k: copy.deepcopy(list(review)))
    monkeypatch.setattr(db, "_grow_today", lambda *a, **k: {})
    monkeypatch.setattr(db, "deterioration_signals", lambda *a, **k: {})
    return db.build_daily_briefing(
        _ro_port(), [], [], [], [], _ro_held(), None, 10000.0, date(2026, 10, 16),
        fragility={"severity": "fragile"}, spy_trend_df=_SPY_DOWN, vix_level=14.0)


def test_a_risk_off_fold_of_the_news_card_leaves_no_det_line_on_the_trim(monkeypatch):
    news = {"kind": "critical_news", "ticker": "AAA", "priority": "high", "icon": "🚨",
            "action": "Watch — Critical News", "directive": "Hold for now.", "why": "w",
            "trigger": "TRIGGER-LINE", "news_headline": "h", "news_compound": -0.6,
            "det_watch": nct.det_watch_payload(_det("AAA"))}
    brief = _ro_brief(monkeypatch, act=[news])
    aaa = [i for i in brief["act_today"] if i.get("ticker") == "AAA"]
    assert [i["kind"] for i in aaa] == ["risk_off_derisk"]
    assert "TRIGGER-LINE" not in str(aaa) and "det_watch" not in str(aaa)
    assert exit_signal_capture.watch_payloads(brief) == []   # folded: no WATCH row


# =====================================================================================
# watch_payloads
# =====================================================================================

def test_watch_payloads_one_row_from_the_act_card_det_watch():
    act = _act(news=_crit(), det=[_det()])
    out = exit_signal_capture.watch_payloads({"act_today": act, "review_list": []})
    assert out == [{"ticker": "XXX", "price": 105.6, "dd_from_peak_pct": 12.0,
                    "pnl_pct": 4.0, "below_ma_count": 1, "rel_strength": -2.5}]


def test_watch_payloads_same_shape_from_the_review_path():
    review = _review([], det=[_det()])
    assert len(_dets(review)) == 1
    out = exit_signal_capture.watch_payloads({"act_today": [], "review_list": review})
    assert out == [{"ticker": "XXX", "price": 105.6, "dd_from_peak_pct": 12.0,
                    "pnl_pct": 4.0, "below_ma_count": 1, "rel_strength": -2.5}]


def test_watch_payloads_none_for_a_news_card_without_a_det_watch():
    act = _act(news=_crit(), det=None)
    assert exit_signal_capture.watch_payloads({"act_today": act, "review_list": []}) == []


def test_watch_payloads_dedups_a_name_and_skips_junk():
    card = {"kind": "critical_news", "ticker": "XXX", "det_watch": nct.det_watch_payload(_det())}
    rv = {"ticker": "XXX", "action": {"type": "DETERIORATION_WATCH"}, "price": 1.0}
    out = exit_signal_capture.watch_payloads({"act_today": [card, "x", None, {"kind": "stop_breach"}],
                                              "review_list": [rv, "x", None, {"action": "s"}]})
    assert [r["ticker"] for r in out] == ["XXX"]
    for bad in (None, {}, "x", {"act_today": None, "review_list": "no"}):
        assert exit_signal_capture.watch_payloads(bad) == []


def test_watch_payloads_skips_a_row_with_no_ticker():
    rv = {"ticker": "", "action": {"type": "DETERIORATION_WATCH"}}
    assert exit_signal_capture.watch_payloads({"act_today": [], "review_list": [rv]}) == []


def test_app_capture_loops_both_iterate_watch_payloads():
    assert _APP.count("_exit_signal_capture.watch_payloads(") == 2
    # the old review-only DETERIORATION_WATCH scans are gone from both loops
    assert '_action.get("type") != "DETERIORATION_WATCH"' not in _APP
    assert '_rl_action.get("type") == "DETERIORATION_WATCH"' not in _APP


# =====================================================================================
# DetWatchSilencesNews
# =====================================================================================

def _det_only_review(news, extra_items=None, act=None):
    """The Review list for a name with a deterioration Watch and `news` headlines."""
    return _review(act if act is not None else [], news=news, det=[_det()])


def test_det_only_name_with_a_warning_headline_folds_onto_the_watch_no_second_card():
    review = _det_only_review(_warn())
    dets = _dets(review)
    assert len(dets) == 1 and _news_watches(review) == []
    w = dets[0]
    assert w["det_news_headline"] == "XXX mild headline 0"
    assert w["det_news_n_negative"] == 1 and w["det_news_window_label"] == _LABEL
    assert w["det_news_compound"] == pytest.approx(_WARN_COMPOUND)
    assert w["det_news_note"] and w["det_news_note"] in w["why"]
    assert "watch_kind" not in w                          # never news-only (owner 12-09)
    assert w["action"]["type"] == "DETERIORATION_WATCH"
    assert not dbk.is_news_only_card(w)


def test_the_monitoring_count_is_unchanged_by_the_fold():
    with_news = _det_only_review(_warn())
    without = _det_only_review([])
    n = lambda r: len([i for i in r if i.get("ticker") == "XXX"])   # noqa: E731
    assert n(with_news) == n(without) == 1


def test_plural_headlines_count_on_the_note():
    review = _det_only_review(_warn(n=3))
    assert review and _dets(review)[0]["det_news_n_negative"] == 3
    assert "3 negative headlines" in _dets(review)[0]["det_news_note"]


def test_a_name_without_a_det_watch_still_gets_its_news_watch():
    review = _review([], news=_warn())                     # no deterioration at all
    assert len(_news_watches(review)) == 1 and _dets(review) == []


def test_no_headline_means_no_det_news_keys():
    w = _dets(_det_only_review([]))[0]
    assert not any(k.startswith("det_news_") for k in w)


def test_an_act_sell_card_keeps_the_det_watch_hidden_and_no_fold():
    act = [{"kind": "sell_signal", "ticker": "XXX", "priority": "high"}]
    review = _det_only_review(_warn(), act=act)
    assert _dets(review) == [] and _news_watches(review) == []


def test_a_critical_news_act_card_owns_the_headline_no_fold_no_news_watch():
    act = _act(news=_crit(), det=[_det()])
    review = _review(act, news=_crit(), det=[_det()])
    assert _dets(review) == [] and _news_watches(review) == []


def test_tighten_only_on_the_name_keeps_silencing_the_news():
    # gap 3.0 (inside the at-risk band), stop 97 vs a tightened level of 98.5 -> TIGHTEN_ONLY
    df = make_port_df([{"ticker": "XXX", "weight": 5.0, "price": 100.0, "shares": 100,
                        "gap_to_stop": 3.0, "stop": 97.0}])
    review = db._review_list(df, _warn(), [], {"XXX": {"atr": 1.0}}, TODAY,
                             portfolio_value=200_000.0, act_today=[], deterioration=[_det()],
                             news_window_start_ts=_WINDOW_START, news_window_label=_LABEL)
    assert [i for i in review if (i.get("action") or {}).get("type") == "TIGHTEN_ONLY"]
    assert _news_watches(review) == []
    assert not any("det_news_headline" in i for i in _dets(review))


def test_a_review_trim_on_the_name_keeps_silencing_the_news():
    # an earnings-week trim lands on XXX beside its det Watch
    held = {"XXX": {"earnings": "2024-01-18"}}
    port = make_port_df([{"ticker": "XXX", "weight": 30.0, "score": 80.0, "price": 100.0,
                          "shares": 100}])
    review = db._review_list(port, _warn(), [], held, TODAY, portfolio_value=100_000.0,
                             act_today=[], deterioration=[_det()],
                             news_window_start_ts=_WINDOW_START, news_window_label=_LABEL)
    kinds = {(i.get("action") or {}).get("type") for i in review if i.get("ticker") == "XXX"}
    if kinds & {"TRIM_TO_TARGET", "TRIM_AND_TIGHTEN", "TIGHTEN_ONLY"}:
        assert _news_watches(review) == []
        assert not any("det_news_headline" in i for i in _dets(review))
    else:                                                  # the fixture didn't trim: say so loudly
        pytest.fail(f"fixture built no same-name trim: {kinds}")


def test_a_macro_trim_of_the_name_keeps_silencing_the_news(monkeypatch):
    # the macro pre-event trim runs after the news block and names its target in
    # action.trim_ticker (the item-level ticker is None): it must still silence the fold
    # (the final recompute). AAA is the weakest affected name, so the trim lands on it.
    monkeypatch.setattr("stock_analyzer.macro_calendar.affected_sectors", lambda _c: ["Tech"])
    from stock_analyzer.macro_calendar import HIGH as MC_HIGH
    book = pd.DataFrame(
        [{"Ticker": t, "Sector": "Tech", "Weight (%)": w, "Score": sc, "Shares": 10.0,
          "Price": 100.0, "Score Available": True}
         for t, w, sc in (("AAA", 15.0, 60.0), ("BBB", 15.0, 65.0), ("CCC", 10.0, 70.0))]
        + [{"Ticker": "ZZZ", "Sector": "Energy", "Weight (%)": 60.0, "Score": 70.0,
            "Shares": 10.0, "Price": 100.0, "Score Available": True}])
    ev = {"date": "2024-01-16", "impact": MC_HIGH, "category": "Inflation", "event": "CPI",
          "affected_tickers": ["AAA", "BBB", "CCC"]}
    review = db._review_list(book, _warn("AAA"), [ev], {}, TODAY, portfolio_value=10_000.0,
                             act_today=[], deterioration=[_det("AAA")],
                             news_window_start_ts=_WINDOW_START, news_window_label=_LABEL)
    assert [i for i in review
            if str((i.get("action") or {}).get("trim_ticker") or "") == "AAA"]
    assert _dets(review, "AAA") and not any("det_news_headline" in i for i in _dets(review, "AAA"))
    assert _news_watches(review, "AAA") == []


def test_the_final_recompute_counts_trim_ticker_but_not_a_det_watch(monkeypatch):
    # a macro-style item (ticker None, action.trim_ticker) appended by the last block
    # must silence the pending fold; a plain det Watch must not
    real = db.brief_trim_merge.one_trim_per_name

    def inject(items):
        items = real(items)
        items.append({"ticker": None, "priority": "high", "headline": "macro",
                      "action": {"type": "PROTECTIVE_TRIM", "trim_ticker": "XXX"}})
        return items
    monkeypatch.setattr(db.brief_trim_merge, "one_trim_per_name", inject)
    review = _det_only_review(_warn())
    assert not any("det_news_headline" in i for i in _dets(review))
    assert _news_watches(review) == []


def test_review_news_watch_by_ticker_excludes_a_folded_name():
    review = _det_only_review(_warn())
    assert "XXX" not in dbk.review_news_watch_by_ticker(review)


def test_add_gating_is_unchanged_the_det_watch_names_the_ticker():
    review = _det_only_review(_warn())
    assert "XXX" in dbk.add_blocking_cards([], review)


def test_detector_news_flags_still_flag_the_folded_name():
    from stock_analyzer import held_news_check as hnc
    held = {"XXX", "YYY"}
    warn = hnc.warning_news_by_ticker(_warn(), held, _WINDOW_START, exclude=set())
    flags = hnc.news_flags_from_detectors({}, warn)
    assert flags["XXX"]["level"] == "warning"


def test_no_none_ticker_in_the_actioned_sets():
    # a macro Act card has ticker None: "NONE" must not enter the silencing set
    act = [{"kind": "macro", "ticker": None, "priority": "high"}]
    review = _review(act, news=_warn("NONE"), det=None, port=make_port_df(
        [{"ticker": "NONE", "weight": 5.0, "score": 80.0}]))
    assert len(_news_watches(review, "NONE")) == 1        # a real ticker "NONE" is not silenced


# -- the risk-off loop ----------------------------------------------------------------------------

def _folded_det_watch(ticker="AAA"):
    note = nct.det_news_note("NEWS-HEADLINE", -0.31, 1, _LABEL)
    return {"ticker": ticker, "priority": "low", "icon": "👁️", "headline": "h",
            "action": {"type": "DETERIORATION_WATCH"},
            "why": f"Early deterioration. Not an action yet. {note}", "trigger": "t",
            "weight": 20.0, "det_news_headline": "NEWS-HEADLINE", "det_news_compound": -0.31,
            "det_news_n_negative": 1, "det_news_window_label": _LABEL, "det_news_note": note}


def test_a_risk_off_name_takes_the_headline_off_the_watch_onto_the_trim(monkeypatch):
    brief = _ro_brief(monkeypatch, review=[_folded_det_watch("AAA")])
    ro = next(i for i in brief["act_today"] if i.get("kind") == "risk_off_derisk"
              and i["ticker"] == "AAA")
    assert "NEWS-HEADLINE" in ro[dbk.NEWS_FOLD_NOTE_KEY]       # the headline shows once, here
    w = next(i for i in brief["review_list"] if i.get("ticker") == "AAA")
    assert "NEWS-HEADLINE" not in w["why"]                     # ... and not on the Watch
    assert not any(k.startswith("det_news_") for k in w)
    assert w["action"]["type"] == "DETERIORATION_WATCH"
    assert w["action"]["covered_by"] == "AAA"                  # settle_brief's cover is kept


def test_a_name_without_a_risk_off_trim_keeps_its_det_news(monkeypatch):
    brief = _ro_brief(monkeypatch, review=[_folded_det_watch("ZZZ")])
    w = next(i for i in brief["review_list"] if i.get("ticker") == "ZZZ")
    assert w["det_news_headline"] == "NEWS-HEADLINE" and "NEWS-HEADLINE" in w["why"]


# =====================================================================================
# NewsWatchStopAdvice
# =====================================================================================

def test_news_card_directive_states_the_stop_in_force():
    card = _news_card(_act(port=_port(gap=10.0, stop=90.0, stop_type="Manual"),
                           news=_crit()))
    assert "your manual stop" in card["directive"].lower() and "$90.00" in card["directive"]
    assert "10.0% below" in card["directive"]
    assert "tighter" not in card["directive"] and "tighten" not in card["directive"]
    assert card["directive"].startswith("Hold for now.")


def test_news_card_with_no_stop_says_so():
    port = _port(gap=None, stop=None, stop_type="Stop Unavailable")
    port["Stop"] = float("nan")
    card = _news_card(_act(port=port, news=_crit()))
    assert "no stop is in force" in card["directive"].lower()


def test_news_card_gap_unmeasured_names_the_price_only():
    card = _news_card(_act(port=_port(gap=None, stop=90.0, stop_type="Manual"), news=_crit()))
    assert "$90.00" in card["directive"] and "could not be measured" in card["directive"]


def test_news_card_synthesised_reason_follows_the_new_directive():
    card = _news_card(_act(port=_port(gap=10.0, stop=90.0, stop_type="Manual"), news=_crit()))
    assert card["directive"] in card["reason"] and "tighter" not in card["reason"]


def test_pointer_lands_in_the_build_beside_a_same_name_tighten_card():
    df = make_port_df([{"ticker": "XXX", "weight": 5.0, "price": 100.0, "shares": 100,
                        "gap_to_stop": 3.0, "stop": 97.0}])
    act = db._act_today(df, [], [], _crit(), [], TODAY, news_window_start_ts=_WINDOW_START,
                        news_window_label=_LABEL)
    review = db._review_list(df, [], [], {"XXX": {"atr": 1.0}}, TODAY, portfolio_value=200_000.0,
                             act_today=act, news_window_start_ts=_WINDOW_START,
                             news_window_label=_LABEL)
    assert [i for i in review if (i.get("action") or {}).get("type") == "TIGHTEN_ONLY"]
    nct.point_to_stop_card(act, review)
    card = _news_card(act)
    assert "📍 stop card" in card["directive"] and "📍 stop card" in card["reason"]


def test_build_daily_briefing_wires_the_pointer_after_review_list():
    src = (_ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    assert src.count("news_card_text.point_to_stop_card(") == 2   # main pass + breach-alt pass


def test_breach_alternate_pass_words_a_gap_at_or_below_zero_time_neutrally():
    port = _port(gap=-1.0, stop=90.0, stop_type="Manual")
    act = db._act_today(port, [], [], _crit(), [], TODAY, news_window_start_ts=_WINDOW_START,
                        news_window_label=_LABEL, skip_breach={"XXX"})
    card = _news_card(act)
    assert card is not None
    assert "at or below your manual stop ($90.00) when this Brief was built" in card["directive"]
    assert "tighter" not in card["directive"]


def test_news_watch_trigger_drops_the_tighter_stop_forecast():
    review = _review([], news=_warn())
    w = _news_watches(review)[0]
    assert w["trigger"].endswith("→ Act Today critical news.")
    assert "tighter" not in w["trigger"]


# =====================================================================================
# PremortemNewsHoldWording
# =====================================================================================

def test_premortem_plus_news_directive_names_the_target_card_not_hold():
    act = _act(news=_crit(), trig=_pmt())
    kinds = sorted(a["kind"] for a in act if a["ticker"] == "XXX")
    assert kinds == ["critical_news", "premortem_triggered"]       # both cards stay (Q4)
    card = _news_card(act)
    assert "Hold for now" not in card["directive"]
    assert "🎯 card for this name" in card["directive"]
    assert "Your stop" in card["directive"] or "stop" in card["directive"]   # fact stays


def test_news_without_a_premortem_keeps_the_hold_lead():
    assert _news_card(_act(news=_crit()))["directive"].startswith("Hold for now.")


def test_a_premortem_on_another_name_does_not_change_this_names_directive():
    act = _act(news=_crit(), trig=_pmt("YYY"))
    assert _news_card(act)["directive"].startswith("Hold for now.")


# =====================================================================================
# wiring pins
# =====================================================================================

def test_news_card_text_is_a_gate_file():
    import sys
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/news_card_text.py" in p._GATE_FILES


def test_det_watch_is_a_news_only_key():
    assert "det_watch" in dbk._NEWS_ONLY_KEYS


def test_synth_schema_ver_is_77_and_keeps_this_chunks_reason_as_was_66():
    # B2 C2 bumped 66 -> 67, #25 67 -> 68, ReportDayAhead 68 -> 69, batch 1d 69 -> 70, ClusterWeightUncapped C2a 70 -> 71, ClusterWeightUncapped C4b 71 -> 72, RiskOffRepeatsAfterLog C1 72 -> 73, RiskOffCompoundsAcrossSessions C2 73 -> 74, A4 C2 74 -> 75, FixedPctTrimRepeatsAfterLog C1 75 -> 76, A4 C3b-1 76 -> 77;
    # this chunk's reason stays in the line under "was 66:"
    m = re.search(r"_SYNTH_SCHEMA_VER = (\d+)  # bumped: .*?; was 72: ([^;]*); was 71: ([^;]*); was 70: ([^;]*); was 69: ([^;]*); was 68: ([^;]*); was 67: ([^;]*); was 66: ([^;]*);", _APP)
    assert m and m.group(1) == "93"   # 92 -> 93 by D1 C6 (D2); 91 -> 92 by WatchlistHeldSetIgnoresBroker A1; 90 -> 91 by B-W1; 89 -> 90 by DisputeGraceRepeats (S2b day 2); 88 -> 89 by CondClauseNotRebased (B-F); 87 -> 88 by XcheckStraddleStop (S2b); 86 -> 87 by FallingNameEnterNow D1 C3+C4; 85 -> 86 by WithheldCompositeSellUnchecked (S1); 84 -> 85 by MacroTrimRepeatsAfterLog (S3); 83 -> 84 by BreachBuildMarginSplit (S2a); 79 -> 80 by A6 C2, 80 -> 81 by RiskAdvisorElevatedVsRoom C3, 81 -> 82 by XcheckGrowTodaySize C3b, 82 -> 83 by WatchlistFitBlockHedge + GroupCapUnnamedBehindHold C3
    assert "critical-news" in m.group(8) or "news" in m.group(8)


def test_no_new_literal_threshold_in_news_card_text():
    src = (_ROOT / "stock_analyzer" / "news_card_text.py").read_text(encoding="utf-8")
    assert "from stock_analyzer.constants" not in src          # nothing here decides on a value
    assert risk_off_pool._WATCH_TYPES == frozenset({"WATCH", "DETERIORATION_WATCH"})


def test_det_news_note_keeps_a_multiline_headline_on_one_line():
    """B2 C1 review note 1: a blank line inside a raw feed headline would end the card's HTML
    block in st.markdown; the note collapses all whitespace."""
    from stock_analyzer import news_card_text
    note = news_card_text.det_news_note("Shares fall\n\nafter  guidance $5 cut", -0.4, 1, "Fri Dec 11")
    assert "\n" not in note
    assert '"Shares fall after guidance $5 cut"' in note
    assert '"news"' in news_card_text.det_news_note("  \n ", -0.4, 1, "Fri Dec 11")

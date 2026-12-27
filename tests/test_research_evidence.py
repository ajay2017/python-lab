"""A8 ResearchReportPack C1-b2a: `research_report.build_evidence`, the evidence sections under the
decision (position, score parts, price levels, exit plan, news, company figures, analyst figures).

Pinned here: the key set is disjoint from `build_core`'s; every section carries a state and a why for
every `by`; garbage in any argument still returns every key; a section that raises is unavailable,
logged and isolated; the entry zone and the exit plan show only for the calls that own them (a
not-held Buy; a held name whose call isn't a sale); no scenario card, no rating word, no "today"
beside the decision; the score parts reproduce the engine's own points per line and say "N of M
points" only; the held "reached" marks come from the stop's own ratchet label, never from the
current gain. No network, no DB, no app.py.
"""
from __future__ import annotations

import copy
import datetime
import logging
import re

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import etf_scoring, portfolio, targets, technicals, valuation_target
from stock_analyzer import buy_decision as bd
from stock_analyzer import research_report as rr
from stock_analyzer import constants as C
from stock_analyzer.constants import (
    VALUATION_COVERAGE_FRESH_DAYS, VALUATION_PT_MAX_TARGET_RATIO, VALUATION_PT_MIN_ANALYSTS,
)
from stock_analyzer.fundamentals import business_quality_score
from stock_analyzer.risk import atr_stop_loss
from stock_analyzer.scoring import combined_score
from stock_analyzer.sentiment import sentiment_score_0_100
from stock_analyzer.technicals import compute_indicators, technical_score
from stock_analyzer.valuation import valuation_score
from tests import test_buy_decision as TB
from tests.test_research_report import (
    BANNED, HOME_AT, HOME_ROW, T, _by_cases, _buy_rl, _held_rl, _rl, _tree, _walk_strings,
    _with_decision,
)

pytestmark = pytest.mark.fast

EV = tuple(rr.EVIDENCE_SECTIONS)        # the 7 b2a sections plus the 4 time-bound ones (b2b)
BAD_WORDS = BANNED + ("lost", "missed", "short of")
RATING_WORDS = ("strong buy", "buy", "hold", "sell", "underperform", "outperform", "consensus")
ALLOWED_TODAY = ("No entry zone: the decision above isn't Buy today.",)
BUY_DAY_ENGINE_NOTE = ("Bought today: the stop is your fill price \\$45.20 minus 2 × ATR (from the "
                       "last completed session). From the next session it is rebuilt from the "
                       "completed closes.")


# ───────────────────────────── fixtures ─────────────────────────────
def _ohlcv(n=120, seed=7):
    rng = np.random.default_rng(seed)
    close = 100 + np.cumsum(rng.normal(0.1, 1.2, n))
    idx = pd.bdate_range("2026-06-01", periods=n)
    return pd.DataFrame({"Open": close - 0.2, "High": close + 1.0, "Low": close - 1.0,
                         "Close": close, "Volume": rng.integers(900_000, 1_100_000, n)}, index=idx)


FIN = {"revenue_growth": 0.15, "earnings_growth": 0.22, "profit_margins": 0.18,
       "return_on_equity": 0.3, "current_ratio": 1.8, "debt_to_equity": 45.0, "forward_pe": 24.0,
       "pe_ratio": 30.0, "fcf_yield": 3.4, "52_week_high": 130.0, "52_week_low": 80.0,
       "analyst_target": 115.0, "target_high": 140.0, "target_low": 95.0, "recommendation": 2.1,
       "num_analyst_opinions": 22, "short_pct_float": 2.5, "held_pct_insiders": 4.1,
       "held_pct_institutions": 70.0}
HEADS = [
    {"headline": "NEWT beats estimates", "score": 0.5, "label": "Positive", "url": "https://x/1"},
    {"headline": "NEWT faces a probe", "score": -0.4, "label": "Negative", "url": "https://x/2"},
    {"headline": "NEWT opens a plant", "score": 0.0, "label": "Neutral", "url": "https://x/3"},
]
SR = {"resistances": [112.0, 108.5, 105.0], "supports": [90.0, 92.5, 94.0],
      "nearest_resistance": 105.0, "nearest_support": 94.0}
TARGETS = {"bull": 125.0, "base": 112.5, "bear": 90.0, "base_source": "analyst",
           "base_pct": 12.5, "bull_pct": 25.0, "bear_pct": -10.0, "base_note": "n"}
NOW_TS = datetime.datetime(2026, 12, 21, 9, 30, tzinfo=TB.ET).timestamp()


def _eb(sector="Technology", **over):
    """A self-consistent equity bundle: every stored score is the engine's own on the data below."""
    df = compute_indicators(_ohlcv())
    t_score, t_sig = technical_score(df)
    bq_score, bq_sig = business_quality_score(FIN, sector)
    analyst = {"avg_pt": 115.0, "pt_tag": "provider", "consensus_label": "Buy",
               "has_coverage": True, "consensus_tag": "your saved research, 2 firms"}
    val_score, val_sig, val_ok = valuation_score(FIN, analyst, 100.0, sector)
    avg_sent = 0.033
    s_score = sentiment_score_0_100(avg_sent)
    choice = valuation_target.choose_pt_target(
        115.0, 22, "yfinance", "2026-12-18", False, [], 100.0,
        min_analysts=VALUATION_PT_MIN_ANALYSTS, max_ratio=VALUATION_PT_MAX_TARGET_RATIO)
    stop, atr = atr_stop_loss(df)
    b = {"df": df, "t_score": t_score, "t_signals": t_sig, "t_available": True, "t_bars": len(df),
         "bq_score": bq_score, "bq_signals": bq_sig, "val_score": val_score, "val_signals": val_sig,
         "val_analyst_data": analyst, "val_pt_choice": choice, "bq_available": True,
         "val_available": val_ok, "fundamentals_available": True, "s_score": s_score,
         "avg_sent": avg_sent, "headlines": copy.deepcopy(HEADS),
         "total": combined_score(t_score, bq_score, val_score, s_score), "financials": dict(FIN),
         "current_price": 100.0, "atr": 2.5, "stop": 95.0, "entry_lo": 98.0, "entry_hi": 101.0,
         "targets": dict(TARGETS), "sr": copy.deepcopy(SR), "sector": sector, "news_status": "ok",
         "news_unrelated_n": 0, "fund_source": "live", "fund_cache_age_days": 0,
         "info_source": None, "stale_as_of": None, "asset_type": "equity",
         "earnings_resolved": {"state": "date", "date": "2027-01-14", "disagree": None}}
    del stop, atr
    b.update(over)
    return b


def _etf_eb(**over):
    df = compute_indicators(_ohlcv())
    t_score, t_sig = technical_score(df)
    cost = etf_scoring.expense_ratio_score(0.09)
    b = {"df": df, "t_score": t_score, "t_signals": t_sig, "t_available": True, "t_bars": len(df),
         "asset_type": "etf", "etf_available": True, "etf_facts": {"net_expense_ratio": 0.09},
         "etf_cost_score": cost, "etf_total": etf_scoring.etf_composite(t_score, cost),
         "current_price": 100.0, "atr": 2.5, "stop": 95.0, "sr": copy.deepcopy(SR),
         "targets": dict(TARGETS), "financials": dict(FIN), "news_status": "ok", "headlines": []}
    b.update(over)
    return b


def _ev(rl, **over):
    kw = dict(ticker=T, now_et=TB.NOW, today=TB.TODAY)
    kw.update(over)
    if "bundle" not in kw:
        kw["bundle"] = _eb()
    return rr.build_evidence(rl, **kw)


def _home(**over):
    return {**HOME_ROW, "Avg Cost": 80.0, "Market Value": 1000.0, "P&L ($)": 200.0,
            "P&L (%)": 25.0, "Stop Type": "Trailing Stop", **over}


def _by(monkeypatch):
    return dict((by, rl) for by, rl in _by_cases(monkeypatch))


def _all_strings(out):
    return list(_walk_strings({k: v for k, v in out.items() if k != "ticker"}))


def _every_evidence(monkeypatch):
    outs = []
    for _by_name, rl in _by_cases(monkeypatch):
        for hr in (None, _home()):
            outs.append(_ev(rl, home_row=hr, home_built_at=HOME_AT))
            outs.append(_ev(rl, home_row=hr, bundle=_eb(news_status="none", headlines=[])))
    outs.append(_ev(_buy_rl(), saved_research=[{"article_date": "2026-12-01", "company": "NEWT Inc",
                                                 "avg_pt": 120.0, "low_pt": 100.0,
                                                 "high_pt": 140.0}]))
    outs.append(_ev(_buy_rl(), saved_research=pd.DataFrame()))
    outs.append(_ev(_rl_news(_items()), bundle=_eb(news_unrelated_n=2, info_source="fmp",
                                                   fund_source="cache", fund_cache_age_days=3)))
    for res in ({"state": "failed", "reason": "read_failed"}, {"state": "no_date"},
                {"state": "reported", "last_reported": "2026-12-01"}, {"state": "date",
                 "date": "2026-12-21", "disagree": None}):
        outs.append(_ev(_buy_rl(), bundle=_eb(earnings_resolved=res)))
    for basis in ("full", "prior_session", None, "buy_day"):
        outs.append(_ev(_held_rl(), home_row=_held_stop_row(
            **{"Stop Basis": basis, "Stop Note": BUY_DAY_ENGINE_NOTE})))
    fd = TB._decide(bundle=TB._etf_bundle("Buy"))
    outs.append(_ev(_rl(fd, TB._rv(fd)), bundle=_etf_eb()))
    outs.append(_ev({}, bundle={}))
    outs.append(_ev(None, bundle=None))
    return outs


# ═══════════════ the builder contract ═══════════════════════════════════════════════════
def test_the_key_set_is_every_evidence_section_and_disjoint_from_the_core():
    out = _ev(_buy_rl())
    assert set(out) == {"ticker", *EV} and len(EV) == 11
    assert set(rr.EVIDENCE_SECTIONS).isdisjoint(rr.SECTIONS)
    assert set(out) - {"ticker"} == set(EV)


def test_every_section_carries_a_state_and_a_why_for_every_by(monkeypatch):
    for by, rl in _by_cases(monkeypatch):
        for hr in (None, _home()):
            out = _ev(rl, home_row=hr)
            for s in EV:
                assert out[s]["state"] in rr.SECTION_STATES and "why" in out[s], (by, s)


def test_the_builder_never_mutates_its_arguments(monkeypatch):
    for by, rl in _by_cases(monkeypatch):
        b, hr = _eb(), _home()
        before_rl, before_b = copy.deepcopy(rl), copy.deepcopy({k: v for k, v in b.items()
                                                                if k != "df"})
        df_before = b["df"].copy()
        _ev(rl, bundle=b, home_row=hr, home_built_at=HOME_AT)
        assert rl == before_rl, by
        assert {k: v for k, v in b.items() if k != "df"} == before_b, by
        assert b["df"].equals(df_before) and hr == _home(), by


_GARBAGE = (None, "x", "", 3, -1.5, float("nan"), True, [], [1], (), {}, {"a": 1}, object(),
            frozenset(), {"decision": {}, "view": {}}, {"decision": 5, "view": "x", "book": 3})


def test_garbage_for_every_argument_still_returns_every_key():
    base = dict(ticker=T, bundle=_eb(), now_et=TB.NOW, today=TB.TODAY, home_row=_home(),
                home_built_at=HOME_AT, saved_research=[])
    rl = _buy_rl()
    for name in base:
        for bad in _GARBAGE:
            out = rr.build_evidence(rl, **{**base, name: bad})
            assert set(out) == {"ticker", *EV}, (name, bad)
            for s in EV:
                assert out[s]["state"] in rr.SECTION_STATES and "why" in out[s], (name, bad, s)
    for bad in _GARBAGE:
        out = rr.build_evidence(bad, **base)
        assert set(out) == {"ticker", *EV}, bad


def test_garbage_inside_the_relay_still_returns_every_key(monkeypatch):
    for by, rl in _by_cases(monkeypatch):
        for key in ("decision", "inputs", "size", "vi", "view", "book", "run"):
            for bad in (None, "x", 3, [], {}):
                out = rr.build_evidence({**rl, key: bad}, ticker=T, bundle=_eb(), now_et=TB.NOW,
                                        today=TB.TODAY, home_row=_home())
                assert set(out) == {"ticker", *EV}, (by, key, bad)


@pytest.mark.parametrize("name", ["_position", "_score_parts", "_levels", "_exit_plan", "_news",
                                  "_fundamentals", "_analysts"])
def test_a_section_that_raises_is_unavailable_logged_and_isolated(monkeypatch, caplog, name):
    def boom(c):
        raise RuntimeError("x")
    ok = _ev(_buy_rl(), home_row=_home())
    monkeypatch.setattr(rr, name, boom)
    with caplog.at_level(logging.WARNING, logger="stock_analyzer.research_report"):
        out = _ev(_buy_rl(), home_row=_home())
    assert out[name.lstrip("_")] == {"state": "unavailable",
                                     "why": "this part of the report couldn't be built"}
    assert [r for r in caplog.records if r.exc_info]
    for s in EV:
        if s != name.lstrip("_"):
            assert out[s] == ok[s], s


@pytest.mark.parametrize("bad", ["mystery", None, "", 3, ["buy"]])
def test_an_unknown_by_gives_no_zone_a_closed_exit_plan_and_unchanged_facts(caplog, bad):
    good = _ev(_buy_rl())
    rl = _buy_rl()
    rl["view"] = {**rl["view"], "by": bad}
    with caplog.at_level(logging.WARNING, logger="stock_analyzer.research_report"):
        out = _ev(rl)
    assert any("view `by`" in r.getMessage() for r in caplog.records)
    assert out["levels"]["entry_zone"] is None
    assert out["exit_plan"] == {"state": "not_applicable", "why": "no decision"}
    for s in ("score_parts", "news", "fundamentals", "analysts"):
        assert out[s] == good[s], s
    assert {k: v for k, v in out["levels"].items() if not k.startswith("entry_zone")} == {
        k: v for k, v in good["levels"].items() if not k.startswith("entry_zone")}


def test_a_missing_view_or_decision_fails_the_decision_gated_parts_closed():
    rl = _buy_rl()
    rl["view"] = None
    out = _ev(rl)
    assert out["levels"]["entry_zone"] is None
    assert out["exit_plan"]["state"] == "not_applicable"
    rl = _buy_rl()
    rl["decision"] = None
    assert _ev(rl)["position"]["state"] == "unavailable"


# ═══════════════ the phrase test over every string ═══════════════════════════════════════
def _allowed_today(s):
    return s in ALLOWED_TODAY or s.startswith("Act Today on 🏠 Home") or " Act Today's stop rule" in s


def _today_checked_strings(out):
    """Every string except the `stretch.g40` subtree: that row is build_core's decision row relayed
    unchanged ("Grow Today" is a page name; the entry check's "today's price" is the live price)."""
    return list(_walk_strings({k: ({kk: vv for kk, vv in v.items() if kk != "g40"}
                                   if k == "stretch" and isinstance(v, dict) else v)
                               for k, v in out.items() if k != "ticker"}))


def test_phrase_test_over_every_evidence_string(monkeypatch):
    n = 0
    for out in _every_evidence(monkeypatch):
        for s in _all_strings(out):
            n += 1
            low = s.lower()
            assert not [p for p in BAD_WORDS if p in low], s
            assert "<" not in s and "**" not in s, s
            # "Reduce/Exit call" is the view's own name for the call; no other "exit call"
            assert "exit call" not in low.replace("reduce/exit call", "") and \
                "it only moves up" not in low, s
            assert "6 months" not in low and "14-day" not in low, s
        for s in _today_checked_strings(out):
            assert "today" not in s.lower() or _allowed_today(s), s
    assert n > 800


def test_no_scenario_card_anywhere_for_every_by(monkeypatch):
    # whole words: an engine line may read "(bullish)" / "(bearish)", which isn't a scenario card
    pat = re.compile(r"\bbull\b|\bbear\b|scenario", re.I)
    for by, rl in _by_cases(monkeypatch):
        for hr in (None, _home()):
            for s in _all_strings(_ev(rl, home_row=hr)):
                assert not pat.search(s), (by, s)
    out = _ev(_buy_rl())
    assert "bull" not in out["levels"] and "scenarios" not in out["levels"]


def test_no_rating_word_in_the_analysts_section(monkeypatch):
    for out in _every_evidence(monkeypatch):
        for s in _walk_strings(out["analysts"]):
            low = s.lower()
            assert not [w for w in RATING_WORDS if re.search(rf"\b{w}\b", low)], s
            assert "scale" not in low and "= strong" not in low, s


def test_the_module_never_writes_the_banned_words_in_a_string():
    for n in __import__("ast").walk(_tree()):
        if isinstance(n, __import__("ast").Constant) and isinstance(n.value, str):
            low = n.value.lower()
            assert not [p for p in ("lost", "missed", "short of") if p in low], n.value
            assert "scenario" not in low and "14-day" not in low and "typical hold" not in low, n.value


# ═══════════════ position ═══════════════════════════════════════════════════════════════
def _rows(sec):
    return {r["key"]: r for r in sec["rows"]}


def test_position_not_held_and_unreadable_states():
    assert _ev(_buy_rl())["position"] == {"state": "not_applicable", "why": f"you don't hold {T}"}
    out = _ev(_held_rl())
    assert out["position"] == {"state": "unavailable",
                               "why": f"🏠 Home's row for {T} couldn't be read"}


def test_position_rows_and_money_flags():
    sec = _ev(_held_rl(), home_row=_home(), home_built_at=HOME_AT)["position"]
    rows = _rows(sec)
    assert sec["state"] == "ok" and sec["title"] == "Your position"
    assert rows["shares"]["text"] == "10" and rows["avg_cost"]["text"] == "$80.00"
    assert rows["value"]["text"] == "$1,000.00 at 🏠 Home's price $100.00"
    assert rows["pnl"]["text"] == "+$200.00" and rows["pnl_pct"]["text"] == "+25.0%"
    assert rows["stop"]["text"] == "Your trailing stop is $90.00, 10.0% below the price."
    assert {k for k, r in rows.items() if r["money"]} == {"shares", "avg_cost", "value", "pnl"}
    assert sec["source"] == "🏠 Home's figures, built 10:42 AM ET"


def test_position_a_loss_reads_with_a_minus_sign():
    row = _home(**{"P&L ($)": -42.5, "P&L (%)": -4.1})
    rows = _rows(_ev(_held_rl(), home_row=row)["position"])
    assert rows["pnl"]["text"] == "-$42.50" and rows["pnl_pct"]["text"] == "-4.1%"


def test_position_shares_are_exact_and_equal_the_risk_sections_shares():
    for shares_exact, whole, text in ((2.95, 2, "2.95"), (0.4, 0, "0.4"), (1200.5, 1200, "1,200.5")):
        row = _home(Shares=whole, **{"Shares Exact": shares_exact})
        rl = _held_rl()
        sec = _ev(rl, home_row=row)["position"]
        core = rr.build_core(rl, **{"ticker": T, "bundle": _eb(), "now_et": TB.NOW,
                                    "today": TB.TODAY, "home_row": row})
        assert sec["shares"] == core["risk"]["shares"] == shares_exact
        assert _rows(sec)["shares"]["text"] == text


def test_position_stop_noun_missing_and_breached_stop():
    rl = _held_rl()
    cases = [({"Stop Type": "Manual"}, "Your manual stop is $90.00, 10.0% below the price."),
             ({"Stop Type": "Protect 25% gain"},
              "Your profit-lock stop (Protect 25% gain) is $90.00, 10.0% below the price."),
             ({"Stop": None}, f"There is no held stop for {T}."),
             ({"Stop": 0.0}, f"There is no held stop for {T}."),
             ({"Gap to Stop (%)": None}, "Your trailing stop is $90.00."),
             ({"Gap to Stop (%)": 0.0}, "Your trailing stop is $90.00, at or above the price.")]
    for over, text in cases:
        assert _rows(_ev(rl, home_row=_home(**over))["position"])["stop"]["text"] == text, over
    breached = _held_rl(stop_breached=True)
    text = _rows(_ev(breached, home_row=_home())["position"])["stop"]["text"]
    assert text == "Your trailing stop $90.00 is breached." and "below the price" not in text


def test_position_home_stamp_shows_the_day_only_when_home_was_built_on_an_earlier_day():
    rl = _held_rl()
    same = _ev(rl, home_row=_home(), home_built_at="2026-12-21T10:42:05")["position"]["source"]
    assert same == "🏠 Home's figures, built 10:42 AM ET"
    old = _ev(rl, home_row=_home(), home_built_at="2026-12-18T15:40:05")["position"]["source"]
    assert old == "🏠 Home's figures, built Fri Dec 18 3:40 PM ET"
    assert _ev(rl, home_row=_home())["position"]["source"] == "🏠 Home's figures, build time not recorded"


def test_position_no_decision_states(monkeypatch):
    by = _by(monkeypatch)
    for k in ("crash", "no_decision"):
        assert _ev(by[k], home_row=_home())["position"] == {"state": "not_applicable",
                                                            "why": "no decision"}
    assert _ev(by["holdings_unknown"])["position"] == {
        "state": "unavailable", "why": "your holdings couldn't be read"}
    assert _ev(by["unpriced"])["position"] == {
        "state": "unavailable", "why": f"your {T} holding couldn't be priced"}
    for k in ("act_sell", "reduce", "stop_breached", "add_call"):
        assert _ev(by[k], home_row=_home())["position"]["state"] == "ok", k


# ═══════════════ score parts ═════════════════════════════════════════════════════════════
def _pillars(out):
    return {p["key"]: p for p in out["score_parts"]["pillars"]}


def _pts(p):
    items = p["lifts"] + p["weighs"] + p["neither"]
    return sum(i["points"] for i in items), sum(i["max"] for i in items)


def test_score_parts_reproduce_the_engines_own_points_per_line():
    b = _eb()
    sp = _ev(_buy_rl(), bundle=b)["score_parts"]
    assert sp["state"] == "ok" and sp["basis"] == "equity" and sp["total"] == b["total"]
    pl = {p["key"]: p for p in sp["pillars"]}
    assert list(pl) == ["technical", "business_quality", "valuation", "sentiment"]
    for key, score in (("technical", b["t_score"]), ("business_quality", b["bq_score"]),
                       ("valuation", b["val_score"])):
        assert pl[key]["state"] == "ok" and pl[key]["score"] == score, key
        p, m = _pts(pl[key])
        assert round(p / m * 100, 1) == score, key
    # every relayed line is the engine's own text with its own points
    texts = {i["text"] for k in ("technical", "business_quality", "valuation")
             for col in ("lifts", "weighs", "neither") for i in pl[k][col]}
    for sig in (b["t_signals"], b["bq_signals"], b["val_signals"]):
        for leg_text in sig.values():
            assert any(t.startswith(leg_text + " · ") and t.endswith(" points") for t in texts), leg_text


def _tech_fake(monkeypatch, legs):
    """A bundle whose stored technical score is the fake breakdown's own, with the breakdown patched."""
    bd_ = [{"leg": k, "text": f"{k} reading", "points": p, "max": m, "scored": True,
            "objective": False} for k, p, m in legs]
    monkeypatch.setattr(technicals, "technical_breakdown", lambda df: bd_)
    pts, mx = sum(x[1] for x in legs), sum(x[2] for x in legs)
    return _eb(t_signals={e["leg"]: e["text"] for e in bd_}, t_score=round(pts / mx * 100, 1))


def test_a_line_at_exactly_half_sits_in_neither_column_with_the_half_note(monkeypatch):
    b = _tech_fake(monkeypatch, [("RSI", 10, 20), ("MACD", 20, 20), ("MA Trend", 2, 20),
                                 ("Bollinger", 10, 20), ("Volume", 10, 20)])
    tp = _pillars(_ev(_buy_rl(), bundle=b))["technical"]
    assert [i["leg"] for i in tp["neither"]] == ["RSI", "Bollinger", "Volume"]
    assert [i["leg"] for i in tp["lifts"]] == ["MACD"] and [i["leg"] for i in tp["weighs"]] == ["MA Trend"]
    assert tp["half_note"] == "A line at exactly half its points sits in neither column."
    for it in tp["neither"]:
        assert it["text"].endswith(" · 10 of 20 points")


def test_the_half_note_is_absent_when_no_line_is_at_half(monkeypatch):
    b = _tech_fake(monkeypatch, [("RSI", 18, 20), ("MACD", 2, 20)])
    tp = _pillars(_ev(_buy_rl(), bundle=b))["technical"]
    assert tp["half_note"] is None and tp["neither"] == []
    assert tp["lifts"][0]["text"] == "RSI reading · 18 of 20 points"
    assert tp["weighs"][0]["text"] == "MACD reading · 2 of 20 points"


def test_rsi_neutral_bollinger_mid_and_volume_normal_sit_in_neither_column_with_the_real_engine():
    df = compute_indicators(_ohlcv())
    df["Volume"] = 1000.0                                  # ratio 1.0: "normal", 10 of 20
    last = df.index[-1]
    df.loc[last, "RSI"] = 50.0                             # "Neutral", 10 of 20
    df.loc[last, ["BB_upper", "BB_lower", "Close"]] = [110.0, 90.0, 100.0]   # mid band, 10 of 20
    t_score, t_sig = technical_score(df)
    tp = _pillars(_ev(_buy_rl(), bundle=_eb(df=df, t_score=t_score, t_signals=t_sig)))["technical"]
    assert tp["state"] == "ok"
    assert {i["leg"] for i in tp["neither"]} == {"RSI", "Bollinger", "Volume"}
    assert tp["half_note"] is not None


def test_display_only_lines_carry_no_points():
    fin = {"revenue_growth": 0.1, "forward_pe": 20.0}   # three of four core figures missing
    sector = "Technology"
    bq_score, bq_sig = business_quality_score(fin, sector)
    analyst = {"avg_pt": None, "has_coverage": False, "pt_not_scored": "Not scored - no target"}
    val_score, val_sig, val_ok = valuation_score(fin, analyst, 100.0, sector)
    b = _eb(financials=fin, bq_score=bq_score, bq_signals=bq_sig, val_score=val_score,
            val_signals=val_sig, val_analyst_data=analyst, val_available=val_ok)
    pl = _pillars(_ev(_buy_rl(), bundle=b))
    assert pl["business_quality"]["state"] == "ok" and pl["valuation"]["state"] == "ok"
    assert any("core BQ metrics unavailable" in n for n in pl["business_quality"]["notes"])
    assert pl["valuation"]["notes"] == ["Not scored - no target"]
    for p in (pl["business_quality"], pl["valuation"]):
        for n in p["notes"]:
            assert " of " not in n.split("·")[-1] or "points" not in n


@pytest.mark.parametrize("flag,key,start", [
    ("t_available", "technical", "not measured: "),
    ("fundamentals_available", "business_quality", "not measured: fewer than "),
    ("val_available", "valuation", "not measured: neither forward P/E nor free-cash-flow yield"),
])
def test_an_unmeasured_pillar_shows_no_points(flag, key, start):
    p = _pillars(_ev(_buy_rl(), bundle=_eb(**{flag: False})))[key]
    assert p["state"] == "unmeasured" and p["why"].startswith(start)
    assert p["lifts"] == p["weighs"] == p["neither"] == p["notes"] == p["lines"] == []
    assert p["score"] is None and p["half_note"] is None


def test_an_unmeasured_technical_pillar_names_its_own_clause():
    p = _pillars(_ev(_buy_rl(), bundle=_eb(t_available=False, t_bars=10)))["technical"]
    assert "the price history is too short" in p["why"] and "10 sessions" in p["why"]


def test_a_sector_candidate_that_doesnt_match_falls_back_to_the_raw_empty_sector():
    fin = dict(FIN, revenue_growth=0.12)
    bq_score, bq_sig = business_quality_score(fin, "")          # scored on the RAW (empty) sector
    b = _eb(sector="Utilities", financials=fin, bq_score=bq_score, bq_signals=bq_sig)
    assert business_quality_score(fin, "Utilities")[0] != bq_score
    p = _pillars(_ev(_buy_rl(), bundle=b))["business_quality"]
    assert p["state"] == "ok" and p["score"] == bq_score
    pts, mx = _pts(p)
    assert round(pts / mx * 100, 1) == bq_score


def test_mutated_signals_give_the_engines_lines_unsorted_with_no_points():
    b = _eb()
    sig = dict(b["t_signals"])
    leg = next(iter(sig))
    sig[leg] = sig[leg] + " (changed)"
    p = _pillars(_ev(_buy_rl(), bundle=_eb(t_signals=sig)))["technical"]
    assert p["state"] == "unmatched" and p["why"] == "points per line couldn't be matched to the score"
    assert [x["leg"] for x in p["lines"]] == list(sig)
    assert p["lifts"] == p["weighs"] == p["neither"] == []
    assert all("points" not in x["text"] for x in p["lines"])
    # a stored score that no longer matches reads the same way
    p2 = _pillars(_ev(_buy_rl(), bundle=_eb(t_score=b["t_score"] + 1.0)))["technical"]
    assert p2["state"] == "unmatched"


def test_a_breakdown_that_raises_reads_unmatched_and_a_missing_input_unavailable(monkeypatch, caplog):
    def boom(df):
        raise RuntimeError("x")
    b = _eb()
    monkeypatch.setattr(technicals, "technical_breakdown", boom)
    assert _pillars(_ev(_buy_rl(), bundle=b))["technical"]["state"] == "unmatched"
    monkeypatch.undo()
    del b["df"]
    with caplog.at_level(logging.WARNING, logger="stock_analyzer.research_report"):
        out = _ev(_buy_rl(), bundle=b)
    assert _pillars(out)["technical"]["state"] == "unavailable"
    assert _pillars(out)["valuation"]["state"] == "ok"


def test_no_headline_sentiment_reads_the_calls_own_score_never_a_literal():
    for score in (50.0, 37.0):
        b = _eb(headlines=[], s_score=score)
        p = _pillars(_ev(_buy_rl(), bundle=b))["sentiment"]
        assert p["state"] == "unmeasured" and p["score"] is None
        assert p["text"] == f"No headline was scored; the composite counts this part as {score:.0f}."
    p = _pillars(_ev(_buy_rl(), bundle=_eb(headlines=[], s_score=None)))["sentiment"]
    assert p["text"] == "No headline was scored."


def test_scored_headlines_sentiment_counts_the_pillars_own_labels():
    p = _pillars(_ev(_buy_rl()))["sentiment"]
    assert p["state"] == "ok" and p["lifts"] == [] and p["weighs"] == []
    assert p["text"] == ("3 headlines scored: 1 positive, 1 negative, 1 neutral; average +0.03 "
                         "on a −1 to +1 scale")
    one = _pillars(_ev(_buy_rl(), bundle=_eb(headlines=HEADS[:1], avg_sent=0.5)))["sentiment"]
    assert one["text"].startswith("1 headline scored: 1 positive, 0 negative, 0 neutral")


def test_the_weights_line_follows_a_monkeypatch_of_composite_weights(monkeypatch):
    sp = _ev(_buy_rl())["score_parts"]
    assert sp["weights_line"] == ("Composite weights: Technical 25%, Business Quality 35%, "
                                  "Valuation 30%, Sentiment 10%.")
    assert [p["weight_pct"] for p in sp["pillars"]] == pytest.approx([25.0, 35.0, 30.0, 10.0])
    monkeypatch.setattr(C, "COMPOSITE_WEIGHTS", {"technical": 0.4, "business_quality": 0.3,
                                                 "valuation": 0.2, "sentiment": 0.1})
    sp = _ev(_buy_rl())["score_parts"]
    assert sp["weights_line"] == ("Composite weights: Technical 40%, Business Quality 30%, "
                                  "Valuation 20%, Sentiment 10%.")
    monkeypatch.setattr(C, "COMPOSITE_WEIGHTS", {"technical": 0.4})
    assert _ev(_buy_rl())["score_parts"]["weights_line"] is None


def _etf_rl():
    d = TB._decide(bundle=TB._etf_bundle("Buy"))
    return _rl(d, TB._rv(d))


def test_a_fund_shows_the_technical_pillar_and_a_cost_row_with_fund_weights(monkeypatch):
    b = _etf_eb()
    sp = _ev(_etf_rl(), bundle=b)["score_parts"]
    assert sp["basis"] == "etf" and sp["total"] == b["etf_total"]
    pl = {p["key"]: p for p in sp["pillars"]}
    assert list(pl) == ["technical", "cost"] and pl["technical"]["state"] == "ok"
    assert pl["cost"]["text"] == f"Expense ratio 0.09% gives a cost score of {b['etf_cost_score']:.0f}"
    assert sp["weights_line"] == "Fund weights: Technical 70%, Cost 30%."
    w = {"technical": 0.5, "cost": 0.5}
    monkeypatch.setattr(C, "ETF_COMPOSITE_WEIGHTS", w)
    monkeypatch.setattr(etf_scoring, "ETF_COMPOSITE_WEIGHTS", w)
    b2 = _etf_eb(etf_total=etf_scoring.etf_composite(b["t_score"], b["etf_cost_score"]))
    assert _ev(_etf_rl(), bundle=b2)["score_parts"]["weights_line"] == (
        "Fund weights: Technical 50%, Cost 50%.")


def test_a_fund_weights_line_is_dropped_when_the_total_isnt_reproducible():
    sp = _ev(_etf_rl(), bundle=_etf_eb(etf_total=1.0))["score_parts"]
    assert sp["weights_line"] is None and sp["total"] == 1.0
    p = _pillars(_ev(_etf_rl(), bundle=_etf_eb(etf_available=False)))["cost"]
    assert p["state"] == "unmeasured" and p["why"].startswith("not measured: ")


def test_a_withheld_verdict_shows_the_measured_pillars_and_no_total(monkeypatch):
    rl = _by(monkeypatch)["withheld"]
    sp = _ev(rl, bundle=_eb(val_available=False))["score_parts"]
    assert sp["basis"] == "withheld" and sp["total"] is None and sp["weights_line"] is None
    pl = {p["key"]: p for p in sp["pillars"]}
    assert pl["technical"]["state"] == "ok" and pl["valuation"]["state"] == "unmeasured"


def test_the_score_parts_of_an_empty_bundle_are_unavailable():
    assert _ev(_buy_rl(), bundle={})["score_parts"]["state"] == "unavailable"


# ═══════════════ levels ══════════════════════════════════════════════════════════════════
def test_levels_lines_the_range_and_the_atr_line():
    lv = _ev(_buy_rl())["levels"]
    n = __import__("inspect").signature(targets.support_resistance).parameters["lookback"].default
    assert lv["above"] == "Nearest level above the price: $105.00"
    assert lv["below"] == "Nearest level below the price: $94.00"
    assert lv["highest"] == f"Highest turning points in the last {n} sessions: $112.00, $108.50, $105.00"
    assert lv["lowest"] == f"Lowest turning points in the last {n} sessions: $90.00, $92.50, $94.00"
    assert lv["range52"] == ("52-week range from the data provider: $80.00 to $130.00; "
                             "the price is 23.1% below the 52-week high.")
    assert lv["atr"] == "Average true range (ATR): $2.50, 2.5% of the price"


def test_a_nearest_level_on_the_wrong_side_of_the_price_is_never_labelled_above_or_below():
    sr = dict(SR, nearest_resistance=90.0, nearest_support=110.0)
    lv = _ev(_buy_rl(), bundle=_eb(sr=sr))["levels"]
    assert lv["above"].startswith("No turning point above the price in the last ")
    assert lv["below"].startswith("No turning point below the price in the last ")
    assert "Nearest level" not in lv["above"] + lv["below"]
    lv = _ev(_buy_rl(), bundle=_eb(sr={}))["levels"]
    assert lv["above"].startswith("No turning point above") and "none found" in lv["highest"]
    lv = _ev(_buy_rl(), bundle=_eb(current_price=None))["levels"]
    assert lv["above"] == "The nearest levels couldn't be compared with the price."


def test_the_lookback_comes_from_the_real_signature_and_is_omitted_when_unreadable(monkeypatch):
    def nolook(df, current_price=None):
        return {}
    monkeypatch.setattr(targets, "support_resistance", nolook)
    sr = dict(SR, nearest_resistance=90.0)
    lv = _ev(_buy_rl(), bundle=_eb(sr=sr))["levels"]
    assert lv["above"] == "No turning point above the price in the recent sessions"


def test_the_range_line_with_missing_parts_and_a_price_above_the_high():
    lv = _ev(_buy_rl(), bundle=_eb(financials={"52_week_low": 80.0}))["levels"]
    assert lv["range52"] == "52-week range from the data provider: $80.00 to not reported."
    lv = _ev(_buy_rl(), bundle=_eb(financials={}))["levels"]
    assert lv["range52"] == "52-week range from the data provider: not reported."
    lv = _ev(_buy_rl(), bundle=_eb(financials={"52_week_high": 90.0, "52_week_low": 50.0}))["levels"]
    assert lv["range52"].endswith("; the price is at or above the 52-week high.")


def test_the_atr_line_when_unreadable():
    for bad in (None, 0.0, float("nan"), -1.0):
        lv = _ev(_buy_rl(), bundle=_eb(atr=bad))["levels"]
        assert lv["atr"] == "Average true range (ATR) couldn't be read."


def test_the_entry_zone_shows_only_for_a_not_held_buy_with_a_size_on_offer(monkeypatch):
    by = _by(monkeypatch)
    lv = _ev(by["buy"])["levels"]
    assert lv["entry_zone"] == {"lo": 98.0, "hi": 101.0, "text": "Entry zone $98.00 to $101.00"}
    assert lv["entry_zone_why"] is None
    held_why = f"No entry zone: you hold {T}."
    not_buy = "No entry zone: the decision above isn't Buy today."
    for k, why in (("size", not_buy), ("entry_hold", not_buy), ("not_a_buy", not_buy),
                   ("add_call", held_why), ("act_sell", held_why), ("budget", held_why),
                   ("crash", not_buy), ("withheld", not_buy), ("session", None)):
        lv = _ev(by[k])["levels"]
        assert lv["entry_zone"] is None, k
        if why:
            assert lv["entry_zone_why"] == why, k


def test_the_entry_zone_needs_the_gate_and_a_readable_ordered_band(monkeypatch):
    rl = _buy_rl()
    monkeypatch.setattr(bd, "show_entry_zone", lambda *a: False)
    lv = _ev(rl)["levels"]
    assert lv["entry_zone"] is None and lv["entry_zone_why"] == (
        "No entry zone: the decision above isn't Buy today.")
    monkeypatch.undo()
    for over in ({"entry_lo": None}, {"entry_hi": float("nan")}, {"entry_lo": 102.0}):
        lv = _ev(rl, bundle=_eb(**over))["levels"]
        assert lv["entry_zone"] is None
        assert lv["entry_zone_why"] == "No entry zone: the entry band couldn't be read."


def test_the_levels_section_has_no_stop_line_or_scenarios():
    lv = _ev(_buy_rl())["levels"]
    assert not {"stop", "targets", "bull", "base", "bear"} & set(lv)
    assert not [s for s in _walk_strings(lv) if "stop" in s.lower() or "6 months" in s]


# ═══════════════ exit plan ═══════════════════════════════════════════════════════════════
NO_DECISION_BYS = ("crash", "entry_crashed", "withheld", "holdings_unknown", "unpriced",
                   "no_decision", "stale")


def test_the_no_decision_bys_here_are_the_cores_own_set():
    assert set(NO_DECISION_BYS) == set(rr._NO_DECISION_BYS)


def test_exit_plan_states_for_every_by(monkeypatch):
    seen = set()
    for by, rl in _by_cases(monkeypatch):
        seen.add(by)
        held = rl["decision"].get("held") is True
        ep = _ev(rl, home_row=_home())["exit_plan"]
        if by in NO_DECISION_BYS:
            assert ep == {"state": "not_applicable", "why": "no decision"}, by
        elif held and by == "act_sell":
            assert ep["why"] == f"Act Today on 🏠 Home has {T}'s sell; no exit plan is shown beside it."
        elif held and by == "reduce":
            assert ep["why"] == (f"Act Today on 🏠 Home has {T}'s Reduce/Exit call; "
                                 "no exit plan is shown beside it.")
            assert "sale" not in ep["why"]
        elif held and by == "stop_breached":
            assert ep["why"] == (f"{T}'s held stop is breached: exit per Act Today's stop rule on "
                                 "🏠 Home; no exit plan is shown beside it.")
            assert "sale" not in ep["why"]
        elif held:
            assert ep["state"] == "ok" and ep["held"] is True and ep["title"] == "Your exit plan", by
        elif by == "buy":
            assert ep["state"] == "ok" and ep["held"] is False
            assert ep["title"] == "The exit plan after a buy"
        else:
            assert ep == {"state": "not_applicable",
                          "why": "No exit plan: the decision above makes no buy."}, by
        if ep["state"] == "not_applicable":
            assert "exit call" not in ep["why"], by
    assert seen == set(bd.VIEW_BY)


def test_the_not_held_ladder_is_worked_from_the_price_and_the_stop_override():
    ep = _ev(_buy_rl())["exit_plan"]
    assert [r["gain_pct"] for r in ep["rungs"]] == sorted(r[0] for r in portfolio.STOP_RATCHET_LEVELS)
    assert len(ep["rungs"]) == len(portfolio.STOP_RATCHET_LEVELS)
    first = ep["rungs"][0]
    assert first["trigger_price"] == 110.0 and first["floor"] == 102.0 and first["floor_pct"] == 2
    assert first["text"] == ("A completed close at or above $110.00 (+10%): the automatic stop can't "
                             "go below $102.00 (the price above +2%) · Breakeven guard")
    assert [r["floor"] for r in ep["rungs"]] == [102.0, 110.0, 125.0, 140.0]
    assert all(r["reached"] is False and r["reached_text"] is None and r["money"] is False
               for r in ep["rungs"])
    assert ep["lines"] == [rr._RULE_HIGHEST, rr._RULE_NOT_HELD]
    assert ep["lines"][1] == ("Worked from the price above; after a fill the ladder is worked from "
                              "your average cost.")


def test_the_ladder_follows_a_monkeypatch_of_the_ratchet_levels(monkeypatch):
    monkeypatch.setattr(portfolio, "STOP_RATCHET_LEVELS", ((30, 0.05, "Tier B"), (5, 0.01, "Tier A")))
    ep = _ev(_buy_rl())["exit_plan"]
    assert [(r["gain_pct"], r["floor_pct"], r["label"]) for r in ep["rungs"]] == [
        (5, 1, "Tier A"), (30, 5, "Tier B")]
    assert ep["rungs"][1]["trigger_price"] == 130.0 and ep["rungs"][1]["floor"] == 105.0


def test_an_unworkable_ladder_is_unavailable():
    for over in ({"atr": None}, {"current_price": None}, {"atr": 0.0}):
        ep = _ev(_buy_rl(), bundle=_eb(**over))["exit_plan"]
        assert ep == {"state": "unavailable", "why": "the ladder couldn't be worked out"}, over


def _held_stop_row(**over):
    return _home(**{"Price": 130.0, "Avg Cost": 100.0, "Stop Basis": "full", "Auto Stop": 105.0,
                    "Stop Ratchet Label": "Breakeven guard", "Stop HW Close": 112.34,
                    "Stop Type Auto": "Breakeven guard", **over})


def test_held_reached_marks_come_from_the_ratchet_label_never_the_current_gain():
    # the price is +30% (above the +25 trigger) but the stop's own label is the +10 rung
    ep = _ev(_held_rl(), home_row=_held_stop_row())["exit_plan"]
    marks = [(r["gain_pct"], r["reached"]) for r in ep["rungs"]]
    assert marks == [(10, True), (25, False), (50, False), (75, False)]
    assert ep["rungs"][0]["reached_text"] == (
        "reached: the highest completed close the stop counts is $112.34")
    assert ep["rungs"][1]["reached_text"] is None
    assert ep["lines"] == [rr._RULE_HIGHEST, rr._RULE_AFTER_ADD]
    assert ep["rungs"][0]["text"].endswith("(average cost +2%) · Breakeven guard")
    assert all(r["money"] is True for r in ep["rungs"])


def test_held_reached_marks_the_named_rung_and_every_lower_one():
    row = _held_stop_row(**{"Stop Ratchet Label": "Protect 25% gain", "Stop HW Close": None})
    ep = _ev(_held_rl(), home_row=row)["exit_plan"]
    assert [r["reached"] for r in ep["rungs"]] == [True, True, True, False]
    assert ep["rungs"][0]["reached_text"] == "reached"            # no figure when hw_close is None


def test_held_with_no_ratchet_label_says_no_close_has_reached_the_first_rung():
    # +30% now, but no completed close the stop counts has reached +10%
    row = _held_stop_row(**{"Stop Ratchet Label": None, "Stop Type Auto": "ATR Stop"})
    ep = _ev(_held_rl(), home_row=row)["exit_plan"]
    assert not any(r["reached"] for r in ep["rungs"])
    assert ep["lines"] == ["No completed close the stop counts has reached +10%.", rr._RULE_HIGHEST,
                           rr._RULE_AFTER_ADD]


@pytest.mark.parametrize("basis", ["prior_session", "partial", "unavailable", None])
def test_held_without_a_full_basis_marks_nothing_and_says_the_floor_couldnt_be_read(basis):
    row = _held_stop_row(**{"Stop Basis": basis})
    ep = _ev(_held_rl(), home_row=row)["exit_plan"]
    assert not any(r["reached"] for r in ep["rungs"])
    assert ep["lines"] == ["Which floor applies couldn't be read.", rr._RULE_AFTER_ADD]
    assert rr._RULE_HIGHEST not in ep["lines"]


def test_held_buy_day_basis_states_the_entry_stop_whatever_homes_note_says():
    # the engine's own Stop Note (held_stop_wiring) says "Bought today" and escapes the dollar sign
    for note in (BUY_DAY_ENGINE_NOTE, None, "", "  ", "Bought today: entry stop."):
        row = _held_stop_row(**{"Stop Basis": "buy_day", "Stop Note": note})
        out = _ev(_held_rl(), home_row=row)
        ep = out["exit_plan"]
        assert not any(r["reached"] for r in ep["rungs"]), note
        assert ep["lines"] == ["No completed close since the buy yet: the automatic stop is the "
                               "entry stop.", rr._RULE_AFTER_ADD], note
        assert rr._RULE_HIGHEST not in ep["lines"] and "Which floor" not in " ".join(ep["lines"])
        text = " ".join(_walk_strings(ep))
        assert "today" not in text.lower() and "\\" not in text, note


def test_the_highest_of_rule_is_dropped_when_a_saved_floor_or_a_carried_stop_binds():
    base = _ev(_held_rl(), home_row=_held_stop_row())["exit_plan"]
    assert rr._RULE_HIGHEST in base["lines"]
    for over in ({"Stop Saved": 104.0}, {"Stop Carried": 103.0},
                 {"Stop Saved": 104.0, "Stop Carried": 103.0}):
        ep = _ev(_held_rl(), home_row=_held_stop_row(**over))["exit_plan"]
        assert rr._RULE_HIGHEST not in ep["lines"], over
        assert ep["lines"] == [rr._RULE_AFTER_ADD], over
        assert [r["reached"] for r in ep["rungs"]] == [True, False, False, False]    # marks unchanged


def test_held_full_basis_with_an_unknown_label_or_no_stop_is_unread():
    for over in ({"Stop Ratchet Label": "Protect 99% gain"},
                 {"Stop Ratchet Label": None, "Stop Type Auto": None, "Auto Stop": None}):
        ep = _ev(_held_rl(), home_row=_held_stop_row(**over))["exit_plan"]
        assert "Which floor applies couldn't be read." in ep["lines"], over
        assert rr._RULE_HIGHEST not in ep["lines"] and not any(r["reached"] for r in ep["rungs"])


def test_held_ladder_reads_home_for_price_cost_and_atr():
    row = _held_stop_row(**{"Price": 100.0, "Avg Cost": 80.0})
    ep = _ev(_held_rl(), home_row=row, bundle=_eb(atr=None))["exit_plan"]
    assert ep["state"] == "unavailable"                          # no ATR anywhere
    ep = _ev(_held_rl(), home_row=row)["exit_plan"]
    assert ep["state"] == "ok"                                   # the bundle's ATR
    row = {**row, "Stop ATR": 2.0}
    ep = _ev(_held_rl(), home_row=row, bundle=_eb(atr=None))["exit_plan"]
    assert ep["state"] == "ok" and ep["rungs"][0]["trigger_price"] == 88.0
    assert _ev(_held_rl(), home_row=None)["exit_plan"]["state"] == "unavailable"
    bad = _ev(_held_rl(), home_row={**row, "Avg Cost": None})["exit_plan"]
    assert bad == {"state": "unavailable", "why": "the ladder couldn't be worked out"}


def test_the_ladder_text_never_says_loss_or_that_the_stop_only_moves_up(monkeypatch):
    for by, rl in _by_cases(monkeypatch):
        ep = _ev(rl, home_row=_held_stop_row())["exit_plan"]
        for s in _walk_strings(ep):
            assert "loss" not in s.lower() and "only moves up" not in s, (by, s)
            assert "$" not in s or "completed close" in s or "Base target" in s or "reached" in s, s


@pytest.mark.parametrize("src,words", [
    ("analyst", "the analyst target used in scoring"),
    ("resistance", "the nearest resistance level"),
    ("momentum", "the 3-month momentum projection"), ("flat", "a flat placeholder")])
def test_the_base_target_line_names_its_source(src, words):
    b = _eb(targets={**TARGETS, "base_source": src})
    ep = _ev(_buy_rl(), bundle=b)["exit_plan"]
    assert ep["base_target"] == (f"Base target $112.50 (+12.5%), from {words}: "
                                 "the target the entry reward : risk check reads.")


def test_a_flat_base_never_claims_there_is_no_resistance_above_when_one_sits_above_ten_percent():
    sr = dict(SR, nearest_resistance=118.0)
    b = _eb(sr=sr, targets={**TARGETS, "base": 110.0, "base_pct": 10.0, "base_source": "flat"})
    out = _ev(_buy_rl(), bundle=b)
    assert out["levels"]["above"] == "Nearest level above the price: $118.00"
    line = out["exit_plan"]["base_target"]
    assert line.startswith("Base target $110.00 (+10.0%), from a flat placeholder")
    assert "resistance" not in line.lower() and "no analyst" not in line.lower()


def test_the_base_target_clause_is_dropped_in_grow_todays_lane_and_the_line_when_unreadable():
    rl = _with_decision(_buy_rl(), rr_in_lane=True)
    ep = _ev(rl)["exit_plan"]
    assert ep["base_target"] == "Base target $112.50 (+12.5%), from the analyst target used in scoring."
    assert _ev(_with_decision(_buy_rl(), rr_in_lane=None))["exit_plan"]["base_target"].endswith(
        "reward : risk check reads.")
    for over in ({"base_source": "mystery"}, {"base_source": None}, {"base_source": ["x"]},
                 {"base": None}, {"base_pct": float("nan")}):
        b = _eb(targets={**TARGETS, **over})
        assert _ev(_buy_rl(), bundle=b)["exit_plan"]["base_target"] is None, over
    assert _ev(_buy_rl(), bundle=_eb(targets=None))["exit_plan"]["base_target"] is None


def test_the_base_target_and_thesis_lines_are_for_a_not_held_buy_only(monkeypatch):
    for by, rl in _by_cases(monkeypatch):
        ep = _ev(rl, home_row=_home())["exit_plan"]
        if ep["state"] == "ok" and by == "buy":
            assert ep["base_target"] and ep["thesis"] == rr._THESIS_LINE
        elif ep["state"] == "ok":
            assert ep["base_target"] is None and ep["thesis"] is None, by
        else:
            assert "base_target" not in ep and "thesis" not in ep, by


def test_the_thesis_line_names_the_trade_journal_and_never_the_account_page():
    line = _ev(_buy_rl())["exit_plan"]["thesis"]
    assert line == ("When you log the buy in 📒 Trade Journal, ✨ Draft thesis can draft a thesis for "
                    "you to edit; a saved thesis is reviewed weekly.")
    assert "💰" not in line and "Account" not in line


def test_the_real_targets_base_source_is_one_the_report_words():
    df = compute_indicators(_ohlcv())
    for analyst in (None, 500.0, 1.0):
        t = targets.compute_price_targets(df, dict(FIN), float(df["Close"].iloc[-1]), analyst)
        assert t["base_source"] in rr._BASE_SOURCE_WORDS and "base_pct" in t


def _with_earnings(res, **over):
    return _eb(earnings_resolved=res, **over)


def test_the_earnings_line_for_zero_one_and_many_days():
    cases = [("2026-12-21", "Next report: Mon Dec 21."),
             ("2026-12-22", "Next report: Tue Dec 22 (1 calendar day away)."),
             ("2027-01-14", "Next report: Thu Jan 14 (24 calendar days away).")]
    for iso, text in cases:
        res = {"state": "date", "date": iso, "disagree": None}
        assert _ev(_buy_rl(), bundle=_with_earnings(res))["exit_plan"]["earnings"] == text


def test_a_failed_or_missing_earnings_read_never_reads_not_on_the_calendar():
    failed = {"state": "failed", "reason": "read_failed"}
    got = _ev(_buy_rl(), bundle=_with_earnings(failed))["exit_plan"]["earnings"]
    assert got == "The next earnings date couldn't be read."
    cases = [{"state": "no_date"}, {"state": "reported", "last_reported": "2026-12-01"}, None, "x",
             {"state": "failed", "reason": "stale_copy"}]
    for res in cases:
        got = _ev(_buy_rl(), bundle=_with_earnings(res))["exit_plan"]["earnings"]
        assert "calendar" not in got.lower() or "isn't on the calendar yet" in got, res
        assert not got.lower().startswith("not on the calendar") and got.endswith("."), res
    no_date = _ev(_buy_rl(), bundle=_with_earnings({"state": "no_date"}))["exit_plan"]["earnings"]
    assert no_date == "No earnings date announced yet."
    none = _ev(_buy_rl(), bundle=_with_earnings(None))["exit_plan"]["earnings"]
    assert none == "The next report date couldn't be read."
    stale = _ev(_buy_rl(), bundle=_with_earnings({"state": "failed", "reason": "stale_copy"})
                )["exit_plan"]["earnings"]
    assert stale == "A saved copy of the data can't show the earnings date."


def test_the_earnings_line_for_a_fund_and_an_unreadable_day():
    ep = _ev(_etf_rl(), bundle=_etf_eb())["exit_plan"]
    assert ep["earnings"] == f"No earnings: {T} is a fund."
    res = {"state": "not_applicable"}
    got = _ev(_buy_rl(), bundle=_with_earnings(res))["exit_plan"]["earnings"]
    assert got == f"No earnings: {T} is a fund."
    got = _ev(_buy_rl(), today=None)["exit_plan"]["earnings"]
    assert got == "The next report date couldn't be read."


def test_the_exit_plan_states_no_earnings_sell_rule_and_no_dollar_loss():
    ep = _ev(_buy_rl())["exit_plan"]
    for s in _walk_strings(ep):
        assert "trim" not in s.lower() and "sell" not in s.lower() and "Sell" not in s, s
    for name in ("EARNINGS_WEAK_TRIM_PCT", "SELL_SIGNAL_TRIM_PCT"):
        assert name not in __import__("pathlib").Path(rr.__file__).read_text(encoding="utf-8")


# ═══════════════ news ═══════════════════════════════════════════════════════════════════
def _items(**kw):
    return [{"title": "NEWT faces a probe", "publisher": "Wire A", "ts": NOW_TS - 7200},
            {"title": "NEWT beats estimates", "publisher": "Wire B", "ts": NOW_TS - 60},
            {"title": "NEWT opens a plant", "publisher": "Unknown", "ts": 0}]


def _rl_news(items):
    rl = _buy_rl()
    rl["inputs"] = {"news_items": items}
    return rl


def test_news_joins_publisher_and_time_and_sorts_newest_first_unjoined_last():
    heads = HEADS + [{"headline": "Unjoined story", "score": 0.0, "label": "Neutral", "url": ""}]
    nw = _ev(_rl_news(_items()), bundle=_eb(headlines=heads))["news"]
    assert [r["headline"] for r in nw["rows"]] == [
        "NEWT beats estimates", "NEWT faces a probe", "NEWT opens a plant", "Unjoined story"]
    assert nw["rows"][0]["publisher"] == "Wire B" and nw["rows"][0]["when"] == "Mon Dec 21 9:29 AM ET"
    assert nw["rows"][1]["when"] == "Mon Dec 21 7:30 AM ET"
    assert nw["rows"][2]["publisher"] is None and nw["rows"][2]["when"] is None     # "Unknown", ts 0
    assert nw["rows"][3]["publisher"] is None and nw["empty"] is None


def test_news_keeps_the_pillars_own_label_over_a_fresh_vader_read():
    items = [{"title": "NEWT beats estimates", "publisher": "W", "ts": NOW_TS, "label": "Negative",
              "compound": -0.9}]
    heads = [dict(HEADS[0], label="Neutral")]
    nw = _ev(_rl_news(items), bundle=_eb(headlines=heads))["news"]
    assert nw["rows"][0]["label"] == "Neutral"


def test_news_without_the_curated_items_shows_the_headlines_with_no_publisher_or_time():
    for items in (None, "x", 3):
        nw = _ev(_rl_news(items))["news"]
        assert nw["state"] == "ok" and len(nw["rows"]) == len(HEADS)
        assert all(r["publisher"] is None and r["when"] is None for r in nw["rows"])


def test_news_status_error_cached_and_none():
    assert _ev(_buy_rl(), bundle=_eb(news_status="error"))["news"] == {
        "state": "unavailable", "why": f"{T}'s news couldn't be read"}
    cached = _ev(_buy_rl(), bundle=_eb(news_status="cached", stale_as_of="2026-12-18"))["news"]
    assert cached == {"state": "unavailable", "why": (
        "the price data is a saved copy from Fri Dec 18, which carries no news")}
    nw = _ev(_buy_rl(), bundle=_eb(news_status="none", headlines=[]))["news"]
    assert nw["state"] == "ok" and nw["rows"] == [] and nw["empty"] == f"No headlines naming {T} were found."
    nw = _ev(_buy_rl(), bundle=_eb(news_status="ok", headlines=[]))["news"]
    assert nw["empty"] == f"No headlines naming {T} were found."
    assert _ev(_buy_rl(), bundle=_eb(news_status=None, headlines=[]))["news"]["state"] == "unavailable"


def test_news_unrelated_count_and_no_seven_day_claim():
    for n, text in ((2, f"2 headlines that don't name {T} were left out."),
                    (1, f"1 headline that doesn't name {T} was left out.")):
        assert _ev(_buy_rl(), bundle=_eb(news_unrelated_n=n))["news"]["unrelated"] == text
    for n in (0, None, "x", True):
        assert _ev(_buy_rl(), bundle=_eb(news_unrelated_n=n))["news"]["unrelated"] is None
    for s in _walk_strings(_ev(_rl_news(_items()))["news"]):
        assert "7 days" not in s and "last 7" not in s and "investor-relations" not in s


# ═══════════════ company figures ═════════════════════════════════════════════════════════
def test_fundamentals_rows_are_in_engine_units():
    fd = _ev(_buy_rl())["fundamentals"]
    rows = {r["key"]: r["text"] for r in fd["rows"]}
    assert rows == {
        "revenue_growth": "+15.0%", "earnings_growth": "+22.0%", "profit_margins": "+18.0%",
        "return_on_equity": "+30.0%", "debt_to_equity": "45%", "current_ratio": "1.80",
        "pe_ratio": "30.0", "forward_pe": "24.0", "fcf_yield": "3.40%",
        "short_pct_float": "2.5% of float", "held_pct_insiders": "4.1%"}
    assert "held_pct_institutions" not in rows and fd["notes"] == []


def test_fundamentals_not_reported_for_none_nan_inf_and_bool():
    fin = {k: bad for k, bad in zip(FIN, (None, float("nan"), float("inf"), True, "x") * 6)}
    fd = _ev(_buy_rl(), bundle=_eb(financials=fin))["fundamentals"]
    assert all(r["text"] == "not reported" for r in fd["rows"])
    fd = _ev(_buy_rl(), bundle=_eb(financials={"debt_to_equity": 0.0}))["fundamentals"]
    assert {r["key"]: r["text"] for r in fd["rows"]}["debt_to_equity"] == "0%"
    assert _ev(_buy_rl(), bundle=_eb(financials=None))["fundamentals"]["state"] == "unavailable"


def test_fundamentals_cache_age_and_info_source_notes():
    cases = [(0, "Company figures from the saved copy, 0 calendar days old."),
             (1, "Company figures from the saved copy, 1 calendar day old."),
             (9, "Company figures from the saved copy, 9 calendar days old."),
             (None, "Company figures from the saved copy, age not recorded."),
             (-1, "Company figures from the saved copy, age not recorded.")]
    for age, text in cases:
        b = _eb(fund_source="cache", fund_cache_age_days=age)
        assert _ev(_buy_rl(), bundle=b)["fundamentals"]["notes"] == [text], age
    b = _eb(info_source="fmp")
    assert _ev(_buy_rl(), bundle=b)["fundamentals"]["notes"] == [
        "Some company profile fields came from FMP."]
    b = _eb(info_source="finnhub", fund_source="cache", fund_cache_age_days=2)
    assert _ev(_buy_rl(), bundle=b)["fundamentals"]["notes"][1] == (
        "Some company profile fields came from Finnhub.")


def test_levels_and_analysts_carry_the_saved_copy_note_only_on_a_cached_bundle():
    cases = [(0, "{} from the saved copy, 0 calendar days old."),
             (1, "{} from the saved copy, 1 calendar day old."),
             (9, "{} from the saved copy, 9 calendar days old."),
             (None, "{} from the saved copy, age not recorded."),
             (-1, "{} from the saved copy, age not recorded.")]
    for age, text in cases:
        out = _ev(_buy_rl(), bundle=_eb(fund_source="cache", fund_cache_age_days=age))
        assert out["levels"]["notes"] == [text.format("52-week range")], age
        assert out["analysts"]["notes"] == [text.format("Street figures")], age
        assert out["fundamentals"]["notes"] == [text.format("Company figures")], age
    for src in ("live", None, "x"):
        out = _ev(_buy_rl(), bundle=_eb(fund_source=src))
        assert out["levels"]["notes"] == [] and out["analysts"]["notes"] == [], src


def test_fundamentals_and_analysts_are_not_applicable_to_a_fund():
    out = _ev(_etf_rl(), bundle=_etf_eb())
    assert out["fundamentals"] == {"state": "not_applicable",
                                   "why": f"{T} is a fund: no company figures"}
    assert out["analysts"] == {"state": "not_applicable", "why": f"{T} is a fund: no analyst figures"}


# ═══════════════ analyst figures ═════════════════════════════════════════════════════════
def test_the_street_lines_carry_count_mean_with_its_percent_and_range():
    an = _ev(_buy_rl())["analysts"]
    assert an["street"] == ["Analysts: 22 analysts",
                            "Mean target: $115.00 (+15.0% against the price above)",
                            "Target range: $95.00 – $140.00"]
    fin = {"num_analyst_opinions": 1, "target_low": 95.0}
    an = _ev(_buy_rl(), bundle=_eb(financials=fin))["analysts"]
    assert an["street"] == ["Analysts: 1 analyst", "Mean target: not reported",
                            "Target range: $95.00 – not reported"]
    an = _ev(_buy_rl(), bundle=_eb(financials={"recommendation": 1.5}))["analysts"]
    assert an["street"] == ["No Street analyst figures were reported."]


def test_no_recommendation_mean_and_no_rating_word_in_the_street_lines():
    an = _ev(_buy_rl())["analysts"]
    text = " ".join(_walk_strings(an)).lower()
    assert "2.1" not in text and "recommendation" not in text and "1 = " not in text
    assert "consensus" not in text


def test_used_in_scoring_is_the_pt_label_when_the_choice_is_a_dict(monkeypatch):
    b = _eb()
    an = _ev(_buy_rl(), bundle=b)["analysts"]
    assert an["used_in_scoring"] == "Used in scoring: " + valuation_target.pt_label(
        b["val_pt_choice"], fresh_days=VALUATION_COVERAGE_FRESH_DAYS)
    for choice in (None, "x", [], 3):
        assert _ev(_buy_rl(), bundle=_eb(val_pt_choice=choice))["analysts"]["used_in_scoring"] is None
    monkeypatch.setattr(valuation_target, "pt_label", lambda *a, **k: 1 / 0)
    out = _ev(_buy_rl())
    assert out["analysts"]["state"] == "ok"
    assert out["analysts"]["used_in_scoring"] == "Used in scoring: couldn't be read."
    assert out["score_parts"]["state"] == "ok"


def test_saved_research_unread_empty_and_rows_without_the_rating():
    assert _ev(_buy_rl(), saved_research=None)["analysts"]["saved"] == [
        "Your saved research couldn't be read."]
    assert _ev(_buy_rl(), saved_research=None)["analysts"]["saved_state"] == "unread"
    for empty in ([], pd.DataFrame(columns=["article_date"])):
        an = _ev(_buy_rl(), saved_research=empty)["analysts"]
        assert an["saved"] == [f"No saved research for {T}."] and an["saved_state"] == "none"
    rows = pd.DataFrame([
        {"article_date": "2026-12-01", "company": "NEWT Inc", "avg_pt": 120.0, "low_pt": 100.0,
         "high_pt": 140.0, "consensus_rating": "Strong Buy (5 Buy / 0 Hold / 0 Sell)"},
        {"article_date": "2026-11-20T14:05:00", "company": None, "avg_pt": None, "low_pt": None,
         "high_pt": None, "consensus_rating": "Hold"},
        {"article_date": None, "company": "Other Co", "avg_pt": 90.0, "low_pt": 80.0,
         "high_pt": None, "consensus_rating": None}])
    an = _ev(_buy_rl(), saved_research=rows)["analysts"]
    assert an["saved_state"] == "rows" and an["saved"] == [
        "Dec 1, 2026 · NEWT Inc · average target $120.00 (range $100.00 – $140.00)",
        "Nov 20, 2026 · company not recorded · no average target recorded",
        "date not recorded · Other Co · average target $90.00"]
    assert "consensus" not in " ".join(an["saved"]).lower()
    assert _ev(_buy_rl(), saved_research="x")["analysts"]["saved_state"] == "unread"

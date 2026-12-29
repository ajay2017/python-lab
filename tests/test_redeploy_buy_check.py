"""Batch 4 (docs/plans/redeploy-buy-check-batch4.md): one buy check on every buy surface.

Pure pieces only (pass 1): `redeploy_buy_check` (decide, held_tickers, beta_fit_inputs,
grow_ticker_hold, grow_day_hold, section_unpriced_caption), `entry_posture.redeploy_call`'s
fail-closed `buy_check`, `sizing_path.held_add_verdict`'s age leg (HomeBundleAddAge) and
`entry_eligibility`'s `watchlist_held_cache` / `journal_hold_note` (JournalNoteFitHolds).
The app.py wiring pins live with pass 2.

Time-context matrix on every date / clock input: a Tuesday session, a weekend build, a
pre-open read seen after 09:30, the DST fall-back hour (computed in UTC), a SELL logged
late in the ET evening (its UTC date is the next day).
"""
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import buy_check_state as bcs
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import entry_posture as ep
from stock_analyzer import macro_calendar
from stock_analyzer import redeploy_buy_check as rbc
from stock_analyzer import sizing_path
from stock_analyzer.constants import (
    BRIEF_AUTO_REFRESH_MINUTES, EARNINGS_IMMINENT_DAYS, GROW_TODAY_MAX_FUND_AGE_DAYS,
    MACRO_IMMINENT_DAYS, NEWS_SENTIMENT_NEGATIVE, PORTFOLIO_BETA_CEILING, SECTOR_CEILING,
    TICKER_BETA_CRITICAL, TONE_HOME_READ_MAX_AGE_MINUTES,
)
from stock_analyzer.sold_today import tickers_sold_on
from tests.conftest import make_port_df

pytestmark = pytest.mark.fast

ET = ZoneInfo("America/New_York")
TODAY = date(2026, 12, 8)                       # a Tuesday
T = "SNOW"                                      # curated "AI & Data": a CPI window hits it
SEC = "AI & Data"
_CLEAR = {"sectors": set(), "reasons": {}}
_ROOT = Path(__file__).resolve().parent.parent
_PDF = make_port_df([{"ticker": "AAA", "sector": "Tech"}])
_ROWS = [{"Ticker": "AAA", "Shares": 10}]


def _bundle(**kw):
    out = {"risk_metrics": {"beta": 1.0}}
    out.update(kw)
    return out


def _fit(rows=_ROWS, pdf=_PDF):
    return bcs.fit_state(rows, pdf)


def _decide(**over):
    kw = dict(
        ticker=T, bundle=_bundle(), port_df=_PDF, macro_map=_CLEAR, trades_read=True,
        sold_today=set(), held={"AAA"},
        beta_fit={"portfolio_beta": 1.0, "fit_state": _fit()},
        news_items=[{"title": "calm", "compound": 0.2}], today=TODAY, grow_item=None,
        lane="pick")
    kw.update(over)
    return rbc.decide(**kw)


def _earn_bundle(days):
    iso = (TODAY + timedelta(days=days)).isoformat()
    return _bundle(earnings=iso, earnings_resolved={"state": "date", "date": iso})


def _headline(t=T):
    return {"state": "entry", "ticker": t, "sector": SEC, "score": 80.0, "rr": 3.0}


_OPEN = ep.new_entry_posture(ee.resolve_tone_state(None, False, None, 1.0, True))


def _checks(res):
    return [h["check"] for h in res["holds"]]


def _clean(txt):
    assert "$" not in txt and "**" not in txt, txt


# ═══ decide: a clean name passes ═════════════════════════════════════════════
def test_a_clean_name_passes_with_no_holds():
    res = _decide()
    assert res["state"] == "pass" and res["holds"] == [] and res["binding"] is None
    assert res["ticker"] == T and res["sentence"] == "" and res["clears_when"] == ""


def test_a_lowercase_ticker_is_read_upper_case():
    assert _decide(ticker="snow")["ticker"] == "SNOW"


# ═══ every hold input -> held, never an entry call ═══════════════════════════
_SOLD_DF = pd.DataFrame([{"ticker": T, "action": "SELL", "traded_at": "2026-12-08T10:00:00-05:00"}])

_HOLD_CASES = [
    ("bundle_missing", dict(bundle=None)),
    ("grow_held", dict(grow_item={"bucket": "macro_blocked_picks", "reason": "CPI — 2d away",
                                  "clears_when": "when the release is out"})),
    ("already_held", dict(held={"AAA", T})),
    ("sold_today", dict(sold_today={T})),
    ("stale", dict(bundle=_bundle(stale_as_of="2026-12-05"))),
    ("macro", dict(macro_map={"sectors": {SEC}, "reasons": {SEC: "CPI (2026-12-10) — 2d away"}})),
    ("macro_unread", dict(macro_map=None)),
    ("news", dict(news_items=[{"title": "bad", "compound": NEWS_SENTIMENT_NEGATIVE - 0.1}])),
    ("earnings", dict(bundle=_earn_bundle(EARNINGS_IMMINENT_DAYS))),
    ("earnings_unknown", dict(bundle=_earn_bundle(-1))),
    ("trades_unread", dict(trades_read=False)),
    ("trades_unread", dict(sold_today=None)),
    ("beta", dict(bundle=_bundle(risk_metrics={"beta": TICKER_BETA_CRITICAL + 0.01}),
                  beta_fit={"portfolio_beta": PORTFOLIO_BETA_CEILING + 0.01,
                            "fit_state": _fit()})),
    ("beta_unknown", dict(bundle=_bundle(risk_metrics={"beta": TICKER_BETA_CRITICAL + 0.5}),
                          beta_fit={"portfolio_beta": None, "fit_state": _fit()})),
    ("fit_unknown", dict(held=None)),
    ("fit_unknown", dict(beta_fit={"portfolio_beta": 1.0,
                                   "fit_state": bcs.fit_state(None, None)})),
    ("fit_unknown", dict(beta_fit=None)),
    ("fit_unpriced", dict(beta_fit={"portfolio_beta": 1.0, "fit_state": _fit(
        _ROWS + [{"Ticker": "ANT", "Shares": 4}])})),
]


@pytest.mark.parametrize("check,over", _HOLD_CASES, ids=[c for c, _ in _HOLD_CASES])
def test_every_hold_input_holds_and_never_calls_an_entry(check, over):
    res = _decide(**over)
    assert res["state"] == "held"
    assert check in _checks(res), _checks(res)
    for h in res["holds"]:
        _clean(h["sentence"])
        _clean(h["clears_when"])
    _clean(res["sentence"])
    call = ep.redeploy_call(_headline(), _OPEN, buy_check=res)
    assert call["entry_called"] is False and call["level"] == "warning"
    assert call["invite_own_pick"] is False
    assert call["text"].startswith(f"**{T}** ({SEC}) clears the Buy gate")
    assert "genuine redeploy entry" not in call["text"]
    assert "$" not in call["text"] and "****" not in call["text"]


def test_unpriced_sector_hold_reads_the_modules_own_reason():
    res = _decide(beta_fit={"portfolio_beta": 1.0, "fit_state": _fit(
        _ROWS + [{"Ticker": "ANT", "Shares": 4}])})
    leg = next(h for h in res["holds"] if h["check"] == "fit_unpriced")
    assert leg["sentence"].startswith("ANT couldn't be priced, so it is missing from your "
                                      f"{SEC} weight")
    assert leg["clears_when"].startswith("when ANT can be priced again")


def test_a_held_candidate_that_couldnt_be_priced_gets_the_backstop_sentence():
    fs = _fit(_ROWS + [{"Ticker": T, "Shares": 4}])
    res = _decide(held=rbc.held_tickers(_ROWS + [{"Ticker": T, "Shares": 4}], _PDF),
                  beta_fit={"portfolio_beta": 1.0, "fit_state": fs})
    leg = next(h for h in res["holds"] if h["check"] == "already_held")
    assert leg["sentence"] == (f"You already hold {T}; it couldn't be priced this run, so it "
                               "dropped out of the book this list was built from.")


def test_a_priced_held_candidate_does_not_claim_it_was_unpriced():
    res = _decide(held={"AAA", T})
    leg = next(h for h in res["holds"] if h["check"] == "already_held")
    assert "couldn't be priced" not in leg["sentence"]


def test_the_plan_sentences_are_verbatim():
    s = {h["check"]: h["sentence"] for h in _decide(
        bundle=_bundle(risk_metrics={"beta": 2.1}),
        beta_fit={"portfolio_beta": 1.6, "fit_state": _fit()})["holds"]}
    assert s["beta"] == ("Your book's beta is 1.60, above the 1.4 limit, and SNOW's beta is 2.10 "
                         "(over 1.8), so this buy would add to the book's market sensitivity. "
                         "🏠 Grow Today and the 📋 Watchlist apply the same check.")
    res = _decide(bundle=_bundle(risk_metrics={"beta": 2.1}),
                  beta_fit={"portfolio_beta": 1.6, "fit_state": _fit()})
    assert res["clears_when"] == "when the book's beta is back at or under 1.4"
    sold = _decide(sold_today={T})
    assert sold["sentence"] == ("You sold SNOW today; the app doesn't suggest buying a name "
                                "back the same day.")
    assert sold["clears_when"] == "on the next ET trading day"
    assert _decide(bundle=None)["sentence"] == (
        "Its data couldn't be loaded, so its buy checks couldn't run.")
    assert _decide(trades_read=False)["sentence"] == (
        "Your trade journal couldn't be read, so the app can't tell whether you sold SNOW today.")
    assert _decide(macro_map=None)["sentence"] == (
        "The macro-event calendar couldn't be read, so an imminent release can't be ruled out.")
    mac = _decide(macro_map={"sectors": {SEC}, "reasons": {SEC: "CPI (2026-12-10) — 2d away"}})
    assert mac["sentence"] == (f"A HIGH-impact macro event is due for {SEC}: CPI (2026-12-10) — "
                               f"2d away. New {SEC} entries wait for the release.")
    neg = _decide(news_items=[{"title": "a", "compound": -0.3}, {"title": "b", "compound": -0.1}])
    assert neg["sentence"] == "Its recent news is negative (-0.20 average across 2 headlines)."


@pytest.mark.parametrize("over,why", [
    (dict(beta_fit={"portfolio_beta": None, "fit_state": _fit()},
          bundle=_bundle(risk_metrics={"beta": None})),
     "neither the book's beta nor SNOW's could be read"),
    (dict(beta_fit={"portfolio_beta": None, "fit_state": _fit()},
          bundle=_bundle(risk_metrics={"beta": 2.5})),
     "the book's beta couldn't be computed"),
    (dict(beta_fit={"portfolio_beta": 1.6, "fit_state": _fit()},
          bundle=_bundle(risk_metrics={})),
     "SNOW's beta couldn't be read"),
    (dict(held=None, beta_fit={"portfolio_beta": 1.0, "fit_state": bcs.fit_state(None, None)}),
     "your holdings couldn't be loaded and priced"),
])
def test_beta_could_not_check_sentences(over, why):
    res = _decide(**over)
    assert res["sentence"] == (f"The portfolio-beta check couldn't run: {why}. That's a "
                               "reason to pause, not a green light.")
    assert res["clears_when"] == "at the next Home build or scan that can read it"


def test_a_failed_check_reads_as_held_never_raises():
    res = _decide(bundle="junk")
    assert res["state"] == "held" and res["binding"]["check"] == "check_failed"

    class _Bad:
        def get(self, *a, **k):
            raise RuntimeError("boom")

    res = _decide(bundle=_Bad())
    assert res["state"] == "held" and res["binding"]["check"] == "check_failed"
    res = _decide(today="not a date", bundle=_earn_bundle(3))
    assert res["state"] in ("held", "pass")             # never raises
    assert rbc.decide(ticker=None, bundle=None, port_df=None, macro_map=None,
                      trades_read=None, sold_today=None, held=None, beta_fit=None,
                      news_items=None, today=None)["state"] == "held"


# ═══ beta boundaries (strict on both legs) ═══════════════════════════════════
@pytest.mark.parametrize("book,tkr,blocked", [
    (PORTFOLIO_BETA_CEILING, TICKER_BETA_CRITICAL + 0.3, False),          # 1.4 / 2.1
    (PORTFOLIO_BETA_CEILING + 0.01, TICKER_BETA_CRITICAL, False),         # 1.41 / 1.8
    (PORTFOLIO_BETA_CEILING + 0.01, TICKER_BETA_CRITICAL + 0.01, True),   # 1.41 / 1.81
])
def test_beta_boundaries(book, tkr, blocked):
    res = _decide(bundle=_bundle(risk_metrics={"beta": tkr}),
                  beta_fit={"portfolio_beta": book, "fit_state": _fit()})
    assert ("beta" in _checks(res)) is blocked
    assert (res["state"] == "held") is blocked


def test_an_unread_book_beta_with_a_low_ticker_beta_passes():
    # the unread leg could not have tipped the gate (ticker at or under its line)
    res = _decide(bundle=_bundle(risk_metrics={"beta": TICKER_BETA_CRITICAL}),
                  beta_fit={"portfolio_beta": None, "fit_state": _fit()})
    assert res["state"] == "pass"


# ═══ earnings boundaries ═════════════════════════════════════════════════════
def test_earnings_window_boundary_and_a_date_that_has_passed():
    assert "earnings" in _checks(_decide(bundle=_earn_bundle(EARNINGS_IMMINENT_DAYS)))
    assert "earnings" in _checks(_decide(bundle=_earn_bundle(0)))
    assert _decide(bundle=_earn_bundle(EARNINGS_IMMINENT_DAYS + 1))["state"] == "pass"
    gone = _decide(bundle=_earn_bundle(-1))             # C3b: passed since the data loaded
    assert gone["state"] == "held" and gone["binding"]["check"] == bcs.CHECK_EARNINGS_UNKNOWN


@pytest.mark.parametrize("days,txt", [(0, "earnings are today"),
                                      (3, "earnings are in 3d"),
                                      (EARNINGS_IMMINENT_DAYS, f"earnings are in "
                                                               f"{EARNINGS_IMMINENT_DAYS}d")])
def test_the_c3b_earnings_wording_is_unchanged(days, txt):
    call = ep.redeploy_call(_headline(), _OPEN,
                            buy_check=_decide(bundle=_earn_bundle(days)))
    assert f"on its own numbers, but {txt}, so it isn't called as an entry here." in call["text"]


def test_the_stale_and_crashed_wordings_are_unchanged():
    stale = ep.redeploy_call(_headline(), _OPEN, buy_check=_decide(
        bundle=_bundle(stale_as_of="2026-12-05")))
    assert "its data needs a refresh (score uses cached data from 2026-12-05), so it isn't " \
           "confirmed as an entry here. Check 📈 Analysis after a refresh." in stale["text"]
    crashed = ep.redeploy_call(_headline(), _OPEN, buy_check=_decide(bundle="junk"))
    assert "but its data couldn't be checked, so it isn't confirmed as an entry here. " \
           "Check 📈 Analysis." in crashed["text"]
    unk = ep.redeploy_call(_headline(), _OPEN, buy_check=_decide(
        bundle=_bundle(earnings_resolved={"state": "failed", "reason": "read_failed"})))
    assert "its next earnings date couldn't be confirmed, so it isn't called as an entry " \
           "here." in unk["text"]


def test_fund_age_boundary():
    ok = _decide(bundle=_bundle(fund_cache_age_days=GROW_TODAY_MAX_FUND_AGE_DAYS))
    old = _decide(bundle=_bundle(fund_cache_age_days=GROW_TODAY_MAX_FUND_AGE_DAYS + 1))
    assert ok["state"] == "pass"
    assert old["state"] == "held" and old["binding"]["check"] == "stale"


# ═══ macro boundaries (MACRO_IMMINENT_DAYS) and the same-day release ══════════
def _cpi(days):
    return {"event": "CPI", "date": (TODAY + timedelta(days=days)).isoformat(),
            "impact": macro_calendar.HIGH, "category": "Inflation"}


def test_macro_window_boundary_through_the_real_map():
    inside = ee.macro_block_map([_cpi(MACRO_IMMINENT_DAYS)], TODAY, datetime(2026, 12, 8, 9, 0))
    outside = ee.macro_block_map([_cpi(MACRO_IMMINENT_DAYS + 1)], TODAY,
                                 datetime(2026, 12, 8, 9, 0))
    assert "macro" in _checks(_decide(macro_map=inside))
    assert _decide(macro_map=outside)["state"] == "pass"


def test_a_same_day_release_is_lifted_after_its_time_not_before():
    ev = {**_cpi(0), "time_et": "08:30"}
    before = ee.macro_block_map([ev], TODAY, datetime(2026, 12, 8, 8, 0))
    after = ee.macro_block_map([ev], TODAY, datetime(2026, 12, 8, 9, 0))
    assert "macro" in _checks(_decide(macro_map=before))
    assert _decide(macro_map=after)["state"] == "pass"


# ═══ news ════════════════════════════════════════════════════════════════════
def test_news_boundary_and_unchecked_news_does_not_hold():
    at = _decide(news_items=[{"title": "x", "compound": NEWS_SENTIMENT_NEGATIVE}])
    above = _decide(news_items=[{"title": "x", "compound": NEWS_SENTIMENT_NEGATIVE + 0.01}])
    assert "news" in _checks(at) and above["state"] == "pass"
    for none_read in (None, []):
        res = _decide(news_items=none_read)
        assert res["state"] == "pass"
        assert any(u["check"] == "news" for u in res["unchecked"])


# ═══ binding: a policy hold is never hidden behind "couldn't check" ═══════════
def test_binding_prefers_a_policy_hold_over_an_abstention():
    res = _decide(bundle=None, sold_today={T})
    assert _checks(res)[0] == "bundle_missing"          # the first leg, an abstention
    assert res["binding"]["check"] == "sold_today"
    assert res["sentence"] == res["binding"]["sentence"]


def test_binding_is_the_first_hold_when_every_hold_is_an_abstention():
    res = _decide(bundle=None, macro_map=None)
    assert set(_checks(res)) >= {"bundle_missing", "macro_unread"}
    assert res["binding"]["check"] == "bundle_missing"


def test_grow_hold_binds_first_among_policy_holds_and_leads_the_text():
    res = _decide(grow_item={"reason": "negative news", "clears_when": "when it clears"},
                  bundle=_bundle(stale_as_of="2026-12-05"))
    assert res["binding"]["check"] == "grow_held"
    call = ep.redeploy_call(_headline(), _OPEN, buy_check=res)
    assert "🏠 Grow Today holds it today: negative news." in call["text"]
    assert "It returns when it clears." in call["text"]


def test_grow_reason_is_stripped_of_dollar_and_bold():
    res = _decide(grow_item={"reason": "a $5 thing **x**", "clears_when": "$later**"})
    _clean(res["sentence"])
    _clean(res["clears_when"])


# ═══ redeploy_call: fail closed ═══════════════════════════════════════════════
_MISSING = "its buy checks didn't run. Grow Today makes today's buy calls."


@pytest.mark.parametrize("bad", [
    None, "x", 5, [], {}, {"ticker": T}, {"ticker": T, "state": "weird"},
    {"ticker": "OTHER", "state": "pass"}, {"state": "pass"},
    {"ticker": "", "state": "pass"},
])
def test_a_missing_or_mismatched_buy_check_is_never_an_entry_call(bad):
    call = ep.redeploy_call(_headline(), _OPEN, buy_check=bad)
    assert call["entry_called"] is False and call["level"] == "warning"
    assert _MISSING in call["text"]


def test_the_default_is_no_buy_check_and_therefore_no_call():
    call = ep.redeploy_call(_headline(), _OPEN)
    assert call["entry_called"] is False and _MISSING in call["text"]


def test_a_passing_buy_check_matches_the_ticker_case_insensitively():
    assert ep.redeploy_call(_headline("snow"), _OPEN,
                            buy_check=_decide())["entry_called"] is True
    assert ep.redeploy_call(_headline(), _OPEN,
                            buy_check={**_decide(), "ticker": "snow"})["entry_called"] is True


def test_a_held_result_with_no_binding_reads_as_a_crashed_check():
    call = ep.redeploy_call(_headline(), _OPEN, buy_check={"ticker": T, "state": "held"})
    assert call["entry_called"] is False and "its data couldn't be checked" in call["text"]


def test_the_template_carries_the_sentence_and_the_clear_condition():
    call = ep.redeploy_call(_headline(), _OPEN, buy_check=_decide(sold_today={T}))
    assert ("on its own numbers, but it isn't called as an entry here. You sold SNOW today; "
            "the app doesn't suggest buying a name back the same day. It returns on the next "
            "ET trading day.") in call["text"]


def test_grow_whole_day_hold_still_leads_the_posture_text():
    hold = {"reason": "the market move can't be read", "clears_when": "when it can"}
    call = ep.redeploy_call(_headline(), _OPEN, grow_hold=hold, buy_check=_decide())
    assert call["entry_called"] is False and "🏠 Grow Today holds new entries" in call["text"]


def test_non_open_postures_ignore_the_buy_check():
    flat = ep.new_entry_posture(ee.resolve_tone_state(None, False, None, 0.0, True))
    for bc in (None, _decide(), _decide(sold_today={T})):
        call = ep.redeploy_call(_headline(), flat, buy_check=bc)
        assert call["entry_called"] is False
        assert "Grow Today makes today's buy calls." in call["text"]


# ═══ sold today: the passed set, and a SELL logged a day late ═════════════════
def test_a_sell_logged_in_the_late_et_evening_counts_for_that_et_day():
    # 23:30 ET on Tue 12-08 is 04:30 UTC on Wed 12-09: the ET date decides.
    late = pd.DataFrame([{"ticker": T, "action": "SELL",
                          "traded_at": "2026-12-08T23:30:00-05:00"}])
    sold_tue = tickers_sold_on(late, TODAY)
    assert sold_tue == {T}
    assert "sold_today" in _checks(_decide(sold_today=sold_tue))
    sold_wed = tickers_sold_on(late, TODAY + timedelta(days=1))
    assert sold_wed == set() and _decide(sold_today=sold_wed)["state"] == "pass"


def test_yesterdays_sell_does_not_hold_today_and_an_unreadable_journal_does():
    yday = pd.DataFrame([{"ticker": T, "action": "SELL",
                          "traded_at": "2026-12-07T15:00:00-05:00"}])
    assert _decide(sold_today=tickers_sold_on(yday, TODAY))["state"] == "pass"
    assert tickers_sold_on(None, TODAY) is None
    res = _decide(sold_today=tickers_sold_on(None, TODAY), trades_read=True)
    assert res["binding"]["check"] == "trades_unread"


# ═══ held_tickers / beta_fit_inputs / bundle_beta ═════════════════════════════
def test_held_tickers_includes_unpriced_holdings_and_the_frame():
    rows = [{"Ticker": "AAA", "Shares": 5}, {"Ticker": "ant", "Shares": 3}]
    assert rbc.held_tickers(rows, _PDF) == {"AAA", "ANT"}
    assert rbc.held_tickers(["AAA", "ANT"], _PDF) == {"AAA", "ANT"}


def test_held_tickers_unreadable_is_none_and_an_empty_book_is_an_empty_set():
    assert rbc.held_tickers(None, _PDF) is None
    assert rbc.held_tickers(_ROWS, None) is None
    assert rbc.held_tickers(_ROWS, pd.DataFrame()) is None
    assert rbc.held_tickers([], pd.DataFrame()) == set()
    assert rbc.held_tickers("junk", _PDF) is None


def test_beta_fit_inputs_mirrors_the_brief_read():
    out = rbc.beta_fit_inputs({"beta": 1.2}, _ROWS, _PDF)
    assert out["portfolio_beta"] == 1.2 and out["fit_state"]["state"] == bcs.FIT_READY
    assert rbc.beta_fit_inputs(None, _ROWS, _PDF)["portfolio_beta"] is None
    assert rbc.beta_fit_inputs({"beta": float("nan")}, _ROWS, _PDF)["portfolio_beta"] is None
    assert rbc.beta_fit_inputs({}, None, None)["fit_state"]["state"] == bcs.FIT_UNKNOWN


def test_bundle_beta():
    assert rbc.bundle_beta({"risk_metrics": {"beta": 1.5}}) == 1.5
    for bad in (None, {}, {"risk_metrics": None}, {"risk_metrics": {"beta": float("inf")}},
                {"risk_metrics": {"beta": True}}, "x"):
        assert rbc.bundle_beta(bad) is None


# ═══ grow_ticker_hold / grow_day_hold ═════════════════════════════════════════
_D = "2026-12-08"
_KW = dict(brief_date=_D, today=_D, brief_epoch=2, epoch=2)

_BUCKET_ITEMS = {
    "macro_blocked_picks": {"ticker": T, "reason": "CPI (2026-12-10) — 2d away",
                            "gate_id": "G-07"},
    "sector_blocked_picks": {"ticker": T, "reason": "AI & Data sector already ≥ 35% hard cap",
                             "gate_id": "G-16"},
    "sector_unknown_picks": {"ticker": T, "reason": "Sector unknown"},
    "beta_blocked_picks": {"ticker": T, "reason": "beta", "clears_when": "c1", "gate_id": "G-06"},
    "beta_unknown_picks": {"ticker": T, "reason": "beta?", "clears_when": "c2"},
    "fit_unpriced_picks": {"ticker": T, "reason": "unpriced", "clears_when": "c3"},
    "earnings_unknown_picks": {"ticker": T, "reason": "earn?", "clears_when": "c4"},
    "earnings_waiting": {"ticker": T, "label": "⚠️ Caution", "one_liner": "Wait for the print"},
    "news_skipped": {"ticker": T, "label": "❌ Negative News", "one_liner": "negative tone"},
    "flat_day_held": {"ticker": T, "reason": "flat", "clears_when": "c5"},
    # XcheckGrowTodaySize C1: a pick / mover / ETF pick whose two price sources disagree
    "price_held_picks": {"ticker": T, "reason": "sources disagree", "clears_when": "c5b",
                         "gate_id": None},
    # D1 C3: the own-chart hold (G-42g for a stock) and its abstention (no gate id)
    "deterioration_held_picks": {"ticker": T, "reason": "own chart reads EXIT (x); clears at or "
                                 "above about 88.01", "clears_when": "c5c", "gate_id": "G-42g"},
    "deterioration_unread_picks": {"ticker": T, "reason": "its own chart couldn't be read (no daily "
                                   "price history)", "clears_when": "c5d", "gate_id": None},
    # ClusterWeightUncapped C2a: the correlated-group cap's holds
    "group_held_picks": {"ticker": T, "reason": "Not buying today: grp", "clears_when": "c6",
                         "gate_id": "G-39g"},
    "group_held_adds": {"ticker": T, "reason": "Not an add today: grp", "clears_when": "c7",
                        "gate_id": "G-39g"},
    # C2b: an overflow name the cap held (never ledgered, so no gate id)
    "group_held_other": {"ticker": T, "reason": "Not buying today: grp", "clears_when": "c8",
                         "gate_id": None},
}


def test_every_bucket_is_read_from_its_real_item_shape():
    assert set(_BUCKET_ITEMS) == set(rbc._GROW_PICK_HOLD_BUCKETS)
    for bucket, item in _BUCKET_ITEMS.items():
        got = rbc.grow_ticker_hold({bucket: [{"ticker": "OTHER"}, item]}, "snow", **_KW)
        assert got is not None and got["bucket"] == bucket, bucket
        assert got["reason"] and got["clears_when"]
        _clean(got["reason"])
        _clean(got["clears_when"])
    one = rbc.grow_ticker_hold({"earnings_waiting": [_BUCKET_ITEMS["earnings_waiting"]]}, T, **_KW)
    assert one["reason"] == "Wait for the print"                    # one_liner, no `reason`
    assert one["clears_when"] == "after the earnings report"
    g = rbc.grow_ticker_hold({"beta_blocked_picks": [_BUCKET_ITEMS["beta_blocked_picks"]]}, T, **_KW)
    assert g["clears_when"] == "c1" and g["gate_id"] == "G-06"


def test_new_picks_and_overflow_are_not_holds():
    grow = {"new_picks": [{"ticker": T}], "overflow_picks": [{"ticker": T}]}
    assert rbc.grow_ticker_hold(grow, T, **_KW) is None


@pytest.mark.parametrize("kw", [
    dict(brief_date="2026-12-07"),                          # yesterday's brief
    dict(brief_date=None), dict(today=None),
    dict(brief_epoch=1), dict(brief_epoch=None),            # another book epoch
])
def test_a_stale_brief_says_nothing_about_today(kw):
    grow = {"macro_blocked_picks": [_BUCKET_ITEMS["macro_blocked_picks"]],
            "entry_hold": {"reason": "r"}}
    args = {**_KW, **kw}
    assert rbc.grow_ticker_hold(grow, T, **args) is None
    assert rbc.grow_day_hold(grow, **args) is None


def test_the_date_is_compared_on_its_first_ten_characters():
    grow = {"macro_blocked_picks": [_BUCKET_ITEMS["macro_blocked_picks"]]}
    kw = {**_KW, "brief_date": "2026-12-08T09:45:00"}
    assert rbc.grow_ticker_hold(grow, T, **kw) is not None


def test_grow_ticker_hold_garbage_never_raises():
    for grow in (None, "x", [], {"macro_blocked_picks": "x"}, {"macro_blocked_picks": [None, 3]}):
        assert rbc.grow_ticker_hold(grow, T, **_KW) is None
    assert rbc.grow_ticker_hold({"flat_day_held": [{"ticker": T}]}, "", **_KW) is None


def test_grow_day_hold_reads_a_real_entry_hold():
    from stock_analyzer.daily_briefing import _grow_today
    gt = _grow_today(make_port_df([{"ticker": "AAA"}]), None, [], {}, TODAY, 100_000.0,
                     {"tone": "flat", "sp500_pct": 0.0, "tone_available": False})
    hold = rbc.grow_day_hold(gt, **_KW)
    assert isinstance(hold, dict) and hold.get("reason") and hold.get("clears_when")
    assert rbc.grow_day_hold({**gt, "entry_hold": None}, **_KW) is None


def test_drift_guard_every_picks_bucket_daily_briefing_builds_is_covered():
    # the group buckets' literals live in group_cap.py / group_cap_surfaces.py (C2a), not here
    src = "".join((_ROOT / "stock_analyzer" / f).read_text(encoding="utf-8")
                  for f in ("daily_briefing.py", "group_cap.py", "group_cap_surfaces.py"))
    literals = set(re.findall(r'"([a-z_]+_picks)"', src))
    assert {"macro_blocked_picks", "beta_blocked_picks", "new_picks", "overflow_picks"} <= literals
    held_lists = literals - {"new_picks", "overflow_picks"}
    assert held_lists <= set(rbc._GROW_PICK_HOLD_BUCKETS), held_lists - set(
        rbc._GROW_PICK_HOLD_BUCKETS)
    for b in rbc._GROW_PICK_HOLD_BUCKETS:
        assert f'"{b}"' in src, b


# ═══ section caption ══════════════════════════════════════════════════════════
def test_section_unpriced_caption():
    up = {"ANT": SEC}
    cap = rbc.section_unpriced_caption([SEC, "Energy"], up)
    assert cap == (f"⚠️ {SEC}: a holding in this sector (ANT) couldn't be priced this run, so "
                   f"the sector's weight reads low. No {SEC} name here is called as an entry "
                   "until it can be priced.")
    assert "for this name" not in cap
    assert rbc.section_unpriced_caption(["Energy"], up) is None
    assert rbc.section_unpriced_caption([SEC], {}) is None
    assert rbc.section_unpriced_caption([SEC], None) is None
    assert rbc.section_unpriced_caption(None, up) is None
    _clean(cap)
    allsec = rbc.section_unpriced_caption([SEC, "Energy"], {"ZZZ": bcs.UNPRICED_ALL})
    assert allsec.endswith("No AI & Data or Energy name here is called as an entry until "
                           "it can be priced.")
    assert allsec.startswith("⚠️ ZZZ couldn't be priced and its sector isn't in the app's "
                             "sector map")
    _clean(allsec)


def test_section_unpriced_caption_plural_and_two_sectors():
    up = {"ANT": SEC, "SNOW": SEC, "XOM": "Energy"}
    cap = rbc.section_unpriced_caption([SEC, "Energy"], up)
    assert (f"{SEC}: holdings in this sector (ANT, SNOW) couldn't be priced this run, so the "
            "sector's weight reads low") in cap
    assert "Energy: a holding in this sector (XOM) couldn't be priced" in cap
    assert cap.endswith(f"No {SEC} or Energy name here is called as an entry until they can "
                        "be priced.")
    _clean(cap)


def test_classified_sectors_uses_the_buy_checks_own_placement():
    # SNOW is curated (AI & Data); the display label is irrelevant. A name the app can't
    # classify (no curated sector, no usable provider label) is skipped.
    out = rbc.classified_sectors([("snow", None), ("ZZQQ", None), ("SNOW", "Technology")], _PDF)
    assert out == [SEC]
    # an uncurated name takes its provider label's curated translation, like `decide`
    from stock_analyzer import sector_fit
    ctx = sector_fit.sector_gate_context("ZZQQ", "Energy", _PDF)
    assert ctx["classified"]
    assert rbc.classified_sectors([("ZZQQ", "Energy")], _PDF) == [ctx["sector"]]
    assert rbc.classified_sectors(None, _PDF) == []
    assert rbc.classified_sectors([("bad",)], _PDF) == []      # unpackable pair is skipped
    assert rbc.classified_sectors(5, _PDF) == []


def test_classified_sectors_feeds_the_caption_the_same_sector_decide_holds_on():
    fs = _fit()
    pairs = [(T, None)]
    secs = rbc.classified_sectors(pairs, _PDF)
    up = {"ANT": SEC}
    assert rbc.section_unpriced_caption(secs, up) is not None
    d = _decide(beta_fit={"portfolio_beta": 1.0, "fit_state": {**fs, "unpriced": up}})
    assert [h["check"] for h in d["holds"] if h["check"] == "fit_unpriced"] == ["fit_unpriced"]


def test_not_listed_caption_words_each_name_by_its_own_reason():
    up = {"ANT": SEC}
    assert rbc.not_listed_caption(["ANT"], up) == (
        "ℹ️ Not listed: ANT couldn't be priced this run, so it dropped out of the book this "
        "list was built from, but you hold it.")
    assert rbc.not_listed_caption(["MSFT"], up) == "ℹ️ Not listed: you already hold MSFT."
    assert rbc.not_listed_caption(["msft", "NVDA"], {}) == (
        "ℹ️ Not listed: you already hold MSFT and NVDA.")
    assert rbc.not_listed_caption(["A", "B", "C"], None) == (
        "ℹ️ Not listed: you already hold A, B and C.")
    two = rbc.not_listed_caption(["ANT", "SNOW", "MSFT"], {"ANT": SEC, "SNOW": SEC})
    assert two == ("ℹ️ Not listed: ANT and SNOW couldn't be priced this run, so they dropped "
                   "out of the book this list was built from, but you hold them; "
                   "you already hold MSFT.")
    assert rbc.not_listed_caption([], up) is None
    assert rbc.not_listed_caption(None, up) is None
    _clean(two)


# ═══ HomeBundleAddAge: the add call must be current ═══════════════════════════
def _et(y, m, d, hh, mm, ss=0):
    return datetime(y, m, d, hh, mm, ss, tzinfo=ET)


def _ctx(read_at, **over):
    c = {"tone": "bull", "sp500_pct": 1.0, "tone_available": True, "tone_read_at": read_at}
    c.update(over)
    return c


_ADD = {"tone": "bull", "add_positions": [{"ticker": "MRVL"}]}


def _hv(grow, ctx, now, ticker="MRVL"):
    return sizing_path.held_add_verdict(ticker, grow, brief_date=_D, today=_D, brief_epoch=1,
                                        epoch=1, home_ctx=ctx, now_et=now)


def test_the_threshold_is_the_shared_tone_read_age():
    assert TONE_HOME_READ_MAX_AGE_MINUTES == BRIEF_AUTO_REFRESH_MINUTES == 30


def test_an_add_under_the_age_bound_is_offered_and_at_the_bound_is_not():
    read = _et(2026, 12, 8, 10, 0)
    keep = _hv(_ADD, _ctx(read), read + timedelta(minutes=29, seconds=59))
    assert keep["state"] == "add" and keep["reason"] == "Grow Today's add call today"
    aged = _hv(_ADD, _ctx(read), read + timedelta(minutes=30))
    assert aged["state"] == "unknown"
    assert aged["reason"] == ("Grow Today's add call is from 10:00 AM ET, more than 30 minutes "
                              "old — use 🔄 Refresh Signals on 🏠 Home to rebuild it.")


def test_a_pre_open_read_seen_after_the_open_is_another_session():
    read = _et(2026, 12, 8, 9, 29, 0)
    out = _hv(_ADD, _ctx(read), _et(2026, 12, 8, 9, 35))        # 6 minutes old, but pre-open
    assert out["state"] == "unknown"
    assert out["reason"] == ("Grow Today's add call is from an earlier session — use 🔄 Refresh "
                             "Signals on 🏠 Home to rebuild it.")


def test_a_missing_or_unreadable_read_time_downgrades():
    msg = ("Grow Today's add call has no readable build time — use 🔄 Refresh Signals on "
           "🏠 Home to rebuild it.")
    now = _et(2026, 12, 8, 10, 5)
    no_key = {"tone": "bull", "sp500_pct": 1.0, "tone_available": True}
    assert _hv(_ADD, no_key, now)["reason"] == msg
    assert _hv(_ADD, _ctx(datetime(2026, 12, 8, 10, 0)), now)["reason"] == msg   # naive
    assert _hv(_ADD, _ctx(_et(2026, 12, 8, 11, 0)), now)["reason"] == msg        # in the future
    assert _hv(_ADD, None, now)["state"] == "unknown"                           # no context at all
    assert _hv(_ADD, "junk", now)["state"] == "unknown"
    assert _hv(_ADD, _ctx(_et(2026, 12, 8, 10, 0)), None)["state"] == "unknown"  # no clock


def test_dst_fall_back_hour_is_computed_in_utc():
    # Sun 2026-11-01: 01:30 happens twice. Read at the FIRST 01:51 (EDT, 05:51 UTC), now at
    # the SECOND 01:20 (EST, 06:20 UTC) = 29 minutes later; wall-clock subtraction would
    # read it as negative.
    read = datetime(2026, 11, 1, 1, 51, tzinfo=ET, fold=0)
    now29 = datetime(2026, 11, 1, 1, 20, tzinfo=ET, fold=1)
    now30 = datetime(2026, 11, 1, 1, 21, tzinfo=ET, fold=1)
    assert (now29.astimezone(ET).utcoffset() != read.utcoffset())
    assert _hv(_ADD, _ctx(read), now29)["state"] == "add"
    assert _hv(_ADD, _ctx(read), now30)["state"] == "unknown"


def test_paused_and_not_called_pass_through_an_old_read():
    old_read, now = _et(2026, 12, 8, 9, 0), _et(2026, 12, 8, 12, 0)
    paused = {"tone": "bull", "beta_blocked_adds": [{"ticker": "MRVL", "reason": "R",
                                                     "gate_id": "G-06"}]}
    assert _hv(paused, _ctx(old_read), now)["state"] == "paused"
    assert _hv(paused, _ctx(old_read), now)["reason"] == "R"
    assert _hv({"tone": "bear"}, _ctx(old_read), now)["state"] == "not_called"
    held_day = {"tone": "flat", "entry_hold": {"reason": "the market move couldn't be read"}}
    assert _hv(held_day, _ctx(old_read), now)["state"] == "not_called"


def test_a_weekend_build_keeps_the_entry_hold_reading():
    sat_read, sat_now = _et(2026, 12, 5, 10, 0), _et(2026, 12, 5, 10, 5)
    grow = {"tone": "flat", "entry_hold": {"reason": "today's session hasn't opened yet"},
            "add_positions": []}
    out = _hv(grow, _ctx(sat_read), sat_now)
    assert out["state"] == "not_called" and "holds new picks and adds" in out["reason"]
    # a Saturday read is current on Saturday (same price-move session)
    assert _hv(_ADD, _ctx(sat_read), sat_now)["state"] == "add"


def test_a_failed_home_read_falls_through_to_the_entry_hold_reading():
    failed = _ctx(_et(2026, 12, 8, 10, 0), tone_available=False)
    now = _et(2026, 12, 8, 10, 5)
    grow = {**_ADD, "entry_hold": {"reason": "the market move couldn't be read"}}
    out = _hv(grow, failed, now)
    assert out["state"] == "not_called" and "holds new picks and adds" in out["reason"]
    # no entry_hold: never the false "Not an add candidate today" tone reading
    bare = _hv(_ADD, failed, now)
    assert bare["state"] == "unknown"
    assert bare["reason"] == ("Grow Today couldn't read the market for this build, so its "
                              "add call isn't available — use 🔄 Refresh Signals on 🏠 Home "
                              "to rebuild it.")


def test_date_and_epoch_legs_still_come_first():
    read, now = _et(2026, 12, 8, 10, 0), _et(2026, 12, 8, 10, 5)
    for kw in (dict(brief_date="2026-12-07"), dict(brief_epoch=9)):
        out = sizing_path.held_add_verdict(
            "MRVL", _ADD, **{**dict(brief_date=_D, today=_D, brief_epoch=1, epoch=1), **kw},
            home_ctx=_ctx(read), now_et=now)
        assert out["state"] == "unknown"
        assert out["reason"] == sizing_path._UNKNOWN_REASON


def test_home_ctx_and_now_et_are_required():
    with pytest.raises(TypeError):
        sizing_path.held_add_verdict("MRVL", _ADD, brief_date=_D, today=_D, brief_epoch=1,
                                     epoch=1)


# ═══ JournalNoteFitHolds ══════════════════════════════════════════════════════
def _near(t, kind, caution="the sector is full"):
    return {"ticker": t, "action": "NEAR_ENTRY", "suppression_kind": kind,
            "portfolio_caution": caution}


@pytest.mark.parametrize("kind", ["sector", "beta", "sector_unknown", "fit_unknown",
                                  "beta_unknown", "fit_unpriced"])
def test_a_fit_held_near_entry_card_joins_the_held_cache(kind):
    c = ee.watchlist_held_cache([_near("bkng", kind, "why it is held")], "2026-12-08")
    assert c == {"day": "2026-12-08", "held": {"BKNG": "why it is held"}, "fit": ["BKNG"]}


def test_g13_rr_and_ordinary_near_entry_cards_stay_out():
    recs = [_near("A", "rr"), {"ticker": "B", "action": "NEAR_ENTRY"},
            _near("C", "entry_macro"), {"ticker": "D", "action": "ENTER_NOW"}, "junk", None]
    assert ee.watchlist_held_cache(recs, "2026-12-08")["held"] == {}


def test_entry_held_cards_still_join_and_a_missing_caution_gets_a_default():
    recs = [{"ticker": "x", "action": "ENTRY_HELD", "hold_reason": "macro event"},
            {"ticker": "y", "action": "NEAR_ENTRY", "suppression_kind": "beta",
             "portfolio_caution": None}]
    held = ee.watchlist_held_cache(recs, "2026-12-08")["held"]
    assert held["X"] == "macro event" and held["Y"] == "held by the portfolio-fit check"
    assert ee.watchlist_held_cache(None, "2026-12-08") is None


def test_journal_note_per_ticker_and_whole_day_grow_texts():
    day = "2026-12-08"
    per = ee.journal_hold_note("snow", None, day,
                               grow_hold={"reason": "CPI (2026-12-10) — 2d away."})
    assert per == "Note: SNOW is held in today's 🏠 Grow Today — CPI (2026-12-10) — 2d away."
    whole = ee.journal_hold_note("SNOW", None, day, grow_entry_hold={
        "reason": "the market move couldn't be read"})
    assert whole == ("Note: 🏠 Grow Today is holding new buys today — the market move "
                     "couldn't be read.")
    assert ee.journal_hold_note("SNOW", None, day) is None
    assert ee.journal_hold_note("SNOW", None, day, grow_hold={"reason": ""}) is None
    assert ee.journal_hold_note("SNOW", None, day, grow_hold="junk", grow_entry_hold=3) is None


def test_journal_note_precedence_watchlist_then_ticker_then_whole_day():
    day = "2026-12-08"
    cache = {"day": day, "held": {"SNOW": "macro event"}}
    both = dict(grow_hold={"reason": "g"}, grow_entry_hold={"reason": "w"})
    assert ee.journal_hold_note("SNOW", cache, day, **both) == "Note: SNOW is held today — macro event."
    assert ee.journal_hold_note("SNOW", cache, "2026-12-09", **both).startswith(
        "Note: SNOW is held in today's 🏠 Grow Today")
    assert ee.journal_hold_note("SNOW", None, day, grow_entry_hold={"reason": "w"}).startswith(
        "Note: 🏠 Grow Today is holding new buys today")


def test_journal_note_watchlist_cache_reason_loses_its_trailing_period():
    day = "2026-12-08"
    cache = {"day": day, "held": {"SNOW": "Beta 1.6 is over the limit.", "X": "macro event"}}
    assert ee.journal_hold_note("SNOW", cache, day) == (
        "Note: SNOW is held today — Beta 1.6 is over the limit.")
    assert ".." not in ee.journal_hold_note("SNOW", cache, day)
    assert ee.journal_hold_note("X", cache, day) == "Note: X is held today — macro event."


def test_journal_note_existing_behaviour_is_unchanged():
    cache = {"day": "2026-12-08", "held": {"BKNG": "r"}}
    assert ee.journal_hold_note("bkng", cache, "2026-12-08") == "Note: BKNG is held today — r."
    assert ee.journal_hold_note("AAPL", cache, "2026-12-08") is None
    assert ee.journal_hold_note("BKNG", None, "2026-12-08") is None
    assert ee.journal_hold_note("BKNG", cache, "2026-12-09") is None
    assert ee.journal_hold_note("BKNG", {"day": "2026-12-08", "held": None}, "2026-12-08") is None


# ═══ the module is a reviewed gate file, pure, and never uses a bare number ═══
def test_module_is_a_gate_file():
    import sys
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/redeploy_buy_check.py" in p._GATE_FILES


def test_module_imports_no_streamlit_db_or_clock():
    src = (_ROOT / "stock_analyzer" / "redeploy_buy_check.py").read_text(encoding="utf-8")
    imports = chr(10).join(ln for ln in src.splitlines() if ln.startswith(("import ", "from ")))
    for bad in ("streamlit", "stock_analyzer.db", "stock_analyzer import db"):
        assert bad not in imports, bad
    for bad in ("datetime.now", "date.today", "utcnow", "now_et(", "today_et("):
        assert bad not in src, bad


# ═══ app.py wiring pins (render-only; no test imports app.py) ═══
# Parsed through the shared AST cache: a plain parse of the 3 MB app costs a minute.
import ast as _ast

from tests._ast_cache import shared_tree as _parse_cached


def _app_tree():
    return _parse_cached(_ROOT / "app.py")


def _attr_calls(tree, attr, base=None):
    return [n for n in _ast.walk(tree)
            if isinstance(n, _ast.Call) and isinstance(n.func, _ast.Attribute)
            and n.func.attr == attr
            and (base is None or (isinstance(n.func.value, _ast.Name)
                                  and n.func.value.id == base))]


def _name_calls(tree, name):
    return [n for n in _ast.walk(tree)
            if isinstance(n, _ast.Call) and isinstance(n.func, _ast.Name) and n.func.id == name]


def _kwnames(call):
    return {k.arg for k in call.keywords}


def _kwval(call, name):
    return next((k.value for k in call.keywords if k.arg == name), None)


def _assigned_from(tree, var, attr, base):
    """True when some `var = ... base.attr(...) ...` assignment exists."""
    for n in _ast.walk(tree):
        if (isinstance(n, _ast.Assign)
                and any(isinstance(t, _ast.Name) and t.id == var for t in n.targets)
                and any(isinstance(c, _ast.Call) and isinstance(c.func, _ast.Attribute)
                        and c.func.attr == attr
                        and isinstance(c.func.value, _ast.Name) and c.func.value.id == base
                        for c in _ast.walk(n.value))):
            return True
    return False


def _inside_entry_if(tree, call):
    """True when `call` sits inside an `if <something> == "entry":` body."""
    for n in _ast.walk(tree):
        if (isinstance(n, _ast.If) and isinstance(n.test, _ast.Compare)
                and any(isinstance(c, _ast.Constant) and c.value == "entry"
                        for c in n.test.comparators)):
            if any(c is call for b in n.body for c in _ast.walk(b)):
                return True
    return False


def test_both_redeploy_calls_pass_the_buy_check_and_no_bundle_or_today():
    calls = _attr_calls(_app_tree(), "redeploy_call", "_entry_posture")
    assert len(calls) == 2
    for c in calls:
        kw = _kwnames(c)
        assert "buy_check" in kw and "grow_hold" in kw
        assert "bundle" not in kw and "today" not in kw


def test_both_buy_check_runs_are_only_for_an_entry_headline():
    tree = _app_tree()
    runs = _name_calls(tree, "_redeploy_buy_check")
    assert len(runs) == 2                                    # Home + Signals
    lanes = sorted(_ast.literal_eval(_kwval(r, "lane")) for r in runs)
    assert lanes == ["pick", "watchlist"]
    for r in runs:
        assert _inside_entry_if(tree, r)
        for k in ("held_rows", "port_df", "port_risk", "macro_events", "trades", "grow_item"):
            assert k in _kwnames(r), k


def test_the_live_macro_calendar_is_built_only_for_an_entry_headline():
    tree = _app_tree()
    page_calls = _name_calls(tree, "_page_macro_events")
    assert len(page_calls) == 1 and _inside_entry_if(tree, page_calls[0])


def test_both_redeploy_pools_exclude_every_holding_through_held_tickers():
    tree = _app_tree()
    assert _assigned_from(tree, "_held_set", "held_tickers", "redeploy_buy_check")   # Home pool
    assert _assigned_from(tree, "_sg_held", "held_tickers", "redeploy_buy_check")    # Signals
    # The Home redeploy pool (first arg `_sec_name`); the Risk Analysis beta list's own
    # pool call (`_bd_sec`, a sibling not in this batch) is not the redeploy headline.
    pools = [p for p in _name_calls(tree, "diversifying_candidate_pool")
             if isinstance(p.args[0], _ast.Name) and p.args[0].id == "_sec_name"]
    assert len(pools) == 1
    assert isinstance(pools[0].args[1], _ast.Name) and pools[0].args[1].id == "_held_set"
    src = (_ROOT / "app.py").read_text(encoding="utf-8")
    assert "if str(_x).strip().upper() not in _sg_held" in src      # Signals filters its list


def test_signals_reads_the_book_from_homes_one_build_via_get_or_offline():
    src = (_ROOT / "app.py").read_text(encoding="utf-8")
    assert '_sg_held_rows = _get_or_offline(st.session_state, "_last_held_tickers")' in src
    assert '_sg_port_risk = _get_or_offline(st.session_state, "_port_risk_cache")' in src


def test_both_held_add_verdict_sites_pass_the_age_leg():
    # 📈 Analysis (Option B C1a: now inside buy_decision.decide) + ⚖️ Rebalancer (app.py)
    sites = (_attr_calls(_app_tree(), "held_add_verdict", "_sizing_path")
             + _attr_calls(_parse_cached(_ROOT / "stock_analyzer" / "buy_decision.py"),
                           "held_add_verdict", "_sizing_path"))
    assert len(sites) == 2
    for c in sites:
        assert {"home_ctx", "now_et"} <= _kwnames(c)


def test_the_journal_hold_note_site_passes_grow_todays_holds():
    # A6 C9b: the one site is `stale_withhold.journal_buy_note`, which takes Grow Today's dict
    # (`grow=`) and the memo's date / epoch legs (`**_memo_grow_kw(memo)`) and builds both holds.
    sites = _attr_calls(_app_tree(), "journal_buy_note", "stale_withhold")
    assert len(sites) == 1
    assert {"held_cache", "held_cache_freshness", "grow"} <= _kwnames(sites[0])
    splats = [k.value for k in sites[0].keywords if k.arg is None]
    assert len(splats) == 1 and isinstance(splats[0], _ast.Call)
    assert splats[0].func.id == "_memo_grow_kw"
    assert not _attr_calls(_app_tree(), "journal_hold_note", "_entry_elig")


def test_the_unpriced_sector_caption_is_rendered_on_both_surfaces():
    sites = _attr_calls(_app_tree(), "section_unpriced_caption", "redeploy_buy_check")
    assert len(sites) == 2
    # each is fed the CLASSIFIED sectors (never a display label)
    for c in sites:
        assert isinstance(c.args[0], _ast.Call)
        assert isinstance(c.args[0].func, _ast.Attribute)
        assert c.args[0].func.attr == "classified_sectors"
    assert len(_attr_calls(_app_tree(), "classified_sectors", "redeploy_buy_check")) == 2


def test_the_not_listed_caption_is_worded_by_the_pure_helper():
    sites = _attr_calls(_app_tree(), "not_listed_caption", "redeploy_buy_check")
    assert len(sites) == 1
    src = (_ROOT / "app.py").read_text(encoding="utf-8")
    assert "ℹ️ Not listed:" not in src

"""TrendHeldBuys C4: Evening Debrief -> Plan vs Reality names a held-back name that was
bought, from TODAY's gate-hold ledger rows (the brief drops it after the buy), with the
trend buckets, the trend Go sentence and the two sibling overclaim fixes.
Pure logic; app.py wiring pinned by source (no test imports app.py)."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import evening_debrief as ed

pytestmark = pytest.mark.fast

TODAY = date(2026, 12, 17)
APP = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")


def _row(ticker="CPA", gate="G-37g", lane="new_pick", day="2026-12-17", cf=True,
         source="app", comp=70.0):
    return {"ticker": ticker, "gate_id": gate, "lane": lane, "rec_date": day,
            "counterfactual": cf, "source": source, "composite_score": comp}


def _bought(*tickers):
    return [{"ticker": t, "action": "BUY"} for t in tickers]


def _trend(state="hold", label="Falling", close="Wed Dec 16 close"):
    return {"state": state, "label_text": label, "close_text": close}


def _brief(**grow):
    return {"grow_today": grow}


def _pvr(brief, trades=(), led=None, today=TODAY, journal=None, pct=None, calls=None):
    return ed._plan_vs_reality(brief, list(trades), pct or {}, led, today, journal, calls)


# ── held names come from today's ledger, not the brief ───────────────────────

def test_a_bought_name_the_brief_dropped_is_still_named_from_the_ledger():
    # after a logged buy the held-pool exclusion removed CPA from the build: empty buckets
    brief = _brief(trend_hold=_trend(), trend_held_picks=[], trend_held_adds=[])
    out = _pvr(brief, _bought("CPA"), [_row()])
    assert [b["ticker"] for b in out["bought_while_held"]] == ["CPA"]
    assert out["bought_while_held"][0]["basis"] == "ledger"
    assert out["bought_while_held"][0]["text"] == (
        "Bought CPA today while the app held it back (Grow Today: the S&P 500 trend hold). "
        "Not a Go signal, so not graded here.")
    assert out["held_today"][0]["ticker"] == "CPA"
    assert out["ledger_unread_note"] is None


def test_only_todays_rows_count_and_only_bought_names_get_a_line():
    led = [_row("CPA", day="2026-12-16"), _row("META"), _row("AMD")]
    out = _pvr(_brief(), _bought("CPA", "META"), led)
    assert [b["ticker"] for b in out["bought_while_held"]] == ["META"]
    assert [h["ticker"] for h in out["held_today"]] == ["AMD", "META"]


def test_the_watchlist_lane_row_on_a_name_already_held_is_not_a_hold():
    led = [_row("META", gate="G-37", lane="downgrade")]
    held = pd.DataFrame([{"ticker": "META", "action": "BUY", "shares": 5,
                          "traded_at": "2026-11-02T15:00:00+00:00"}])
    assert _pvr(_brief(), _bought("META"), led, journal=held)["held_today"] == []
    flat = pd.DataFrame([], columns=["ticker", "action", "shares", "traded_at"])
    out = _pvr(_brief(), _bought("META"), led, journal=flat)
    assert out["bought_while_held"][0]["text"].startswith(
        "Bought META today while the app held it back (Watchlist: the S&P 500 trend hold)")
    # no journal -> unknowable -> not counted
    assert _pvr(_brief(), _bought("META"), led)["held_today"] == []


def test_a_name_the_latest_build_calls_a_go_is_not_reported_as_bought_while_held():
    brief = _brief(new_picks=[{"ticker": "CPA", "score": 80, "composite_score": 75}])
    out = _pvr(brief, _bought("CPA"), [_row()])
    assert out["bought_while_held"] == []
    assert out["go_picks"][0]["action_taken"] is True


def test_a_name_with_an_entry_call_today_is_never_named_held_back():
    # D4 "any call wins": CPA has a logged call today (the build already dropped it), AMD does not
    led = [_row("CPA"), _row("AMD")]
    out = _pvr(_brief(), _bought("CPA", "AMD"), led, calls={"CPA"})
    assert [b["ticker"] for b in out["bought_while_held"]] == ["AMD"]
    # without the calls set (not supplied / unreadable) nothing extra is skipped
    out = _pvr(_brief(), _bought("CPA", "AMD"), led, calls=None)
    assert [b["ticker"] for b in out["bought_while_held"]] == ["AMD", "CPA"]
    # an empty set (read, no calls) skips nothing
    out = _pvr(_brief(), _bought("CPA"), led, calls=set())
    assert [b["ticker"] for b in out["bought_while_held"]] == ["CPA"]


def test_a_called_name_with_an_unread_ledger_raises_no_note_and_no_build_line():
    brief = _brief(news_skipped=[{"ticker": "CPA"}])
    out = _pvr(brief, _bought("CPA"), None, calls={"cpa"})
    assert out["bought_while_held"] == [] and out["ledger_unread_note"] is None


def test_build_evening_debrief_passes_call_tickers_through():
    j = pd.DataFrame([{"id": 1, "ticker": "CPA", "action": "BUY", "shares": 5, "price": 1.0,
                       "traded_at": "2026-12-17T15:00:00+00:00"}])
    out = ed.build_evening_debrief(
        brief=_brief(), trades_df=j, port_df=None, held_data={}, macro_events=[],
        today=TODAY, suppressions=[_row("CPA")], call_tickers={"CPA"})
    assert out["plan_vs_reality"]["bought_while_held"] == []


def _journal(*rows):
    return pd.DataFrame([{"id": i, "ticker": t, "action": a, "shares": 5, "price": 100.0,
                          "traded_at": at} for i, (t, a, at) in enumerate(rows, 1)])


def _build(journal, led, today=TODAY):
    return ed.build_evening_debrief(
        brief=_brief(), trades_df=journal, port_df=None, held_data={}, macro_events=[],
        today=today, suppressions=led)


def test_trade_day_is_the_et_day_for_after_hours_and_late_logged_fills():
    # 17:30 ET and 20:30 ET on 12-17 (UTC date 12-17 / 12-18) are today; 12-16 is not
    j = _journal(("CPA", "BUY", "2026-12-17T22:30:00+00:00"),
                 ("META", "BUY", "2026-12-18T01:30:00+00:00"),
                 ("AMD", "BUY", "2026-12-16T15:00:00+00:00"))
    led = [_row("CPA"), _row("META"), _row("AMD", day="2026-12-16")]
    out = _build(j, led)["plan_vs_reality"]
    assert [b["ticker"] for b in out["bought_while_held"]] == ["CPA", "META"]
    assert ed.has_buy_today(j, TODAY) is True
    assert ed.has_buy_today(j, date(2026, 12, 18)) is False


def test_a_weekend_visit_has_no_buy_today_and_names_nothing():
    sat = date(2026, 12, 19)
    j = _journal(("CPA", "BUY", "2026-12-18T15:00:00+00:00"))
    assert ed.has_buy_today(j, sat) is False
    assert _build(j, [_row("CPA", day="2026-12-18")], today=sat)["plan_vs_reality"][
        "bought_while_held"] == []
    assert ed.has_buy_today(None, sat) is False
    assert ed.has_buy_today(pd.DataFrame(), sat) is False


def test_dst_change_day_fill_is_still_that_et_day():
    # 2027-03-14 (DST starts): 01:30 EST = 06:30Z; a 20:30 EDT fill = 00:30Z on 03-15
    day = date(2027, 3, 14)
    j = _journal(("CPA", "BUY", "2027-03-15T00:30:00+00:00"))
    led = [_row("CPA", day="2027-03-14")]
    assert [b["ticker"] for b in _build(j, led, today=day)["plan_vs_reality"][
        "bought_while_held"]] == ["CPA"]


# ── ledger unreadable ───────────────────────────────────────────────────────

def test_unreadable_ledger_falls_back_to_the_brief_buckets_and_says_so_once():
    brief = _brief(trend_hold=_trend(), trend_held_picks=[{"ticker": "CPA"}],
                   news_skipped=[{"ticker": "AMD"}])
    out = _pvr(brief, _bought("CPA", "AMD", "XYZ"), None)
    assert out["held_today"] is None
    assert [b["text"] for b in out["bought_while_held"]] == [
        "Bought AMD today; your latest Home build listed it as held back: "
        "\u274c signal-check skip.",
        "Bought CPA today; your latest Home build listed it as held back: "
        "trend hold (would-be picks).",
    ]
    assert all(b["basis"] == "build" for b in out["bought_while_held"])
    assert out["ledger_unread_note"] == (
        "The gate-hold ledger couldn't be read, so a name held in an earlier build today "
        "may be missing here.")


def test_no_note_when_nothing_was_bought_or_only_go_picks_were():
    assert _pvr(_brief(), [], None)["ledger_unread_note"] is None
    brief = _brief(new_picks=[{"ticker": "CPA", "score": 80, "composite_score": 75}])
    assert _pvr(brief, _bought("CPA"), None)["ledger_unread_note"] is None


def test_a_readable_empty_ledger_is_not_an_unread_one():
    out = _pvr(_brief(), _bought("CPA"), [])
    assert out["held_today"] == [] and out["ledger_unread_note"] is None


def test_a_build_bucket_name_with_no_ledger_row_is_still_named_when_the_ledger_is_read():
    # a trend_held_other (pacing / flat-day) name is never ledgered
    brief = _brief(trend_hold=_trend(), trend_held_other=[{"ticker": "XYZ"}])
    out = _pvr(brief, _bought("XYZ"), [])
    assert out["bought_while_held"][0]["basis"] == "build"
    assert "pacing / flat-day names (the trend also holds them)" in out["bought_while_held"][0]["text"]
    assert out["ledger_unread_note"] is None


# ── never graded ────────────────────────────────────────────────────────────

def test_a_held_name_never_enters_skip_picks_or_go_picks_and_is_never_graded():
    brief = _brief(trend_hold=_trend(), trend_held_picks=[{"ticker": "CPA"}],
                   composite_skipped=[{"ticker": "ZZZ", "momentum_score": 50,
                                       "composite_score": 40}])
    out = _pvr(brief, _bought("CPA"), [_row()], pct={"CPA": 5.0, "ZZZ": 2.0})
    assert [s["ticker"] for s in out["skip_picks"]] == ["ZZZ"]
    assert out["go_picks"] == []
    text = " ".join(b["text"] for b in out["bought_while_held"])
    assert "Missed" not in text and "Dodged" not in text and "5.00" not in text


# ── trend buckets and the Go sentence ───────────────────────────────────────

def test_trend_buckets_are_counted_in_held_back_other():
    brief = _brief(trend_hold=_trend(),
                   trend_held_picks=[{"ticker": "A"}, {"ticker": "B"}],
                   trend_held_adds=[{"ticker": "C"}],
                   trend_held_other=[{"ticker": "D"}])
    out = _pvr(brief)["held_back_other"]
    assert out == {"trend hold (would-be picks)": 2, "trend hold (would-be adds)": 1,
                   "pacing / flat-day names (the trend also holds them)": 1}


def test_trend_buckets_are_declared_in_held_back_other():
    assert ("trend_held_picks", "trend hold (would-be picks)") in ed._HELD_BACK_OTHER
    assert ("trend_held_adds", "trend hold (would-be adds)") in ed._HELD_BACK_OTHER
    assert ("trend_held_other",
            "pacing / flat-day names (the trend also holds them)") in ed._HELD_BACK_OTHER


def test_unread_trend_merges_into_one_unread_bucket():
    brief = _brief(trend_hold=_trend(state="unknown", label=None, close="Wed Dec 16 close"),
                   trend_held_picks=[{"ticker": "A"}], trend_held_adds=[{"ticker": "C"}],
                   news_skipped=[{"ticker": "N"}])
    out = _pvr(brief)
    assert out["held_back_other"] == {"trend unread (would-be picks/adds)": 2,
                                      "\u274c signal-check skip": 1}
    assert out["trend_baseline"] is None        # an unread trend is not a "hold"


def test_trend_go_sentence_exact_text():
    brief = _brief(trend_hold=_trend(), trend_held_picks=[{"ticker": "A"}],
                   trend_held_adds=[{"ticker": "B"}, {"ticker": "C"}])
    assert _pvr(brief)["trend_baseline"] == (
        "No Go signals in your latest Home build: the S&P 500 trend hold held 1 would-be "
        "pick and 2 adds (S&P 500 Falling, as of the Wed Dec 16 close).")
    brief2 = _brief(trend_hold=_trend(), trend_held_picks=[{"ticker": "A"}, {"ticker": "B"}],
                    trend_held_adds=[])
    assert _pvr(brief2)["trend_baseline"].startswith(
        "No Go signals in your latest Home build: the S&P 500 trend hold held 2 would-be "
        "picks and 0 adds")


def test_trend_go_sentence_drops_the_parenthesis_when_label_or_close_is_missing():
    for kw in ({"label": None}, {"close": None}):
        brief = _brief(trend_hold=_trend(**kw), trend_held_picks=[{"ticker": "A"}])
        assert _pvr(brief)["trend_baseline"] == (
            "No Go signals in your latest Home build: the S&P 500 trend hold held 1 would-be "
            "pick and 0 adds.")


def test_no_trend_sentence_without_a_hold_or_without_held_items():
    assert _pvr(_brief())["trend_baseline"] is None
    assert _pvr(_brief(trend_hold=_trend(state="clear"),
                       trend_held_picks=[{"ticker": "A"}]))["trend_baseline"] is None
    assert _pvr(_brief(trend_hold=_trend(), trend_held_picks=[],
                       trend_held_adds=[]))["trend_baseline"] is None


def test_the_trend_sentence_does_not_replace_a_phase_hold_baseline():
    brief = {"grow_today": {"trend_hold": _trend(), "trend_held_picks": [{"ticker": "A"}],
                            "entry_hold": {"check": "tone_not_today", "phase": "after_close",
                                           "banner": "x", "reason": "x"}}}
    out = _pvr(brief)
    # both are computed; the page shows held_baseline first (it is the older, more specific read)
    assert out["trend_baseline"] is not None


# ── no gate files / constants moved; app wiring ─────────────────────────────

def test_overclaim_strings_are_gone_and_the_new_ones_are_used():
    assert ed.NO_GO_TEXT == "No Go signals in your latest Home build."
    assert ed.HELD_BACK_PREFIX == (
        "Also held back in your latest Home build (not graded here): ")
    assert "No Go signals in the AM read" not in APP
    assert "Also held back this morning" not in APP
    assert "_ED_NO_GO_TEXT" in APP and "_ED_HELD_BACK_PREFIX" in APP


def test_app_reads_the_ledger_only_when_a_buy_was_logged_today_and_passes_it_on():
    page = APP.split("TrendHeldBuys C4: today's held-back names come from TODAY")[1][:2600]
    assert "_ed_has_buy_today(st.session_state.get(\"trades_df\"), _ed_today_et)" in page
    assert "_gate_ledger_or_none(_ed_today_et.isoformat())" in page
    assert "suppressions        = _ed_ledger_rows" in page
    # D4: today's entry-call names ride along, read only when a buy was logged today
    assert "_buy_calls_today_or_none(_ed_today_et.isoformat())" in page
    assert "call_tickers        = _ed_call_tickers" in page


def test_app_renders_bought_while_held_lines_and_the_note():
    assert '_ed_pvr.get("bought_while_held")' in APP
    assert '_ed_pvr.get("ledger_unread_note")' in APP
    assert '_ed_pvr.get("trend_baseline") or _ED_NO_GO_TEXT' in APP


def test_the_ledger_wrapper_raises_so_a_failure_is_never_cached():
    src = APP.split("def _gate_ledger_cached(")[1].split("def _gate_ledger_or_none")[0]
    assert "raise RuntimeError" in src
    wrapper = APP.split("def _gate_ledger_or_none(")[1][:300]
    assert "except Exception:" in wrapper and "return None" in wrapper


def test_log_trade_caption_is_wired_as_a_caption_only():
    block = APP.split("TrendHeldBuys C6 (D9)")[1][:1200]
    assert '_live_action == "BUY"' in block and "_tj_picked_date == _today_et()" in block
    assert "_gate_held_buys.log_trade_caption(" in block and "st.caption(_tj_held_cap)" in block
    # D4: today's entry calls ride along (a call the same day wins)
    assert "call_tickers=_buy_calls_today_or_none(_today_et().isoformat())" in block


def test_the_calls_wrapper_raises_so_a_failure_is_never_cached():
    src = APP.split("def _buy_calls_today_cached(")[1].split("def _buy_calls_today_or_none")[0]
    assert "raise RuntimeError" in src and "db.load_recommendations_or_none(" in src
    wrapper = APP.split("def _buy_calls_today_or_none(")[1][:300]
    assert "except Exception:" in wrapper and "return None" in wrapper

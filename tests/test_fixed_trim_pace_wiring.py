"""FixedPctTrimRepeatsAfterLog C2, Phase 2 (wiring): `daily_briefing` nets the deterioration trim, its
fold floor and the profit-lock trim against every net sale since the name's last high
(`fixed_trim_pace`), a held name blocks an add / pick, the Brief carries the three new keys, the app
memo / capture loops / User Guide and the 09:45 email box read them.

The decision itself (windows, floors, splits, wording) is pinned by tests/test_fixed_trim_pace.py;
this file pins that the Brief, the app source and the email carry it.
"""
from __future__ import annotations

import ast
import inspect
from datetime import date, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pandas as pd

from stock_analyzer import daily_briefing as db
from stock_analyzer import decision_bucket as dbk
from stock_analyzer import exit_signal_capture as esc
from stock_analyzer import fixed_trim_pace as ftp
from stock_analyzer import fixed_trim_session as fts
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import notify
from stock_analyzer import protective_resend as pr
from stock_analyzer.constants import (
    ADD_WINNER_MIN_GAP_PCT,
    COMPOSITE_BUY,
    STOP_PROFIT_LOCK_PNL_PCT,
    STOP_RAISE_MIN_STEP_PCT,
    STOP_TIGHTEN_ATR_MULT,
)
from tests._ast_cache import parse_file_cached, source_segment
from tests.conftest import make_port_df_with_book as make_port_df   # RiskAdvisorElevatedVsRoom: G-16 reads the raw share of the frame

_ET = ZoneInfo("America/New_York")
_MON = date(2026, 12, 21)
_MON_NIGHT = datetime(2026, 12, 21, 21, 37, tzinfo=_ET)
_ROOT = Path(__file__).resolve().parent.parent
_APP = (_ROOT / "app.py").read_text(encoding="utf-8")

_PEAK = "2026-12-15"                    # Tue; the earlier sales below are Thu 12-17
_EARLY = "2026-12-17T16:00:00+00:00"
_TODAY_SALE = "2026-12-21T15:00:00+00:00"


def _trades(*rows):
    return pd.DataFrame([
        {"ticker": t, "action": a, "shares": sh, "price": 100.0, "traded_at": ts}
        for t, a, sh, ts in rows])


def _sells(*rows):
    return _trades(*[(t, "SELL", sh, ts) for t, sh, ts in rows])


def _det(shares, peak=_PEAK):
    d = {"tier": "TRIM", "ticker": "AAA", "shares": shares, "dd_from_peak_pct": -12.0,
         "peak": 120.0, "trend_ma": 50, "below_ma_count": 3, "rel_strength": -2.0,
         "trim_floor": 10.0, "exit_floor": 20.0, "pnl_pct": 5.0, "weight_pct": 5.0,
         "price": 100.0}
    if peak is not None:
        d["peak_session"] = peak
    return d


def _brief(held, trades, *, peak=_PEAK, **kw):
    port = make_port_df([{"ticker": "AAA", "weight": 5.0, "shares": held, "pnl_pct": 5.0},
                         {"ticker": "ZZZ", "weight": 5.0, "shares": 10}])
    with patch("stock_analyzer.daily_briefing.deterioration_signals",
               return_value=[_det(held, peak)]):
        return db.build_daily_briefing(
            port_df=port, alert_list=[], risk_recs=[], news_items=[], macro_events=[],
            held_data={}, scanner_results=None, portfolio_value=100_000.0, today=_MON,
            market_context={"tone": "bull"}, now_et=_MON_NIGHT, trades_df=trades, **kw)


def _cards(res):
    return [i for i in res["act_today"] if i.get("kind") == "deterioration_trim"]


# -- deterioration card ---------------------------------------------------------------------------

def test_a_sale_three_sessions_after_the_peak_holds_the_trim_with_a_line():
    res = _brief(9.0, _sells(("AAA", 3.0, _EARLY)))
    assert _cards(res) == []
    assert res["fixed_trim_done"] == (
        "Deterioration trim: no further trim on AAA: the 3 shares you sold since its Tue Dec 15 "
        "peak cover the 25% trim. Hold the rest. A new high, or an add of 25% or more of the "
        "position, resets this trim.")
    assert res["fixed_trim_held_tickers"] == ["AAA"]
    assert [r["ticker"] for r in res["fixed_trim_tier_rows"]] == ["AAA"]
    assert res["fixed_trim_tier_rows"][0]["dd_from_peak_pct"] == -12.0
    assert res["fixed_trim_rest"] == {}
    item = res["fixed_trim_hold_items"][0]
    assert item["action"] == fts.HELD_ACTION and item["ticker"] == "AAA"


def test_a_part_followed_trim_asks_for_the_rest_since_the_peak():
    # 11 held after selling 1: base 12, 25% = 3, so 2 more.
    res = _brief(11.0, _sells(("AAA", 1.0, _EARLY)))
    cards = _cards(res)
    assert len(cards) == 1 and cards[0]["trim_shares"] == 2
    assert cards[0]["directive"].startswith(
        "Trim 2 more shares of AAA into the weakness: the rest of the 25% deterioration trim "
        "(you already sold 1 share of AAA since its Tue Dec 15 peak).")
    assert res["fixed_trim_rest"] == {"AAA": 2}
    assert res["fixed_trim_held_tickers"] == []
    assert res["fixed_trim_tier_rows"] == []          # a card exists: its own row is the record


def test_an_unread_journal_with_an_earlier_peak_keeps_the_card_and_the_since_rider():
    res = _brief(9.0, None, trades_unread=True)
    cards = _cards(res)
    assert len(cards) == 1
    rider = ("If you already sold AAA since its Tue Dec 15 peak, count those shares toward this "
             "25% trim and sell only the rest (the trade journal couldn't be read to check).")
    assert rider in cards[0]["directive"] and cards[0][fts.RIDER_KEY] == rider
    assert res["fixed_trim_held_tickers"] is not None and res["fixed_trim_rest"] == {}


def test_the_unread_retry_path_keeps_the_since_rider():
    # the first attempt fails: the fallback Ctx is unread and must still carry the window's first
    # session, or its rider is the C1 "today" one and drops the earlier-sales leg
    real = db._act_today
    calls = {"n": 0}

    def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return real(*a, **kw)

    with patch.object(db, "_act_today", flaky):
        res = _brief(9.0, _sells(("AAA", 3.0, _EARLY)))
    assert calls["n"] == 2
    cards = _cards(res)
    assert len(cards) == 1
    assert "If you already sold AAA since its Tue Dec 15 peak" in cards[0]["directive"]


def test_a_split_rider_stays_on_the_card_and_survives_keep_riders():
    tr = _trades(("AAA", "SELL", 3.0, "2026-12-16T16:00:00+00:00"),
                 ("AAA", "SPLIT", 0.0, "2026-12-18T14:00:00+00:00"))
    res = _brief(9.0, tr)
    cards = _cards(res)
    assert len(cards) == 1
    rider = cards[0][fts.RIDER_KEY]
    assert rider.startswith("Sales of AAA before its Fri Dec 18 split aren't counted")
    assert rider in cards[0]["directive"]
    stripped = dict(cards[0], directive="Trim into the weakness.")
    assert rider in fts.keep_riders([stripped])[0]["directive"]


def test_c1_is_byte_identical_without_an_anchor_or_with_one_inside_todays_window():
    tr = _sells(("AAA", 3.0, _TODAY_SALE))
    c1 = _brief(9.0, tr, peak=None)
    inside = _brief(9.0, tr, peak=_MON.isoformat())
    for res in (c1, inside):
        assert _cards(res) == []
        assert res["fixed_trim_done"] == (
            "Deterioration trim: no further trim on AAA today: the 3 shares you sold today cover "
            "today's 25% trim. Hold the rest.")
        assert res["fixed_trim_held_tickers"] == []          # a C1 entry is not a C2 hold
        assert res["fixed_trim_done_tickers"] == ["AAA"]
    # a part sale today: the C1 wording
    part = _brief(11.0, _sells(("AAA", 1.0, _TODAY_SALE)), peak=None)
    assert "the rest of today's 25% deterioration trim" in _cards(part)[0]["directive"]


def test_the_c1_done_tier_row_is_recorded_too():
    res = _brief(9.0, _sells(("AAA", 3.0, _TODAY_SALE)), peak=None)
    assert [r["ticker"] for r in res["fixed_trim_tier_rows"]] == ["AAA"]
    assert res["fixed_trim_held_tickers"] == []


def test_the_new_brief_keys_are_present_when_not_wired():
    res = _brief(9.0, None, peak=None)
    assert res["fixed_trim_held_tickers"] == []
    assert res["fixed_trim_tier_rows"] == []
    assert res["fixed_trim_rest"] == {}


# -- fold floor -----------------------------------------------------------------------------------

def _fold_brief(trades):
    price, gap = 100.0, 2.0
    stop = price * (1 - gap / 100)
    new_stop = stop + price * (STOP_RAISE_MIN_STEP_PCT + 0.5) / 100
    atr = (price - new_stop) / STOP_TIGHTEN_ATR_MULT
    row = {"ticker": "AAA", "weight": 5.0, "price": price, "stop": stop, "gap_to_stop": gap,
           "shares": 20, "pnl_pct": STOP_PROFIT_LOCK_PNL_PCT + 5, "signal": "Sell", "score": 25.0}
    with patch("stock_analyzer.daily_briefing.deterioration_signals", return_value=[_det(40.0)]):
        return db.build_daily_briefing(
            port_df=make_port_df([row]), alert_list=[], risk_recs=[], news_items=[],
            macro_events=[], held_data={"AAA": {"atr": atr}}, scanner_results=None,
            portfolio_value=100_000.0, today=_MON, market_context={"tone": "bull"},
            now_et=_MON_NIGHT, trades_df=trades)


def test_the_fold_floor_is_netted_against_sales_since_the_peak():
    # 40 held, the floor is 10 (25%); 4 sold since the peak: base 44, target 11, 7 more
    res = _fold_brief(_sells(("AAA", 4.0, _EARLY)))
    act = next(i for i in res["act_today"] if i.get("kind") == "sell_signal")
    assert act["min_trim"]["reason_key"] == "deterioration_floor"
    assert act["min_trim"]["trim_shares"] == 7
    assert "trim 7 more shares (the rest of the 25% deterioration trim)" in act["directive"]
    nosale = _fold_brief(_sells())
    act0 = next(i for i in nosale["act_today"] if i.get("kind") == "sell_signal")
    assert act0["min_trim"]["trim_shares"] == 10


def test_a_covered_fold_floor_drops_to_the_next_candidate():
    res = _fold_brief(_sells(("AAA", 10.0, _EARLY)))
    act = next(i for i in res["act_today"] if i.get("kind") == "sell_signal")
    # re-pinned (SellSignalEitherOr): the Sell card is a sized 25% trim of its own now (5 of 20), and
    # the profit-lock trim that stands once the floor is covered is the same 25% of the book count,
    # so nothing is larger and nothing folds in: the card sells the same 5 shares
    assert act["trim_shares"] == 5 and "min_trim" not in act


# -- profit-lock ----------------------------------------------------------------------------------

def _lock_brief(held, hw, trades, **kw):
    price, gap = 100.0, 2.0
    stop = price * (1 - gap / 100)
    new_stop = stop + price * (STOP_RAISE_MIN_STEP_PCT + 0.5) / 100
    atr = (price - new_stop) / STOP_TIGHTEN_ATR_MULT
    port = make_port_df([{"ticker": "AAA", "weight": 5.0, "price": price, "stop": stop,
                          "gap_to_stop": gap, "shares": held,
                          "pnl_pct": STOP_PROFIT_LOCK_PNL_PCT + 5}])
    port["Stop HW Session"] = hw
    with patch("stock_analyzer.daily_briefing.deterioration_signals", return_value=[]):
        return db.build_daily_briefing(
            port_df=port, alert_list=[], risk_recs=[], news_items=[], macro_events=[],
            held_data={"AAA": {"atr": atr}}, scanner_results=None, portfolio_value=100_000.0,
            today=_MON, market_context={"tone": "bull"}, now_et=_MON_NIGHT,
            trades_df=trades, **kw)


def _lock_cards(res):
    return [i for i in res["review_list"]
            if str(i.get("ticker", "")).upper() == "AAA" and i.get("icon") == "📍"]


def test_a_profit_lock_covered_by_an_earlier_sale_keeps_only_the_stop_leg():
    res = _lock_brief(9.0, "2026-12-14", _sells(("AAA", 3.0, "2026-12-16T16:00:00+00:00")))
    cards = _lock_cards(res)
    assert len(cards) == 1 and cards[0]["action"]["type"] == "TIGHTEN_ONLY"
    assert ("The 3 shares of AAA you sold since its Mon Dec 14 high close cover the 25% "
            "profit-lock trim: raise the stop on the rest.") in cards[0]["why"]
    assert res["fixed_trim_held_tickers"] == ["AAA"]
    # the profit-lock is not a deterioration tier: no tier row, but a hold entry
    assert res["fixed_trim_tier_rows"] == []
    assert [h["ticker"] for h in res["fixed_trim_hold_items"]] == ["AAA"]


def test_a_part_followed_profit_lock_asks_for_the_rest_since_the_high_close():
    res = _lock_brief(9.0, "2026-12-14", _sells(("AAA", 1.0, "2026-12-16T16:00:00+00:00")))
    cards = _lock_cards(res)
    assert cards[0]["action"]["type"] == "TRIM_AND_TIGHTEN" and cards[0]["action"]["trim_shares"] == 1
    assert ("Sell 1 more share: the rest of the 25% profit-lock trim (you already sold 1 share "
            "of AAA since its Mon Dec 14 high close).") in cards[0]["why"]
    # Opus round 1, finding 1: the 09:45 box's "k more" is for its deterioration TRIM rows only,
    # so a profit-lock remainder is never published there (it would print the wrong count)
    assert res["fixed_trim_rest"] == {}


def test_an_unread_journal_keeps_the_profit_lock_trim_with_the_since_rider():
    res = _lock_brief(9.0, "2026-12-14", None, trades_unread=True)
    why = _lock_cards(res)[0]["why"]
    assert "If you already sold AAA since its Mon Dec 14 high close, count those shares" in why


def test_the_profit_lock_is_c1_when_the_book_row_has_no_high_close_session():
    res = _lock_brief(9.0, None, _sells(("AAA", 3.0, _TODAY_SALE)))
    why = _lock_cards(res)[0]["why"]
    assert "you sold today cover today's 25% profit-lock trim" in why
    assert res["fixed_trim_held_tickers"] == []


# -- held names block adds and picks --------------------------------------------------------------

def _grow(**kw):
    rows = [{"ticker": "HELDX", "weight": 5.0, "sector": "SecA", "score": COMPOSITE_BUY + 15,
             "signal": "Strong Buy", "gap_to_stop": ADD_WINNER_MIN_GAP_PCT + 2, "price": 100.0}]
    ctx = {"tone": "bull", "sp500_pct": 0.8, "nasdaq_pct": 0.9, "leading_sectors": []}

    class _FixedDT(datetime):
        @classmethod
        def now(cls, tz=None):
            naive = datetime(2026, 10, 15, 7, 0)
            return tz.localize(naive) if tz is not None else naive
    with patch.object(db, "_dt", _FixedDT):
        return db._grow_today(make_port_df(rows), None, [], {}, date(2026, 10, 15), 100_000.0, ctx,
                              composites={}, **kw)


def test_trim_hold_label_and_precedence():
    assert dbk.TRIM_HOLD_LABEL == "Act Today · trim hold"
    assert dbk.add_blocking_cards(None, None, trim_held={"aaa", "BBB"}) == {
        "AAA": dbk.TRIM_HOLD_LABEL, "BBB": dbk.TRIM_HOLD_LABEL}
    card = {"ticker": "AAA", "kind": "stop_breach", "action": "x"}
    out = dbk.add_blocking_cards([card], None, {"BBB"}, held=["CCC"], trim_held=["AAA", "BBB", "CCC", "DDD"])
    assert out["AAA"] != dbk.TRIM_HOLD_LABEL            # a real card wins
    assert out["BBB"] == "sold today"                    # a sale today is more specific
    assert out["CCC"] == dbk.RISK_OFF_HOLD_LABEL         # the risk-off hold is listed first
    assert out["DDD"] == dbk.TRIM_HOLD_LABEL
    assert dbk.add_blocking_cards([card], None) == dbk.add_blocking_cards([card], None, trim_held=None)
    assert dbk.add_blocking_cards(None, None, trim_held=()) == {}


def test_a_trim_held_name_is_add_paused_with_the_trim_hold_label():
    base = _grow()
    assert [a["ticker"] for a in base["add_positions"]] == ["HELDX"]            # the control
    assert [a["ticker"] for a in _grow(trim_held=None)["add_positions"]] == ["HELDX"]
    assert [a["ticker"] for a in _grow(trim_held=frozenset())["add_positions"]] == ["HELDX"]
    held = _grow(trim_held=frozenset({"HELDX"}))
    assert held["add_positions"] == []
    row = next(r for r in held["card_blocked_adds"] if r["ticker"] == "HELDX")
    assert row["where"] == "Act Today" and row["card_label"] == dbk.TRIM_HOLD_LABEL
    assert all(r["where"] != "sold" for r in held["card_blocked_adds"])


def _grow_spy(res_holder):
    real = db._grow_today

    def spy(*a, **kw):
        res_holder.update(kw)
        return real(*a, **kw)
    return spy


def test_the_brief_hands_held_names_to_grow_today_and_keeps_them_out_of_sold_today():
    seen: dict = {}
    with patch.object(db, "_grow_today", _grow_spy(seen)):
        _brief(9.0, _sells(("AAA", 3.0, _EARLY)))
    assert seen["trim_held"] == frozenset({"AAA"})
    assert "AAA" not in (seen["sold_today"] or set())        # held, never "sold today"
    seen2: dict = {}
    with patch.object(db, "_grow_today", _grow_spy(seen2)):
        _brief(9.0, _sells(("AAA", 3.0, _TODAY_SALE)), peak=None)
    assert seen2["trim_held"] is None                         # a C1-window entry is not a C2 hold
    assert "AAA" in seen2["sold_today"]                       # it joins sold_today, as before


# -- Ctx plumbing ---------------------------------------------------------------------------------

def test_ctx_record_rest_and_fork():
    c = fts.Ctx(wired=True)
    c.record_rest("aaa", 2, fts.KIND_DETERIORATION)
    assert c.rest == {"AAA": 2}
    assert c.fork().rest == {}                                # a fork keeps its own, like `done`
    c.record("deterioration", "aaa", 3.0, 25.0, when="since its Tue Dec 15 peak", payload={"price": 1})
    assert c.done[0]["when"] == "since its Tue Dec 15 peak" and c.done[0]["payload"] == {"price": 1}


# -- email ----------------------------------------------------------------------------------------

def _rows(*sigs):
    return [{"ticker": t, "signal_type": s, "pnl_pct": 1.0, "dd_from_peak_pct": 5.0}
            for t, s in sigs]


_ENGINE_DOWN = None     # a total engine failure: the saved rows alone (what the box listed before)


def test_the_box_drops_a_settled_trim_keeps_exit_and_labels_a_rest():
    rows = _rows(("AAA", "TRIM"), ("BBB", "TRIM"), ("CCC", "EXIT"))
    items, _ = pr.exit_box_items(_ENGINE_DOWN, rows, False, trim_settled={"aaa", "CCC"},
                                 trim_rest={"BBB": 2})
    by = {i["ticker"]: i for i in items}
    assert "AAA" not in by                                   # the settled TRIM row left the box
    assert by["CCC"]["signal_type"] == "EXIT"                # an EXIT row is never dropped
    assert by["BBB"]["signal_type"] == "TRIM" and by["BBB"]["trim_rest"] == 2
    base, _ = pr.exit_box_items(_ENGINE_DOWN, rows, False)
    assert [i["ticker"] for i in base] == ["AAA", "BBB", "CCC"]
    assert all("trim_rest" not in i for i in base)           # None leaves the box as before
    for junk in ("x", 3, {"BBB": 0}, {"BBB": True}, {"BBB": "2"}):
        items2, _ = pr.exit_box_items(_ENGINE_DOWN, rows, False, trim_rest=junk)
        assert all("trim_rest" not in i for i in items2)


def test_the_box_with_a_working_engine_drops_a_settled_saved_trim_too():
    payload = {"alerts": [], "all_deterioration_signals": [], "coverage": None}
    rows = _rows(("AAA", "TRIM"), ("BBB", "TRIM"))
    items, _ = pr.exit_box_items(payload, rows, False, trim_settled=["AAA"], trim_rest={"BBB": 1})
    by = {i["ticker"]: i for i in items}
    assert "AAA" not in by and by["BBB"]["trim_rest"] == 1


def _email(exit_alerts, **kw):
    top = {"ticker": "AAA", "composite_score": 75.0, "score": 80.0, "sector": "Tech",
           "thesis": "t"}
    return notify.render_daily_action_email(top, exit_alerts, [], "2026-01-15 08:00:00", **kw)


def test_the_email_renders_the_rest_label_and_the_note_and_is_unchanged_without_them():
    plain = [{"ticker": "BBB", "signal_type": "TRIM", "pnl_pct": 1.0, "dd_from_peak_pct": 5.0}]
    rest = [dict(plain[0], trim_rest=2)]
    _, html = _email(rest, exit_note="Deterioration trim: no further trim on AAA: held.")
    assert "TRIM 2 more" in html
    assert html.count("no further trim on AAA: held.") == 1
    assert _email(plain) == _email([dict(plain[0], trim_rest=None)])   # no label without a count
    assert "more</span>" not in _email(plain)[1]


def _morning(brief_keys):
    ctx = {"ok": True, "errors": [], "trades_read": True, "trades_df": None,
           "port_df": pd.DataFrame({"Ticker": ["AAA"], "Market Value": [1000.0]}),
           "held_data": {"AAA": {}}, "fragility": None, "spy_6mo": None, "spy_1y": None,
           "vix": None, "holdings_df": pd.DataFrame({"Ticker": ["AAA"]})}
    brief = {"grow_today": {"tone": "bull", "new_picks": [], "sp500_pct": 0.5,
                            "sector_blocked_picks": [], "macro_blocked_picks": [],
                            "composite_skipped": [], "composite_unavailable": []},
             **brief_keys}
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch.object(hae.group_cap_surfaces, "read_for_ctx",
                      lambda c, t: {"state": "not_applicable"}), \
         patch("stock_analyzer.data.fetch_market_indices",
               return_value=[{"short": "S&P 500", "change_pct": 0.5},
                             {"short": "NASDAQ", "change_pct": 0.5}]), \
         patch("stock_analyzer.headless_alert_engine.load_bundle", return_value={}), \
         patch("stock_analyzer.data.curate_news_items", return_value=[]), \
         patch("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]), \
         patch("stock_analyzer.headless_alert_engine.build_daily_briefing",
               MagicMock(return_value=brief)):
        return hae.compute_morning_picks(_MON, scanner_results=pd.DataFrame({"Ticker": ["NVDA"]}))


def test_compute_morning_picks_returns_what_the_trims_settled():
    out = _morning({"fixed_trim_tier_rows": [{"ticker": "aaa"}, {"ticker": "BBB"}, "junk"],
                    "fixed_trim_rest": {"CCC": 2},
                    "fixed_trim_done": "Deterioration trim: no further trim on AAA: held."})
    assert out["fixed_trim"] == {"settled": ["AAA", "BBB"], "rest": {"CCC": 2},
                                 "text": "Deterioration trim: no further trim on AAA: held."}


def test_compute_morning_picks_fixed_trim_is_none_when_the_tier_rows_could_not_be_read():
    assert _morning({"fixed_trim_tier_rows": None})["fixed_trim"] is None
    assert _morning({})["fixed_trim"] is None                  # an older Brief without the keys
    out = _morning({"fixed_trim_tier_rows": [], "fixed_trim_rest": None, "fixed_trim_done": ""})
    assert out["fixed_trim"] == {"settled": [], "rest": None, "text": None}


def test_cron_runner_passes_the_settled_set_the_rest_map_and_the_note():
    src = (_ROOT / "cron_runner.py").read_text(encoding="utf-8")
    i = src.index("_protective_resend.exit_box_items(")
    seg = src[i:i + 700]
    assert "trim_settled=" in seg and "trim_rest=" in seg
    assert 'payload.get("fixed_trim")' in src[i - 900:i]
    assert '_unpriced_kw["exit_note"]' in src
    # forwarded only when there is a line, so a run without one renders exactly as before
    j = src.index('_unpriced_kw["exit_note"]')
    assert 'isinstance(_bx_ft.get("text"), str) and _bx_ft.get("text")' in src[j - 200:j]


# -- app.py text pins -----------------------------------------------------------------------------

def test_the_schema_is_78_with_the_c2_reason_first():
    line = next(ln for ln in _APP.splitlines() if "_SYNTH_SCHEMA_VER = " in ln and "bumped:" in ln)
    # 79 -> 80 by A6 C2, 80 -> 81 by RiskAdvisorElevatedVsRoom C3: A6 C2's reason is now the
    # "was 80:" link, SellSignalEitherOr's the "was 79:" link
    assert line.strip().startswith("_SYNTH_SCHEMA_VER = 93  # bumped: D1 C6 (D2), ") and "; was 92: WatchlistHeldSetIgnoresBroker A1: " in line.strip() and "; was 91: B-W1 (DeRiskUnreadYourself and CheckBeforeActingEngineLines), " in line.strip()
    assert "; was 90: DisputeGraceRepeats (S2b day 2), " in line
    assert "; was 80: A6 C2, " in line
    assert "; was 79: SellSignalEitherOr: " in line
    assert "; was 78: FixedPct C2, fixed trims count sales since the last high" in line
    assert "; was 77: A4 C3b-1: " in line
    reason = line.split("; was 80: ")[1].split("; was 79:")[0]   # A6 C2's link
    assert ";" not in reason
    assert ";" not in line.split("; was 79: ")[1].split("; was 78:")[0]   # SellSignalEitherOr's link
    assert ";" not in line.split("; was 78: ")[1].split("; was 77:")[0]   # FixedPct C2's link


def test_the_memo_signature_carries_the_pace_term_beside_the_risk_off_ones():
    i = _APP.index("_synth_sig = (")
    j = _APP.index('_synth_cache = st.session_state.get("_home_synth_cache")', i)
    seg = _APP[i:j]
    assert "fixed_trim_pace.memo_term(" in seg
    assert seg.index("risk_off_pace.pace_memo_term(") < seg.index("fixed_trim_pace.memo_term(")
    k = seg.index("fixed_trim_pace.memo_term(")
    assert "_brief_trades" in seg[k:k + 400] and "_sig_now.date()" in seg[k:k + 400]


def test_the_two_capture_loops_read_the_covered_payloads_and_skip_names_with_a_card():
    assert _APP.count("_exit_signal_capture.covered_trim_payloads(_daily_brief)") == 2
    i = _APP.index("_es_trim_seen: set = set()")
    seg = _APP[i:i + 4200]
    assert 'if _sig_type == "TRIM":' in seg and "_es_trim_seen.add(" in seg
    assert '"signal_type":     "TRIM",' in seg
    assert "scrub_for_saved_copy" in seg[seg.index("covered_trim_payloads"):][:1400]
    j = _APP.index("_jo_trim_seen: set = set()")
    seg2 = _APP[j:j + 2600]
    assert 'signal=JUDGMENT_EXIT_SIGNAL_MAP["TRIM"]' in seg2
    assert "the trim is done or held" in seg2 and 'label="TRIM",' in seg2
    assert "_jo_tk and str(_jo_tk).strip().upper() not in _jo_trim_seen" in seg2


def test_the_user_guide_states_the_since_the_high_count_without_a_literal_threshold():
    assert "each counts the sales you logged since the name's last high, since 2026-12-22: " in _APP
    assert "a buy of {MATERIAL_ADD_RESET_THRESHOLD}% or more of the position re-arms it" in _APP
    assert '.replace("{MATERIAL_ADD_RESET_THRESHOLD}"' in _APP
    assert "each sizes a fresh trim of what you then hold" not in _APP


def test_publish_brief_coord_caches_is_unchanged():
    # a hook test measures a 1300-char window from this def; the C2 keys are read elsewhere
    tree = parse_file_cached(_ROOT / "app.py")
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "_publish_brief_coord_caches")
    seg = source_segment(_APP, fn)
    assert "fixed_trim_pace" not in seg and "fixed_trim_held_tickers" not in seg


def test_the_pace_module_exports_what_the_wiring_calls():
    for name in ("read", "net", "memo_term", "since_phrase"):
        assert callable(getattr(ftp, name))
    assert callable(esc.covered_trim_payloads)

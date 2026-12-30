"""SellSignalEitherOr C1 (TDD step 1, FAILING TESTS ONLY): the builder-level wiring through
`daily_briefing.build_daily_briefing` / `_act_today`, the kind-set membership edits (spec section 2)
and the D2 rename "SELL — Deterioration Exit" with the "Sell all N shares" directive (A4).

Covers T-W1..T-W10, T-A12 (the C2 buy rule), T-T6, T-T7a. The pure module tests are in
test_sell_signal_trim.py. Spec: scratchpad sell_signal_build_spec.md (LEAD CORRECTIONS and OWNER
DECISIONS blocks win) and sell_signal_adversarial_d1d2.md.

`sell_signal_trim` / `SELL_SIGNAL_TRIM_PCT` are imported inside the tests (a missing module is a
test failure, not a collection error); every percent is read from `constants`.
"""
from __future__ import annotations

import inspect
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

import stock_analyzer.daily_briefing as db
from stock_analyzer import act_sell_cover as asc
from stock_analyzer import act_trim_fold as fold_mod
from stock_analyzer import broker_qty_check as bqc
from stock_analyzer import conditional_exit as ce
from stock_analyzer import constants as C
from stock_analyzer import decision_bucket as dbk
from stock_analyzer import fixed_trim_session as fts
from stock_analyzer import held_trim_owner as hto
from stock_analyzer import position_lifecycle as pl
from stock_analyzer import report_window as rw
from stock_analyzer import risk_off_pool
from stock_analyzer import risk_off_session as ros
from stock_analyzer import sell_trigger_prefill as stp
from stock_analyzer import trim_sizing as ts
from stock_analyzer.portfolio import WITHHELD_SIGNAL
from stock_analyzer.text_fmt import share_word
from tests.conftest import find_item, make_port_df

ET = ZoneInfo("America/New_York")
TUE = date(2026, 12, 15)
NOW = datetime(2026, 12, 15, 10, 0, tzinfo=ET)


def _et(y, m, d, hh=10, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


def _sst():
    from stock_analyzer import sell_signal_trim
    return sell_signal_trim


def _pct() -> float:
    return C.SELL_SIGNAL_TRIM_PCT


def _n(shares, pct) -> int:
    return ts.fraction_trim_shares(shares, pct)


def _fmt(d) -> str:
    return ros._fmt_date(d)


def _iso(days, today=TUE):
    return (today + timedelta(days=days)).isoformat()


def _bundle(iso=None, when="", state="date", peak=None):
    b = {"earnings": iso}
    if state == "date":
        res = {"state": "date", "date": iso, "disagree": None}
        if when:
            res["when"] = when
    elif state == "failed":
        res = {"state": "failed", "reason": "read_failed", "date": None}
    else:
        res = {"state": state, "date": None}
    b["earnings_resolved"] = res
    if peak is not None:
        b["peak_since"] = peak
    return b


_NODATE = dict(iso=None, state="no_date")


def _tr(*rows):
    return pd.DataFrame([{"ticker": "AAA", "action": a, "shares": sh, "price": 100.0,
                          "traded_at": ts_} for a, sh, ts_ in rows])


_SALE_TODAY = "2026-12-15T15:00:00+00:00"
_SALE_MON = "2026-12-14T16:00:00+00:00"
_SALE_DEC9 = "2026-12-09T16:00:00+00:00"
_SALE_DEC10 = "2026-12-10T16:00:00+00:00"
_ANCHOR = "2026-12-08"


def _book(extra=(), **aaa):
    r = {"ticker": "AAA", "signal": "Sell", "score": 40.0, "shares": 100, "weight": 9.0,
         "pnl_pct": -6.0, "gap_to_stop": 8.0, "price": 100.0}
    r.update(aaa)
    return make_port_df([r, *extra])


def _build(port, held=None, trades=None, now=NOW, today=TUE, det=(), pv=100_000.0, **kw):
    held = {"AAA": _bundle(**_NODATE)} if held is None else held
    with patch("stock_analyzer.daily_briefing.deterioration_signals",
               return_value=[dict(d) for d in det]):
        return db.build_daily_briefing(
            port_df=port, alert_list=[], risk_recs=[], news_items=[], macro_events=[],
            held_data=held, scanner_results=None, portfolio_value=pv, today=today,
            market_context={"tone": "bull"}, now_et=now, trades_df=trades, **kw)


def _det(tier, shares=100, peak_session=None):
    d = {"tier": tier, "ticker": "AAA", "shares": shares, "dd_from_peak_pct": 22.0,
         "peak": 130.0, "trend_ma": 50, "below_ma_count": 3, "rel_strength": -4.0,
         "trim_floor": 10.0, "exit_floor": 20.0, "pnl_pct": -5.0, "weight_pct": 14.0,
         "price": 100.0, "dollar_risk": 10000.0, "peak_basis": "entry"}
    if peak_session:
        d["peak_session"] = peak_session
    return d


def _aaa(res, t="AAA"):
    return [i for i in res["act_today"] if str(i.get("ticker")).upper() == t
            and i.get("kind") not in ("risk", "premortem_triggered")]


_WHY = "Composite score {s}/100 in the Sell zone. P&L -6.0%, weight 9.0%."
_OLD_STRINGS = ("REVIEW — Signal", "Reduce or exit", "exit fully", "exit most/all",
                "Reduce aggressively")


def _no_old_strings(items):
    blob = " | ".join(f"{i.get('action')} {i.get('directive')} {i.get('trigger')}" for i in items)
    for s in _OLD_STRINGS:
        assert s not in blob, s


# ── the new cards through the builder ────────────────────────────────────────────────────

def test_a_sell_with_no_report_in_window_is_one_sized_trim_card():
    res = _build(_book())
    (card,) = _aaa(res)
    assert card["kind"] == "sell_signal" and card["action"] == "TRIM — Sell signal"
    assert card["directive"] == (
        f"Trim {_n(100, _pct())} of 100 shares of AAA: its composite score is in the Sell zone.")
    assert card["trim_shares"] == _n(100, _pct()) and card["trim_pct"] == _pct()
    assert card["why"] == _WHY.format(s=40)
    assert card["trigger"] == ("Sell before close. The rest stays under its held stop: a close "
                               "below it is a full exit at the next open.")
    _no_old_strings(res["act_today"])


def test_the_trim_trigger_reads_the_builds_clock_not_the_wall_clock():
    sat, now = date(2026, 12, 26), _et(2026, 12, 26, 10, 30)
    res = _build(_book(), now=now, today=sat)
    (card,) = _aaa(res)
    assert card["trigger"].startswith("Sell at Monday's open.")


def test_a_strong_sell_in_the_window_is_one_exit_card():
    res = _build(_book(signal="Strong Sell", score=25.0),
                 held={"AAA": _bundle(_iso(3))})
    (card,) = _aaa(res)
    assert card["kind"] == "sell_signal_exit"
    assert card["action"] == "SELL — Sell signal before earnings"
    assert card["directive"] == (
        "Sell all 100 shares of AAA before close: its composite score is in the Strong Sell zone "
        f"and it reports in 3d ({_fmt(TUE + timedelta(days=3))}).")
    assert card["trigger"] == (
        "A Strong Sell is not held through its report. If any of it is still held after the "
        f"report and it still reads Sell, the rule is the {_pct():.0f}% trim.")
    assert card["shares"] == 100
    _no_old_strings(res["act_today"])


def test_the_act_builders_take_the_view_as_a_kwarg():
    for fn in (db._act_today, db._breach_alternate_pass):
        assert "sell_signal_view" in inspect.signature(fn).parameters


# ── D2 / A4: the deterioration EXIT card ─────────────────────────────────────────────────

MON = date(2026, 12, 7)
MON_10 = _et(2026, 12, 7, 10, 30)
SAT_NOW = _et(2026, 12, 26, 10, 30)


def _act(df, now, det=(), today=MON, held=None):
    view = _sst().read_view(held if held is not None else {}, today, now)
    return db._act_today(df, [], [], [], [], today, deterioration=list(det), now_et=now,
                         sell_signal_view=view)


def _port(last_close=105.0, *, signal="Hold", score=50.0, gap=-2.0, shares=2, stop=100.0):
    df = make_port_df([{"ticker": "AAA", "gap_to_stop": gap, "shares": shares, "stop": stop,
                        "signal": signal, "score": score, "price": 100.0}])
    df["Stop Last Close"] = last_close
    df["Stop Last Session"] = "2026-12-04"
    return df


def test_the_deterioration_exit_is_renamed_and_says_sell_all_n_shares():
    df = make_port_df([{"ticker": "AAA", "shares": 100, "gap_to_stop": 8.0}])
    (card,) = _aaa({"act_today": db._act_today(df, [], [], [], [], MON, deterioration=[_det("EXIT")],
                                               now_et=MON_10)})
    assert card["kind"] == "deterioration_exit"
    assert card["action"] == "SELL — Deterioration Exit"            # D2
    assert card["directive"] == ("Sell all 100 shares of AAA. Down 22.0% from its $130.00 peak "
                                 "and below the 50-day trend.")      # A4
    assert card["trigger"] == "Sell before close."
    assert ce.mover_badge(card) == "sell"                           # the movers badge turns act -> sell
    assert ce.mover_badge({"action": "SELL — Sell signal before earnings"}) == "sell"
    _no_old_strings([card])


def test_the_exit_card_with_no_readable_count_says_sell_all_of():
    df = make_port_df([{"ticker": "AAA", "shares": 100, "gap_to_stop": 8.0}])
    (card,) = _aaa({"act_today": db._act_today(
        df, [], [], [], [], MON, deterioration=[_det("EXIT", shares=0)], now_et=MON_10)})
    assert card["directive"] == ("Sell all of AAA. Down 22.0% from its $130.00 peak and below "
                                 "the 50-day trend.")


def test_the_exit_trigger_names_the_next_open_after_hours():
    df = make_port_df([{"ticker": "AAA", "shares": 100, "gap_to_stop": 8.0}])
    now = _et(2026, 12, 7, 17, 30)
    (card,) = _aaa({"act_today": db._act_today(df, [], [], [], [], MON, deterioration=[_det("EXIT")],
                                               now_et=now)})
    assert card["trigger"] == "Sell at tomorrow's open."


# ── T-W3: owner order ────────────────────────────────────────────────────────────────────

def _kinds(items, t="AAA"):
    return [i["kind"] for i in items if str(i.get("ticker")).upper() == t
            and i.get("kind") not in ("risk", "premortem_triggered")]


def test_t_w3_a_deterioration_exit_beats_a_sell_and_carries_it_as_a_rider():
    df = _port(105.0, signal="Sell", score=28.0, gap=5.0)
    held = {"AAA": _bundle(**_NODATE)}
    items = _act(df, MON_10, [_det("EXIT")], held=held)
    assert _kinds(items) == ["deterioration_exit"]
    card = next(i for i in items if i["kind"] == "deterioration_exit")
    assert card["sell_also"] == {"signal": "Sell", "score": 28.0}
    assert card["directive"].startswith("Sell all ")


def test_t_w3_a_strong_sell_in_the_window_is_still_beaten_by_the_deterioration_exit():
    df = _port(105.0, signal="Strong Sell", score=25.0, gap=5.0, shares=100)
    held = {"AAA": _bundle(_iso(3, MON))}
    assert _kinds(_act(df, MON_10, [_det("EXIT")], held=held)) == ["deterioration_exit"]


@pytest.mark.parametrize("score,signal", [(25.0, "Strong Sell"), (40.0, "Sell")])
def test_t_w3_a_definite_stop_breach_beats_both(score, signal):
    df = _port(95.0, signal=signal, score=score, shares=100)        # last close below the stop
    held = {"AAA": _bundle(_iso(3, MON))}
    assert _kinds(_act(df, MON_10, [_det("EXIT")], held=held)) == ["stop_breach"]


def test_t_w3_a_conditional_stop_loses_and_its_sentence_rides_on_the_sell_trim():
    df = _port(105.0, signal="Sell", score=40.0, shares=100)         # below the stop only intraday
    held = {"AAA": _bundle(**_NODATE)}
    items = _act(df, MON_10, held=held)
    assert _kinds(items) == ["sell_signal"]
    card = next(i for i in items if i["kind"] == "sell_signal")
    assert not any(i.get("kind") == "stop_breach" for i in items)
    assert card["trigger"] == f"Sell before close. {card['stop_watch']['text']}"
    assert "The rest stays under its held stop" not in card["trigger"]


def test_t_w3_a_conditional_stop_loses_to_a_strong_sell_exit_too():
    df = _port(105.0, signal="Strong Sell", score=25.0, shares=100)
    held = {"AAA": _bundle(_iso(3, MON))}
    items = _act(df, MON_10, held=held)
    assert _kinds(items) == ["sell_signal_exit"]
    card = next(i for i in items if i["kind"] == "sell_signal_exit")
    assert card["trigger"].endswith(card["stop_watch"]["text"])
    assert card["trigger"].startswith("A Strong Sell is not held through its report.")


# ── kind-set membership (spec section 2) ─────────────────────────────────────────────────

def test_the_exit_kind_is_in_every_kind_set_and_the_trim_stays_a_trim():
    ex = "sell_signal_exit"
    assert dbk.EXIT_KINDS == frozenset({"stop_breach", "deterioration_exit", ex})
    assert "sell_signal" in dbk.TRIM_KINDS and "sell_signal" not in dbk.EXIT_KINDS
    assert ex in dbk._ACT_KINDS and ex in dbk._REDUCE_ACT_KINDS and "sell_signal" in dbk._ACT_KINDS
    assert asc._FULL_EXIT_KINDS == frozenset(dbk.EXIT_KINDS)
    assert ex in risk_off_pool._FULL_EXIT_KINDS and "sell_signal" not in risk_off_pool._FULL_EXIT_KINDS
    assert ex in bqc.FULL_EXIT_KINDS
    assert bqc.PARTIAL_KINDS == frozenset({"deterioration_trim", "risk_off_derisk", "sell_signal"})
    assert "sell_signal" in hto._EXTRA_SELL_KINDS
    assert ex in ce._OWNER_KINDS and ex in ce._LOGGABLE_KINDS
    assert "sell_signal" in fold_mod.PARTIAL_REDUCE_KINDS
    assert ex in db._MECHANICAL_KINDS and "sell_signal" in db._MECHANICAL_KINDS
    # the two exits tie at the top rank and never share a name
    assert db._KIND_RANK[ex] == db._KIND_RANK["deterioration_exit"] == 1
    # the all-reduce-kinds identity the brief_attrib_dedup test pins
    assert (asc._FULL_EXIT_KINDS | bqc.PARTIAL_KINDS) == dbk.EXIT_KINDS | {"deterioration_trim",
                                                                           "sell_signal"} | {"risk_off_derisk"}


def test_the_card_labels():
    ex = {"kind": "sell_signal_exit", "ticker": "AAA", "action": "SELL — Sell signal before earnings"}
    tr = {"kind": "sell_signal", "ticker": "AAA", "action": "TRIM — Sell signal"}
    assert dbk._card_label(ex, "act") == "Act Today · Sell before earnings"
    assert dbk._card_label(tr, "act") == "Act Today · TRIM"


def test_full_exit_names_include_the_exit_but_not_the_trim():
    items = [{"kind": "sell_signal_exit", "ticker": "AAA"}, {"kind": "sell_signal", "ticker": "BBB"}]
    assert risk_off_pool.full_exit_names(items, []) == frozenset({"AAA"})


# ── T-W2: the cover ──────────────────────────────────────────────────────────────────────

def test_t_w2_a_sized_sell_covers_the_max_of_its_own_count_and_the_folded_one():
    def cover(item):
        return asc.item_covers(item)
    base = {"kind": "sell_signal", "ticker": "AAA"}
    assert cover({**base, "trim_shares": 25}) == {"AAA": {"exit": False, "shares": 25}}
    assert cover({**base, "trim_shares": 25, "min_trim": {"trim_shares": 42}}) == \
        {"AAA": {"exit": False, "shares": 42}}
    assert cover({**base, "trim_shares": 25, "min_trim": {"trim_shares": 10}}) == \
        {"AAA": {"exit": False, "shares": 25}}
    assert cover({**base, "min_trim": {"trim_shares": 42}}) == {"AAA": {"exit": False, "shares": 42}}
    # neither readable: the existing unknown-size return
    assert cover({**base, "trim_shares": 0}) == {"AAA": {"exit": False, "shares": None}}
    assert cover({**base, "trim_shares": "x", "min_trim": {"trim_shares": "y"}}) == \
        {"AAA": {"exit": False, "shares": None}}


def test_t_w2_the_exit_kind_is_a_full_exit_cover():
    assert asc.item_covers({"kind": "sell_signal_exit", "ticker": "AAA", "shares": 100}) == \
        {"AAA": {"exit": True, "shares": None}}


def test_t_w2_broker_line_and_size_for_the_new_kinds():
    entry = {"case": bqc.CASE_RH_MORE, "rh": 120, "book": 100, "captured_at": None}
    line = bqc.card_line(entry, "AAA", "sell_signal_exit", has_size=True)
    assert line is not None and "The exit is the whole position: sell every share you hold." in line
    assert bqc.item_has_size({"kind": "sell_signal_exit", "ticker": "AAA"}) is True
    assert bqc.item_has_size({"kind": "sell_signal", "ticker": "AAA", "trim_shares": 25}) is True
    assert bqc.item_has_size({"kind": "sell_signal", "ticker": "AAA", "trim_shares": 0}) is False
    assert bqc.item_has_size({"kind": "sell_signal", "ticker": "AAA",
                              "min_trim": {"trim_shares": 7}}) is True


def test_t_w2_held_trim_owner_names_both_kinds_as_a_sale():
    assert hto.brief_sell_names_ticker({"kind": "sell_signal_exit", "ticker": "AAA"}, "AAA")
    assert hto.brief_sell_names_ticker({"kind": "sell_signal", "ticker": "AAA", "trim_shares": 25}, "AAA")


def test_the_log_button_offers_the_exit_its_full_count_and_the_prefill_maps_the_kind():
    item = {"kind": "sell_signal_exit", "ticker": "AAA", "shares": 100}
    assert ce.sell_log_offer(item) == {"shares": 100.0, "caption": None}
    assert "sell_signal_exit" in stp._TEXT_BY_KIND
    # SPEC-CHECK: the spec gives the label by example ("Sell signal before earnings"); only the
    # mapping and the "{label}: {directive}" shape are pinned
    label = stp._TEXT_BY_KIND["sell_signal_exit"]
    assert stp.staged_context("sell_signal_exit", "Sell all 100 shares.") == f"{label}: Sell all 100 shares."
    assert label.lower() in stp._PREFILL_TEXTS_LOWER


# ── T-W1: a Review trim folds into the Sell card (max) ───────────────────────────────────

_ACT = lambda n=None: {"ticker": "AAA", "kind": "sell_signal", "priority": "high",   # noqa: E731
                       "directive": f"Trim {n} of 100 shares of AAA: its composite score is in the Sell zone.",
                       "directive_folded": "Trim AAA: its composite score is in the Sell zone.",
                       "why": "W.", "reason": "D. W.", **({"trim_shares": n} if n else {})}


def _weak(shares):
    return {"priority": "medium", "icon": "🔍", "ticker": "AAA", "headline": "large weak",
            "action": {"type": "TRIM_TO_TARGET", "trim_shares": shares, "trim_dollars": shares * 100.0,
                       "from_weight": 14.0, "target_weight": C.WEAK_LARGE_TRIM_TO_PCT,
                       "reason_key": "weak_large"},
            "why": "weak why", "trigger": "t", "weight": 14.0, "_u6_kind": "weak_large",
            "_u6_score": 40.0, fold_mod.FOLD_KEY: "AAA"}


def test_t_w1_a_larger_review_trim_folds_into_the_sell_card_and_a_smaller_one_adds_nothing():
    n = _n(100, _pct())
    _, big = fold_mod.fold([_weak(n + 17)], [_ACT(n)])
    assert big["AAA"]["trim_shares"] == n + 17
    _, small = fold_mod.fold([_weak(n - 15)], [_ACT(n)])
    assert small == {}                                   # the Sell trim already sells more


def test_t_w1_the_fold_writes_the_size_free_directive_on_a_sell_card():
    n = _n(100, _pct())
    act = _ACT(n)
    _, payloads = fold_mod.fold([_weak(n + 17)], [act])
    assert fold_mod.apply_payload(act, payloads["AAA"])
    assert act["directive"].startswith("Trim AAA: its composite score is in the Sell zone.")
    assert f"Trim {n} of 100" not in act["directive"]
    assert act["trim_shares"] == n                       # the own count is untouched
    assert act["min_trim"]["trim_shares"] == n + 17


def test_t_w1_a_maybe_earnings_candidate_still_aborts_the_fold_while_a_smaller_trim_adds_nothing():
    n = _n(100, _pct())
    weak = _weak(n + 17)
    maybe = {**weak, "_u6_kind": "earnings",
             "action": {**weak["action"], "reason_key": "earnings", "report_state": rw.MAYBE}}
    _, payloads = fold_mod.fold([maybe], [_ACT(n)])
    assert payloads == {}
    _, none_needed = fold_mod.fold([_weak(n - 15)], [_ACT(n)])
    assert none_needed == {}


def test_t_w1_through_the_builder_the_weak_large_trim_grows_the_sell_card():
    rows = [{"ticker": f"F{i}", "weight": 2.0} for i in range(14)]
    port = _book(extra=rows, weight=14.0)
    pv = 100 * 100.0 / 0.14
    res = _build(port, pv=pv)
    (card,) = _aaa(res)
    big = ts.shares_to_trim(100, 14.0, C.WEAK_LARGE_TRIM_TO_PCT)
    assert big > _n(100, _pct())                          # premise: the Review trim is the larger
    assert card["kind"] == "sell_signal" and card["trim_shares"] == _n(100, _pct())
    assert card["min_trim"]["trim_shares"] == big
    assert card["directive"].startswith("Trim AAA: its composite score is in the Sell zone.")
    assert asc.item_covers(card) == {"AAA": {"exit": False, "shares": big}}


# ── T-W4: a done Sell trim hands the name back to the deterioration TRIM ────────────────

def _done_sell_book():
    # 100 held at the Dec 8 buy; 25 sold Dec 10 (held 75). The Sell trim is covered since the buy;
    # the deterioration peak is Dec 14, after the sale, so its 25% is a fresh trim.
    return _book(shares=75), {"AAA": _bundle(peak=_ANCHOR, **_NODATE)}, _tr(("SELL", 25, _SALE_DEC10))


def test_t_w4_sell_done_builds_the_deterioration_trim_and_the_done_line():
    port, held, trades = _done_sell_book()
    res = _build(port, held=held, trades=trades, det=[_det("TRIM", shares=75, peak_session="2026-12-14")])
    assert _kinds(res["act_today"]) == ["deterioration_trim"]
    (card,) = _aaa(res)
    assert card["trim_shares"] == _n(75, C.DETERIORATION_TRIM_SUGGESTED_PCT)
    assert res["sell_signal_done"] == [
        f"Sell-signal trim: no further trim on AAA: the 25 shares you sold since your "
        f"{_fmt(date(2026, 12, 8))} buy (last on {_fmt(date(2026, 12, 10))}) cover the "
        f"{_pct():.0f}% trim. The other sale of AAA on today's Brief stands. "      # B2: one voice
        f"A buy of {C.MATERIAL_ADD_RESET_THRESHOLD:.0f}% or more of the position resets this trim."]


def test_t_w4_the_f4_done_line_names_the_covering_sale_date():
    # SPEC-CHECK: the adversarial note asks the done line to name the covering sale's date
    # ("you sold N on Mon Aug 10, since your Jun 2 buy"). The shared `_sentence` names only the
    # window start, so this needs the pace result to carry the sale date. Pinned as the intent.
    port, held, trades = _done_sell_book()
    res = _build(port, held=held, trades=trades)
    assert _fmt(date(2026, 12, 10)) in " ".join(res["sell_signal_done"])


def test_t_w4_a_done_sell_trim_stays_out_of_the_deterioration_line_the_email_and_the_tier_rows():
    port, held, trades = _done_sell_book()
    res = _build(port, held=held, trades=trades)
    assert _kinds(res["act_today"]) == []
    assert res["fixed_trim_done"] is None                 # deterioration-only (the email reads it)
    assert res["fixed_trim_tier_rows"] == [] and res["fixed_trim_rest"] == {}   # Q9: no sell row
    assert res["fixed_trim_held_tickers"] == ["AAA"]      # an earlier session's sale holds the name
    (hold,) = res["fixed_trim_hold_items"]
    assert hold["ticker"] == "AAA" and hold["directive"].startswith("Sell-signal trim: ")


def test_t_w8_a_sell_entry_never_becomes_a_tier_row():
    c = fts.Ctx()
    c.record(fts.KIND_SELL_SIGNAL, "AAA", 25, _pct(), payload={"price": 100.0})
    c.record(fts.KIND_DETERIORATION, "BBB", 5, 25.0, payload={"price": 50.0})
    assert [r["ticker"] for r in fts.tier_rows(c.done)] == ["BBB"]
    c2 = fts.Ctx()
    c2.record_rest("AAA", 3, fts.KIND_SELL_SIGNAL)
    assert c2.rest == {}                                  # the sell trim stays out of fixed_trim_rest
    assert fts.hold_items(c.done)[0]["directive"].startswith("Sell-signal trim: ")


# ── T-A12 / T-T6: the C2 buy rule, and journal dates ─────────────────────────────────────

def _grow_spy(seen):
    real = db._grow_today

    def spy(*a, **kw):
        seen.update(kw)
        return real(*a, **kw)
    return spy


def test_t_a12_a_sale_today_is_sold_today_and_an_earlier_session_sale_is_trim_held():
    port, held, _ = _done_sell_book()
    seen_today: dict = {}
    with patch.object(db, "_grow_today", _grow_spy(seen_today)):
        _build(port, held={"AAA": _bundle(peak=_ANCHOR, **_NODATE)}, trades=_tr(("SELL", 25, _SALE_TODAY)))
    assert "AAA" in (seen_today["sold_today"] or set()) and seen_today["trim_held"] is None
    seen_prior: dict = {}
    with patch.object(db, "_grow_today", _grow_spy(seen_prior)):
        _build(port, held=held, trades=_tr(("SELL", 25, _SALE_DEC10)))
    assert seen_prior["trim_held"] == frozenset({"AAA"})
    assert "AAA" not in (seen_prior["sold_today"] or set())


def test_t_t6_a_sale_logged_a_day_late_is_a_prior_session_and_a_late_buy_moves_the_anchor():
    port = _book(shares=75)
    # (i) executed Mon Dec 14, logged Tue: dated Monday, so Tuesday sees a prior session
    seen: dict = {}
    with patch.object(db, "_grow_today", _grow_spy(seen)):
        _build(port, held={"AAA": _bundle(peak=_ANCHOR, **_NODATE)}, trades=_tr(("SELL", 25, _SALE_MON)))
    assert seen["trim_held"] == frozenset({"AAA"})
    # (ii) the same Tuesday sale seen on Wednesday is a prior session too (never "sold today")
    wed, wed_now = date(2026, 12, 16), _et(2026, 12, 16, 10, 0)
    seen2: dict = {}
    with patch.object(db, "_grow_today", _grow_spy(seen2)):
        _build(port, held={"AAA": _bundle(peak=_ANCHOR, **_NODATE)}, trades=_tr(("SELL", 25, _SALE_TODAY)),
               now=wed_now, today=wed)
    assert seen2["trim_held"] == frozenset({"AAA"}) and "AAA" not in (seen2["sold_today"] or set())
    # (iii) a buy dated Dec 10 but logged late (after the Dec 9 sale): the anchor is the BUY date,
    # so the Dec 9 sale no longer counts and the trim is back
    trades = _tr(("SELL", 25, _SALE_DEC9))
    covered = _build(port, held={"AAA": _bundle(peak="2026-12-08", **_NODATE)}, trades=trades)
    rearmed = _build(port, held={"AAA": _bundle(peak="2026-12-10", **_NODATE)}, trades=trades)
    assert _aaa(covered) == [] and [c["kind"] for c in _aaa(rearmed)] == ["sell_signal"]


def test_t_t7a_no_build_clock_places_a_day_zero_report_by_the_wall_clock_like_the_app():
    # a BMO report today at 10:00 ET is already out (OUT): the Strong Sell is the 25% trim
    held = {"AAA": _bundle(_iso(0), when="bmo")}
    port = _book(signal="Strong Sell", score=25.0)
    explicit = _build(port, held=held, now=NOW)
    with patch("stock_analyzer.market_time.now_et", return_value=NOW):
        implicit = _build(port, held=held, now=None)
    for res in (explicit, implicit):
        (card,) = _aaa(res)
        assert card["kind"] == "sell_signal" and card["trim_shares"] == _n(100, _pct())
    assert _aaa(implicit)[0]["directive"] == _aaa(explicit)[0]["directive"]


# ── subshare / unreadable count lines, and the brief keys ────────────────────────────────

def test_a_subshare_sell_builds_no_card_names_the_hold_and_keeps_the_sell_owner():
    res = _build(_book(shares=3), det=[_det("TRIM", shares=3)])
    assert _aaa(res) == []                                # no Sell card, and no deterioration TRIM
    assert res["sell_signal_subshare"] == [
        f"No Sell-signal trim on AAA: {_pct():.0f}% of its 3 shares is under one whole share, so it holds."]


def test_an_unreadable_share_count_is_a_visible_no_decision_line():
    res = _build(_book(shares=float("nan"), market_value=1000.0))
    assert _aaa(res) == []
    assert res["sell_signal_subshare"] == [
        "No decision on AAA's Sell signal: its share count couldn't be read, so no trim is sized "
        "(fix it in 📒 Trade Journal or 💰 Account → Broker Sync)."]


def test_the_brief_carries_the_new_keys_and_the_view_states():
    res = _build(_book(signal="Strong Sell", score=25.0), held={"AAA": _bundle(_iso(0))})
    assert res["sell_signal_done"] == [] and isinstance(res["sell_signal_subshare"], list)
    states = res["sell_signal_view_states"]
    assert isinstance(states, dict)
    assert states["AAA"] == rw.MAYBE     # SPEC-CHECK: "{T: state}" read as the report_window state


def test_t_w9_a_withheld_composite_builds_no_sell_card():
    port = _book(signal=WITHHELD_SIGNAL, score=float("nan"))
    res = _build(port, held={"AAA": _bundle(_iso(3))})
    assert [k for k in _kinds(res["act_today"]) if k.startswith("sell_signal")] == []
    assert res["sell_signal_done"] == [] and "sell_signal_subshare" in res


# ── T-W5: risk-off ───────────────────────────────────────────────────────────────────────

def test_t_w5_a_sell_trim_name_is_settled_like_a_deterioration_trim():
    card = {"ticker": "AAA", "trim_shares": 10, "why": "ro why", "action": "TRIM — Risk-Off"}
    sell = {"kind": "sell_signal", "ticker": "AAA", "trim_shares": 25}
    det = {"kind": "deterioration_trim", "ticker": "AAA", "trim_shares": 25}
    out_sell, _ = risk_off_pool.settle_brief([card], [sell], [])
    out_det, _ = risk_off_pool.settle_brief([card], [det], [])
    assert out_sell[0]["why"] == out_det[0]["why"]


# ── T-W6: lifecycle ──────────────────────────────────────────────────────────────────────

def test_t_w6_a_sell_name_is_trim_never_winning_and_an_exit_beats_it():
    kw = dict(age_days=100, pnl_pct=C.POSITION_WINNING_PNL_PCT + 10, gap_to_stop_pct=15.0)
    assert pl.classify_position_state(**kw) == "winning"
    assert pl.classify_position_state(**kw, has_trim_signal=True) == "trim"
    assert pl.classify_position_state(**kw, has_exit_signal=True, has_trim_signal=True) == "exit"
    badge = pl.lifecycle_badge("trim")
    # SPEC-CHECK: the spec says "a tuple ('✂️', 'Trim')"; at HEAD `_BADGES` entries are dicts
    assert badge["emoji"] == "✂️" and badge["label"] == "Trim"


def test_t_w6_the_review_builder_passes_the_sell_signal_to_the_lifecycle():
    assert "has_trim_signal=" in inspect.getsource(db._review_list)


# ── T-W7: the MAYBE earnings Review card is suppressed beside a conditional Act item ─────

def _maybe_conditional_cards(res):
    return [i for i in res["review_list"] if str(i.get("ticker")).upper() == "AAA"
            and isinstance(i.get("action"), dict) and i["action"].get("report_conditional")]


@pytest.mark.parametrize("score,signal", [(25.0, "Strong Sell"), (40.0, "Sell")])
def test_t_w7_the_maybe_earnings_review_card_is_suppressed_when_the_act_item_carries_the_clause(
        score, signal):
    rows = [{"ticker": f"F{i}", "weight": 2.0} for i in range(14)]
    held = {"AAA": _bundle(_iso(0))}                      # report today, timing unknown, 10:00: MAYBE
    pv = 100 * 100.0 / 0.14
    control = _build(_book(extra=rows, weight=14.0, signal="Hold", score=60.0), held=held, pv=pv)
    assert _maybe_conditional_cards(control), "premise: a Hold name gets the conditional earnings trim"
    res = _build(_book(extra=rows, weight=14.0, signal=signal, score=score), held=held, pv=pv)
    s = _sst()
    (card,) = _aaa(res)
    assert (s.REPORT_EXIT_KEY in card) or (s.REPORT_TRIM_KEY in card)
    assert _maybe_conditional_cards(res) == []


# ── T-W10: a conditional-only card is not a definite sale ────────────────────────────────

def test_t_w10_a_conditional_only_card_is_not_a_cover_a_sale_or_a_sized_card():
    # Strong Sell, report today (MAYBE), the 25% already sold today: only the conditional exit is left
    port = _book(signal="Strong Sell", score=25.0, shares=75)
    res = _build(port, held={"AAA": _bundle(_iso(0))}, trades=_tr(("SELL", 25, _SALE_TODAY)))
    (card,) = _aaa(res)
    assert rw.is_conditional_trim(card)
    assert asc.item_covers(card) == {}
    assert hto.brief_sell_names_ticker(card, "AAA") is False
    assert "AAA" not in asc.sell_cover_summary(res["act_today"], res["review_list"])
    assert bqc.item_has_size(card) is False                # no sized trim to print a count for
    assert res["sell_signal_done"]                         # the done line stays beside it


# ── fix round 1, B1: the Brief's `sell_signal_outcomes` (the Playbook relay's source) ──────

def test_b1_outcomes_a_maybe_strong_sell_covered_today_is_a_conditional_exit_card():
    trades = _tr(("SELL", 25, _SALE_TODAY))
    port = _book(signal="Strong Sell", score=25.0, shares=75, weight=30.0)
    res = _build(port, held={"AAA": _bundle(_iso(0))}, trades=trades)
    o = res["sell_signal_outcomes"]["AAA"]
    assert o["card"] == "conditional" and o["cond"]["kind"] == "exit" and o["cond"]["shares"] == 75
    assert o["mode"] == "done"


def test_b1_outcomes_a_maybe_sell_with_a_k_more_conditional_only_card():
    trades = _tr(("SELL", 25, _SALE_DEC9))
    port = _book(signal="Sell", score=40.0, shares=75, weight=9.0)
    res = _build(port, held={"AAA": _bundle(_iso(0), peak=_ANCHOR)}, trades=trades)
    o = res["sell_signal_outcomes"]["AAA"]
    assert o["mode"] == "done" and o["card"] == "conditional"
    assert o["cond"]["kind"] == "trim" and o["cond"]["shares"] >= 1


def test_b1_outcomes_a_sub_share_strong_sell_maybe_keeps_its_conditional_card():
    port = _book(signal="Strong Sell", score=25.0, shares=3, weight=9.0)
    res = _build(port, held={"AAA": _bundle(_iso(0))})
    o = res["sell_signal_outcomes"]["AAA"]
    assert o["mode"] == "subshare" and o["card"] == "conditional"
    assert o["cond"]["kind"] == "exit" and o["line"]


def test_b1_outcomes_a_covered_name_with_no_conditional_has_no_card():
    trades = _tr(("SELL", 25, _SALE_DEC9))
    port = _book(signal="Sell", score=40.0, shares=75, weight=9.0)
    res = _build(port, held={"AAA": _bundle(_iso(20), peak=_ANCHOR)}, trades=trades)
    o = res["sell_signal_outcomes"]["AAA"]
    assert o["mode"] == "done" and o["card"] is None and o["cond"] is None


def test_b1_outcomes_a_definite_trim_is_a_definite_card_and_a_hold_name_is_absent():
    extra = [{"ticker": "BBB", "signal": "Hold", "score": 60.0, "shares": 10, "weight": 5.0,
              "pnl_pct": 1.0, "gap_to_stop": 8.0, "price": 50.0}]
    port = _book(extra=extra, signal="Sell", score=40.0)
    res = _build(port, held={"AAA": _bundle(**_NODATE), "BBB": _bundle(**_NODATE)})
    outs = res["sell_signal_outcomes"]
    assert outs["AAA"]["card"] == "definite" and outs["AAA"]["mode"] == "trim"
    assert "BBB" not in outs
    # no Sell names decided: an empty map (checked, none), never None
    res2 = _build(make_port_df([extra[0] | {"ticker": "AAA"}]),
                  held={"AAA": _bundle(**_NODATE)})
    assert res2["sell_signal_outcomes"] == {}


# ── fix round 1, B2 / B3: the done line and the uncovered deterioration trim ───────────────

_OTHER_STANDS = "The other sale of AAA on today's Brief stands."
_COND_SAYS = "Its Act Today card says what to do with the rest of AAA before its report."


def _det_trim_peak_dec11():
    return [_det("TRIM", shares=75, peak_session="2026-12-11")]


def test_b2_a_covered_sell_beside_a_deterioration_trim_says_the_other_sale_stands():
    trades = _tr(("SELL", 25, _SALE_DEC9))
    port = _book(signal="Sell", score=40.0, shares=75, weight=9.0)
    res = _build(port, held={"AAA": _bundle(_iso(20), peak=_ANCHOR)}, trades=trades,
                 det=_det_trim_peak_dec11())
    kinds = [i["kind"] for i in _aaa(res)]
    assert "deterioration_trim" in kinds
    (line,) = res["sell_signal_done"]
    assert _OTHER_STANDS in line and "Hold the rest." not in line


def test_b2_a_covered_maybe_strong_sell_with_a_conditional_card_never_says_hold_the_rest():
    trades = _tr(("SELL", 25, _SALE_TODAY))
    port = _book(signal="Strong Sell", score=25.0, shares=75, weight=30.0)
    res = _build(port, held={"AAA": _bundle(_iso(0))}, trades=trades)
    (card,) = [i for i in _aaa(res) if rw.is_conditional_trim(i)]
    assert "sell all 75 shares" in card["directive"]
    (line,) = res["sell_signal_done"]
    assert _COND_SAYS in line and "Hold the rest." not in line


# B3 (fix round 1b): one name, one sell card. A conditional-only Sell card beside an uncovered
# deterioration TRIM folds onto the TRIM card (`_consolidate_act_today`); k' = k - d.

def _fold_case(signal="Sell", score=40.0, shares=75, trades=None, det_shares=75, iso=0):
    trades = _tr(("SELL", 25, _SALE_DEC9)) if trades is None else trades
    port = _book(signal=signal, score=score, shares=shares, weight=9.0)
    return _build(port, held={"AAA": _bundle(_iso(iso), peak=_ANCHOR)}, trades=trades,
                  det=[_det("TRIM", shares=det_shares, peak_session="2026-12-11")])


def test_b3_a_the_conditional_leg_rides_on_the_deterioration_trim_with_k_minus_d():
    res = _fold_case()
    (card,) = _aaa(res)                                   # ONE card on the name
    sst = _sst()
    assert card["kind"] == "deterioration_trim" and card["trim_shares"] == 18
    assert not rw.is_conditional_trim(card)               # a definite sale of d
    assert card["directive"].endswith(
        " If it hasn't reported yet, sell 7 more shares before the report: the pre-report trim "
        "is 50%.")
    # B-F: the size-free text carries no clause; the leg rides in fold_tail (base d = 18, k' = 7)
    assert "If it hasn't reported yet" not in card["directive_folded"]
    assert card["fold_tail"]["cond"]["shares"] == 7 and card["fold_tail"]["cond"]["n"] == 18
    assert card[sst.REPORT_TRIM_KEY]["shares"] == 7       # k = 25, d = 18
    assert asc.item_covers(card) == {"AAA": {"exit": False, "shares": 18}}
    (line,) = res["sell_signal_done"]
    assert _OTHER_STANDS in line and "Hold the rest." not in line
    assert _COND_SAYS in line                             # points at the Act Today card
    # no earnings Review card is built beside it (the name's report-day call is on the Act card)
    assert not [i for i in res["review_list"] if str(i.get("ticker")).upper() == "AAA"
                and (i.get("action") or {}).get("type") in ("TRIM_TO_TARGET", "TRIM_AND_TIGHTEN")]


def test_b3_b_a_strong_sell_maybe_folds_sell_all_onto_the_trim():
    res = _fold_case(signal="Strong Sell", score=25.0)
    (card,) = _aaa(res)
    assert card["kind"] == "deterioration_trim" and card["trim_shares"] == 18
    assert "sell all of it before the report" in card["directive"]
    assert "sell all 75" not in card["directive"]
    assert card[_sst().REPORT_EXIT_KEY]["shares"] == 75
    (line,) = res["sell_signal_done"]
    assert _COND_SAYS in line and _OTHER_STANDS in line


def test_b3_c_k_at_or_below_d_is_one_card_with_no_clause_and_no_pointer():
    res = _fold_case(det_shares=100)                      # d = 25 >= k = 25
    (card,) = _aaa(res)
    assert card["kind"] == "deterioration_trim" and card["trim_shares"] == 25
    assert "If it hasn't reported yet" not in card["directive"]
    sst = _sst()
    assert sst.REPORT_TRIM_KEY not in card and sst.REPORT_EXIT_KEY not in card
    (line,) = res["sell_signal_done"]
    assert _OTHER_STANDS in line and "before its report" not in line


def _syn(kind, **kw):
    base = {"priority": "high", "icon": "x", "ticker": "AAA", "kind": kind, "weight": 9.0,
            "pnl_pct": -5.0, "directive": f"{kind} directive", "why": "w", "trigger": "t",
            "action": kind}
    base.update(kw)
    return base


def _syn_cond():
    return _syn("sell_signal", report_conditional=True, trim_shares=0,
                directive="If it hasn't reported yet, sell 25 more shares before the report.",
                sell_signal_cond={"kind": "trim", "shares": 25, "deadline": "before the report",
                                  "ahead": False, "by": "at today's open", "more": True})


def test_b3_d_a_fold_failure_keeps_both_cards(monkeypatch):
    port = _book()
    items = [_syn_cond(), _syn("deterioration_trim", trim_shares=18)]

    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(db.sell_signal_trim, "fold_conditional", boom)
    out = db._consolidate_act_today([dict(i) for i in items], port)
    assert sorted(i["kind"] for i in out) == ["deterioration_trim", "sell_signal"]
    # the flagged-return form (fold_conditional's own error contract) keeps both too
    monkeypatch.setattr(db.sell_signal_trim, "fold_conditional",
                        lambda det, cond: {**det, "sell_signal_fold_error": True})
    out2 = db._consolidate_act_today([dict(i) for i in items], port)
    assert sorted(i["kind"] for i in out2) == ["deterioration_trim", "sell_signal"]
    assert not any(i.get("sell_signal_fold_error") for i in out2)


def test_b3_e_a_higher_mechanical_kind_in_the_group_still_wins_alone():
    port = _book()
    for owner in ("stop_breach", "deterioration_exit", "sell_signal_exit"):
        items = [_syn_cond(), _syn("deterioration_trim", trim_shares=18), _syn(owner)]
        out = db._consolidate_act_today(items, port)
        assert [i["kind"] for i in out] == [owner], owner


def test_b3_the_fold_changes_nothing_without_a_conditional_card_or_a_trim_card():
    port = _book()
    out = db._consolidate_act_today([_syn("deterioration_trim", trim_shares=18)], port)
    assert [i["kind"] for i in out] == ["deterioration_trim"]
    out2 = db._consolidate_act_today([_syn_cond()], port)
    assert [i["kind"] for i in out2] == ["sell_signal"]
    definite = _syn("sell_signal", trim_shares=25)
    out3 = db._consolidate_act_today([definite, _syn("deterioration_trim", trim_shares=18)], port)
    assert [i["kind"] for i in out3] == ["sell_signal"]            # unchanged: the Sell wins


def test_b3_the_act_trim_fold_keeps_the_clause_once_when_a_larger_review_trim_grows_the_card():
    from stock_analyzer import act_trim_fold
    card = _syn("deterioration_trim", trim_shares=18,
                directive="Trim into the weakness (18 of 75 shares). If it hasn't reported yet, "
                          "sell 7 more shares before the report: the pre-report trim is 50%.",
                directive_folded="Trim into the weakness. If it hasn't reported yet, sell 7 more "
                                 "shares before the report: the pre-report trim is 50%.")
    payload = {"directive_tail": " At minimum, trim 30 shares.", "why_tail": ""}
    assert act_trim_fold.apply_payload(card, payload)
    assert card["directive"].count("If it hasn't reported yet") == 1
    assert "18 of 75" not in card["directive"] and card["directive"].endswith("trim 30 shares.")


def test_n2_a_failed_card_build_is_a_visible_no_decision_line(monkeypatch):
    port = _book(signal="Sell", score=40.0)
    monkeypatch.setattr(db.sell_signal_trim, "build_card", lambda *a, **k: None)
    res = _build(port, held={"AAA": _bundle(**_NODATE)})
    assert not [i for i in _aaa(res) if i["kind"] == "sell_signal"]
    assert ("No decision on AAA's Sell signal: its Act Today card couldn't be built."
            in res["sell_signal_subshare"])
    o = res["sell_signal_outcomes"]["AAA"]
    assert o["mode"] == "trim" and o["card"] is None


def test_b3_the_folded_card_stays_a_definite_sale_of_d_for_every_reader():
    res = _fold_case()
    (card,) = _aaa(res)
    assert ce.mover_badge(card) == "act"                        # "TRIM — Deterioration": no SELL text
    assert _sst().card_sale_shares(card) == 18
    assert bqc.item_has_size(card) is True
    assert hto.brief_sell_names_ticker(card, "AAA") is True
    assert asc.sell_cover_summary([card], []) == {"AAA": {"exit": False, "shares": 18}}
    assert not rw.is_conditional_trim(card) and not ce.is_conditional(card)
    # the Brief key still says the Sell decision for the Playbook: a cover entry wins there
    assert res["sell_signal_outcomes"]["AAA"]["card"] == "conditional"


# ── fix round 2: the folded card carries the conditional stop; a covered deterioration trim ──

def _stop_case(signal, score):
    trades = _tr(("SELL", 25, _SALE_DEC9))
    port = _book(signal=signal, score=score, shares=75, weight=9.0, gap_to_stop=-2.0, stop=100.0)
    port["Stop Last Close"] = 105.0
    port["Stop Last Session"] = "2026-12-14"
    return _build(port, held={"AAA": _bundle(_iso(0), peak=_ANCHOR)}, trades=trades,
                  det=[_det("TRIM", shares=75, peak_session="2026-12-11")])


@pytest.mark.parametrize("signal,score", [("Sell", 40.0), ("Strong Sell", 25.0)])
def test_r2_b1_the_folded_card_carries_the_watch_the_close_stop_sentence_once(signal, score):
    res = _stop_case(signal, score)
    (card,) = _aaa(res)
    assert card["kind"] == "deterioration_trim"
    assert card["stop_watch"]["text"] in card["trigger"]
    assert card["trigger"].count(card["stop_watch"]["text"]) == 1
    assert "only if it closes below the stop" in card["trigger"]


@pytest.mark.parametrize("signal,score", [("Sell", 40.0), ("Strong Sell", 25.0)])
def test_r2_b2_a_covered_deterioration_trim_beside_a_conditional_leg_never_holds_the_rest(
        signal, score):
    trades = _tr(("SELL", 25, _SALE_DEC9))
    port = _book(signal=signal, score=score, shares=75, weight=9.0)
    res = _build(port, held={"AAA": _bundle(_iso(0), peak=_ANCHOR)}, trades=trades,
                 det=[_det("TRIM", shares=75, peak_session="2026-12-01")])
    (card,) = [i for i in _aaa(res) if rw.is_conditional_trim(i)]
    assert card["kind"] == "sell_signal"
    assert _COND_SAYS in res["fixed_trim_done"] and "Hold the rest." not in res["fixed_trim_done"]
    for it in res["fixed_trim_hold_items"]:
        assert "Hold the rest." not in it["directive"] and _COND_SAYS in it["directive"]
    assert "Hold the rest." not in " ".join(res["sell_signal_done"])

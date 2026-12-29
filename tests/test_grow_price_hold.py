"""XcheckGrowTodaySize C1 (docs/plans/xcheck-buy-hold.md; owner 2026-12-26 Q1 / Q2): 🏠 Grow Today holds a
new pick, mover or ETF pick whose two price sources disagree, where the slots fill, and holds an add on a
dispute too. The engine leg only: nothing calls the new `price_check_for` kwarg yet (C2 = the cron,
C3 = app.py), so every existing caller's output is byte-identical apart from the always-present
`price_held_picks` key (and `price_held` on the budget cache).

Pinned here: the slot-fill placement (no size, no sector slot, never an overflow name, the next
confirmed name fills the slot), UNCHECKED / paused / AGREE, the trend gate (the reader is read only
while the trend state is clear), the held add, the registries the new key joins, the `entry_rr_hold`
Grow-lane exemption the held name loses, and the time-context matrix. No network, no DB, no
streamlit; app.py is never imported by a test.
"""
from __future__ import annotations

import copy
import inspect
import json
from datetime import date, datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import constants as C
from stock_analyzer import daily_briefing, entry_day_view, entry_rr_hold, evening_debrief, gate_ledger
from stock_analyzer import grow_dropoff, price_check_run as pcr, price_dispute_hold as pdh
from stock_analyzer import redeploy_buy_check as rbc
from stock_analyzer import stale_withhold, trend_hold, watchlist_lane as wl
from stock_analyzer.daily_briefing import _grow_today
from tests import test_budget_view as tbv
from tests import test_grow_today_golden as golden
from tests._chart_frames import with_clear_charts
from tests.conftest import make_port_df
from tests.test_daily_briefing import _etf_candidate
from tests.test_entry_hold_c4b import _OPEN_READ, _read
from tests.test_trend_hold_a1 import CLEAR_S, HOLD_S, UNKNOWN_S

pytestmark = pytest.mark.fast

ET = ZoneInfo("America/New_York")
TODAY = golden._TODAY                      # Thu 2026-10-15, a trading day
_BAD = {"prev_ok": False, "prev_gap_pct": 0.82}
_GOOD = {"prev_ok": True, "prev_gap_pct": 0.01}
_PREV_TOL = C.DATA_XCHECK_PREVCLOSE_TOL_PCT


def _reason(tk):
    return (f"{tk}'s two price sources disagree on its prior close "
            f"(0.82% apart, more than the {_PREV_TOL:g}% limit)")


def _clears(tk):
    return f"{tk}'s two price sources agree again"


def _unchecked(tk):
    return {"kind": "unchecked", "check": "price_xcheck",
            "why": f"{tk}'s price couldn't be checked against a second source"}


class _Spy:
    """A crosscheck callable: `rows` is {T: row}; every call's ticker list is recorded."""

    def __init__(self, rows=None, raises=None):
        self.rows, self.raises, self.calls = rows or {}, raises, []

    def __call__(self, tickers):
        self.calls.append(list(tickers))
        if self.raises is not None:
            raise self.raises
        return {t: self.rows[t] for t in tickers if t in self.rows}


def _reader(rows=None, *, paused=False, raises=None, log=None, when=_OPEN_READ):
    spy = _Spy(rows, raises)
    return pcr.make_reader(spy, lambda: when, paused, log), spy


def _agree_all(*names):
    return {n: dict(_GOOD) for n in names}


_ALL = ("ZENRG", "ZHLTH", "ZHLTH2", "ZMOVE", "ZMOVE2", "SPY", "ZADDOK", "N2ACT", "N2REV", "N2NEG40",
        "N2EARN1", "N2EARN1REV", "ZEARN0", "ZEARN7", "ZEARN8", "ZNEWSMILD", "ZFIN", "ZUTIL", "ZMATL",
        "ZREAL")


def _scn(**o):
    """The C4b bull scenario: curated ZENRG (Energy) + ZHLTH (Healthcare) + ZHLTH2 (Healthcare, a
    sector-slot overflow), movers ZMOVE / ZMOVE2, an ETF (SPY) and qualifying held adds."""
    base = golden._multi_scn(
        0.8, etf=[_etf_candidate()],
        port_rows=[{"ticker": "ZHELD", "weight": 5.0, "sector": "Tech"}] + golden._held_rows())
    base.update(o)
    return base


def _go(s, ctx, reader=None):
    port_df = make_port_df(s["port_rows"]) if s["port_rows"] else None
    scanner = golden._scanner_df(s["rows"]) if s["rows"] else None

    class _Clk(golden._FixedDT):
        _h, _m = s["clock"]

    with mock.patch.object(daily_briefing, "_dt", _Clk):
        return _grow_today(
            port_df, scanner, s["news"], s["held_data"], TODAY, 100_000.0, ctx,
            act_today=s["act_today"], review_list=s["review_list"],
            composites=s["composites"], earnings_lookup=s["earnings"],
            macro_events=s["macro"], movers=s["movers"], etf_candidates=s["etf"],
            price_check_for=reader)


def _bull():
    return _read(_OPEN_READ)


def _flat():
    return _read(_OPEN_READ, tone="flat", sp500_pct=0.0)


def _t(items):
    return [i["ticker"] for i in items]


def _held(g):
    return {h["ticker"]: h for h in g["price_held_picks"]}


# ═══════════════════ not wired / AGREE: byte-identical ═══════════════════════════════
def test_no_reader_adds_the_empty_key_and_nothing_else():
    g = _go(_scn(), _bull())
    assert g["price_held_picks"] == []
    for p in g["new_picks"]:
        assert "price_unchecked" not in p


def test_an_all_agree_reader_changes_nothing_but_calls():
    base = _go(_scn(), _bull())
    reader, spy = _reader(_agree_all(*_ALL))
    wired = _go(_scn(), _bull(), reader)
    assert json.dumps(wired, sort_keys=True, default=repr) == json.dumps(
        base, sort_keys=True, default=repr)
    assert spy.calls                                       # it did read


def test_the_golden_fixture_carries_the_key_for_every_scenario():
    fx = golden._load_fixture()
    assert fx and all(v.get("price_held_picks") == [] for v in fx.values())


# ═══════════════════ DISPUTED: held where the slots fill ═════════════════════════════
def test_a_disputed_curated_pick_is_held_unsized_and_unlisted_anywhere_else():
    reader, _ = _reader({**_agree_all(*_ALL), "ZENRG": _BAD})
    g = _go(_scn(), _bull(), reader)
    assert "ZENRG" not in _t(g["new_picks"])
    assert "ZENRG" not in _t(g["overflow_picks"])
    assert g["price_held_picks"] == [{
        "ticker": "ZENRG", "reason": _reason("ZENRG"), "clears_when": _clears("ZENRG"),
        "check": "price_dispute", "gate_id": None, "kind": "pick",
        "composite_score": 80.0}]
    assert not any(k in g["price_held_picks"][0] for k in ("sizing", "shares", "stop"))
    # the other picks are untouched
    assert {"ZHLTH", "ZMOVE", "ZMOVE2", "SPY"} <= set(_t(g["new_picks"]))


def test_a_disputed_name_takes_no_sector_slot_so_the_next_same_sector_name_fills_it():
    base = _go(_scn(), _bull())
    assert "ZHLTH2" in _t(base["overflow_picks"])          # control: out-ranked in its sector
    reader, _ = _reader({**_agree_all(*_ALL), "ZHLTH": _BAD})
    g = _go(_scn(), _bull(), reader)
    assert "ZHLTH" in _held(g) and "ZHLTH" not in _t(g["new_picks"] + g["overflow_picks"])
    assert "ZHLTH2" in _t(g["new_picks"])
    assert "ZHLTH2" not in _t(g["overflow_picks"])


def test_a_flat_day_cap_of_one_pick_is_refilled_by_the_next_confirmed_name():
    assert C.GROW_MAX_PICKS_DEFAULT == 1
    base = _go(_scn(), _flat())
    first = [p["ticker"] for p in base["new_picks"] if not p.get("is_mover")][0]
    assert first == "ZENRG"
    reader, _ = _reader({**_agree_all(*_ALL), "ZENRG": _BAD})
    g = _go(_scn(), _flat(), reader)
    curated = [p["ticker"] for p in g["new_picks"] if not p.get("is_mover")]
    assert curated == ["ZHLTH"]                            # the slot is refilled
    assert "ZHLTH" not in _t(g["overflow_picks"]) and "ZENRG" not in _t(g["overflow_picks"])
    assert _t(g["price_held_picks"]) == ["ZENRG"]


def test_a_disputed_mover_is_held_with_kind_mover_and_never_a_mover_cap_overflow():
    reader, _ = _reader({**_agree_all(*_ALL), "ZMOVE": _BAD})
    g = _go(_scn(), _bull(), reader)
    assert _held(g)["ZMOVE"]["kind"] == "mover"
    assert "ZMOVE" not in _t(g["new_picks"] + g["overflow_picks"])
    assert "ZMOVE2" in _t(g["new_picks"])


def test_a_disputed_etf_pick_is_held_with_kind_etf():
    reader, _ = _reader({**_agree_all(*_ALL), "SPY": _BAD})
    g = _go(_scn(), _bull(), reader)
    assert _held(g)["SPY"]["kind"] == "etf"
    assert "SPY" not in _t(g["new_picks"])
    assert g["etf_screened_out"] == []                     # not a screen-out: its own bucket


def test_the_g32_shadow_source_of_a_held_name_is_dropped():
    assert "_g32_pick_src.pop(" in inspect.getsource(daily_briefing._grow_today)


def test_a_price_held_name_writes_no_ledger_row_and_has_no_lane():
    reader, _ = _reader({**_agree_all(*_ALL), "ZENRG": _BAD})
    g = _go(_scn(), _bull(), reader)
    rows = gate_ledger.build_suppression_rows(
        g, rec_date=TODAY, source="app", tone="bull", sp500_pct=0.8)
    assert [r for r in rows if r["ticker"] == "ZENRG"] == []
    assert "price_held_picks" not in gate_ledger._BUCKET_LANES
    # every other row is identical with and without the bucket
    emptied = dict(g, price_held_picks=[])
    assert rows == gate_ledger.build_suppression_rows(
        emptied, rec_date=TODAY, source="app", tone="bull", sp500_pct=0.8)


def test_the_reason_is_the_shared_f385_text():
    reader, _ = _reader({**_agree_all(*_ALL), "ZENRG": _BAD})
    g = _go(_scn(), _bull(), reader)
    expect = pdh.entry_result(reader.state("ZENRG"), ticker="ZENRG", grow_lane=False)
    assert g["price_held_picks"][0]["reason"] == expect["reason"] == _reason("ZENRG")
    assert g["price_held_picks"][0]["clears_when"] == expect["clears_when"]


# ═══════════════════ UNCHECKED / paused: sized with the note ═════════════════════════
def test_an_unreadable_check_sizes_the_pick_with_the_exact_note():
    base = _go(_scn(), _bull())
    reader, _ = _reader({})                                # no row for anyone
    g = _go(_scn(), _bull(), reader)
    assert _t(g["new_picks"]) == _t(base["new_picks"]) and g["price_held_picks"] == []
    for p, b in zip(g["new_picks"], base["new_picks"]):
        assert p["price_unchecked"] == _unchecked(p["ticker"])
        assert p["sizing"] == b["sizing"]


def test_a_failed_read_is_the_same_note_and_is_not_retried():
    reader, spy = _reader(raises=RuntimeError("down"))
    g = _go(_scn(), _bull(), reader)
    assert g["price_held_picks"] == []
    assert all(p["price_unchecked"] == _unchecked(p["ticker"]) for p in g["new_picks"])
    names = [n for c in spy.calls for n in c]
    assert len(names) == len(set(names))                   # no name asked twice


def test_paused_is_the_note_with_zero_calls():
    reader, spy = _reader({**_agree_all(*_ALL), "ZENRG": _BAD}, paused=True)
    g = _go(_scn(), _bull(), reader)
    assert spy.calls == [] and g["price_held_picks"] == []
    assert "ZENRG" in _t(g["new_picks"])
    assert all(p["price_unchecked"] == _unchecked(p["ticker"]) for p in g["new_picks"])


# ═══════════════════ the batch: one call for the normal case ═════════════════════════
def test_the_normal_case_is_one_stock_batch_one_etf_batch_one_adds_batch():
    # XcheckGrowTodaySize C2: the adds are ONE batch (C1 review), so a clear bull day is three calls
    reader, spy = _reader(_agree_all(*_ALL))
    _go(_scn(), _bull(), reader)
    assert spy.calls[0] == ["ZENRG", "ZHLTH", "ZMOVE", "ZMOVE2"]
    assert spy.calls[1] == ["SPY"]
    assert len(spy.calls) == 3                             # no per-add read after the batch
    held_names = {r["ticker"] for r in _scn()["port_rows"]}
    assert len(spy.calls[2]) > 1 and set(spy.calls[2]) <= held_names
    assert "ZADDOK" in spy.calls[2]


def test_a_refill_after_a_dispute_costs_one_per_name_call():
    reader, spy = _reader({**_agree_all(*_ALL), "ZHLTH": _BAD})
    _go(_scn(), _bull(), reader)
    assert spy.calls[0] == ["ZENRG", "ZHLTH", "ZMOVE", "ZMOVE2"]
    assert ["ZHLTH2"] in spy.calls                         # the refill name, never in the batch


# ═══════════════════ held adds (owner Q1) ════════════════════════════════════════════
def test_a_disputed_add_is_held_in_entry_held_adds_with_no_ledger_row():
    base = _go(_scn(), _bull())
    assert "ZADDOK" in _t(base["add_positions"])
    reader, _ = _reader({**_agree_all(*_ALL), "ZADDOK": _BAD})
    g = _go(_scn(), _bull(), reader)
    assert "ZADDOK" not in _t(g["add_positions"])
    item = next(i for i in g["entry_held_adds"] if i["ticker"] == "ZADDOK")
    assert item["check"] == "price_dispute" and item["gate_id"] is None
    assert item["reason"] == _reason("ZADDOK") and item["clears_when"] == _clears("ZADDOK")
    rows = gate_ledger.build_suppression_rows(
        g, rec_date=TODAY, source="app", tone="bull", sp500_pct=0.8)
    assert [r for r in rows if r["ticker"] == "ZADDOK"] == []


def test_an_unchecked_add_stays_an_add_and_carries_the_note():
    reader, _ = _reader({})
    g = _go(_scn(), _bull(), reader)
    add = next(a for a in g["add_positions"] if a["ticker"] == "ZADDOK")
    note = _unchecked("ZADDOK")      # the shared entry check keeps {check, why}, never the kind
    assert {"check": note["check"], "why": note["why"]} in add["entry_unchecked"]


def test_no_reader_leaves_the_add_checks_tuple_unchanged():
    base = _go(_scn(), _bull())
    add = next(a for a in base["add_positions"] if a["ticker"] == "ZADDOK")
    assert all(u.get("check") != "price_xcheck" for u in add["entry_unchecked"])
    assert all(p.get("check") != "price_dispute" for p in add["entry_passed"])


def test_a_flat_day_reads_no_add_and_no_name_at_all_when_there_is_no_slot():
    reader, spy = _reader({**_agree_all(*_ALL), "ZADDOK": _BAD})
    g = _go(_scn(), _flat(), reader)
    # adds are not decided on a flat day: the paused list is untouched by the price check
    assert not any(c == ["ZADDOK"] for c in spy.calls)
    assert "ZADDOK" in _t(g["adds_paused"])


# ═══════════════════ every return path carries the key ═══════════════════════════════
def test_every_grow_today_return_path_carries_the_key():
    held_day = _go(_scn(), _read(_OPEN_READ, tone_available=False))
    bear = _go(_scn(), _read(_OPEN_READ, tone="bear", sp500_pct=-2.0))
    preopen = _go(_scn(), _read(datetime(2026, 10, 15, 8, 0, tzinfo=ET)))
    full = _go(_scn(), _bull())
    for name, g in (("held", held_day), ("bear", bear), ("preopen", preopen), ("full", full)):
        assert g["price_held_picks"] == [], name
    assert held_day["entry_hold"] is not None and bear["entry_hold"] is None


def test_macro_unread_and_trades_unread_returns_carry_the_key():
    s = _scn()
    for kw in ({"macro_unread": True}, {"trades_unread": True}):
        port_df = make_port_df(s["port_rows"])
        g = _grow_today(port_df, golden._scanner_df(s["rows"]), s["news"], s["held_data"], TODAY,
                        100_000.0, _bull(), composites=s["composites"], movers=s["movers"],
                        etf_candidates=s["etf"], **kw)
        assert g["price_held_picks"] == [] and g["entry_hold"] is not None


def test_a_held_day_reads_nothing_even_with_a_reader():
    for ctx in (_read(_OPEN_READ, tone_available=False),
                _read(_OPEN_READ, tone="bear", sp500_pct=-2.0),
                _read(datetime(2026, 10, 15, 8, 0, tzinfo=ET))):
        reader, spy = _reader(_agree_all(*_ALL))
        _go(_scn(), ctx, reader)
        assert spy.calls == [], ctx


# ═══════════════════ the trend gate (through build_daily_briefing) ═══════════════════
def _build(trend_state, reader, *, ctx=None, today=TODAY):
    # D1 C3: a clear-trend day also runs the own-chart gate, which holds a candidate whose chart can't
    # be read, so every candidate carries a readable (clear) chart. Re-pinned with intent: this suite
    # is about the price check, which must still hold ZENRG alone.
    s = with_clear_charts(golden._multi_scn(
        0.8, etf=[_etf_candidate()],
        port_rows=[{"ticker": "ZHELD", "weight": 5.0, "sector": "Tech"}] + golden._held_rows()))
    port_df = make_port_df(s["port_rows"])
    scanner = golden._scanner_df(s["rows"])

    class _Clk(golden._FixedDT):
        _h, _m = s["clock"]

    kw = {} if trend_state == "absent" else {"trend_state": trend_state}
    with mock.patch.object(daily_briefing, "_dt", _Clk):
        return daily_briefing.build_daily_briefing(
            port_df=port_df, alert_list=[], risk_recs=[], news_items=s["news"],
            macro_events=[], held_data=s["held_data"], scanner_results=scanner,
            portfolio_value=100_000.0, today=today,
            market_context=ctx if ctx is not None else _read(_OPEN_READ),
            grow_composites=s["composites"], movers=s["movers"],
            etf_candidates=s["etf"], price_check_for=reader, **kw)


@pytest.mark.parametrize("state", [HOLD_S, UNKNOWN_S, "absent"])
def test_a_trend_hold_unknown_or_not_wired_reads_nothing(state):
    reader, spy = _reader(_agree_all(*_ALL))
    out = _build(state, reader)
    assert spy.calls == []
    assert out["grow_today"]["price_held_picks"] == []


def test_a_clear_trend_reads_and_holds():
    reader, spy = _reader({**_agree_all(*_ALL), "ZENRG": _BAD})
    out = _build(CLEAR_S, reader)
    assert spy.calls
    assert _t(out["grow_today"]["price_held_picks"]) == ["ZENRG"]
    assert "ZENRG" not in _t(out["grow_today"]["new_picks"])


def test_the_trend_held_g37g_population_is_identical_with_and_without_a_reader():
    plain = _build(HOLD_S, None)["grow_today"]
    reader, _ = _reader({**_agree_all(*_ALL), "ZENRG": _BAD})
    wired = _build(HOLD_S, reader)["grow_today"]
    assert plain["trend_held_picks"] == wired["trend_held_picks"]
    assert plain["trend_held_adds"] == wired["trend_held_adds"]
    rows = lambda g: gate_ledger.build_suppression_rows(     # noqa: E731
        g, rec_date=TODAY, source="app", tone="bull", sp500_pct=0.8)
    assert rows(plain) == rows(wired)


# ═══════════════════ the time-context matrix ═════════════════════════════════════════
@pytest.mark.parametrize("when,day,label", [
    (datetime(2026, 12, 26, 12, 0, tzinfo=ET), date(2026, 12, 26), "Saturday forced run"),
    (datetime(2026, 12, 25, 10, 30, tzinfo=ET), date(2026, 12, 25), "Christmas holiday"),
    (datetime(2026, 12, 28, 8, 30, tzinfo=ET), date(2026, 12, 28), "Monday pre-open"),
    (datetime(2026, 12, 24, 13, 5, tzinfo=ET), date(2026, 12, 24), "half day, just after the close"),
])
def test_a_closed_pre_open_or_after_close_visit_makes_zero_reader_calls(when, day, label):
    reader, spy = _reader(_agree_all(*_ALL), when=when)
    out = _build(CLEAR_S, reader, ctx=_read(when), today=day)
    assert out["grow_today"]["entry_hold"]["check"] == "tone_not_today", label
    assert spy.calls == [], label
    assert out["grow_today"]["price_held_picks"] == []


@pytest.mark.parametrize("when,day", [
    (datetime(2026, 11, 2, 9, 45, tzinfo=ET), date(2026, 11, 2)),     # first Monday after fall-back
    (datetime(2027, 3, 15, 9, 45, tzinfo=ET), date(2027, 3, 15)),     # first Monday after spring-forward
])
def test_a_dst_change_week_open_visit_reads_normally(when, day):
    reader, spy = _reader(_agree_all(*_ALL), when=when)
    out = _build(CLEAR_S, reader, ctx=_read(when), today=day)
    assert out["grow_today"]["entry_hold"] is None
    assert spy.calls and spy.calls[0][:1] == ["ZENRG"]


# ═══════════════════ the registries the new key joins ════════════════════════════════
def test_the_new_key_is_in_every_registry_and_names_no_new_kind():
    assert "price_held_picks" in rbc._GROW_PICK_HOLD_BUCKETS
    assert rbc._GROW_DEFAULT_CLEARS["price_held_picks"] == "when its two price sources agree again"
    assert "price_held_picks" in wl.VETO_KEYS and "price_held_picks" in wl._ALWAYS_KEYS
    assert "price_held_picks" in stale_withhold._GROW_MARKET_BUCKETS
    assert "price_held_picks" not in stale_withhold._GROW_BOOK_BUCKETS
    assert "price_held_picks" in trend_hold.HELD_LIST_KEYS
    assert entry_day_view.hold_kind({"check": "price_dispute"}) is None      # NO new hold kind


def test_redeploy_relays_a_grow_price_hold_with_its_own_reason():
    g = {"price_held_picks": [{"ticker": "ZENRG", "reason": _reason("ZENRG"),
                               "clears_when": _clears("ZENRG"), "gate_id": None}]}
    got = rbc.grow_ticker_hold(g, "zenrg", brief_date="2026-10-15", today="2026-10-15",
                               brief_epoch=3, epoch=3)
    assert got == {"bucket": "price_held_picks", "reason": _reason("ZENRG"),
                   "clears_when": _clears("ZENRG"), "gate_id": None}
    g["price_held_picks"][0].pop("clears_when")
    got = rbc.grow_ticker_hold(g, "ZENRG", brief_date="2026-10-15", today="2026-10-15",
                               brief_epoch=3, epoch=3)
    assert got["clears_when"] == "when its two price sources agree again"
    assert rbc.grow_ticker_hold(g, "OTHER", brief_date="2026-10-15", today="2026-10-15",
                                brief_epoch=3, epoch=3) is None


def _lane_grow(**o):
    g = {k: [] for k in wl._ALWAYS_KEYS}
    g.update(o)
    return g


def test_the_lane_veto_drops_the_same_ticker_only():
    assert wl.grow_vetoes(_lane_grow(price_held_picks=[{"ticker": "zenrg"}])) == {"ZENRG"}
    # an old Grow dict without the key reads UNREAD (never "nothing is vetoed")
    g = _lane_grow()
    del g["price_held_picks"]
    assert wl.grow_vetoes(g) is None


def test_grow_dropoff_names_a_price_held_name_with_the_label():
    out = grow_dropoff.derive_dropoffs(
        [{"ticker": "ZENRG", "first_seen_at": "2026-10-15T14:00:00+00:00",
          "composite_at_surface": 80.0}],
        set(), {"price_held_picks": [{"ticker": "ZENRG", "reason": _reason("ZENRG"),
                                      "composite_score": 80.0}]}, None, set())
    assert out[0]["reason_code"] == "price_dispute" and out[0]["reason_text"] == _reason("ZENRG")
    assert out[0]["current_composite"] == 80.0
    bare = grow_dropoff.derive_dropoffs(
        [{"ticker": "ZENRG", "first_seen_at": "x", "composite_at_surface": 80.0}],
        set(), {"price_held_picks": [{"ticker": "ZENRG"}]}, None, set())
    assert bare[0]["reason_text"] == "its two price sources disagree"


def test_the_evening_debrief_labels_the_bucket():
    got = evening_debrief._held_buckets({"price_held_picks": [{"ticker": "ZENRG"}]})
    assert got == [("price sources disagree", [{"ticker": "ZENRG"}])]


def test_the_held_lists_caption_states_the_decision_not_context():
    cap = trend_hold.held_lists_caption({"entry_hold": {"check": "trend"},
                                         "price_held_picks": [{"ticker": "T"}]})
    assert cap == "Also held today by other checks (no new buys while the S&P 500 trend hold is on):"
    assert "context" not in cap


# ═══════════════════ the Grow-lane exemption a price-held name loses ═════════════════
_DAY = tbv.TODAY


def _cache(**o):
    c = {"day": _DAY.isoformat(), "grow_tickers": ["AAA"], "per_ticker": {}, "state": "ok"}
    c.update(o)
    return c


def _grow_alloc(tk, source="scan:morning", **o):
    return {tk: {"source": source, "released_at": None, **o}}


def test_the_budget_cache_publishes_the_sorted_price_held_tickers():
    brief = tbv._brief([tbv._pick("AAA", 80)])
    brief["grow_today"]["price_held_picks"] = [{"ticker": "zzz"}, {"ticker": "BBB"}, {"ticker": "bbb"}]
    out = tbv._run(brief)
    assert out["cache"]["price_held"] == ["BBB", "ZZZ"]
    brief["grow_today"]["price_held_picks"] = []
    assert tbv._run(brief)["cache"]["price_held"] == []


def test_the_budget_cache_price_held_is_none_when_unknown_never_empty():
    brief = tbv._brief([tbv._pick("AAA", 80)])                 # a Grow dict without the key
    assert tbv._run(brief)["cache"]["price_held"] is None
    brief["grow_today"]["price_held_picks"] = "junk"
    assert tbv._run(brief)["cache"]["price_held"] is None


def test_a_price_held_name_is_not_in_the_grow_lane_even_with_a_grow_allocation():
    allocs = _grow_alloc("BBB")
    assert entry_rr_hold.in_lane("BBB", _cache(), allocs, _DAY) is True        # control: no key
    assert entry_rr_hold.in_lane("BBB", _cache(price_held=[]), allocs, _DAY) is True
    assert entry_rr_hold.in_lane("BBB", _cache(price_held=["BBB"]), allocs, _DAY) is False
    assert entry_rr_hold.in_lane("bbb", _cache(price_held=["BBB"]), allocs, _DAY) is False
    # a different name's hold does not touch it
    assert entry_rr_hold.in_lane("BBB", _cache(price_held=["CCC"]), allocs, _DAY) is True
    # AAA is Grow's own sized pick
    assert entry_rr_hold.in_lane("AAA", _cache(price_held=["BBB"]), {}, _DAY) is True


def test_a_malformed_or_other_days_price_held_changes_no_rule():
    allocs = _grow_alloc("BBB")
    for bad in (None, "BBB", {"BBB": 1}, 5):
        assert entry_rr_hold.in_lane("BBB", _cache(price_held=bad), allocs, _DAY) is True
    other_day = _cache(price_held=["BBB"], day=(_DAY - timedelta(days=1)).isoformat())
    assert entry_rr_hold.in_lane("BBB", other_day, allocs, _DAY) is True       # allocation rule only
    assert entry_rr_hold.in_lane("BBB", other_day, {}, _DAY) is None           # unknown, as before
    assert entry_rr_hold.in_lane("BBB", None, allocs, _DAY) is True


def test_the_cache_and_the_lane_agree_end_to_end():
    brief = tbv._brief([tbv._pick("AAA", 80)])
    brief["grow_today"]["price_held_picks"] = [{"ticker": "BBB"}]
    cache = tbv._run(brief)["cache"]
    assert entry_rr_hold.in_lane("BBB", cache, _grow_alloc("BBB"), tbv.TODAY) is False
    assert entry_rr_hold.in_lane("AAA", cache, {}, tbv.TODAY) is True


# ═══════════════════ structure ═══════════════════════════════════════════════════════
def test_the_kwarg_defaults_to_none_on_both_entry_points():
    for fn in (daily_briefing._grow_today, daily_briefing.build_daily_briefing):
        assert inspect.signature(fn).parameters["price_check_for"].default is None


def test_a_deep_copy_of_the_output_is_json_safe():
    reader, _ = _reader({**_agree_all(*_ALL), "ZENRG": _BAD})
    g = _go(_scn(), _bull(), reader)
    json.dumps(copy.deepcopy(g["price_held_picks"]))

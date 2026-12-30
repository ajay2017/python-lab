"""D1 C5 (spec c:/tmp/planner_1229/d1_c5_build_spec.md §5, §12 items 11-14): `compute_watchlist_entries`
returns `held_ready` (the held Ready cards the morning email lists) and `unbuilt` (the names whose
bundle or card couldn't be built), next to the keys it already had.

The harness is `tests/test_watchlist_entry_cron.py::_wle` (the I/O boundary patched, the advisor
stubbed with `fake_cards`), widened so a bundle load or a card build can raise and the reads can fail.
Nothing here changes `entries`, the capture, `still_ready` or the ledger rows: pinned by running the same
Ready names with and without held cards.
"""
import copy
from contextlib import ExitStack
from datetime import date
from unittest.mock import patch

import pandas as pd
import pytest

from stock_analyzer import headless_alert_engine as hae
from tests.test_watchlist_entry_cron import (
    FLAT_CTX, PRIOR_DAY, TODAY, _bundle, _calm_df, _ctx, _enter_card, _holdings, _sized_enter_card,
)

pytestmark = pytest.mark.fast

_TRADE_COLS = ["traded_at", "action", "ticker", "shares", "price"]


@pytest.fixture(autouse=True)
def _no_group_read(monkeypatch):
    monkeypatch.setattr(hae.group_cap_surfaces, "read_for_ctx",
                        lambda ctx, today: {"state": "not_applicable"})


def held_card(tk, hold_kind="news", score=70.0, **kw):
    c = {"ticker": tk, "action": "ENTRY_HELD", "score": score, "price": 100.0, "entry_lo": 95.0,
         "entry_hi": 105.0, "stop": 90.0, "rr": 2.5, "summary": "held", "hold_kind": hold_kind,
         "suppression_kind": None, "hold_reason": f"{hold_kind} reason", "clears_when": "it clears",
         "holds": [{"check": hold_kind}], "gate_value": None, "gate_threshold": None}
    c.update(kw)
    return c


def near_card(tk, suppression_kind=None, score=70.0):
    return {"ticker": tk, "action": "NEAR_ENTRY", "score": score, "price": 100.0, "entry_lo": 95.0,
            "entry_hi": 105.0, "stop": 90.0, "rr": 2.5, "summary": "near",
            "suppression_kind": suppression_kind,
            "conditions_missing": [f"{suppression_kind} missing"]}


def run(cards, *, held=(), sold=(), protective=(), scanner_go=(), watchlist=None, bundle_raises=(),
        build_raises=(), loads_trades="ok", exit_signals="ok", prior="ok", db_down=None, ctx=None):
    """compute_watchlist_entries at the I/O boundary. `cards` = {ticker: card}; returns
    (payload, save_mock, enter_now_calls)."""
    watchlist = list(cards) if watchlist is None else list(watchlist)
    bundle = _bundle(df=_calm_df())
    enter_calls = []
    real_rows = hae.build_enter_now_rows

    def _rows(*a, **k):
        enter_calls.append(copy.deepcopy([c.get("ticker") for c in a[0]]))
        return real_rows(*a, **k)

    def _load(t, *a, **k):
        if t in bundle_raises:
            raise RuntimeError("bundle boom")
        return bundle

    def _build(ticker, data, portfolio_ctx=None, entry_ctx=None, group_read=None):
        if ticker in build_raises:
            raise RuntimeError("build boom")
        return cards[ticker]

    if loads_trades == "ok":
        rows = [{"traded_at": f"{TODAY.isoformat()}T15:00:00+00:00", "action": "SELL", "ticker": t,
                 "shares": 1, "price": 10.0} for t in sold]
        trades = pd.DataFrame(rows, columns=_TRADE_COLS)
    else:
        trades = None
    if exit_signals == "ok":
        sig = pd.DataFrame([{"ticker": t, "signal_date": TODAY.isoformat(), "signal_type": "EXIT"}
                            for t in protective], columns=["ticker", "signal_date", "signal_type"])
    else:
        sig = None
    prior_df = pd.DataFrame() if prior == "ok" else None

    with ExitStack() as st:
        P = lambda target, **kw: st.enter_context(  # noqa: E731
            patch(f"stock_analyzer.headless_alert_engine.{target}", **kw))
        P("db.load_watchlist_or_none", return_value=(None if db_down == "watchlist" else watchlist))
        P("db.load_holdings_or_none",
          return_value=(None if db_down == "holdings" else _holdings(held)))
        P("fetch_risk_free_rate", return_value=0.045)
        P("fetch_spy", return_value=None)
        P("load_bundle", side_effect=_load)
        P("db.load_exit_signals_or_none", return_value=sig)
        P("db.load_trades_or_none", return_value=trades)
        P("db.load_recommendations_or_none", return_value=prior_df)
        P("db.load_budget_allocations_or_none", side_effect=lambda day: {})
        save_mock = P("db.save_recommendations", return_value={"error": None})
        P("is_trading_day", return_value=True)
        P("build_enter_now_rows", side_effect=_rows)
        st.enter_context(patch("stock_analyzer.watchlist_card.build_watchlist_recommendation",
                               side_effect=_build))
        P("db.load_gate_holds_on_day_or_none", return_value=None)
        P("_live_entry_context", return_value=FLAT_CTX)
        payload = hae.compute_watchlist_entries(
            TODAY, watchlist=(None if db_down == "watchlist" else list(watchlist)),
            scanner_go_tickers=list(scanner_go),
            ctx=ctx if ctx is not None else _ctx(), entry_context=FLAT_CTX)
    return payload, save_mock, enter_calls


# ═════════════ 11. the population ═════════════
def _population_cards():
    return {
        "ENT": _enter_card("ENT"),
        "NAT": near_card("NAT", None),                         # a natural "approaching the zone"
        "WAT": {**near_card("WAT"), "action": "WATCH"},
        "OWN": held_card("OWN"),                               # owned
        "SOLD": held_card("SOLD"),                             # sold today
        "PROT": held_card("PROT"),                             # under today's protective call
        "GOGO": held_card("GOGO"),                             # a scanner-Go pick
        "G42": held_card("G42", "deterioration", chart_hold={"clear_price": 88.0}),
        "MAC": held_card("MAC", "macro", score=80.0),
        "STR": held_card("STR", "stretch", score=60.0),
        "ABS": held_card("ABS", "tone_unread", score=None),
        "FIT": near_card("FIT", "fit_unknown", score=65.0),
        "SEC": near_card("SEC", "sector", score=75.0),
    }


def test_the_held_ready_list_is_the_held_not_owned_not_sold_not_protective_not_go_names_once_each():
    cards = _population_cards()
    p, _s, _c = run(cards, held=["OWN"], sold=["SOLD"], protective=["PROT"], scanner_go=["GOGO"])
    got = [c["ticker"] for c in p["held_ready"]]
    assert sorted(got) == ["ABS", "FIT", "G42", "MAC", "SEC", "STR"]
    assert len(got) == len(set(got))
    # the cards themselves, not copies
    by = {c["ticker"]: c for c in p["held_ready"]}
    assert all(by[t] is cards[t] for t in by)
    assert p["unbuilt"] == []


def test_ready_and_natural_cards_never_enter_the_held_list():
    p, _s, _c = run({"ENT": _enter_card("ENT"), "NAT": near_card("NAT", None),
                     "NAT2": near_card("NAT2", "entry_stretch")})
    assert p["held_ready"] == []
    assert p["unbuilt"] == []


def test_a_duplicate_watchlist_name_is_listed_once():
    p, _s, _c = run({"MAC": held_card("MAC", "macro")}, watchlist=["MAC", "MAC"])
    assert [c["ticker"] for c in p["held_ready"]] == ["MAC"]


# ═════════════ 12. None when it could not be known ═════════════
@pytest.mark.parametrize("kw", [dict(exit_signals="fail"), dict(loads_trades="fail"), dict(prior="fail")],
                         ids=["protective_read_failed", "sold_today_unread", "prior_read_failed"])
def test_held_ready_and_unbuilt_are_none_when_a_suppressing_read_failed(kw):
    p, _s, _c = run({"MAC": held_card("MAC", "macro")}, **kw)
    assert p["held_ready"] is None and p["unbuilt"] is None


def test_an_empty_watchlist_is_checked_and_none_listed():
    p, _s, _c = run({}, watchlist=[])
    assert p["held_ready"] == [] and p["unbuilt"] == []


@pytest.mark.parametrize("down", ["watchlist", "holdings"])
def test_a_db_outage_is_none_never_empty(down):
    p, _s, _c = run({"MAC": held_card("MAC", "macro")}, db_down=down)
    assert p["reason"] == "db_unavailable"
    assert p["held_ready"] is None and p["unbuilt"] is None


def test_a_build_error_in_the_listing_is_none_and_is_reported(monkeypatch):
    from stock_analyzer import watchlist_card_call

    def boom(card):
        raise RuntimeError("list boom")
    monkeypatch.setattr(watchlist_card_call, "is_held_card", boom)
    p, _s, _c = run({"MAC": held_card("MAC", "macro")})
    assert p["held_ready"] is None and p["unbuilt"] is None
    assert any("held-ready list failed" in e for e in p["errors"])


# ═════════════ 13. the names that could not be built ═════════════
def test_a_bundle_load_failure_a_card_build_failure_and_a_data_unavailable_card_are_unbuilt():
    cards = {"BUN": held_card("BUN"), "BLD": held_card("BLD"),
             "DAT": {**near_card("DAT"), "action": "DATA_UNAVAILABLE"},
             "MAC": held_card("MAC", "macro"), "OWNB": held_card("OWNB")}
    p, _s, _c = run(cards, bundle_raises=["BUN"], build_raises=["BLD"], held=["OWNB"])
    assert [c["ticker"] for c in p["held_ready"]] == ["MAC"]
    assert p["unbuilt"] == ["BLD", "BUN", "DAT"]
    assert any("bundle load failed" in e for e in p["errors"])
    assert any("recommendation build failed" in e for e in p["errors"])


def test_an_unbuilt_name_that_is_owned_sold_protective_or_go_is_not_listed():
    names = ["OWN", "SOLD", "PROT", "GOGO", "FREE"]
    p, _s, _c = run({t: held_card(t) for t in names}, held=["OWN"], sold=["SOLD"],
                    protective=["PROT"], scanner_go=["GOGO"], bundle_raises=names)
    assert p["unbuilt"] == ["FREE"] and p["held_ready"] == []


# ═════════════ 14. nothing else changes ═════════════
_PINNED = ("entries", "still_ready", "gate_ledger_rows", "chart_held", "chart_young", "checks_held",
           "stretch_held", "group_held", "price_held", "price_unchecked", "trend_held",
           "scanner_go_ready", "n_ready_new", "entries_unchecked", "enter_now_capture_error", "fit_state", "entry_run", "prior_not_called")


def test_held_cards_change_no_entry_capture_still_ready_or_ledger_row():
    base = {"ENT": _sized_enter_card("ENT"), "ENT2": _sized_enter_card("ENT2")}
    with_held = {**base, "MAC": held_card("MAC", "macro"), "ABS": held_card("ABS", "tone_unread"),
                 "FIT": near_card("FIT", "fit_unknown")}
    # fit_unknown lands in `checks_held`, and a held card's G-28/G-29 kinds in the ledger: the held
    # cards below are the kind that write neither, so every pinned key must be equal
    with_held["MAC"] = held_card("MAC", "news")
    with_held["ABS"] = held_card("ABS", "check_failed")
    with_held.pop("FIT")
    a, save_a, enter_a = run(base, held=[])
    b, save_b, enter_b = run(with_held, held=[])
    for k in _PINNED:
        assert b.get(k) == a.get(k), k
    assert sorted(b["room_bundles"]) == sorted(a["room_bundles"]) == ["ENT", "ENT2"]   # frames: keys only
    assert [c["ticker"] for c in b["entries"]] == ["ENT", "ENT2"]
    assert enter_a == enter_b == [["ENT", "ENT2"]]
    rows_a = save_a.call_args[0][0] if save_a.called else None
    rows_b = save_b.call_args[0][0] if save_b.called else None
    assert rows_a == rows_b and rows_a
    assert a["held_ready"] == [] and [c["ticker"] for c in b["held_ready"]] == ["MAC", "ABS"]


def test_the_new_keys_never_reuse_an_existing_log_key():
    p, _s, _c = run({"MAC": held_card("MAC", "macro")})
    assert "chart_held" in p and p["chart_held"] == []          # the own-chart log list is untouched
    assert p["held_ready"] is not p["chart_held"]

"""PickZoneGuardEmailOnly (owner 2026-12-28, option E): `pick_order` is the one place the top Grow
pick's buy price is stated; the morning email's top card and the 11:30 pull-back card print it.

Sections: the helper's boundaries, its exact text, the `money=` formatter (Hide values on Home), the
parity with `morning_email._share_cost`, the morning email render (no guard line; exhausted /
leverage-held picks print no order line), the Watchlist card's one buy line (the follow-on, owner Q6),
the 11:30 card, and the source pins on notify.py.
"""
import ast
import inspect
import itertools
import math
import textwrap
from datetime import date, datetime

import pytest

from stock_analyzer import morning_email, notify, pick_order
from stock_analyzer.pick_order import MORNING, PULLBACK, day_of, order_line, order_text
from stock_analyzer.targets import entry_zone

LO, HI = entry_zone(100, 50)[0], entry_zone(100, 50)[1]       # through the real zone function
DAY = date(2026, 12, 28)                                       # a Monday


def _sz(**kw):
    base = {"shares": 10, "entry_lo": 100.0, "entry_hi": 105.0, "total_cost": 1020.0,
            "stop": 95.0, "port_pct": 2.0}
    base.update(kw)
    return {k: v for k, v in base.items() if v is not _DROP}


_DROP = object()


# ═════════════════════════ order_line boundaries ═════════════════════════

@pytest.mark.parametrize("bad", [None, 0, 0.5, True, False, _DROP, "10", float("nan"), -3])
@pytest.mark.parametrize("mode", [MORNING, PULLBACK])
def test_shares_must_be_a_real_number_of_at_least_one(bad, mode):
    assert order_line(_sz(shares=bad), mode=mode) is None


@pytest.mark.parametrize("bad", [None, float("nan"), float("inf"), 0, -1, "105", _DROP, True])
@pytest.mark.parametrize("mode", [MORNING, PULLBACK])
def test_entry_hi_must_be_a_finite_positive_number(bad, mode):
    assert order_line(_sz(entry_hi=bad), mode=mode) is None


@pytest.mark.parametrize("bad", [None, float("nan"), -float("inf"), 0, -1, "100", _DROP])
@pytest.mark.parametrize("mode", [MORNING, PULLBACK])
def test_entry_lo_must_be_a_finite_positive_number(bad, mode):
    assert order_line(_sz(entry_lo=bad), mode=mode) is None


def test_lo_above_hi_is_none_and_lo_equal_hi_is_fine():
    assert order_line(_sz(entry_lo=106.0), mode=MORNING) is None
    assert order_line(_sz(entry_lo=102.0, entry_hi=102.0), mode=MORNING) is not None


def test_a_non_dict_sizing_a_marker_and_a_bad_mode_are_none():
    for s in (None, [], "x", {}, {"ceiling_infeasible": True, "entry_lo": 1.0, "entry_hi": 2.0}):
        assert order_line(s, mode=MORNING) is None and order_line(s, mode=PULLBACK) is None
    assert order_line(_sz(), mode="evening") is None
    assert order_line(_sz(), mode=None) is None


def test_shares_are_floored_to_an_int():
    assert order_line(_sz(shares=10.9, total_cost=1020.0), mode=MORNING)["shares"] == 10


def test_morning_price_outside_the_band_or_missing_is_none():
    # the sizing's own price is total_cost / shares (the sizing carries no price key)
    assert order_line(_sz(total_cost=990.0), mode=MORNING) is None        # 99.0 < lo
    assert order_line(_sz(total_cost=1060.0), mode=MORNING) is None       # 106.0 > hi
    assert order_line(_sz(total_cost=_DROP), mode=MORNING) is None        # no price: fail closed
    assert order_line(_sz(total_cost=None), mode=MORNING) is None
    assert order_line(_sz(total_cost=float("nan")), mode=MORNING) is None
    assert order_line(_sz(total_cost=0), mode=MORNING) is None


def test_morning_price_exactly_at_lo_and_at_hi_is_a_line():
    assert order_line(_sz(total_cost=1000.0), mode=MORNING) is not None   # 100.0 == lo
    assert order_line(_sz(total_cost=1050.0), mode=MORNING) is not None   # 105.0 == hi
    assert order_line(_sz(total_cost=1000.0 - 0.05), mode=MORNING) is not None   # a cent's slack
    assert order_line(_sz(total_cost=1050.0 + 0.5), mode=MORNING) is None


def test_pullback_needs_a_stop_and_has_no_band_check():
    assert order_line(_sz(stop=None), mode=PULLBACK) is None
    assert order_line(_sz(stop=_DROP), mode=PULLBACK) is None
    assert order_line(_sz(stop=0), mode=PULLBACK) is None
    assert order_line(_sz(stop=float("nan")), mode=PULLBACK) is None
    below = order_line(_sz(total_cost=970.0), mode=PULLBACK)               # price 97 < lo: a line
    assert below is not None and below["hi"] == 105.0
    assert order_line(_sz(total_cost=_DROP), mode=PULLBACK) is not None     # cost is optional here
    assert order_line(_sz(stop=105.0), mode=PULLBACK) is None               # a stop at the limit
    assert order_line(_sz(stop=110.0), mode=PULLBACK) is None


def test_pullback_stop_override_wins_over_the_sizing_stop():
    line = order_line(_sz(stop=95.0), mode=PULLBACK, stop=97.5)
    assert line["stop"] == 97.5
    assert order_line(_sz(stop=_DROP), mode=PULLBACK, stop=97.5)["stop"] == 97.5


def test_morning_stop_is_optional():
    line = order_line(_sz(stop=_DROP), mode=MORNING)
    assert line is not None and line["stop"] is None
    assert order_line(_sz(stop=-4), mode=MORNING)["stop"] is None


def test_cost_and_port_pct_are_optional_and_finite_only():
    line = order_line(_sz(port_pct=float("inf")), mode=MORNING)
    assert line["port_pct"] is None and line["cost"] == 1020.0
    assert order_line(_sz(port_pct=_DROP), mode=PULLBACK, stop=95.0)["port_pct"] is None
    assert order_line(_sz(total_cost=_DROP), mode=PULLBACK)["cost"] is None


def test_the_limit_is_the_zone_function_s_high_exactly_and_the_band_is_never_rederived():
    lo, hi = entry_zone(100, 50)
    line = order_line(_sz(entry_lo=lo, entry_hi=hi, total_cost=1000.0), mode=MORNING)
    assert line["hi"] == hi == entry_zone(100, 50)[1] and line["lo"] == lo
    odd = order_line(_sz(entry_lo=100.123, entry_hi=105.987, total_cost=1010.0), mode=MORNING)
    assert (odd["lo"], odd["hi"]) == (100.123, 105.987)


def test_the_result_has_exactly_the_documented_keys():
    line = order_line(_sz(), mode=MORNING)
    assert set(line) == {"shares", "lo", "hi", "stop", "cost", "port_pct", "mode"}
    assert line == {"shares": 10, "lo": 100.0, "hi": 105.0, "stop": 95.0, "cost": 1020.0,
                    "port_pct": 2.0, "mode": MORNING}


# ═════════════════════════ order_text ═════════════════════════

def test_morning_text_exact():
    assert order_text(order_line(_sz(), mode=MORNING), day=DAY) == (
        "Buy today (Mon 12-28): ~10 shares between $100.00 and $105.00 "
        "(~$1,020, 2.0% of book) · stop $95.00")


def test_pullback_text_exact():
    line = order_line(_sz(entry_lo=100.0, entry_hi=101.0, total_cost=970.0), mode=PULLBACK)
    assert order_text(line, day=DAY) == (
        "Buy today (Mon 12-28): ~10 shares at $101.00 or less, while above the $95.00 stop "
        "(~$970, 2.0% of book)")


def test_the_day_clause_is_left_out_without_a_date_and_one_share_reads_singular():
    line = order_line(_sz(shares=1, total_cost=102.0), mode=MORNING)
    for d in (None, "2026-12-28", 5):
        assert order_text(line, day=d).startswith("Buy today: ~1 share between")
    assert order_text(line).startswith("Buy today: ")
    assert order_text(line, day=datetime(2026, 12, 28, 9, 45)).startswith("Buy today (Mon 12-28):")


def test_cost_parens_and_stop_clause_are_dropped_when_missing():
    t = order_text(order_line(_sz(total_cost=_DROP, stop=_DROP), mode=PULLBACK, stop=95.0), day=DAY)
    assert t == ("Buy today (Mon 12-28): ~10 shares at $105.00 or less, while above the $95.00 stop")
    m = order_text(order_line(_sz(port_pct=_DROP, stop=_DROP), mode=MORNING), day=DAY)
    assert m == "Buy today (Mon 12-28): ~10 shares between $100.00 and $105.00 (~$1,020)"


_TEXT_CASES = [
    (dict(), MORNING, None),
    (dict(shares=1, total_cost=102.0), MORNING, None),
    (dict(port_pct=_DROP), MORNING, None),
    (dict(total_cost=_DROP, stop=_DROP), PULLBACK, 95.0),
    (dict(entry_lo=100.0, entry_hi=101.0, total_cost=970.0), PULLBACK, None),
    (dict(stop=_DROP), MORNING, None),
]


@pytest.mark.parametrize("kw,mode,stop", _TEXT_CASES)
def test_money_none_and_the_default_formatter_leave_the_text_byte_identical(kw, mode, stop):
    line = order_line(_sz(**kw), mode=mode, stop=stop)
    base = order_text(line, day=DAY)
    assert base is not None
    assert order_text(line, day=DAY, money=None) == base
    assert order_text(line, day=DAY, money=lambda d: f"${d:,.0f}") == base
    assert order_text(line, day=DAY, money="not callable") == base
    assert order_text(line, day=DAY, approx="~") == base


@pytest.mark.parametrize("kw,mode,stop", _TEXT_CASES)
def test_the_approx_sign_replaces_every_tilde_for_a_markdown_sink(kw, mode, stop):
    # 🏠 Home prints through markdown, where two "~" pair up as strikethrough (docs/queue.md #31)
    line = order_line(_sz(**kw), mode=mode, stop=stop)
    md = order_text(line, day=DAY, approx="≈")
    assert "~" not in md and md == order_text(line, day=DAY).replace("~", "≈")


def test_a_mask_formatter_hides_only_the_cost():
    mask = "\u2022\u2022\u2022\u2022\u2022\u2022"
    t = order_text(order_line(_sz(), mode=MORNING), day=DAY, money=lambda d: mask)
    assert t == ("Buy today (Mon 12-28): ~10 shares between $100.00 and $105.00 "
                 f"(~{mask}, 2.0% of book) · stop $95.00")
    assert "$1,020" not in t
    p = order_text(order_line(_sz(entry_lo=100.0, entry_hi=101.0, total_cost=970.0), mode=PULLBACK),
                   day=DAY, money=lambda d: mask)
    assert f"(~{mask}, 2.0% of book)" in p and "$101.00 or less" in p and "$95.00 stop" in p


def _boom(d):
    raise ValueError("boom")


@pytest.mark.parametrize("bad", [_boom, lambda d: None, lambda d: 5, lambda d: b"x"])
def test_a_raising_or_non_string_formatter_leaves_the_cost_out_and_never_raises(bad):
    t = order_text(order_line(_sz(), mode=MORNING), day=DAY, money=bad)
    assert t == ("Buy today (Mon 12-28): ~10 shares between $100.00 and $105.00 "
                 "(2.0% of book) · stop $95.00")
    t2 = order_text(order_line(_sz(port_pct=_DROP), mode=MORNING), day=DAY, money=bad)
    assert t2 == "Buy today (Mon 12-28): ~10 shares between $100.00 and $105.00 · stop $95.00"


def test_the_formatter_is_never_called_without_a_cost():
    calls = []
    line = order_line(_sz(total_cost=_DROP), mode=PULLBACK)
    t = order_text(line, day=DAY, money=lambda d: calls.append(d) or "X")
    assert calls == [] and "(" not in t.split(":", 1)[1]


def test_none_line_and_a_garbage_line_give_none():
    assert order_text(None, day=DAY) is None
    assert order_text({}, day=DAY) is None
    assert order_text({"mode": "x", "shares": 1}, day=DAY) is None
    assert order_text({"mode": PULLBACK, "shares": 1, "hi": 5.0, "stop": None}, day=DAY) is None


def test_day_of_reads_the_et_day_without_converting():
    assert day_of("2026-12-28") == DAY
    assert day_of("2026-12-28T09:45:10-05:00") == DAY
    assert day_of("2026-01-15 08:00:00") == date(2026, 1, 15)
    assert day_of(datetime(2026, 12, 28, 23, 59)) == DAY
    assert day_of(DAY) == DAY
    for bad in (None, "t", "", 5, "12/28/2026"):
        assert day_of(bad) is None


def _grid():
    prices = (None, 98.0, 100.0, 102.0, 105.0, 106.0)
    for shares, lo, hi, price, stop in itertools.product(
            (None, 0, 0.5, 1, 7), (None, 100.0, float("nan")), (None, 105.0, 99.0, float("inf")),
            prices, (None, 95.0)):
        sz = {"shares": shares, "entry_lo": lo, "entry_hi": hi, "stop": stop}
        if price is not None and shares:
            sz["total_cost"] = round(shares * price, 2)
        yield sz


def test_invariant_no_text_has_or_less_without_a_floor_and_every_morning_text_has_between():
    n_lines = 0
    for sz in _grid():
        for mode in (MORNING, PULLBACK):
            for stop in (None, 95.0):
                t = order_text(order_line(sz, mode=mode, stop=stop), day=DAY)
                if t is None:
                    continue
                n_lines += 1
                if "or less" in t:
                    assert "while above" in t and "stop" in t, t
                if mode == MORNING:
                    assert "between $" in t and "or less" not in t, t
                assert "<" not in t and "&" not in t, t          # plain text, each sink escapes
    assert n_lines > 20                                           # the grid actually reaches lines


def test_parity_grid_the_preview_and_subject_follow_the_card_s_decision():
    seen = {True: 0, False: 0}
    for sz in _grid():
        card_prints = order_line(sz, mode=MORNING) is not None
        preview_shares = morning_email._share_cost({"sizing": sz}, True)[0]
        assert bool(preview_shares) == card_prints, sz
        seen[card_prints] += 1
        if card_prints:
            assert preview_shares == sz["shares"]
    assert seen[True] and seen[False]


def test_share_cost_reads_the_order_line_for_a_watchlist_card_too():
    # follow-on (owner Q6): the Watchlist card prints a size only through its order line
    sz = {"shares": 4, "total_cost": 400.0}                 # no band: the card prints no size
    assert morning_email._share_cost({"sizing": sz}, False) == (None, None)
    assert morning_email._share_cost({"sizing": _sz()}, False) == (10, 1020.0)
    assert morning_email._share_cost({"sizing": {}}, False) == (None, None)
    assert morning_email._share_cost({"sizing": _sz()}, True) == (10, 1020.0)
    assert morning_email._share_cost({"sizing": _sz(entry_hi=None)}, True) == (None, None)
    assert morning_email._share_cost({"sizing": _sz(total_cost=1100.0)}, True) == (None, None)


def test_buy_rows_and_sizes_shown_follow_the_pick_s_order_line():
    stale = {"ticker": "AAA", "sizing": _sz(total_cost=1100.0)}      # price 110 outside [100, 105]
    assert morning_email.buy_rows(stale, []) == [("AAA", None, None)]
    assert morning_email.sizes_shown(stale, []) is False
    ok = {"ticker": "AAA", "sizing": _sz()}
    assert morning_email.sizes_shown(ok, []) is True


# ═════════════════════════ the morning email render ═════════════════════════

T = "2026-12-28T09:45:10-05:00"
PICK = {"ticker": "AAA", "composite_score": 75.0, "score": 80.0, "sector": "Tech",
        "thesis": "Strong momentum", "sizing": _sz(), "entry_rr": {"state": "ok", "rr": 2.5}}
OTHER = dict(PICK, ticker="CCC", composite_score=70.0, sector="Energy")
ENT = {"ticker": "WLB", "score": 70.0, "price": 100.0, "rr": 2.5, "stop": 94.0,
       "entry_lo": 99.0, "entry_hi": 101.0,
       "sizing": {"shares": 4, "total_cost": 400.0, "portfolio_value": 10000.0}}
ONE_LINE = ("→ Buy today (Mon 12-28): ~10 shares between $100.00 and $105.00 "
            "(~$1,020, 2.0% of book) · stop $95.00")


def _html(pick=PICK, **kw):
    return notify.render_daily_action_email(pick, [], kw.pop("others", []), T, **kw)[1]


def _layouts():
    return {
        "legacy": _html(others=[OTHER]),
        "pick_only": _html(watchlist_state="ok", watchlist_entries=[], still_ready=[]),
        "one_email": _html(watchlist_state="ok", watchlist_entries=[ENT], others=[OTHER],
                           still_ready=[{"ticker": "ETN"}]),
        "watchlist_only": _html(None, watchlist_state="ok", watchlist_entries=[ENT],
                                still_ready=[]),
        "render_crashed": _html(watchlist_state="render_crashed", watchlist_entries=[],
                                still_ready=None, unchecked_names=["HUBB"],
                                unchecked_budget_counts=True),
    }


@pytest.mark.parametrize("name", ["legacy", "pick_only", "one_email", "watchlist_only",
                                  "render_crashed"])
def test_no_live_morning_layout_has_the_guard_line(name):
    html = _layouts()[name]
    assert "Only act if" not in html and "still inside" not in html and "or less" not in html


@pytest.mark.parametrize("name", ["legacy", "pick_only", "one_email", "render_crashed"])
def test_a_sized_pick_card_states_the_order_once_and_dated(name):
    html = _layouts()[name]
    assert html.count("between $") == 1 and html.count(ONE_LINE) == 1, name
    assert "⚠️" not in html[html.index("TOP SCAN PICK"):html.index("Strong momentum")]


def test_the_order_line_sits_in_the_pick_card_before_the_thesis():
    html = _layouts()["legacy"]
    assert html.index("TOP SCAN PICK") < html.index(ONE_LINE) < html.index("Strong momentum")


def test_the_watchlist_only_day_has_no_order_line_at_all():
    assert "between $" not in _layouts()["watchlist_only"]
    assert "→ Buy" not in _layouts()["watchlist_only"]


@pytest.mark.parametrize("held", [
    {"budget_exhausted": True},
    {"budget_leverage_held": True, "budget_exhausted": True, "budget_reason": "leverage"},
    {"ceiling_infeasible": True},
])
def test_an_exhausted_or_leverage_held_pick_prints_no_buy_line_and_keeps_its_hold_note(held):
    sz = {"entry_lo": 100.0, "entry_hi": 105.0, "stop": 95.0, **held}       # band kept, no shares
    html = _html(dict(PICK, sizing=sz), budget={"state": "ok", "pct_used": 100.0,
                                                "used_logged": 0, "used_allocated": 0,
                                                "used_list": 1020, "left": 0})
    assert "→ Buy" not in html and "between $" not in html and "stop $95.00" not in html
    assert "$100.00" not in html and "$105.00" not in html


def test_a_stale_scan_sizing_with_the_price_outside_the_band_prints_no_order_line():
    html = _html(dict(PICK, sizing=_sz(total_cost=1100.0)))                 # price 110 > hi
    assert "→ Buy" not in html and "between $" not in html and "stop $95.00" not in html


def test_the_email_date_comes_from_built_at():
    html = notify.render_daily_action_email(PICK, [], [], "2026-12-29T09:45:00")[1]
    assert "Buy today (Tue 12-29):" in html
    undated = notify.render_daily_action_email(PICK, [], [], "t")[1]
    assert "→ Buy today: ~10 shares between $100.00 and $105.00" in undated


def test_a_hostile_looking_value_cannot_reach_the_order_line_unescaped():
    html = _html(dict(PICK, ticker="<i>x"))
    assert "<i>x" not in html


# ═════════════════════════ the Watchlist card's one buy line (follow-on, owner Q6) ═════════════════════════

WSZ = {"shares": 4, "total_cost": 400.0, "stop": 94.0, "port_pct": 4.0, "entry_lo": 99.0,
       "entry_hi": 101.0, "portfolio_value": 10000.0}
WENT = dict(ENT, sizing=WSZ, economics={"risk_per_share": 6.0, "risk_pct": 6.0},
            net_capital=10000.0, capital_basis="levered", rr_target_note="Base target")
WLINE = "→ Buy today (Mon 12-28): ~4 shares between $99.00 and $101.00 (~$400, 4.0% of book) · stop $94.00"


def _wl_card(e, built_at=T, budget=None):
    return notify._watchlist_card_html(e, budget, None, built_at=built_at)


def test_a_sized_watchlist_card_states_the_one_dated_buy_line_with_rr_and_no_separate_zone():
    card = _wl_card(WENT)
    assert card.count(WLINE) == 1 and card.count("between $") == 1
    assert "entry $" not in card and "Suggested size" not in card and "stop $94.00" in card
    assert card.count("stop $94.00") == 1                               # only inside the one line
    assert "R:R 2.5:1" in card and "Base target" in card
    assert "Risking ~$24" in card                                       # what the capital line refers to
    assert card.index(WLINE) < card.index("R:R 2.5:1")


def test_the_watchlist_card_is_dated_from_built_at_and_undated_without_it():
    assert "→ Buy today (Tue 12-29): ~4 shares" in _wl_card(WENT, built_at="2026-12-29T09:45:00")
    assert "→ Buy today: ~4 shares between $99.00 and $101.00" in _wl_card(WENT, built_at=None)


@pytest.mark.parametrize("held", [
    {"budget_exhausted": True},
    {"budget_leverage_held": True, "budget_exhausted": True, "budget_reason": "leverage"},
    {"ceiling_infeasible": True},
    {},
])
def test_an_exhausted_or_held_or_unsized_watchlist_card_prints_no_band_and_no_stop(held):
    sz = {"entry_lo": 99.0, "entry_hi": 101.0, "stop": 94.0, **held}      # band kept, no shares
    card = _wl_card(dict(WENT, sizing=sz), budget={"state": "ok", "pct_used": 100.0, "left": 0})
    assert "between $" not in card and "entry $" not in card and "→ Buy" not in card
    assert "$99.00" not in card and "$101.00" not in card and "stop $94.00" not in card
    assert "R:R 2.5:1" in card                                           # R:R keeps its own line


def test_an_exhausted_watchlist_card_keeps_its_budget_note():
    from stock_analyzer import daily_budget
    sz = daily_budget.apply_to_sizing(dict(WSZ), {"status": "budget_exhausted"})
    card = _wl_card(dict(WENT, sizing=sz), budget={"state": "ok", "pct_used": 100.0, "left": 0})
    assert "between $" not in card and "entry $" not in card
    assert "Suggested size" not in card and len(card) > len(_wl_card(dict(WENT, sizing={})))


def test_a_sized_card_whose_price_is_outside_its_band_prints_no_size_at_all():
    # no honest order line: no band, no stop, no size, no risk; `morning_email._share_cost` reads
    # the same order line, so the preview and the subject say "(no size)" too
    went = dict(WENT, sizing=dict(WSZ, total_cost=440.0))                  # price 110 > hi
    card = _wl_card(went)
    assert "between $" not in card and "entry $" not in card and "→ Buy" not in card
    assert "Suggested size" not in card and "4 shares" not in card and "stop $94.00" not in card
    assert "Risking" not in card
    assert morning_email.buy_rows(None, [went]) == [(went["ticker"].upper(), None, None)]


def test_the_watchlist_buy_line_escapes_and_a_hostile_ticker_never_reaches_it():
    card = _wl_card(dict(WENT, ticker="<i>x"))
    assert "<i>x" not in card and "&lt;i&gt;x" in card
    html = notify.render_daily_action_email(
        None, [], [], T, watchlist_state="ok", watchlist_entries=[dict(WENT, ticker="<b>Z")],
        still_ready=[])[1]
    assert "<b>Z" not in html and html.count("between $") == 1


def test_the_morning_email_dates_the_watchlist_buy_line_from_built_at():
    html = notify.render_daily_action_email(
        PICK, [], [], T, watchlist_state="ok", watchlist_entries=[WENT], still_ready=[])[1]
    assert html.count(WLINE) == 1 and html.count(ONE_LINE) == 1
    assert "entry $" not in html


# ═════════════════════════ the 11:30 pull-back card ═════════════════════════

def _intra(**kw):
    e = {"ticker": "AAA", "composite_score": 75.0, "sector": "Tech", "intraday_drop_pct": -3.0,
         "current_price": 97.0, "open_price": 100.0, "stop": 95.0, "stop_distance_pct": 2.1,
         "sizing": _sz(entry_lo=100.0, entry_hi=101.0, total_cost=970.0)}
    e.update(kw)
    return e


def _intra_html(*entries, **kw):
    return notify.render_intraday_entry_email(list(entries), -0.5, "2026-12-28", **kw)[1]


def test_a_pick_at_97_with_a_100_to_101_band_is_emailed_with_the_hi_cap_and_the_stop_floor():
    html = _intra_html(_intra())
    assert ("→</b> Buy today (Mon 12-28): ~10 shares at $101.00 or less, while above the "
            "$95.00 stop (~$970, 2.0% of book)") in html
    assert html.count("or less") == 1


def test_the_pullback_card_drops_the_zone_the_verify_line_and_the_advisory_footer():
    html = _intra_html(_intra())
    for gone in ("original zone", "Original morning entry zone", "verify live", "Verify the",
                 "Advisory only", "Price moves fast", "SIZE:", "may be minutes old"):
        assert gone not in html, gone
    assert "stop $95.00 (2.1% below now)" in html                  # the stop bit stays
    assert "These names passed today&#x27;s buy checks" in html or \
        "These names passed today's buy checks" in html
    assert "The intraday dip may offer a better entry price than the morning scan's open." in html


def test_the_pullback_card_prints_no_size_line_without_an_order_line():
    for sz in ({}, {"budget_exhausted": True, "entry_lo": 100.0, "entry_hi": 101.0},
               _sz(entry_hi=None)):
        html = _intra_html(_intra(sizing=sz))
        assert "or less" not in html and "Buy today" not in html and "shares" not in html
    no_stop = _intra_html(_intra(stop=None, sizing=_sz(stop=None, entry_lo=100.0, entry_hi=101.0)))
    assert "or less" not in no_stop and "Buy today" not in no_stop


def test_the_pullback_card_uses_the_check_s_own_stop_not_the_sizing_one():
    html = _intra_html(_intra(stop=97.5, stop_distance_pct=0.5))
    assert "while above the $97.50 stop" in html and "$95.00 stop" not in html


# ═════════════════════════ source pins ═════════════════════════

def _calls_of(fn, attr):
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    return [n for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and isinstance(n.func.value, ast.Name) and n.func.value.id == "pick_order"
            and n.func.attr == attr]


def test_both_live_pick_cards_call_the_one_helper_in_the_right_mode():
    for fn, mode in ((notify.render_daily_action_email, "MORNING"),
                     (notify.render_intraday_entry_email, "PULLBACK")):
        assert _calls_of(fn, "order_text"), fn.__name__
        lines = _calls_of(fn, "order_line")
        assert lines, fn.__name__
        modes = [k.value.attr for c in lines for k in c.keywords
                 if k.arg == "mode" and isinstance(k.value, ast.Attribute)]
        assert modes == [mode], (fn.__name__, modes)


def test_the_watchlist_card_calls_the_one_helper_in_morning_mode():
    for fn in (notify._watchlist_card_html,):
        assert _calls_of(fn, "order_text"), fn.__name__
        modes = [k.value.attr for c in _calls_of(fn, "order_line") for k in c.keywords
                 if k.arg == "mode" and isinstance(k.value, ast.Attribute)]
        assert modes == ["MORNING"], modes
    src = inspect.getsource(notify._watchlist_card_html)
    assert 'f"entry $' not in src and "entry ${" not in src          # no card-level entry band


def test_no_live_notify_render_still_builds_the_guard_or_a_zone_line():
    live = (notify.render_daily_action_email, notify.render_intraday_entry_email,
            notify._watchlist_card_html)
    for fn in live:
        src = inspect.getsource(fn)
        for gone in ("Only act if", "still inside", "original zone", "verify live",
                     "Original morning entry zone", "Price moves fast"):
            assert gone not in src, (fn.__name__, gone)
    # the module-level text outside the two dead standalone renders is clean too
    for name in ("_sizing_cap_note", "_budget_banner", "_rr_line_html"):
        assert "Only act if" not in inspect.getsource(getattr(notify, name))


def test_the_helper_module_is_pure():
    src = inspect.getsource(pick_order)
    assert "import streamlit" not in src and "import requests" not in src
    assert "datetime.now" not in src and "today(" not in src and "utcnow" not in src
    assert math.isfinite(pick_order._PRICE_SLACK) and pick_order._PRICE_SLACK < 0.05

"""ClusterWeightUncapped C5d: the group line states what sizes buys into the group and today's room.

Spec: docs/plans/c5-group-sector-room-spec.md "C5d design" + "C5d adversarial pass" (B1-B3 win where
they differ) + the owner's 2026-12-25 answers (OQ-A: no line on an uncut 25-35% card; the
`sector_elevated_warning` captions are deleted).

  A  the exact strings per view (none / room), the four bodies, extras, rider
  B  boundaries of the room numbers and of the tolerance
  C  every "no number" cause reads as the plain line
  D  time context: weekend, holiday, after close, DST, a Friday cache read on Saturday
  E  agreement with a real `cap_room.Ledger` (incl. a `group_worst` stamp that bridges a held
     component) and a trend-held `budget_view.postpass` (no bucket, so no number)
  F  AST / source: both callers, the publish-before-read order, the OQ2 deletions, the User Guide

No app.py import: AST / text only. Tests read only suite inputs.
"""
from __future__ import annotations

import ast
import datetime
import pathlib

import pandas as pd
import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import cap_room
from stock_analyzer import cluster_watch as cw
from stock_analyzer import hold_reasons as hr
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP_PY = _ROOT / "app.py"

HEAD = "🕸 Correlated-group cap:"
TAIL = (" No group trim: the app sells on stops, Sell calls and the sector and single-name caps, "
        "not on group weight.")
PRE = (f"{HEAD} ANT, CRWD, OKTA move together and are 31.8% of your holdings "
       "(linked as of the Fri Dec 18 close; weights at today's prices), under your 35% group cap. "
       "No add to these three is held for group weight today; any size Grow Today gives one of "
       "them, and any size Grow Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email gives a new buy that moves with them, keeps "
       "the group at or under 35% after the trade; a new buy is held when the holdings it moves "
       "with together reach 35%, or when its link to them can't be measured.")
PLAIN = PRE + TAIL
TOP = ["ANT", "CRWD", "OKTA"]
WED = datetime.date(2026, 12, 23)


def _read(top=TOP, lo=31.8, extra=()):
    comps = [{"tickers": list(top), "lo": lo}] + [dict(c) for c in extra]
    return {"state": "ok", "as_of": "2026-12-18", "need": 20, "cap": 35.0, "components": comps,
            "groups": [i for i, c in enumerate(comps) if len(c["tickers"]) >= 2], "unmeasured": []}


def _grp(members, left, committed, worst=False):
    return {"label": ", ".join(members), "members": list(members), "used_pct": 30.0,
            "committed_pct": committed, "left_pct": left, "worst": worst}


def _budget(groups, day="2026-12-23", state="ok", rooms=True):
    r = {"state": "ok", "reason": None, "groups": list(groups), "sectors": []} if rooms else None
    return {"state": state, "day": day, "rooms": r}


def _line(budget, today=WED, read=None):
    return cw.group_line(read or _read(), budget=budget, today=today)


# ── A: exact strings ────────────────────────────────────────────────────────────────────────────
def test_without_a_budget_the_under_cap_line_is_the_plain_sizing_rule():
    assert cw.group_line(_read()) == PLAIN
    assert cw.group_line(_read(), budget=None, today=WED) == PLAIN
    assert cw.group_line(_read(), budget=_budget([]), today=WED) == PLAIN     # no bucket today


def test_room_after_todays_buys():
    b = _budget([_grp(TOP, 3.0, 2.0)])
    assert _line(b) == PRE + (" After today's emailed buys and the buys 🏠 Home sizes, the group cap limits a further "
                              "buy into the group to 3.0% of your holdings today.") + TAIL


def test_room_with_nothing_committed_yet():
    b = _budget([_grp(TOP, 3.0, 0.0)])
    assert _line(b) == PRE + (" The group cap limits a buy into the group to 3.0% of your holdings "
                              "today.") + TAIL


def test_room_all_used_by_todays_buys():
    b = _budget([_grp(TOP, 0.0, 2.0)])
    assert _line(b) == PRE + (" Today's emailed buys and the buys 🏠 Home sizes use the rest of the group's room, so "
                              "the group cap allows no further buy into the group today.") + TAIL


def test_no_room_left_and_nothing_committed():
    b = _budget([_grp(TOP, 0.0, 0.0)])
    assert _line(b) == PRE + (" The group has no room left under 35% at the prices today's sizes "
                              "used, so the group cap allows no buy into the group today.") + TAIL


def test_extras_one_and_several_and_the_rider():
    one = _line(_budget([_grp(TOP + ["XYZ"], 3.0, 2.0)]))
    assert (" Today's buys can join XYZ to this group, so its room counts it too. After today's "
            "emailed") in one
    two = _line(_budget([_grp(TOP + ["XYZ", "ABC"], 3.0, 2.0)]))
    assert " Today's buys can join ABC and XYZ to this group, so its room counts them too." in two
    three = _line(_budget([_grp(TOP + ["C", "B", "A"], 3.0, 2.0)]))
    assert " Today's buys can join A, B and C to this group, so its room counts them too." in three
    worst = _line(_budget([_grp(TOP, 3.0, 2.0, worst=True)]))
    assert worst.endswith(" This counts today's other emailed buys as if they were in this group." + TAIL)
    assert "Today's buys can join" not in worst


def test_the_rider_and_the_tolerance_are_the_rooms_own():
    assert cw._RIDER == hr._room_worst_rider("group", {"worst": True})
    assert cw._TOL == cap_room._TOL


def test_the_other_groups_clause_sits_between_the_room_and_the_tail():
    b = _budget([_grp(TOP, 3.0, 2.0)])
    t = _line(b, read=_read(extra=[{"tickers": ["A", "B"], "lo": 9.04}]))
    assert t.endswith("of your holdings today. Another group: A, B (9.0%)." + TAIL)


def test_the_at_cap_and_other_branches_ignore_the_budget():
    b = _budget([_grp(TOP, 3.0, 2.0)])
    over = _read(lo=36.2)
    assert cw.group_line(over, budget=b, today=WED) == cw.group_line(over)
    nog = _read(top=["ANT"], lo=10.0)
    nog["groups"] = []
    assert cw.group_line(nog, budget=b, today=WED) == cw.group_line(nog)
    assert cw.group_line(nog).endswith(
        " Any size Grow Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email gives a new buy keeps the holdings it moves with at or "
        "under 35% after the trade.")


# ── B: boundaries ───────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("left,x", [(0.04, "under 0.1%"), (0.05, "0.1%"), (30.0, "30.0%"),
                                    (2e-9, "under 0.1%")])
def test_the_number_formatting(left, x):
    t = _line(_budget([_grp(TOP, left, 0.0)]))
    assert f"limits a buy into the group to {x} of your holdings today." in t


def test_the_tolerance_boundary_on_left_and_committed():
    tol = cap_room._TOL
    assert "the group cap allows no buy into the group today" in _line(_budget([_grp(TOP, tol, tol)]))
    assert "limits a buy into the group to under 0.1%" in _line(_budget([_grp(TOP, 2e-9, tol)]))
    assert "allows no further buy into the group today" in _line(_budget([_grp(TOP, tol, 2e-9)]))
    assert "After today's emailed buys and the buys 🏠 Home sizes, the group cap limits a further buy" in _line(
        _budget([_grp(TOP, 2e-9, 2e-9)]))


# ── C: every "no number" cause reads as the plain line ──────────────────────────────────────────
def _bad_budgets():
    ok = [_grp(TOP, 3.0, 2.0)]
    return {
        "not a dict": "x",
        "wrong day": _budget(ok, day="2026-12-22"),
        "no day": {**_budget(ok), "day": None},
        "called": _budget(ok, state="called"),
        "unknown state": _budget(ok, state="unknown"),
        "rooms unbuilt (None)": _budget(ok, rooms=False),
        "rooms state not ok": {**_budget(ok), "rooms": {"state": "unknown", "groups": ok}},
        "groups not a list": {**_budget(ok), "rooms": {"state": "ok", "groups": None}},
        "no bucket": _budget([]),
        "other group only": _budget([_grp(["AAA", "BBB"], 3.0, 2.0)]),
        "partial bucket": _budget([_grp(["ANT", "CRWD", "ZZZ"], 3.0, 2.0)]),
        "split across buckets": _budget([_grp(["ANT", "CRWD", "ZZZ"], 3.0, 2.0),
                                         _grp(["OKTA", "YYY"], 3.0, 2.0)]),
        "malformed bucket": _budget([{"members": "ANT"}]),
        "non-numeric left": _budget([_grp(TOP, "3.0", 2.0)]),
        "nan left": _budget([_grp(TOP, float("nan"), 2.0)]),
        "bool committed": _budget([_grp(TOP, 3.0, True)]),
    }


@pytest.mark.parametrize("name", sorted(_bad_budgets()))
def test_a_budget_that_cant_state_a_number_adds_nothing(name):
    assert _line(_bad_budgets()[name]) == PLAIN


def test_no_text_says_the_rooms_couldnt_be_checked():
    for b in _bad_budgets().values():
        assert "couldn't be checked" not in _line(b)


def test_today_missing_or_unreadable_adds_nothing():
    b = _budget([_grp(TOP, 3.0, 2.0)])
    for today in (None, "2026-12-23", 5):
        assert cw.group_line(_read(), budget=b, today=today) == PLAIN


# ── D: time context ─────────────────────────────────────────────────────────────────────────────
def _has_room(text):
    return "of your holdings today." in text and "group cap limits" in text


def test_a_friday_cache_read_on_saturday_states_nothing():
    fri = _budget([_grp(TOP, 3.0, 2.0)], day="2026-12-18")
    assert _line(fri, today=datetime.date(2026, 12, 18)) != PLAIN
    assert _line(fri, today=datetime.date(2026, 12, 19)) == PLAIN        # Saturday
    assert _line(fri, today=datetime.date(2026, 12, 21)) == PLAIN        # Monday


def test_a_weekend_cache_stamped_that_day_counts_that_day():
    sat = _budget([_grp(TOP, 3.0, 2.0)], day="2026-12-19")
    assert _has_room(_line(sat, today=datetime.date(2026, 12, 19)))
    assert _line(sat, today=datetime.date(2026, 12, 20)) == PLAIN


def test_a_holiday_visit():
    wed = _budget([_grp(TOP, 3.0, 2.0)], day="2026-11-25")
    thanks = _budget([_grp(TOP, 3.0, 2.0)], day="2026-11-26")
    d = datetime.date(2026, 11, 26)
    assert _line(wed, today=d) == PLAIN
    assert _has_room(_line(thanks, today=d))


def test_after_close_a_utc_clock_still_reads_the_et_day():
    fri = _budget([_grp(TOP, 3.0, 2.0)], day="2026-12-18")
    after_close_utc = datetime.datetime(2026, 12, 19, 3, 0, tzinfo=datetime.timezone.utc)  # 22:00 ET Fri
    assert _has_room(_line(fri, today=after_close_utc))
    assert _line(_budget([_grp(TOP, 3.0, 2.0)], day="2026-12-19"), today=after_close_utc) == PLAIN


@pytest.mark.parametrize("utc,et_day", [
    (datetime.datetime(2027, 3, 14, 6, 30, tzinfo=datetime.timezone.utc), "2027-03-14"),   # EST
    (datetime.datetime(2027, 3, 15, 3, 30, tzinfo=datetime.timezone.utc), "2027-03-14"),   # EDT, 23:30
    (datetime.datetime(2026, 11, 2, 4, 30, tzinfo=datetime.timezone.utc), "2026-11-01"),   # fall back
])
def test_dst_days_resolve_to_the_et_calendar_day(utc, et_day):
    b = _budget([_grp(TOP, 3.0, 2.0)], day=et_day)
    assert _has_room(_line(b, today=utc))
    other = (datetime.date.fromisoformat(et_day) - datetime.timedelta(days=1)).isoformat()
    assert _line(_budget([_grp(TOP, 3.0, 2.0)], day=other), today=utc) == PLAIN


# ── E: agreement with the real rooms ────────────────────────────────────────────────────────────
def _frame(rows):
    return cap_room.frame_of(pd.DataFrame(rows, columns=["Ticker", "Market Value", "Sector"]))


def _meta(group, worst=False, sector="S"):
    return {"sector": sector, "group": group, "group_worst": worst}


def test_the_line_states_the_ledgers_own_room_for_the_next_buy():
    frame = _frame([("A", 1500.0, "S1"), ("B", 1500.0, "S2"), ("C", 500.0, "S3"),
                    ("D", 6500.0, "S4")])
    grp = frozenset({"A", "B"})
    meta = {"Y": _meta(grp), "Z": _meta(grp)}
    led = cap_room.Ledger(frame, meta, {}, {})
    assert led.ok
    led.spend("Y", 200.0, meta["Y"])
    summ = led.summary()
    cache = {"state": "ok", "day": "2026-12-23", "rooms": {"state": "ok", "reason": None, **summ}}
    nxt = led.room_for("Z", meta["Z"])["group"]["dollars"] / frame["gross"] * 100.0
    assert nxt == pytest.approx(3.0)
    read = _read(top=["A", "B"], lo=30.0)
    t = cw.group_line(read, budget=cache, today=WED)
    assert f"limits a further buy into the group to {nxt:.1f}% of your holdings today." in t
    assert "Today's buys can join Y to this group" in t


def test_a_group_worst_stamp_that_bridges_a_second_held_component_is_named():
    # Y could join A, B or C (group_worst): once Y is bought the bucket holds both components
    frame = _frame([("A", 1500.0, "S1"), ("B", 1500.0, "S2"), ("C", 300.0, "S3"),
                    ("D", 6700.0, "S4")])
    meta = {"Y": _meta(frozenset({"A", "B", "C"}), worst=True)}
    led = cap_room.Ledger(frame, meta, {}, {})
    led.spend("Y", 100.0, meta["Y"])
    groups = led.summary()["groups"]
    assert [g["members"] for g in groups] == [["A", "B", "C", "Y"]]
    cache = {"state": "ok", "day": "2026-12-23",
             "rooms": {"state": "ok", "reason": None, **led.summary()}}
    t = cw.group_line(_read(top=["A", "B"], lo=30.0, extra=[{"tickers": ["C"], "lo": 3.0}]),
                      budget=cache, today=WED)
    assert " Today's buys can join C and Y to this group, so its room counts them too." in t
    assert "limits a further buy into the group to 1.0% of your holdings today." in t


def test_a_trend_held_postpass_has_no_bucket_and_the_line_states_no_number():
    inputs = {"gross_book": 14000.0, "net_capital": 10000.0, "basis_state": "levered",
              "cash_balance": -4000.0, "cash_as_of": "2026-10-16T13:45:00+00:00"}
    today = datetime.date(2026, 10, 16)
    now = datetime.datetime(2026, 10, 16, 13, 50, tzinfo=datetime.timezone.utc)
    port = pd.DataFrame([("A", 1500.0, "S1"), ("B", 1500.0, "S2"), ("D", 7000.0, "S4")],
                        columns=["Ticker", "Market Value", "Sector"])
    brief = {"grow_today": {"tone": "bull", "entry_hold": {"check": "trend"}, "new_picks": [],
                            "add_positions": [], "overflow_picks": []}}
    cache = bv.postpass(brief, inputs, pd.DataFrame(
        columns=["traded_at", "action", "ticker", "shares", "price"]), {}, today, now, None,
        port_df=port)["cache"]
    assert cache["rooms"]["groups"] == []
    t = cw.group_line(_read(top=["A", "B"], lo=30.0), budget=cache, today=today)
    assert t == cw.group_line(_read(top=["A", "B"], lo=30.0))
    assert "group cap limits" not in t and "group cap allows" not in t
    assert "trend" not in t.lower()                  # the line doesn't mention the hold


# ── F: AST / source ─────────────────────────────────────────────────────────────────────────────
def _app():
    return shared_tree(_APP_PY), _APP_PY.read_text(encoding="utf-8-sig")


def _group_line_calls(tree):
    return [n for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == "group_line" and isinstance(n.func.value, ast.Name)
            and n.func.value.id == "cluster_watch"]


def test_both_callers_pass_exactly_budget_and_today():
    tree, _ = _app()
    calls = _group_line_calls(tree)
    assert len(calls) == 2
    for c in calls:
        assert len(c.args) == 1
        # C5c-3: the 🕸 tab call also passes `allocs=` (pinned in tests/test_cap_room_c5c3.py).
        assert [k.arg for k in c.keywords][:2] == ["budget", "today"]
        kw = {k.arg: ast.unparse(k.value) for k in c.keywords}
        assert kw["budget"] == "_get_or_offline(st.session_state, '_new_position_budget_cache')"
        assert kw["today"] == "_today_et()"


def test_home_publishes_the_budget_before_it_reads_it_for_the_group_line():
    tree, _ = _app()
    home = [n for n in ast.walk(tree) if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "_cl_text" for t in n.targets)]
    assert len(home) == 1
    home_line = home[0].lineno
    publishes = [n.lineno for n in ast.walk(tree)
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                 and n.func.id == "_publish_new_position_budget"]
    assert publishes and min(publishes) < home_line
    # the nearest earlier publish sits in the same top-level block as the Home read
    top = {}
    for stmt in tree.body:
        for n in ast.walk(stmt):
            if hasattr(n, "lineno"):
                top.setdefault(n.lineno, stmt.lineno)
    prior = max(p for p in publishes if p < home_line)
    assert top[prior] == top[home_line]


def test_the_sector_elevated_caption_is_gone_everywhere():
    _, app_src = _app()
    sources = {"app.py": app_src}
    for p in sorted((_ROOT / "stock_analyzer").rglob("*.py")):
        sources[str(p.relative_to(_ROOT))] = p.read_text(encoding="utf-8")
    for name, src in sources.items():
        assert "sector_elevated_warning" not in src, name
        assert "already has flagged for trim" not in src, name


def test_the_user_guide_states_the_new_buy_sizing_and_the_room_line():
    _, src = _app()
    guide = src[src.index('elif page == "📖 User Guide":'):]
    assert ("under it, no add is held for group weight, a new buy is held only when the holdings it "
            "moves with together reach 35% or its links can't be measured, and any size 🏠 Grow "
            "Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email gives keeps the group at or under 35% after the trade. When "
            "today's buys already reach the group, the line also states how much of your holdings "
            "a further buy into it can be, or that no further buy into it is sized today.") in guide
    assert ("**🏠 Grow Today, the buy emails, 📋 Watchlist, 📈 Analysis and 🏠 Research size every new "
            "buy to keep its sector and its group at or under 35% (since 2026-12-25):** any size "
            "🏠 Grow Today, 📋 Watchlist, 📈 Analysis, 🏠 Research, the 9:45 morning email or the "
            "11:30 pick email gives a new buy or an add keeps, after the trade, its sector and its correlated group "
            "at or under 35% of your holdings (measured on your holdings before the trade), "
            "counting today's other buys: the other sizes on the same list, emailed sizes you haven't logged or marked \"Not buying "
            "today\", and buys already logged.") in guide
    assert "A sector between 25% and 35% gets no separate caption on the card: the size is the " \
           "decision." in guide
    assert ("📈 Analysis and 🏠 Research size each name on its own against the room left after "
            "today's 🏠 Grow Today, 📋 Watchlist and emailed sizes, so two names you look at there are "
            "not added together; 📋 Watchlist shows the size 🏠 Home's day plan or today's email gave "
            "each of its Ready to Enter names. A name whose sector or group can't be read reads \"No decision\" with "
            "the reason and what clears it. If 🏠 Home's last rebuild couldn't load market data, "
            "or the refresh after a trade didn't finish, 📈 Analysis sizes no new buy of its own, and "
            "📋 Watchlist none while it reads 🏠 Home's old holdings, until 🏠 Home rebuilds your "
            "holdings (a 🏠 Grow Today name still shows Grow Today's size).") in guide
    assert "still check the caps only before the trade" not in guide
    assert "under it, adds aren't held for group weight" not in guide
    # the paragraph follows the pair sentence it extends
    assert guide.index("on each correlated pair. **🏠 Grow Today, the buy emails, 📋 Watchlist") > 0


def test_the_eleven_thirty_pick_email_time_is_the_crons_own():
    src = (_ROOT / "cron_runner.py").read_text(encoding="utf-8")
    assert "intraday (~11:30 ET)" in src

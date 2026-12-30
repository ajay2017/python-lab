"""BuyWindowSplit Part 2 C4a: `page_sizing`, the one sizing entry point of the pages that size a buy of
their own, plus the additive `budget_view.plan_downstream(size_others=, room_links=)` parameters.
NOT wired into app.py (C4c).

Pinned here, all through the REAL `budget_view.postpass` cache and the REAL `plan_downstream`:

  1  session_hold: the time-context matrix (open 09:30:00, close 16:00:00, the 13:00 half day, a holiday,
     a weekend, DST, a naive clock, a UTC-aware clock);
  2  cache_in_session: both stamps must fall in an open session (a pre-open memo republished by a trade
     at 09:40 is not today's session);
  3  no size outside the session, in both modes, without a budget read;
  4  the Home-count cap (adversarial B1): a page never shows more shares than Home gave a candidate,
     and none when Home has none, for every marker kind;
  5  mode "watchlist": released before withdrawn, a held day, a withdrawn / price-held / vetoed emailed
     name is never a size, a non-candidate gets Home's line;
  6  mode "analysis", owner OQ1 = C: only a Ready-to-Enter Watchlist member that is not a Home
     candidate gets no size;
  7  the pre-trade strip: only `group_set` goes, the sector side is exact, the caller's cache is intact;
  8  `size_others=False` and `room_links` on `budget_view` (defaults byte-identical);
  9  AST pins (the session hold never reaches a check) and the sizing-version pin.
"""
import ast
import copy
import datetime
import pathlib

import pandas as pd
import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import buy_size as bs
from stock_analyzer import cap_room, daily_briefing
from stock_analyzer import daily_budget as dbud
from stock_analyzer import page_sizing as ps
from stock_analyzer import watchlist_lane as wl
from stock_analyzer import watchlist_mirror as wm
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_COLS = ["traded_at", "action", "ticker", "shares", "price"]
NO_TRADES = pd.DataFrame(columns=_COLS)
TODAY = datetime.date(2026, 12, 28)                                   # a Monday
EPOCH = 7
MEMO = {"date": TODAY.isoformat(), "epoch": EPOCH}
NOSET = {"set": None, "as_of": None, "worst": False}
# net capital 100,000 -> day budget 40,000; the leverage room never binds these sizes
INPUTS = {"gross_book": 140000.0, "net_capital": 100000.0, "basis_state": "levered",
          "cash_balance": -40000.0, "cash_as_of": "2026-12-28T14:45:00+00:00"}


def et(y, m, d, h=0, mi=0, s=0):
    return ET.localize(datetime.datetime(y, m, d, h, mi, s))


NOW = et(2026, 12, 28, 11, 0)
BUILT = et(2026, 12, 28, 10, 30)


# ═══ builders ═════════════════════════════════════════════════════════════════
def _sizing(shares, price=100.0):
    return {"shares": shares, "total_cost": round(shares * price, 2), "stop": 94.0,
            "uncapped_shares": shares}


def _pick(tk, comp, shares=24, price=100.0, sector="Tech", sizing="auto"):
    return {"ticker": tk, "composite_score": comp, "score": 70.0, "price": price, "sector": sector,
            "group_room": dict(NOSET), "sizing": _sizing(shares, price) if sizing == "auto" else sizing}


def _lcard(tk, score, shares=24, price=100.0, *, tier=wl.TIER_STILL_READY, sector="Tech", sizing="auto"):
    return {"ticker": tk, "action": "ENTER_NOW", "score": score, "price": price, "stop": 94.0,
            "tier": tier, "tier_name": "locked" if tier == wl.TIER_LOCKED else "still_ready",
            "emailed": tier == wl.TIER_LOCKED, "reserved_shares": None, "reserved_dollars": None,
            "is_etf": False, "sector": sector, "sector_exempt": False, "group_room": dict(NOSET),
            "sizing": _sizing(shares, price) if sizing == "auto" else sizing}


def _lane(cards=(), state="ok", banner=None, withdrawn=(), cooled=(), no_decision=()):
    return {"state": state, "cards": list(cards), "withdrawn": list(withdrawn),
            "no_decision": list(no_decision), "cooled": list(cooled),
            "lane_tickers": sorted(c["ticker"] for c in cards), "banner": banner}


def _grow(picks=(), lane=None, **kw):
    g = {k: [] for k in wl._ALWAYS_KEYS}           # a real Grow Today dict always carries its hold lists
    g.update({"tone": "bull", "new_picks": list(picks), "add_positions": [], "overflow_picks": []})
    g.update(kw)
    if lane is not None:
        g["watchlist_lane"] = lane
    return g


def _home(picks=(), lane=None, allocs=None, port_df=cap_room.NOT_WIRED, built=BUILT, computed=None,
          **grow_kw):
    """A REAL Home cache (and its budgeted Grow Today): `postpass` over a brief, then Home's two stamps."""
    brief = {"act_today": [], "review_list": [], "grow_today": _grow(picks, lane, **grow_kw)}
    out = bv.postpass(brief, INPUTS, NO_TRADES, {} if allocs is None else allocs, TODAY, NOW, None,
                      port_df=port_df)
    cache = out["cache"]
    assert cache is not None
    cache["brief_built_at"] = built.isoformat() if built is not None else None
    cache["computed_at"] = (computed or NOW).isoformat()
    return cache, out["brief"]["grow_today"]


def _ask(tk, shares=150, comp=70.0, price=100.0, ps_=_sizing, **extra):
    a = {"ticker": tk, "composite": comp, "price": price,
         "ps": ps_(shares, price) if shares else None}
    a.update(extra)
    return a


def _plan(cache, asks, *, mode, allocs=None, grow=None, now=NOW, port_df=cap_room.NOT_WIRED, **kw):
    kw.setdefault("memo", MEMO)
    kw.setdefault("epoch", EPOCH)
    if grow is not None:
        kw.setdefault("digest", wm.digest(grow))
    return ps.plan(INPUTS, NO_TRADES, {} if allocs is None else allocs, cache, TODAY, now, asks,
                   mode=mode, port_df=port_df, **kw)


def _sh(plan, tk):
    r = plan["results"][tk]
    return None if r.get("ps") is None else r["ps"]["shares"]


def _st(plan, tk):
    return plan["results"][tk]["status"]


# ═══ 1. session_hold: the time-context matrix ═════════════════════════════════
_OPEN = [
    ("mon_open_0930_00", et(2026, 12, 28, 9, 30, 0)),
    ("mon_last_second", et(2026, 12, 28, 15, 59, 59)),
    ("half_day_last_second", et(2026, 12, 24, 12, 59, 59)),
    ("dst_edt_open", et(2027, 3, 15, 9, 30)),
    ("est_open", et(2026, 11, 2, 9, 30)),
    ("utc_aware_1430z", datetime.datetime(2026, 12, 28, 14, 30, tzinfo=datetime.timezone.utc)),
]


@pytest.mark.parametrize("name,t", _OPEN, ids=[o[0] for o in _OPEN])
def test_session_hold_is_none_exactly_when_open(name, t):
    assert ps.session_hold(t) is None


_HELD = [
    ("pre_open_0929_59", et(2026, 12, 28, 9, 29, 59), "pre_open", "Before the open", "9:30 AM ET open"),
    ("dst_edt_0929", et(2027, 3, 15, 9, 29), "pre_open", "Before the open", "9:30 AM ET open"),
    ("close_1600_00", et(2026, 12, 28, 16, 0, 0), "after_close", "Market closed", "4:00 PM ET close"),
    ("half_day_1300_00", et(2026, 12, 24, 13, 0, 0), "after_close", "Market closed", "1:00 PM ET close"),
    ("holiday_fri_1225", et(2026, 12, 25, 11, 0), "closed_day", "Market closed",
     "(next session Mon Dec 28)"),
    ("saturday", et(2026, 12, 26, 11, 0), "closed_day", "Market closed", "(next session Mon Dec 28)"),
    ("utc_aware_0830_et", datetime.datetime(2026, 12, 28, 13, 30, tzinfo=datetime.timezone.utc),
     "pre_open", "Before the open", "9:30 AM ET open"),
    ("naive_clock", datetime.datetime(2026, 12, 28, 11, 0), "unknown", "No decision",
     "the market clock couldn't be read"),
    ("not_a_datetime", "2026-12-28", "unknown", "No decision", "the market clock couldn't be read"),
]


@pytest.mark.parametrize("name,t,phase,badge,frag", _HELD, ids=[h[0] for h in _HELD])
def test_session_hold_wording_by_phase(name, t, phase, badge, frag):
    h = ps.session_hold(t)
    assert h["phase"] == phase and h["badge"] == badge
    assert frag in h["line"] and h["title"] == f"{badge} — {h['line']}"
    assert "$" not in h["line"] and "%" not in h["line"]


def test_session_hold_names_the_next_session_after_a_long_weekend_friday():
    # Fri 2026-12-25 is a holiday: the next session is Mon 12-28, not Sat
    assert ("(next session Mon Dec 28)" in ps.session_hold(et(2026, 12, 25, 9, 0))["line"]
            and "decides it" not in ps.session_hold(et(2026, 12, 25, 9, 0))["line"])


# ═══ 2. cache_in_session ═════════════════════════════════════════════════════
def _stamped(built, computed):
    return {"computed_at": None if computed is None else computed.isoformat() if hasattr(
        computed, "isoformat") else computed,
            "brief_built_at": None if built is None else built.isoformat() if hasattr(
                built, "isoformat") else built}


def test_cache_in_session_requires_both_stamps_in_todays_open_session():
    now = et(2026, 12, 28, 11, 0)
    ok = _stamped(et(2026, 12, 28, 9, 30, 0), et(2026, 12, 28, 9, 30, 0))
    assert ps.cache_in_session(ok, TODAY, now) is True
    # B2: a memo built at 08:00 and republished by a trade at 09:40
    assert ps.cache_in_session(_stamped(et(2026, 12, 28, 8, 0), et(2026, 12, 28, 9, 40)), TODAY, now) is False
    # one second before the open on either stamp
    assert ps.cache_in_session(_stamped(et(2026, 12, 28, 9, 29, 59), et(2026, 12, 28, 9, 40)),
                               TODAY, now) is False
    assert ps.cache_in_session(_stamped(et(2026, 12, 28, 9, 40), et(2026, 12, 28, 9, 29, 59)),
                               TODAY, now) is False
    # yesterday
    assert ps.cache_in_session(_stamped(et(2026, 12, 24, 10, 0), et(2026, 12, 24, 10, 0)),
                               TODAY, now) is False
    # after the close on today's date
    assert ps.cache_in_session(_stamped(et(2026, 12, 28, 10, 0), et(2026, 12, 28, 16, 0)),
                               TODAY, now) is False


@pytest.mark.parametrize("cache", [
    None, [], "x", {}, {"computed_at": et(2026, 12, 28, 10).isoformat()},        # no brief_built_at
    {"brief_built_at": et(2026, 12, 28, 10).isoformat()},                         # no computed_at
    {"computed_at": "2026-12-28T10:00:00", "brief_built_at": "2026-12-28T10:00:00"},    # naive
    {"computed_at": "garbage", "brief_built_at": "garbage"},
    {"computed_at": 5, "brief_built_at": 5},
])
def test_cache_in_session_fails_closed(cache):
    assert ps.cache_in_session(cache, TODAY, NOW) is False


def test_cache_in_session_requires_now_to_be_an_et_date_of_today():
    c = _stamped(et(2026, 12, 28, 10, 0), et(2026, 12, 28, 10, 0))
    assert ps.cache_in_session(c, TODAY, et(2026, 12, 28, 11, 0)) is True
    assert ps.cache_in_session(c, TODAY, et(2026, 12, 29, 11, 0)) is False      # open, but another day
    assert ps.cache_in_session(c, TODAY, et(2026, 12, 24, 11, 0)) is False
    assert ps.cache_in_session(c, datetime.date(2026, 12, 29), et(2026, 12, 28, 11, 0)) is False
    # a UTC-aware clock whose ET date is today is fine
    z = datetime.datetime(2026, 12, 28, 16, 0, tzinfo=datetime.timezone.utc)
    assert ps.cache_in_session(c, TODAY, z) is True


def test_cache_in_session_is_false_when_now_is_not_open():
    c = _stamped(et(2026, 12, 28, 10, 0), et(2026, 12, 28, 10, 0))
    assert ps.cache_in_session(c, TODAY, et(2026, 12, 28, 9, 29, 59)) is False
    assert ps.cache_in_session(c, TODAY, et(2026, 12, 28, 16, 0)) is False
    assert ps.cache_in_session(c, TODAY, datetime.datetime(2026, 12, 28, 11, 0)) is False


def test_cache_in_session_accepts_a_utc_aware_stamp():
    z = datetime.datetime(2026, 12, 28, 15, 0, tzinfo=datetime.timezone.utc)        # 10:00 ET
    assert ps.cache_in_session({"computed_at": z.isoformat(), "brief_built_at": z}, TODAY, NOW) is True


# ═══ 3. no size outside the session ══════════════════════════════════════════
_NOT_OPEN = [et(2026, 12, 28, 9, 29, 59), et(2026, 12, 28, 16, 0), et(2026, 12, 24, 13, 0),
             et(2026, 12, 26, 11, 0), datetime.datetime(2026, 12, 28, 11, 0)]


@pytest.mark.parametrize("mode", ["watchlist", "analysis"])
@pytest.mark.parametrize("t", _NOT_OPEN, ids=lambda t: t.isoformat())
def test_no_row_carries_a_size_outside_the_session(mode, t, monkeypatch):
    cache, grow = _home([_pick("GP", 80, 24)], _lane([_lcard("LN", 75)]))

    def boom(*a, **k):
        raise AssertionError("the budget must not be read outside the session")
    monkeypatch.setattr(bv, "plan_downstream", boom)
    out = _plan(cache, [_ask("GP"), _ask("LN"), _ask("ZZ")], mode=mode, now=t, grow=grow)
    assert out["state"] == ps.SESSION_HELD and out["summary"] is None
    assert set(out["results"]) == {"GP", "LN", "ZZ"}
    for tk, row in out["results"].items():
        assert row["status"] == ps.SESSION_HELD and row["ps"] is None and row["session_hold"] is True
        assert row["note"] == out["reason"] == out["session"]["line"]
        assert bs.row_view(out, row, tk, 100.0)["badge"] != "Buy today"
        assert bs.row_view(out, row, tk, 100.0)["tone"] == "grey"


@pytest.mark.parametrize("mode", ["watchlist", "analysis"])
def test_the_same_inputs_size_at_0930_00_and_not_at_0929_59(mode):
    t_open, t_before = et(2026, 12, 28, 9, 30, 0), et(2026, 12, 28, 9, 29, 59)
    built = et(2026, 12, 28, 9, 30, 0)
    cache, grow = _home([_pick("GP", 80, 24)], built=built, computed=built)
    after = _plan(cache, [_ask("GP")], mode=mode, now=t_open, grow=grow)
    before = _plan(cache, [_ask("GP")], mode=mode, now=t_before, grow=grow)
    assert _sh(after, "GP") == 24 and after["state"] == "ok"
    assert before["results"]["GP"]["ps"] is None and before["state"] == ps.SESSION_HELD


def test_the_session_view_has_one_headline_form_on_both_pages():
    from stock_analyzer import buy_decision as bd
    cache, _ = _home([_pick("GP", 80, 24)])
    for t in _NOT_OPEN:
        out = _plan(cache, [_ask("GP")], mode="analysis", now=t)
        row = out["results"]["GP"]
        gate = bd._budget_gate(cache, True, "GP", TODAY, session=ps.session_hold(t))
        view = bs.row_view(out, row, "GP", 100.0)
        assert view["title"] == gate["title"] == out["session"]["title"], t
        assert view["badge"] == gate["badge"]
    # a row without its own title still gets the same form
    bare = {"status": ps.SESSION_HELD, "ps": None, "note": "N.", "badge": "Market closed"}
    assert bs.row_view({}, bare, "GP", 100.0)["title"] == "Market closed — N."


def test_the_budget_gate_never_says_add_today_outside_the_session():
    from stock_analyzer import buy_decision as bd
    cache, _ = _home([_pick("GP", 80, 24)])
    assert bd._budget_gate(cache, True, "GP", TODAY) is None               # default: byte-identical
    assert bd._budget_gate(cache, True, "GP", TODAY, session=None) is None
    for t in _NOT_OPEN:
        hold = ps.session_hold(t)
        v = bd._budget_gate(cache, True, "GP", TODAY, session=hold)
        assert v["tone"] == "grey" and v["badge"] == hold["badge"] and v["title"] == hold["title"]
        assert "Add today" not in v["title"] and v["badge"] != "Add today"


def test_an_unknown_mode_gives_every_ask_a_visible_no_decision():
    cache, _ = _home([_pick("GP", 80, 24)])
    for mode in ("", None, "joint", "Watchlist"):
        out = ps.plan(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, [_ask("GP")], mode=mode,
                      port_df=cap_room.NOT_WIRED)
        row = out["results"]["GP"]
        assert row["status"] == ps.NO_DECISION and row["ps"] is None and row["note"]
        assert out["state"] == "unknown"


def test_a_crash_is_a_visible_no_decision_never_a_raise(monkeypatch):
    cache, _ = _home([_pick("GP", 80, 24)])
    monkeypatch.setattr(bv, "plan_downstream", lambda *a, **k: 1 / 0)
    out = _plan(cache, [_ask("GP")], mode="analysis")
    assert out["state"] == "unknown" and out["results"]["GP"]["status"] == ps.NO_DECISION
    assert "couldn't run" in out["results"]["GP"]["note"]


# ═══ cache currency through plan ═════════════════════════════════════════════
@pytest.mark.parametrize("mode", ["watchlist", "analysis"])
def test_a_preopen_memo_republished_in_session_reads_home_not_loaded(mode):
    # B2: the trade path republished the 08:00 memo at 09:40 (computed_at fresh, brief_built_at not)
    cache, grow = _home([_pick("GP", 80, 24)], built=et(2026, 12, 28, 8, 0),
                        computed=et(2026, 12, 28, 9, 40))
    out = _plan(cache, [_ask("GP"), _ask("ZZ")], mode=mode, grow=grow)
    assert out["state"] == "unknown" and out["reason"] == bv.HOME_NOT_LOADED_WHY
    assert bv.home_needed(out) is True
    for tk in ("GP", "ZZ"):
        assert out["results"][tk]["ps"] is None


@pytest.mark.parametrize("mode", ["watchlist", "analysis"])
def test_a_cache_with_no_brief_built_at_reads_home_not_loaded(mode):
    cache, grow = _home([_pick("GP", 80, 24)], built=None)
    out = _plan(cache, [_ask("GP")], mode=mode, grow=grow)
    assert out["reason"] == bv.HOME_NOT_LOADED_WHY and out["results"]["GP"]["ps"] is None


# ═══ 4. the Home-count cap (B1) ═══════════════════════════════════════════════
_MARKERS = {
    "stop_infeasible": {"stop_infeasible": True, "stop_at": 90.0},
    "portfolio_unknown": {"portfolio_unknown": True},
    "room_infeasible": {"room_infeasible": True},
    "ceiling_infeasible": {"ceiling_infeasible": True},
    "empty": {},
    "none": None,
}


@pytest.mark.parametrize("mode", ["watchlist", "analysis"])
@pytest.mark.parametrize("kind", list(_MARKERS))
def test_a_grow_pick_home_could_not_size_gets_no_page_size(mode, kind):
    cache, grow = _home([_pick("GP", 80, sizing=_MARKERS[kind])])
    assert cache["per_ticker"]["GP"]["status"] == dbud.PASSTHROUGH
    out = _plan(cache, [_ask("GP")], mode=mode, grow=grow)
    row = out["results"]["GP"]
    assert row["status"] == ps.HOME_NO_SIZE and row["ps"] is None
    assert row["note"].startswith("🏠 Home has no size for it: ")
    assert bs.row_view(out, row, "GP", 100.0)["badge"] == "Not a buy today"


@pytest.mark.parametrize("mode", ["watchlist", "analysis"])
@pytest.mark.parametrize("kind", list(_MARKERS))
def test_a_lane_ticker_home_could_not_size_gets_no_page_size(mode, kind):
    cache, grow = _home(lane=_lane([_lcard("LN", 75, sizing=_MARKERS[kind])]))
    assert "LN" in cache["lane_tickers"]
    out = _plan(cache, [_ask("LN")], mode=mode, grow=grow)
    assert out["results"]["LN"]["status"] == ps.HOME_NO_SIZE and out["results"]["LN"]["ps"] is None


def test_the_unbudgeted_f255_count_no_longer_leaks_through_the_mirror_passthrough():
    cache, grow = _home([_pick("GP", 80, sizing={"stop_infeasible": True})])
    old = bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, [_ask("GP", 150)],
                             mirror_gt=True, port_df=cap_room.NOT_WIRED)
    assert old["results"]["GP"]["status"] == dbud.PASSTHROUGH and _sh(old, "GP") == 150   # the leak
    new = _plan(cache, [_ask("GP", 150)], mode="analysis", grow=grow)
    assert new["results"]["GP"]["ps"] is None


@pytest.mark.parametrize("mode", ["watchlist", "analysis"])
def test_the_result_shares_never_exceed_homes_count_and_the_min_wins(mode):
    cache, grow = _home([_pick("GP", 80, 24)], _lane([_lcard("LN", 75, 30)]))
    assert cache["per_ticker"]["GP"]["shares"] == 24 and cache["per_ticker"]["LN"]["shares"] == 30
    for page, home in ((150, 24), (10, 10), (24, 24)):
        out = _plan(cache, [_ask("GP", page)], mode=mode, grow=grow)
        assert _sh(out, "GP") == min(page, home) and _sh(out, "GP") <= home
    out = _plan(cache, [_ask("LN", 12)], mode=mode, grow=grow)
    assert _sh(out, "LN") == 12                                  # page F-255 < Home's: the page's count


def test_a_row_above_homes_count_is_capped_to_it(monkeypatch):
    cache, grow = _home([_pick("GP", 80, 24)])
    real = bv.plan_downstream

    def inflate(*a, **k):
        out = real(*a, **k)
        out["results"]["GP"] = dict(out["results"]["GP"], ps=bv.scale_ps(_ask("GP", 150)["ps"], 150))
        return out
    monkeypatch.setattr(bv, "plan_downstream", inflate)
    out = _plan(cache, [_ask("GP", 150)], mode="watchlist", grow=grow)
    assert _sh(out, "GP") == 24
    assert out["results"]["GP"]["ps"]["total_cost"] == 2400.0


def test_an_exhausted_home_candidate_passes_through_unchanged():
    # Home's budget is used up: GP is exhausted on Home, so the page row is not a size at all
    cache, grow = _home([_pick("A", 90, 400), _pick("GP", 80, 24)])
    assert cache["per_ticker"]["GP"]["status"] == dbud.BUDGET_EXHAUSTED
    out = _plan(cache, [_ask("GP", 150)], mode="analysis", grow=grow)
    assert out["results"]["GP"]["status"] == dbud.BUDGET_EXHAUSTED and out["results"]["GP"]["ps"] is None


# ═══ 5. mode "watchlist" ═════════════════════════════════════════════════════
def _alloc(shares=22, source="scan:watchlist", released=None):
    row = {"shares": shares, "dollars": shares * 100.0, "source": source, "sector": "Tech",
           "sector_exempt": False, "group_set": []}
    if released:
        row["released_at"] = released
    return row


def _wd(tk, shares=22, line=None):
    return {"ticker": tk, "action": "WAIT", "reason": "x", "reserved_shares": shares,
            "reserved_dollars": shares * 100.0,
            "line": line or f"{tk}: no longer a buy today (x). Its {shares} sh stay held."}


def test_watchlist_mode_a_candidate_is_sized_from_homes_plan_and_a_stranger_gets_homes_line():
    cache, grow = _home([_pick("GP", 80, 24)], _lane([_lcard("LN", 75)]))
    out = _plan(cache, [_ask("GP"), _ask("LN"), _ask("NEW")], mode="watchlist", grow=grow)
    assert _sh(out, "GP") == 24 and _sh(out, "LN") == 24
    row = out["results"]["NEW"]
    assert row["status"] == ps.NOT_IN_DAY_LIST and row["ps"] is None and row["not_candidate"] is True
    assert row["note"] == wm._LINE_LATE_READY and row["tone"] == "amber"


def test_watchlist_mode_sizes_no_name_home_did_not_decide_even_with_room():
    cache, grow = _home()
    out = _plan(cache, [_ask("NEW", 150)], mode="watchlist", grow=grow)
    assert out["results"]["NEW"]["status"] == ps.NOT_IN_DAY_LIST and _sh(out, "NEW") is None


def test_watchlist_mode_a_non_candidate_with_an_unsized_f255_still_states_the_line():
    cache, grow = _home()
    out = _plan(cache, [_ask("NEW", 0)], mode="watchlist", grow=grow)
    assert out["results"]["NEW"]["status"] == ps.NOT_IN_DAY_LIST


def test_watchlist_mode_with_homes_list_unknown_keeps_home_not_loaded_not_the_late_ready_line():
    out = _plan(None, [_ask("NEW", 150)], mode="watchlist")
    assert out["reason"] == bv.HOME_NOT_LOADED_WHY
    assert out["results"]["NEW"]["status"] == dbud.BUDGET_UNKNOWN


def test_watchlist_mode_a_non_withdrawn_emailed_name_keeps_budget_reserved():
    allocs = {"EM": _alloc(22)}
    cache, grow = _home(lane=_lane([_lcard("EM", 75, tier=wl.TIER_LOCKED)]), allocs=allocs)
    out = _plan(cache, [_ask("EM")], mode="watchlist", allocs=allocs, grow=grow)
    assert out["results"]["EM"]["status"] in (dbud.BUDGET_RESERVED, "grow_today_mirror")
    assert _sh(out, "EM") == 22


def test_watchlist_mode_a_digest_withdrawn_emailed_name_is_never_a_size():
    allocs = {"WD": _alloc(22)}
    lane = _lane([], withdrawn=[_wd("WD")])
    cache, grow = _home(lane=lane, allocs=allocs)
    # control: the old call sizes it as reserved
    old = bv.plan_downstream(INPUTS, NO_TRADES, allocs, cache, TODAY, NOW, [_ask("WD")],
                             mirror_gt=True, port_df=cap_room.NOT_WIRED)
    assert old["results"]["WD"]["status"] == dbud.BUDGET_RESERVED
    out = _plan(cache, [_ask("WD")], mode="watchlist", allocs=allocs, grow=grow)
    row = out["results"]["WD"]
    assert row["status"] == ps.HOME_WITHDRAWN and row["ps"] is None and row["reserved"] is True
    assert row["note"] == "WD: no longer a buy today (x). Its 22 sh stay held."
    assert bs.row_view(out, row, "WD", 100.0)["badge"] == "Not a buy today"


def test_watchlist_mode_a_price_held_emailed_name_is_never_a_size():
    allocs = {"PH": _alloc(22, source="scan:morning")}
    lane = _lane([])
    cache, grow = _home(lane=lane, allocs=allocs, price_held_picks=[{"ticker": "PH"}])
    assert cache["price_held"] == ["PH"]
    out = _plan(cache, [_ask("PH")], mode="watchlist", allocs=allocs, grow=grow)
    row = out["results"]["PH"]
    assert row["status"] == ps.HOME_WITHDRAWN and row["ps"] is None and row["reserved"] is True
    assert "two price sources disagree" in row["note"]


def test_watchlist_mode_a_vetoed_emailed_name_is_never_a_size_and_a_vetoed_stranger_gets_the_veto_line():
    allocs = {"VE": _alloc(22)}
    cache, grow = _home(lane=_lane([]), allocs=allocs, news_skipped=[{"ticker": "VE"}, {"ticker": "VS"}])
    out = _plan(cache, [_ask("VE"), _ask("VS")], mode="watchlist", allocs=allocs, grow=grow)
    assert out["results"]["VE"]["status"] == ps.HOME_WITHDRAWN and out["results"]["VE"]["ps"] is None
    assert "its news reads negative" in out["results"]["VE"]["note"]
    s = out["results"]["VS"]
    assert s["status"] == ps.NOT_IN_DAY_LIST and "its news reads negative" in s["note"]


def test_watchlist_mode_a_vetoed_emailed_name_reads_the_items_own_call_not_only_its_lists():
    # D1 C5 fix B1: the per-item override (a group item whose own check couldn't run is "no decision")
    # reaches the withdrawn line too, as on the 📋 page; a composite below the Buy line is a firm hold
    allocs = {"GU": _alloc(22), "CS": _alloc(10)}
    cache, grow = _home(lane=_lane([]), allocs=allocs,
                        group_held_picks=[{"ticker": "GU", "check": "group_unread"}],
                        composite_skipped=[{"ticker": "CS", "composite_score": 58.0}])
    out = _plan(cache, [_ask("GU"), _ask("CS")], mode="watchlist", allocs=allocs, grow=grow)
    gu, cs = out["results"]["GU"], out["results"]["CS"]
    assert gu["status"] == ps.HOME_WITHDRAWN and gu["ps"] is None
    assert gu["note"].startswith("No decision on a size: ") and "correlated-group check couldn't run" in gu["note"]
    assert cs["status"] == ps.HOME_WITHDRAWN and cs["ps"] is None
    assert cs["note"].startswith("Not a buy today: ") and "below the buy line" in cs["note"]


def test_watchlist_mode_released_comes_before_withdrawn():
    allocs = {"WD": _alloc(22, released="2026-12-28T15:00:00+00:00")}
    cache, grow = _home(lane=_lane([], withdrawn=[_wd("WD")]), allocs=allocs)
    out = _plan(cache, [_ask("WD")], mode="watchlist", allocs=allocs, grow=grow)
    row = out["results"]["WD"]
    assert row["status"] == dbud.BUDGET_EXHAUSTED and row["exhausted_by"] == dbud.EXHAUSTED_BY_RELEASED
    assert "stay held" not in str(row["note"])


def test_watchlist_mode_a_held_day_with_an_emailed_allocation_states_the_banner_and_the_room():
    allocs = {"EM": _alloc(22)}
    banner = "Holding new buys today (an entry check holds the day): no Watchlist name is sized."
    lane = _lane([], state="held", banner=banner)
    cache, grow = _home(lane=lane, allocs=allocs)
    out = _plan(cache, [_ask("EM"), _ask("NA")], mode="watchlist", allocs=allocs, grow=grow)
    row = out["results"]["EM"]
    assert row["status"] == ps.HOME_WITHDRAWN and row["ps"] is None
    assert row["note"] == banner + " Its 22 sh stay held in today's budget."
    na = out["results"]["NA"]
    assert na["status"] == ps.NOT_IN_DAY_LIST and na["note"] == banner


def test_watchlist_mode_a_candidate_never_exceeds_homes_count_with_a_withdrawn_neighbour():
    allocs = {"WD": _alloc(22)}
    cache, grow = _home([_pick("GP", 80, 24)], _lane([], withdrawn=[_wd("WD")]), allocs=allocs)
    out = _plan(cache, [_ask("GP"), _ask("WD")], mode="watchlist", allocs=allocs, grow=grow)
    assert _sh(out, "GP") == 24 and out["results"]["WD"]["status"] == ps.HOME_WITHDRAWN


@pytest.mark.parametrize("state,banner,frag,status_view", [
    ("not_yet", "x", "No size yet: today's scan hadn't checked the Watchlist", "not_yet"),
    ("unread", "today's Watchlist couldn't be read", "No decision on a size: today's Watchlist", "no_decision"),
    ("held", "Holding new buys today (r): no Watchlist name is sized.", "Holding new buys today", "not_today"),
])
def test_watchlist_mode_the_non_candidate_line_follows_homes_lane_state(state, banner, frag, status_view):
    cache, grow = _home(lane=_lane([], state=state, banner=banner))
    out = _plan(cache, [_ask("NEW")], mode="watchlist", grow=grow)
    row = out["results"]["NEW"]
    assert row["status"] == ps.NOT_IN_DAY_LIST and frag in row["note"] and row["view"] == status_view


def test_watchlist_mode_with_no_digest_fails_closed_to_no_decision():
    cache, _ = _home()
    assert "lane" not in cache
    out = _plan(cache, [_ask("NEW")], mode="watchlist")                    # no digest, no cache["lane"]
    row = out["results"]["NEW"]
    assert row["status"] == ps.NOT_IN_DAY_LIST and row["tone"] == "grey"
    assert row["note"].startswith("No decision on a size: 🏠 Home hasn't decided")


def test_the_digest_defaults_to_the_caches_lane_field():
    cache, grow = _home(lane=_lane([], state="not_yet", banner="b"))
    cache["lane"] = wm.digest(grow)
    out = _plan(cache, [_ask("NEW")], mode="watchlist")
    assert out["results"]["NEW"]["view"] == "not_yet"


# ═══ 5b. the withdrawn override applies in analysis mode too (lead decision) ═══════
def test_analysis_mode_a_digest_withdrawn_emailed_name_never_returns_shares():
    allocs = {"WD": _alloc(22)}
    cache, grow = _home(lane=_lane([], withdrawn=[_wd("WD")]), allocs=allocs)
    out = _plan(cache, [_ask("WD")], mode="analysis", allocs=allocs, grow=grow, wl_members=set(), wl_ready={})
    row = out["results"]["WD"]
    assert row["status"] == ps.HOME_WITHDRAWN and row["ps"] is None and row["reserved"] is True
    assert row["note"] == "WD: no longer a buy today (x). Its 22 sh stay held."


def test_analysis_mode_a_price_held_name_never_returns_shares():
    allocs = {"PH": _alloc(22, source="scan:morning")}
    cache, grow = _home(lane=_lane([]), allocs=allocs, price_held_picks=[{"ticker": "PH"}])
    out = _plan(cache, [_ask("PH"), _ask("PH2")], mode="analysis", allocs=allocs, grow=grow,
                wl_members=set(), wl_ready={})
    assert out["results"]["PH"]["status"] == ps.HOME_WITHDRAWN and out["results"]["PH"]["ps"] is None
    # F-390: a price-held name with NO allocation is out of Grow's lane on purpose, so the page sizes
    # it from its own fresher cross-check, exactly as today
    cache2, grow2 = _home(lane=_lane([]), price_held_picks=[{"ticker": "PH2"}])
    out2 = _plan(cache2, [_ask("PH2", 40)], mode="analysis", grow=grow2, wl_members=set(), wl_ready={})
    assert out2["results"]["PH2"]["status"] == dbud.SIZED and _sh(out2, "PH2") == 40


def test_watchlist_mode_a_price_held_non_candidate_without_an_allocation_gets_the_price_held_line():
    cache, grow = _home(lane=_lane([]), price_held_picks=[{"ticker": "PH2"}])
    out = _plan(cache, [_ask("PH2", 40)], mode="watchlist", grow=grow)
    row = out["results"]["PH2"]
    assert row["status"] == ps.NOT_IN_DAY_LIST and row["ps"] is None
    assert "its two price sources disagree" in row["note"] and row["note"].startswith("Not a buy today: ")


def test_analysis_mode_a_veto_with_allocation_never_returns_shares_and_a_plain_emailed_name_keeps_reserved():
    allocs = {"VE": _alloc(22), "EM": _alloc(15, source="scan:morning")}
    cache, grow = _home(lane=_lane([]), allocs=allocs, news_skipped=[{"ticker": "VE"}])
    out = _plan(cache, [_ask("VE"), _ask("EM")], mode="analysis", allocs=allocs, grow=grow,
                wl_members=set(), wl_ready={})
    assert out["results"]["VE"]["status"] == ps.HOME_WITHDRAWN and out["results"]["VE"]["ps"] is None
    assert "its news reads negative" in out["results"]["VE"]["note"]
    assert out["results"]["EM"]["status"] == dbud.BUDGET_RESERVED and _sh(out, "EM") == 15


def test_analysis_mode_a_held_day_with_an_allocation_and_released_before_withdrawn():
    banner = "Holding new buys today (r): no Watchlist name is sized."
    allocs = {"EM": _alloc(22), "WD": _alloc(22, released="2026-12-28T15:00:00+00:00")}
    cache, grow = _home(lane=_lane([], state="held", banner=banner, withdrawn=[_wd("WD")]), allocs=allocs)
    out = _plan(cache, [_ask("EM"), _ask("WD")], mode="analysis", allocs=allocs, grow=grow,
                wl_members=set(), wl_ready={})
    assert out["results"]["EM"]["status"] == ps.HOME_WITHDRAWN
    assert out["results"]["EM"]["note"] == banner + " Its 22 sh stay held in today's budget."
    assert out["results"]["WD"]["exhausted_by"] == dbud.EXHAUSTED_BY_RELEASED


def test_analysis_mode_still_does_not_turn_a_stranger_into_not_in_day_list():
    cache, grow = _home(lane=_lane([]))
    out = _plan(cache, [_ask("XX", 40)], mode="analysis", grow=grow, wl_members=set(), wl_ready={})
    assert _sh(out, "XX") == 40


def test_oq1_a_membership_that_is_not_a_collection_of_tickers_is_unreadable_not_empty():
    cache, grow = _home()
    for bad in ({"MB": 1}, {"MB": 1}.keys(), "MB", 5):
        out = _members_plan(cache, grow, [_ask("MB", 40)], wl_members=bad, wl_ready={"MB": True})
        assert out["results"]["MB"]["status"] == ps.NO_DECISION, bad
        assert "couldn't be read" in out["results"]["MB"]["note"]
    for ok in (["MB"], ("MB",), {"MB"}, frozenset({"MB"})):
        out = _members_plan(cache, grow, [_ask("MB", 40)], wl_members=ok, wl_ready={"MB": True})
        assert out["results"]["MB"]["status"] == ps.NOT_IN_DAY_LIST, ok


def test_a_name_already_bought_today_is_not_a_reserved_room():
    allocs = {"WD": _alloc(22)}
    logged = pd.DataFrame([{"traded_at": "2026-12-28T15:00:00+00:00", "action": "BUY", "ticker": "WD",
                            "shares": 22, "price": 100.0}], columns=_COLS)
    banner = "Holding new buys today (r): no Watchlist name is sized."
    cache, grow = _home(lane=_lane([], state="held", banner=banner), allocs=allocs)
    for mode in ("watchlist", "analysis"):
        out = ps.plan(INPUTS, logged, allocs, cache, TODAY, NOW, [_ask("WD")], mode=mode,
                      port_df=cap_room.NOT_WIRED, memo=MEMO, epoch=EPOCH, digest=wm.digest(grow),
                      wl_members=set(), wl_ready={})
        row = out["results"]["WD"]
        assert "stay held" not in str(row.get("note")), mode
        assert row["status"] != ps.HOME_WITHDRAWN, mode


# ═══ 6. mode "analysis": owner OQ1 = C ═══════════════════════════════════════
def _members_plan(cache, grow, asks, **kw):
    kw.setdefault("held", set())
    return _plan(cache, asks, mode="analysis", grow=grow, **kw)


def test_oq1_a_ready_watchlist_member_that_home_did_not_size_gets_no_size():
    cache, grow = _home([_pick("GP", 80, 24)], _lane([]))
    out = _members_plan(cache, grow, [_ask("MB"), _ask("GP")], wl_members={"MB", "GP"},
                        wl_ready={"MB": True, "GP": True})
    row = out["results"]["MB"]
    assert row["status"] == ps.NOT_IN_DAY_LIST and row["ps"] is None and row["note"] == wm._LINE_LATE_READY
    assert _sh(out, "GP") == 24                                   # Home's candidate: ignores membership


def test_oq1_a_member_at_near_entry_is_sized_exactly_as_today():
    cache, grow = _home([_pick("GP", 80, 24)])
    near = _members_plan(cache, grow, [_ask("MB", 40)], wl_members={"MB"}, wl_ready={"MB": False})
    none = _members_plan(cache, grow, [_ask("MB", 40)], wl_members=set(), wl_ready={})
    assert near["results"]["MB"] == none["results"]["MB"] and _sh(near, "MB") == 40


def test_oq1_a_non_member_is_sized_as_today():
    cache, grow = _home([_pick("GP", 80, 24)])
    out = _members_plan(cache, grow, [_ask("XX", 40)], wl_members={"MB"}, wl_ready={"MB": True})
    assert _sh(out, "XX") == 40


def test_oq1_a_member_whose_card_could_not_be_built_is_no_decision_for_that_member_only():
    cache, grow = _home()
    for ready in ({"MB": None}, {}, None):
        out = _members_plan(cache, grow, [_ask("MB", 40), _ask("XX", 40)], wl_members={"MB"},
                            wl_ready=ready)
        assert out["results"]["MB"]["status"] == ps.NO_DECISION
        assert out["results"]["MB"]["note"] == "No decision on a size: its 📋 Watchlist check couldn't run."
        assert _sh(out, "XX") == 40


def test_oq1_an_unreadable_watchlist_is_no_decision_for_every_not_held_non_candidate_ask():
    cache, grow = _home([_pick("GP", 80, 24)])
    out = _members_plan(cache, grow, [_ask("XX", 40), _ask("YY", 40), _ask("GP", 150), _ask("HH", 40)],
                        wl_members=None, held={"HH"})
    for tk in ("XX", "YY"):
        assert out["results"][tk]["status"] == ps.NO_DECISION and out["results"][tk]["ps"] is None
        assert out["results"][tk]["note"] == "No decision on a size: your 📋 Watchlist couldn't be read."
    assert _sh(out, "GP") == 24                                   # candidates still mirrored
    assert _sh(out, "HH") == 40                                   # a held ask ignores membership


def test_oq1_a_held_member_is_unaffected():
    cache, grow = _home()
    out = _members_plan(cache, grow, [_ask("HH", 40)], wl_members={"HH"}, wl_ready={"HH": True},
                        held={"HH"})
    assert _sh(out, "HH") == 40


def test_oq1_a_member_holding_an_emailed_allocation_is_a_candidate_not_a_stranger():
    allocs = {"EM": _alloc(22, source="scan:morning")}
    cache, grow = _home(allocs=allocs)
    out = _members_plan(cache, grow, [_ask("EM", 150)], allocs=allocs, wl_members={"EM"},
                        wl_ready={"EM": True})
    assert out["results"]["EM"]["status"] == dbud.BUDGET_RESERVED and _sh(out, "EM") == 22


def test_oq1_a_released_member_reads_released_not_the_late_ready_line():
    allocs = {"RL": _alloc(22, released="2026-12-28T15:00:00+00:00")}
    cache, grow = _home(allocs=allocs)
    out = _members_plan(cache, grow, [_ask("RL")], allocs=allocs, wl_members={"RL"}, wl_ready={"RL": True})
    assert out["results"]["RL"].get("exhausted_by") == dbud.EXHAUSTED_BY_RELEASED


def test_oq1_does_not_apply_while_homes_list_is_unknown():
    out = _members_plan(None, None, [_ask("MB", 40)], wl_members=None, wl_ready=None)
    assert out["reason"] == bv.HOME_NOT_LOADED_WHY


def test_analysis_mode_sizes_other_names_from_what_is_left_after_homes_plan():
    cache, grow = _home([_pick("GP", 80, 380)])                   # 38,000 of the 40,000 budget
    out = _plan(cache, [_ask("XX", 40)], mode="analysis", grow=grow, wl_members=set(), wl_ready={})
    assert _sh(out, "XX") == 20                                   # 2,000 left at $100, of a 40-share ask


def test_analysis_mode_is_independent_so_two_looked_at_names_do_not_eat_each_other():
    cache, grow = _home([_pick("GP", 80, 300)])
    out = _plan(cache, [_ask("XX", 150), _ask("YY", 150)], mode="analysis", grow=grow,
                wl_members=set(), wl_ready={})
    assert _sh(out, "XX") == 100 and _sh(out, "YY") == 100


# ═══ 7. the pre-trade strip ═════════════════════════════════════════════════
def _t2_frame():
    return pd.DataFrame([("HT", 20000.0, "Tech"), ("HE", 15000.0, "Energy"), ("HH", 30000.0, "Health"),
                         ("HF", 20000.0, "Fin"), ("HC", 15000.0, "Comm")],
                        columns=["Ticker", "Market Value", "Sector"])


def _stamped_cache():
    df = _t2_frame()
    cache, grow = _home([_pick("GT1", 90, 50)], port_df=df)      # joins no held group: group_set []
    assert cache["bucket_of"]["GT1"]["group_set"] == []
    return df, cache, grow


def test_a_different_epoch_strips_only_group_set_from_bucket_of(monkeypatch):
    df, cache, grow = _stamped_cache()
    before = copy.deepcopy(cache)
    seen = {}
    real = bv.plan_downstream

    def spy(inputs, trades, allocs, c, *a, **k):
        seen["cache"] = c
        return real(inputs, trades, allocs, c, *a, **k)
    monkeypatch.setattr(bv, "plan_downstream", spy)
    _plan(cache, [_ask("XX")], mode="analysis", grow=grow, port_df=df, epoch=EPOCH + 1,
          wl_members=set(), wl_ready={})
    row = seen["cache"]["bucket_of"]["GT1"]
    assert "group_set" not in row
    assert row["sector"] == cache["bucket_of"]["GT1"]["sector"] == "Tech"
    assert row["sector_exempt"] is cache["bucket_of"]["GT1"]["sector_exempt"]
    assert cache == before                                        # the caller's cache is untouched
    # the same epoch passes the cache through whole
    _plan(cache, [_ask("XX")], mode="analysis", grow=grow, port_df=df, wl_members=set(), wl_ready={})
    assert seen["cache"]["bucket_of"]["GT1"]["group_set"] == []


def test_a_missing_memo_or_a_non_int_epoch_strips_too(monkeypatch):
    df, cache, grow = _stamped_cache()
    seen = {}
    real = bv.plan_downstream
    monkeypatch.setattr(bv, "plan_downstream",
                        lambda i, t, a, c, *x, **k: (seen.update(cache=c), real(i, t, a, c, *x, **k))[1])
    for kw in ({"memo": None}, {"epoch": None}, {"epoch": True}, {"memo": {"date": "2026-12-24", "epoch": EPOCH}}):
        _plan(cache, [_ask("XX")], mode="watchlist", grow=grow, port_df=df, **kw)
        assert "group_set" not in seen["cache"]["bucket_of"]["GT1"], kw


def _all_clear(pairs, today):
    """C4g: a `link_states` that measures every pair clear, so these tests keep pinning the pre-trade
    strip alone (the default `None` reads every pair linked: tests/test_ask_room_links.py)."""
    return {p: "clear" for p in pairs}


def test_a_correlated_ask_is_sized_smaller_after_a_trade_and_never_larger():
    df, cache, grow = _stamped_cache()
    ask = _ask("ENRG", 190, sector="Energy", group_room={"set": ["HE"], "as_of": None, "worst": False})
    kw = dict(mode="analysis", grow=grow, port_df=df, wl_members=set(), wl_ready={},
              link_states=_all_clear)
    same = _plan(cache, [ask], **kw)
    after = _plan(cache, [ask], epoch=EPOCH + 1, **kw)
    assert _sh(same, "ENRG") == 190
    assert (_sh(after, "ENRG") or 0) < _sh(same, "ENRG")


def test_the_sector_side_stays_exact_so_an_unrelated_sector_is_not_cut_after_a_trade():
    df, cache, grow = _stamped_cache()
    ask = _ask("HLTH", 150, sector="Health", group_room={"set": None, "as_of": None, "worst": False})
    kw = dict(mode="analysis", grow=grow, port_df=df, wl_members=set(), wl_ready={},
              link_states=_all_clear)
    assert _sh(_plan(cache, [ask], epoch=EPOCH + 1, **kw), "HLTH") >= 1
    assert _sh(_plan(cache, [ask], epoch=EPOCH + 1, **kw), "HLTH") == _sh(_plan(cache, [ask], **kw), "HLTH")


def test_an_etf_pick_is_not_charged_to_every_sector_bucket_after_a_trade():
    df = _t2_frame()
    etf = _pick("ETF1", 90, 50)
    etf.update(asset_type="etf", sector=None, sector_exempt=True)
    cache, grow = _home([etf], port_df=df)
    row = cache["bucket_of"].get("ETF1")
    assert row is not None and row["sector_exempt"] is True
    ask = _ask("ENRG", 150, sector="Energy", group_room={"set": None, "as_of": None, "worst": False})
    kw = dict(mode="analysis", grow=grow, port_df=df, wl_members=set(), wl_ready={},
              link_states=_all_clear)
    assert _sh(_plan(cache, [ask], epoch=EPOCH + 1, **kw), "ENRG") == _sh(_plan(cache, [ask], **kw), "ENRG") == 150


# ═══ 8. budget_view additive parameters ═════════════════════════════════════
def test_size_others_default_is_byte_identical_to_the_call_without_it():
    cache, _ = _home([_pick("GP", 80, 24)], _lane([_lcard("LN", 75)]))
    asks = [_ask("GP"), _ask("LN"), _ask("NEW"), _ask("NOPS", 0)]
    for kw in ({}, {"independent": True}, {"mirror_gt": True}, {"mirror_gt": True, "independent": True}):
        a = bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, asks, port_df=cap_room.NOT_WIRED, **kw)
        b = bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, asks, port_df=cap_room.NOT_WIRED,
                               size_others=True, room_links=None, **kw)
        assert a == b


def test_size_others_false_row_shape_and_scope():
    allocs = {"EM": _alloc(22, source="scan:morning"),
              "RL": _alloc(10, released="2026-12-28T15:00:00+00:00")}
    cache, _ = _home([_pick("GP", 80, 24)], _lane([_lcard("LN", 75)]), allocs=allocs)
    out = bv.plan_downstream(INPUTS, NO_TRADES, allocs, cache, TODAY, NOW,
                             [_ask("GP"), _ask("LN"), _ask("EM"), _ask("RL"), _ask("NEW"), _ask("NOPS", 0)],
                             mirror_gt=True, size_others=False, port_df=cap_room.NOT_WIRED)
    for tk in ("NEW", "NOPS"):
        assert out["results"][tk] == {"status": "not_in_day_list", "ps": None, "note": None,
                                      "not_candidate": True}
    assert bv.NOT_IN_DAY_LIST == ps.NOT_IN_DAY_LIST == "not_in_day_list"
    assert _sh(out, "GP") == 24 and _sh(out, "LN") == 24
    assert out["results"]["EM"]["status"] == dbud.BUDGET_RESERVED
    assert out["results"]["RL"]["exhausted_by"] == dbud.EXHAUSTED_BY_RELEASED       # released stays read


def test_size_others_false_without_homes_list_keeps_the_home_not_loaded_path():
    out = bv.plan_downstream(INPUTS, NO_TRADES, {}, None, TODAY, NOW, [_ask("NEW")],
                             mirror_gt=True, size_others=False, port_df=cap_room.NOT_WIRED)
    assert out["reason"] == bv.HOME_NOT_LOADED_WHY and out["results"]["NEW"]["status"] == dbud.BUDGET_UNKNOWN


def test_room_links_reach_build_rooms(monkeypatch):
    seen = {}
    real = cap_room.build_rooms

    def spy(frame, items, links=None, extra_committed=None):
        seen["links"] = links
        return real(frame, items, links, extra_committed)
    monkeypatch.setattr(cap_room, "build_rooms", spy)
    df, cache, _ = _stamped_cache()
    bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, [_ask("XX")], mirror_gt=True, port_df=df)
    assert seen["links"] is None                                                    # today's call
    links = {"XX": ["HE"]}
    bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, [_ask("XX")], mirror_gt=True,
                       port_df=df, room_links=links)
    assert seen["links"] is links
    seen.clear()
    bv.plan_downstream(INPUTS, NO_TRADES, {}, cache, TODAY, NOW, [_ask("XX")], mirror_gt=True,
                       independent=True, port_df=df, room_links=links)
    assert seen["links"] is links                                                   # the independent path too


# ═══ 9. AST pins and versions ═══════════════════════════════════════════════
_NEVER_IMPORT = ("entry_eligibility", "watchlist_advisor", "watchlist_card", "recommendations_history",
                 "gate_ledger", "headless_alert_engine")


@pytest.mark.parametrize("target", ["page_sizing", "watchlist_mirror"])
def test_the_session_hold_never_reaches_a_check_or_the_cron(target):
    files = [ROOT / "stock_analyzer" / f"{m}.py" for m in _NEVER_IMPORT] + [ROOT / "cron_runner.py"]
    for f in files:
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""] + [a.name for a in node.names]
            assert not any(n.split(".")[-1] == target for n in names), f"{f.name} imports {target}"


def test_the_sizing_versions_stay_14_and_equal():
    assert daily_briefing.SIZING_FORMULA_VERSION == dbud.BUDGET_SIZING_VERSION == 14


def test_page_sizing_has_no_threshold_literal_of_its_own():
    src = (ROOT / "stock_analyzer" / "page_sizing.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    nums = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
            and isinstance(n.value, (int, float)) and not isinstance(n.value, bool)}
    assert nums <= {0, 1, 12}, nums                    # a share floor, a clock face; no policy value


# ═══════════ the session badges are one closed set (the Scanner's badge classifier reads literals) ═══════════
def test_session_badges_are_the_closed_literal_set():
    from zoneinfo import ZoneInfo
    from stock_analyzer import buy_decision as bd
    et = ZoneInfo("America/New_York")
    clocks = [datetime.datetime(2026, 12, 28, 9, 29, 59, tzinfo=et),    # pre-open
              datetime.datetime(2026, 12, 28, 16, 0, tzinfo=et),        # after the close
              datetime.datetime(2026, 12, 26, 12, 0, tzinfo=et),        # Saturday
              datetime.datetime(2026, 12, 25, 12, 0, tzinfo=et),        # holiday
              datetime.datetime(2026, 12, 28, 10, 0)]                   # naive -> unknown
    seen = set()
    for c in clocks:
        hold = ps.session_hold(c)
        assert hold is not None
        seen.add(hold["badge"])
        # both renderers keep the badge exactly (no fall-through to "No decision")
        assert bd._budget_gate(None, True, "T", session=hold)["badge"] == hold["badge"]
        row = {"status": ps.SESSION_HELD, "ps": None, "note": hold["line"],
               "badge": hold["badge"], "title": hold["title"], "session_hold": True}
        assert bs._page_row_view(row)["badge"] == hold["badge"]
    assert seen == {"Before the open", "Market closed", "No decision"}
    # an unexpected badge fails closed
    assert bd._budget_gate(None, True, "T", session={"badge": "Open", "title": "x"})["badge"] == "No decision"

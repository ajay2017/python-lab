"""In-app (Home / Grow Today) wiring of the daily new-position budget.

The DECISION lives in `daily_budget` (allocate / apply_to_sizing); this module
is the pure glue the app calls so none of it sits untested in app.py:

  * `postpass`            -- budget a Daily Brief's Grow Today picks + adds and
                             build the `_new_position_budget_cache` value.
  * `card_note`           -- which per-card note a (budget-adjusted) sizing
                             dict gets, via `hold_reasons.budget_note`.
  * `status_line_text` / `over_line_text` -- the panel-level wording.
  * `held_by_caption`     -- the "Today's used budget includes the 9:50 AM email:
                             CVX 6 sh -- not logged yet." line (BuyWindowSplit 1a-ii; the
                             decision lives in `budget_room`, display only).
  * `risk_footer`         -- the Grow Today "if every stop hits" footer, totalled
                             from the FINAL (post-cap, post-budget) sizes.
  * `rec_budget_state`    -- the `recommendations.rec_budget_state` code a
                             budget-adjusted sizing carries (mirror of
                             cron_runner._rec_budget_state, so an app-written
                             row and a cron-written row agree).

The app only READS allocations (the emails write them). Candidate order is the
shared `daily_budget.candidate_sort_key` (emailed allocations are locked and
consume nothing new; everything else is sized from what is left, composite
first, ETFs last), so the cron and the app agree on every emailed ticker's
shares.

NEVER mutates the brief it is given: the app memoizes the raw brief in
`_home_synth_cache`, which must stay budget-free (the budget depends on today's
trades and allocations, neither of which is in that memo's signature). New
dicts are built via `apply_to_sizing`.

Never raises: a failure withholds every budget-consuming size
(status budget_unknown) and publishes a `None` cache (the offline sentinel --
"couldn't check", never `{}`).

Decision-bearing, so it is a `_GATE_FILES` member like `daily_budget`.
"""
from __future__ import annotations

import math
import re

import pandas as pd

from stock_analyzer import (
    act_today_view, broker_frame, budget_room, cap_room, daily_budget, effective_capital,
    hold_reasons, leverage_limits, watchlist_lane,
)
from stock_analyzer.constants import (
    DAILY_NEW_POSITION_BUDGET_PCT,
    NET_CAPITAL_BROKER_GAP_NOTE_PCT,
)

# Sizing flags a budget-adjusted sizing dict can carry (the Grow Today card
# blocks must branch on every one -- tests/test_grow_sizing_note_markers.py).
BUDGET_CARD_FLAGS = ("budget_unknown", "budget_exhausted", "budget_capped",
                     "budget_reserved")

_WHY_CRASH = "the budget check failed"
_WHY_LANE_UNBUDGETED = "the day budget couldn't check this Watchlist name"
_MASK = "••••••"
_USD_RE = re.compile(r"\$[\d,]+")


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def rec_budget_state(sz) -> "str | None":
    """`recommendations.rec_budget_state` code for a budget-adjusted sizing
    dict; None when the budget did not touch it (a non-budget row keeps its
    pre-budget key set). Same table as cron_runner._rec_budget_state."""
    if not isinstance(sz, dict):
        return None
    # The post-trade room codes (ClusterWeightUncapped C5a) read BEFORE the generic flag a room cut
    # also sets: budget_room_held before budget_exhausted, budget_room_capped before budget_capped.
    kind = sz.get("budget_room_kind")
    for flag, code in (("budget_unknown", hold_reasons.BUDGET_UNKNOWN),
                       ("budget_leverage_held", hold_reasons.BUDGET_LEVERAGE_HELD),
                       ("budget_room_held", hold_reasons.room_code(kind, True)),
                       ("budget_exhausted", hold_reasons.BUDGET_EXHAUSTED),
                       ("budget_leverage_capped", hold_reasons.BUDGET_LEVERAGE_CAPPED),
                       ("budget_room_capped", hold_reasons.room_code(kind, False)),
                       ("budget_capped", hold_reasons.BUDGET_PARTIAL),
                       ("budget_reserved", hold_reasons.BUDGET_RESERVED)):
        if sz.get(flag):
            return code
    return None


# The one builder of the budget inputs lives in `effective_capital` (U7 C3): the
# budget must be fed the RAW journal net capital, never F-255's reconciled net.
# Kept here as an alias so `budget_view.budget_inputs(...)` callers keep working
# (`frame` defaults to None = no Robinhood check, the old behaviour).
budget_inputs = effective_capital.budget_inputs


def _price_of(item, kind, tk, price_map):
    p = _num(item.get("price"))
    if p is not None and p > 0:
        return p
    pm = _num((price_map or {}).get(tk))
    if pm is not None and pm > 0:
        return pm
    sz = item.get("sizing")
    if isinstance(sz, dict):
        sh, tc = _num(sz.get("shares")), _num(sz.get("total_cost"))
        if sh and tc and sh > 0 and tc > 0:
            return tc / sh
    return None


def lane_cards(grow) -> "list | None":
    """The Watchlist lane's ENTER_NOW cards (BuyWindowSplit Part 2 C3a-2): `grow["watchlist_lane"]`
    is a `watchlist_lane.decide` result (merged by `watchlist_lane.merge`). A list (maybe empty =
    checked, none) only when the lane is wired AND its state is "ok" with a well-formed card list;
    None for everything else (not wired, closed / held / not_yet / unread, a malformed lane): the
    `lane_tickers` meaning. What `allocate` is offered is `lane_offered` (a not-ok lane's emailed
    cards too)."""
    lane = grow.get("watchlist_lane") if isinstance(grow, dict) else None
    if not isinstance(lane, dict) or lane.get("state") != watchlist_lane.STATE_OK:
        return None
    cards = lane.get("cards")
    if not isinstance(cards, list) or any(not isinstance(c, dict) for c in cards):
        return None
    return [c for c in cards
            if c.get("action") == "ENTER_NOW" and str(c.get("ticker") or "").strip()]


def _price_held_tickers(grow, brief) -> "list | None":
    """The sorted, upper-cased tickers of `grow["price_held_picks"]` (XcheckGrowTodaySize C1); [] =
    checked, none held. None = unknown: no Grow Today dict, an offline-stub brief, or a dict
    without a well-formed `price_held_picks` list (never read as "none held"). Never raises."""
    try:
        if not isinstance(grow, dict) or act_today_view.is_offline_brief(brief):
            return None
        held = grow.get("price_held_picks")
        if not isinstance(held, list):
            return None
        return sorted({str(it.get("ticker") or "").strip().upper()
                       for it in held if isinstance(it, dict)} - {""})
    except Exception:
        return None


def _lane_listed(grow) -> list:
    """Every dict card of `grow["watchlist_lane"]` whatever its state (the sizes `postpass` must
    settle); [] when there is no lane or its card list is malformed."""
    lane = grow.get("watchlist_lane") if isinstance(grow, dict) else None
    cards = lane.get("cards") if isinstance(lane, dict) else None
    if not isinstance(cards, list) or any(not isinstance(c, dict) for c in cards):
        return []
    return cards


def lane_offered(grow, allocs=None) -> list:
    """The lane cards `allocate` is offered as candidates (C3a-2 review fix 1). An "ok" lane: every
    ENTER_NOW card (`lane_cards`). A lane in any other state (not_yet / unread: `decide` still
    returns the emailed names): only a card with `emailed` True whose ticker holds an UNRELEASED row
    in `allocs` (the strict allocations read; None / not a dict = none), so `allocate` returns its
    budget_reserved size (never re-sized) and its room is charged to its own buckets. No other card
    of a lane that isn't ok is ever offered. [] = nothing offered (not wired, closed / held, ...)."""
    lane = grow.get("watchlist_lane") if isinstance(grow, dict) else None
    if not isinstance(lane, dict):
        return []
    cards = _lane_listed(grow)
    enter = [c for c in cards
             if c.get("action") == "ENTER_NOW" and str(c.get("ticker") or "").strip()]
    if lane.get("state") == watchlist_lane.STATE_OK:
        return enter
    if not isinstance(allocs, dict):
        return []
    live = {str(k).strip().upper() for k, v in allocs.items()
            if isinstance(v, dict) and not v.get("released_at")}
    return [c for c in enter
            if c.get("emailed") is True and str(c.get("ticker")).strip().upper() in live]


def _lane_tier(card) -> float:
    """A lane card's own `tier`; a card without a readable one is locked when it holds an emailed
    size, else Still Ready."""
    t = _num(card.get("tier"))
    if t is not None:
        return t
    return watchlist_lane.TIER_LOCKED if card.get("emailed") else watchlist_lane.TIER_STILL_READY


def collect_candidates(grow, price_map=None, *, include_lane=False, allocs=None) -> list:
    """daily_budget candidate dicts for Grow Today's new picks and adds.
    A pick's composite is `composite_score` (its momentum is `score`); an
    add-to-winner's `score` IS its composite (same convention as the rec-log
    rows). Adds COUNT toward the budget (owner decision 1).

    `include_lane=True` (BuyWindowSplit Part 2 C3a-2) appends the Watchlist lane's ENTER_NOW cards
    (`lane_cards`) as kind `entry` candidates, after Grow Today's own: composite = the card's
    `score`, momentum None, `is_etf` from the card, price = the card's own price (then `price_map`),
    `sizing` = the card's F-255 sizing (`watchlist_lane.merge` attaches it), the card's `tier`
    (-1 locked / 1 Still Ready) so `daily_budget.candidate_sort_key` orders locked -> Grow -> Still
    Ready, its `sector` / `sector_exempt` / `group_room` room stamps, and `lane` True so a caller
    can tell it from a Grow Today candidate. A locked card (it holds an emailed size) is still a
    candidate: `allocate` returns its allocation as budget_reserved (never re-sized, charged once
    to its own buckets). A ticker Grow Today already decided is not offered twice. Only an "ok"
    lane offers its cards; a lane in another state offers just its emailed cards that hold an
    unreleased row in `allocs` (`lane_offered`). The default (False) returns exactly what it always
    did."""
    out = []
    if not isinstance(grow, dict):
        return out
    for kind, key in (("pick", "new_picks"), ("add", "add_positions")):
        lst = grow.get(key)
        for it in (lst if isinstance(lst, list) else []):
            if not isinstance(it, dict):
                continue
            tk = str(it.get("ticker") or "").strip().upper()
            if not tk:
                continue
            if kind == "pick":
                comp, mom = it.get("composite_score"), it.get("score")
            else:
                comp, mom = it.get("score"), None
            cand = {
                "ticker": tk, "composite": comp, "momentum": mom,
                "is_etf": it.get("asset_type") == "etf",
                "price": _price_of(it, kind, tk, price_map),
                "sizing": it.get("sizing"),
            }
            # ClusterWeightUncapped C5a: the sector and the group stamp the post-trade rooms read
            # (only when the item carries them, so an unstamped item is the candidate it always was).
            for stamp_key in ("sector", "group_room"):
                if stamp_key in it:
                    cand[stamp_key] = it.get(stamp_key)
            out.append(cand)
    if include_lane:
        seen = {c["ticker"] for c in out}
        for card in lane_offered(grow, allocs):
            tk = str(card.get("ticker") or "").strip().upper()
            if tk in seen:
                continue
            seen.add(tk)
            cand = {
                "ticker": tk, "composite": card.get("score"), "momentum": None,
                "is_etf": bool(card.get("is_etf")),
                "price": _price_of(card, "entry", tk, price_map),
                "sizing": card.get("sizing"),
                "tier": _lane_tier(card), "lane": True,
            }
            _copy_room_stamps(card, cand)
            out.append(cand)
    return out


def _withhold_all(brief, why):
    """Brief copy with every real size withheld (budget_unknown); the BUY
    calls themselves are untouched."""
    if not isinstance(brief, dict) or not isinstance(brief.get("grow_today"), dict):
        return brief
    grow = brief["grow_today"]
    new_grow = dict(grow)
    for key in ("new_picks", "add_positions"):
        lst = grow.get(key)
        if not isinstance(lst, list):
            continue
        new_list = []
        for it in lst:
            sz = it.get("sizing") if isinstance(it, dict) else None
            if isinstance(sz, dict) and "shares" in sz:
                it = dict(it)
                it["sizing"] = daily_budget.apply_to_sizing(
                    sz, {"status": daily_budget.BUDGET_UNKNOWN, "reason": why})
            new_list.append(it)
        new_grow[key] = new_list
    lane = grow.get("watchlist_lane")
    if isinstance(lane, dict) and isinstance(lane.get("cards"), list):
        # C3a-2: a lane card's size is withheld the same way (its buy call is untouched)
        new_lane = dict(lane)
        new_cards = []
        for it in lane["cards"]:
            sz = it.get("sizing") if isinstance(it, dict) else None
            if isinstance(sz, dict) and "shares" in sz:
                it = dict(it)
                it["sizing"] = daily_budget.apply_to_sizing(
                    sz, {"status": daily_budget.BUDGET_UNKNOWN, "reason": why})
            new_cards.append(it)
        new_lane["cards"] = new_cards
        new_grow["watchlist_lane"] = new_lane
    out = dict(brief)
    out["grow_today"] = new_grow
    return out


def grow_items(grow) -> list:
    """Every item Grow Today decided (new picks, adds, overflow picks), list-safe: what the
    post-trade rooms read a name's sector and group stamp from (an overflow pick is not sized here
    but its emailed size, if any, is an allocation the rooms charge to its own buckets)."""
    out: list = []
    if isinstance(grow, dict):
        for key in ("new_picks", "add_positions", "overflow_picks"):
            lst = grow.get(key)
            out.extend(it for it in (lst if isinstance(lst, list) else []) if isinstance(it, dict))
    return out


def lane_room_items(grow, allocs=None) -> list:
    """The Watchlist lane's cards as `cap_room.build_rooms` items (C3a-2): each card copied, an ETF
    card (`is_etf`, which `watchlist_lane.decide` also sets from the run record) stamped
    `asset_type` "etf" so its sector is exempt exactly as `allocate`'s own candidate meta reads it.
    The cards `lane_offered` offers (an ok lane's, or a not-ok lane's emailed ones); else empty."""
    out = []
    for card in lane_offered(grow, allocs):
        it = dict(card)
        if it.get("is_etf"):
            it["asset_type"] = "etf"
        out.append(it)
    return out


def grow_rooms(grow, port_df, include_lane=False, allocs=None):
    """The `rooms` input of `daily_budget.allocate` for Home's Grow Today (ClusterWeightUncapped
    C5b): `cap_room.NOT_WIRED` when `port_df` is `cap_room.NOT_WIRED` (the pre-C5 behaviour, tests
    only); otherwise the frame of `port_df` (None / a bad frame = unreadable, which withholds every
    size) and the meta of every Grow Today item with the run's candidate links (`grow["room_links"]`,
    OQ3) applied. The cron builds the same thing through `cap_room.build_rooms`. `include_lane`
    (C3a-2) adds the Watchlist lane's cards after Grow Today's items (a Grow Today item wins a
    ticker), so `bucket_of` stamps a lane size with its own buckets; False = exactly as before."""
    if port_df is cap_room.NOT_WIRED:
        return cap_room.NOT_WIRED
    items = grow_items(grow)
    if include_lane:
        items = items + lane_room_items(grow, allocs)
    return cap_room.build_rooms(
        cap_room.frame_of(port_df), items,
        grow.get("room_links") if isinstance(grow, dict) else None)


def rooms_cache(res, rooms) -> "dict | None":
    """The `rooms` field of `_new_position_budget_cache`: {"state": "ok", "reason": None,
    "groups": [...], "sectors": [...]} (`cap_room.Ledger.summary`, percentages of the gross) when
    the rooms were built and sized; None when they weren't wired or couldn't be built (the offline
    sentinel, never an empty summary)."""
    summ = res.get("rooms") if isinstance(res, dict) else None
    if rooms is cap_room.NOT_WIRED or not isinstance(summ, dict):
        return None
    return {"state": "ok", "reason": None, **summ}


def bucket_of(cands, rooms, res) -> "dict | None":
    """{TICKER: {"sector", "sector_exempt", "group_set"}} (`cap_room.row_stamp`) of every
    candidate this render sized, from the rooms' meta, so C5c can charge Grow Today's sizes to
    their buckets. None exactly when `rooms_cache(res, rooms)` is None (the rooms weren't wired, or
    couldn't be built or sized): the two cache fields share one "couldn't check" meaning."""
    if rooms_cache(res, rooms) is None or not cap_room.usable(rooms):
        return None
    meta = rooms["meta"]
    return {c["ticker"]: cap_room.row_stamp(meta.get(c["ticker"])) for c in cands}


def _without_logged_lane(grow, logged):
    """`grow` with the Watchlist lane's cards for tickers bought today (`logged`: the keys of
    `daily_budget.buys_on_et_day`) removed, for the budget's OFFER only. A NEW dict; `grow` is never
    mutated. `grow` unchanged (same object) when there is no lane, no card, `logged` is None / empty
    (an unreadable log withholds every size in `allocate` itself) or no card matches."""
    lane = grow.get("watchlist_lane") if isinstance(grow, dict) else None
    if not isinstance(lane, dict) or not isinstance(logged, dict) or not logged:
        return grow
    cards = _lane_listed(grow)
    skip = {str(t).strip().upper() for t in logged}
    keep = [c for c in cards if str(c.get("ticker") or "").strip().upper() not in skip]
    if len(keep) == len(cards):
        return grow
    new_lane = dict(lane)
    new_lane["cards"] = keep
    out = dict(grow)
    out["watchlist_lane"] = new_lane
    return out


def postpass(brief, inputs, trades_df, allocs, today, now, price_map=None,
             port_df=cap_room.NOT_WIRED) -> dict:
    """Budget `brief`'s Grow Today picks + adds. Returns
    {"brief": new brief (the input is never mutated), "cache": dict | None,
     "crashed": str | None}.

    `inputs` is `effective_capital.resolve(...)["budget_inputs"]` (the raw
    journal pair + the Robinhood frame); `trades_df` is the STRICT trades read
    (None = unreadable) and `allocs` the strict allocations read (None =
    unreadable) -- either None withholds every budget-consuming size. `port_df`
    (ClusterWeightUncapped C5b) is the holdings frame the Brief was priced from: it builds the
    post-trade sector and group rooms (`grow_rooms`); `cap_room.NOT_WIRED` (the default, tests
    only) sizes without them, None / an unreadable frame withholds every size. `today`
    a plain ET date, `now` a tz-aware datetime. `brief` may be None / an
    offline stub (no `grow_today` dict): the budget is still computed (the
    other surfaces read it) and the brief is returned untouched.

    `cache` is None whenever the budget could not be checked (state unknown or
    a crash) -- the offline sentinel; a dict only for state "ok"/"called"."""
    try:
        bi = inputs if isinstance(inputs, dict) else {}
        logged = daily_budget.buys_on_et_day(trades_df, today)
        basis = effective_capital.reconciled_basis(bi, trades_df, today, now)
        grow = brief.get("grow_today") if isinstance(brief, dict) else None
        # C3a-2: the Watchlist lane's cards (merged into `grow["watchlist_lane"]`) are candidates too,
        # ordered by `tier`; a lane candidate carries `lane` True and is never a Grow Today ticker.
        # C3b-2 (Opus r2): a lane card for a name bought today is never offered (`allocate` reserves an
        # allocation only for a ticker NOT in `logged`, so it would be sized fresh at tier -1). Its raw
        # size then falls to the fail-closed sweep below, never leaving here unbudgeted.
        offer = _without_logged_lane(grow, logged)
        cands = collect_candidates(offer, price_map, include_lane=True, allocs=allocs)
        lane_set = {c["ticker"] for c in cands if c.get("lane")}
        rooms = grow_rooms(offer, port_df, include_lane=True, allocs=allocs)
        res = daily_budget.allocate(basis, logged, allocs, cands, rooms=rooms)
        per = res["per_ticker"]

        new_brief = brief
        if isinstance(grow, dict):
            new_grow = dict(grow)
            for key in ("new_picks", "add_positions"):
                lst = grow.get(key)
                if not isinstance(lst, list):
                    continue
                new_list = []
                for it in lst:
                    sz = it.get("sizing") if isinstance(it, dict) else None
                    if isinstance(sz, dict) and sz:
                        tk = str(it.get("ticker") or "").strip().upper()
                        it = dict(it)
                        it["sizing"] = daily_budget.apply_to_sizing(sz, per.get(tk))
                    new_list.append(it)
                new_grow[key] = new_list
            listed = _lane_listed(grow)
            if listed:
                new_cards = []
                for it in listed:
                    sz = it.get("sizing")
                    tk = str(it.get("ticker") or "").strip().upper()
                    if tk in lane_set and isinstance(sz, dict) and sz:
                        it = dict(it)
                        it["sizing"] = daily_budget.apply_to_sizing(sz, per.get(tk))
                    elif isinstance(sz, dict) and "shares" in sz:
                        # Fail-closed sweep (C3a-2 review fix 1): a lane card in ANY state with a raw
                        # F-255 size that the budget was not asked about (a not-ok lane's unlocked
                        # card, a card hidden because Grow Today already has the ticker) never
                        # leaves here carrying that size.
                        it = dict(it)
                        it["sizing"] = daily_budget.apply_to_sizing(
                            sz, {"status": daily_budget.BUDGET_UNKNOWN, "reason": _WHY_LANE_UNBUDGETED})
                    new_cards.append(it)
                new_lane = dict(grow["watchlist_lane"])
                new_lane["cards"] = new_cards
                new_grow["watchlist_lane"] = new_lane
            new_brief = dict(brief)
            new_brief["grow_today"] = new_grow

        if res["state"] not in ("ok", "called"):
            return {"brief": new_brief, "cache": None, "crashed": None}
        # BuyWindowSplit 1a-ii: the emailed sizes the used budget includes (display only) and whether any
        # card THIS render sized was cut by it. Read from the post-budget lists.
        limited = False
        if isinstance(new_brief, dict) and isinstance(new_brief.get("grow_today"), dict):
            for key in ("new_picks", "add_positions"):
                lst = new_brief["grow_today"].get(key)
                limited = limited or any(
                    isinstance(it, dict) and budget_room.limited_sizing(it.get("sizing"))
                    for it in (lst if isinstance(lst, list) else []))
            # every lane card in any state: the same set the sweep above settled
            limited = limited or any(
                budget_room.limited_sizing(it.get("sizing"))
                for it in _lane_listed(new_brief["grow_today"]))
        cache = {
            "state": res["state"],
            "reason": res.get("reason") or basis.get("reason"),
            "basis": basis.get("basis"),
            "lag_adjustment": basis.get("lag_adjustment"),
            "lag_uncertain": basis.get("lag_uncertain"),
            "lag_uncertain_tickers": basis.get("lag_uncertain_tickers"),
            **effective_capital.broker_fields(basis),
            "budget": res.get("budget"),
            "used_logged": res.get("used_logged"),
            "used_allocated": res.get("used_allocated"),
            "used_list": res.get("used_list"),
            "left": res.get("left"),
            "leverage_left": res.get("leverage_left"),
            "pct_used": res.get("pct_used"),
            "over_budget": bool(res.get("over_budget")),
            "over_line_pct": _over_line_pct(res, basis),
            "per_ticker": per,
            # C5b: the post-trade sector / group rooms (None = not built) and every candidate's
            # bucket stamp, so C5c can charge Grow Today's sizes to their buckets.
            "rooms": rooms_cache(res, rooms),
            "bucket_of": bucket_of(cands, rooms, res),
            "holders": budget_room.holders(allocs, logged),
            "limited": limited,
            # Every Grow Today candidate (pick or add) this render sized, so the
            # Watchlist / Analysis can apply the one-share-count-per-ticker rule.
            # None = no Grow Today list was available (offline stub / no brief):
            # "unknown", never "no picks" ([] is the checked-and-empty answer).
            # An offline-stub brief carries `grow_today: {}` (a dict) but was
            # never built -- that is UNKNOWN, not "checked, no picks".
            # Grow Today's own tickers ONLY: a lane name never joins this list (G-40 and the R:R
            # leg read it through `entry_rr_hold.in_lane`; the lane is `lane_tickers`).
            "grow_tickers": (None if (not isinstance(grow, dict)
                                      or act_today_view.is_offline_brief(brief))
                             else sorted({c["ticker"] for c in cands if not c.get("lane")})),
            # C3a-2: the Watchlist lane's names this render offered the budget (locked and Still Ready).
            # None = the lane isn't wired or isn't an "ok" one (unknown, never "none"); [] = checked,
            # none ENTER_NOW. Only `_plan`'s one-share-count rule reads the union with `grow_tickers`.
            "lane_tickers": (None if (not isinstance(grow, dict)
                                      or act_today_view.is_offline_brief(brief)
                                      or lane_cards(grow) is None)
                             else sorted(lane_set)),
            # XcheckGrowTodaySize C1: the tickers Grow Today HELD today because their two price
            # sources disagree (`grow["price_held_picks"]`; [] = checked, none). Grow's own call on
            # such a name is a hold, so `entry_rr_hold.in_lane` refuses the Grow-lane exemption for it
            # and the surface applies its own legs (F-385 price hold, G-40 stretch, the R:R bar).
            # None = unknown (no brief / offline stub / a Grow Today dict without the key): never "none".
            "price_held": _price_held_tickers(grow, brief),
            "grow_state": ("offline" if act_today_view.is_offline_brief(brief)
                           else ("ok" if isinstance(grow, dict) else "none")),
            "day": today.isoformat() if hasattr(today, "isoformat") else str(today),
            "computed_at": now.isoformat() if hasattr(now, "isoformat") else str(now),
        }
        return {"brief": new_brief, "cache": cache, "crashed": None}
    except Exception as exc:  # never raise into a render
        return {"brief": _withhold_all(brief, _WHY_CRASH), "cache": None,
                "crashed": f"{type(exc).__name__}: {str(exc)[:120]}"}


def _over_line_pct(res, basis):
    """Logged buys ALONE above the budget (same rule as the email path)."""
    b = _num(basis.get("basis"))
    if (res.get("state") == "ok" and b and b > 0 and res.get("budget") is not None
            and (res.get("used_logged") or 0.0) > res["budget"] + 1e-9):
        return res["used_logged"] / b * 100.0
    return None


def card_note(sz, kind, called=False) -> "str | None":
    """Note text for a (budget-adjusted) sizing dict, or None when the budget
    left it alone. `kind` is "pick" (a new-position card: an exhausted pick
    reads "One of today's picks -- not sized...") or "add" (an add-to-winner:
    plain "Not sized..."); `called` is the cache's margin-called state. A sizing the
    leverage limit held (`budget_leverage_held`: at the limit, or the room under it buys
    no size) reads as leverage whatever `called` says; one the leverage room cut
    (`budget_leverage_capped`) reads "Sized from the room left under your X× leverage
    limit — n of m shares". A sizing the remainder floor cut
    (`budget_floor_held`, BuyWindowSplit 1a) reads "buys only n of its m shares". A
    sizing the owner released (`budget_released`, BuyWindowSplit 1b) reads "You marked
    this 'Not buying today' at 10:12 AM." whatever `kind` says."""
    if not isinstance(sz, dict):
        return None
    if sz.get("budget_leverage_held"):
        return hold_reasons.budget_note(
            hold_reasons.BUDGET_LEVERAGE_HELD,
            {"why": sz.get("budget_reason"), "kind": sz.get("budget_leverage_by"),
             "limit": sz.get("budget_leverage_max"), "n": sz.get("budget_floor_shares"),
             "m": sz.get("budget_full_shares")})
    if sz.get("budget_unknown"):
        return hold_reasons.budget_note(
            hold_reasons.BUDGET_UNKNOWN, {"why": sz.get("budget_reason")})
    if sz.get("budget_released"):
        # BuyWindowSplit 1b: the owner said "Not buying today" (allocate never emits it
        # in a called state, so no `called` context is needed).
        return budget_room.released_note(sz.get("budget_released_at"))
    room_note = hold_reasons.room_note_from_sizing(sz)
    if room_note:
        # ClusterWeightUncapped C5a: the sector / group room held or cut it. Read ahead of the
        # generic budget_exhausted / budget_capped a room cut also sets (never "budget used up").
        return room_note
    if sz.get("budget_floor_held"):
        # BuyWindowSplit 1a: the remainder floor (a `called` context still wins in budget_note).
        return hold_reasons.budget_note(hold_reasons.BUDGET_EXHAUSTED, {
            "floor": True, "n": sz.get("budget_floor_shares"),
            "m": sz.get("budget_full_shares"), "is_pick": kind == "pick",
            "called": bool(called)})
    if sz.get("budget_exhausted"):
        return hold_reasons.budget_note(
            hold_reasons.BUDGET_EXHAUSTED,
            {"is_pick": kind == "pick", "called": bool(called)})
    if sz.get("budget_capped") and sz.get("budget_leverage_capped"):
        return hold_reasons.budget_note(
            hold_reasons.BUDGET_LEVERAGE_CAPPED,
            {"n": sz.get("shares"), "m": sz.get("budget_uncapped_shares"),
             "limit": sz.get("budget_leverage_max")})
    if sz.get("budget_capped"):
        return hold_reasons.budget_note(
            hold_reasons.BUDGET_PARTIAL,
            {"n": sz.get("shares"), "m": sz.get("budget_uncapped_shares")})
    if sz.get("budget_reserved"):
        return hold_reasons.budget_note(hold_reasons.BUDGET_RESERVED)
    return None


def leverage_banner(cache) -> "str | None":
    """The "⛔ Not buying today: account leverage is ..." banner when the leverage
    limit holds today's sizes (`cache` = the Home budget cache or a
    `plan_downstream` summary, both carrying `called_by` / `leverage` /
    `leverage_max` / `basis_source`); None for anything else (a clear book, a net
    capital at or below zero, an unknown or missing cache). No dollar amounts."""
    if (not isinstance(cache, dict) or cache.get("state") != "called"
            or cache.get("called_by") != leverage_limits.CALLED_BY):
        return None
    text = hold_reasons.leverage_banner_text(
        cache.get("leverage"), cache.get("basis_source"), cache.get("leverage_max"))
    clause = leverage_limits.tier_clause(cache)      # LeverageLimits C4: why the limit is lower
    return text + (" " + clause if clause else "")


def status_line_text(cache, mask=False, list_label="this list") -> "str | None":
    """Panel status line, or None when the budget couldn't be checked / is
    called (the per-card notes carry the reason). `mask` hides the dollar
    amounts (privacy mode); percentages stay. `list_label` names what the
    "listed" amount covers on that surface."""
    if not isinstance(cache, dict) or cache.get("state") != "ok":
        return None
    line = hold_reasons.budget_status_line(
        cache.get("pct_used"), cache.get("used_logged"),
        cache.get("used_allocated"), cache.get("used_list"), cache.get("left"),
        list_label=list_label)
    # LeverageLimits B: leverage against the limit and the room under it (masked with the
    # rest; a missing figure says nothing).
    line += hold_reasons.leverage_status_suffix(
        cache.get("leverage"), cache.get("leverage_max"), cache.get("leverage_left"))
    clause = leverage_limits.tier_clause(cache)      # LeverageLimits C4: the drawdown tier
    if clause:
        line += " · " + clause
    # U7 C3: the Robinhood check's disclosure rides the status line, masked with
    # it (a missing `broker_rec` says nothing).
    line += broker_frame.disclosure_text(
        cache.get("broker_rec"), NET_CAPITAL_BROKER_GAP_NOTE_PCT)
    return _USD_RE.sub(_MASK, line) if mask else line


def lag_uncertain_text(cache, mask=False) -> "str | None":
    """'Budget basis may be up to $X low ...' when trades with NO fill time the
    app can place against the cash snapshot (left blank, or an import) leave the
    basis uncertain (RecTime C3), else
    None. `cache` is the Home budget cache or a `plan_downstream` summary; both
    carry `lag_uncertain` / `lag_uncertain_tickers` from `budget_basis`. Also
    said when the budget is "called" (a subtracted unknown BUY can be what
    pushed net capital to zero); an unchecked budget (None cache) says nothing,
    its per-card notes carry the reason. A missing / zero / unreadable figure
    says nothing. `mask` hides the dollar amount (privacy mode)."""
    if not isinstance(cache, dict) or cache.get("state") not in ("ok", "called"):
        return None
    amt = _num(cache.get("lag_uncertain"))
    tickers = cache.get("lag_uncertain_tickers")
    if amt is None or amt <= 0 or not tickers:
        return None
    names = [str(t) for t in tickers if str(t).strip()]
    if not names:
        return None
    many = len(names) > 1
    text = (f"Budget basis may be up to ${amt:,.0f} low until the next broker "
            f"sync after the trade{'s' if many else ''} (for an import, the "
            f"next day's): {', '.join(names)} {'have' if many else 'has'} no "
            "fill time the app can place against the cash snapshot (left "
            "blank, or an import).")
    return _USD_RE.sub(_MASK, text) if mask else text


def over_line_text(cache) -> "str | None":
    """'Logged buys alone are X% of net capital — above the daily budget' when
    logged buys alone exceed it; else None."""
    if not isinstance(cache, dict) or cache.get("state") != "ok":
        return None
    pct = cache.get("over_line_pct")
    return hold_reasons.budget_over_line(pct) if pct is not None else None


def held_by_caption(cache) -> "str | None":
    """'Today's used budget includes the 9:50 AM email: CVX 6 sh, WCC 3 sh -- not
    logged yet.' when a card was cut or withheld because the budget is used and
    emailed sizes are part of what is used; else None (a clean day, an unknown / called budget, an unreadable
    allocations or trades read). `cache` is the Home budget cache or a
    `plan_downstream` summary: both carry `state`, `holders`, `limited`. No dollar
    amounts. Display only."""
    if not isinstance(cache, dict):
        return None
    return budget_room.held_by_text(
        cache.get("holders"), cache.get("limited"), cache.get("state"))


# S-D C3: why a Grow Today setup carries no size. First matching flag wins.
_UNSIZED_WHY = (
    ("holding_unknown", "holding couldn't be checked"),
    ("room_infeasible", "no room left under the position cap"),
    ("ceiling_infeasible", "one share exceeds the single-name cap"),
    ("capital_infeasible", "one share exceeds the net-capital cap"),
    ("stop_infeasible", "price is at or below the stop"),
    ("portfolio_unknown", "portfolio value unknown"),
    ("budget_unknown", "the budget couldn't be checked"),
    # BuyWindowSplit 1b: the owner released it; before budget_exhausted (which it also sets).
    ("budget_released", hold_reasons.released_unsized_why()),
    ("budget_exhausted", "today's new-position budget is used up"),
)
_CALLED_WHY = "net capital is at or below zero"
_NO_SIZE_WHY = "no size"
_ACT_RISK_PREFIX = "⚠️ Resolve Act Today risk alerts before acting. "


def _unsized_why(sz, called=False) -> str:
    if isinstance(sz, dict):
        # A leverage hold is never "net capital is at or below zero" (nor "budget used up").
        if sz.get("budget_leverage_held"):
            return hold_reasons.leverage_unsized_why(
                sz.get("budget_leverage_by"), sz.get("budget_leverage_max"))
        # A post-trade sector / group room hold is never "budget used up" (C5a).
        if sz.get("budget_room_held"):
            return hold_reasons.room_unsized_why(
                sz.get("budget_room_kind"), sz.get("budget_room_by"), sz.get("budget_room_cap"))
        # Same wording logic as the cards: a margin-called budget exhaustion and
        # a capital_infeasible with no one-share % both mean net capital <= 0.
        if sz.get("capital_infeasible") and sz.get("one_share_capital_pct") is None:
            return _CALLED_WHY
        # BuyWindowSplit 1a: the remainder floor (a called context keeps its own reason).
        if sz.get("budget_floor_held") and not called:
            return hold_reasons.floor_unsized_why()
        if called and sz.get("budget_exhausted"):
            return _CALLED_WHY
        for flag, phrase in _UNSIZED_WHY:
            if sz.get(flag):
                return phrase
    return _NO_SIZE_WHY


def unsized_reason(sz, called=False) -> str:
    """The short no-size reason Grow Today's risk footer prints for a sizing dict (public for realloc_targets); same text as `_unsized_why`."""
    return _unsized_why(sz, called)


def _room_num(v):
    """A room figure as a finite float, None for a missing / NaN / boolean one."""
    return None if isinstance(v, bool) else _num(v)


def room_left(cache) -> "float | None":
    """The smaller of the day budget's `left` and the leverage room's `leverage_left` (a
    figure that is missing or unreadable is ignored); None when neither is readable."""
    if not isinstance(cache, dict):
        return None
    vals = [v for v in (_room_num(cache.get("left")), _room_num(cache.get("leverage_left")))
            if v is not None]
    return min(vals) if vals else None


def no_room_why(cache, today=None) -> "str | None":
    """Why no new position has room left today, or None. The Home budget cache must be
    state "ok" (any other state or a non-dict cache says nothing: nothing is claimed about a
    budget that wasn't read); with `today` given, a cache built on another ET day says
    nothing here (the caller's gate states "no decision"). The leverage room is checked
    first, so a tie names leverage: a real `leverage_left` at or below zero reads
    `leverage_unsized_why("room", leverage_max)`; else a real `left` at or below zero reads
    "today's new-position budget is used up". A missing / NaN / boolean figure is no claim."""
    if not isinstance(cache, dict) or cache.get("state") != "ok":
        return None
    if today is not None and cache.get("day") != (
            today.isoformat() if hasattr(today, "isoformat") else str(today)):
        return None
    lev = _room_num(cache.get("leverage_left"))
    if lev is not None and lev <= 0:
        return hold_reasons.leverage_unsized_why("room", cache.get("leverage_max"))
    left = _room_num(cache.get("left"))
    if left is not None and left <= 0:
        return unsized_reason({"budget_exhausted": True})
    return None


def no_room_left(cache) -> bool:
    """True when `no_room_why(cache)` has a reason: the Home budget cache is state "ok" and
    its `left` or `leverage_left` is a real number at or below zero."""
    return no_room_why(cache) is not None


def risk_footer(grow, mask=False, called=False) -> "dict | None":
    """Grow Today's risk footer, totalled from the FINAL sizes: pass the
    POST-BUDGET `grow_today` dict (`postpass` output). Setups are the new picks
    then the adds; a setup is sized when its sizing dict has finite shares > 0,
    and its risk is `total_cost - shares * stop` (never `actual_risk`: Grow
    Today sizing dicts carry none (`_position_size_for_render` doesn't copy it),
    and `apply_to_sizing` wouldn't rescale it on a partial trim anyway). Unsized setups
    are named with the reason. None when there is no list or no setup.
    {"state": "sized"|"partial"|"none_sized"|"unknown", "n_setups", "n_sized",
    "risk_dollars" (None unless sized/partial), "unsized": [{"ticker", "why"}],
    "act_risk", "text"}. `mask` hides dollar amounts; `called` is the budget cache's margin-called
    state (it changes the budget-exhausted reason). Never raises."""
    try:
        if not isinstance(grow, dict):
            return None
        setups = []
        for key in ("new_picks", "add_positions"):
            lst = grow.get(key)
            setups.extend(it for it in (lst if isinstance(lst, list) else [])
                          if isinstance(it, dict))
        if not setups:
            return None
        act_risk = bool(grow.get("risk_banner"))
        total, n_sized, bad = 0.0, 0, None  # bad: (ticker, "stop"|"below")
        unsized = []
        for it in setups:
            tk = str(it.get("ticker") or "").strip().upper() or "?"
            sz = it.get("sizing")
            sh = _num(sz.get("shares")) if isinstance(sz, dict) else None
            if sh is None or sh <= 0:
                unsized.append({"ticker": tk, "why": _unsized_why(sz, called)})
                continue
            n_sized += 1
            tc, stop = _num(sz.get("total_cost")), _num(sz.get("stop"))
            risk = (tc - sh * stop) if (tc and tc > 0 and stop and stop > 0) else None
            if risk is None or risk < 0:
                bad = bad or (tk, "stop" if risk is None else "below")
            else:
                total += risk
        n = len(setups)
        s = "" if n_sized == 1 else "s"
        no_size = ", ".join(f"{u['ticker']} ({u['why']})" for u in unsized)
        risk_dollars = None
        if bad is not None:
            state = "unknown"
            if bad[1] == "below":
                text = f"Couldn't total the risk: {bad[0]}'s price is already below its stop."
            else:
                text = f"Couldn't total the risk: {bad[0]} has a size but no usable stop."
        elif n_sized == 0:
            state = "none_sized"
            lead = ("The 1 setup above has no size today" if n == 1 else
                    f"None of the {n} setups above has a size today")
            text = (f"{lead}, so there's no risk total. No size: {no_size}.")
        else:
            risk_dollars = total
            x = f"{total:,.0f}"
            head = (f"If every stop hits, the {n_sized} sized setup{s} above "
                    f"{'loses' if n_sized == 1 else 'lose'} ~${x} in total")
            if unsized:
                state = "partial"
                text = (f"{head} ({n_sized} of {n} sized). That's the risk, not "
                        f"the cash to deploy. No size: {no_size}.")
            else:
                state = "sized"
                text = f"{head}. That's the risk, not the cash to deploy."
        if act_risk:
            text = _ACT_RISK_PREFIX + text
        if mask:
            text = _USD_RE.sub(_MASK, text)
        return {"state": state, "n_setups": n, "n_sized": n_sized,
                "risk_dollars": risk_dollars, "unsized": unsized,
                "act_risk": act_risk, "text": text}
    except Exception:
        return {"state": "unknown", "n_setups": 0, "n_sized": 0,
                "risk_dollars": None, "unsized": [], "act_risk": False,
                "text": "Couldn't total the risk for this list."}


# ---------------------------------------------------------------------------
# Watchlist / Analysis (chunk 5): sized from what is LEFT after the emailed
# allocations and today's Grow Today picks + adds (plan decision 4).
# ---------------------------------------------------------------------------
GROW_TODAY_SIZED_NOTE = "Sized in Grow Today today — see 🏠 Home"
# Prefix of the Watchlist note for a Grow Today name Grow Today itself did NOT size
# (budget used / budget unknown): the one-count rule still holds, but it is not "sized".
GROW_TODAY_UNSIZED_PREFIX = "In Grow Today today. "
GROW_TODAY_MIRROR_NOTE = "Same size as today's Grow Today card — see 🏠 Home"
# C3b-2: the same three notes for a name sized in Grow Today's 📋 Watchlist lane (not a Grow Today
# pick): `_gt_result(..., lane=True)` words it as the lane's size, never "Grow Today's card".
LANE_SIZED_NOTE = "Sized in Grow Today's 📋 Watchlist lane — see 🏠 Home"
LANE_UNSIZED_PREFIX = "In Grow Today's 📋 Watchlist lane today. "
LANE_MIRROR_NOTE = "Same size as today's Watchlist-lane card — see 🏠 Home"
HOME_NOT_LOADED_WHY = "today's Grow Today list isn't loaded — open 🏠 Home first"
GROW_OFFLINE_WHY = "today's Grow Today list couldn't be built"
# ClusterWeightUncapped C5c: the holdings frame the post-trade sector / group rooms are measured on
# couldn't be read (or, on 📈 Analysis / 🏠 Research, is stale): every size is withheld.
ROOMS_FRAME_WHY = ("the sector and group caps can't be measured until 🏠 Home rebuilds your "
                   "holdings")
# The stamps an ask carries for the rooms (`buy_size.ask_for`, `watchlist_asks`, `wl_plan_cache`).
_ROOM_STAMP_KEYS = ("sector", "sector_exempt", "group_room")

# BuyWindowSplit Part 2 C4a: the `_plan` row of an ask that is not one of today's candidates when the
# caller asks for no size of its own (`size_others=False`): `page_sizing` words it. One spelling.
NOT_IN_DAY_LIST = "not_in_day_list"

WL_MIRROR_NOTE = "Same size as on 📋 Watchlist"
WL_MISSING_NOTE = ("Doesn't yet count 📋 Watchlist's Ready-to-Enter names — open "
                   "📋 Watchlist to include them.")
WL_REQUIRED_WHY = "📋 Watchlist's Ready-to-Enter names aren't counted yet — open 📋 Watchlist first"

# Analysis without a fresh Watchlist plan: False (owner default (a)) = show
# Analysis's own size with WL_MISSING_NOTE; True (b) = withhold it instead.
# One switch -- tests pin both settings.
ANALYSIS_WITHHOLD_WITHOUT_WATCHLIST = False

_SIZED_STATUSES = (daily_budget.SIZED, daily_budget.BUDGET_PARTIAL)


def _copy_room_stamps(src, dst) -> None:
    """Copy the room stamps `src` carries onto `dst` (only the ones present; `group_room` is copied)."""
    for k in _ROOM_STAMP_KEYS:
        if k in src:
            v = src[k]
            dst[k] = dict(v) if k == "group_room" and isinstance(v, dict) else v


def _iso(d):
    return d.isoformat() if hasattr(d, "isoformat") else str(d)


def grow_list_known(cache, today) -> bool:
    """True only when Home published a budget cache DESCRIBING TODAY that
    carries a Grow Today ticker list. A cache from an earlier ET day, a None
    (couldn't check / Home not built), or one built without a brief is "we do
    not know today's Grow Today list" -- never trusted, never read as "no picks"."""
    return (isinstance(cache, dict) and cache.get("day") == _iso(today)
            and isinstance(cache.get("grow_tickers"), list)
            and isinstance(cache.get("per_ticker"), dict))


def scale_ps(ps, new_shares) -> dict:
    """Copy of a `risk.position_sizing` dict re-expressed at `new_shares`
    (shares, total_cost, actual_risk and the % fields scale together; the
    per-share figures and the cap flags are untouched). Input never mutated."""
    out = dict(ps) if isinstance(ps, dict) else {}
    old, new = _num(out.get("shares")), _num(new_shares)
    if not old or old <= 0 or new is None or new <= 0 or new == old:
        return out
    ratio = new / old
    out["shares"] = int(new)
    for key, nd in (("total_cost", 2), ("actual_risk", 2), ("portfolio_pct", 1),
                    ("capital_pct", 1), ("risk_pct_actual", 2)):
        v = _num(out.get(key))
        if v is not None:
            out[key] = round(v * ratio, nd)
    if "room_capped" in out:
        # S-D: a held add trimmed by the budget -- the post-trade % follows the
        # FINAL cost, and the holding is no longer what binds.
        ex = _num(out.get("existing_value")) or 0.0
        tc = _num(out.get("total_cost")) or 0.0
        pv, nc = _num(out.get("portfolio_value")), _num(out.get("net_capital"))
        if pv:
            out["post_portfolio_pct"] = round((ex + tc) / pv * 100, 1)
        else:
            out.pop("post_portfolio_pct", None)
        if nc and nc > 0:
            out["post_capital_pct"] = round((ex + tc) / nc * 100, 1)
        else:
            out.pop("post_capital_pct", None)
        out["room_capped"] = False
        out["room_binding"] = None
    return out


_LEVERAGE_EXHAUSTED_BY = (daily_budget.EXHAUSTED_BY_LEVERAGE,
                          daily_budget.EXHAUSTED_BY_LEVERAGE_FLOOR)
# The post-trade sector / group room's entry fields a result / relay copies (C5a).
_ROOM_FIELDS = ("room_label", "room_cap", "room_at_cap", "room_merged", "room_worst", "room_used",
                "room_holders")


def _room_ctx(entry) -> dict:
    """`hold_reasons.budget_note` context of a room-held entry (or a result / relay copy of it)."""
    floored = entry.get("exhausted_by") in (daily_budget.EXHAUSTED_BY_GROUP_FLOOR,
                                            daily_budget.EXHAUSTED_BY_SECTOR_FLOOR)
    return {"by": "floor" if floored else "room", "label": entry.get("room_label"),
            "cap": entry.get("room_cap"), "at_cap": entry.get("room_at_cap"),
            "merged": entry.get("room_merged"), "worst": entry.get("room_worst"), "used": entry.get("room_used"),
            "holders": entry.get("room_holders"),
            "n": entry.get("floor_shares"), "m": entry.get("uncapped_shares")}


def _ps_result(status, ps=None, note=None, entry=None):
    """One result dict. A result with no floor keeps exactly {status, ps, note}; when
    the source `entry` was cut by the remainder floor (BuyWindowSplit 1a) the result
    also carries `exhausted_by`, `floor_shares` and `uncapped_shares` from it, so a
    consumer one step downstream (Analysis mirroring the Watchlist, the scorecard
    cell) can still say the floor. An entry the owner released (BuyWindowSplit 1b) carries
    `exhausted_by` "released" and `released_at` the same way. The two leverage
    `exhausted_by` values (LeverageLimits B) carry `exhausted_by`, `floor_shares`,
    `uncapped_shares` and `leverage_max`; a partial the leverage room cut carries `cut_by`
    and `leverage_max`."""
    out = {"status": status, "ps": ps, "note": note}
    if isinstance(entry, dict) and entry.get("exhausted_by") in _LEVERAGE_EXHAUSTED_BY:
        out["exhausted_by"] = entry.get("exhausted_by")
        out["floor_shares"] = entry.get("floor_shares")
        out["uncapped_shares"] = entry.get("uncapped_shares")
        out["leverage_max"] = entry.get("leverage_max")
    if isinstance(entry, dict) and entry.get("cut_by"):
        out["cut_by"] = entry.get("cut_by")
        if entry.get("cut_by") == daily_budget.CUT_BY_LEVERAGE:
            out["leverage_max"] = entry.get("leverage_max")
    if isinstance(entry, dict) and (entry.get("exhausted_by") in daily_budget.ROOM_EXHAUSTED_BY
                                    or entry.get("cut_by") in daily_budget.ROOM_CUT_BY):
        # ClusterWeightUncapped C5a: the sector / group room's own fields ride the result.
        if entry.get("exhausted_by") in daily_budget.ROOM_EXHAUSTED_BY:
            out["exhausted_by"] = entry.get("exhausted_by")
            out["floor_shares"] = entry.get("floor_shares")
            out["uncapped_shares"] = entry.get("uncapped_shares")
        for k in _ROOM_FIELDS:
            out[k] = entry.get(k)
    if isinstance(entry, dict) and entry.get("exhausted_by") == daily_budget.EXHAUSTED_BY_RELEASED:
        out["exhausted_by"] = daily_budget.EXHAUSTED_BY_RELEASED
        out["released_at"] = entry.get("released_at")
    if isinstance(entry, dict) and entry.get("exhausted_by") == daily_budget.EXHAUSTED_BY_FLOOR:
        out["exhausted_by"] = daily_budget.EXHAUSTED_BY_FLOOR
        out["floor_shares"] = entry.get("floor_shares")
        out["uncapped_shares"] = entry.get("uncapped_shares")
    return out


def _exhausted_note(called, entry=None):
    """`entry` = the `allocate` per_ticker entry (or the Watchlist's copy of it): a
    `called_by` "leverage" on it makes the note read as the leverage hold, with the
    budget's own reason; an `exhausted_by` "leverage_room" / "leverage_floor" reads as the
    leverage room's hold (LeverageLimits B); an `exhausted_by` "remainder_floor" makes it
    read as the floor, with the shares the room would have bought (BuyWindowSplit 1a);
    an `exhausted_by` "released" reads as the owner's "Not buying today" (1b)."""
    ctx = {"is_pick": False, "called": bool(called)}
    if isinstance(entry, dict) and entry.get("called_by"):
        ctx["called_by"] = entry.get("called_by")
        ctx["why"] = entry.get("reason")
    elif isinstance(entry, dict) and entry.get("exhausted_by") in _LEVERAGE_EXHAUSTED_BY:
        return hold_reasons.budget_note(hold_reasons.BUDGET_LEVERAGE_HELD, {
            "kind": ("room" if entry["exhausted_by"] == daily_budget.EXHAUSTED_BY_LEVERAGE
                     else "floor"),
            "limit": entry.get("leverage_max"), "n": entry.get("floor_shares"),
            "m": entry.get("uncapped_shares")})
    elif isinstance(entry, dict) and entry.get("exhausted_by") in daily_budget.ROOM_EXHAUSTED_BY:
        # ClusterWeightUncapped C5a: the sector / group room's own hold, never "budget used".
        return hold_reasons.budget_note(
            hold_reasons.room_code(daily_budget.room_kind_of(entry["exhausted_by"]), True),
            _room_ctx(entry))
    elif isinstance(entry, dict) and entry.get("exhausted_by") == daily_budget.EXHAUSTED_BY_RELEASED:
        ctx["released"] = True
        ctx["clock"] = budget_room.released_clock(entry.get("released_at"))
    elif isinstance(entry, dict) and entry.get("exhausted_by") == daily_budget.EXHAUSTED_BY_FLOOR:
        ctx["floor"] = True
        ctx["n"] = entry.get("floor_shares")
        ctx["m"] = entry.get("uncapped_shares")
    return hold_reasons.budget_note(hold_reasons.BUDGET_EXHAUSTED, ctx)


def _unknown_note(why):
    return hold_reasons.budget_note(hold_reasons.BUDGET_UNKNOWN, {"why": why})


# AnalysisPlanGapsShowSize (b): a plan with no row for an asked ticker sizes nothing (never the
# raw F-255 size); 📈 Analysis states this note beside the withheld size.
MISSING_ROW_NOTE = _unknown_note("no budget result for this ticker")


# The columns of a Home `bucket_of` row a Grow Today pseudo-allocation carries (`cap_room.row_stamp`).
_BUCKET_KEYS = ("sector", "sector_exempt", "group_set")


def _room_unread_kind(rooms, cand, entry, result):
    """"sector" / "group" when `allocate` withheld this candidate's size ONLY because that side of
    its rooms couldn't be read, else None. Read off the entry's own reason (the sector first, the
    order `allocate` checks them), so a released, reserved or no-price entry is never overridden."""
    if (rooms is cap_room.NOT_WIRED or not isinstance(entry, dict)
            or entry.get("status") != daily_budget.BUDGET_UNKNOWN
            or result.get("status") != daily_budget.BUDGET_UNKNOWN or not cap_room.usable(rooms)):
        return None
    meta = rooms["meta"].get(str(cand.get("ticker") or "").upper())
    if not isinstance(meta, dict):
        return None
    for key, kind in (("sector", cap_room.KIND_SECTOR), ("group", cap_room.KIND_GROUP)):
        if meta.get(key) is cap_room.UNKNOWN and entry.get("reason") == cap_room.unknown_reason(kind):
            return kind
    return None


# What clears a size withheld because its sector / group couldn't be read (the clearing action
# differs by kind). The ONE place the clauses live: `room_unread_note` and `buy_size.research_gate`
# both read it, so the two can't drift.
ROOM_UNREAD_CLEARS = {
    cap_room.KIND_GROUP: "it clears when 🏠 Home's group check reads it",
    cap_room.KIND_SECTOR: "set its sector in the app to clear it",
}


def room_unread_note(kind) -> str:
    """The note of a size withheld because the ask's `kind` ("sector" / "group") couldn't be read
    for its cap (ClusterWeightUncapped C5c): the reason text comes from `cap_room`, the clearing
    clause from `ROOM_UNREAD_CLEARS`."""
    return f"No decision on a size: {cap_room.unknown_reason(kind)} — {ROOM_UNREAD_CLEARS[kind]}."


def room_unread_clear_line(kind) -> str:
    """The same clearing clause as a sentence of its own (the Research view's body)."""
    clause = ROOM_UNREAD_CLEARS[kind]
    return clause[0].upper() + clause[1:] + "."


def _from_entry(ps, entry, called):
    """Result for one non-Grow-Today ask from its `allocate` per_ticker entry."""
    entry = entry if isinstance(entry, dict) else {}
    status = entry.get("status")
    if status is None:  # no budget verdict at all: never the full F-255 size
        return _ps_result(daily_budget.BUDGET_UNKNOWN, None,
                          _unknown_note("no budget result for this ticker"))
    if status in (daily_budget.PASSTHROUGH, daily_budget.SIZED):
        return _ps_result(status, dict(ps))
    if status == daily_budget.BUDGET_UNKNOWN:
        return _ps_result(status, None, _unknown_note(entry.get("reason")))
    if status == daily_budget.BUDGET_EXHAUSTED:
        return _ps_result(status, None, _exhausted_note(called, entry), entry)
    sh = int(entry.get("shares") or 0)
    if sh < 1:  # defensive: never show a zero-share "size"
        return _ps_result(daily_budget.BUDGET_EXHAUSTED, None,
                          _exhausted_note(called, entry), entry)
    out = scale_ps(ps, sh)
    if status == daily_budget.BUDGET_PARTIAL:
        f255 = int(ps["shares"])
        out["budget_capped"] = True
        out["budget_uncapped_shares"] = f255
        if entry.get("cut_by") == daily_budget.CUT_BY_LEVERAGE:
            out["budget_leverage_capped"] = True
            return _ps_result(status, out, hold_reasons.budget_note(
                hold_reasons.BUDGET_LEVERAGE_CAPPED,
                {"n": sh, "m": f255, "limit": entry.get("leverage_max")}), entry)
        if entry.get("cut_by") in daily_budget.ROOM_CUT_BY:
            kind = daily_budget.room_kind_of(cut_by=entry.get("cut_by"))
            out["budget_room_capped"] = True
            out["budget_room_kind"] = kind
            out["budget_room_label"] = entry.get("room_label")
            out["budget_room_cap"] = entry.get("room_cap")
            out["budget_room_worst"] = bool(entry.get("room_worst"))
            return _ps_result(status, out, hold_reasons.budget_note(
                hold_reasons.room_code(kind, False),
                {"n": sh, "m": f255, "label": entry.get("room_label"),
                 "cap": entry.get("room_cap"), "worst": entry.get("room_worst")}), entry)
        return _ps_result(status, out, hold_reasons.budget_note(
            hold_reasons.BUDGET_PARTIAL, {"n": sh, "m": f255}))
    out["budget_reserved"] = True
    return _ps_result(status, out, hold_reasons.budget_note(hold_reasons.BUDGET_RESERVED))


def _gt_result(ps, entry, called, mirror, lane=False):
    """Result for an ask whose ticker is one of today's Grow Today candidates
    (one share count per ticker per day). Watchlist (`mirror` False) shows no
    count; Analysis (`mirror` True) shows Grow Today's own size, capped by its
    own F-255 size. `lane` True (C3b-2): the ticker is a 📋 Watchlist-lane card, not a Grow Today
    pick: the same results with the lane's own wording (`LANE_*` notes); False is unchanged."""
    entry = entry if isinstance(entry, dict) else {}
    status = entry.get("status")
    unsized_prefix = LANE_UNSIZED_PREFIX if lane else GROW_TODAY_UNSIZED_PREFIX
    if not mirror:
        # WatchlistGtSizedNoteBlind: say "sized" only when Grow Today sized it. A name
        # Grow Today could not size (budget used / unknown) reads that way here too.
        # Status stays "grow_today" (still no second count) so no caller re-branches.
        if status == daily_budget.BUDGET_EXHAUSTED:
            return _ps_result("grow_today", None,
                              unsized_prefix + _exhausted_note(called, entry), entry)
        if status == daily_budget.BUDGET_UNKNOWN:
            return _ps_result("grow_today", None,
                              unsized_prefix + _unknown_note(entry.get("reason")))
        return _ps_result("grow_today", None, LANE_SIZED_NOTE if lane else GROW_TODAY_SIZED_NOTE)
    gt_sh = _num(entry.get("shares"))
    if status in (daily_budget.SIZED, daily_budget.BUDGET_PARTIAL,
                  daily_budget.BUDGET_RESERVED) and gt_sh and gt_sh >= 1:
        shown = min(int(gt_sh), int(ps["shares"]))
        out = scale_ps(ps, shown)
        if lane:
            note = (LANE_MIRROR_NOTE if shown == int(gt_sh) else
                    f"Buy {shown}: 🏠 Home's 📋 From your Watchlist block sized {int(gt_sh)} at "
                    f"its price; at today's price the size limits allow {shown}.")
        else:
            note = (GROW_TODAY_MIRROR_NOTE if shown == int(gt_sh) else
                    f"Buy {shown}: 🏠 Grow Today sized {int(gt_sh)} at its price; "
                    f"at today's price the size limits allow {shown}.")
        return _ps_result("grow_today_mirror", out, note)
    if status == daily_budget.BUDGET_EXHAUSTED:
        return _ps_result(status, None, _exhausted_note(called, entry), entry)
    if status == daily_budget.BUDGET_UNKNOWN:
        return _ps_result(status, None, _unknown_note(entry.get("reason")))
    return _ps_result(daily_budget.PASSTHROUGH, dict(ps))


def _wl_result(ps, wl_entry, called):
    """Analysis ask whose ticker the Watchlist already sized today: show the
    Watchlist's own count (one share count per ticker per day), capped by this
    page's own F-255 size."""
    status = (wl_entry or {}).get("status")
    wl_sh = _num((wl_entry or {}).get("shares"))
    if status in (daily_budget.SIZED, daily_budget.BUDGET_PARTIAL,
                  daily_budget.BUDGET_RESERVED) and wl_sh and wl_sh >= 1:
        shown = min(int(wl_sh), int(ps["shares"]))
        out = scale_ps(ps, shown)
        note = (WL_MIRROR_NOTE if shown == int(wl_sh) else
                f"Watchlist shows {int(wl_sh)}; this page's own sizing allows {shown}")
        return _ps_result("watchlist_mirror", out, note)
    if status == daily_budget.BUDGET_EXHAUSTED:
        return _ps_result(status, None, _exhausted_note(called, wl_entry), wl_entry)
    if status == daily_budget.BUDGET_UNKNOWN:
        return _ps_result(status, None, _unknown_note("the Watchlist couldn't size it"))
    # Not reachable via _plan (it only routes the statuses above here); if it is
    # ever reached, withhold -- never hand back the unbudgeted F-255 size.
    return _ps_result(daily_budget.BUDGET_UNKNOWN, None,
                      _unknown_note("the Watchlist's result couldn't be read"))


# Watchlist statuses Analysis may mirror / honour. Anything else (passthrough,
# a Watchlist label, a missing status) is budgeted normally -- never copied.
_WL_MIRROR_STATUSES = (daily_budget.SIZED, daily_budget.BUDGET_PARTIAL,
                       daily_budget.BUDGET_RESERVED, daily_budget.BUDGET_EXHAUSTED,
                       daily_budget.BUDGET_UNKNOWN)


def wl_plan_cache(asks, today, epoch) -> "dict | None":
    """The value the Watchlist publishes as `_wl_budget_plan_cache`:
    {"day", "epoch", "asks": [{"ticker", "composite", "price", "ps"}]} -- the
    Watchlist's ENTER_NOW ASKS (its F-255 sizings as it passed them), NOT its
    results. 📈 Analysis re-runs the same joint plan over these asks against ITS
    OWN current basis / trades / allocations / Home cache, so the budget part is
    always current. The asks' own F-255 sizes and prices are the ones the
    Watchlist last rendered: if the portfolio value has moved since, the
    Watchlist's next render can differ until it is revisited.
    None when the page never built its asks; an empty list is a real "checked,
    nothing"."""
    if not isinstance(asks, list):
        return None
    out = []
    for a in asks:
        if not isinstance(a, dict):
            continue
        tk = str(a.get("ticker") or "").strip().upper()
        if not tk:
            continue
        ps = a.get("ps")
        entry = {"ticker": tk, "composite": a.get("composite"),
                 "price": a.get("price"),
                 "ps": dict(ps) if isinstance(ps, dict) else None}
        _copy_room_stamps(a, entry)
        out.append(entry)
    return {"day": _iso(today), "epoch": epoch, "asks": out}


def home_needed(plan) -> bool:
    """True when a plan's sizes are withheld only because 🏠 Home hasn't
    published today's Grow Today list (the caller then offers a Home button)."""
    return (isinstance(plan, dict) and plan.get("state") == "unknown"
            and plan.get("reason") == HOME_NOT_LOADED_WHY)


def needs_watchlist(plan) -> bool:
    """True when an Analysis plan carries the "doesn't yet count 📋 Watchlist"
    caveat (or withheld a size for that reason) -- the caller then offers a
    Watchlist button."""
    if not isinstance(plan, dict):
        return False
    res = plan.get("results")
    for r in (res.values() if isinstance(res, dict) else ()):
        if r.get("caveat") or WL_REQUIRED_WHY in str(r.get("note") or ""):
            return True
    return False


def wl_plan_known(wl_cache, today, epoch) -> bool:
    """The Watchlist's published asks count only when they describe TODAY and
    the CURRENT book generation (asks are a function of the book; a trade bumps
    the epoch) and are well formed. Nothing else is checked on purpose: the
    asks carry no sizes of their own, so the basis, trades, allocations and
    Home cache are all taken fresh when Analysis re-runs the plan."""
    return (isinstance(wl_cache, dict) and wl_cache.get("day") == _iso(today)
            and wl_cache.get("epoch") == epoch
            and isinstance(wl_cache.get("asks"), list)
            and all(isinstance(a, dict) and a.get("ticker")
                    for a in wl_cache["asks"]))


def _norm_asks(asks):
    """{TICKER: ask}; the first ask for a ticker wins."""
    out = {}
    for a in (asks if isinstance(asks, list) else []):
        if not isinstance(a, dict):
            continue
        tk = str(a.get("ticker") or "").strip().upper()
        if tk and tk not in out:
            out[tk] = a
    return out


def _is_sized_ps(ps):
    return isinstance(ps, dict) and "shares" in ps and (_num(ps.get("shares")) or 0) >= 1


def plan_downstream(inputs, trades_df, allocs, cache, today, now, asks,
                    mirror_gt=False, independent=False, need_wl=False,
                    wl_cache=None, epoch=None, port_df=cap_room.NOT_WIRED,
                    size_others=True, room_links=None) -> dict:
    """Size Watchlist / Analysis asks from what is LEFT of today's budget.

    Order (plan decision 4): emailed allocations (locked) -> Grow Today picks +
    adds (taken from Home's published `cache`, only when it describes TODAY)
    -> these asks, composite-first. NEVER writes and consumes nothing for any
    other surface; `independent=True` evaluates each ask alone against the same
    leftover (Analysis: a ticker you merely looked at must not eat the room of
    another). `inputs` = `effective_capital.resolve(...)["budget_inputs"]`;
    `trades_df` / `allocs` the STRICT
    reads (None = unreadable). Each ask: {"ticker", "composite", "price", "ps"}
    with `ps` the F-255 `position_sizing` dict (None = no F-255 size).

    Returns {"state": "ok"|"called"|"unknown", "reason", "summary": a
    status-line-compatible dict (None when unknown), "results": {TICKER:
    {"status", "ps", "note"}}}. `ps` is the budget-adjusted sizing, or None when
    the size is withheld (the `note` says why -- the BUY call itself is never
    touched). Never raises: a crash withholds every size with a visible reason.

    `need_wl=True` (Analysis) makes the Watchlist's published plan `wl_cache`
    part of the order: its sized/partial dollars are charged after Grow Today's,
    and a ticker it sized MIRRORS the Watchlist's count. When `wl_cache` is not
    today's / this epoch's, each size carries `caveat` (WL_MISSING_NOTE), or is
    withheld when ANALYSIS_WITHHOLD_WITHOUT_WATCHLIST is True.

    `port_df` (ClusterWeightUncapped C5c): `cap_room.NOT_WIRED` (the default) sizes without the
    post-trade sector / group rooms, exactly as before; otherwise the holdings frame the rooms are
    measured on (None / an unreadable frame withholds every size that would need a room: a plan
    whose asks are sized says `ROOMS_FRAME_WHY`). Each ask carries its own `sector` /
    `sector_exempt` / `group_room` stamps; Home's `bucket_of` stamps Grow Today's sizes.

    `size_others` (BuyWindowSplit Part 2 C4a): True (the default) is exactly the behaviour above.
    False sizes NO ask of its own: with Home's Grow Today list known, an ask that is neither one of
    Grow Today's / the lane's tickers nor a ticker holding an emailed allocation (released rows
    included, so `allocate`'s "Not buying today" still reads) comes back
    `{"status": NOT_IN_DAY_LIST, "ps": None, "note": None, "not_candidate": True}`; the caller words
    it. `room_links` (default None) is `cap_room.build_rooms`'s `links` input, passed straight
    through; nothing wires it yet."""
    asks_n = _norm_asks(asks)
    if independent:
        results = {}
        for a in asks_n.values():
            sub = plan_downstream(inputs, trades_df, allocs, cache, today, now,
                                  [a], mirror_gt=mirror_gt, need_wl=need_wl,
                                  wl_cache=wl_cache, epoch=epoch, port_df=port_df,
                                  size_others=size_others, room_links=room_links)
            results.update(sub["results"])
        base = plan_downstream(inputs, trades_df, allocs, cache, today, now, [],
                               mirror_gt=mirror_gt, need_wl=need_wl,
                               wl_cache=wl_cache, epoch=epoch, port_df=port_df,
                               size_others=size_others, room_links=room_links)
        base["results"] = results
        if isinstance(base.get("summary"), dict):
            # the base run had no asks; `limited` is about THESE asks' results
            base["summary"]["limited"] = any(
                budget_room.limited_status(r.get("status"), r.get("exhausted_by"),
                                           r.get("cut_by"))
                for r in results.values())
        return base
    try:
        return _plan(inputs, trades_df, allocs, cache, today, now, asks_n,
                     mirror_gt, need_wl, wl_cache, epoch, port_df=port_df,
                     size_others=size_others, room_links=room_links)
    except Exception:
        res = {}
        for tk, a in asks_n.items():
            res[tk] = (_ps_result(daily_budget.BUDGET_UNKNOWN, None, _unknown_note(_WHY_CRASH))
                       if _is_sized_ps(a.get("ps"))
                       else _ps_result(daily_budget.PASSTHROUGH, a.get("ps")))
        return {"state": "unknown", "reason": _WHY_CRASH, "summary": None,
                "results": res}


def _plan(inputs, trades_df, allocs, cache, today, now, asks_n, mirror_gt,
          need_wl=False, wl_cache=None, epoch=None, port_df=cap_room.NOT_WIRED,
          size_others=True, room_links=None):
    bi = inputs if isinstance(inputs, dict) else {}
    logged = daily_budget.buys_on_et_day(trades_df, today)
    basis = effective_capital.reconciled_basis(bi, trades_df, today, now)
    known = grow_list_known(cache, today)
    gt_set = {str(t).upper() for t in cache["grow_tickers"]} if known else set()
    # C3a-2: the one-share-count-per-ticker rule reads Grow Today's tickers UNION the Watchlist lane's
    # (`lane_tickers`: None / absent = the lane isn't wired or isn't ok, which adds nothing). The union
    # lives here only; `grow_tickers` itself stays Grow Today's, which G-40 / the R:R leg read.
    lane_set: set = set()
    if known and isinstance(cache.get("lane_tickers"), list):
        # C3b-2: a lane name is worded as the lane's size in `_gt_result` (never a Grow Today pick)
        lane_set = {str(t).upper() for t in cache["lane_tickers"]} - gt_set
        gt_set |= lane_set
    per_gt = ({str(k).upper(): v for k, v in cache["per_ticker"].items()}
              if known else {})
    called_gt = bool(known and cache.get("state") == "called")
    wl_known = bool(need_wl and wl_plan_known(wl_cache, today, epoch))
    per_wl: dict = {}
    wl_asks_n = _norm_asks(wl_cache["asks"]) if wl_known else {}
    if wl_known:
        # Decision-4 order: re-run the Watchlist's own plan, with the SAME call
        # shape the Watchlist page uses (joint, not mirrored), against THIS
        # call's basis / trades / allocations / Home cache -- never a stored
        # result. Its sized/partial dollars are charged below, ahead of Analysis.
        wl_res = _plan(inputs, trades_df, allocs, cache, today, now,
                       wl_asks_n, False, port_df=port_df)
        if wl_res["state"] != "unknown":
            for wtk, r in wl_res["results"].items():
                wps = r.get("ps")
                per_wl[wtk] = {
                    "status": r.get("status"),
                    "shares": wps.get("shares") if isinstance(wps, dict) else None,
                    "dollars": wps.get("total_cost") if isinstance(wps, dict) else None,
                    # entry-holds A2: the re-run plan's own basis names a leverage hold
                    "called_by": (basis.get("called_by")
                                  if basis.get("state") == "called" else None),
                    "reason": basis.get("reason"),
                }
                if r.get("exhausted_by") == daily_budget.EXHAUSTED_BY_FLOOR:
                    # BuyWindowSplit 1a: Analysis says the floor for a name the Watchlist cut.
                    per_wl[wtk].update(exhausted_by=r.get("exhausted_by"),
                                       floor_shares=r.get("floor_shares"),
                                       uncapped_shares=r.get("uncapped_shares"))
                elif r.get("exhausted_by") in _LEVERAGE_EXHAUSTED_BY:
                    # LeverageLimits B: ... and says the leverage room for a name it held.
                    per_wl[wtk].update(exhausted_by=r.get("exhausted_by"),
                                       floor_shares=r.get("floor_shares"),
                                       uncapped_shares=r.get("uncapped_shares"),
                                       leverage_max=r.get("leverage_max"))
                elif r.get("exhausted_by") == daily_budget.EXHAUSTED_BY_RELEASED:
                    # BuyWindowSplit 1b: ... and says "Not buying today" for a released one.
                    per_wl[wtk].update(exhausted_by=r.get("exhausted_by"),
                                       released_at=r.get("released_at"))
                elif r.get("exhausted_by") in daily_budget.ROOM_EXHAUSTED_BY:
                    # ClusterWeightUncapped C5a: ... and says the sector / group room for a name it held.
                    per_wl[wtk].update(exhausted_by=r.get("exhausted_by"),
                                       floor_shares=r.get("floor_shares"),
                                       uncapped_shares=r.get("uncapped_shares"),
                                       **{k: r.get(k) for k in _ROOM_FIELDS})
                if r.get("cut_by"):
                    per_wl[wtk].update(cut_by=r.get("cut_by"),
                                       leverage_max=r.get("leverage_max"))
                    if r.get("cut_by") in daily_budget.ROOM_CUT_BY:
                        per_wl[wtk].update({k: r.get(k) for k in _ROOM_FIELDS})
    # Real emailed allocation + no logged buy: its size is the locked one, even
    # for a Grow Today ticker (the email may have landed after Home rendered).
    real_alloc = {str(k).upper() for k in (allocs or {})}
    logged_keys = {str(k).upper() for k in (logged or {})}
    # BuyWindowSplit 1b: a name the owner released gets `allocate`'s verdict ("Not buying
    # today") on every surface, never a mirrored size from a stale Grow Today / Watchlist
    # result. Released rows stay in `allocs`, so they stay in `real_alloc` and in the `have`
    # sets below (a pseudo-allocation must never overwrite a released entry).
    _rel_rows = budget_room.released(allocs)
    released_tks = set() if _rel_rows is None else {r["ticker"] for r in _rel_rows}

    results: dict = {}
    cands: list = []
    for tk, a in asks_n.items():
        ps = a.get("ps")
        if (not size_others and known and tk not in gt_set and tk not in real_alloc):
            # C4a: Home's day plan is the only sizer. Not a candidate, no emailed row: no size of
            # its own, whatever its F-255 size (the caller words it). Without Home's list there is
            # no "not a candidate" to say: that case keeps its own, fail-closed path below.
            results[tk] = {"status": NOT_IN_DAY_LIST, "ps": None, "note": None,
                           "not_candidate": True}
        elif not _is_sized_ps(ps):
            results[tk] = _ps_result(daily_budget.PASSTHROUGH, ps)
        elif (known and tk in gt_set and tk not in released_tks
              and not (mirror_gt and tk in real_alloc and tk not in logged_keys)):
            results[tk] = _gt_result(ps, per_gt.get(tk), called_gt, mirror_gt,
                                     lane=tk in lane_set)
        elif (wl_known and tk in per_wl
              and (per_wl[tk] or {}).get("status") in _WL_MIRROR_STATUSES
              and tk not in released_tks
              and not (tk in real_alloc and tk not in logged_keys)):
            results[tk] = _wl_result(ps, per_wl[tk], called_gt)
        else:
            cand = {"ticker": tk, "composite": a.get("composite"),
                    "momentum": None, "is_etf": False,
                    "price": a.get("price"), "sizing": ps}
            # ClusterWeightUncapped C5c: the ask's own stamps, for the post-trade rooms (`is_etf`
            # stays False: the sort order is unchanged; an ETF rides `sector_exempt`).
            _copy_room_stamps(a, cand)
            cands.append(cand)

    # Without today's Grow Today list the leftover is unknowable (its picks may
    # already have used the room). Only a checkable, un-called basis reaches
    # this -- an unknown/called basis keeps its own, more fundamental reason.
    if basis["state"] == "ok" and not known:
        offline = (isinstance(cache, dict) and cache.get("day") == _iso(today)
                   and cache.get("grow_state") == "offline")
        why = GROW_OFFLINE_WHY if offline else HOME_NOT_LOADED_WHY
        for c in cands:
            results[c["ticker"]] = _ps_result(
                daily_budget.BUDGET_UNKNOWN, None, _unknown_note(why))
        return {"state": "unknown", "reason": why, "summary": None,
                "results": results}

    # ClusterWeightUncapped C5c: the post-trade sector / group rooms. `cap_room.NOT_WIRED` (the
    # `port_df` default) = no rooms, byte-identical to before. A wired call whose holdings frame
    # can't be read withholds every size that needs a room (a checkable, un-called basis only:
    # an unknown / called basis keeps its own, more fundamental reason).
    rooms = cap_room.NOT_WIRED
    frame = None
    if port_df is not cap_room.NOT_WIRED:
        frame = cap_room.frame_of(port_df)
        if frame.get("state") != "ok":
            frame = None
            # Only when the trade log and the emailed sizes were read: a failed read there keeps
            # allocate's own (more fundamental) reason.
            if basis["state"] == "ok" and cands and logged is not None and allocs is not None:
                for c in cands:
                    # `rooms_frame`: 🏠 Research titles it with ROOMS_FRAME_WHY (`buy_size.research_gate`).
                    results[c["ticker"]] = dict(
                        _ps_result(daily_budget.BUDGET_UNKNOWN, None, _unknown_note(ROOMS_FRAME_WHY)),
                        rooms_frame=True)
                return {"state": "unknown", "reason": ROOMS_FRAME_WHY, "summary": None,
                        "results": results}
        else:
            rooms = cap_room.build_rooms(frame, cands, room_links)
    # Home's `bucket_of` ({TICKER: row_stamp}) stamps Grow Today's own sizes with their buckets.
    bucket_raw = cache.get("bucket_of") if known else None
    bucket = ({str(k).upper(): v for k, v in bucket_raw.items() if isinstance(v, dict)}
              if isinstance(bucket_raw, dict) else {})

    # Grow Today's own non-locked sizes consume room ahead of these asks. They
    # enter `allocate` as pseudo-allocations (locked), unless a logged buy or a
    # real emailed allocation already accounts for the ticker (a logged buy
    # replaces its allocation; never double-counted). A `pseudo` row is charged to its
    # buckets (Home's `bucket_of` stamp; none = the Ledger's worst-case orphan rule) but is
    # never named as an emailed holder.
    allocs_aug = None
    pseudo_total = 0.0
    if allocs is not None:
        allocs_aug = dict(allocs)
        have = {str(k).upper() for k in allocs_aug}
        done = {str(k).upper() for k in (logged or {})}
        for tk, e in per_gt.items():
            if (isinstance(e, dict) and e.get("status") in _SIZED_STATUSES
                    and tk not in have and tk not in done):
                usd, sh = _num(e.get("dollars")), _num(e.get("shares"))
                if usd and usd > 0 and sh and sh >= 1:
                    row = bucket.get(tk)
                    row = row if isinstance(row, dict) else {}
                    allocs_aug[tk] = {"shares": sh, "dollars": usd, "pseudo": True,
                                      **{k: row[k] for k in _BUCKET_KEYS if k in row}}
                    pseudo_total += usd
        # The Watchlist's own sized/partial dollars come next in the order
        # (Analysis only): charged like Grow Today's, never double-counted.
        have = {str(k).upper() for k in allocs_aug}
        for tk, e in per_wl.items():
            if (isinstance(e, dict) and e.get("status") in _SIZED_STATUSES
                    and tk not in have and tk not in done):
                usd, sh = _num(e.get("dollars")), _num(e.get("shares"))
                if usd and usd > 0 and sh and sh >= 1:
                    stamp = (cap_room.row_stamp(cap_room.meta_of(
                        wl_asks_n.get(tk), is_etf=False, frame=frame)) if frame is not None else {})
                    allocs_aug[tk] = {"shares": sh, "dollars": usd, "pseudo": True, **stamp}
                    pseudo_total += usd
    res = daily_budget.allocate(basis, logged, allocs_aug, cands, rooms=rooms)
    called = res["state"] == "called"
    for c in cands:
        tk = c["ticker"]
        results[tk] = _from_entry(c["sizing"], res["per_ticker"].get(tk), called)
        unread = _room_unread_kind(rooms, c, res["per_ticker"].get(tk), results[tk])
        if unread is not None:
            # ClusterWeightUncapped C5c: a sector / group the rooms couldn't read is "no decision on
            # a size", named so 🏠 Research says it (never the generic "budget couldn't be checked").
            results[tk] = dict(_ps_result(daily_budget.BUDGET_UNKNOWN, None, room_unread_note(unread)),
                               room_unread=unread)
        if need_wl and not wl_known and results[tk]["ps"] is not None:
            if ANALYSIS_WITHHOLD_WITHOUT_WATCHLIST:
                results[tk] = _ps_result(daily_budget.BUDGET_UNKNOWN, None,
                                         _unknown_note(WL_REQUIRED_WHY))
            else:
                results[tk]["caveat"] = WL_MISSING_NOTE
    summary = {
        "state": res["state"],
        "pct_used": res.get("pct_used"),
        "used_logged": res.get("used_logged"),
        "used_allocated": max(0.0, (res.get("used_allocated") or 0.0) - pseudo_total),
        "used_list": (res.get("used_list") or 0.0) + pseudo_total,
        "left": res.get("left"),
        "leverage_left": res.get("leverage_left"),
        "budget": res.get("budget"),
        "over_line_pct": _over_line_pct(res, basis),
        "lag_uncertain": basis.get("lag_uncertain"),
        "lag_uncertain_tickers": basis.get("lag_uncertain_tickers"),
        **effective_capital.broker_fields(basis),
        # BuyWindowSplit 1a-ii: the emailed sizes the used budget includes (REAL emailed allocations only,
        # not Grow Today's pseudo-allocations) and whether THIS call's own asks
        # were cut by it.
        "holders": budget_room.holders(allocs, logged),
        "limited": any(budget_room.limited_status(r.get("status"), r.get("exhausted_by"),
                                                  r.get("cut_by"))
                       for r in results.values()),
    }
    if res["state"] == "unknown":
        summary = None
    # `wl_counted`: the Watchlist's asks were re-run and charged here, so the
    # status line's "list" figure includes Watchlist dollars (label it so).
    return {"state": res["state"], "reason": res.get("reason"), "summary": summary,
            "results": results, "wl_counted": bool(wl_known and per_wl)}


def grow_sector_tickers(grow) -> "dict | None":
    """{sector: {TICKER}} over a Daily Brief's Grow Today picks + adds (the same
    population `_grow_today_sectors_cache` is built from), for the Watchlist's
    sector soft-caution same-ticker exclusion. None when there is no Grow Today
    dict (unknown -- the caution then keeps firing)."""
    if not isinstance(grow, dict):
        return None
    out: dict = {}
    for key in ("new_picks", "add_positions"):
        lst = grow.get(key)
        for it in (lst if isinstance(lst, list) else []):
            if not isinstance(it, dict):
                continue
            sec = str(it.get("sector") or "").strip()
            tk = str(it.get("ticker") or "").strip().upper()
            if sec and tk:
                out.setdefault(sec, set()).add(tk)
    return out


def _et_date_of(ts):
    """ET calendar date of a timestamp (naive = UTC), or None if unreadable."""
    try:
        t = pd.to_datetime(ts, utc=True)
        return None if pd.isna(t) else t.tz_convert("America/New_York").date()
    except Exception:
        return None


def buy_preview(inputs, trades_df, pending_dollars, today, now,
                pending_traded_at=None) -> dict:
    """Trade Journal BUY-confirm line: today's logged BUYs PLUS the buy being
    confirmed, as a % of the lag-corrected net-capital basis, then the account leverage
    after this buy against the limit (`leverage_limits.after_buy`). Never blocks.
    {"state": "ok", "pct", "budget_pct", "over", "leverage_after", "at_limit", "text"},
    {"state": "leverage", "text"} (leverage already at the limit) or
    {"state": "unknown", "text"}; never raises. A buy back-dated to
    another ET day (`pending_traded_at`) is not one of TODAY's new buys:
    {"state": "not_today", "text": None} (the caller says nothing)."""
    why = None
    if pending_traded_at is not None and _et_date_of(pending_traded_at) != today:
        return {"state": "not_today", "text": None}
    try:
        bi = inputs if isinstance(inputs, dict) else {}
        pend = _num(pending_dollars)
        logged = daily_budget.buys_on_et_day(trades_df, today)
        basis = effective_capital.reconciled_basis(bi, trades_df, today, now)
        b = _num(basis.get("basis"))
        if (basis.get("state") == "called"
                and basis.get("called_by") == leverage_limits.CALLED_BY):
            # sizes are held by the leverage limit -- say so (never "couldn't be
            # checked": the figure is known); the entry itself is not blocked.
            clause = leverage_limits.tier_clause(basis)      # LeverageLimits C4
            return {"state": "leverage",
                    "text": hold_reasons.leverage_preview_text(
                        basis.get("leverage"), basis.get("source"),
                        basis.get("leverage_max"))
                    + (" " + clause if clause else "")}
        if pend is None or pend < 0:
            why = "this entry's cost couldn't be read"
        elif logged is None:
            why = "the trade log couldn't be read"
        elif basis.get("state") == "called":
            # the basis's own reason: Robinhood-driven "called" names its cause
            why = basis.get("reason") or daily_budget.CALLED_REASON
        elif basis.get("state") != "ok" or not b or b <= 0:
            why = basis.get("reason") or "net capital couldn't be determined"
        else:
            used = sum(float(v) for v in logged.values()) + pend
            pct = used / b * 100.0
            over = pct > DAILY_NEW_POSITION_BUDGET_PCT + 1e-9
            text = (f"Today's new buys including this one: {pct:.1f}% of net "
                    f"capital (daily budget {DAILY_NEW_POSITION_BUDGET_PCT:g}%)"
                    + (" — above the budget; nothing further is sized today."
                       if over else "."))
            ab = leverage_limits.after_buy(basis, pend)
            if ab is not None:
                text += hold_reasons.leverage_after_buy_text(
                    ab["leverage"], basis.get("source"), ab["limit"], ab["at_limit"])
                clause = leverage_limits.tier_clause(basis)  # LeverageLimits C4
                if clause:
                    text += " " + clause
            return {"state": "ok", "pct": pct,
                    "budget_pct": DAILY_NEW_POSITION_BUDGET_PCT,
                    "over": over,
                    "leverage_after": None if ab is None else ab["leverage"],
                    "at_limit": None if ab is None else ab["at_limit"],
                    "text": text}
    except Exception:
        why = _WHY_CRASH
    return {"state": "unknown",
            "text": f"Daily new-buy budget couldn't be checked ({why}) — "
                    "this entry is not blocked."}


def watchlist_asks(recs, held, sold_today, portfolio_value, sizing_fn) -> list:
    """The Watchlist's budget asks: ONLY `action == "ENTER_NOW"` cards that
    aren't held / sold today. ENTRY_HELD (a deferred or held name) and every
    other action never ask -- a held name can't take budget room.

    `sizing_fn(price, stop)` returns the F-255 `position_sizing` dict (the app
    supplies it); any exception, a non-positive price/stop gap or a missing
    portfolio value leaves `ps` None, exactly as the page did inline."""
    asks = []
    held = held or ()
    sold_today = sold_today or ()
    for r in (recs or []):
        if (r.get("action") != "ENTER_NOW" or r.get("ticker") in held
                or r.get("ticker") in sold_today):
            continue   # same rows the per-ticker loop replaces with a warning
        ps = None
        if (r.get("price") and r.get("stop") and r["price"] > r["stop"]
                and (portfolio_value or 0) > 0):
            try:
                ps = sizing_fn(r["price"], r["stop"])
            except Exception:
                pass
        ask = {"ticker": r["ticker"], "composite": r.get("score"),
               "price": r.get("price"), "ps": ps}
        # ClusterWeightUncapped C5c: the stamps the post-trade rooms read (`cap_room.meta_of`),
        # only when the card carries them.
        _copy_room_stamps(r, ask)
        asks.append(ask)
    return asks

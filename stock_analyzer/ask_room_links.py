"""C4g PlanDownstreamNoLinks: a page ask shares its correlated group's room with the names already
bought or allocated today (docs/plans/c4g, owner 2026-12-27 OQ1 = A).

`budget_view.plan_downstream` sizes a name 🏠 Home never sized (📈 Analysis, 🏠 Research, the Scanner /
Catalyst relays) from what is left of today's budget AND of the group room (`cap_room`). Home measures
the links between its OWN names and publishes them; it never measured an asked name. Without a link, an
ask that moves with a name bought or allocated today was sized as if it stood alone, and the pair could
break `GROUP_CEILING`. This module decides which pairs to measure and turns the measured states into
`cap_room.build_rooms`'s `links` input:

  * `pairs_for`  -- every sized, unreserved ask x every live, unreleased, not-held name the Ledger
                    charges (the `cap_room.build_ledger` predicate), as sorted upper-case pairs.
  * `links_for`  -- the pair states -> a `cap_room.link_candidates`-shaped `links` dict. Only a pair whose
                    state is exactly "clear" is not a link; a missing pair, an unmeasured one or a bad
                    value is a link (the group read's own worst case).

The measuring itself (loading histories) is the caller's: `budget_view._plan` calls a `link_states(pairs,
today)` callable, and only when there is a pair.

Pure: stdlib plus `cap_room` (never `lane_room_links` / `budget_view`: that is an import cycle); no
streamlit, db or clock reads; never raises; never mutates an input. On an internal error every pair is a
link (`pairs_for` then says `"failed": True`). Decision-bearing, so a `_GATE_FILES` member: it decides
which bought names an ask's group room is charged with.
"""
from __future__ import annotations

import itertools

from stock_analyzer import cap_room

# The three pair states of `group_cap.pair_link` (spelled as `lane_room_links` spells them; a test pins
# the two to each other, since this module may not import it).
LINKED = "linked"
CLEAR = "clear"
UNMEASURED = "unmeasured"


def _norm(t):
    return cap_room._norm(t)


def _sized(sizing) -> bool:
    n = cap_room._num(sizing.get("shares")) if isinstance(sizing, dict) else None
    return n is not None and n >= 1


def _live_and_rows(allocs_aug, logged, released):
    """(logged names, released names, every allocation row's name, the live ones) with the
    `cap_room.build_ledger` / `daily_budget.allocate` predicates: a row is live when it is a dict whose
    ticker is neither logged today (a truthy number) nor released."""
    logged_n = {n for n, v in ((_norm(k), v) for k, v in (logged or {}).items())
                if n and cap_room._num(v)}
    rel = {n for n in (_norm(t) for t in (released or ())) if n}
    rows = {n for n in (_norm(k) for k, v in (allocs_aug or {}).items() if isinstance(v, dict)) if n}
    live = {n for n in rows if n not in logged_n and n not in rel}
    return logged_n, rel, rows, live


def _held_set(frame):
    """The held tickers of the rooms' frame (its `mv` keys, the cron's `held_from_frame` rule); an
    unreadable frame excludes no one (a name that may be held still pairs: more pairs, never fewer)."""
    if (isinstance(frame, dict) and frame.get("state") == "ok"
            and isinstance(frame.get("mv"), dict)):
        return {n for n in (_norm(k) for k in frame["mv"]) if n}
    return set()


def pairs_for(cands, allocs_aug, logged, frame, released) -> dict:
    """{"asks": [...], "bought": [...], "pairs": [(a, b), ...]} for one `budget_view._plan` run.

    `cands` = the run's sized candidates ({"ticker", "sizing"}); `allocs_aug` = the emailed rows plus
    Grow Today's pseudo rows (`budget_view._plan`'s `allocs_aug`); `logged` = {ticker: dollars bought
    today}; `frame` = `cap_room.frame_of`; `released` = the released tickers.

    asks = every sized candidate that holds no allocation row and is not logged (a reserved, released or
    logged name is never measured), HELD OR NOT. bought = every live (not logged, not released) row that
    is not held: the names the Ledger charges today. pairs = ask x bought, sorted upper-case tuples
    (a < b), no self-pair. `pairs` is [] when either side is empty. On an internal error: a wider
    fallback (every candidate x every row, nothing excluded) with `"failed": True`; if that fails too,
    empty lists with `"failed": True`. Never raises."""
    try:
        logged_n, rel, rows, live = _live_and_rows(allocs_aug, logged, released)
        held = _held_set(frame)
        asks_set: set = set()
        for c in (cands or ()):
            t = _norm(c.get("ticker")) if isinstance(c, dict) else None
            if (t and _sized(c.get("sizing")) and t not in rows and t not in logged_n
                    and t not in rel):
                asks_set.add(t)
        asks = sorted(asks_set)
        bought = sorted(t for t in live if t not in held and t not in asks)
        pairs = sorted({tuple(sorted((a, b))) for a, b in itertools.product(asks, bought) if a != b})
        return {"asks": asks, "bought": bought, "pairs": pairs}
    except Exception:
        try:
            a_all = sorted({t for t in (_norm(c.get("ticker")) for c in cands) if t})
            b_all = sorted({t for t in (_norm(k) for k in allocs_aug) if t})
            pairs = sorted({tuple(sorted((a, b))) for a, b in itertools.product(a_all, b_all) if a != b})
            return {"asks": a_all, "bought": b_all, "pairs": pairs, "failed": True}
        except Exception:
            return {"asks": [], "bought": [], "pairs": [], "failed": True}


def _name_set(v) -> set:
    """`v` as a set of names; anything that is not a collection is no names."""
    return set(v) if isinstance(v, (list, tuple, set, frozenset)) else set()


def _components(nbrs) -> list:
    comps: list = []
    seen: set = set()
    for n in sorted(nbrs):
        if n in seen:
            continue
        stack, members = [n], []
        seen.add(n)
        while stack:
            cur = stack.pop()
            members.append(cur)
            for nb in sorted(nbrs[cur]):
                if nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
        if len(members) >= 2:
            comps.append(sorted(members))
    return comps


def links_for(spec, states):
    """`cap_room.build_rooms`'s `links` input from `pairs_for`'s `spec` and the measured `states`
    ({(a, b): "linked" | "clear" | "unmeasured"}), or None when `spec` has no pair (nothing to link).

    A pair whose state is exactly "clear" is no link. Anything else is one: "linked", "unmeasured", a
    pair missing from `states`, a bad value, or `states` not a dict at all (every pair then), and every
    pair of a `spec` that says `"failed": True`. Shape (the C3b-8 one `lane_room_links.extend` and
    `cap_room.link_candidates` use): {"neighbours": {name: sorted names it is linked to} (symmetric),
    "components": chains of two or more, "worst": the asks with a link and no CONFIRMED ("linked")
    pair}, so `cap_room` labels them "the group it could join (...)". Never raises (an error links
    every ask to every bought name and makes every ask worst)."""
    try:
        pairs = spec.get("pairs") if isinstance(spec, dict) else None
        if not pairs:
            return None
        failed = spec.get("failed") is True
        st = states if isinstance(states, dict) and not failed else {}
        asks = _name_set(spec.get("asks"))
        nbrs: dict = {}
        sure: set = set()
        for pair in pairs:
            a, b = pair
            s = st.get(pair, UNMEASURED)
            if isinstance(s, str) and s == CLEAR:
                continue
            nbrs.setdefault(a, set()).add(b)
            nbrs.setdefault(b, set()).add(a)
            if isinstance(s, str) and s == LINKED:
                sure.add(a)
                sure.add(b)
        return {"neighbours": {n: sorted(v) for n, v in sorted(nbrs.items()) if v},
                "components": _components(nbrs),
                "worst": sorted(n for n in nbrs if n in asks and n not in sure)}
    except Exception:
        try:
            names = sorted({x for p in spec["pairs"] for x in p})
            asks = sorted(_name_set(spec.get("asks")) & set(names))
            return {"neighbours": {n: [x for x in names if x != n] for n in names},
                    "components": [names] if len(names) >= 2 else [],
                    "worst": asks}
        except Exception:
            return None

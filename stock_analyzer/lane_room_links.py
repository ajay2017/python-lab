"""BuyWindowSplit Part 2 C3b-8a (LaneNamesNoRoomLinks, Home leg): the Watchlist lane's names and the
names holding an emailed allocation share the group room with Grow Today's picks.

`group_cap_surfaces.attach_room_links` measures the links (`cap_room.link_candidates`) over Grow
Today's `new_picks` + `overflow_picks` only. A Watchlist lane name, or a name that holds only an
emailed allocation, that moves with a Grow Today pick was therefore sized as if unlinked, and the
pair could break `GROUP_CEILING`. This module decides which names join, which pairs to measure (on
`group_cap.pair_link`, the group read's own rule), and extends Grow Today's `room_links` with the
measured pairs. An unmeasured pair counts as linked (the group read's own worst case).

Pure: no streamlit, db or clock reads (the caller passes `today` and the candidate bundles); never
raises; never mutates an input. The consumers read only `room_links["neighbours"]` and `["worst"]`
(`cap_room.apply_links`, `budget_view.grow_rooms`).
"""
from __future__ import annotations

import itertools

from stock_analyzer import act_today_view, asset_type, budget_view, group_cap, group_cap_surfaces

LINKED = "linked"
CLEAR = "clear"
UNMEASURED = "unmeasured"
_STATES = (LINKED, CLEAR, UNMEASURED)


def _norm(t):
    return group_cap._norm(t)


def _lst(v) -> list:
    return v if isinstance(v, list) else []


def etf_pick_names(grow) -> set:
    """The normalised tickers of Grow Today's picks (`new_picks` + `overflow_picks`) that are ETFs. Home
    loaded those bundles with `load_all(ticker)` (the ETF lane, no period argument), a different
    `st.cache_data` key from the `load_all(ticker, "6mo")` every other loader uses, so the caller loads
    exactly these names the ETF lane's way and hits its cache. Never raises (a failure = none)."""
    out: set = set()
    try:
        if isinstance(grow, dict):
            for key in ("new_picks", "overflow_picks"):
                for it in _lst(grow.get(key)):
                    if isinstance(it, dict) and it.get("asset_type") == asset_type.ASSET_TYPE_ETF:
                        n = _norm(it.get("ticker"))
                        if n:
                            out.add(n)
    except Exception:
        return set()
    return out


def bundle_ok(b) -> bool:
    """A held_data-shaped bundle (a dict with a frame under "df" or "history"): the same rule as
    `group_cap_surfaces._bundle_ok`."""
    return isinstance(b, dict) and (b.get("df") is not None or b.get("history") is not None)


def _held_names(held) -> set:
    """The normalised held tickers; None / a non-collection excludes no one."""
    if not isinstance(held, (list, tuple, set, frozenset)):
        return set()
    return {n for n in (_norm(t) for t in held) if n}


def _base_names(grow: dict, held: set) -> list:
    """The `attach_room_links` name rule over `new_picks` + `overflow_picks` (not held, de-duplicated,
    normalised) WITHOUT its price filter: `allocate` can size a priceless Grow pick off its own
    sizing (`budget_view._price_of`), so a price filter would leave that pick unlinked."""
    names: list = []
    for key in ("new_picks", "overflow_picks"):
        for it in _lst(grow.get(key)):
            t = _norm(it.get("ticker")) if isinstance(it, dict) else None
            if t and t not in held and t not in names:
                names.append(t)
    return names


def _links_wellformed(grow: dict) -> bool:
    rl = grow.get("room_links")
    return isinstance(rl, dict) and isinstance(rl.get("neighbours"), dict)


def link_names(grow, allocs, held):
    """{"base": [...], "extra": [...], "pairs": [(a, b), ...]} for one run, or None when there is
    nothing to extend (`grow` not a dict, the day already held, or no extra name).
    A decision that couldn't run is NOT "nothing to extend": the fallback `_worst_names` returns the
    same shape with `"failed": True`, meaning every pair is to read as linked and every name as worst
    (the caller must not measure); None then only when fewer than two names can be read at all.

    `base` = Grow Today's own link names (see `_base_names`). `extra` = the tickers of
    `budget_view.lane_offered(grow, allocs)` plus every ticker holding an UNRELEASED row in
    `allocs` (any source), less held names, base names and blanks. `held` None excludes no one;
    `allocs` not a dict adds no allocation names. `pairs` = every unordered pair (a < b, upper-case)
    over base + extra with at least one name in `extra`, plus every base x base pair when Grow's
    own `room_links` is not a well-formed dict (a base pair then has no measurement to keep).
    Never raises (a failure returns `_worst_names`, never a silent Grow-only None)."""
    try:
        if not isinstance(grow, dict) or group_cap_surfaces._day_held(grow):
            return None
        held_set = _held_names(held)
        base = _base_names(grow, held_set)
        extra: list = []

        def _add(t):
            n = _norm(t)
            if n and n not in held_set and n not in base and n not in extra:
                extra.append(n)

        for card in budget_view.lane_offered(grow, allocs):
            _add(card.get("ticker") if isinstance(card, dict) else None)
        if isinstance(allocs, dict):
            for k, v in allocs.items():
                if isinstance(v, dict) and not v.get("released_at"):
                    _add(k)
        if not extra:
            return None
        ex = set(extra)
        base_pairs_too = not _links_wellformed(grow)
        pairs = []
        for a, b in itertools.combinations(sorted(set(base) | ex), 2):
            if a in ex or b in ex or base_pairs_too:
                pairs.append((a, b))
        return {"base": base, "extra": extra, "pairs": pairs}
    except Exception:
        return _worst_names(grow, allocs)


def _worst_names(grow, allocs):
    """The fail-closed names when `link_names` couldn't decide: every ticker of Grow Today's picks
    (`base`) and of any lane card or allocation key (`extra`), NO held exclusion and NO held-day check,
    and every sorted pair over them, with `"failed": True` (every pair reads linked, every name worst;
    the caller measures nothing). None only when fewer than two names can be read, or when this
    fallback itself raises. Never raises."""
    try:
        if not isinstance(grow, dict):
            return None
        base: list = []
        for key in ("new_picks", "overflow_picks"):
            for it in _lst(grow.get(key)):
                n = _norm(it.get("ticker")) if isinstance(it, dict) else None
                if n and n not in base:
                    base.append(n)
        extra: list = []

        def _add(t):
            n = _norm(t)
            if n and n not in base and n not in extra:
                extra.append(n)

        lane = grow.get("watchlist_lane")
        for card in (_lst(lane.get("cards")) if isinstance(lane, dict) else []):
            if isinstance(card, dict):
                _add(card.get("ticker"))
        if isinstance(allocs, dict):
            for k in allocs:
                _add(k)
        names = sorted(set(base) | set(extra))
        if len(names) < 2:
            return None
        return {"base": base, "extra": extra, "pairs": list(itertools.combinations(names, 2)),
                "failed": True}
    except Exception:
        return None


def _bundle_map(bundles) -> dict:
    out: dict = {}
    if isinstance(bundles, dict):
        for k, v in bundles.items():
            n = _norm(k)
            if n:
                out[n] = v
    return out


def measure(pairs, bundles, today) -> dict:
    """{(a, b): "linked" | "clear" | "unmeasured"} for each pair, on `group_cap.pair_link`'s own
    state. A missing bundle, an unreadable pair or any failure reads "unmeasured" (never "clear").
    Never raises."""
    out: dict = {}
    try:
        bd = _bundle_map(bundles)
        for pair in (pairs if isinstance(pairs, (list, tuple)) else ()):
            try:
                a, b = pair
                st = group_cap.pair_link(bd.get(_norm(a)), bd.get(_norm(b)), today)["state"]
                out[(a, b)] = st if st in _STATES else UNMEASURED
            except Exception:
                try:
                    out[tuple(pair)] = UNMEASURED
                except Exception:
                    continue
    except Exception:
        return out
    return out


def pair_cacheable(pair, bundles) -> bool:
    """True when both names have a usable bundle: only then is a pair's state fixed for the ET day
    (`pair_link` cuts at the sessions strictly before today). A young listing with a bundle but too
    few returns stays "unmeasured" (linked) all day; a pair with a missing bundle is retried."""
    try:
        a, b = pair
        bd = _bundle_map(bundles)
        return bundle_ok(bd.get(_norm(a))) and bundle_ok(bd.get(_norm(b)))
    except Exception:
        return False


def _base_links(grow: dict):
    """(neighbours {name: set}, worst set) copied from Grow's own `room_links`, or ({}, set())."""
    nbrs: dict = {}
    worst: set = set()
    rl = grow.get("room_links")
    if isinstance(rl, dict):
        nb = rl.get("neighbours")
        for k, vs in (nb.items() if isinstance(nb, dict) else ()):
            a = _norm(k)
            if not a:
                continue
            for v in (vs if isinstance(vs, (list, tuple, set, frozenset)) else ()):
                b = _norm(v)
                if b and b != a:
                    nbrs.setdefault(a, set()).add(b)
                    nbrs.setdefault(b, set()).add(a)
        w = rl.get("worst")
        worst = {n for n in (_norm(x) for x in (w if isinstance(w, (list, tuple, set, frozenset)) else ()))
                 if n}
    return nbrs, worst


def extend(grow, names, states):
    """`grow` with `room_links` extended by the lane / allocation pairs. `grow` itself when `names`
    is None or `grow` is not a dict; otherwise a NEW dict whose `room_links` = Grow's own neighbours
    kept verbatim (made symmetric) plus every pair in `names["pairs"]`: "linked" and "unmeasured"
    (and a pair missing from `states`) are links, "clear" is none. `worst` = names with neighbours
    and no confirmed link (a base name keeps its base standing; a new "linked" pair confirms both
    names), `components` = the chains through the links, groups of two or more, sorted, exactly
    `cap_room.link_candidates`' shape: `extend(link_candidates(base), ...)` equals
    `link_candidates(base + extra)` on the same bundles. On an internal error every name is linked
    to every other and all are worst (the worst case, never Grow-only). Never mutates an input."""
    if names is None or not isinstance(grow, dict):
        return grow
    try:
        nbrs, base_worst = _base_links(grow)
        # a failed decision confirms nothing: every name reads worst whatever Grow's own links were
        sure = set() if names.get("failed") is True else {n for n in nbrs if n not in base_worst}
        st = states if isinstance(states, dict) else {}
        for pair in names["pairs"]:
            a, b = pair
            if st.get(pair, UNMEASURED) == CLEAR:
                continue
            nbrs.setdefault(a, set()).add(b)
            nbrs.setdefault(b, set()).add(a)
            if st.get(pair) == LINKED:
                sure.add(a)
                sure.add(b)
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
        links = {"neighbours": {n: sorted(v) for n, v in sorted(nbrs.items()) if v},
                 "components": comps,
                 "worst": sorted(n for n, v in nbrs.items() if v and n not in sure)}
    except Exception:
        try:
            nbrs0, _w = _base_links(grow)
            every = sorted(set(names.get("base", ())) | set(names.get("extra", ())) | set(nbrs0))
        except Exception:
            every = []
        many = len(every) >= 2
        links = {"neighbours": {n: [x for x in every if x != n] for n in every} if many else {},
                 "components": [every] if many else [],
                 "worst": every if many else []}
    out = dict(grow)
    out["room_links"] = links
    return out


def extend_brief(brief, names, states):
    """`brief` with its `grow_today` extended by `extend`. `brief` itself when it is not a dict, its
    `grow_today` is not a dict, it is the offline stub, or `names` is None. Never mutates."""
    if (names is None or not isinstance(brief, dict) or act_today_view.is_offline_brief(brief)
            or not isinstance(brief.get("grow_today"), dict)):
        return brief
    out = dict(brief)
    out["grow_today"] = extend(brief["grow_today"], names, states)
    return out

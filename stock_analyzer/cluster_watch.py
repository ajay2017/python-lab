"""The correlated-group cap's decision, worded for 🏠 Home's Notices and the 🧩 Intelligence tab.

ClusterWeightUncapped C4a (docs/plans/cluster-weight-b-c.md section 9 strings, section 10 C4).
`group_line` renders the dict `group_cap.read` returns (as published in `_group_cap_cache` and
returned by `group_cap_surfaces.read_from_cache`) as one plain line that STATES the call: which
group is at or above the cap and what that holds, that no add is held for group weight (and when a
new buy still is), or that no buy or add decision is made today and why. `pair_line` states "no trim on this pair"
and, per name, today's add pause for the Signals and Risk Analysis pair cards (C4c: from the
`_corr_add_blocks_cache` maps). The golden rule: the text decides, it never informs: no disclaimer,
no second voice beside the decision.

C5d (docs/plans/c5-group-sector-room-spec.md): the under-cap line also states what sizes the buys into
the group and, on a day today's buys touch it, the room left (the published `left_pct`, never `cap - lo`).

This module holds no group logic. Membership, weights and the cap come from the read; the wording's
numbers come from `constants` (the read's own `cap` / `need` first). It replaces the N1 C6
`largest_cluster_read` / `cluster_read_text`, which recomputed a group from the correlation matrix
beside the cap's own read.

Pure: constants and the sibling pure `group_cap` clause helper. No clock (the caller passes `today`),
no streamlit, no db.
Never raises (anything unreadable reads as the "group check couldn't run" line).
"""
from __future__ import annotations

import math
import numbers
from datetime import date

from stock_analyzer.constants import (
    CORR_DANGER_PAIRS_THRESHOLD,
    CORR_HIGH_PAIRS_THRESHOLD,
    CORR_MIN_OBS_TRUSTED,
    GROUP_CEILING,
    GROUP_LINK_LOOKBACK_SESSIONS,
)
from stock_analyzer.group_cap import _clause, _today_date

_HEAD = "🕸 Correlated-group cap:"
_DIDNT_COMPLETE = "the group check didn't complete"
_TAIL = (" No group trim: the app sells on stops, Sell calls and the sector and single-name caps, "
         "not on group weight.")
_NEW_BUY = ("a new buy is held when the holdings it moves with together reach {cap:g}%, or when {links}"
            " can't be measured.")
_COUNT_WORDS = {2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight",
                9: "nine", 10: "ten"}
_TOL = 1e-9          # the same tolerance value as `cap_room._TOL` (pinned equal in tests);
                     # here it is in percentage points, there in dollars
_RIDER = " This counts today's other emailed buys as if they were in this group."


def _real(x) -> bool:
    """True for a finite real number that is not a bool."""
    try:
        return (not isinstance(x, bool) and isinstance(x, numbers.Real)
                and math.isfinite(float(x)))
    except Exception:
        return False


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def _close_of(as_of) -> str | None:
    """'the Fri Dec 18 close' for an ISO date string, else None."""
    if not isinstance(as_of, str):
        return None
    try:
        d = date.fromisoformat(as_of)
    except ValueError:
        return None
    return f"the {d:%a} {d:%b} {d.day} close"


def _unread_line(reason) -> str:
    why = reason if isinstance(reason, str) and reason.strip() else _DIDNT_COMPLETE
    why = why.strip()
    if why.endswith("."):
        why = why[:-1]
    return (f"{_HEAD} no buy or add decision today: the group check couldn't run ({why}). "
            "Every buy and add waits until it can.")


def _unmeasured_line(items: list, groups: list, cap, need) -> str:
    names = [str(u["ticker"]) for u in items]
    if len(names) == 1:
        text = (f"{_HEAD} no buy or add decision today. {names[0]} can't be measured yet "
                f"({_clause(items[0], need)}), and until it can, it could belong to any group.")
    else:
        why = "; ".join(f"{n}: {_clause(u, need)}" for n, u in zip(names, items))
        text = (f"{_HEAD} no buy or add decision today. {_join(names)} can't be measured yet ({why}), "
                "and until they can, they could belong to any group.")
    firm = [c for c in groups if c["lo"] is not None and c["lo"] >= cap]
    if len(firm) == 1:
        text += (f" {', '.join(firm[0]['tickers'])} are at {firm[0]['lo']:.1f}% of your holdings, at or "
                 f"above your {cap:g}% group cap, and stay held either way.")
    elif firm:
        each = [", ".join(c["tickers"]) + f" ({c['lo']:.1f}%)" for c in firm]
        text += (f" {_join(each)} are at or above your {cap:g}% group cap and stay held either way.")
    if all(u.get("reason") == "short_history" for u in items):
        verb = "has" if len(names) == 1 else "have"
        text += f" Clears when {_join(names)} {verb} {need} daily returns."
    else:
        text += f" Clears when the group check can measure {_join(names)}."
    return text


def _others_text(others: list, cap) -> str:
    def _o(c):
        lo, names = c["lo"], ", ".join(c["tickers"])
        if lo is None:
            return f"{names} (no add decision: weight couldn't be read)"
        if lo >= cap:
            return f"{names} ({lo:.1f}%, at or above your {cap:g}% cap: adds held)"
        return f"{names} ({lo:.1f}%)"
    if not others:
        return ""
    if len(others) == 1:
        return f" Another group: {_o(others[0])}."
    return f" Other groups: {'; '.join(_o(c) for c in others)}."


ALLOCS_NOT_PASSED = object()    # `allocs` not given: no allocation check (🏠 Home's own call)

_LATER = (" No room figure here: a buy email came after 🏠 Home's last check and may have used some "
          "of the group's room.")
_UNCHECKED = (" No room figure here: today's buy emails couldn't be checked against 🏠 Home's last "
              "check.")


def budget_alloc_stamp(allocs):
    """C5c-3: the allocation map a budget was built from, as the sorted unique upper-cased tickers
    (str keys) of a dict; None when `allocs` isn't a dict. 🏠 Home stores it on the published
    budget as `alloc_tickers`. Never raises (None on any failure)."""
    try:
        if not isinstance(allocs, dict):
            return None
        return sorted({k.upper() for k in allocs if isinstance(k, str)})
    except Exception:
        return None


def _room_view(budget, today, top_tickers, allocs=ALLOCS_NOT_PASSED):
    """The room of the top group from `_new_position_budget_cache`, or None (the "none" view).

    Only the PUBLISHED `rooms.groups[].left_pct` is ever stated (one freshness per number), never
    `cap - lo`. The view exists only when the cache is today's (ET), its state is "ok" (a "called"
    or unknown budget sized nothing), its rooms were built, and exactly one bucket holds EVERY
    name of the top group (a held group has no bucket until a buy today touches it; a partial
    match or a group split across buckets states no number). Returns {"left", "committed",
    "extras", "worst"} (extras = the bucket's members beyond the top group's names), or
    {"withheld": "later" | "unchecked"} when `allocs` was passed, a room number would be stated
    (`left > _TOL`) and the allocations aren't all ones the budget counted (C5c-3). Never raises."""
    try:
        if not isinstance(budget, dict) or today is None:
            return None
        if budget.get("day") != _today_date(today).isoformat() or budget.get("state") != "ok":
            return None
        rooms = budget.get("rooms")
        if not isinstance(rooms, dict) or rooms.get("state") != "ok":
            return None
        groups = rooms.get("groups")
        if not isinstance(groups, list):
            return None
        top = {str(t).upper() for t in top_tickers}
        hits = []
        for g in groups:
            if not isinstance(g, dict) or not isinstance(g.get("members"), list):
                return None
            members = {str(m).upper() for m in g["members"]}
            if members & top:
                hits.append((g, members))
        if len(hits) != 1 or not top <= hits[0][1]:
            return None
        g, members = hits[0]
        left, committed = g.get("left_pct"), g.get("committed_pct")
        if not (_real(left) and _real(committed)):
            return None
        if allocs is not ALLOCS_NOT_PASSED and left > _TOL:
            stamp = budget.get("alloc_tickers")
            if not isinstance(allocs, dict) or not isinstance(stamp, list):
                return {"withheld": "unchecked"}
            counted = {str(t).upper() for t in stamp}
            if any(str(k).upper() not in counted for k in allocs):
                return {"withheld": "later"}
        return {"left": float(left), "committed": float(committed),
                "extras": sorted(members - top), "worst": bool(g.get("worst"))}
    except Exception:
        return None


def _room_text(view, cap) -> str:
    """The room sentence(s) after the new-buy clause: today's room in the top group, from a
    `_room_view`. "" when there is no view."""
    if view is None:
        return ""
    if "withheld" in view:
        return _LATER if view["withheld"] == "later" else _UNCHECKED
    left, committed = view["left"], view["committed"]
    x = "under 0.1%" if left < 0.05 else f"{left:.1f}%"
    text = ""
    if view["extras"]:
        extras = view["extras"]
        text += (f" Today's buys can join {_join(extras)} to this group, so its room counts "
                 f"{'it' if len(extras) == 1 else 'them'} too.")
    if left > _TOL and committed > _TOL:
        text += (f" After today's emailed buys and the buys 🏠 Home sizes, the group cap limits a further buy into "
                 f"the group to {x} of your holdings today.")
    elif left > _TOL:
        text += f" The group cap limits a buy into the group to {x} of your holdings today."
    elif committed > _TOL:
        text += (" Today's emailed buys and the buys 🏠 Home sizes use the rest of the group's room, so the group cap "
                 "allows no further buy into the group today.")
    else:
        text += (f" The group has no room left under {cap:g}% at the prices today's sizes used, so "
                 "the group cap allows no buy into the group today.")
    return text + (_RIDER if view["worst"] else "")


def _line_impl(read, budget=None, today=None, allocs=ALLOCS_NOT_PASSED) -> str:
    if not isinstance(read, dict):
        return _unread_line(None)
    state = read.get("state")
    if state == "not_applicable":
        return f"{_HEAD} not applicable: no holdings."
    if state == "unread":
        return _unread_line(read.get("reason"))
    if state != "ok":
        return _unread_line(None)
    comps_raw, idx, unm = read.get("components"), read.get("groups"), read.get("unmeasured")
    if not (isinstance(comps_raw, list) and isinstance(idx, list) and isinstance(unm, list)):
        return _unread_line(None)
    cap = read.get("cap")
    cap = float(cap) if _real(cap) else GROUP_CEILING
    need = read.get("need")
    need = int(need) if _real(need) else CORR_MIN_OBS_TRUSTED
    groups = []
    for i in idx:
        if isinstance(i, bool) or not isinstance(i, int) or i < 0:
            raise ValueError("unreadable group index")
        c = comps_raw[i]                      # IndexError / TypeError / KeyError: unread below
        tickers = [str(t) for t in c["tickers"]]
        lo = c.get("lo")
        groups.append({"tickers": tickers, "lo": float(lo) if _real(lo) else None})
        if not tickers:
            raise ValueError("empty group")
    if unm:
        for u in unm:
            if not isinstance(u, dict) or not isinstance(u.get("ticker"), str):
                raise ValueError("unreadable unmeasured item")
        return _unmeasured_line(unm, groups, cap, need)
    close = _close_of(read.get("as_of"))
    if not groups:
        asof = f" (as of {close})" if close else ""
        return (f"{_HEAD} no two holdings have a correlation of {CORR_HIGH_PAIRS_THRESHOLD:.2f} "
                f"or more{asof}, so no add is held for group weight today; "
                + _NEW_BUY.format(cap=cap, links="its links")
                + f" Any size Grow Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email gives a new buy keeps the holdings it moves "
                  f"with at or under {cap:g}% after the trade.")
    top = groups[0]
    members = ", ".join(top["tickers"])
    if top["lo"] is None:
        return (f"{_HEAD} no buy or add decision for {members} today: they move together, but "
                "their combined weight couldn't be read.")
    link = f"linked as of {close}; weights at today's prices" if close else "weights at today's prices"
    lo = top["lo"]
    n = len(top["tickers"])
    if lo >= cap:
        head = (f"{_HEAD} {members} move together and are {lo:.1f}% of your holdings ({link}), at or "
                f"above your {cap:g}% group cap. No adds to these {_COUNT_WORDS.get(n, str(n))} and no "
                f"new buy that moves with them today; buys reopen when the group is under {cap:g}%.")
    else:
        word = _COUNT_WORDS.get(n, str(n))
        head = (f"{_HEAD} {members} move together and are {lo:.1f}% of your holdings ({link}), under "
                f"your {cap:g}% group cap. No add to these {word} is held for group weight today; "
                f"any size Grow Today gives one of them, and any size Grow Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email gives "
                f"a new buy that moves with them, keeps the group at or under {cap:g}% after the "
                "trade; " + _NEW_BUY.format(cap=cap, links="its link to them")
                + _room_text(_room_view(budget, today, top["tickers"], allocs), cap))
    return head + _others_text(groups[1:], cap) + _TAIL


def group_line(read, budget=None, today=None, allocs=ALLOCS_NOT_PASSED) -> str:
    """Plain text for st.caption (no `$`, no markdown, no HTML): the group cap's decision for the
    book, from a `group_cap.read` dict. States, in this precedence: unread (incl. a malformed
    read), not applicable, a holding that can't be measured (no decision while one exists), no
    group, a top group whose weight couldn't be read, a top group at or above the cap
    (inclusive), a top group under it. Never raises.

    ClusterWeightUncapped C5d: an under-cap line states what sizes the buys into the group (any
    size Grow Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email gives keeps the group at or under the cap after the trade),
    and, when `budget` (`_new_position_budget_cache`, read with `get_or_offline`) is today's
    (`budget["day"]` equals `today.isoformat()`, ET), is state "ok" and has one room bucket that
    holds the whole top group, the room left in it after today's emailed buys and the buys 🏠 Home sizes. A budget
    that is absent, stale, called, unbuilt, or whose bucket doesn't match adds nothing (the
    cards and the 📐 line own those causes); a trend-held day has no bucket, so no number.

    C5c-3: `allocs` (today's strict allocation map, `_budget_strict_allocations()`) is passed by the
    🕸 tab and 🏆 Health, which can be read after 🏠 Home built the budget; 🏠 Home's own Notices
    call does not pass it. When passed and a room NUMBER would be stated, it is stated only if
    `allocs` is a dict and every ticker in it is in the budget's `alloc_tickers` stamp
    (`budget_alloc_stamp` of the map Home built it from). The table is first-writer-wins per
    (day, ticker) and a row only ever gains `released_at` (which frees room), so a covered map
    can't have used more room than the budget counted. Otherwise the number is replaced by a
    clause saying why (a later email, or allocations that couldn't be checked). The number-free
    sentences ("no further buy", "no room left") are kept: a later email only uses more room.
    Not passed = unchanged."""
    try:
        return _line_impl(read, budget, today, allocs)
    except Exception:
        return _unread_line(None)


def tab_no_cluster_text(read) -> str | None:
    """For the 🕸 tab's "no cluster" success line: the text to show INSTEAD when the group cap's
    read names a group (the cap keeps links from the last GROUP_LINK_LOOKBACK_SESSIONS sessions,
    the tab reads today's matrix, so the two can differ). None when the read names no group, or
    isn't a readable ok read. Never raises."""
    try:
        if (isinstance(read, dict) and read.get("state") == "ok"
                and isinstance(read.get("groups"), list) and read["groups"]):
            return (f"No cluster in today's correlation window; the group cap above keeps links from "
                    f"the last {GROUP_LINK_LOOKBACK_SESSIONS} sessions.")
    except Exception:
        pass
    return None


_PAIR_HEAD = "No trim on this pair: the app sells on stops, Sell calls and caps, not on correlation alone."
_PAIR_TAIL = "Buys into their group follow the group cap on 🏠 Home."
_NOT_PAUSED = "not paused by correlation today"
_HELD_UNREAD = "held until the correlation check can run"


_NO_COVERAGE_ARG = object()


def add_blocks_cache_entry(cluster_map, pair_map, *, day, epoch,
                           corr_coverage=_NO_COVERAGE_ARG) -> dict:
    """The `_corr_add_blocks_cache` value: the G-25 (cluster) and G-26 (pair) add-pause maps Grow
    Today checked, with the ET day and portfolio epoch they describe. Each map keeps its own
    three-state meaning (None = couldn't check, {} = checked and clean, populated = firing).

    `corr_coverage` (HealthOtherDimensionCopy: pass the SAME coverage Home gives Grow Today): when
    given, the entry also carries `left_out`, the RAW list of holdings the correlation read left
    out (`corr_window.raw_left_out`, no count filter), because Grow Today holds an add on such a
    name even when neither map names it. A coverage that is not a dict reads as [] (Grow Today
    itself then holds nothing for it). When not given the key is absent: an unknown, which a
    consumer reads as "the check didn't complete". Never raises."""
    try:
        d = _today_date(day).isoformat()
    except Exception:
        d = None
    entry = {"day": d, "epoch": epoch, "cluster": cluster_map, "pair": pair_map}
    if corr_coverage is not _NO_COVERAGE_ARG:
        try:
            from stock_analyzer import corr_window       # lazy: keeps this module light
            entry["left_out"] = [dict(x) for x in corr_window.raw_left_out(corr_coverage)]
        except Exception:
            entry["left_out"] = None
    return entry


def add_blocks_from_cache(cache, today, epoch) -> dict:
    """The maps in `_corr_add_blocks_cache`, only when the entry describes `today` (ET) and the
    current portfolio epoch: {"state": "ok", "cluster": map|None, "pair": map|None}, plus
    "left_out": [{"ticker", ...}] only when the entry carries a list of them (same day / epoch
    check as the maps; an entry without the field, or with a non-list, has no "left_out" key,
    which `health_decisions` reads as unknown and never as "none left out"). Anything else
    reads as {"state": "unread", "reason": <Home's not-loaded reason>}, so a consumer states that no
    add decision is made rather than decide from a stale or absent read. Never raises."""
    try:
        if (isinstance(cache, dict) and epoch is not None and cache.get("epoch") == epoch
                and cache.get("day") == _today_date(today).isoformat()
                and "cluster" in cache and "pair" in cache):
            out = {"state": "ok", "cluster": cache["cluster"], "pair": cache["pair"]}
            if isinstance(cache.get("left_out"), list):
                out["left_out"] = cache["left_out"]
            return out
    except Exception:
        pass
    from stock_analyzer import budget_view            # lazy: budget_view imports a wide set
    return {"state": "unread", "reason": budget_view.HOME_NOT_LOADED_WHY}


def _is_thin(entry) -> bool:
    return isinstance(entry, dict) and entry.get("sample") == "thin"


def _entry_of(block_map, ticker):
    """The map's entry for `ticker`, None when the map has none. A map that isn't a dict, or an
    entry that isn't one, raises (the caller words that as the check not completing)."""
    if not isinstance(block_map, dict):
        raise TypeError("add-pause map unreadable")
    if ticker not in block_map:
        return None
    entry = block_map[ticker]
    if not isinstance(entry, dict):
        raise TypeError("add-pause entry unreadable")
    return entry


def _partner_names(entry) -> list:
    """Upper-cased partner tickers of a G-25 (tuples) or G-26 (dicts) entry."""
    out = []
    for p in entry.get("partners", []):
        name = p.get("partner") if isinstance(p, dict) else (p[0] if isinstance(p, (list, tuple)) and p else p)
        if isinstance(name, str) and name.strip():
            out.append(name.strip().upper())
    return out


def _partners_of(entry, ticker, other) -> list:
    """The entry's partners other than `ticker`, sorted. An entry that names none (empty or
    missing `partners`) is about the card's other name, so that name is the partner."""
    names = sorted({p for p in _partner_names(entry) if p != ticker})
    return names or [other]


def _join_or(parts: list) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " or " + parts[-1]


def _count_clause(entry) -> str:
    n = entry.get("n_obs")
    if isinstance(n, int) and not isinstance(n, bool):
        return (f" ({n} shared daily return{'' if n == 1 else 's'}, "
                f"{CORR_MIN_OBS_TRUSTED} needed)")
    return ""


def _clause_for(ticker, other, view) -> str:
    """What the correlation gates do to adds on `ticker` today, first match wins (the order
    daily_briefing gates in: the firm G-26 pair pause, the firm G-25 new-link pause, then a thin
    entry measured too young to bind, then the unread hold)."""
    pair, cluster = view["pair"], view["cluster"]
    pe = _entry_of(pair, ticker) if pair is not None else None
    ce = _entry_of(cluster, ticker) if cluster is not None else None
    for entry, kind in ((pe, "pair"), (ce, "cluster")):
        if entry is not None and not _is_thin(entry):
            partners = _partners_of(entry, ticker, other)
            names = sorted({ticker, *partners})
            if kind == "pair":
                thr = f"at or above {CORR_DANGER_PAIRS_THRESHOLD:.2f}"
                if partners == [other]:
                    return f"paused while the pair stays {thr} and you hold both"
                if len(partners) == 1:
                    return f"paused while {_join(names)} stay {thr} and you hold both"
                # Several partners: the pause lasts while ANY one pair stays correlated.
                return (f"paused while {ticker} stays {thr} with {_join_or(partners)} "
                        f"and you hold both names of that pair")
            link = (f"the new link between {_join(names)}" if len(names) == 2
                    else f"the new links among {_join(names)}")
            return f"paused until you review {link} in 🧬 Structural Scan"
    for entry, kind in ((pe, "pair"), (ce, "cluster")):
        if entry is not None:
            partners = _partners_of(entry, ticker, other)
            names = _join(sorted({ticker, *partners}))
            what = (f"the correlation between {names}" if kind == "pair"
                    else f"the new link between {names}" if len(partners) == 1
                    else f"the new links among {names}")
            return f"paused until {what} can be measured{_count_clause(entry)}"
    if pair is None or cluster is None:
        return _HELD_UNREAD
    return _NOT_PAUSED


def _adds_sentence(subject: str, clause: str) -> str:
    if clause == _NOT_PAUSED:
        return f"Adds on {subject} aren't {clause[len('not '):]}."
    return f"Adds on {subject} are {clause}."


def _pair_line_impl(t1, t2, view) -> str:
    if not (isinstance(t1, str) and isinstance(t2, str) and t1.strip() and t2.strip()):
        raise ValueError("pair names unreadable")
    a, b = t1.strip().upper(), t2.strip().upper()
    if not isinstance(view, dict):
        raise TypeError("add-pause view unreadable")
    if view.get("state") == "unread":
        why = view.get("reason")
        why = why.strip() if isinstance(why, str) and why.strip() else "the correlation pause check didn't complete"
        if why.endswith("."):
            why = why[:-1]
        add = f"No add decision for {a} or {b} today: {why}."
    elif view.get("state") == "ok" and "pair" in view and "cluster" in view:
        ca, cb = _clause_for(a, b, view), _clause_for(b, a, view)
        add = (_adds_sentence(f"{a} and {b}", ca) if ca == cb
               else f"{_adds_sentence(a, ca)} {_adds_sentence(b, cb)}")
    else:
        raise ValueError("add-pause view unreadable")
    return f"{_PAIR_HEAD} {add} {_PAIR_TAIL}"


def pair_line(t1, t2, view) -> str:
    """Plain text for a correlated pair card (📡 Signals, 🔗 Risk Analysis): the app's call on the
    pair (no trim: it sells on stops, Sell calls and caps, not on correlation) and, per name, whether
    Grow Today pauses adds on it today, from the G-26 / G-25 maps Home published (`view` is
    `add_blocks_from_cache`'s result). An unread view says no add decision is made and why. Never
    raises."""
    try:
        return _pair_line_impl(t1, t2, view)
    except Exception:
        names = (f"{t1.strip().upper()} or {t2.strip().upper()}"
                 if isinstance(t1, str) and isinstance(t2, str) and t1.strip() and t2.strip()
                 else "either name")
        return (f"No trim on this pair. No add decision for {names} today: the correlation pause "
                f"check didn't complete. {_PAIR_TAIL}")

"""Re-stamp Grow Today's group rooms after an in-app trade (GroupReReadAfterTrade, lane B chunk 1,
owner 2026-12-28: variant C' with guards B1-B3b).

A Grow Today pick or add carries a `group_room` stamp (`group_cap.room_stamp`): the held names its group
decision rested on, written when Home's group read was taken. `cap_room` sizes the pick into the post-trade
group room from that stamp. After the owner logs a trade in the app the book changed (a bought name N can
join a held name's group, a new short-history holding widens every set to the whole book, a full exit
narrows one), but the stamp on a pick Home already built is from before the trade, so a page that copies
Home's republished size can charge the pick to a set that is too small and size it past `GROUP_CEILING`.

`restamp` re-decides each `new_picks` / `add_positions` item against the POST-trade group read
(`group_cap.decide`, with the in-session bundles Home built the picks from) and rewrites ONLY its
`group_room`:

* a CLEAR decision gets a fresh `group_cap.room_stamp` (a post-trade component: closed under the read);
* anything else (a firm hold, a no-decision, an unread decision, a pick whose bundle isn't in session, an
  add whose name is no longer held) has its stamp DROPPED. A missing stamp reads as UNKNOWN downstream
  (`cap_room.meta_of`), never as "no group": the pick gets no size and its card says its group couldn't
  be read, which is today's behaviour for an unstamped name. A dropped key is never `{"set": None}`.

Fail closed (guard B1): an unreadable read (None, not a dict, state "unread" or any state but "ok" /
"not_applicable") or any exception drops EVERY stamp and reports `ok` False, so the caller must not publish
the re-stamp marker that lets a page skip its pre-trade strip. If even dropping fails the result is
`{"grow": None, "ok": False}` and the caller must not publish that grow at all.

Pure: no I/O, no clock, no streamlit. It never mutates its inputs (the grow dict and every item it changes
are shallow copies), never moves an item between lists, and touches no key but `group_room` on `new_picks`
and `add_positions` items: `group_held_*`, `overflow_picks`, `flat_day_held`, `group_cap` and the lane lists
are left alone. It deliberately does NOT call `group_cap.apply_to_grow`, which resets `group_held_*`. No
constant lives here: every cap is in `group_cap`'s read. Decision-bearing, so it is a `_GATE_FILES` member
(the lead adds it). Not wired into the app until lane A's chunk 3.
"""
from __future__ import annotations

from collections.abc import Mapping

from stock_analyzer import group_cap

_KEYS = ("new_picks", "add_positions")
_READABLE = ("ok", "not_applicable")


def _norm(t):
    return group_cap._norm(t)


def _without_stamp(it):
    """A copy of `it` with no `group_room` key (a non-dict item is returned as is)."""
    if not isinstance(it, dict):
        return it
    out = dict(it)
    out.pop("group_room", None)
    return out


def _drop_all(grow) -> dict:
    """B1: a copy of `grow` with `group_room` removed from EVERY new_picks / add_positions item;
    ok False. {"grow": None, "ok": False} if even that fails (the caller must not publish)."""
    try:
        out = dict(grow)
        for key in _KEYS:
            lst = grow.get(key)
            if isinstance(lst, list):
                out[key] = [_without_stamp(it) for it in lst]
        return {"grow": out, "ok": False}
    except Exception:
        return {"grow": None, "ok": False}


def _stamped(it, stamp):
    out = dict(it)
    if stamp is None:
        out.pop("group_room", None)
    else:
        out["group_room"] = stamp
    return out


def _restamp(grow, read, bundles, as_of) -> dict:
    if not (isinstance(read, dict) and read.get("state") in _READABLE):
        return _drop_all(grow)
    ok_state = read.get("state") == "ok"
    stamp_as_of = as_of if as_of is not None else read.get("as_of")
    nb: dict = {}
    if isinstance(bundles, Mapping):
        for key, v in bundles.items():
            n = _norm(key)
            if n:
                nb[n] = v
    hw = read.get("held_weights")
    # a "not_applicable" read has no holdings, so every add in it is a sold-out name
    held_names = {_norm(k) for k in hw} if ok_state and isinstance(hw, dict) else set()

    def _one(it, held):
        if not isinstance(it, dict):
            return it
        tk = _norm(it.get("ticker"))
        if tk is None:
            return _stamped(it, None)
        if held:
            if tk not in held_names:                     # sold out: its group no longer exists
                return _stamped(it, None)
            d = group_cap.decide(read, tk, held=True, candidate=None)
        else:
            if ok_state and tk not in nb:                # no in-session bundle: never guessed
                return _stamped(it, None)
            d = group_cap.decide(read, tk, held=False, candidate=nb.get(tk))
        if d.get("decision") != group_cap.CLEAR:
            return _stamped(it, None)
        return _stamped(it, group_cap.room_stamp(d, stamp_as_of))

    out = dict(grow)
    for key, held in (("new_picks", False), ("add_positions", True)):
        lst = grow.get(key)
        if isinstance(lst, list):
            out[key] = [_one(it, held) for it in lst]
    return {"grow": out, "ok": True}


def restamp(grow, read, bundles, *, as_of=None) -> dict:
    """`{"grow": <grow with fresh group_room stamps>, "ok": bool}`.

    `grow` is Grow Today's dict (`new_picks` / `add_positions` lists of item dicts); `read` is the
    POST-trade `group_cap.read` of the book; `bundles` maps a ticker to its held_data-shaped price entry
    (`{"df": frame}`: Home's in-session candidate map), None / not a mapping = no bundle for anyone;
    `as_of` overrides the stamp's date (default: the read's own `as_of`).

    A readable read ("ok" or "not_applicable"; `group_cap.decide` gives CLEAR with no set for the
    latter, so every stamp reads "joins no held group") returns ok True. Per item: a new pick is
    decided with `decide(read, tk, held=False, candidate=bundles[tk])` and, in an "ok" read, loses its
    stamp when `bundles` has no entry for it (the entry itself may be None = no usable prices: that is
    `decide`'s own call); an add is decided with `held=True` and loses its stamp when it is no longer
    held (not in an "ok" read's `held_weights`, or any add in a "not_applicable" read: no holdings);
    any decision but CLEAR drops the stamp (UNKNOWN downstream). An unreadable read or any exception: every stamp dropped, ok False (B1). `grow` not a
    dict is returned as given with ok False. Never raises; never mutates its inputs."""
    if not isinstance(grow, dict):
        return {"grow": grow, "ok": False}
    try:
        return _restamp(grow, read, bundles, as_of)
    except Exception:
        return _drop_all(grow)

"""The correlated-group cap's decision, worded for 🏠 Home's Notices and the 🧩 Intelligence tab.

ClusterWeightUncapped C4a (docs/plans/cluster-weight-b-c.md section 9 strings, section 10 C4).
`group_line` renders the dict `group_cap.read` returns (as published in `_group_cap_cache` and
returned by `group_cap_surfaces.read_from_cache`) as one plain line that STATES the call: which
group is at or above the cap and what that holds, that no add is held for group weight (and when a
new buy still is), or that no buy or add decision is made today and why. `pair_line` states "no trim on this pair" for the Signals and
Risk Analysis pair cards. The golden rule: the text decides, it never informs: no disclaimer, no
second voice beside the decision.

This module holds no group logic. Membership, weights and the cap come from the read; the wording's
numbers come from `constants` (the read's own `cap` / `need` first). It replaces the N1 C6
`largest_cluster_read` / `cluster_read_text`, which recomputed a group from the correlation matrix
beside the cap's own read.

Pure: constants and the sibling pure `group_cap` clause helper. No clock, no streamlit, no db.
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
from stock_analyzer.group_cap import _clause

_HEAD = "🕸 Correlated-group cap:"
_DIDNT_COMPLETE = "the group check didn't complete"
_TAIL = (" No group trim: the app sells on stops, Sell calls and the sector and single-name caps, "
         "not on group weight.")
_NEW_BUY = ("a new buy is held when the holdings it moves with together reach {cap:g}%, or when {links}"
            " can't be measured.")
_COUNT_WORDS = {2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight",
                9: "nine", 10: "ten"}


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


def _line_impl(read) -> str:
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
                + _NEW_BUY.format(cap=cap, links="its links"))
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
        head = (f"{_HEAD} {members} move together and are {lo:.1f}% of your holdings ({link}), under "
                f"your {cap:g}% group cap. Adds to these {_COUNT_WORDS.get(n, str(n))} aren't held for "
                "group weight today; " + _NEW_BUY.format(cap=cap, links="its link to them"))
    return head + _others_text(groups[1:], cap) + _TAIL


def group_line(read) -> str:
    """Plain text for st.caption (no `$`, no markdown, no HTML): the group cap's decision for the
    book, from a `group_cap.read` dict. States, in this precedence: unread (incl. a malformed
    read), not applicable, a holding that can't be measured (no decision while one exists), no
    group, a top group whose weight couldn't be read, a top group at or above the cap
    (inclusive), a top group under it. Never raises."""
    try:
        return _line_impl(read)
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


def pair_line(level) -> str:
    """Plain text for a correlated pair card: the app's call on the pair. A danger-tier pair pauses
    adds on both names and takes no trim; any other pair takes no trim and pauses no add of its
    own (a pair that is a new link since the last Structural Scan pauses adds until reviewed there).
    Never raises."""
    d = CORR_DANGER_PAIRS_THRESHOLD
    if level == "danger":
        return (f"No trim on this pair: Grow Today pauses adds on both names while they stay at or above "
                f"{d:.2f}; the app sells on stops, Sell calls and caps, not on correlation alone. Buys "
                "into their group follow the group cap on 🏠 Home.")
    return (f"No trim on this pair. Below {d:.2f} the pair itself pauses no add; while it is a new link "
            "since your last 🧬 Structural Scan, adds on both names are paused until you review it "
            "there. Buys into their group follow the group cap on 🏠 Home.")

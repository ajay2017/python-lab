"""The morning email's held 📋 list (D1 C5, Q2 b; owner 2026-12-29; spec c:/tmp/planner_1229/d1_c5_build_spec.md).

The morning email lists EVERY Ready 📋 Watchlist name it is not buying today, with the app's call and the
reason: "not a buy today" (a firm hold: a check holds it, with its lift where it has one) or "no decision"
(a check that couldn't run). Before this module those names were dropped silently: a held card never
reached `entries`, a Grow-held entry was left out by `morning_email.leave_out_grow_held`, and a name whose
bundle or card couldn't be built left only an `errors` line. A name the email decides on is never dropped
without a word.

The send rule is R13 and is NOT touched here: a held row is never a counted part of the send gate, and when
the email sends is unchanged. This module only words what a sent email prints below its buy cards.

Three sources, one list (de-duplicated by ticker, first one kept: card, then Grow, then unbuilt):
  * "card": a held 📋 card (`watchlist_card_call.is_held_card`), stated by `watchlist_card_call.decide`'s
    held branch, which classifies by 🏠 Home's own `watchlist_lane.is_abstention` (one classifier, both
    surfaces);
  * "grow": a name `morning_email.leave_out_grow_held` left out because 🏠 Grow Today holds it (a per-name
    veto in `watchlist_lane.VETO_KEYS`, or a Grow day hold), worded from Grow's own list;
  * "unbuilt": one grouped "no decision" row for the names whose data or card couldn't be built;
  * "unlisted": when the engine couldn't build the list at all (`held_unread`), ONE grey "no decision" row.

Pure: no I/O, no clock, no streamlit. Never raises (on an error it returns the "couldn't be listed" item,
never a silent []); inputs are never mutated. Plain text out; `notify` escapes it at the sink. This words
the decision an email states for a name it does not buy, so it is a `_GATE_FILES` member.
"""
from __future__ import annotations

import math

from stock_analyzer import grow_veto_kind, watchlist_card_call, watchlist_lane

# Drafts that decide; the lead re-reads them against Home's boxes.
HELD_POINTER = "🏠 Grow Today re-checks it when you open it."
HELD_POINTER_MANY = "🏠 Grow Today re-checks them when you open it."
# The unbuilt row's pointer states what Home does, never "re-checks": Home gives an unbuilt name no size
# (no decision) until a scan loads its data. No "all day" / "next scan decides it": in EST there is no 10:45
# re-scan, and in EDT the rerun replaces the record (`watchlist_lane.merge_run`).
UNBUILT_POINTER = "🏠 Grow Today gives it no size until a scan loads its data."
UNBUILT_POINTER_MANY = "🏠 Grow Today gives them no size until a scan loads their data."
UNBUILT_ONE = "No decision: its data couldn't be loaded this run."
UNBUILT_MANY = "No decision: their data couldn't be loaded this run."
UNLISTED_LINE = ("No decision on the 📋 Watchlist names it isn't buying: they couldn't be listed this run. "
                 "🏠 Grow Today states each one's call when you open it.")
GROW_HELD_LEAD = "Held by 🏠 Grow Today"
GROW_NODEC_LEAD = "No decision by 🏠 Grow Today"
GROW_UNKNOWN = "No decision: 🏠 Grow Today's hold on it couldn't be read."

_NOT_BUY = watchlist_card_call.KIND_NOT_TODAY
_NO_DEC = watchlist_card_call.KIND_NO_DECISION

SOURCE_CARD, SOURCE_GROW, SOURCE_UNBUILT, SOURCE_UNLISTED = "card", "grow", "unbuilt", "unlisted"
_SOURCE_RANK = {SOURCE_CARD: 0, SOURCE_GROW: 1}
_KIND_RANK = {_NOT_BUY: 0, _NO_DEC: 1}

# The call and the reason phrase of every `watchlist_lane.VETO_KEYS` list, and the per-item override
# (a group abstention, a fund's beta that couldn't run, a news skip with no reason of its own), are
# `grow_veto_kind`'s: the SAME table the 📋 Watchlist page reads, so a name is never "not a buy" here and
# "no decision" there (D1 C5 fix B1).


def _tk(v) -> str:
    return str(v if v is not None else "").strip().upper()


def _num(v):
    """A finite float, else None (a bool, NaN, inf or non-number is None)."""
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _phrase(text) -> str:
    return str(text).strip().rstrip(".").strip()


def _row(ticker, score, kind, line) -> dict:
    return {"ticker": ticker, "score": score, "kind": kind, "line": line, "source": SOURCE_GROW}


def _items_by_ticker(items) -> list:
    """[(ticker, score)] for the left-out names, de-duplicated by ticker (first kept); a bare ticker or
    a dict carrying one. An entry that names no ticker is skipped."""
    out, seen = [], set()
    for it in (items if isinstance(items, (list, tuple)) else []):
        tk = _tk(it.get("ticker") if isinstance(it, dict) else it)
        if tk and tk not in seen:
            seen.add(tk)
            out.append((tk, _num(it.get("score")) if isinstance(it, dict) else None))
    return out


def left_out(item_lists, tickers) -> list:
    """The items (dicts, or bare tickers) of `item_lists` (a list of lists, searched in order) whose
    upper-cased ticker is in `tickers`, de-duplicated by ticker (first kept), in search order: the
    entries first, then the Still Ready names. The cron hands this to `grow_held` so a name Grow Today
    left out is worded from its own entry / Still Ready item. Non-list inputs read as empty. Never
    raises."""
    try:
        want = {_tk(t) for t in (tickers if isinstance(tickers, (list, tuple, set, frozenset)) else [])}
        out, seen = [], set()
        for lst in (item_lists if isinstance(item_lists, (list, tuple)) else []):
            for it in (lst if isinstance(lst, (list, tuple)) else []):
                tk = _tk(it.get("ticker") if isinstance(it, dict) else it)
                if tk and tk in want and tk not in seen:
                    seen.add(tk)
                    out.append(it)
        return out
    except Exception:
        return []


def _find_veto(grow, ticker):
    """(key, item) of the FIRST `VETO_KEYS` list (in tuple order) holding `ticker`, else (None, None)."""
    for key in watchlist_lane.VETO_KEYS:
        lst = grow.get(key) if isinstance(grow, dict) else None
        for it in (lst if isinstance(lst, list) else []):
            if isinstance(it, dict) and _tk(it.get("ticker")) == ticker:
                return key, it
    return None, None


def grow_held(items, gate, grow) -> "list[dict]":
    """The 📋 names 🏠 Grow Today held out of the email, each with the call and the reason.

    `items`: the left-out entry / Still Ready dicts (or bare tickers). `gate`: `watchlist_lane.email_gate(grow)`.
    Returns [{"ticker", "score", "kind", "line", "source": "grow"}]:
      gate "held" (a Grow day hold)  -> each is not a buy: "Held by 🏠 Grow Today: <why>."
      gate "ok"                      -> from the FIRST `VETO_KEYS` list holding the name: not a buy
                                        "Held by 🏠 Grow Today: <reason>.", or no decision
                                        "No decision by 🏠 Grow Today: <reason>." (the item's own `reason`
                                        wins over the table's); no list found: `GROW_UNKNOWN`
      gate "unread" / malformed      -> [] (the cron's grow_unread box states it).
    Never raises."""
    try:
        names = _items_by_ticker(items)
        state = gate.get("state") if isinstance(gate, dict) else None
        if state == "held":
            why = _phrase(gate.get("why") or "an entry check holds the day")
            return [_row(tk, sc, _NOT_BUY, f"{GROW_HELD_LEAD}: {why}.") for tk, sc in names]
        if state != "ok":
            return []
        out = []
        for tk, sc in names:
            key, item = _find_veto(grow, tk)
            if key is None:
                out.append(_row(tk, sc, _NO_DEC, GROW_UNKNOWN))
                continue
            kind, phrase = grow_veto_kind.classify(key, item)
            own = item.get("reason")
            # a "no decision" states the shared fixed phrase (the item's own reason can carry a second call);
            # a firm hold may state the item's own, more specific reason (same call as the page)
            reason = _phrase(phrase if kind == _NO_DEC or not (isinstance(own, str) and own.strip())
                             else own)
            lead = GROW_HELD_LEAD if kind == _NOT_BUY else GROW_NODEC_LEAD
            out.append(_row(tk, sc, kind, f"{lead}: {reason}."))
        return out
    except Exception:
        try:
            return [_row(tk, sc, _NO_DEC, GROW_UNKNOWN) for tk, sc in _items_by_ticker(items)]
        except Exception:
            return []


def _entry(source, tickers, score, kind, line, pointer) -> dict:
    return {"source": source, "ticker": tickers[0] if len(tickers) == 1 else None,
            "tickers": list(tickers), "score": score, "kind": kind,
            "badge": watchlist_card_call._BADGE[kind], "tone": watchlist_card_call._TONE[kind],
            "line": line, "pointer": pointer}


def _unlisted() -> dict:
    return _entry(SOURCE_UNLISTED, [], None, _NO_DEC, UNLISTED_LINE, None)


def _sort_key(it) -> tuple:
    sc = it["score"]
    return (_KIND_RANK[it["kind"]], _SOURCE_RANK[it["source"]], sc is None,
            -(sc if sc is not None else 0.0), it["ticker"] or "")


def listing(held_cards, grow_items, unbuilt, *, held_unread, called) -> "list[dict]":
    """The held list the email prints, in display order.

    Each item: {"source": "card" | "grow" | "unbuilt" | "unlisted", "ticker": str | None, "tickers": [str],
    "score", "kind", "badge", "tone", "line", "pointer"} (a card's kind / badge / tone / line come from
    `watchlist_card_call.decide`; a grow item from `grow_held`'s rows). `held_cards`: the engine's held
    card dicts; `grow_items`: `grow_held`'s rows; `unbuilt`: tickers whose data or card couldn't be
    built; `held_unread` True: the engine couldn't build the held list (`held_ready` None), so ONE
    "unlisted" no-decision row replaces the card items (the grow and unbuilt items still render);
    `called`: the budget's margin-called state (`watchlist_card_call.is_called`).

    Order: not a buy before no decision, then card before grow, then score descending (a missing score
    last), then ticker; the one "unbuilt" row last, then "unlisted". A ticker listed once (first kept).
    Never raises: on an error the result is the one "unlisted" row, never a silent []."""
    try:
        seen: set = set()
        rows = []
        if not held_unread:
            for card in (held_cards if isinstance(held_cards, (list, tuple)) else []):
                tk = _tk(card.get("ticker")) if isinstance(card, dict) else ""
                # N6: only a held card is this list's business (a buy card would KeyError the whole list)
                if not tk or tk in seen or not watchlist_card_call.is_held_card(card):
                    continue
                seen.add(tk)
                d = watchlist_card_call.decide(card, called=called is True)
                rows.append(_entry(SOURCE_CARD, [tk], _num(card.get("score")), d["kind"], d["line"],
                                   HELD_POINTER))
        for g in (grow_items if isinstance(grow_items, (list, tuple)) else []):
            tk = _tk(g.get("ticker")) if isinstance(g, dict) else ""
            if not tk or tk in seen or g.get("kind") not in _KIND_RANK:
                continue
            seen.add(tk)
            rows.append(_entry(SOURCE_GROW, [tk], _num(g.get("score")), g["kind"], g.get("line"),
                               HELD_POINTER))
        rows.sort(key=_sort_key)
        left = sorted({t for t in (_tk(x) for x in (unbuilt if isinstance(unbuilt, (list, tuple)) else []))
                       if t and t not in seen})
        if left:
            many = len(left) > 1
            rows.append(_entry(SOURCE_UNBUILT, left, None, _NO_DEC,
                               UNBUILT_MANY if many else UNBUILT_ONE,
                               UNBUILT_POINTER_MANY if many else UNBUILT_POINTER))
        if held_unread:
            rows.append(_unlisted())
        return rows
    except Exception:
        return [_unlisted()]


def names(items) -> "list[str]":
    """The tickers `listing`'s items list, in display order (an "unlisted" row lists none). Never raises."""
    try:
        return [t for it in (items if isinstance(items, (list, tuple)) else []) if isinstance(it, dict)
                for t in it.get("tickers", [])]
    except Exception:
        return []


def summary_line(items) -> "str | None":
    """The cron's one log line for a sent email: "morning email: listed N 📋 name(s) not bought today
    (T1 not_today, T2 no_decision, ...)"; None when no name is listed. Never raises."""
    try:
        parts = [f"{t} {it['kind']}" for it in items if isinstance(it, dict) for t in it.get("tickers", [])]
        if not parts:
            return None
        return f"morning email: listed {len(parts)} 📋 name(s) not bought today (" + ", ".join(parts) + ")"
    except Exception:
        return None

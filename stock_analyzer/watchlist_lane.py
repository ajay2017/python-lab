"""The scan lane's Watchlist run record (BuyWindowSplit Part 2 C2) and the lane decision built on it
(C3a-1, `decide`, not wired anywhere yet). Pure: no I/O, no clock.

Purpose. The 09:45 ET scan computes today's Watchlist Ready set once
(`compute_watchlist_entries`). C2 stores that set so later surfaces (the Home lane, Grow Today's
greyed list) can read what the scan decided without recomputing it. This commit is a SHADOW
write: nothing reads the record yet, no email, size or call changes with it.

Storage. One `alert_state` row, `cron_runner._WATCHLIST_RUN_ROW` = 13: the JSON record sits in
`last_fingerprint`, the ET day in `last_emailed_date`, no DDL (the row self-creates on upsert).
`stock_analyzer.db.load_alert_state_strict(13)` reads it back; `read_run` turns that read into
a status so a consumer can tell "no row" from "the DB was offline" from "yesterday's record".

Never downgrade (`merge_run`). The EDT 10:45 slot runs the scan a second time. A later run that
did NOT finish (failed / unchecked / db_unavailable) must not replace a same-day record that DID
(ok): the ok record is kept and the later run is noted in `later_run`. A later ok run replaces an
earlier ok one (the 10:45 recheck wins), and an earlier unfinished record never blocks a later
one.

None semantics. `state` is the decision; the lists carry it:
  * state "ok": `ready` / `trend_held` / `scanner_go_ready` are lists ([] = checked, none).
  * any other state: all three are None ("couldn't check"), never [].
`decode_run` and `read_run` never return [] and never raise: anything unreadable (including a
record whose lists don't match its state) is None / "unreadable", so a malformed row can never
read as a checked, empty Ready set.
"""
from __future__ import annotations

import json
from datetime import date, datetime

from stock_analyzer import daily_budget, group_cap, session_label, session_phase, trade_entry_checks
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.market_time import ET

VERSION = 1
STATES = ("ok", "unchecked", "failed", "db_unavailable")


def run_state(payload, crashed) -> str:
    """The state the scan's Watchlist run ended in.

    failed (crashed, or no payload) > db_unavailable (the watchlist / holdings read failed) >
    unchecked (a suppressing read failed: `entries_unchecked` non-empty, or `entries` /
    `still_ready` / `trend_held` could not be built, None, or `scanner_go_ready` is not a list) > ok."""
    if crashed or not isinstance(payload, dict):
        return "failed"
    if payload.get("reason") == "db_unavailable":
        return "db_unavailable"
    unchecked = payload.get("entries_unchecked")
    # `entries` None is the engine's "couldn't read" sentinel (only with db_unavailable); fail closed.
    # A `scanner_go_ready` that is not a list (missing, None, a string) is unknown too: `build_run`
    # would store None for it under an ok state, which `decode_run` rejects (C2 confirming round).
    if (unchecked or payload.get("entries") is None or payload.get("still_ready") is None
            or payload.get("trend_held") is None
            or not isinstance(payload.get("scanner_go_ready"), list)):
        return "unchecked"
    return "ok"


def _item(row, asset_types):
    """{"ticker", "score", "asset_type"} from an entry / still-ready / trend-held item."""
    tk = str(row.get("ticker") or "").strip().upper()
    at = row.get("asset_type")
    if at is None and isinstance(asset_types, dict):
        at = asset_types.get(tk)
    return {"ticker": tk, "score": row.get("score"), "asset_type": at}


def build_run(payload, crashed, *, day, at_iso) -> dict:
    """The record for this run (`day` a date, `at_iso` the run's ET timestamp)."""
    state = run_state(payload, crashed)
    rec = {"v": VERSION, "day": day.isoformat() if hasattr(day, "isoformat") else str(day),
           "state": state, "at": at_iso, "ready": None, "trend_held": None,
           "scanner_go_ready": None, "later_run": None}
    if state != "ok":
        return rec
    types = payload.get("asset_types")
    by_ticker: dict = {}
    for src in (payload.get("entries"), payload.get("still_ready")):
        for row in (src if isinstance(src, list) else []):
            if isinstance(row, dict) and str(row.get("ticker") or "").strip():
                it = _item(row, types)
                by_ticker.setdefault(it["ticker"], it)
    rec["ready"] = [by_ticker[k] for k in sorted(by_ticker)]
    rec["trend_held"] = sorted(
        (_item(r, types) for r in payload["trend_held"]
         if isinstance(r, dict) and str(r.get("ticker") or "").strip()),
        key=lambda r: r["ticker"])
    go = payload.get("scanner_go_ready")
    # A missing key reads as unknown, not as "none": the engine always sets it when it set
    # trend_held, but a hand-built payload must not collapse a gap into [].
    rec["scanner_go_ready"] = (sorted({str(t).strip().upper() for t in go if str(t).strip()})
                               if isinstance(go, list) else None)
    return rec


def merge_run(prev, new) -> dict:
    """The record to store: never downgrade a same-day ok record.

    `prev` a decoded record (or None), `new` this run's record. If `prev` is the SAME day with
    state ok and `new` is not ok, `prev` is kept with `later_run = {"state", "at"}` of the
    unfinished run. Otherwise `new` (a later ok run replaces an earlier ok one)."""
    if (isinstance(prev, dict) and prev.get("state") == "ok"
            and prev.get("day") == new.get("day") and new.get("state") != "ok"):
        kept = dict(prev)
        kept["later_run"] = {"state": new.get("state"), "at": new.get("at")}
        return kept
    return new


def encode_run(rec) -> str:
    """Compact JSON, sorted keys."""
    return json.dumps(rec, sort_keys=True, separators=(",", ":"))


def decode_run(text):
    """The record, or None for anything that is not a well-formed record of this version
    (malformed JSON, a non-dict, a missing / unknown `v`, a missing day / state, a state outside
    the four). Never returns [] and never raises."""
    try:
        rec = json.loads(text)
    except Exception:
        return None
    if not isinstance(rec, dict) or rec.get("v") != VERSION:
        return None
    if not isinstance(rec.get("day"), str) or not rec.get("day"):
        return None
    state = rec.get("state")
    if state not in STATES:
        return None
    # the shape must match the state: an ok record carries three lists, any other state three
    # None (never []), so a hand-edited or half-written row can't read as a checked empty set
    lists = [rec.get(k) for k in ("ready", "trend_held", "scanner_go_ready")]
    if state == "ok":
        if not all(isinstance(v, list) for v in lists):
            return None
    elif any(v is not None for v in lists):
        return None
    return rec


def read_run(raw, day) -> dict:
    """{"status", "record"} from the strict DB read (`db.load_alert_state_strict`) for `day`.

    status: "offline" (raw None: the DB couldn't be read), "no_record" (no row), "unreadable"
    (the stored text did not decode), "other_day" (the record is for a different day), else the
    record's own state ("ok" / "unchecked" / "failed" / "db_unavailable"). `record` is the
    decoded record for "other_day" and the four states, else None."""
    if raw is None:
        return {"status": "offline", "record": None}
    if not isinstance(raw, dict):
        return {"status": "unreadable", "record": None}
    if not raw:
        return {"status": "no_record", "record": None}
    rec = decode_run(raw.get("last_fingerprint"))
    if rec is None:
        return {"status": "unreadable", "record": None}
    want = day.isoformat() if hasattr(day, "isoformat") else str(day)
    if rec.get("day") != want:
        return {"status": "other_day", "record": rec}
    return {"status": rec["state"], "record": rec}


# ═════════════════ C3a-1: the lane decision (pure, not wired) ═════════════════
# decide(...) answers "what does the Watchlist lane say today?" from the stored run record, the
# emailed allocations and the cards a caller built. Nothing calls it yet (C3a-2 built the budget
# half: `merge` + `budget_view`; C3b wires both into Home). Its output never carries a lane name into `grow_tickers`
# (G-40 / the R:R leg read that list): the lane's own names are `lane_tickers`.

STATE_NOT_YET = "not_yet"
STATE_UNREAD = "unread"
STATE_CLOSED = "closed"
STATE_HELD = "held"
STATE_OK = "ok"

WATCHLIST_SOURCE = "scan:watchlist"   # `daily_budget` allocation source of an emailed Watchlist name
SCAN_LANE = "scan"                    # the `cron_heartbeat` lane whose row is `scan_state`

# Candidate tiers (Q-C, no late-Ready tier): locked -> Grow Today's own picks and adds -> Still Ready.
# Grow's candidates are not lane cards and sort in `candidate_sort_key` at its default tier 0, so a
# locked name is -1 (before them) and a name that is only Still Ready is 1 (after them).
TIER_LOCKED = -1      # a name holding an unreleased allocation (its reserved size is never re-sized)
TIER_STILL_READY = 1  # Ready, no allocation: sized from what is left, after Grow Today's own

# Cards that say "no decision" (a check couldn't run), not "no longer a buy". A superset of the
# abstentions `compute_watchlist_entries` lists in `checks_held` (C3a-1 review added sector_unknown,
# macro_unknown_sector, DATA_UNAVAILABLE and the stale_as_of fallback).
_ABSTAIN_SUPPRESSION = frozenset({"fit_unknown", "beta_unknown", "fit_unpriced", "sector_unknown",
                                  group_cap.CHECK_GROUP_UNREAD, group_cap.CHECK_GROUP_UNMEASURED})
_ABSTAIN_HOLD = frozenset({"tone_unread", "macro_unread", "macro_unknown_sector", "trades_unread",
                           "earnings_unknown", "trend_unread", "stretch_unread", "check_failed"})
# A DATA_UNAVAILABLE card is no call at all. A "stale" hold (`entry_eligibility.data_trust_hold`) is
# an abstention only for its cached-data fallback (`stale_as_of`: no gate value); the card's
# hold_kind is the check ("stale") for both kinds, and a fundamentals-age hold (`fund_age`) carries
# its age as `gate_value`, so that one stays a firm hold.
_ABSTAIN_ACTION = "DATA_UNAVAILABLE"
_STALE_CHECK = "stale"

_KEEP = " Names already emailed with a size keep it."


def _open_text() -> str:
    t = session_label.SESSION_OPEN
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'} ET"


_B_CLOSED_DAY = "No Watchlist name is sized today: the market is closed."
_B_AFTER_CLOSE = "No Watchlist name is sized after the close."
_B_CLOCK = "No decision on Watchlist buys: the market clock couldn't be read."
_B_NOT_YET = ("Today's scan hasn't finished its Watchlist check yet: no Watchlist name is sized "
              "until it has.")
_B_OFFLINE = ("No decision on Watchlist buys: today's Watchlist check couldn't be loaded "
              "(the database is offline).")
_B_UNREADABLE = ("No decision on Watchlist buys: today's Watchlist check was stored in a form "
                 "that couldn't be read.")
_B_UNFINISHED = ("No decision on Watchlist buys: today's scan couldn't finish its Watchlist "
                 "check.")
_B_NOT_CHECKED = ("No decision on Watchlist buys: today's scan ran but did not check the "
                  "Watchlist.")
_B_SCAN_UNREAD = ("No decision on Watchlist buys: whether today's scan has run couldn't be "
                  "read.")
_B_FORCED = ("No decision on Watchlist buys: today's Watchlist check was a manual run outside "
             "the session.")


def _b_pre_open() -> str:
    return f"No Watchlist name is sized before the {_open_text()} open."


def _b_inputs(what: str) -> str:
    return f"No decision on Watchlist buys: {what} couldn't be read."


def _norm_tk(v) -> str:
    return str(v if v is not None else "").strip().upper()


def _tickset(v) -> "set | None":
    """A set of upper-case tickers from a set / list / tuple / dict (its keys), or None when `v` is
    not one of those (an unknown, never an empty set)."""
    if isinstance(v, dict):
        v = v.keys()
    elif not isinstance(v, (set, frozenset, list, tuple)):
        return None
    return {t for t in (_norm_tk(x) for x in v) if t}


def _parse_ts(v) -> "datetime | None":
    """`v` (an ISO string or a datetime) as an aware ET datetime, or None (naive / unreadable)."""
    try:
        d = v if isinstance(v, datetime) else datetime.fromisoformat(
            str(v).strip().replace("Z", "+00:00"))
        if d.tzinfo is None or d.tzinfo.utcoffset(d) is None:
            return None
        return d.astimezone(ET)
    except Exception:
        return None


def _in_session(ts, today) -> bool:
    """True when the aware ET datetime `ts` falls on `today` inside [open, close): the close is
    `session_phase.session_close` (13:00 on a half day)."""
    hours = trade_entry_checks.session_hours(today)
    if ts is None or hours is None:
        return False
    return hours[0] <= ts < session_phase.session_close(today)


def _scan_ran_today(scan_state, today):
    """Has today's scan lane finished a run inside the session? True / False / None (unreadable).

    `scan_state` is the `cron_heartbeat` row for lane `scan` (`{"last_run_at": ISO, "status": ..}`),
    `{}` when the heartbeat store was read and has no scan row, None when it couldn't be read. The
    heartbeat is written at the END of every lane invocation, after the run record, so it is the
    liveness proof (not `scanner_cache`, which is written mid-scan). A run outside the session
    (a --force run at 07:00) is not today's scan."""
    if scan_state is None:
        return None
    if not isinstance(scan_state, dict):
        return None
    if not scan_state:
        return False
    ts = _parse_ts(scan_state.get("last_run_at"))
    if ts is None:
        return None
    return _in_session(ts, today)


def _cards_by_ticker(cards) -> "tuple[dict, set]":
    """({TICKER: card dict}, {tickers with two cards}) from a dict keyed by ticker or a list of card
    dicts; anything else ({}, set()). A duplicated ticker keeps neither card (fail closed)."""
    out: dict = {}
    dup: set = set()
    if isinstance(cards, dict):
        it = cards.items()
    elif isinstance(cards, list):
        it = ((c.get("ticker"), c) for c in cards if isinstance(c, dict))
    else:
        return out, dup
    for k, c in it:
        tk = _norm_tk(k)
        if not tk or not isinstance(c, dict):
            continue
        if tk in out or tk in dup:
            dup.add(tk)           # two cards for one name: which one is right is unknown
            out.pop(tk, None)
            continue
        out[tk] = c
    return out, dup


def _grow_names(grow) -> "set | None":
    """Today's Grow Today picks and adds (the names that are Grow's, not the lane's); None when
    Grow Today's lists can't be read."""
    out: set = set()
    for key in ("new_picks", "add_positions"):
        lst = grow.get(key)
        if not isinstance(lst, list):
            return None
        for it in lst:
            if not isinstance(it, dict):
                return None
            tk = _norm_tk(it.get("ticker"))
            if tk:
                out.add(tk)
    return out


def _result(state, *, cards=None, withdrawn=None, no_decision=None, cooled=None, banner=None) -> dict:
    cards = cards or []
    return {"state": state, "cards": cards, "withdrawn": withdrawn or [],
            "no_decision": no_decision or [], "cooled": cooled or [],
            "lane_tickers": sorted(c["ticker"] for c in cards), "banner": banner}


def _num(v):
    try:
        f = float(v)
        return f if f == f and f not in (float("inf"), float("-inf")) else None
    except (TypeError, ValueError):
        return None


def _room_text(shares) -> str:
    n = _num(shares)
    if n is not None and n > 0:
        return f" Its {n:g} sh stay held in today's budget."
    return " Its room stays held in today's budget."


def _reason_of(card, action) -> str:
    """Why a card is not a buy: its `hold_reason`, else the first string in `conditions_missing`,
    else its action as words. Never the card's title (it reads "Setup Ready ...")."""
    r = card.get("hold_reason")
    if isinstance(r, str) and r.strip():
        return r.strip().rstrip(".")
    cm = card.get("conditions_missing")
    for c in (cm if isinstance(cm, list) else []):
        if isinstance(c, str) and c.strip():
            return c.strip().rstrip(".")
    return f"its entry call is now {str(action or 'unknown').lower().replace('_', ' ')}"


def _is_abstention(card) -> bool:
    action = card.get("action")
    return (action == _ABSTAIN_ACTION
            or (action == "NEAR_ENTRY" and card.get("suppression_kind") in _ABSTAIN_SUPPRESSION)
            or (action == "ENTRY_HELD" and (card.get("hold_kind") in _ABSTAIN_HOLD
                                            or (card.get("hold_kind") == _STALE_CHECK
                                                and card.get("gate_value") is None))))


def _resolve_record(record, today, scan_state):
    """(status, ready_by_ticker, go_ready, unread_banner) for the stored run.

    status: "ok" (ready_by_ticker is a dict, {} = checked, none; go_ready the record's
    `scanner_go_ready` tickers, a set), "not_yet", or "unread" (both None, the banner says why)."""
    if not isinstance(record, dict):
        return "unread", None, None, _B_UNREADABLE
    status, rec = record.get("status"), record.get("record")
    day = today.isoformat()
    if status == "ok":
        if (not isinstance(rec, dict) or rec.get("day") != day
                or not isinstance(rec.get("ready"), list)
                or not isinstance(rec.get("scanner_go_ready"), list)):
            return "unread", None, None, _B_UNREADABLE
        # a --force run outside the session overwrites the 09:45 record: it is not the scan's check
        if not _in_session(_parse_ts(rec.get("at")), today):
            return "unread", None, None, _B_FORCED
        ready: dict = {}
        for it in rec["ready"]:
            tk = _norm_tk(it.get("ticker")) if isinstance(it, dict) else ""
            if not tk:
                return "unread", None, None, _B_UNREADABLE
            ready.setdefault(tk, it)
        go: set = set()
        for g in rec["scanner_go_ready"]:
            if not isinstance(g, str):
                return "unread", None, None, _B_UNREADABLE
            if _norm_tk(g):
                go.add(_norm_tk(g))
        return "ok", ready, go, None
    if status in ("unchecked", "failed", "db_unavailable"):
        return "unread", None, None, _B_UNFINISHED
    if status == "offline":
        return "unread", None, None, _B_OFFLINE
    if status in ("no_record", "other_day"):
        ran = _scan_ran_today(scan_state, today)
        if ran is None:
            return "unread", None, None, _B_SCAN_UNREAD
        if ran:
            return "unread", None, None, _B_NOT_CHECKED     # the scan finished without a record: blind
        return "not_yet", None, None, _B_NOT_YET
    return "unread", None, None, _B_UNREADABLE


def _decide(record, today, now_et, scan_state, cards, grow, held, sold_today, allocs) -> dict:
    if isinstance(today, datetime):
        today = today.date()
    if not isinstance(today, date):
        return _result(STATE_UNREAD, banner=_B_CLOCK)
    ph = session_phase.phase(now_et)["phase"]
    if ph == session_phase.UNKNOWN or now_et.astimezone(ET).date() != today:
        return _result(STATE_UNREAD, banner=_B_CLOCK)
    # Q-F: no size outside the session, anywhere (the half-day close is session_close)
    if ph == session_phase.CLOSED_DAY:
        return _result(STATE_CLOSED, banner=_B_CLOSED_DAY)
    if ph == session_phase.PRE_OPEN:
        return _result(STATE_CLOSED, banner=_b_pre_open())
    if ph == session_phase.AFTER_CLOSE:
        return _result(STATE_CLOSED, banner=_B_AFTER_CLOSE)

    if not isinstance(grow, dict):
        return _result(STATE_UNREAD, banner=_b_inputs("Grow Today's call"))
    hold = grow.get("entry_hold")
    if isinstance(hold, dict):
        why = str(hold.get("reason") or "an entry check holds the day").strip().rstrip(".")
        return _result(STATE_HELD, banner=f"Holding new buys today ({why}): no Watchlist name "
                                          "is sized.")
    if grow.get("tone") == "bear":
        return _result(STATE_HELD, banner="Holding new buys today (the market is in risk-off "
                                          "mode): no Watchlist name is sized.")

    # inputs that decide whether a name is the lane's at all: unread = no card, not even an emailed one
    grow_names, held_set, sold_set = _grow_names(grow), _tickset(held), _tickset(sold_today)
    if grow_names is None:
        return _result(STATE_UNREAD, banner=_b_inputs("Grow Today's picks"))
    if held_set is None:
        return _result(STATE_UNREAD, banner=_b_inputs("your holdings"))
    if sold_set is None:
        return _result(STATE_UNREAD, banner=_b_inputs("today's sales"))
    if not isinstance(allocs, dict) or any(not isinstance(a, dict) for a in allocs.values()):
        return _result(STATE_UNREAD, banner=_b_inputs("today's emailed sizes"))

    status, ready, go_ready, banner = _resolve_record(record, today, scan_state)
    state = {"ok": STATE_OK, "not_yet": STATE_NOT_YET}.get(status, STATE_UNREAD)

    released = {_norm_tk(k) for k, a in allocs.items() if a.get("released_at")}
    # membership: only an unreleased Watchlist row ADDS a name; the lock (an emailed size is never
    # re-sized) is any unreleased row, whatever its source
    locked = {_norm_tk(k): a for k, a in allocs.items()
              if _norm_tk(k) and not a.get("released_at")}
    emailed = {tk: a for tk, a in locked.items()
               if str(a.get("source") or "").strip() == WATCHLIST_SOURCE}
    # the cron's Go names that Home's picks lack reach the lane too (Fix D)
    names = set(emailed) | set(ready or ()) | set(go_ready or ())
    names -= released | held_set | sold_set | grow_names
    by_tk, dup_cards = _cards_by_ticker(cards)

    sized, withdrawn, no_decision, cooled = [], [], [], []
    for tk in sorted(names):
        alloc = locked.get(tk)
        sh = alloc.get("shares") if alloc else None
        dol = alloc.get("dollars") if alloc else None
        card = by_tk.get(tk)
        action = card.get("action") if isinstance(card, dict) else None
        if tk in dup_cards:
            why = "two different Watchlist cards were built for it today"
        elif not isinstance(card, dict) or not isinstance(action, str) or not action:
            why = "no Watchlist card could be built for it today"
        elif _is_abstention(card):
            why = _reason_of(card, action)
        elif action == "ENTER_NOW":
            item = ready.get(tk) if isinstance(ready, dict) else None
            rec_etf = isinstance(item, dict) and item.get("asset_type") == ASSET_TYPE_ETF
            etf = (card.get("sector_exempt") is True or card.get("asset_type") == ASSET_TYPE_ETF
                   or rec_etf)
            out = dict(card)          # group_room / sector / sector_exempt pass through unchanged
            out.update({"ticker": tk, "tier": TIER_LOCKED if alloc else TIER_STILL_READY,
                        "tier_name": "locked" if alloc else "still_ready",
                        "emailed": bool(alloc), "reserved_shares": sh, "reserved_dollars": dol,
                        "is_etf": bool(etf)})
            sized.append(out)
            continue
        else:
            why = None
            if alloc:
                reason = _reason_of(card, action)
                withdrawn.append({
                    "ticker": tk, "action": action, "reason": reason,
                    "reserved_shares": sh, "reserved_dollars": dol,
                    "line": f"{tk}: no longer a buy today ({reason}).{_room_text(sh)}"})
            else:
                reason = _reason_of(card, action)
                cooled.append({"ticker": tk, "action": action, "reason": reason,
                               "line": f"{tk}: not a buy today ({reason})."})
            continue
        no_decision.append({
            "ticker": tk, "reason": why, "emailed": bool(alloc),
            "reserved_shares": sh, "reserved_dollars": dol,
            "line": f"{tk}: no decision today ({why}).{_room_text(sh) if alloc else ''}"})

    # `candidate_sort_key` leads with the tier (C3a-2), so this order is the budget's own order.
    sized.sort(key=lambda c: daily_budget.candidate_sort_key(
        {"ticker": c["ticker"], "composite": c.get("score"), "momentum": None,
         "is_etf": c["is_etf"], "tier": c["tier"]}))
    if banner is not None and any(c["emailed"] for c in sized):
        banner += _KEEP
    return _result(state, cards=sized, withdrawn=withdrawn, no_decision=no_decision,
                   cooled=cooled, banner=banner)


def _sized_card(card, size_fn) -> dict:
    """A copy of one lane card with its F-255 `sizing` attached (`size_fn(price, stop, entry_lo,
    entry_hi)`, the same sizer Grow Today's picks use). A card that already carries a `sizing`
    key keeps it. A sizer that raises leaves `sizing` None and `sizing_failed` True: the card
    stays a buy call with no size, never a crash."""
    out = dict(card)
    if size_fn is None or "sizing" in out:
        return out
    try:
        out["sizing"] = size_fn(_num(out.get("price")) or 0.0, _num(out.get("stop")) or 0.0,
                                out.get("entry_lo"), out.get("entry_hi"))
    except Exception:
        out["sizing"] = None
        out["sizing_failed"] = True
    return out


def merge(grow, lane_result, size_fn=None):
    """`grow` with `lane_result` (a `decide` result) merged in as `grow["watchlist_lane"]`, each
    card carrying its F-255 sizing (`size_fn`, see `_sized_card`). Pure: returns a NEW dict and
    never mutates `grow`, `lane_result` or a card.

    `lane_result` None = the lane is not wired: `grow` is returned as is, with no key (the output
    is byte-identical to a build without it). A `lane_result` that is not a well-formed `decide`
    result merges an "unread" lane (no card, a banner), never a half-read one. A `grow` that is not
    a dict is returned unchanged. `grow_tickers` / `new_picks` / `add_positions` and every other
    Grow Today key stay untouched: a lane name never joins a Grow Today list (G-40 reads them)."""
    if not isinstance(grow, dict) or lane_result is None:
        return grow
    try:
        cards = lane_result.get("cards") if isinstance(lane_result, dict) else None
        if (not isinstance(lane_result, dict) or not isinstance(cards, list)
                or any(not isinstance(c, dict) for c in cards)):
            lane = _result(STATE_UNREAD, banner=_b_inputs("today's Watchlist"))
        else:
            lane = dict(lane_result)
            lane["cards"] = [_sized_card(c, size_fn) for c in cards]
    except Exception:
        lane = _result(STATE_UNREAD, banner=_b_inputs("today's Watchlist"))
    out = dict(grow)
    out["watchlist_lane"] = lane
    return out


def decide(record, today, now_et, scan_state, cards, grow, held, sold_today, allocs) -> dict:
    """The Watchlist lane's decision for `today` at `now_et`. Pure; never raises.

    Returns {"state", "cards", "withdrawn", "no_decision", "cooled", "lane_tickers", "banner"}.

    Inputs: `record` the `read_run` result ({"status", "record"}); `scan_state` the `scan` lane's
    `cron_heartbeat` row ({} none yet, None unreadable); `cards` the Watchlist cards (`build_card`)
    for the record's `ready` names, its `scanner_go_ready` names (cron Go names Home's picks lack:
    they are lane members too) AND every name with an unreleased `scan:watchlist` allocation (a
    dict keyed by ticker or a list; two cards for one ticker read no decision); `grow` Home's
    Grow Today dict; `held` / `sold_today` ticker sets (None = unread); `allocs` today's budget
    allocations (`db.load_budget_allocations_or_none`; None = unread).

    state: "closed" (no trading session open: no size anywhere), "held" (Grow Today holds new buys
    today: no size), "not_yet" (today's scan hasn't finished), "unread" (a read failed: no
    decision, said in `banner`), "ok". Only an ENTER_NOW card is sized; each carries `tier`
    (-1 locked, 1 Still Ready; Grow Today's candidates sit at 0 between them), `tier_name`,
    `emailed` (it holds an unreleased allocation of ANY source: a lock; only an unreleased
    `scan:watchlist` row ADDS a name), `reserved_shares` /
    `reserved_dollars` (that size, never re-sized), `is_etf`, and the card's own
    `group_room` / `sector` / `sector_exempt`. Cards sort by tier then `candidate_sort_key`.
    `withdrawn`: emailed names no longer ENTER_NOW, with the reason and the held room.
    `no_decision`: lane names with no usable card or a check that couldn't run. `cooled`:
    unlocked names no longer ENTER_NOW (each with `reason` and `line`). Emailed names render even when the record is unread
    (not_yet / unread); a blocking input that can't be read (clock, Grow Today, holdings, sales,
    allocations) returns unread with no card."""
    try:
        return _decide(record, today, now_et, scan_state, cards, grow, held, sold_today, allocs)
    except Exception:
        return _result(STATE_UNREAD, banner=_b_inputs("today's Watchlist"))

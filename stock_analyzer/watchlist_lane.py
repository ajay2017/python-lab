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
  * D1 C5 (Q2 b): `held_ready` is a fourth list, additive and OPTIONAL: the held Ready names the morning
    email lists (the engine's held cards plus the names whose bundle / card couldn't be built), written
    only by a payload that carries the engine's key. ok: a list ([] = checked, none held) or ABSENT (an
    older record: "none listed", never unread); any other state: None. A malformed value is unreadable.
    An item built from an UNBUILT name (its data / card couldn't be built at the scan) carries
    `"unbuilt": True` (bool only; any other value is unreadable): `decide` states it "no decision", never
    sized, whatever its live card says (D1 C5 fix B2; owner rule LateWatchlistAddNoSize, "keep rule").
`decode_run` and `read_run` never return [] and never raise: anything unreadable (including a
record whose lists don't match its state) is None / "unreadable", so a malformed row can never
read as a checked, empty Ready set.
"""
from __future__ import annotations

import json
from datetime import date, datetime

from stock_analyzer import daily_budget, group_cap, session_label, session_phase, trade_entry_checks
from stock_analyzer import tone_freshness
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.market_time import ET

VERSION = 1
STATES = ("ok", "unchecked", "failed", "db_unavailable")
_HELD_KEYS = ("held_ready", "unbuilt")     # D1 C5: the engine's held-name payload keys (both or neither)


def run_state(payload, crashed) -> str:
    """The state the scan's Watchlist run ended in.

    failed (crashed, or no payload) > db_unavailable (the watchlist / holdings read failed) >
    unchecked (a suppressing read failed: `entries_unchecked` non-empty, or `entries` /
    `still_ready` / `trend_held` could not be built, None, or `scanner_go_ready` is not a list, or a
    payload that CARRIES the D1 C5 keys has a `held_ready` / `unbuilt` that is not a list: the engine's
    None is "couldn't be known"; an ABSENT key is a hand-built / older payload and changes nothing) > ok."""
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
            or not isinstance(payload.get("scanner_go_ready"), list)
            or any(k in payload and not isinstance(payload[k], list) for k in _HELD_KEYS)):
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
        rec["held_ready"] = None          # D1 C5: "couldn't check", like the three lists above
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
    # D1 C5: the held Ready names (the engine's held cards, then the names that couldn't be built), the
    # cron's list BEFORE its release / Grow filters (Home applies its own). Written only for a payload
    # that carries the key; an older / hand-built payload writes none (an absent key reads "none listed").
    if "held_ready" in payload:
        held: dict = {}
        for row in payload["held_ready"]:
            if isinstance(row, dict) and str(row.get("ticker") or "").strip():
                it = _item(row, types)
                held.setdefault(it["ticker"], it)
        ub = payload.get("unbuilt")
        for tk in (ub if isinstance(ub, list) else []):
            it = _item({"ticker": tk, "score": None}, types)
            if it["ticker"]:
                # D1 C5 fix B2: an unbuilt-sourced item is marked (a ticker that is also a held card keeps
                # the card's item, unmarked: first kept), so `decide` never sizes a name the scan never
                # loaded (LateWatchlistAddNoSize, "keep rule")
                it["unbuilt"] = True
                held.setdefault(it["ticker"], it)
        rec["held_ready"] = [held[k] for k in sorted(held)]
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


def _held_items_ok(items) -> bool:
    """True when every `held_ready` item that carries the D1 C5 `unbuilt` marker has a bool one (anything
    else on that key is a malformed record: fail closed, like the rest of the record)."""
    return all(not (isinstance(it, dict) and "unbuilt" in it and not isinstance(it["unbuilt"], bool))
               for it in items)


def encode_run(rec) -> str:
    """Compact JSON, sorted keys."""
    return json.dumps(rec, sort_keys=True, separators=(",", ":"))


def decode_run(text):
    """The record, or None for anything that is not a well-formed record of this version
    (malformed JSON, a non-dict, a missing / unknown `v`, a missing day / state, a state outside
    the four, a `held_ready` that is not a list under ok or not None under another state; an ABSENT
    `held_ready` is valid). Never returns [] and never raises."""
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
        # D1 C5: `held_ready` may be absent (an older record: none listed) but never malformed
        if "held_ready" in rec and (not isinstance(rec["held_ready"], list)
                                    or not _held_items_ok(rec["held_ready"])):
            return None
    elif any(v is not None for v in lists) or rec.get("held_ready") is not None:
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
RUN_ROW = 13                          # the `alert_state` row of the scan's Watchlist run record (`cron_runner._WATCHLIST_RUN_ROW`)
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
                           "earnings_unknown", "trend_unread", "stretch_unread", "check_failed",
                           "fund_bar_unread",   # EtfBuyBarSplit: a fund check that couldn't run
                           "deterioration_unread"})   # D1 C2: the own chart couldn't be read
# A DATA_UNAVAILABLE card is no call at all. A "stale" hold (`entry_eligibility.data_trust_hold`) is
# an abstention only for its cached-data fallback (`stale_as_of`: no gate value); the card's
# hold_kind is the check ("stale") for both kinds, and a fundamentals-age hold (`fund_age`) carries
# its age as `gate_value`, so that one stays a firm hold.
_ABSTAIN_ACTION = "DATA_UNAVAILABLE"
_STALE_CHECK = "stale"

_KEEP = " Names already emailed with a size keep it."

# ── C3b-2: how Grow Today's own lists bear on a lane name (owner OQ1, 2026-12-25) ──────────────────
# One ticker, one call: a name Grow Today holds for a RISK reason is never also a Watchlist buy.
# Every list-valued key of the Grow Today dict is classified here, and the class test
# (tests/test_watchlist_lane_c3b2.py) walks the golden fixture and fails on an unclassified one.
#
# VETO: Grow's per-name holds and abstentions. A name in any of these is not sized or offered by the
# lane; an emailed one is withdrawn ("Grow Today holds it above"), an unemailed one is dropped (Grow's
# own row already states it). Spelled out, not imported from `redeploy_buy_check` (a pure module with
# no dependency on it); the test pins `_GROW_PICK_HOLD_BUCKETS` as a subset.
_GROUP_VETO_KEYS = ("group_held_picks", "group_held_adds", "group_held_other")
VETO_KEYS = (
    "macro_blocked_picks", "sector_blocked_picks", "sector_unknown_picks", "beta_blocked_picks",
    "beta_unknown_picks", "fit_unpriced_picks", "earnings_unknown_picks", "earnings_waiting",
    "news_skipped", "flat_day_held",
    "price_held_picks",   # XcheckGrowTodaySize C1: Grow price-held this name (its two sources disagree)
    # D1 C3: Grow held this name for its own chart (G-42g: reads EXIT) / couldn't read it (abstention)
    "deterioration_held_picks", "deterioration_unread_picks",
    *_GROUP_VETO_KEYS,
    "composite_skipped", "etf_screened_out", "trend_held_picks",
)
# PACING: a scanner-only "not today" (the pick cap), never a risk call: no veto. A lane-sized name in
# it reads "📋 A buy in the Watchlist lane below" on Grow's row (`pacing_override`).
PACING_KEYS = ("overflow_picks",)
# LANE_DECIDES: Grow couldn't load this name's composite; the lane decides on its own card.
LANE_DECIDES_KEYS = ("composite_unavailable",)
# OWN: Grow Today's own buys; a lane name is never one of them (`_grow_names`).
OWN_KEYS = ("new_picks", "add_positions")
# IGNORED: lists that can't make a lane name wrong (held-name add lists, scanner leads with no
# verdict, the trend hold's would-be-call copies, group / sector / series lists that name no
# candidate ticker). The lane drops held names itself.
IGNORED_KEYS = (
    "unevaluated_leads", "trend_held_other", "trend_held_adds", "trend_held_pick_cards",
    "trend_held_add_cards", "group_held_pick_cards", "group_held_add_cards",
    "adds_paused", "beta_blocked_adds", "card_blocked_adds", "cluster_blocked_adds",
    "concentration_blocked_adds", "cooldown_adds", "deterioration_blocked_adds",
    "entry_held_adds", "pair_blocked_adds", "risk_blocked_adds", "room_blocked_adds",
    "sector_blocked_adds", "leading_sectors", "macro_coverage_expired", "corr_unchecked",
    "room_links",
    # EtfBuyBarSplit C4 (G-41): a measure-only SHADOW count Grow never renders. Vetoing on it would
    # drop a Watchlist fund with no Grow row saying why; the page's own up-day parity is register
    # row WatchlistEtfNoCall.
    "etf_up_day_shadow",
)
# Key presence. The builder (`daily_briefing._grow_today`, every return path) and
# `trend_hold.apply_to_grow` always set every VETO / PACING key above EXCEPT the three group keys,
# which exist only when the group pass ran (`group_read` not None: `group_cap.apply_to_grow` sets
# `group_cap` plus `group_held_picks` / `group_held_adds`, `group_cap_surfaces.hold_overflow` sets
# `group_held_other`). A group key may therefore be absent (the group check isn't wired: no group
# hold was decided), but if the `group_cap` marker is present all three must be, and any present
# group key must be a list.
_GROUP_MARKER = "group_cap"
_ALWAYS_KEYS = tuple(k for k in VETO_KEYS + PACING_KEYS if k not in _GROUP_VETO_KEYS)

VETOED_ACTION = "GROW_HELD"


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


def grow_vetoes(grow) -> "set | None":
    """The upper-case tickers Grow Today holds for a risk reason (any `VETO_KEYS` list), or None when
    they can't be read: `grow` not a dict, an always-present VETO / PACING key missing or not a
    list (`_ALWAYS_KEYS`), a group key present but not a list, the `group_cap` marker present with
    a group key missing, or an item in a veto list that is not a dict with a ticker (which name it
    holds is unknown). Never [] / set() for a failed read. `composite_unavailable` and the
    PACING / IGNORED lists never veto."""
    if not isinstance(grow, dict):
        return None
    for key in _ALWAYS_KEYS:
        if not isinstance(grow.get(key), list):
            return None
    for key in _GROUP_VETO_KEYS:
        if key in grow:
            if not isinstance(grow.get(key), list):
                return None
        elif _GROUP_MARKER in grow:
            return None
    out: set = set()
    for key in VETO_KEYS:
        lst = grow.get(key)
        if not isinstance(lst, list):
            continue                      # an absent group key (the group pass didn't run)
        for it in lst:
            tk = _norm_tk(it.get("ticker")) if isinstance(it, dict) else ""
            if not tk:
                return None
            out.add(tk)
    return out


def email_gate(grow) -> dict:
    """Grow Today's day holds and per-name holds as one decision, shared by `_decide` (Home's lane) and
    the morning email (C5a), so the email never sizes a name Home then withdraws.

    {"state": "ok" | "held" | "unread", "vetoes": frozenset | None, "why": str | None}:
      not a dict                         -> unread ("Grow Today's call")
      `entry_hold` a dict                -> held (its reason)
      tone "bear"                        -> held (`tone_freshness.BEAR_RULE`)
      `grow_vetoes` None                 -> unread ("Grow Today's holds")
      else                               -> ok, `vetoes` = `grow_vetoes(grow)`
    The day holds are read BEFORE the vetoes, so a held day never turns unread because a list is
    missing. Never raises; an internal error is unread."""
    try:
        if not isinstance(grow, dict):
            return {"state": "unread", "vetoes": None, "why": "Grow Today's call"}
        hold = grow.get("entry_hold")
        if isinstance(hold, dict):
            why = str(hold.get("reason") or "an entry check holds the day").strip().rstrip(".")
            return {"state": "held", "vetoes": None, "why": why}
        if grow.get("tone") == "bear":
            return {"state": "held", "vetoes": None, "why": tone_freshness.BEAR_RULE}
        vetoes = grow_vetoes(grow)
        if vetoes is None:
            return {"state": "unread", "vetoes": None, "why": "Grow Today's holds"}
        return {"state": "ok", "vetoes": frozenset(vetoes), "why": None}
    except Exception:
        return {"state": "unread", "vetoes": None, "why": "Grow Today's holds"}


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


# D1 C5: public names for the two classifiers the morning email's held list reads
# (`watchlist_card_call` / `email_held_list`), so the email and Home use ONE reason and ONE
# "no decision" call. Aliases only: no behaviour change.
reason_of = _reason_of
is_abstention = _is_abstention


_HB_DONE, _HB_NOT_YET, _HB_UNREAD = "done", "not_yet", "unread"


def _record_vs_heartbeat(rec, scan_state, today) -> str:
    """Has the scan finished the run that wrote this "ok" record? Three states, like
    `_scan_ran_today`: "done" (today's heartbeat is at or after the record's `at`), "not_yet" (the
    heartbeat was read but is earlier, from another ET day, or has no scan row: the run is still
    going), "unread" (the heartbeat can't be read: `scan_state` None or not a dict, a `last_run_at`
    missing / naive / unparseable, or an unparseable record `at`). An unreadable heartbeat can't
    prove the record is finished, so it never reads "done"; it reads unread, as the no-record path does.

    NB (cron coupling): this passes in production only because the cron stamps the record's `at`
    (`cron_runner`, `now_et.isoformat()`) and the heartbeat's `ran_at` from the SAME job-start
    `now_et`, so `beat >= at` holds by equality. If either moves to a mid-run clock the lane reads
    not_yet all day."""
    if not isinstance(scan_state, dict):
        return _HB_UNREAD
    if not scan_state:
        return _HB_NOT_YET
    beat = _parse_ts(scan_state.get("last_run_at"))
    at = _parse_ts(rec.get("at"))
    if beat is None or at is None:
        return _HB_UNREAD
    return _HB_DONE if (beat.date() == today and beat >= at) else _HB_NOT_YET


def _resolve_record(record, today, scan_state):
    """(status, ready_by_ticker, go_ready, unread_banner, held) for the stored run.

    status: "ok" (ready_by_ticker is a dict, {} = checked, none; go_ready the record's
    `scanner_go_ready` tickers, a set; `held` the record's D1 C5 `held_ready` as {TICKER: item}, {} when
    the record has none), "not_yet" (also an ok record the scan heartbeat hasn't caught up with:
    `_record_vs_heartbeat`), or "unread" (the three values None, the banner says why; an ok record
    whose heartbeat can't be read is unread, like the no-record path). `held` is None unless ok."""
    if not isinstance(record, dict):
        return "unread", None, None, _B_UNREADABLE, None
    status, rec = record.get("status"), record.get("record")
    day = today.isoformat()
    if status == "ok":
        if (not isinstance(rec, dict) or rec.get("day") != day
                or not isinstance(rec.get("ready"), list)
                or not isinstance(rec.get("scanner_go_ready"), list)):
            return "unread", None, None, _B_UNREADABLE, None
        # a --force run outside the session overwrites the 09:45 record: it is not the scan's check
        if not _in_session(_parse_ts(rec.get("at")), today):
            return "unread", None, None, _B_FORCED, None
        ready: dict = {}
        for it in rec["ready"]:
            tk = _norm_tk(it.get("ticker")) if isinstance(it, dict) else ""
            if not tk:
                return "unread", None, None, _B_UNREADABLE, None
            ready.setdefault(tk, it)
        go: set = set()
        for g in rec["scanner_go_ready"]:
            if not isinstance(g, str):
                return "unread", None, None, _B_UNREADABLE, None
            if _norm_tk(g):
                go.add(_norm_tk(g))
        # D1 C5: the held Ready names. Absent = an older record (none listed, never unread); present it
        # must be a list of items with a ticker (the `ready` rule above)
        held: dict = {}
        if "held_ready" in rec:
            if not isinstance(rec["held_ready"], list):
                return "unread", None, None, _B_UNREADABLE, None
            for it in rec["held_ready"]:
                tk = _norm_tk(it.get("ticker")) if isinstance(it, dict) else ""
                if not tk:
                    return "unread", None, None, _B_UNREADABLE, None
                if "unbuilt" in it and not isinstance(it["unbuilt"], bool):
                    return "unread", None, None, _B_UNREADABLE, None       # D1 C5 fix B2: bool marker only
                held.setdefault(tk, it)
        # the 09:45 race (C3b adversarial): the record is written MID-scan, the heartbeat at the END
        # of the lane, so a record only counts once today's heartbeat has caught up with it. An
        # unreadable heartbeat reads unread (never ok): sizing doesn't change, since only emailed
        # cards with a live allocation are offered in any non-ok state (`budget_view.lane_offered`).
        beat = _record_vs_heartbeat(rec, scan_state, today)
        if beat == _HB_NOT_YET:
            return "not_yet", None, None, _B_NOT_YET, None
        if beat == _HB_UNREAD:
            return "unread", None, None, _B_SCAN_UNREAD, None
        return "ok", ready, go, None, held
    if status in ("unchecked", "failed", "db_unavailable"):
        return "unread", None, None, _B_UNFINISHED, None
    if status == "offline":
        return "unread", None, None, _B_OFFLINE, None
    if status in ("no_record", "other_day"):
        ran = _scan_ran_today(scan_state, today)
        if ran is None:
            return "unread", None, None, _B_SCAN_UNREAD, None
        if ran:
            return "unread", None, None, _B_NOT_CHECKED, None     # the scan finished without a record: blind
        return "not_yet", None, None, _B_NOT_YET, None
    return "unread", None, None, _B_UNREADABLE, None


def _unbuilt_only(tk, held_rec, ready, go_ready) -> bool:
    """True for a name the lane reaches ONLY through the record's `held_ready`, whose item is marked
    `unbuilt` (its bundle or card couldn't be built at the scan): never in the record's `ready` or
    `scanner_go_ready`. An emailed unbuilt name is unbuilt-only too (its room stays held)."""
    item = held_rec.get(tk) if isinstance(held_rec, dict) else None
    return bool(isinstance(item, dict) and item.get("unbuilt") is True
                and not (isinstance(ready, dict) and tk in ready)
                and not (isinstance(go_ready, (set, frozenset, list, tuple)) and tk in go_ready))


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

    # C5a: the day holds and the per-name vetoes live in `email_gate`, so the morning email applies
    # exactly what this lane does (one decision, two surfaces).
    gate = email_gate(grow)
    if gate["state"] == "unread":
        return _result(STATE_UNREAD, banner=_b_inputs(gate["why"]))
    if gate["state"] == "held":
        return _result(STATE_HELD, banner=f"Holding new buys ({gate['why']}): no Watchlist name "
                                          "is sized.")
    vetoes = gate["vetoes"]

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

    status, ready, go_ready, banner, held_rec = _resolve_record(record, today, scan_state)
    state = {"ok": STATE_OK, "not_yet": STATE_NOT_YET}.get(status, STATE_UNREAD)

    released = {_norm_tk(k) for k, a in allocs.items() if a.get("released_at")}
    # membership: only an unreleased Watchlist row ADDS a name; the lock (an emailed size is never
    # re-sized) is any unreleased row, whatever its source
    locked = {_norm_tk(k): a for k, a in allocs.items()
              if _norm_tk(k) and not a.get("released_at")}
    emailed = {tk: a for tk, a in locked.items()
               if str(a.get("source") or "").strip() == WATCHLIST_SOURCE}
    # the cron's Go names that Home's picks lack reach the lane too (Fix D)
    # D1 C5: the held Ready names the morning email lists join the lane's names, so Home states each one
    # (cooled / no decision / a live Enter Now sized as Still Ready: owner Q-A, 2026-12-29)
    names = set(emailed) | set(ready or ()) | set(go_ready or ()) | set(held_rec or ())
    names -= released | held_set | sold_set | grow_names
    by_tk, dup_cards = _cards_by_ticker(cards)

    sized, withdrawn, no_decision, cooled = [], [], [], []
    for tk in sorted(names):
        alloc = locked.get(tk)
        sh = alloc.get("shares") if alloc else None
        dol = alloc.get("dollars") if alloc else None
        if tk in vetoes:
            # never sized or offered. A name locked by a `scan:watchlist` allocation (`emailed`) is
            # withdrawn (its room stays held). Anything else is dropped: an unemailed name, and one
            # locked by another source (a scan:morning row reaching the lane through `ready`), because
            # Grow Today's own row already states the hold (never also in cooled / no_decision).
            if tk in emailed:
                n = _num(sh)
                room = f"Its {n:g} sh stay held." if n is not None and n > 0 else "Its room stays held."
                withdrawn.append({
                    "ticker": tk, "action": VETOED_ACTION,
                    "reason": "🏠 Grow Today holds it above",
                    "reserved_shares": sh, "reserved_dollars": dol,
                    "line": f"{tk}: no longer a buy today (🏠 Grow Today holds it above). {room}"})
            continue
        card = by_tk.get(tk)
        action = card.get("action") if isinstance(card, dict) else None
        if _unbuilt_only(tk, held_rec, ready, go_ready):
            # D1 C5 fix B2 (owner rule LateWatchlistAddNoSize, "keep rule"): a name the scan never loaded
            # gets no size, whatever its live card says; Q-A (a) covers only names the scan HELD. No "next
            # scan decides it" claim: in EST there is no 10:45 re-scan, in EDT the rerun replaces the record.
            why = "its data couldn't be loaded at the scan"
        elif tk in dup_cards:
            why = "two different Watchlist cards were built for it today"
        elif not isinstance(card, dict) or not isinstance(action, str) or not action:
            why = "no Watchlist card could be built for it today"
        elif _is_abstention(card):
            why = _reason_of(card, action)
        elif action == "ENTER_NOW":
            item = ready.get(tk) if isinstance(ready, dict) else None
            if item is None and isinstance(held_rec, dict):
                item = held_rec.get(tk)      # a held name whose hold lifted: its record asset type ranks it
            etf = card_is_etf(card, item.get("asset_type") if isinstance(item, dict) else None)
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
    sized.sort(key=lambda c: lane_sort_key(c["ticker"], c.get("score"), c["is_etf"], c["tier"]))
    if banner is not None and any(c["emailed"] for c in sized):
        banner += _KEEP
    return _result(state, cards=sized, withdrawn=withdrawn, no_decision=no_decision,
                   cooled=cooled, banner=banner)


def card_is_etf(card, record_asset_type) -> bool:
    """True when a lane card ranks as an ETF (last within its tier): the card's own
    `sector_exempt` is True, or its `asset_type` is ETF, or the run record's asset type for the
    name (`record_asset_type`) is ETF. The one rule `decide` and the morning email's order share
    (BWS Part 2 C5b), so the email lists Watchlist names in 🏠 Home's order."""
    c = card if isinstance(card, dict) else {}
    return bool(c.get("sector_exempt") is True or c.get("asset_type") == ASSET_TYPE_ETF
                or record_asset_type == ASSET_TYPE_ETF)


def lane_sort_key(ticker, score, is_etf, tier) -> tuple:
    """The budget's own sort key for a lane card (composite = the card's score, momentum None):
    tier, ETF last, higher score first, a missing score last, then ticker. The one call `decide`
    and the morning email's order (`morning_email.watchlist_order`) share (BWS Part 2 C5b)."""
    return daily_budget.candidate_sort_key(
        {"ticker": ticker, "composite": score, "momentum": None, "is_etf": is_etf, "tier": tier})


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
    allocations) returns unread with no card. C3b-2: a name in one of Grow Today's risk-hold lists
    (`VETO_KEYS`, read by `grow_vetoes` after the day holds) is never sized or offered: emailed ->
    `withdrawn` ("Grow Today holds it above"), unemailed -> dropped (not cooled / no_decision); Grow
    lists that can't be read -> unread. An "ok" record counts only once today's scan heartbeat has
    caught up with it (earlier -> not_yet, unreadable -> unread)."""
    try:
        return _decide(record, today, now_et, scan_state, cards, grow, held, sold_today, allocs)
    except Exception:
        return _result(STATE_UNREAD, banner=_b_inputs("today's Watchlist"))


# ═════════════════ C3b-2: pure helpers for the Home wiring (not wired) ═════════════════
PACING_OVERRIDE_TEXT = "📋 A buy in the Watchlist lane below"


def emailed_open(allocs, held, sold) -> "list | None":
    """The sorted upper-case tickers holding an UNRELEASED `scan:watchlist` allocation that are not
    held and not sold today (the names whose emailed room the lane still keeps). None = unread:
    `allocs` not a dict (or a row that is not a dict), or `held` / `sold` None or not a ticker
    collection (never [] for a failed read)."""
    held_set, sold_set = _tickset(held), _tickset(sold)
    if (not isinstance(allocs, dict) or held_set is None or sold_set is None
            or any(not isinstance(a, dict) for a in allocs.values())):
        return None
    out = set()
    for k, a in allocs.items():
        tk = _norm_tk(k)
        if (tk and not a.get("released_at")
                and str(a.get("source") or "").strip() == WATCHLIST_SOURCE):
            out.add(tk)
    return sorted(out - held_set - sold_set)


def lane_held_set(holding_tickers, bought_today) -> "set | None":
    """Every ticker the lane must treat as held: the holdings (a list / tuple / set / frozenset of
    strings) plus today's buys (`daily_budget.buys_on_et_day`: a dict, its keys), upper-cased. None =
    unread: either input None, or any other type (a pandas Index included) or a non-string ticker."""
    if (not isinstance(holding_tickers, (list, tuple, set, frozenset))
            or not isinstance(bought_today, dict)):
        return None
    names = list(holding_tickers) + list(bought_today.keys())
    if any(not isinstance(t, str) for t in names):
        return None
    return {t for t in (_norm_tk(x) for x in names) if t}


def scan_row(heartbeats) -> "dict | None":
    """The `scan` lane's row from `db.load_cron_heartbeats` (a list of row dicts keyed by `lane`;
    None = the store couldn't be read), in the shape `decide`'s `scan_state` takes: the row dict,
    `{}` when the store was read and has no scan row, None when the store is unread, malformed, or
    carries two scan rows (which one is current is unknown)."""
    if not isinstance(heartbeats, list):
        return None
    rows = [r for r in heartbeats if isinstance(r, dict) and r.get("lane") == SCAN_LANE]
    if len(rows) > 1:
        return None
    return rows[0] if rows else {}


def merge_brief(brief, lane_result, size_fn=None):
    """`brief` with its `grow_today` replaced by `merge(grow_today, lane_result, size_fn)`. Pure: a
    NEW dict, the input brief (the memoized one) and its grow_today are never mutated. A brief that
    is None / offline / not a dict, one with no dict `grow_today`, or a `lane_result` of None is
    returned unchanged (the same object)."""
    if not isinstance(brief, dict) or not isinstance(brief.get("grow_today"), dict):
        return brief
    grow = brief["grow_today"]
    merged = merge(grow, lane_result, size_fn)
    if merged is grow:
        return brief
    out = dict(brief)
    out["grow_today"] = merged
    return out


def pacing_override(ticker, lane) -> "str | None":
    """The text Grow Today's pacing ("not today", overflow) row shows instead of its own when the
    name is sized in the Watchlist lane: `PACING_OVERRIDE_TEXT`, when `lane` holds a card for
    `ticker` carrying a real size (finite shares > 0). The lane's STATE does not matter: in not_yet
    / unread the emailed names are still carded and sized (budget_reserved), so an emailed name that
    is also in `overflow_picks` must not read "not today" beside a lane "buy N sh". `lane` is the
    BUDGETED lane (`budget_view.postpass` output), never the raw `merge` output, whose cards carry
    unbudgeted F-255 shares. Anything else (no lane, no card, an unsized or exhausted card, an
    unreadable shape) is None: the pacing row keeps its own text.

    The other Grow row C3b-5 relabels when the lane sizes the name is `composite_unavailable`
    (`LANE_DECIDES_KEYS`): the lane decides on its own card there, so Grow's "couldn't load" row
    must not contradict it."""
    tk = _norm_tk(ticker)
    if not tk or not isinstance(lane, dict):
        return None
    cards = lane.get("cards")
    for c in (cards if isinstance(cards, list) else []):
        if not isinstance(c, dict) or _norm_tk(c.get("ticker")) != tk:
            continue
        sz = c.get("sizing")
        sh = _num(sz.get("shares")) if isinstance(sz, dict) else None
        return PACING_OVERRIDE_TEXT if sh is not None and sh > 0 else None
    return None


def strip_unlocked_rooms(cards, allocs) -> dict:
    """A NEW {TICKER: card copy} from `cards` (a dict keyed by ticker, or a list of card dicts;
    anything else is {}), with each card that holds NO unreleased allocation (any source) in
    `allocs` stripped of its "group_room" key. Never mutates a card; never raises (-> {}).

    Why: the trade path re-decides the pre-trade cards after the coordination epoch moved. An
    unlocked card's group stamp was measured on the OLD book, so it is dropped: `cap_room.meta_of`
    reads a missing stamp as UNKNOWN, the card gets no size and the reason is stated. A locked card
    (an unreleased allocation of any source) keeps every key, so its reserved size stands.
    `allocs` not a dict (unread) strips every card (fail closed: the room is unread, no size)."""
    try:
        if isinstance(cards, dict):
            pairs = list(cards.items())
        elif isinstance(cards, list):
            pairs = [(c.get("ticker"), c) for c in cards if isinstance(c, dict)]
        else:
            return {}
        locked = None
        if isinstance(allocs, dict):
            locked = {_norm_tk(k) for k, a in allocs.items()
                      if _norm_tk(k) and isinstance(a, dict) and not a.get("released_at")}
        out: dict = {}
        for k, c in pairs:
            tk = _norm_tk(k)
            if not tk or not isinstance(c, dict):
                continue
            card = dict(c)
            if locked is None or tk not in locked:
                card.pop("group_room", None)
            out[tk] = card
        return out
    except Exception:
        return {}

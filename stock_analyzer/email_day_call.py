"""What the morning email says about the names it prints no size for (HeldDayEmailBuyWords, owner
2026-12-29): the top scan pick, the OTHER picks and the Still Ready line.

The rule, one for the whole email (the 📋 Watchlist card already follows it: `watchlist_card_call`):
the email calls a name a BUY only when a size exists for it today, in the email (an order line) or on
🏠 Grow Today, the surface that owns the size (F-393). It says NOT A BUY (dated with the run's clock)
when the email's own read shows nothing will be sized, and NO DECISION when that read could not run.

  * `pick_call`        -- the top pick's call: `watchlist_card_call.decide(..., note_kind="pick")`, the
                          same branch order as a 📋 card, so a pick is a buy only with a morning order line.
  * `other_groups`     -- the OTHER picks decided one by one on their own budget-adjusted size, grouped by
                          call (buys first, then not-a-buy, then no decision).
  * `day_call` / `still_ready_tail` -- a Still Ready name has no size, no sector / group room and no
                          single-name check, so its call follows the day's room AFTER the cron sizes every
                          other Grow Today pick (pass 2; `left_after_others` / `leverage_left_after_others`
                          in the budget dict), leverage room first, then the day budget: 🏠 Home's own test
                          (`budget_view.no_room_why`). Pass 2 not "ok" is NO DECISION, never a fall back to
                          pass 1's figures. The line is the text 🏠 Home's lane card prints for the same
                          state, built through `watchlist_card_call.decide` on a synthetic sizing that
                          carries exactly the flags `daily_budget.apply_to_sizing` sets for it.
  * `subject_kinds` / `subject_buy_names` -- the subject and preview group each name by that call.
  * `firm_cap` / `send_gate` -- a morning with at least one counted part, none of them a buy, every one held
                          by a FIRM per-name cap (one share over the single-name cap or the net-capital cap,
                          or its sector / group at the ceiling and not used up by today's buys) sends
                          nothing: that name is "new" every day it clears and would send "Not buying XYZ"
                          every morning. Any day-level hold (leverage, day budget used, today's buys used
                          the room, the partial floor), any buy, any no decision, any exit-box item, an
                          exit check that could not run or a Watchlist that could not be checked sends.

Pure: no I/O, no clock (the run's ET clock arrives as `slot`, "9:45 AM"), no streamlit; never raises
(anything it can't read is no decision, never a buy); inputs are never mutated. Plain text out; the
renderer escapes it at the sink. No threshold lives here. It decides what a buy email tells the owner
and whether it is sent, so it is a `_GATE_FILES` member.
"""
from __future__ import annotations

from stock_analyzer import budget_view, hold_reasons, leverage_limits, morning_email, watchlist_card_call

KIND_BUY = watchlist_card_call.KIND_BUY
KIND_NOT_TODAY = watchlist_card_call.KIND_NOT_TODAY
KIND_NO_DECISION = watchlist_card_call.KIND_NO_DECISION

FIRM_SINGLE_NAME = "single-name cap"
FIRM_NET_CAPITAL = "net-capital cap"
_SKIP_LEAD = "morning email skipped: every name held by a firm cap: "

# a sizing carrying any of these is held by the DAY (or unread), never by a firm per-name cap
_DAY_FLAGS = ("budget_leverage_held", "budget_unknown", "budget_released", "budget_floor_held",
              "budget_exhausted")


def _tk(x) -> str:
    return str(x or "").strip().upper()


def _clock(slot) -> str:
    return slot.strip() if isinstance(slot, str) else ""


def header_label(kind, slot=None) -> str:
    """The upper-case header a non-buy part prints: "NOT A BUY AT 9:45 AM" ("NOT A BUY TODAY" without a
    clock), "NO DECISION" (never dated); "" for a buy."""
    if kind == KIND_NOT_TODAY:
        c = _clock(slot)
        return f"NOT A BUY AT {c}" if c else "NOT A BUY TODAY"
    if kind == KIND_NO_DECISION:
        return "NO DECISION"
    return ""


def _phrase(kind, slot):
    """The lower-case phrase a sentence uses ("not a buy at 9:45 AM", "no decision"); None for a buy."""
    if kind == KIND_NOT_TODAY:
        c = _clock(slot)
        return f"not a buy at {c}" if c else "not a buy today"
    if kind == KIND_NO_DECISION:
        return "no decision"
    return None


def _stated(sizing, called, slot) -> dict:
    """The call + line `watchlist_card_call.decide` states for a synthetic lane sizing."""
    res = watchlist_card_call.decide({"sizing": sizing}, called=called)
    return {"kind": res["kind"], "line": res["line"], "phrase": _phrase(res["kind"], slot)}


def _unread(slot, why=None) -> dict:
    return _stated({"budget_unknown": True, "budget_reason": why}, False, slot)


def _room_cache(budget: dict) -> dict:
    """The figures the room test reads: the room left AFTER pass 2 when the engine published it (a key
    present with None = pass 2 was not "ok" = nothing to read), else the budget's own."""
    if "left_after_others" in budget or "leverage_left_after_others" in budget:
        left, lev = budget.get("left_after_others"), budget.get("leverage_left_after_others")
    else:
        left, lev = budget.get("left"), budget.get("leverage_left")
    return {"state": budget.get("state"), "left": left, "leverage_left": lev,
            "leverage_max": budget.get("leverage_max")}


def day_call(budget, slot=None) -> dict:
    """{"kind", "line", "phrase"}: what the email states for a name it has no per-name size for, from
    the day's budget (`budget` = the cron's budget dict). A buy has line None and phrase None. Never raises.
      not a dict / state not "ok" | "called" | "unknown"      -> no decision
      "unknown"                                               -> no decision (the budget's own reason)
      "called" by leverage / net capital <= 0                 -> not a buy
      "ok", leverage room <= 0 (checked first, a tie names it) -> not a buy
      "ok", day budget left <= 0                              -> not a buy
      "ok", no readable room figure                           -> no decision
      "ok", room left above zero                              -> a buy (the email relays Home's size)"""
    try:
        if not isinstance(budget, dict):
            return _unread(slot)
        state = budget.get("state")
        if state == "unknown":
            return _unread(slot, budget.get("reason"))
        if state == "called":
            if budget.get("called_by") == leverage_limits.CALLED_BY:
                return _stated({"budget_exhausted": True, "budget_leverage_held": True,
                                "budget_leverage_by": "limit",
                                "budget_leverage_max": budget.get("leverage_max"),
                                "budget_reason": budget.get("reason")}, True, slot)
            return _stated({"budget_exhausted": True}, True, slot)
        if state == "ok":
            cache = _room_cache(budget)
            why = budget_view.no_room_why(cache)
            if why:
                if why == hold_reasons.leverage_unsized_why("room", cache.get("leverage_max")):
                    return _stated({"budget_exhausted": True, "budget_leverage_held": True,
                                    "budget_leverage_by": "room",
                                    "budget_leverage_max": cache.get("leverage_max")}, False, slot)
                return _stated({"budget_exhausted": True}, False, slot)
            if budget_view.room_left(cache) is None:
                return _unread(slot)
            return {"kind": KIND_BUY, "line": None, "phrase": None}
        return _unread(slot)
    except Exception:
        return {"kind": KIND_NO_DECISION, "line": watchlist_card_call.NOT_SIZED_FAILED,
                "phrase": _phrase(KIND_NO_DECISION, slot)}


def pick_call(top_pick, budget) -> dict:
    """The call the top scan pick's card states: `watchlist_card_call.decide` with the pick-card note
    (🏠 Home's own pick wording). A buy only with a morning order line; never raises."""
    return watchlist_card_call.decide(
        top_pick, called=watchlist_card_call.is_called(budget), note_kind="pick")


def other_groups(other_picks, budget, slot=None) -> list:
    """The OTHER picks decided one by one (`pick_call` on each row's budget-adjusted sizing) and grouped:
    [{"kind", "label", "line", "tickers", "picks"}], the buy group first (its line the Q-D sentence for
    its row count, label None), then the not-a-buy groups, then the no-decision groups, each group a
    distinct line in first-seen order, rows in the given order. "picks" are the caller's own dicts (never
    copied or changed). Non-dict rows are skipped; never raises."""
    try:
        rows = [p for p in (other_picks if isinstance(other_picks, (list, tuple)) else [])
                if isinstance(p, dict)]
        buys: list = []
        others: dict = {}
        for p in rows:
            res = pick_call(p, budget)
            if res["kind"] == KIND_BUY:
                buys.append(p)
            else:
                g = others.setdefault((res["kind"], res["line"]), [])
                g.append(p)
        out = []
        if buys:
            out.append({"kind": KIND_BUY, "label": None,
                        "line": morning_email.unsized_buy_call(len(buys)),
                        "tickers": [_tk(p.get("ticker")) for p in buys], "picks": buys})
        for rank in (KIND_NOT_TODAY, KIND_NO_DECISION):
            for (kind, line), ps in others.items():
                if kind == rank:
                    out.append({"kind": kind, "label": header_label(kind, slot), "line": line,
                                "tickers": [_tk(p.get("ticker")) for p in ps], "picks": ps})
        return out
    except Exception:
        return []


def still_ready_tail(still_ready, budget, slot=None) -> "str | None":
    """The tail of the Still Ready line for a day that is NOT a buy: " — not a buy at 9:45 AM. 📐 <Home's
    lane text>" or " — no decision. 📐 <why>". None when the day relays a buy (the default Q-D tail
    stays) and when there are no Still Ready names. Never raises."""
    try:
        if not isinstance(still_ready, (list, tuple)):
            return None
        names = [t for t in (_tk(r.get("ticker") if isinstance(r, dict) else r) for r in still_ready) if t]
        if not names:
            return None
        got = day_call(budget, slot)
        if got["kind"] == KIND_BUY:
            return None
        return f" — {got['phrase']}. 📐 {got['line']}"
    except Exception:
        return None


def subject_kinds(top_pick, entries, budget) -> dict:
    """{TICKER: kind} for the subject and the inbox preview: the top pick's own call, plus each Watchlist
    card's (`watchlist_card_call.kinds`; a card duplicating the pick never overrides it). Never raises."""
    out: dict = {}
    try:
        tk = _tk(top_pick.get("ticker")) if isinstance(top_pick, dict) else ""
        if tk:
            out[tk] = pick_call(top_pick, budget)["kind"]
        for t, k in watchlist_card_call.kinds(entries, budget, skip=[tk] if tk else []).items():
            out.setdefault(t, k)
    except Exception:
        return out
    return out


def subject_buy_names(names, kinds, other_picks, budget) -> list:
    """The names the SUBJECT lists: `names` (the pick, then the cards), plus the OTHER picks that are
    buys when nothing in `names` is a buy, so a held pick never makes the subject read "Not buying AAA"
    on an email that holds a buy. Otherwise `names` unchanged (a normal day's subject never lists the
    OTHER picks). Display only. Never raises."""
    try:
        base = list(names) if isinstance(names, (list, tuple)) else []
        km = {_tk(t): k for t, k in kinds.items()} if isinstance(kinds, dict) else {}
        if any(km.get(_tk(n)) not in (KIND_NOT_TODAY, KIND_NO_DECISION) for n in base):
            return base
        extra = [t for g in other_groups(other_picks, budget) if g["kind"] == KIND_BUY
                 for t in g["tickers"]]
        return list(dict.fromkeys(base + extra))
    except Exception:
        return list(names) if isinstance(names, (list, tuple)) else []


def needs_pointer(kinds) -> bool:
    """True when any part's call is not a buy (the one pointer line under the budget banner)."""
    try:
        return any(k != KIND_BUY for k in kinds)
    except Exception:
        return False


def firm_cap(sizing) -> "str | None":
    """The firm per-name cap holding a sizing, else None. Firm: `ceiling_infeasible` (one share over the
    single-name cap), `capital_infeasible` with a one-share % (one share over the net-capital cap; no %
    = net capital at or below zero, a day-level hold), or `budget_room_held` with its sector / group AT
    the ceiling and not used up by today's charges. A day-level hold (leverage, the day budget, today's
    buys using the room, the partial floor, a release, an unread budget) is never firm, nor is a name
    whose first F-255 no-size cause (`budget_view._UNSIZED_WHY` order) is anything else."""
    try:
        if not isinstance(sizing, dict):
            return None
        if sizing.get("budget_room_held"):
            if (sizing.get("budget_leverage_held") or sizing.get("budget_unknown")
                    or sizing.get("budget_released")):
                return None
            if sizing.get("budget_room_at_cap") and not sizing.get("budget_room_used"):
                return "group cap" if sizing.get("budget_room_kind") == "group" else "sector cap"
            return None
        if any(sizing.get(f) for f in _DAY_FLAGS):
            return None
        for flag in ("holding_unknown", "room_infeasible", "ceiling_infeasible", "capital_infeasible"):
            if sizing.get(flag):
                if flag == "ceiling_infeasible":
                    return FIRM_SINGLE_NAME
                if flag == "capital_infeasible" and sizing.get("one_share_capital_pct") is not None:
                    return FIRM_NET_CAPITAL
                return None
        return None
    except Exception:
        return None


def send_gate(top_pick, entries, other_picks, budget, *, exit_items, exit_check_unavailable,
              watchlist_ok) -> dict:
    """{"skip", "held": [(TICKER, cause)], "line"}: whether the morning email is left unsent. It is only
    when there is at least one counted part (the top pick, every new 📋 card, every OTHER row; the Still
    Ready line never counts), every counted part is NOT A BUY, and every one is held by a firm per-name
    cap (`firm_cap`). An exit-box item (a sell, a watch-the-close stop), an exit check that could not run
    or a Watchlist that could not be checked always sends. `line` is the one log line a skip writes.
    Never raises; on any error it sends."""
    keep = {"skip": False, "held": [], "line": None}
    try:
        if exit_items or exit_check_unavailable or not watchlist_ok:
            return keep
        called = watchlist_card_call.is_called(budget)
        parts = ([top_pick] if isinstance(top_pick, dict) else [])
        parts += [e for e in (entries if isinstance(entries, (list, tuple)) else []) if isinstance(e, dict)]
        parts += [p for p in (other_picks if isinstance(other_picks, (list, tuple)) else [])
                  if isinstance(p, dict)]
        if not parts:
            return keep
        held = []
        for p in parts:
            if watchlist_card_call.decide(p, called=called, note_kind="pick")["kind"] != KIND_NOT_TODAY:
                return keep
            cause = firm_cap(p.get("sizing"))
            if cause is None:
                return keep
            held.append((_tk(p.get("ticker")), cause))
        held = list(dict.fromkeys(h for h in held if h[0]))
        if not held:
            return keep
        return {"skip": True, "held": held,
                "line": _SKIP_LEAD + ", ".join(f"{t} ({c})" for t, c in held)}
    except Exception:
        return keep

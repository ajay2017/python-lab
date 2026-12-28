"""What 📋 Watchlist states for a Ready to Enter card once 🏠 Home's day plan is the only sizer
(BuyWindowSplit Part 2 C4b, docs/plans/one-buy-window.md, the C4 design).

Four pure pieces, none wired yet:

* `digest(grow)`: a compact, cache-safe summary of 🏠 Home's budgeted Grow Today `watchlist_lane`
  (its state, banner, withdrawn / cooled / no-decision names with Home's own lines, and the tickers
  Grow Today vetoes with the first list that names each). Home stamps it on its budget cache so a
  page can say Home's reason for a name with no size.
* `not_in_list(digest, T, cache)`: the line a Ready card states when its ticker is not one of Home's
  candidates today (`page_sizing.NOT_IN_DAY_LIST`), as ``{"line", "tone", "view"}``.
* `card_view(row, session=None)`: the ONE decision a Ready card shows, from `page_sizing.plan`'s row:
  green "Ready to Enter" only when the row has a whole share.
* `card_text(view, card)`: the card's title / summary / detail, which never tells the owner to open
  the position unless the decision is a sized buy.

Plain text, no dollars (shares and clock times only), so masking is unaffected. Reads of the digest and
cache are three-state: `None` = couldn't read, never an empty container. Never raises. Imports
`page_sizing` for its status constants (`page_sizing` imports this module lazily inside `plan`).

Decision-bearing, so it is a `_GATE_FILES` member.
"""
from __future__ import annotations

import re
from datetime import datetime

from stock_analyzer import budget_view, buy_size, daily_budget, page_sizing, watchlist_lane
from stock_analyzer.market_time import ET

BADGE_BUY = "Ready to Enter"
BADGE_NOT_TODAY = "Not a buy today"
BADGE_NOT_YET = "Not sized yet"
BADGE_NO_DECISION = "No decision"

KIND_BUY = "buy"
KIND_SESSION = "session"
KIND_NOT_TODAY = "not_today"
KIND_NOT_YET = "not_yet"
KIND_NO_DECISION = "no_decision"

TONE_AMBER = "amber"
TONE_GREY = "grey"

_STATES = (watchlist_lane.STATE_NOT_YET, watchlist_lane.STATE_UNREAD, watchlist_lane.STATE_CLOSED,
           watchlist_lane.STATE_HELD, watchlist_lane.STATE_OK)

_LINE_UNREADABLE = "today's 📋 Watchlist block couldn't be read"
_LINE_NO_DIGEST = ("No decision on a size: 🏠 Home hasn't decided today's Watchlist buys yet — "
                   "open 🏠 Home.")
# owner 2026-12-27 (LateWatchlistAddNoSize, "keep rule, fix words"): also true for a name added to the
# Watchlist after the scan, which the scan never checked
_LINE_LATE_READY = ("Not a buy today: today's scan set the Watchlist buys without it (it turned "
                    "Ready, or joined your 📋 Watchlist, after that scan). The next scan decides it.")

# Grow Today's own hold list -> the reason it states for a name (a plain restatement of the list's
# own meaning, `daily_briefing.build_daily_briefing`). A list in `_GREY_VETO_KEYS` is a check that
# couldn't run ("No decision"); every other list is a firm hold ("Not a buy today").
_VETO_REASON = {
    "macro_blocked_picks": "a macro-event check holds it",
    "sector_blocked_picks": "its sector is over the cap",
    "sector_unknown_picks": "its sector couldn't be classified",
    "beta_blocked_picks": "the portfolio-beta check holds it",
    "beta_unknown_picks": "the portfolio-beta check couldn't run",
    "fit_unpriced_picks": "a holding in its sector couldn't be priced",
    "earnings_unknown_picks": "its next earnings date couldn't be confirmed",
    "earnings_waiting": "earnings are imminent, so it waits for the post-print setup",
    "news_skipped": "its news reads negative",
    "flat_day_held": "the flat-day check holds it",
    "price_held_picks": "its two price sources disagree",
    "group_held_picks": "the correlated-group cap holds it",
    "group_held_adds": "the correlated-group cap holds it",
    "group_held_other": "the correlated-group cap holds it",
    "composite_skipped": "its composite doesn't pass Grow Today's check",
    "etf_screened_out": "the ETF screen holds it",
    "trend_held_picks": "the S&P 500 trend holds new entries",
}
_GREY_VETO_KEYS = frozenset({"sector_unknown_picks", "beta_unknown_picks", "fit_unpriced_picks",
                             "earnings_unknown_picks", "composite_skipped"})


def _tk(v) -> str:
    return str(v or "").strip().upper()


# ───────────────────────────── digest ─────────────────────────────
def _entries(lst, fields) -> "dict | None":
    """{TICKER: {field: value}} from a list of lane entries, or None when the list is malformed."""
    if not isinstance(lst, list):
        return None
    out = {}
    for e in lst:
        if not isinstance(e, dict) or not _tk(e.get("ticker")):
            return None
        out[_tk(e["ticker"])] = {f: e.get(f) for f in fields}
    return out


def _veto_keys(grow) -> "dict | None":
    """{TICKER: the first `watchlist_lane.VETO_KEYS` list that names it}; None when unreadable."""
    out: dict = {}
    for key in watchlist_lane.VETO_KEYS:
        lst = grow.get(key)
        if not isinstance(lst, list):
            continue
        for it in lst:
            tk = _tk(it.get("ticker")) if isinstance(it, dict) else ""
            if not tk:
                return None
            out.setdefault(tk, key)
    return out


def _unread(banner=None) -> dict:
    return {"state": watchlist_lane.STATE_UNREAD,
            "banner": banner if isinstance(banner, str) and banner.strip() else _LINE_UNREADABLE,
            "withdrawn": {}, "cooled": {}, "no_decision": {}, "vetoes": None, "veto_keys": None}


def digest(grow) -> "dict | None":
    """The summary of Home's `grow["watchlist_lane"]` a page needs to word a name with no size:
    ``{"state", "banner", "withdrawn": {T: {"line", "reserved_shares"}}, "cooled": {T: {"line"}},
    "no_decision": {T: {"line", "emailed"}}, "vetoes": [T, ...] | None, "veto_keys": {T: list_key} | None}``.
    Lines come verbatim from the lane's entries. `vetoes` / `veto_keys` mirror
    `watchlist_lane.grow_vetoes`: None when Grow Today's holds can't be read, never an empty
    container for a failed read; `veto_keys` names the FIRST `VETO_KEYS` list that holds each name.
    None when `grow` isn't a dict or has no `watchlist_lane` key (the lane isn't wired); the "unread"
    shape for a malformed lane. Never raises."""
    try:
        if not isinstance(grow, dict) or "watchlist_lane" not in grow:
            return None
        lane = grow["watchlist_lane"]
        if not isinstance(lane, dict) or lane.get("state") not in _STATES:
            return _unread()
        withdrawn = _entries(lane.get("withdrawn"), ("line", "reserved_shares"))
        cooled = _entries(lane.get("cooled"), ("line",))
        no_dec = _entries(lane.get("no_decision"), ("line", "emailed"))
        if withdrawn is None or cooled is None or no_dec is None:
            return _unread(lane.get("banner"))
        vetoes = watchlist_lane.grow_vetoes(grow)
        keys = _veto_keys(grow) if vetoes is not None else None
        if keys is None:
            vetoes = None
        return {"state": lane["state"],
                "banner": lane.get("banner") if isinstance(lane.get("banner"), str) else None,
                "withdrawn": withdrawn, "cooled": cooled, "no_decision": no_dec,
                "vetoes": sorted(vetoes) if vetoes is not None else None, "veto_keys": keys}
    except Exception:
        return _unread()


# ───────────────────────────── the Q-B line ─────────────────────────────
def _clock(cache) -> str:
    """"11:02 AM" from the cache's `brief_built_at` (Home's own build time), or "" when unreadable."""
    try:
        v = cache.get("brief_built_at") if isinstance(cache, dict) else None
        if isinstance(v, str):
            v = datetime.fromisoformat(v.strip())
        if not isinstance(v, datetime) or v.tzinfo is None or v.tzinfo.utcoffset(v) is None:
            return ""
        t = v.astimezone(ET)
        return f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"
    except Exception:
        return ""


def sizes_label(cache, n_buy) -> "str | None":
    """"Sizes as 🏠 Home set them at 9:50 AM ET." for a page that shows ``n_buy`` (an int of at least
    one; a bool or anything else is None) sized Ready cards: the clock is `_clock(cache)`, Home's own
    build time. None when ``n_buy`` is not such a count or the clock is unreadable (naive, garbage,
    missing). Never raises."""
    try:
        if isinstance(n_buy, bool) or not isinstance(n_buy, int) or n_buy < 1:
            return None
        clock = _clock(cache)
        return f"Sizes as 🏠 Home set them at {clock} ET." if clock else None
    except Exception:
        return None


def _line_of_entry(d, group, t) -> "str | None":
    """The `line` of `d[group][t]` when the digest holds it as a readable entry, else None."""
    m = d.get(group)
    e = m.get(t) if isinstance(m, dict) else None
    line = e.get("line") if isinstance(e, dict) else None
    return line if isinstance(line, str) else None


def veto_line(key) -> dict:
    """``{"line", "tone", "view"}`` for a name Grow Today holds through its `key` list: grey "No
    decision" for a check that couldn't run, amber "Not a buy today" for a firm hold; each states
    Grow Today's own reason for that list."""
    why = _VETO_REASON.get(key, "it is on one of its hold lists")
    if key in _GREY_VETO_KEYS:
        return {"line": f"No decision on a size: 🏠 Grow Today couldn't clear it ({why}).",
                "tone": TONE_GREY, "view": KIND_NO_DECISION}
    return {"line": f"Not a buy today: 🏠 Grow Today holds it ({why}).",
            "tone": TONE_AMBER, "view": KIND_NOT_TODAY}


def not_in_list(digest_, ticker, cache) -> dict:
    """``{"line", "tone", "view"}``: what a Ready card states for `ticker` when it is not one of Home's
    candidates today. In order: no digest (an old cache, or the lane not wired) = grey, "🏠 Home hasn't
    decided today's Watchlist buys yet"; a held day = amber with Home's banner; "not_yet" = amber "No
    size yet" with the time 🏠 Home last sized; "unread" (or "closed" while the market is open, which a
    current cache never shows) = grey with Home's banner; then, for an "ok" lane, the name's own line
    (withdrawn / cooled / no-decision) or Grow Today's hold (`veto_line`), else the late-Ready line.
    `view` is "not_today" / "not_yet" / "no_decision" for `card_view`. Never raises."""
    try:
        d = digest_ if isinstance(digest_, dict) else None
        t = _tk(ticker)
        if d is None:
            return {"line": _LINE_NO_DIGEST, "tone": TONE_GREY, "view": KIND_NO_DECISION}
        state = d.get("state")
        banner = d.get("banner") if isinstance(d.get("banner"), str) and d.get("banner").strip() else None
        if state == watchlist_lane.STATE_HELD:
            return {"line": banner or "Holding new buys today: no Watchlist name is sized.",
                    "tone": TONE_AMBER, "view": KIND_NOT_TODAY}
        if state == watchlist_lane.STATE_NOT_YET:
            at = _clock(cache)
            when = f" ({at} ET)" if at else ""
            return {"line": ("No size yet: today's scan hadn't checked the Watchlist when 🏠 Home "
                             f"last sized{when} — open 🏠 Home after the 9:45 scan."),
                    "tone": TONE_AMBER, "view": KIND_NOT_YET}
        if state == watchlist_lane.STATE_UNREAD:
            return {"line": "No decision on a size: " + (banner or _LINE_UNREADABLE),
                    "tone": TONE_GREY, "view": KIND_NO_DECISION}
        if state != watchlist_lane.STATE_OK:
            return {"line": _LINE_NO_DIGEST, "tone": TONE_GREY, "view": KIND_NO_DECISION}
        w = _line_of_entry(d, "withdrawn", t)
        if w is not None:
            return {"line": w, "tone": TONE_AMBER, "view": KIND_NOT_TODAY}
        c = _line_of_entry(d, "cooled", t)
        if c is not None:
            at = _clock(cache)
            seen = f"🏠 Home checked at {at} ET; " if at else ""
            return {"line": f"{c} ({seen}open 🏠 Home to re-check it.)",
                    "tone": TONE_AMBER, "view": KIND_NOT_TODAY}
        n = _line_of_entry(d, "no_decision", t)
        if n is not None:
            return {"line": n, "tone": TONE_GREY, "view": KIND_NO_DECISION}
        keys = d.get("veto_keys")
        if isinstance(keys, dict) and t in keys:
            return veto_line(keys[t])
        return {"line": _LINE_LATE_READY, "tone": TONE_AMBER, "view": KIND_NOT_TODAY}
    except Exception:
        return {"line": _LINE_NO_DIGEST, "tone": TONE_GREY, "view": KIND_NO_DECISION}


# ───────────────────────────── the card's decision ─────────────────────────────
_BUY_STATUSES = (daily_budget.SIZED, daily_budget.BUDGET_PARTIAL, daily_budget.BUDGET_RESERVED,
                 "grow_today_mirror")
_MISSING_LINE = budget_view.MISSING_ROW_NOTE
_CLOCK_LINE = "No decision on a size: the market clock couldn't be read."


def _shares_of(row) -> int:
    ps = row.get("ps") if isinstance(row, dict) else None
    sh = budget_view._num(ps.get("shares")) if isinstance(ps, dict) else None
    return int(sh) if sh is not None and sh >= 1 else 0


def _line_of(row, fallback) -> str:
    note = row.get("note") if isinstance(row, dict) else None
    return note.strip() if isinstance(note, str) and note.strip() else fallback


def _v(kind, badge, tone, line, shares=None) -> dict:
    return {"kind": kind, "badge": badge, "tone": tone, "line": line, "shares": shares}


_COULDNT_CHECK = "No decision on a size: it couldn't be checked."
_NO_SHARE_KINDS = (KIND_NOT_TODAY, KIND_NO_DECISION, KIND_NOT_YET)
_NO_SIZE_PREFIX = "No decision on a size:"


def no_share_view(plan, reason, ticker, *, price, portfolio_value, net_capital) -> dict:
    """The decision a Ready card states when no size row gives it a whole share (the plan passed it
    through, or sized it under one share), in `card_view`'s shape and never a buy. ``plan`` is the
    `page_sizing.plan` result; ``reason`` is `ask_for`'s `no_size_reason`, worded by
    `buy_size.f255_cause`. A firm hold (single-name ceiling, net-capital cap) is amber "Not a buy
    today" whatever the plan says (that hold doesn't depend on 🏠 Home). Otherwise a ``plan`` that is
    not a dict or whose ``state`` is "unknown" (the plan itself could not be made: its ``reason`` is a
    bare clause from `budget_view.plan_downstream` or one of `page_sizing`'s own "No decision on a
    size: ..." sentences) is grey "No decision" with that reason (a missing one is "it couldn't be
    checked"); any other plan gives the cause's grey "No decision" (with its body appended). Never
    raises: any failure is the grey "it couldn't be checked" view."""
    try:
        c = buy_size.f255_cause(reason, ticker, price=price, portfolio_value=portfolio_value,
                                net_capital=net_capital)
        if c["tone"] == "amber":
            return _v(KIND_NOT_TODAY, BADGE_NOT_TODAY, TONE_AMBER, f"Not a buy today: {c['why']}.")
        if not isinstance(plan, dict) or plan.get("state") == "unknown":
            r = plan.get("reason") if isinstance(plan, dict) else None
            r = r.strip() if isinstance(r, str) else ""
            if not r:
                line = _COULDNT_CHECK
            elif r.startswith(_NO_SIZE_PREFIX):
                line = r if r.endswith(".") else r + "."
            else:
                line = f"{_NO_SIZE_PREFIX} {r.rstrip('.')}."
            return _v(KIND_NO_DECISION, BADGE_NO_DECISION, TONE_GREY, line)
        body = f" {c['body']}" if c["body"] else ""
        return _v(KIND_NO_DECISION, BADGE_NO_DECISION, TONE_GREY,
                  f"{_NO_SIZE_PREFIX} {c['why']}.{body}")
    except Exception:
        return _v(KIND_NO_DECISION, BADGE_NO_DECISION, TONE_GREY, _COULDNT_CHECK)


def card_view(row, session=None, *, no_share=None) -> dict:
    """The decision one Ready to Enter card states: ``{"kind", "badge", "tone", "line", "shares"}``.

    "buy" (green, "Ready to Enter") ONLY when the row is a sized status with at least one whole share
    (`shares` is that count); "session" (grey, the session's own badge and line; `session` is
    `page_sizing.session_hold`'s dict and wins over any row, or a `SESSION_HELD` row); "not_today"
    amber "Not a buy today" (a `NOT_IN_DAY_LIST` / `HOME_WITHDRAWN` / `HOME_NO_SIZE` row, or an
    exhausted one); "not_yet" amber "Not sized yet"; "no_decision" grey "No decision" (a `NO_DECISION`
    or unknown-budget row, a missing row, and any status not listed here: fail closed). Every non-buy
    kind carries a line. ``no_share`` (a `no_share_view`): used ONLY for a `PASSTHROUGH` row with no
    whole share, and only when it is not itself a buy; the page's own word for why the plan gave it
    no size. Every other path is unchanged (a session still wins), so it can never make a buy. Never
    raises."""
    try:
        if isinstance(session, dict):
            return _v(KIND_SESSION, session.get("badge") or BADGE_NO_DECISION, TONE_GREY,
                      _line_of({"note": session.get("line")}, _CLOCK_LINE))
        if not isinstance(row, dict):
            return _v(KIND_NO_DECISION, BADGE_NO_DECISION, TONE_GREY, _MISSING_LINE)
        status = row.get("status")
        if (status == daily_budget.PASSTHROUGH and _shares_of(row) < 1 and isinstance(no_share, dict)
                and no_share.get("kind") in _NO_SHARE_KINDS
                and isinstance(no_share.get("badge"), str) and no_share.get("badge")
                and no_share.get("badge") != BADGE_BUY
                and no_share.get("tone") in (TONE_AMBER, TONE_GREY)
                and isinstance(no_share.get("line"), str) and no_share.get("line")):
            return _v(no_share.get("kind"), no_share.get("badge"), no_share.get("tone"),
                      no_share.get("line"))
        if status == page_sizing.SESSION_HELD:
            badge = row.get("badge") if isinstance(row.get("badge"), str) and row.get("badge") else BADGE_NO_DECISION
            return _v(KIND_SESSION, badge, TONE_GREY, _line_of(row, _CLOCK_LINE))
        if status in _BUY_STATUSES:
            sh = _shares_of(row)
            if sh >= 1:
                return _v(KIND_BUY, BADGE_BUY, "green", _line_of(row, ""), sh)
            return _v(KIND_NO_DECISION, BADGE_NO_DECISION, TONE_GREY,
                      "No decision on a size: the plan gave no whole share for it.")
        if status in (page_sizing.NOT_IN_DAY_LIST, page_sizing.HOME_WITHDRAWN,
                      page_sizing.HOME_NO_SIZE):
            line = _line_of(row, "No size today.")
            if row.get("view") == KIND_NOT_YET:
                return _v(KIND_NOT_YET, BADGE_NOT_YET, TONE_AMBER, line)
            if row.get("tone") == TONE_GREY or row.get("view") == KIND_NO_DECISION:
                return _v(KIND_NO_DECISION, BADGE_NO_DECISION, TONE_GREY, line)
            return _v(KIND_NOT_TODAY, BADGE_NOT_TODAY, TONE_AMBER, line)
        if status == daily_budget.BUDGET_EXHAUSTED:
            return _v(KIND_NOT_TODAY, BADGE_NOT_TODAY, TONE_AMBER, _line_of(row, "No size today."))
        if status in (page_sizing.NO_DECISION, daily_budget.BUDGET_UNKNOWN):
            return _v(KIND_NO_DECISION, BADGE_NO_DECISION, TONE_GREY,
                      _line_of(row, "No decision on a size: it couldn't be checked."))
        return _v(KIND_NO_DECISION, BADGE_NO_DECISION, TONE_GREY,
                  "No decision on a size: the plan's answer for it couldn't be read.")
    except Exception:
        return _v(KIND_NO_DECISION, BADGE_NO_DECISION, TONE_GREY,
                  "No decision on a size: the plan's answer for it couldn't be read.")


# ───────────────────────────── the card's words ─────────────────────────────
_SIZING_PANEL_SENTENCE = "Use the position sizing panel above to set share count."
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+")
# A sentence that tells the owner to enter, buy or place an entry / stop order, or claims every check
# clears the entry: removed from a card whose decision is not a sized buy (the decision line replaces it).
_ENTER_SENTENCE = re.compile(
    r"open the position|open / enter|enter within today's range|every entry check passes"
    r"|entry checks that ran pass|ready to enter|place the atr stop|\bplace (?:an? |your )?(?:entry |stop )?order"
    r"|\b(?:buy|enter|open) (?:it |the position |this position )?(?:now|today|immediately)|\bon entry\b",
    re.IGNORECASE)


def _card_ticker(card) -> str:
    t = _tk(card.get("ticker")) if isinstance(card, dict) else ""
    if t:
        return t
    title = card.get("title") if isinstance(card, dict) else None
    return _tk(str(title).split(" — ")[0]) if isinstance(title, str) else ""


def _strip_enter(detail) -> str:
    if not isinstance(detail, str):
        return ""
    return " ".join(s for s in _SENT_SPLIT.split(detail.strip()) if s and not _ENTER_SENTENCE.search(s))


def _badge_line(badge, line) -> str:
    """"badge: line", or the line alone when it already opens with the badge's words (never
    "Not a buy today: Not a buy today: ..." / "No decision: No decision on a size: ...")."""
    if not line:
        return badge
    if line.startswith(badge) or (badge == BADGE_NO_DECISION and line.startswith("No decision")):
        return line
    return f"{badge}: {line}"


def card_text(view, card) -> dict:
    """``{"title", "summary", "detail", "sized_line", "deterioration_warning", "institutional_lens"}`` for a
    Ready card, so its
    words agree with its decision (one voice per card). For kind "buy" the card's own title / summary /
    detail are returned
    unchanged (the "Use the position sizing panel above to set share count." sentence, if present,
    becomes "Buy N shares (sized above)."), and `sized_line` is that sentence. For any other kind
    the title is "T — Ready on its numbers", the summary is "<badge>: <line>", and the detail keeps
    the analysis sentences with every "open the position" / "enter within today's range" / "every entry
    check passes" / "place the ATR stop ... on entry" sentence removed (their `**` markers go with them); `sized_line` is None.
    `deterioration_warning` is the chart caption to show under the card: for a buy, the card's own
    ENTER NOW caption; for any other kind, the card's chart-only caption (no "the composite still rates it
    ENTER NOW" clause, which would be a second voice beside the decision), or None when the card has
    none (never the ENTER NOW caption: no caption beats a second voice). `institutional_lens` is the
    card's "Why this matters" text for a buy (None when it has none), and None for every other kind:
    the ENTER_NOW lens ("Execute the plan") beside a hold would be a second voice urging a buy
    (WatchlistLensBesideHold). No HTML is added. Never raises."""
    c = card if isinstance(card, dict) else {}
    v = view if isinstance(view, dict) else {}
    try:
        if v.get("kind") == KIND_BUY:
            n = v.get("shares")
            sized = (f"Buy {int(n)} share{'' if int(n) == 1 else 's'} (sized above)."
                     if isinstance(n, int) and not isinstance(n, bool) and n >= 1 else None)
            detail = c.get("detail") if isinstance(c.get("detail"), str) else ""
            if sized is not None:
                detail = detail.replace(_SIZING_PANEL_SENTENCE, sized)
            return {"title": c.get("title") if isinstance(c.get("title"), str) else "",
                    "summary": c.get("summary") if isinstance(c.get("summary"), str) else "",
                    "detail": detail, "sized_line": sized,
                    "deterioration_warning": (c.get("deterioration_warning")
                                              if isinstance(c.get("deterioration_warning"), str) else None),
                    "institutional_lens": (c.get("institutional_lens")
                                           if isinstance(c.get("institutional_lens"), str)
                                           and c.get("institutional_lens").strip() else None)}
        badge = v.get("badge") if isinstance(v.get("badge"), str) else BADGE_NO_DECISION
        line = v.get("line") if isinstance(v.get("line"), str) else ""
        return {"title": f"{_card_ticker(c)} — Ready on its numbers",
                "summary": _badge_line(badge, line),
                "detail": _strip_enter(c.get("detail")), "sized_line": None,
                "deterioration_warning": (c.get("deterioration_chart_only")
                                          if isinstance(c.get("deterioration_chart_only"), str) else None),
                "institutional_lens": None}
    except Exception:
        return {"title": "", "summary": BADGE_NO_DECISION, "detail": "", "sized_line": None,
                "deterioration_warning": None, "institutional_lens": None}

"""What the one 09:45 morning email tells the owner (BuyWindowSplit Part 1c,
docs/plans/one-buy-window.md "1c. One morning email").

Until 1c the scan lane could send two emails (the Morning Action Brief and a separate
"Watchlist Ready to Enter" email). It now sends ONE, when either side has a buy. This
module holds that email's pure decisions so no test has to import `cron_runner`:

  * `buy_names`      -- the names the email buys: the top scan pick, then the Watchlist
                        names, upper-cased and de-duplicated.
  * `subject`        -- short verbs ("Sell KO, DELL · Watch AAA · Buy LIN, HUBB +1 more"), at most
                        four names, then the "no sizes" / "Watchlist not checked" /
                        "new: ROK" suffixes. A name whose call is not a buy (the top pick or a
                        Watchlist card) follows it: "Not buying LIN" / "No decision on XYZ" (`kinds`,
                        from `email_day_call.subject_kinds`). None without a name (the caller never
                        sends without one).
  * `preview`        -- the hidden inbox-preview line, capped at 140 characters.
  * `still_ready_line` -- one names-only line for the names that were also Ready yesterday.
  * `unchecked_box`  -- the amber box when the Watchlist part could not be checked.
  * `leave_out_grow_held` -- C5a: the Watchlist names 🏠 Grow Today does not hold (fail closed).
  * `watchlist_order` -- C5b: the Watchlist names in 🏠 Home's lane order (the budget's sort key).
  * `watchlist_state`-- which of those states the Watchlist compute ended in.
  * `new_since` / `encode_sent` -- the "NEW SINCE 9:45 AM" tag on a later-slot re-send,
                        from the buy names the first send recorded (alert_state row 11).
  * `fingerprint`    -- the dedup hash; a pick-only key is byte-identical to the hash
                        `cron_runner._daily_action_fingerprint` produced before 1c, so
                        a deploy day cannot re-send. Still Ready names are never part of it
                        (they never send an email on their own).

The verb is "Sell", not "Exit": an exit box also lists RISK-OFF TRIM and TRIM calls, which
are not exits. A "watch the close" stop (B1, docs/plans/b1-conditional-exit.md) is not a sale
today, so it is not in `sell_tickers`; `watch_tickers` lists it and the subject / preview give
it the verb "Watch".

Pure: no streamlit, no I/O, no clock reads. Inputs are never mutated. Every text is plain;
the caller escapes it at the HTML sink. No threshold lives here (the caps below are
display lengths, not decision values). `new_since` is fail-quiet by design: the tag is a
display aid, so a failed or odd read means no tag, never a missing email.

Decision-bearing text about what an email tells the owner (and the dedup key that decides
whether it is sent again), so it is a `_GATE_FILES` member.
"""
from __future__ import annotations

import hashlib
import json

from stock_analyzer import conditional_exit, pick_order, watchlist_card_call, watchlist_lane

_PREFIX = "DRISHTA · "
_SUBJECT_NAMES = 4        # names shown in the subject before "+N more" (display length)
_SUBJECT_NEW = 2          # new-since names listed in the subject before " +N"
_PREVIEW_BUYS = 4         # buys listed in the preview before "+N more"
_PREVIEW_MAX = 140        # inbox-preview length
_STILL_READY_MAX = 8      # Still Ready names listed before ", +N more"
_SENT_VERSION = 1         # version of the JSON `encode_sent` writes to alert_state row 11

_UNCHECKED_TITLE = "📋 Watchlist names couldn't be checked this run"
# C5a: Home's day plan is the only sizer of a Watchlist name since C4 (F-393), so every box points
# there for the call, never to the 📋 Watchlist page.
_GROW_STATES_CALL = ("🏠 Grow Today states today's call on each Ready Watchlist name, or that it "
                     "can't decide, when you open it.")
_UNCHECKED_FAILED = ("The Watchlist check failed this run, so this email may be missing a "
                     "Ready to Enter name. " + _GROW_STATES_CALL)
_SHOWN_TITLE = "📋 Watchlist names couldn't be shown this run"
_UNCHECKED_TRANSITIONS = ("A check the Watchlist needs (yesterday's Ready list, today's sell "
                          "calls or today's trades) couldn't be read, so no Watchlist name "
                          "is listed this run. " + _GROW_STATES_CALL)
_UNCHECKED_GROW_UNREAD = ("🏠 Grow Today's holds couldn't be read this run, so no 📋 Watchlist name "
                          "is sized or listed in this email. " + _GROW_STATES_CALL)
# WatchlistHeldSetIgnoresBroker v3.2 A1b: a holdings row has no readable ticker, so the app can't
# tell which names are already owned and every Watchlist name is held. Never says "database".
_UNCHECKED_HELD_UNREADABLE = (
    "📋 Watchlist: no buy calls today. A row in your holdings has no readable ticker, so the app "
    "can't tell which names you already own. Fix that row in 📒 Trade Journal; the Watchlist "
    "decides again on the next run.")

# C5c (owner 2026-12-24, Q-D): the one call for a buy this email lists without a size. Home's day
# plan is the only sizer of a Watchlist name and of an "other" pick (F-393), so the email says so.
UNSIZED_BUY_ONE = "A buy; no size in this email: 🏠 Grow Today states its size, or why it has none."
UNSIZED_BUY_EACH = ("Each is a buy; no size in this email: 🏠 Grow Today states its size, or why "
                    "it has none.")
# HeldDayEmailBuyWords (owner 2026-12-29, mock Q1): the OTHER block's title never states a call (each
# group under it does), and ONE pointer under the budget banner hands every part that is not a buy to
# 🏠 Grow Today's live call.
OTHER_PICKS_TITLE = "OTHER 🏠 GROW TODAY PICKS"
DAY_CALLS_POINTER = ("🏠 Grow Today states today's call on each name below when you open it, or "
                     "that it can't decide.")
# C5d (owner Q1 = C): the email carries no zone / "check the price" advice for a Watchlist card (its
# zone is re-centred on today's price at every rebuild); it points to Home's re-check instead.
WATCHLIST_RECHECK_LINE = ("🏠 Grow Today re-checks each 📋 Watchlist name in this email when you "
                          "open it and states today's call on it, or that it can't decide.")


def _tk(x) -> str:
    return str(x or "").strip().upper()


def buy_names(top_pick, entries) -> "list[str]":
    """The buy names of the email: the top pick's ticker first (when there is one), then
    the entries' tickers in their given order; upper-cased, de-duplicated, blanks skipped."""
    names: "list[str]" = []
    if isinstance(top_pick, dict):
        names.append(_tk(top_pick.get("ticker")))
    for e in (entries if entries is not None else []):
        names.append(_tk(e.get("ticker")) if isinstance(e, dict) else "")
    return [n for n in dict.fromkeys(names) if n]


def sell_tickers(exit_alerts) -> "list[str]":
    """The exit box's tickers in box order (upper-cased, blanks skipped), for the subject
    and the preview. Includes RISK-OFF TRIM / TRIM rows: that is why the verb is "Sell".
    A conditional "watch the close" stop item is left out (see `watch_tickers`)."""
    return [t for t in (_tk(a.get("ticker")) for a in (exit_alerts or [])
                        if isinstance(a, dict) and not conditional_exit.is_conditional(a)) if t]


def watch_tickers(exit_alerts) -> "list[str]":
    """The exit box's conditional "watch the close" stop tickers in box order (upper-cased,
    blanks skipped): below the stop on today's live price only, so not a sale today."""
    return [t for t in (_tk(a.get("ticker")) for a in (exit_alerts or [])
                        if isinstance(a, dict) and conditional_exit.is_conditional(a)) if t]


def _share_cost(item, is_pick=False):
    """(shares, dollars) the item's CARD prints, else (None, None). The top-pick card and,
    since the PickZoneGuardEmailOnly follow-on (owner Q6, 2026-12-28), the Watchlist card print
    a share count only when `pick_order.order_line` (MORNING) finds an order line (a size of at
    least one share, both band bounds, and the sizing's own price inside the band), so the
    preview and the subject flag follow each card's own decision. `is_pick` is kept for callers;
    both kinds of card now read the same rule."""
    sz = item.get("sizing") if isinstance(item, dict) else None
    sz = sz if isinstance(sz, dict) else {}
    if pick_order.order_line(sz, mode=pick_order.MORNING) is None:
        return None, None
    return (sz.get("shares") or None), (sz.get("total_cost") or None)


def buy_rows(top_pick, entries) -> "list[tuple]":
    """[(ticker, shares | None, dollars | None)] for the preview, in `buy_names` order. A
    missing or zero share count is None (the preview says '(no size)'); a share count also needs
    its buy line (`pick_order.order_line`: a finite band with the size's price inside it), for the
    top pick and the Watchlist cards alike, because a card prints none without one."""
    rows, seen = [], set()
    items = ([(top_pick, True)] if isinstance(top_pick, dict) else []) \
        + [(e, False) for e in (entries or [])]
    for item, is_pick in items:
        t = _tk(item.get("ticker")) if isinstance(item, dict) else ""
        if t and t not in seen:
            seen.add(t)
            sh, cost = _share_cost(item, is_pick)
            rows.append((t, sh, cost if sh else None))
    return rows


def sizes_shown(top_pick, entries) -> bool:
    """True when any emailed card prints a positive share count (see `buy_rows`: the pick
    needs its buy line too); False on a leverage-held / exhausted day, where the subject
    says 'no sizes'."""
    return any(sh for _t, sh, _c in buy_rows(top_pick, entries))


def new_tags(at, new_names) -> "dict[str, str] | None":
    """{TICKER: 'NEW SINCE 9:45 AM'} for the renderer, or None without a time or names."""
    names = [n for n in (new_names or []) if n]
    return {n: f"NEW SINCE {at}" for n in names} if at and names else None


def _dedupe(tickers) -> "list[str]":
    return [t for t in dict.fromkeys(str(x or "").strip() for x in (tickers or [])) if t]


_UNBOUGHT = (watchlist_card_call.KIND_NOT_TODAY, watchlist_card_call.KIND_NO_DECISION)


def _kind_map(kinds) -> dict:
    """{TICKER: kind} from `watchlist_card_call.kinds` (anything else is empty: every name a buy)."""
    if not isinstance(kinds, dict):
        return {}
    return {_tk(t): k for t, k in kinds.items() if _tk(t)}


def subject(sell_tickers, buy_tickers, *, sizes_shown: bool, watchlist_unchecked: bool,
            new_names, watchlist_not_shown: bool = False,
            watch_tickers=(), kinds=None) -> "str | None":
    """'DRISHTA · Sell KO, DELL · Buy LIN, HUBB +1 more · no sizes · Watchlist not checked
    · new: ROK'. Sells first, then buys; the first four names are shown, consecutive names
    with the same verb are joined, and a longer list ends '+N more'. Suffixes in this
    order: 'no sizes' (no emailed card carries a size), 'Watchlist not checked', 'new: A, B'
    (two names, then ' +N'). `watchlist_not_shown` (the render-crash fallback) words the
    Watchlist suffix 'Watchlist not shown' instead. `watch_tickers` (B1, `watch_tickers` of the
    exit box) get the verb 'Watch', between the sells and the buys, and count toward the four
    names. None when there is no buy.
    `kinds` ({TICKER: kind} from `email_day_call.subject_kinds`: the top pick's own call plus
    `watchlist_card_call.kinds`; EmailUnsizedReadyOpenNow Q2 = A', HeldDayEmailBuyWords): only the names
    it lists as "not_today" / "no_decision" leave the 'Buy' group, for 'Not buying LIN' and 'No decision
    on XYZ' (in that order, after the buys, under the same four-name cap), so the subject never says
    'Buy' above a part that says it is not a buy, and never says 'Not buying' for a name the card calls
    no decision. A name missing from `kinds` stays in 'Buy'. 'no sizes' reads over the 'Buy' group
    only (a non-buy never carries a size), and an email whose only names are non-buys still has a
    subject."""
    sells, buys = _dedupe(sell_tickers), _dedupe(buy_tickers)
    if not buys:
        return None
    watches = [t for t in _dedupe(watch_tickers) if t not in sells]
    km = _kind_map(kinds)
    buy_group = [t for t in buys if km.get(_tk(t)) not in _UNBOUGHT]
    not_buying = [t for t in buys if km.get(_tk(t)) == watchlist_card_call.KIND_NOT_TODAY]
    no_decision = [t for t in buys if km.get(_tk(t)) == watchlist_card_call.KIND_NO_DECISION]
    names = ([("Sell", t) for t in sells] + [("Watch", t) for t in watches]
             + [("Buy", t) for t in buy_group] + [("Not buying", t) for t in not_buying]
             + [("No decision on", t) for t in no_decision])
    shown = names[:_SUBJECT_NAMES]
    groups: "list[list]" = []        # [verb, [tickers]] in order
    for verb, t in shown:
        if groups and groups[-1][0] == verb:
            groups[-1][1].append(t)
        else:
            groups.append([verb, [t]])
    text = " · ".join(f"{verb} {', '.join(ts)}" for verb, ts in groups)
    if len(names) > _SUBJECT_NAMES:
        text += f" +{len(names) - _SUBJECT_NAMES} more"
    out = _PREFIX + text
    if buy_group and not sizes_shown:
        out += " · no sizes"
    if watchlist_unchecked:
        out += " · Watchlist not shown" if watchlist_not_shown else " · Watchlist not checked"
    new = _dedupe(new_names)
    if new:
        out += " · new: " + ", ".join(new[:_SUBJECT_NEW])
        if len(new) > _SUBJECT_NEW:
            out += f" +{len(new) - _SUBJECT_NEW}"
    return out


def preview(sell_tickers, buys, *, watchlist_unchecked: bool, new_since_at,
            new_names, watchlist_not_shown: bool = False, watch_tickers=(),
            kinds=None) -> str:
    """The hidden inbox-preview line, parts joined with ' · ': 'Watchlist not checked this
    run', 'New since 9:45 AM: ROK', 'Sell KO, DELL first', then up to four buys ('LIN 9 sh
    (~$1,593)', 'LIN 9 sh' without dollars, 'LIN (no size)' without shares) and '+N more'.
    `buys` = [(ticker, shares | None, dollars | None)]. `watchlist_not_shown` (the render-crash
    fallback) leads with 'Watchlist names not shown this run' instead. Cut at 140
    characters, ending '…'. `watch_tickers` (B1) add 'Watch DELL' after the 'Sell ... first' part.
    `kinds` (as in `subject`): a name with no size reads 'XYZ (not a buy)' or 'XYZ (no decision)' when
    its card says so, 'XYZ (no size)' otherwise."""
    parts: "list[str]" = []
    if watchlist_unchecked:
        parts.append("Watchlist names not shown this run" if watchlist_not_shown
                     else "Watchlist not checked this run")
    new = _dedupe(new_names)
    if new and new_since_at:
        parts.append(f"New since {new_since_at}: " + ", ".join(new))
    sells = _dedupe(sell_tickers)
    if sells:
        parts.append("Sell " + ", ".join(sells) + " first")
    watches = [t for t in _dedupe(watch_tickers) if t not in sells]
    if watches:
        parts.append("Watch " + ", ".join(watches))
    rows = list(buys or [])
    km = _kind_map(kinds)
    _no_size = {watchlist_card_call.KIND_NOT_TODAY: "not a buy",
                watchlist_card_call.KIND_NO_DECISION: "no decision"}
    for t, sh, dollars in rows[:_PREVIEW_BUYS]:
        if sh:
            txt = f"{t} {int(sh)} sh"
            if dollars:
                txt += f" (~${float(dollars):,.0f})"
        else:
            txt = f"{t} ({_no_size.get(km.get(_tk(t)), 'no size')})"
        parts.append(txt)
    if len(rows) > _PREVIEW_BUYS:
        parts.append(f"+{len(rows) - _PREVIEW_BUYS} more")
    text = " · ".join(parts)
    if len(text) > _PREVIEW_MAX:
        text = text[:_PREVIEW_MAX - 1] + "…"
    return text


def unsized_buy_call(n) -> "str | None":
    """The Q-D sentence for `n` listed buys that carry no size here: None for 0, UNSIZED_BUY_ONE
    for 1, UNSIZED_BUY_EACH for 2 or more (an unreadable count says nothing)."""
    try:
        n = int(n)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    return UNSIZED_BUY_ONE if n == 1 else UNSIZED_BUY_EACH


def watchlist_order(items, asset_types, tier) -> list:
    """C5b: a NEW list of the emailed Watchlist items (the engine's entry dicts, or Still Ready
    {"ticker", "score"} dicts / bare tickers) in 🏠 Home's lane order: the budget's own key
    (`watchlist_lane.lane_sort_key`: tier, ETFs last, higher score first, a missing score last,
    then ticker), so the email LISTS names in the order Home's Watchlist lane does. Display
    order only: the cron's budget re-sorts by its own key (`daily_budget.allocate`), so this order
    moves no size.
    `asset_types` is the run payload's {ticker: asset type} map (None -> {}); `tier` is
    `watchlist_lane.TIER_LOCKED` for entries and `TIER_STILL_READY` for the Still Ready line.
    The input is never mutated and this never raises (on an error: `list(items)`)."""
    try:
        seq = list(items or [])
    except Exception:
        return []
    try:
        types = asset_types if isinstance(asset_types, dict) else {}

        def _key(it):
            card = it if isinstance(it, dict) else {}
            tk = _tk(card.get("ticker") if isinstance(it, dict) else it)
            return watchlist_lane.lane_sort_key(
                tk, card.get("score"), watchlist_lane.card_is_etf(card, types.get(tk)), tier)

        return sorted(seq, key=_key)
    except Exception:
        return list(seq)


def still_ready_parts(still_ready, tail=None) -> "tuple[str, str, str] | None":
    """(lead, names, tail) of the Still Ready line, so a renderer can style the names:
    ('Still Ready since yesterday: ', 'ETN, MU', ". Each is a buy; no size in this email: 🏠 Grow
    Today states its size, or why it has none."). Up to eight names, then ', +N more' inside
    `names`; the tail is the Q-D call for the unique-name count (`unsized_buy_call`), or `tail` when
    the caller gives one (HeldDayEmailBuyWords: `email_day_call.still_ready_tail`, the day's "not a buy
    at 9:45 AM" / "no decision"; None keeps the Q-D tail). None for [] and for None (None means "could
    not be checked": the unchecked box says it, never a second line here). Accepts the engine's
    {"ticker", "score"} dicts or bare tickers."""
    if not still_ready:
        return None
    names = [t for t in dict.fromkeys(
        _tk(r.get("ticker") if isinstance(r, dict) else r) for r in still_ready) if t]
    if not names:
        return None
    text = ", ".join(names[:_STILL_READY_MAX])
    if len(names) > _STILL_READY_MAX:
        text += f", +{len(names) - _STILL_READY_MAX} more"
    return ("Still Ready since yesterday: ", text,
            tail if isinstance(tail, str) and tail else ". " + unsized_buy_call(len(names)))


def still_ready_line(still_ready) -> "str | None":
    """'Still Ready since yesterday: ETN, MU. Each is a buy; no size in this email: ...' Up to
    eight names, then ', +N more' before the '. '. None for [] and for None (see
    `still_ready_parts`)."""
    parts = still_ready_parts(still_ready)
    return None if parts is None else "".join(parts)


def unchecked_box(state, names=None, budget_counts: bool = False) -> "tuple[str, str] | None":
    """(title, body) of the amber box when the Watchlist part could not be checked (or, for
    'render_crashed', could not be shown), else None ('ok', None and any unknown state say
    nothing). 'render_crashed' is passed only by the cron's render-crash fallback: `names`
    are the dropped Watchlist tickers and `budget_counts` says today's budget still counts
    their sizes. The other states ignore both."""
    if state == "render_crashed":
        shown = list(dict.fromkeys(t for t in (_tk(n) for n in (names or [])) if t))
        listed = f" ({', '.join(shown)})" if shown else ""
        return _SHOWN_TITLE, (
            f"The 📋 Watchlist part of this email failed to build, so its names{listed} "
            "aren't shown here"
            + (", although today's budget counts their sizes" if budget_counts else "")
            + ". " + _GROW_STATES_CALL)
    if state in ("crashed", "db_unavailable"):
        return _UNCHECKED_TITLE, _UNCHECKED_FAILED
    if state == "held_unreadable":
        return _UNCHECKED_TITLE, _UNCHECKED_HELD_UNREADABLE
    if state == "transitions_unchecked":
        return _UNCHECKED_TITLE, _UNCHECKED_TRANSITIONS
    if state == "grow_unread":
        return _UNCHECKED_TITLE, _UNCHECKED_GROW_UNREAD
    return None


def leave_out_grow_held(items, gate) -> "tuple[list, list[str]]":
    """(kept, left_tickers): the emailed Watchlist items 🏠 Grow Today does not hold (C5a). `gate` is
    `watchlist_lane.email_gate(grow)` as plain data (no import, so no cycle). state "ok" drops the
    items whose upper-cased ticker is in `gate["vetoes"]`; "held" (a Grow day hold), "unread" and
    any malformed gate keep nothing and leave every ticker out: fail closed, the same call Home's
    lane makes, so the email never sizes a name Home then withdraws. The input is never mutated and
    this never raises (on an error: ([], every ticker))."""
    def _item_tk(it) -> str:
        # the engine's {"ticker", "score"} dicts, or a bare ticker (Still Ready accepts both)
        return _tk(it.get("ticker") if isinstance(it, dict) else it)

    try:
        seq = list(items or [])
    except Exception:
        return [], []
    try:
        state = gate.get("state") if isinstance(gate, dict) else None
        vetoes = gate.get("vetoes") if isinstance(gate, dict) else None
        if state == "ok" and isinstance(vetoes, (set, frozenset)):
            held = {_tk(v) for v in vetoes}
            kept, left = [], []
            for it in seq:
                (left if _item_tk(it) in held else kept).append(it)
        else:
            kept, left = [], seq
        return kept, [t for t in dict.fromkeys(_item_tk(it) for it in left) if t]
    except Exception:
        try:
            return [], [t for t in dict.fromkeys(_item_tk(it) for it in seq) if t]
        except Exception:
            return [], []


def watchlist_state(wle_payload, crashed: bool) -> str:
    """How the Watchlist compute ended: 'crashed' (it raised, or `crashed`), 'db_unavailable'
    (the watchlist / holdings read failed), 'held_unreadable' (a holdings row has no readable
    ticker, so every name is held: WatchlistHeldSetIgnoresBroker), 'transitions_unchecked' (it ran
    but a check it needs -- yesterday's Ready list, today's sell calls, today's trades -- could not
    be read, so `still_ready` is None), else 'ok'. Never 'render_crashed': only the cron's
    render-crash fallback passes that state to `unchecked_box`.

    The general guard (v3.2 A1a): a payload whose `entries` is None with ANY non-None `reason` is
    never 'ok' -- an unknown reason reads 'crashed' (the amber "couldn't run" box), so a future reason
    fails closed instead of going silent. `entries` None with no reason keeps 'transitions_unchecked'
    (below); `entries` a list (checked, even empty) with a reason is unchanged."""
    if crashed:
        return "crashed"
    if isinstance(wle_payload, dict) and wle_payload.get("reason") == "db_unavailable":
        return "db_unavailable"
    if not isinstance(wle_payload, dict):
        return "crashed"
    if wle_payload.get("entries") is None and wle_payload.get("reason") is not None:
        return "held_unreadable" if wle_payload.get("reason") == "held_unreadable" else "crashed"
    # Only when it also left no entries: a still_ready that failed to build on its own
    # (headless_alert_engine wraps it) just means no Still Ready line -- the newly Ready
    # cards still show, under "ok", so a box never says "no name is listed" above cards.
    if (wle_payload.get("still_ready") is None and wle_payload.get("reason") is None
            and not wle_payload.get("entries")):
        return "transitions_unchecked"
    return "ok"


def encode_sent(names, at) -> str:
    """The JSON the first send of the day records in alert_state row 11's
    `last_fingerprint`: the buy names it carried and its ET clock time."""
    return json.dumps({"v": _SENT_VERSION, "names": sorted({_tk(n) for n in names if _tk(n)}),
                       "at": at}, sort_keys=True)


def new_since(sent_state, today_str, buy_names_now) -> "tuple[str | None, list[str]]":
    """(time, new names) for the NEW SINCE tag on a re-send: the buy names not in today's
    earlier send, in buy order, with that send's ET clock time. `sent_state` is
    `db.load_alert_state(row 11)`. (None, []) for no state, another day, malformed JSON,
    the wrong version, odd shapes, or nothing new -- the tag is a display aid, so a failed
    read means no tag, never a missing email."""
    try:
        if not isinstance(sent_state, dict) or sent_state.get("last_emailed_date") != today_str:
            return None, []
        raw = sent_state.get("last_fingerprint")
        if not isinstance(raw, str):
            return None, []
        doc = json.loads(raw)
        if not isinstance(doc, dict) or doc.get("v") != _SENT_VERSION:
            return None, []
        names, at = doc.get("names"), doc.get("at")
        if (not isinstance(names, list) or not all(isinstance(n, str) for n in names)
                or not isinstance(at, str) or not at):
            return None, []
        sent = {_tk(n) for n in names}
        new = [n for n in dict.fromkeys(_tk(n) for n in (buy_names_now or [])) if n and n not in sent]
        return (at, new) if new else (None, [])
    except Exception:
        return None, []


def fingerprint(top_pick, exit_alerts, exit_check_unavailable, new_ready) -> str:
    """Stable hash of the morning email: top ticker + composite + any EXIT/TRIM set + the
    exit-check state (+ the newly Ready Watchlist names). Re-fires when the top pick
    changes, the exit signals change, the exit check starts / stops failing, or a NEW
    Watchlist name appears; silent when only secondary picks shuffle or the Still Ready
    names change. With no pick the top part reads 'none:0.0'. A pick-only key (no new
    Watchlist names) is byte-identical to the pre-1c `_daily_action_fingerprint` hash.
    `new_ready` = the sorted, upper-cased newly Ready Watchlist tickers."""
    if isinstance(top_pick, dict):
        top_t = str(top_pick.get("ticker") or "").upper()
        top_c = round(float(top_pick.get("composite_score") or 0), 1)
        top = f"{top_t}:{top_c}"
    else:
        top = "none:0.0"
    exits = sorted(
        f"{str(a.get('ticker') or '').upper()}:{a.get('signal_type', '')}"
        for a in exit_alerts if a.get("ticker")
    )
    _check_state = "FAILED" if exit_check_unavailable else "OK"
    key = f"{top}|{_check_state}|" + "|".join(exits)
    ready = [t for t in (new_ready or []) if t]
    if ready:
        key += "|WL:" + ",".join(ready)
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]

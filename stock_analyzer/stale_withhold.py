"""A6 StaleAfterTradeShowsDecisions: what a page may still state after the book changed since 🏠 Home's last check (docs/plans/lane-b-design-risk-check.md §2).

Part 1 (pure core): `book_state` says whether Home's Brief memo is still the Brief for
today's book (CURRENT), was built before the book changed (CHANGED, with the touched and
sold names when they can be told), was not built today / not read (UNREAD) or could not be
checked (OFFLINE). `frame_current` says whether a page's own frame still matches the live
holdings. `CALL_SCOPE` / `call_scope` place each Act / review / hold call at the name level
(decided from that name's own data), the book level (depends on the whole book) or KEEP.
`precedence` orders the reasons a page withholds. `text` is the one wording source for
every withheld-decision sentence (OQ1, owner 2026-12-23).

Part 2 (C1b): filtered_brief / build_partial / PartialRead / name_sell / reduce_read /
blocks_add. `filtered_brief` keeps the calls that still stand after a trade and withholds the
rest; `build_partial` reads Act Today from that filtered Brief; `name_sell` / `reduce_read`
answer one ticker from it, and `blocks_add` says whether a read blocks an add.
  - OQ2 (owner 2026-12-23), the narrow sibling rule: a self-contained name-level sale on an
    untouched name stands even beside a withheld book-level card on that name. A card is
    withheld only when it points at a withheld card: an under-reduce TIGHTEN_ONLY with no
    standing full exit on its name, or a card that covers a book-rule trim (`covers_book`).
  - OQ4 (owner 2026-12-23): under a CHANGED book no ticker ever reads "none", no ADD is
    stated, and a kept partial sale reads as a floor ("at least N").

Part 3 (C2): the pure decisions behind app.py's wiring.
  - `live_book_sig`: the live holdings signature for `book_state`; None (never
    `holdings_signature(None)`) when the holdings are unloaded or their load failed.
  - `split_read`: the verified Act Today read {"view", "why", "book", "partial"}; the view is
    handed out only while the book is CURRENT (forced choice 3).
  - `return_page`: the page 🔄 Refresh from Home returns to, once Home's Brief is CURRENT.
  - `badge_unknown`: whether the 📡 Signals & Advice nav badge reads "?".

Part 4 (C4): 🧾 Summary and 🧑‍⚖️ The Judge (`summary_act`, `reduce_view`, `judge_row_text`,
`summary_row_rider`).
Part 5 (C5): 📡 Signals & Advice (`relay_input`, `signals_page`, `signals_head`, `book_leg`).
Part 6 (C6): 🥧 Portfolio Overview (`drill_sell`, `opp_reduce`, `rebalance_add`).
Part 7 (C7): 📈 Analysis and 🏠 Research (`analysis_read`): what a held name's page may relay
from Act Today and the Reduce/Exit cache after a trade.
Part 8 (C8): 🔔 Catalyst Pre-Earnings Playbook (`playbook_card`): which Playbook cards still
stand after a trade, from the verified Act Today read and whether the page's frame is live;
C8b: 🎯 My Edge (`orphan_add`), the 🔗 Risk Analysis sector card (`risk_sector_card`) and the
🧾 Summary Portfolio Thesis (`thesis_view`).
Part 9 (C9b): 📒 Trade Journal BUY confirm (`journal_buy_note`): which holds on the name still
stand after a trade (📋 Watchlist's held-today cache and Grow Today's per-ticker / whole-day holds).
Part 10 (C9a): 📋 Watchlist's sector-overlap caution (`watchlist_soft`, `watchlist_soft_line`): whether
Grow Today's sector set may still feed the card after a trade, and the line the card states when not.

Part 11 (C10a, C10b): the A4 relay modules (tuneup / risk card / single-name / signals card) read
their `unread` argument through `withheld_reason` and word it with `text`; `unread_reason` is what
app.py passes from a read; `tail` and the `_WHY_*` clauses are the one source `text`, `summary_act`
and `reduce_view` build from. C10b: 🧾 Summary's reduce/exit line (`summary_reduce_line`) and its
pointer cards' short reason (`summary_card_reason`) come from the same clauses.

Part 12 (C11a): the one page-top banner (`banner`, `DECISION_SURFACES`): what a page states, once, at
its top after the book changed, Home's rebuild or the post-trade refresh failed, or Home hasn't checked
today's holdings. A decision surface states the withheld decision; a figure surface states only that
its holdings are from before the last change; a caption line names the other stale caches
(`coord_freshness.decide_stale_banner`, the caption tier).

Part 13 (C11b): three small folds that ride with the banner: `judge_overall` (🧑‍⚖️ The Judge's overall line
after a trade), `HOME_OFFLINE_TEXT` (the one offline Act Today sentence Home states beside its 🔄 Refresh
Signals button) and `risk_sector_title` (the 🔗 Risk Analysis sector card's title when the card is withheld).

Pure: no Streamlit, no clock, no I/O. "Now" is passed in. Every function catches its own
exceptions and never raises; a failure reads as the cautious state (OFFLINE / BOOK / False).
"""
from __future__ import annotations

import dataclasses
import math
import numbers
from collections.abc import Mapping
from datetime import date, datetime
from zoneinfo import ZoneInfo

from stock_analyzer import (
    act_sell_cover, conditional_exit, coord_freshness, decision_bucket, home_currency,
    stop_breach_timing, trim_sizing,
)
from stock_analyzer.act_today_view import act_today_view as _act_today_view
from stock_analyzer.act_today_view import is_offline_brief
from stock_analyzer.coord_freshness import FRESH, STALE

ET = ZoneInfo("America/New_York")

CURRENT, CHANGED, UNREAD, OFFLINE = "current", "changed", "unread", "offline"
NAME, BOOK, KEEP = "name", "book", "keep"

_REDUCE_STATES = frozenset({"ready", "missing", "offline"})


def _result(state, touched=None, sold=None, built_at=None) -> dict:
    return {"state": state, "touched": touched, "sold": sold, "built_at": built_at}


def _is_real(v) -> bool:
    """A finite number that is not a bool (an unread share count is None in the sig)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    return math.isfinite(v)


def _et_date(today) -> date:
    """Today's ET calendar date. An aware datetime is converted to ET; a plain date is
    taken as is; anything else (including a naive datetime, which has no safe zone)
    raises ValueError."""
    if isinstance(today, datetime):
        if today.tzinfo is not None and today.utcoffset() is not None:
            return today.astimezone(ET).date()
        raise ValueError("a naive datetime has no safe zone")
    if isinstance(today, date):
        return today
    raise ValueError("today must be an aware datetime or a date")


def _names_and_sold(bsig: frozenset, live_sig: frozenset):
    """(touched, sold) names from the symmetric difference of two holdings signatures.
    Each element is (ticker, shares, cost, kind); shares may be None (unread)."""
    def _tick(el):
        return str(el[0]).strip().upper()

    touched = set()
    for el in bsig ^ live_sig:
        if isinstance(el, tuple) and len(el) > 0:
            touched.add(_tick(el))

    def _shares(sig, t):
        return [el[1] for el in sig
                if isinstance(el, tuple) and len(el) > 1 and _tick(el) == t]

    memo_names = {_tick(el) for el in bsig if isinstance(el, tuple) and len(el) > 0}
    live_names = {_tick(el) for el in live_sig if isinstance(el, tuple) and len(el) > 0}

    sold = set()
    for t in touched:
        if t in memo_names and t not in live_names:
            sold.add(t)
            continue
        if t in memo_names and t in live_names:
            m, l = _shares(bsig, t), _shares(live_sig, t)
            if m and l and all(_is_real(v) for v in m) and all(_is_real(v) for v in l):
                if sum(l) < sum(m):
                    sold.add(t)
    return frozenset(touched), frozenset(sold)


def book_state(*, memo, today, epoch, live_sig, reduce_state, reduce_freshness,
               brief_offline) -> dict:
    """The state of Home's Brief memo against today's book:
    {"state", "touched", "sold", "built_at"}.

    OFFLINE (checked first; touched / sold None): `brief_offline` or the reduce-calls
    cache offline or in a state this function does not know. UNREAD (touched / sold
    None): no memo, a memo from another ET day, or `live_sig` not loaded. Then OFFLINE
    again for today's memo whose bundle is missing, flagged offline, has no Brief or holds
    the offline stub (after the date check, so an earlier day's offline memo reads UNREAD
    and Refresh is offered). Then UNREAD for a reduce-calls cache never published (after
    the bundle check, so today's offline memo never offers Refresh). CURRENT: the memo's
    epoch (a real int, not a bool) and holdings signature match and the reduce calls are FRESH (touched / sold empty). Otherwise CHANGED:
    touched / sold are the names whose signature rows differ (a name only in the memo, or
    with fewer shares and every share count read, is sold; an unread share count is
    touched, never sold); they are None when the memo has no usable signature or the
    state is inconsistent (equal signature and epoch but stale reduce calls), meaning
    every name must be treated as touched. A sector / epoch bump with an equal signature
    touches nobody. `today` is an aware datetime (read as an ET date) or a date; a naive
    datetime reads OFFLINE. Never mutates `memo` or `live_sig`; never raises.

    Caller contract (C2): `live_sig` is `home_currency.holdings_signature` of the holdings
    AFTER the last write (a trade whose rebuild failed still changed the book), and None
    when the holdings are offline or unloaded, never `holdings_signature(None)` (that is
    an empty frozenset and would read every memo name as sold). Home must re-stamp
    `_reduce_calls` on a memo HIT as well as a MISS, or the withholding survives Refresh
    (freshness is epoch-only, `coord_freshness.classify`)."""
    try:
        if brief_offline or reduce_state == "offline" or reduce_state not in _REDUCE_STATES:
            return _result(OFFLINE, built_at=_built_at(memo))
        today_et = _et_date(today)
        built_at = _built_at(memo)
        if (not isinstance(memo, dict)
                or memo.get("date") != today_et.isoformat()
                or not isinstance(live_sig, frozenset)):
            return _result(UNREAD, built_at=built_at)
        # The memo's own offline flags are checked after the date: they describe that
        # build, so an earlier day's offline memo reads UNREAD (Refresh is offered).
        bundle = memo.get("bundle")
        if (not isinstance(bundle, dict)
                or bundle.get("_daily_brief_offline")
                or bundle.get("_daily_brief") is None
                or is_offline_brief(bundle.get("_daily_brief"))):
            return _result(OFFLINE, built_at=built_at)
        # After today's bundle check, so today's offline memo with no reduce cache reads
        # OFFLINE (no Refresh offered), never UNREAD (review C1a #2).
        if reduce_state == "missing":
            return _result(UNREAD, built_at=built_at)
        e = memo.get("epoch")
        epoch_ok = isinstance(e, int) and not isinstance(e, bool) and e == epoch
        bsig = memo.get("book_sig")
        if (epoch_ok and isinstance(bsig, frozenset) and bsig == live_sig
                and reduce_freshness == FRESH):
            return _result(CURRENT, frozenset(), frozenset(), built_at)
        if not isinstance(bsig, frozenset):
            return _result(CHANGED, built_at=built_at)
        if bsig == live_sig:
            if epoch_ok:
                return _result(CHANGED, built_at=built_at)
            return _result(CHANGED, frozenset(), frozenset(), built_at)
        touched, sold = _names_and_sold(bsig, live_sig)
        return _result(CHANGED, touched, sold, built_at)
    except Exception:
        return _result(OFFLINE)


def _built_at(memo):
    try:
        return memo.get("built_at") if isinstance(memo, dict) else None
    except Exception:
        return None


def frame_current(*, built_sig, live_pairs_sig, refresh_error, outage_at,
                  frame_ok) -> bool:
    """Is a page's own portfolio frame still the live holdings? True only when `frame_ok`
    is True, there is no refresh error and no outage stamp, a build signature was
    recorded and it equals `live_pairs_sig`. A None `built_sig` is False on purpose,
    unlike app.py's `_portfolio_snapshot_stale`, which fails open on it: a frame with no
    recorded build cannot be shown to match. Never raises (any exception is False)."""
    try:
        return bool(frame_ok is True
                    and refresh_error is None
                    and outage_at is None
                    and built_sig is not None
                    and built_sig == live_pairs_sig)
    except Exception:
        return False


# A name-level call is decided from that name's own data (its stop, its deterioration, its
# signal, its news, its pre-mortem). A book-level call depends on the whole book (weights,
# sector / group caps, risk-off, beta). The macro hold is kept.
CALL_SCOPE = {
    # keyed on the item's "kind"
    "act": {
        # name-level: decided from that name's own data
        "stop_breach": NAME,
        "deterioration_exit": NAME,
        "deterioration_trim": NAME,
        "sell_signal": NAME,
        "sell_signal_exit": NAME,
        "critical_news": NAME,
        "premortem_triggered": NAME,
        # the macro hold is kept
        "macro": KEEP,
        # book-level: depends on the whole book (weights, caps, risk-off, beta)
        "risk": BOOK,
        "risk_off_derisk": BOOK,
    },
    # keyed on item["action"]["type"]
    "review": {
        # name-level: decided from that name's own data
        "TIGHTEN_ONLY": NAME,
        "TRIM_AND_TIGHTEN": NAME,
        "DETERIORATION_WATCH": NAME,
        # WATCH is ONE type built by many producers: a weight / exposure "no trim" WATCH
        # (concentration sub-share, earnings-week, large-weak, macro exposure, a `covered_by`
        # WATCH) depends on the whole book. Only the WATCHes decided from the name's own
        # data are name-level, by `watch_kind` (`_NAME_WATCH_KINDS`, review C1a #1).
        "WATCH": BOOK,
        # book-level: depends on the whole book (weights, caps, risk-off, beta)
        "TRIM_TO_TARGET": BOOK,
        "PROTECTIVE_TRIM": BOOK,
        "REDUCE": BOOK,
        "PAIR_RISK": BOOK,
        "PAIR_RISK_WITHHELD": BOOK,
    },
    # keyed on the item's "kind"
    "hold": {
        # name-level: decided from that name's own data
        "fixed_trim_done": NAME,
        # book-level: depends on the whole book (risk-off)
        "risk_off_done": BOOK,
    },
}

# A folded trim whose size came from these rules is decided from the name's own data; any
# other reason (weak_large / earnings / concentration) is sized by a book rule.
_NAME_SIZED_REASONS = frozenset({"lock", "deterioration_floor"})

# The WATCHes decided from the name's own data: the negative-news WATCH (daily_briefing) and
# the stop-proximity awareness WATCH (stop_proximity.WATCH_KIND).
_NAME_WATCH_KINDS = frozenset({"news", "stop_proximity"})
# Marks of a review card sized or worded by a book rule; any of them keeps the card BOOK.
_BOOK_ITEM_MARKERS = ("from_exposure", "_u6_kind")


def call_scope(item, lane) -> str:
    """NAME, BOOK or KEEP for one call. An item that is not a dict, an unknown lane, a
    missing or unknown key (and, in the review lane, a non-dict `action`) reads BOOK: an
    unplaced call is treated as depending on the whole book. A NAME call carrying a
    `min_trim` is BOOK unless the `min_trim` is a dict whose `reason_key` is "lock" or
    "deterioration_floor": a fold whose size came from a book rule (weak_large /
    earnings / concentration) is book-sized. A WATCH is NAME only with an allow-listed
    `watch_kind`; a review card carrying `from_exposure`, `_u6_kind` or `covered_by` is BOOK;
    a NAME call with no subject ticker is BOOK. A NAME call (any lane) whose `covers_book` is
    truthy is BOOK: the C1c producers set `covers_book=True` on a card whose sale also covers
    a book-rule candidate (weak_large / earnings / concentration / macro), so a changed book
    can make that candidate larger than the stated sale. Never raises (an exception reads BOOK)."""
    try:
        if not isinstance(item, dict) or lane not in CALL_SCOPE:
            return BOOK
        action = None
        if lane == "review":
            action = item.get("action")
            if not isinstance(action, dict):
                return BOOK
            key = action.get("type")
        else:
            key = item.get("kind")
        scope = CALL_SCOPE[lane].get(key) if isinstance(key, str) else None
        if lane == "review" and key == "WATCH" and item.get("watch_kind") in _NAME_WATCH_KINDS:
            scope = NAME
        if scope is None:
            return BOOK
        if scope == NAME and lane == "review" and (
                any(item.get(k) is not None for k in _BOOK_ITEM_MARKERS)
                or action.get("covered_by")):
            return BOOK
        if scope == NAME and item.get("covers_book"):
            return BOOK
        if scope == NAME and not subject(item):
            # Its subject can never be in `touched`, so it may not stand on its own scope.
            return BOOK
        if scope == NAME and item.get("min_trim") is not None:
            mt = item.get("min_trim")
            if not isinstance(mt, dict) or mt.get("reason_key") not in _NAME_SIZED_REASONS:
                return BOOK
        return scope
    except Exception:
        return BOOK


def subject(item) -> str:
    """The ticker a call is about (`decision_bucket._ticker`: the item's ticker, else
    `action.trim_ticker`), stripped; "" for anything that is not a dict. Never raises."""
    try:
        return decision_bucket._ticker(item).strip() if isinstance(item, dict) else ""
    except Exception:
        return ""


def precedence(*, offline, book_state, aged):
    """The one reason a page withholds, most basic first: "offline", "unread", "changed",
    "aged", else None. `book_state` is a state string or the dict `book_state()` returns
    (its "state" is read); an unrecognised state reads "offline". 1b C3c's Scanner
    30-minute rule must call this, so a bundle that is both aged and on a changed book
    reads the book reason. Never raises (an exception reads "offline")."""
    try:
        state = book_state.get("state") if isinstance(book_state, dict) else book_state
        if offline or state == OFFLINE:
            return "offline"
        if state == UNREAD:
            return "unread"
        if state == CHANGED:
            return "changed"
        if state != CURRENT:
            return "offline"
        return "aged" if aged else None
    except Exception:
        return "offline"


# ═══════════════ the one wording source (OQ1, owner 2026-12-23) ═══════════════
# Every "No decision" a page states because the book changed after 🏠 Home's last check
# comes from here; the A4 relay modules point at it (C10). No `$`, `**`, `<` or `>`.
_HOME = "🏠 Home"
_INTELLIGENCE = "🧩 Intelligence"
_TAILS = {
    "page": "🔄 Refresh from Home.",            # a page that draws the one Refresh button
    "home": "It is re-checked on Home's next build.",
}
_NO_BUTTON_TAIL = "Open 🏠 Home."               # any surface with no button (dock, sidebar)
# The three reason clauses (A6 C10): `text` and the Summary helpers build from these.
_WHY_CHANGED = f"your holdings or sectors changed after {_HOME}'s last check"
_WHY_UNREAD = f"{_HOME} hasn't checked today's holdings yet"
_WHY_OFFLINE = "🏠 Act Today couldn't be built, so today's sales couldn't be checked"


def tail(surface) -> str:
    """The sentence ending a withheld-decision text for `surface` ("page", "home"; anything
    else, including a non-str, reads "Open 🏠 Home."). Never raises."""
    return _TAILS.get(surface, _NO_BUTTON_TAIL) if isinstance(surface, str) else _NO_BUTTON_TAIL


def _head(noun, ticker) -> str:
    t = str(ticker or "").strip().upper() if ticker is not None else ""
    if t:
        return f"No decision on {t}"
    n = str(noun or "").strip() if noun is not None else ""
    return f"No {n} decision" if n else "No decision"


def text(reason, *, noun=None, ticker=None, sold=False, surface="page",
         producer="home") -> str:
    """The withheld-decision sentence. `reason`: "changed" (the book changed after the
    producer's last check), "unread" (the producer hasn't checked today's holdings) or
    "offline" (Act Today couldn't be built; no refresh is offered). Any other reason
    reads "offline". `ticker` names the call ("No decision on T"), else `noun` ("No beta
    decision"). `sold` with a ticker on "changed": "T sold since 🏠 Home's last check".
    `surface`: "page" ends "🔄 Refresh from Home." (the page draws the button), "home"
    ends "It is re-checked on Home's next build.", anything else ends "Open 🏠 Home." (no
    button is drawn there, so none is named). `producer` other than "home" names that page
    and never offers the Home button. "offline" always names 🏠 Act Today: it is the
    Home-produced Act Today read that failed, whatever page states it. Never raises."""
    try:
        head = _head(noun, ticker)
        if reason not in ("changed", "unread"):
            return f"{head} today: {_WHY_OFFLINE}."
        if producer != "home":
            page = str(producer).strip()
            if page == _INTELLIGENCE:
                return (f"{head}: your holdings or sectors changed after {page}'s last "
                        f"factor read. Reload factor exposure on {page} to re-check.")
            if reason == "unread":
                return f"{head}: {page} hasn't checked today's holdings yet. Open {page} to re-check."
            return (f"{head}: your holdings or sectors changed after {page}'s last check. "
                    f"Open {page} to re-check.")
        end = tail(surface)
        if reason == "unread":
            return f"{head}: {_WHY_UNREAD}. {end}"
        t = str(ticker or "").strip().upper() if ticker is not None else ""
        if sold and t:
            return f"{head}: {t} sold since {_HOME}'s last check. {end}"
        return f"{head}: {_WHY_CHANGED}. {end}"
    except Exception:
        return f"No decision today: {_WHY_OFFLINE}."


# ═══════════════ Part 2 (C1b): which calls stand after a trade ═══════════════
_GAP_COL = "Gap to Stop (%)"
_ALTERNATES_KEY = "breach_alternates"


def _finite(v) -> bool:
    """A finite real number that is not a bool."""
    if isinstance(v, bool) or not isinstance(v, numbers.Real):
        return False
    try:
        return math.isfinite(float(v))
    except (TypeError, ValueError):
        return False


def _norm_names(names):
    """An upper-cased frozenset of names. None, a str / bytes value or anything that is not
    iterable returns None (every name touched / sold unknown), never a set of letters."""
    if names is None or isinstance(names, (str, bytes, bytearray)):
        return None
    try:
        return frozenset(str(x).strip().upper() for x in names)
    except TypeError:
        return None


def _norm_rows(frame_rows):
    """ticker -> row with upper-cased keys; None when `frame_rows` is not a Mapping (an
    unread frame, never an empty one)."""
    if not isinstance(frame_rows, Mapping):
        return None
    return {str(k).strip().upper(): v for k, v in frame_rows.items()}


def _wtext(subj: str, sold) -> str:
    if subj:
        return text("changed", ticker=subj, sold=(sold is not None and subj in sold))
    return text("changed")


def _item_kind(item, lane) -> str:
    """The kind a withheld entry reports: the Act kind, or the review action type, else ""."""
    if not isinstance(item, dict):
        return ""
    if lane == "act":
        k = item.get("kind")
    else:
        a = item.get("action")
        k = a.get("type") if isinstance(a, dict) else None
    return k if isinstance(k, str) else ""


def _withheld(item, lane, sold, *, was_sold=False) -> dict:
    subj = subject(item)
    txt = text("changed", ticker=subj, sold=True) if (was_sold and subj) else _wtext(subj, sold)
    return {"ticker": subj, "kind": _item_kind(item, lane), "text": txt}


def _redecide_breach(card, subj, rows, current):
    """A touched stop-breach card re-decided from the republished frame: (card_or_None,
    was_sold). A withheld card is None; `was_sold` forces the sold wording (the frame itself
    says no shares are left). A frame that is not current or not a mapping, or a name missing
    from it, withholds with the generic text: a held name can drop out of a frame on a price
    failure, so "sold" is said only when the book's sold set names it."""
    if current is not True or rows is None:
        return None, False
    row = rows.get(subj)
    if row is None:
        return None, False
    try:
        gap = row[_GAP_COL]
    except (KeyError, IndexError, TypeError):
        gap = None
    # `daily_briefing` fires a stop breach at gap <= 0, so 0 is the breach definition here,
    # not a threshold: a gap above 0 means the new frame no longer shows the breach.
    if not _finite(gap) or gap > 0:
        return None, False
    want = stop_breach_timing.directive(card.get("breach_timing"),
                                        trim_sizing.fmt_shares(card.get("shares")))
    if card.get("directive") != want:
        return None, False                      # rewritten by a fold or a cover tail
    shares = trim_sizing.exact_shares(row)
    if shares <= 0:
        return None, True
    out = dict(card)
    out["shares"] = shares
    out["directive"] = stop_breach_timing.directive(card.get("breach_timing"),
                                                    trim_sizing.fmt_shares(shares))
    return out, False


def _filter_lists(act, review, touched, sold, rows, current):
    """Pass 1 (the book rule per call) and pass 2 (the narrow sibling rule) over one pair of
    lists: (kept_act, kept_review, withheld)."""
    kept = {"act": [], "review": []}
    withheld: list = []

    def _is_touched(t):
        return touched is None or t in touched

    for lane, items in (("act", act), ("review", review)):
        for it in items:
            if not isinstance(it, dict):
                withheld.append(_withheld(it, lane, sold))
                continue
            subj = subject(it)
            scope = call_scope(it, lane)
            if scope == KEEP or (scope == NAME and not _is_touched(subj)):
                kept[lane].append(it)
            elif scope == NAME and lane == "act" and it.get("kind") == "stop_breach":
                new, was_sold = _redecide_breach(it, subj, rows, current)
                if new is None:
                    withheld.append(_withheld(it, lane, sold, was_sold=was_sold))
                else:
                    kept[lane].append(new)
            else:
                withheld.append(_withheld(it, lane, sold))

    # Pass 2: an under-reduce TIGHTEN_ONLY points at a reducer; it stands only beside a
    # standing full exit on its name (a conditional stop breach is never one).
    exits = set()
    for it in kept["act"]:
        s = subject(it)
        if s and act_sell_cover.item_covers(it).get(s, {}).get("exit") is True:
            exits.add(s)
    review_kept = []
    for it in kept["review"]:
        a = it.get("action") if isinstance(it, dict) else None
        if (isinstance(a, dict) and a.get("type") == "TIGHTEN_ONLY" and a.get("under_reduce")
                and subject(it) not in exits):
            withheld.append(_withheld(it, "review", sold))
        else:
            review_kept.append(it)
    return kept["act"], review_kept, withheld


def _as_list(v):
    """None reads []; a list stays; anything else is None (the caller fails closed)."""
    if v is None:
        return []
    return v if isinstance(v, list) else None


def filtered_brief(brief, book, *, frame_rows, frame_current):
    """(brief_or_None, withheld_or_None): the Brief with only the calls that still stand
    after the book changed, and the calls that were withheld.

    CURRENT returns (brief, []), the SAME object. Any state other than CURRENT / CHANGED, a
    non-dict book or brief, an `act_today` / `review_list` that is present but not a list
    (None reads []), or any exception returns (None, None): nothing can be said.

    CHANGED, per call (lane "act" for `act_today`, "review" for `review_list`): a KEEP call
    stands; a BOOK call is withheld; a NAME call stands when its name is untouched
    (`book["touched"]` None means every name is touched) and is withheld when touched, except
    a touched Act `stop_breach`, which is re-decided from `frame_rows` (ticker -> port_df row;
    keys upper-cased): it stands, re-sized to the live share count, only when `frame_current`
    is True, the frame has the name with a finite "Gap to Stop (%)" and its directive is still
    the plain `stop_breach_timing.directive` text (a fold or cover tail rewrote it otherwise);
    a name missing from the frame is withheld with the generic text ("sold" only when the
    book's sold set names it), and one with no shares left is withheld as sold. A gap above 0
    (no longer in breach) is withheld too. Then the narrow
    sibling rule (OQ2): an under-reduce TIGHTEN_ONLY (`action["under_reduce"]` truthy) is
    withheld unless a kept Act item on its name is a full exit.

    `breach_alternates`, when present, is rebuilt: entries for touched names (all of them when
    `touched` is None) and non-dict entries are dropped, the rest filtered the same way. The
    alternates DO reach the page: `act_today_view` -> `breach_recovery.augment` restores them
    when a kept breach recovers mid-render, so a name's dropped entry reads unchecked there. An
    entry whose "act" / "review" are not both lists of dicts is kept unchanged (never coerced
    to empty), so it still reads unchecked. Alternates dropped or filtered here are NOT in
    `withheld`. A non-dict value becomes {}.
    Each withheld entry is {"ticker", "kind", "text"} (`text("changed", ...)`).

    The result is a NEW dict: every other key passes through unchanged and `act_today`,
    `review_list` and `breach_alternates` are new lists. The act_today view and
    `breach_recovery.augment` read only these three keys, so the Home-only keys (done lines,
    hold items) pass through; Home rebuilds them itself. Never mutates its inputs."""
    try:
        if not isinstance(book, dict) or not isinstance(brief, dict):
            return None, None
        state = book.get("state")
        if state == CURRENT:
            return brief, []
        if state != CHANGED:
            return None, None
        act = _as_list(brief.get("act_today"))
        review = _as_list(brief.get("review_list"))
        if act is None or review is None:
            return None, None
        touched = _norm_names(book.get("touched"))
        sold = _norm_names(book.get("sold"))
        rows = _norm_rows(frame_rows)
        kept_act, kept_review, withheld = _filter_lists(
            act, review, touched, sold, rows, frame_current)
        out = dict(brief)
        out["act_today"] = kept_act
        out["review_list"] = kept_review
        if _ALTERNATES_KEY in brief:
            alts = brief.get(_ALTERNATES_KEY)
            new_alts: dict = {}
            if isinstance(alts, dict):
                for k, v in alts.items():
                    if not isinstance(v, dict):
                        continue
                    if touched is None or str(k).strip().upper() in touched:
                        continue
                    a_list, r_list = v.get("act"), v.get("review")
                    if not (isinstance(a_list, list) and isinstance(r_list, list)
                            and all(isinstance(x, dict) for x in a_list)
                            and all(isinstance(x, dict) for x in r_list)):
                        # malformed: keep it so `breach_recovery` still reads it unchecked
                        new_alts[k] = dict(v)
                        continue
                    ka, kr, _ = _filter_lists(a_list, r_list, touched, sold, rows,
                                              frame_current)
                    nv = dict(v)
                    nv["act"], nv["review"] = ka, kr
                    new_alts[k] = nv
            out[_ALTERNATES_KEY] = new_alts
        return out, withheld
    except Exception:
        return None, None


@dataclasses.dataclass(frozen=True)
class PartialRead:
    """Act Today read from the filtered Brief of a CHANGED book: `kept` (the act_today_view
    of the filtered Brief), `withheld` (tuple of the withheld entries), `n_kept` (the view's
    `n_active`, 0 when that is not an int), `n_withheld` and `book` (the book state dict).

    It is NOT a dict on purpose: `act_sell_cover.view_sell_cover` treats any dict not marked
    "offline" as a checked view, so a partial read handed out as a view would read a withheld
    name as "not sold" (fail open). Read it only through `name_sell` / `reduce_read`."""
    kept: dict
    withheld: tuple
    n_kept: int
    n_withheld: int
    book: dict


def build_partial(brief, book, *, frame_rows, frame_current, view_kwargs):
    """A `PartialRead` for a CHANGED book, else None (CURRENT / UNREAD / OFFLINE need none,
    and an unfilterable Brief, an offline view or any exception, including a bad
    `view_kwargs` key, reads None). `view_kwargs` are the `act_today_view` arguments other
    than `daily_brief` / `brief_offline` (port_df_enriched, live_prices, margin_pct, now)."""
    try:
        if not isinstance(book, dict) or book.get("state") != CHANGED:
            return None
        filtered, withheld = filtered_brief(brief, book, frame_rows=frame_rows,
                                            frame_current=frame_current)
        if filtered is None or withheld is None:
            return None
        kept = _act_today_view(daily_brief=filtered, brief_offline=False, **view_kwargs)
        if not isinstance(kept, dict) or kept.get("state") == "offline":
            return None
        n = kept.get("n_active")
        n_kept = n if isinstance(n, int) and not isinstance(n, bool) else 0
        return PartialRead(kept=kept, withheld=tuple(withheld), n_kept=n_kept,
                           n_withheld=len(withheld), book=dict(book))
    except Exception:
        return None


def _answer(state, entry=None, txt=None, refresh=False) -> dict:
    return {"state": state, "entry": entry, "text": txt, "refresh": refresh}


def _offline_answer() -> dict:
    return _answer("offline", txt=text("offline"))


def _unread_answer(t) -> dict:
    return _answer("unread", txt=text("unread", ticker=t or None), refresh=True)


def _withheld_answer(t, sold) -> dict:
    return _answer("withheld",
                   txt=text("changed", ticker=t or None, sold=bool(t and sold is not None
                                                                   and t in sold)),
                   refresh=True)


def _norm_t(ticker) -> str:
    return str(ticker).strip().upper() if ticker is not None else ""


def name_sell(read, ticker) -> dict:
    """What today's Act Today says about selling one name: {"state", "entry", "text",
    "refresh"}. `read` is {"view", "book", "partial"} (the verified Act Today read);
    `ticker` is stripped and upper-cased.

    "offline": a bad read, an unknown book state, OFFLINE, or a CURRENT view that is offline.
    "unread": UNREAD (refresh True). CURRENT: "sells" with the cover entry
    (`act_sell_cover.cover_for` over `view_sell_cover(view)`) or "none". CHANGED (OQ4: never
    "none"): "withheld" (refresh True) unless `partial` is a `PartialRead` built on this book (its
    book's touched set equals the read book's), the name is non-empty and the partial read's
    cover has an entry for it. A touched name stands only as a full exit (the re-decided stop
    breach `filtered_brief` keeps; a conditional "watch the close" breach is never one),
    anything else on it is withheld. On an untouched name a full exit is "sells" as is; a partial sale is "sells" with `floor` True, refresh True and a text "Act
    Today sells at least N shares of T; the rest of today's call on T: No decision." (the
    count is a floor, and the rest is undecided). Never raises (an exception reads offline)."""
    try:
        if not isinstance(read, dict) or not isinstance(read.get("book"), dict):
            return _offline_answer()
        book = read["book"]
        state = book.get("state")
        t = _norm_t(ticker)
        if state == OFFLINE:
            return _offline_answer()
        if state == UNREAD:
            return _unread_answer(t)
        if state == CURRENT:
            cover = act_sell_cover.view_sell_cover(read.get("view"))
            if cover is None:
                return _offline_answer()
            entry = act_sell_cover.cover_for(cover, t)
            if entry is not None:
                return _answer("sells", entry=entry)
            return _answer("none")
        if state != CHANGED:
            return _offline_answer()
        sold = _norm_names(book.get("sold"))
        touched = _norm_names(book.get("touched"))
        partial = read.get("partial")
        if not isinstance(partial, PartialRead) or not t or not isinstance(partial.book, dict):
            return _withheld_answer(t, sold)
        # The partial read must have been built on this book (None == None counts as equal).
        p_touched = _norm_names(partial.book.get("touched"))
        if p_touched != touched:
            return _withheld_answer(t, sold)
        cover = act_sell_cover.view_sell_cover(partial.kept)
        entry = act_sell_cover.cover_for(cover, t) if cover is not None else None
        if entry is None:
            return _withheld_answer(t, sold)
        if p_touched is None or t in p_touched:
            # A touched name's only kept card is a re-decided stop breach (pass 1 withholds
            # every other touched NAME card): a full exit stands, anything else is withheld.
            if entry.get("exit") is True:
                return _answer("sells", entry=dict(entry))
            return _withheld_answer(t, sold)
        if entry.get("exit") is True:
            return _answer("sells", entry=dict(entry))
        n = act_sell_cover.valid_shares(entry.get("shares"))
        if n is not None:
            txt = (f"🏠 Act Today sells at least {trim_sizing.fmt_shares(n)} "
                   f"{'share' if n == 1 else 'shares'} of {t}; the rest of today's call on "
                   f"{t}: No decision. {_TAILS['page']}")
        else:
            txt = (f"🏠 Act Today sells part of {t}; the rest of today's call on {t}: "
                   f"No decision. {_TAILS['page']}")
        return _answer("sells", entry={**entry, "floor": True}, txt=txt, refresh=True)
    except Exception:
        return _offline_answer()


def _reduce_kind(entry) -> str:
    """"hold" for a hold item (`CALL_SCOPE["hold"]` kind), else "call" (any other entry)."""
    if isinstance(entry, dict) and entry.get("kind") in CALL_SCOPE["hold"]:
        return "hold"
    return "call"


def reduce_read(reduce_calls, book, ticker) -> dict:
    """What the `_reduce_calls` cache ({TICKER: item}; None = offline) says about one name:
    {"state", "entry", "text", "refresh"}. Keys and `ticker` are upper-cased.

    "offline": the book is not a dict / unknown / OFFLINE, or `reduce_calls` is not a dict.
    "unread": UNREAD. CURRENT: "call" or "hold" with the entry (a hold item is one whose
    kind is in `CALL_SCOPE["hold"]`; a non-dict entry reads "call"), or "none". CHANGED (OQ4:
    never "none"): the entry stands, with its state, only when the name is non-empty and
    untouched and its call is NAME-level (`call_scope`, lane "hold" for a hold kind, "act"
    for an item with a "kind", else "review"); anything else is "withheld" (refresh True).
    An exception reads "withheld" on a CHANGED book, else "offline"."""
    t = _norm_t(ticker)
    try:
        if not isinstance(book, dict) or book.get("state") not in (CURRENT, CHANGED, UNREAD,
                                                                   OFFLINE):
            return _offline_answer()
        state = book.get("state")
        if state == OFFLINE or not isinstance(reduce_calls, dict):
            return _offline_answer()
        if state == UNREAD:
            return _unread_answer(t)
        calls = {str(k).strip().upper(): v for k, v in reduce_calls.items()}
        entry = calls.get(t) if t else None
        if state == CURRENT:
            if t and t in calls:
                return _answer(_reduce_kind(entry), entry=entry)
            return _answer("none")
        sold = _norm_names(book.get("sold"))
        touched = _norm_names(book.get("touched"))
        if t and t in calls and touched is not None and t not in touched:
            if isinstance(entry, dict):
                kind = entry.get("kind")
                lane = "hold" if kind in CALL_SCOPE["hold"] else ("act" if "kind" in entry
                                                                    else "review")
                if call_scope(entry, lane) == NAME:
                    return _answer(_reduce_kind(entry), entry=entry)
        return _withheld_answer(t, sold)
    except Exception:
        try:
            if isinstance(book, dict) and book.get("state") == CHANGED:
                return _withheld_answer(t, None)
        except Exception:
            pass
        return _offline_answer()


def blocks_add(r) -> bool:
    """Does a `reduce_read` / `name_sell` answer block an ADD? False only for a dict whose
    state is "none" (checked and clean); True for everything else, including a non-dict."""
    try:
        return not (isinstance(r, dict) and r.get("state") == "none")
    except Exception:
        return True


# ═══════════════ Part 3 (C2): the pure decisions behind app.py's wiring ═══════════════
_BOOK_STATES = frozenset({CURRENT, CHANGED, UNREAD, OFFLINE})


def holdings_unread(fail_rec) -> bool:
    """Is the holdings read unread, given the `_db_load_failure` record? True for a dict
    whose scope is "holdings" and for a dict with no / an unknown scope, and for any other
    truthy non-dict (fail closed: an unknown shape is unread). False for None / falsy and
    for scope "partial" (the watchlist or the trades failed, db.py `load_failure_record`;
    the holdings were read). Never raises."""
    try:
        if isinstance(fail_rec, dict):
            return fail_rec.get("scope") != "partial"
        return bool(fail_rec)
    except Exception:
        return True


def live_book_sig(rows, *, load_failed):
    """The live holdings signature `book_state` compares against: `home_currency.
    holdings_signature(rows)`, or None. None when `load_failed` is truthy or `rows` is not a
    list (None, a str, a number, a DataFrame): the holdings are unloaded or unreadable, and
    app.py must never call `holdings_signature(None)`, which is an empty frozenset and reads
    every memo name as sold. An empty list is a real empty book (frozenset()). Never raises."""
    try:
        if load_failed or not isinstance(rows, list):
            return None
        return home_currency.holdings_signature(rows)
    except Exception:
        return None


def split_read(verified_view, why, book, partial) -> dict:
    """The verified Act Today read {"view", "why", "book", "partial"} (forced choice 3: a
    partial read is never handed out as a view). `view` is `verified_view` only while the book
    is CURRENT; every other state reads view None, so every reader of `["view"]` (the cover
    maps built from it by `act_sell_cover.view_sell_cover`, the beta card) reads "not verified"
    whenever the book is not current. CURRENT with no verified view keeps the legacy
    `why` ("offline" when none was given: fail closed). CHANGED: why "stale" and the
    `partial`; UNREAD: why "stale", no partial; OFFLINE, or a `book` that is not a dict with a
    known state: why "offline", no partial, and the book reads {"state": OFFLINE, ...}. A valid
    `book` is returned as given. Never raises."""
    try:
        if not isinstance(book, dict) or book.get("state") not in _BOOK_STATES:
            return {"view": None, "why": "offline", "partial": None,
                    "book": _result(OFFLINE)}
        state = book.get("state")
        if state == CURRENT:
            if verified_view is not None:
                return {"view": verified_view, "why": None, "book": book, "partial": None}
            return {"view": None, "why": why or "offline", "book": book, "partial": None}
        if state == CHANGED:
            return {"view": None, "why": "stale", "book": book, "partial": partial}
        if state == UNREAD:
            return {"view": None, "why": "stale", "book": book, "partial": None}
        return {"view": None, "why": "offline", "book": book, "partial": None}
    except Exception:
        return {"view": None, "why": "offline", "partial": None, "book": _result(OFFLINE)}


def return_page(saved, book, *, brief_offline, valid_pages):
    """The page to go back to after 🔄 Refresh from Home: `saved` (the page the owner came
    from) only when it is a non-empty str, not 🏠 Home, in `valid_pages` (a set, frozenset,
    list or tuple, never a str), `book` is a dict whose state is CURRENT and `brief_offline`
    is falsy. Anything else (including an exception) is None: the owner stays on Home, which
    says why. Never raises."""
    try:
        if not isinstance(valid_pages, (set, frozenset, list, tuple)):
            return None
        if (not isinstance(saved, str) or not saved or saved == _HOME
                or saved not in valid_pages):
            return None
        if not isinstance(book, dict) or book.get("state") != CURRENT:
            return None
        if brief_offline:
            return None
        return saved
    except Exception:
        return None


def badge_unknown(danger_raw, warning_raw, danger_freshness, warning_freshness) -> bool:
    """Does the 📡 Signals & Advice nav badge read "?" (SidebarBadgeStaleAfterTrade)? False
    only when both counts were read (not None) and both caches classify FRESH for the current
    book; a count from before a trade reads "?" until Home rebuilds. Never raises (an
    exception reads True)."""
    try:
        return not (danger_raw is not None and warning_raw is not None
                    and danger_freshness == FRESH and warning_freshness == FRESH)
    except Exception:
        return True


# ═══════════════ Part 4 (C4): 🧾 Summary and 🧑‍⚖️ The Judge ═══════════════
def _summary_offline() -> dict:
    return {"mode": "offline", "view": None, "line": text("offline"),
            "n_kept": 0, "n_withheld": 0}


def summary_act(read) -> dict:
    """What 🧾 Summary's Act Today strip does with the verified read
    (`_verified_act_today_read()`: {"view", "brief", "why", "book", "partial"}, or None):
    {"mode", "view", "line", "n_kept", "n_withheld"}.

    "normal" (CURRENT book with an online view): today's strip, `view` is that view, no line.
    "changed" (CHANGED book): `view` is the kept view of a `PartialRead` (the filtered Brief's
    own `act_today_view`; a partial read is never handed out as a view), or None when there is
    no partial read; `line` states the withholding ("No decision on N calls ..." when calls
    were withheld, "No decision on anything else ..." when only kept calls remain, else the
    plain "changed" text). "unread": no view, the unread line. "offline": a bad read, an
    unknown / OFFLINE book, or a CURRENT book with no online view: no view, the offline line.
    Never raises (an exception reads offline)."""
    try:
        if not isinstance(read, dict):
            return _summary_offline()
        book = read.get("book")
        if not isinstance(book, dict) or book.get("state") not in _BOOK_STATES:
            return _summary_offline()
        state = book.get("state")
        if state == OFFLINE:
            return _summary_offline()
        if state == CURRENT:
            v = read.get("view")
            if isinstance(v, dict) and v.get("state") != "offline":
                return {"mode": "normal", "view": v, "line": None,
                        "n_kept": 0, "n_withheld": 0}
            return _summary_offline()
        if state == UNREAD:
            return {"mode": "unread", "view": None, "line": text("unread"),
                    "n_kept": 0, "n_withheld": 0}
        p = read.get("partial")
        if isinstance(p, PartialRead):
            nk, nw = p.n_kept, p.n_withheld
            if nw > 0:
                line = (f"No decision on {nw} {'call' if nw == 1 else 'calls'} from "
                        f"{_HOME}'s last check or on anything else: your holdings or "
                        f"sectors changed after it. {_TAILS['page']}")
            elif nk > 0:
                line = f"No decision on anything else: {_WHY_CHANGED}. {_TAILS['page']}"
            else:
                line = text("changed")
            return {"mode": "changed", "view": p.kept, "line": line,
                    "n_kept": nk, "n_withheld": nw}
        return {"mode": "changed", "view": None, "line": text("changed"),
                "n_kept": 0, "n_withheld": 0}
    except Exception:
        return _summary_offline()


def _reduce_offline() -> dict:
    return {"state": OFFLINE, "calls": None, "n_withheld": 0,
            "text": text("offline", noun="reduce/exit")}


def reduce_view(reduce_calls, book) -> dict:
    """The reduce/exit calls that stand, for 🧾 Summary's vetoes / badges and 🧑‍⚖️ The Judge's
    audit: {"state", "calls", "n_withheld", "text"}. `reduce_calls` is the `_reduce_calls`
    cache ({TICKER: item}; None = offline on a CURRENT / CHANGED book, never published on an
    UNREAD one).

    OFFLINE (a book that is not a dict with a known state, an OFFLINE book, or a CURRENT /
    CHANGED book over a `reduce_calls` that is not a dict): calls None, the offline text.
    UNREAD (whatever the cache; checked before it, A6 C10b): calls None, the unread text. CURRENT:
    `calls` is a copy of the cache (keys as given; {} is checked and clean), no text. CHANGED:
    `calls` keeps only the names `reduce_read` says still stand ("call" or "hold"), `n_withheld`
    counts the rest, and `text` states the withholding ("No reduce/exit decision on any other
    name ..." when calls remain, else "No reduce/exit decision ..."); an empty cache after a
    trade is NOT "none". A partial read is never handed out as a view. Never raises (an
    exception reads offline)."""
    try:
        if not isinstance(book, dict) or book.get("state") not in _BOOK_STATES:
            return _reduce_offline()
        state = book.get("state")
        if state == OFFLINE:
            return _reduce_offline()
        # A6 C10b review: UNREAD before the cache check. A cache never published (None) sits
        # under an UNREAD book (`book_state` reads a published-offline cache as OFFLINE first),
        # and that is "Home hasn't checked", never "Act Today couldn't be built".
        if state == UNREAD:
            return {"state": UNREAD, "calls": None, "n_withheld": 0,
                    "text": text("unread", noun="reduce/exit")}
        if not isinstance(reduce_calls, dict):
            return _reduce_offline()
        if state == CURRENT:
            return {"state": CURRENT, "calls": dict(reduce_calls), "n_withheld": 0,
                    "text": None}
        kept = {}
        for k, v in reduce_calls.items():
            try:
                ok = reduce_read(reduce_calls, book, k)["state"] in ("call", "hold")
            except Exception:
                ok = False
            if ok:
                kept[k] = v
        if kept:
            txt = (f"No reduce/exit decision on any other name: {_WHY_CHANGED}. "
                   f"{_TAILS['page']}")
        else:
            txt = text("changed", noun="reduce/exit")
        return {"state": CHANGED, "calls": kept,
                "n_withheld": len(reduce_calls) - len(kept), "text": txt}
    except Exception:
        return _reduce_offline()


def summary_reduce_line(act, rv) -> str | None:
    """🧾 Summary's reduce/exit line under the Act Today strip (`act` is `summary_act`'s dict,
    `rv` is `reduce_view`'s). None when the strip already stated "No decision" for the book (act
    mode "changed" / "unread" / "offline") and `rv` is not CURRENT: the strip's line covers the
    reduce/exit calls ("or on anything else"). Otherwise `rv`'s text; None when `rv` has no
    non-empty str text. A junk `act` shows `rv`'s text (fail loud). Never raises (an exception
    reads None)."""
    try:
        t = rv.get("text") if isinstance(rv, dict) else None
        if not isinstance(t, str) or not t:
            return None
        mode = act.get("mode") if isinstance(act, dict) else None
        stated = isinstance(mode, str) and mode in (CHANGED, UNREAD, OFFLINE)
        if stated and rv.get("state") != CURRENT:
            return None
        return t
    except Exception:
        return None


def summary_card_reason(mode, *, kept=False) -> str:
    """The reason a 🧾 Summary pointer card gives under its "No decision" heading (one source
    with `text`). `mode` is a `summary_act` mode or a `reduce_view` state: "changed" reads
    `_WHY_CHANGED` (with `kept` True, "No decision on anything else: ..." as the strip says it),
    "unread" reads `_WHY_UNREAD`, anything else ("offline", "normal" with no Brief, junk) reads
    `_WHY_OFFLINE`. `kept` changes nothing outside "changed". Never raises."""
    try:
        if isinstance(mode, str) and mode == CHANGED:
            if kept is True:
                return f"No decision on anything else: {_WHY_CHANGED}."
            return _WHY_CHANGED
        if isinstance(mode, str) and mode == UNREAD:
            return _WHY_UNREAD
        return _WHY_OFFLINE
    except Exception:
        return _WHY_OFFLINE


def judge_row_text(reduce_calls, book, ticker) -> str:
    """The sentence for one uncovered 🧑‍⚖️ The Judge row on a CHANGED book. Never None, never
    raises. "_PORTFOLIO_WIDE" reads the portfolio-wide "changed" text. Any other name reads
    `reduce_read`'s own text when it has one; when it has none (a kept NAME-level hold stands
    in `reduce_view` but is no active call, so the Judge's veto on it is uncovered and
    `reduce_read` carries no text) the per-name "changed" text, "sold since" when the name is
    in the book's sold set. An exception reads the plain "changed" text."""
    try:
        if ticker == "_PORTFOLIO_WIDE":
            return text("changed", noun="portfolio-wide")
        r = reduce_read(reduce_calls, book, ticker)
        if isinstance(r, dict) and isinstance(r.get("text"), str) and r["text"]:
            return r["text"]
        t = _norm_t(ticker)
        sold = _norm_names(book.get("sold")) if isinstance(book, dict) else None
        return text("changed", ticker=t or None,
                    sold=bool(t and sold is not None and t in sold))
    except Exception:
        return text("changed")


def summary_row_rider(read, ticker) -> str | None:
    """The caption under a kept 🧾 Summary Act Today row on a CHANGED book when that row is a
    partial sale: the sale is a floor ("At least this sale"), and the rest of today's call on
    the name is "No decision". Only when `name_sell` says "sells" with a cover entry flagged
    `floor` True; None for everything else (a full exit, a CURRENT-shaped entry, withheld, no
    sale). No share count (🙈 Hide values). Never raises (an exception reads None)."""
    try:
        a = name_sell(read, ticker)
        if not isinstance(a, dict) or a.get("state") != "sells":
            return None
        entry = a.get("entry")
        if not isinstance(entry, dict) or entry.get("floor") is not True:
            return None
        t = _norm_t(ticker)
        return f"At least this sale; the rest of today's call on {t}: No decision."
    except Exception:
        return None


# ═══════════════ Part 5 (C5): 📡 Signals & Advice ═══════════════
def _partial_on(read):
    """The read's `PartialRead` when it was built on the read's own book (same touched set,
    None == None), else None (the `name_sell` rule)."""
    p = read.get("partial") if isinstance(read, dict) else None
    book = read.get("book") if isinstance(read, dict) else None
    if not isinstance(p, PartialRead) or not isinstance(book, dict) \
            or not isinstance(p.book, dict):
        return None
    if _norm_names(p.book.get("touched")) != _norm_names(book.get("touched")):
        return None
    return p


def _head_relay(read) -> dict:
    """HEAD's inputs to `signals_card_decision.decide` (a CURRENT / UNREAD / OFFLINE / bad read)."""
    v = read.get("view") if isinstance(read, dict) else None
    active = v.get("active") if isinstance(v, dict) else None
    return {"cover": act_sell_cover.view_sell_cover(v),
            "conditional": act_sell_cover.conditional_trim_tickers(v),
            "watch_close": (conditional_exit.conditional_tickers(active)
                            if isinstance(active, list) else None),
            "unread": unread_reason(read) or False,
            "text": None, "rider": None, "held_shares_ok": True, "changed": False}


def _changed_relay(cover, conditional, watch_close, *, unread, text_=None, rider=None,
                   held_shares_ok=False) -> dict:
    return {"cover": cover, "conditional": conditional, "watch_close": watch_close,
            "unread": unread, "text": text_, "rider": rider,
            "held_shares_ok": held_shares_ok, "changed": True}


def relay_input(read, ticker, scope) -> dict:
    """What 📡 Signals' trim / review card may relay about one name from the verified Act Today
    read: {"cover", "conditional", "watch_close", "unread", "text", "rider", "held_shares_ok",
    "changed"}. `scope` is "name" (a review card) or "book" (a trim card; any other value reads
    "book").

    Not CHANGED (a bad read, an unknown book, CURRENT, UNREAD, OFFLINE): HEAD's inputs
    (`changed` False). CHANGED (OQ4: never "none"): a full exit stands (A, any scope; the held
    share count is trusted only on an untouched name); on a name-level card a kept partial sale
    stands as a floor (B: the cover carries Home's count, the rider says the rest is "No
    decision") and an untouched conditional ("watch the close" / report-day) call relays with a
    rider on the rest (C); anything else is "No decision" (D: `unread` True with the withheld
    text, no cover). When the book is not CHANGED, `unread` is False or "unread" ("changed" only
    for a legacy read with no book; A6 C10); the CHANGED D case stays True with its text in
    `text`. No `$`, `**` or share count in any text (🙈 Hide values). Never raises."""
    try:
        book = read.get("book") if isinstance(read, dict) else None
        if not isinstance(book, dict) or book.get("state") != CHANGED:
            return _head_relay(read)
    except Exception:
        return _head_relay(None)
    t = ""
    try:
        t = _norm_t(ticker)
        sc = scope if scope == NAME else BOOK
        touched = _norm_names(book.get("touched"))
        sold = _norm_names(book.get("sold"))
        untouched = bool(t) and touched is not None and t not in touched
        a = name_sell(read, t)
        entry = a.get("entry") if isinstance(a, dict) and a.get("state") == "sells" else None
        if isinstance(entry, dict) and entry.get("exit") is True:
            return _changed_relay({t: {"exit": True, "shares": None}}, frozenset(), frozenset(),
                                  unread=False, held_shares_ok=untouched)
        if sc == NAME and isinstance(entry, dict) and entry.get("floor") is True:
            return _changed_relay(
                {t: {"exit": False, "shares": act_sell_cover.valid_shares(entry.get("shares"))}},
                frozenset(), frozenset(), unread=False,
                rider=(f"At least this sale; the rest of today's call on {t}: No decision. "
                       f"{_TAILS['page']}"),
                held_shares_ok=True)
        if sc == NAME and untouched:
            p = _partial_on(read)
            if p is not None and isinstance(p.kept, dict):
                rc = act_sell_cover.conditional_trim_tickers(p.kept) or frozenset()
                active = p.kept.get("active")
                wc = (conditional_exit.conditional_tickers(active)
                      if isinstance(active, list) else frozenset())
                if t in rc or t in wc:
                    return _changed_relay(
                        {}, frozenset({t}) if t in rc else frozenset(),
                        frozenset({t}) if t in wc else frozenset(), unread=False,
                        rider=(f"The rest of today's call on {t}: No decision. "
                               f"{_TAILS['page']}"),
                        held_shares_ok=True)
        if isinstance(a, dict) and a.get("state") == "withheld" \
                and isinstance(a.get("text"), str) and a["text"]:
            txt = a["text"]
        else:
            txt = text("changed", ticker=t or None,
                       sold=bool(t and sold is not None and t in sold))
        return _changed_relay(None, None, None, unread=True, text_=txt)
    except Exception:
        return _changed_relay(None, None, None, unread=True, text_=text("changed"))


def _known_book(read):
    book = read.get("book") if isinstance(read, dict) else None
    if isinstance(book, dict) and book.get("state") in _BOOK_STATES:
        return book
    return None


def withheld_reason(flag) -> str | None:
    """How an A4 module reads its `unread` argument: the reason ("changed" / "unread") or None
    when nothing is withheld. A "changed" / "unread" str passes through; None / False read None;
    any other truthy value (True, 1, a numpy True, "current", "offline", any other str) reads
    "changed" (fail closed); a truth value that raises reads "changed". Never raises."""
    try:
        if isinstance(flag, str) and flag in (CHANGED, UNREAD):
            return flag
        if flag is None or flag is False:
            return None
        return CHANGED if bool(flag) else None
    except Exception:
        return CHANGED


def unread_reason(read) -> str | None:
    """What app.py passes an A4 module as `unread`, from the verified Act Today read: "changed"
    (a CHANGED book), "unread" (an UNREAD book) or None (CURRENT / OFFLINE, or no usable read).
    A legacy read with no known book and `why == "stale"` reads "changed" (fail closed). Never
    returns "current" / "offline". Never raises (an exception reads "changed")."""
    try:
        book = _known_book(read)
        if book is not None:
            st = book.get("state")
            if st == CHANGED:
                return CHANGED
            if st == UNREAD:
                return UNREAD
            return None
        if isinstance(read, dict) and read.get("why") == "stale":
            return CHANGED
        return None
    except Exception:
        return CHANGED


def _kept_alerts(alert_list, p, book):
    """(standing alerts, number withheld) for a CHANGED book with a partial read `p`."""
    touched = _norm_names(book.get("touched"))
    kept = p.kept
    active, resolved = kept.get("active"), kept.get("resolved")
    if not isinstance(active, list):
        active = []
    if not isinstance(resolved, list):
        resolved = []
    breach_any = {_norm_t(it.get("ticker")) for it in active
                  if isinstance(it, dict) and it.get("kind") == "stop_breach"}
    breach_any |= {subject(it).upper() for it in resolved}
    breach_any.discard("")
    definite = conditional_exit.definite_breach_tickers(active)

    def _untouched(tk):
        return touched is not None and tk not in touched

    out = []
    for al in alert_list:
        if not isinstance(al, dict) or al.get("category") == "concentration":
            continue
        tk = _norm_t(al.get("ticker"))
        if tk:
            if al.get("breached"):
                ok = tk in breach_any and (_untouched(tk) or tk in definite)
            else:
                ok = _untouched(tk)
        else:
            ok = touched is not None
        if ok:
            out.append(al)
    return out, len(alert_list) - len(out)


def signals_page(read, alert_list) -> dict:
    """What 📡 Signals states from the verified Act Today read (`_verified_act_today_read()`)
    and the Home-built `alert_list`: {"mode", "why", "book", "view", "sells", "alerts",
    "n_alerts_withheld", "line"}.

    "normal" (CURRENT): the read's view, `sells` the set of names Act Today sells (None when the
    view couldn't be built, then `why` "offline"), the SAME `alert_list` object, no line.
    "unread" (UNREAD) / "offline" (OFFLINE, a bad read): no view, `sells` None, the same
    `alert_list`. "changed" (CHANGED): with a partial read built on this book, `view` is the
    kept view, `sells` the names it sells, `alerts` only the alerts that still stand (a name
    that is untouched; a breach alert only when the kept view still carries that breach, and on a
    touched name only a definite one; a ticker-less alert when the touched names are known; a
    concentration alert never), and `line` is `summary_act`'s; with none, `sells` None, no
    alerts and the plain "changed" line. Never raises (an exception reads "offline")."""
    try:
        book = _known_book(read)
        state = book.get("state") if book is not None else None
        if state == CURRENT:
            view = read.get("view")
            cover = act_sell_cover.view_sell_cover(view)
            sells = set(cover) if cover is not None else None
            return {"mode": "normal", "why": None if sells is not None else "offline",
                    "book": book, "view": view, "sells": sells, "alerts": alert_list,
                    "n_alerts_withheld": 0, "line": None}
        if state == UNREAD:
            return {"mode": "unread", "why": "unread", "book": book, "view": None,
                    "sells": None, "alerts": alert_list, "n_alerts_withheld": 0, "line": None}
        if state == CHANGED:
            p = _partial_on(read)
            if p is None or not isinstance(p.kept, dict):
                n = len(alert_list) if isinstance(alert_list, list) else 0
                return {"mode": "changed", "why": "changed", "book": book, "view": None,
                        "sells": None, "alerts": [], "n_alerts_withheld": n,
                        "line": text("changed")}
            if isinstance(alert_list, list):
                alerts, n = _kept_alerts(alert_list, p, book)
            else:
                alerts, n = [], 0
            cover = act_sell_cover.view_sell_cover(p.kept)
            return {"mode": "changed", "why": "changed", "book": book, "view": p.kept,
                    "sells": set(cover) if cover is not None else None, "alerts": alerts,
                    "n_alerts_withheld": n, "line": summary_act(read)["line"]}
        return {"mode": "offline", "why": "offline", "book": book, "view": None, "sells": None,
                "alerts": alert_list, "n_alerts_withheld": 0, "line": None}
    except Exception:
        return {"mode": "offline", "why": "offline", "book": None, "view": None, "sells": None,
                "alerts": alert_list, "n_alerts_withheld": 0, "line": None}


def signals_head(head, page) -> dict:
    """The 📡 headline after `signals_page`: on a changed page, or one whose sells could not be
    read, only an "act" / "attention" head stands; any other kind (the green "clear", an
    "unchecked" / "offline" / "act_elsewhere" line) becomes the "none" head (no headline) keeping
    its note. Otherwise `head` itself. Never raises."""
    try:
        if page["mode"] == "changed" or page["sells"] is None:
            if head.get("kind") not in ("act", "attention"):
                return {"kind": "none", "text": None, "note": head.get("note")}
        return head
    except Exception:
        return {"kind": "none", "text": None, "note": None}


def book_leg(book, freshness, *, noun) -> str | None:
    """The line a page's own book-level section states when its cache isn't for today's book:
    "changed" text on a CHANGED book or a cache that classifies STALE, "unread" text on an UNREAD
    book, else None (CURRENT and not stale, an OFFLINE or missing book with a fresh cache).
    Never raises (an exception reads the unread text)."""
    try:
        state = book.get("state") if isinstance(book, dict) else None
        if state == CHANGED:
            return text("changed", noun=noun)
        if state == UNREAD:
            return text("unread", noun=noun)
        if freshness == STALE:
            return text("changed", noun=noun)
        return None
    except Exception:
        return text("unread", noun=noun)


# ═══════════════ Part 6 (C6): 🥧 Portfolio Overview ═══════════════
def _drill_row(*, cover=None, act_sold=None, held_shares=None, sell_text=None, add_text=None,
               rider=None, refresh=False) -> dict:
    return {"cover": cover, "act_sold": act_sold, "held_shares": held_shares,
            "sell_text": sell_text, "add_text": add_text, "rider": rider, "refresh": refresh}


def drill_sell(read, ticker, *, held_shares) -> dict:
    """What 🥧 Portfolio Overview's drill-down states about selling / adding one held name from
    the verified Act Today read (`_verified_act_today_read()`): {"cover", "act_sold",
    "held_shares", "sell_text", "add_text", "rider", "refresh"}.

    CURRENT: HEAD's inputs (`cover` = `view_sell_cover(view)`, None when the view couldn't be
    built; `act_sold` None then, else whether the cover has the name), no text. UNREAD: no cover,
    `sell_text` / `add_text` the unread sentences (names 🏠 Home), refresh True. OFFLINE, no read or
    an unknown book: HEAD's captions (no text, no refresh). CHANGED (OQ4: `act_sold` is never
    False): a sale that still stands (`relay_input(read, t, "name")` with a cover holding the name:
    a full exit, or a kept partial sale as a floor with its `rider`) keeps its cover with
    `act_sold` True, the held share count only when `relay_input` trusts it (an untouched name);
    anything else ("No decision": `held_shares` None, `sell_text` the withheld sentence, `add_text`
    "No add decision: ...", refresh True; an untouched conditional call reads "No decision" here
    too, the drill-down doesn't relay conditionals). No `$`, `**` or share count in any text.
    Never raises (an exception reads the OFFLINE row with `held_shares` None)."""
    try:
        t = _norm_t(ticker)
        book = _known_book(read)
        state = book.get("state") if book is not None else None
        if state == CURRENT:
            cover = act_sell_cover.view_sell_cover(read.get("view"))
            return _drill_row(cover=cover,
                              act_sold=(None if cover is None
                                        else act_sell_cover.cover_for(cover, t) is not None),
                              held_shares=held_shares)
        if state == UNREAD:
            return _drill_row(held_shares=held_shares,
                              sell_text=text("unread", ticker=t or None),
                              add_text=text("unread", noun="add"), refresh=True)
        if state != CHANGED:
            return _drill_row(held_shares=held_shares)
        ri = relay_input(read, t, NAME)
        cover = ri.get("cover")
        if isinstance(cover, dict) and act_sell_cover.cover_for(cover, t) is not None:
            rider = ri.get("rider")
            return _drill_row(cover=cover, act_sold=True,
                              held_shares=held_shares if ri.get("held_shares_ok") else None,
                              rider=rider, refresh=rider is not None)
        sold = _norm_names(book.get("sold"))
        rtxt = ri.get("text")
        sell_text = (rtxt if ri.get("unread") and isinstance(rtxt, str) and rtxt
                     else text("changed", ticker=t or None,
                               sold=bool(t and sold is not None and t in sold)))
        return _drill_row(sell_text=sell_text, add_text=text("changed", noun="add"),
                          refresh=True)
    except Exception:
        return _drill_row()


_OPP_CURRENT = "No add from this news: an add is 🏠 Home → Grow Today's call."


def opp_reduce(reduce_calls, book) -> dict:
    """What 📈 Opportunity Signals (🥧 Portfolio Overview) states about adding, and the names it
    must not tag as an add, from the `_reduce_calls` cache ({TICKER: item}; None = offline):
    {"tickers", "line", "info", "refresh"}. `tickers` is the upper-cased set of names under a
    reduce / exit call that still stands (`reduce_view`); `line` is the one sentence stated under
    the list; `info` whether it draws as an info box (every state but CURRENT); `refresh` whether
    🔄 Refresh from Home is offered.

    CURRENT: the calls, `_OPP_CURRENT` (the add is Grow Today's call, never this page's). CHANGED:
    the calls that still stand, the changed "No add decision" text, refresh. UNREAD: no names, the
    unread text, refresh (whatever the cache holds: on an UNREAD book a missing cache was never
    published, A6 C10b). OFFLINE (the book, or a cache that isn't a dict under a CURRENT / CHANGED
    book) or an exception: no names, the offline text, no refresh. Never raises."""
    try:
        rv = reduce_view(reduce_calls, book)
        state = rv.get("state")
        calls = rv.get("calls")
        if state in (CURRENT, CHANGED) and isinstance(calls, dict):
            names = {_norm_t(k) for k in calls} - {""}
            if state == CURRENT:
                return {"tickers": names, "line": _OPP_CURRENT, "info": False,
                        "refresh": False}
            return {"tickers": names, "line": text("changed", noun="add"), "info": True,
                    "refresh": True}
        if state == UNREAD:
            return {"tickers": set(), "line": text("unread", noun="add"), "info": True,
                    "refresh": True}
        return {"tickers": set(), "line": text("offline", noun="add"), "info": True,
                "refresh": False}
    except Exception:
        return {"tickers": set(), "line": text("offline", noun="add"), "info": True,
                "refresh": False}


def rebalance_add(read, *, risk_recs) -> dict:
    """What ⚖️ Rebalancer's add side may state, from the verified Act Today read: {"add_withheld",
    "reduce_call_set", "refresh", "risk_caption"}. `add_withheld` is the sentence every underweight
    row states instead of Grow Today's call (None = the add side stands); `reduce_call_set` the
    names Act Today sells today (the cover's keys; empty unless the book is CURRENT with a view);
    `risk_caption` whether the "risk advisor didn't run" caption is drawn (only on a standing add
    side, when `risk_recs` is None).

    CURRENT with a cover: the add side stands. CURRENT without a cover, OFFLINE, no read or an
    unknown book: the offline "No add decision" text, no refresh. CHANGED / UNREAD: the changed /
    unread text, refresh. Never raises (an exception reads the offline row)."""
    off = {"add_withheld": text("offline", noun="add"), "reduce_call_set": set(),
           "refresh": False, "risk_caption": False}
    try:
        book = _known_book(read)
        state = book.get("state") if book is not None else None
        if state == CURRENT:
            cover = act_sell_cover.view_sell_cover(read.get("view"))
            if cover is None:
                return off
            return {"add_withheld": None, "reduce_call_set": {_norm_t(k) for k in cover} - {""},
                    "refresh": False, "risk_caption": risk_recs is None}
        if state in (CHANGED, UNREAD):
            return {"add_withheld": text(state, noun="add"), "reduce_call_set": set(),
                    "refresh": True, "risk_caption": False}
        return off
    except Exception:
        return off


# ═══════════════ Part 7 (C7): 📈 Analysis and 🏠 Research ═══════════════
_ADD_HELD_CAPTION = "📒 Add button hidden — no add today (see the hold above)."
# The share word the breach banner's directive uses when the page's own share count may not be
# quoted (C7b: `stop_breach_timing.directive(when, UNKNOWN_SHARES)` reads "Sell all your shares ...").
UNKNOWN_SHARES = "your"
# `text()`'s own last-resort sentence, as a literal for `analysis_read`'s last-resort row.
_LAST_RESORT_TEXT = f"No decision today: {_WHY_OFFLINE}."


def _analysis_row(*, book, state, sells, why, cover, act_sold, held_shares_ok, frame_shares_ok,
                  rc, reduce_map, held, add_held, rider, t, sf, ts) -> dict:
    """Assemble `analysis_read`'s row from the legs (texts only for a held name that is withheld)."""
    withheld = held and why is not None
    hold_box_ok = (not held) or (state == CURRENT and why is None)
    line = hold_text = sell_text = add_text = withheld_caption = None
    if withheld:
        line = text(why, ticker=t or None, sold=sf, surface=ts)
        hold_text = text(why, noun="sell", surface=ts) if add_held else line
        sell_text = line if why in ("changed", "unread") else None
        add_text = (None if why == "offline"
                    else (_ADD_HELD_CAPTION if add_held
                          else text(why, noun="add", surface=ts)))
        withheld_caption = text(why, noun="sell", surface=ts)
    rider = rider if held else None
    refresh = bool(ts == "page" and ((withheld and why in ("changed", "unread"))
                                     or (held and rider is not None)))
    return {"book": book, "state": state, "sells": sells, "why": why, "cover": cover,
            "act_sold": act_sold, "held_shares_ok": held_shares_ok,
            "frame_shares_ok": frame_shares_ok, "rc": rc, "reduce_map": reduce_map,
            "withheld": withheld, "hold_box_ok": hold_box_ok, "line": line,
            "hold_text": hold_text, "sell_text": sell_text, "add_text": add_text,
            "withheld_caption": withheld_caption, "rider": rider, "refresh": refresh}


def analysis_read(read, reduce_calls, ticker, *, decision, frame_current=False,
                  surface="analysis", held=None) -> dict:
    """What 📈 Analysis (and 🏠 Research, `surface` "research") may relay about ONE ticker from
    the verified Act Today read (`_verified_act_today_read()`) and the raw `_reduce_calls` cache
    (None = offline / not ready; pass the raw dict only while the cache is "ready"). `decision` is
    `buy_decision.decide`'s dict; `held` overrides its "held" flag when not None (a crashed
    decide dict must not read "not held").

    Always the keys {"book", "state", "sells", "why", "cover", "act_sold", "held_shares_ok",
    "frame_shares_ok", "rc", "reduce_map", "withheld", "hold_box_ok", "line", "hold_text",
    "sell_text", "add_text", "withheld_caption", "rider", "refresh"}.

    Sell leg: CURRENT with a cover is HEAD's inputs (`sells` the full set of names Act Today
    sells); CURRENT with no view ("offline"), UNREAD ("unread") and an OFFLINE / unknown book
    ("offline") fail closed. CHANGED (OQ4: `act_sold` is never False): a sale that still stands
    on the name (`relay_input` with a cover holding it: a full exit, or a kept partial sale as a
    floor with its `rider`) keeps its cover; anything else reads "changed". A held name whose
    sale couldn't be read (`withheld`) gets the "No decision on T ..." texts, the Hold box is not
    drawn (`hold_box_ok` False) and 📈 states the call only through them. `rc` / `reduce_map`
    are the Reduce/Exit leg (`reduce_read`; independent of `held`; never {} on a CHANGED book).
    `frame_shares_ok`: the page's own share count may be quoted (CURRENT, an untouched name on a
    CHANGED book, or `frame_current`). `refresh`: 🔄 Refresh from Home is drawn (a "page" surface
    only; Home draws no button). Every text is count-free (no digits, `$` or `**`).
    Never raises (an exception reads the OFFLINE row)."""
    t = ""
    ts = "home" if surface == "research" else "page"
    # The held flag is read first, in its own guard, so the last-resort row below knows it even
    # when the main read raised before reaching it (A6 C7b nb2: a held name never fails open).
    is_held = False
    try:
        is_held = (bool(held) if held is not None
                   else (decision.get("held") is True if isinstance(decision, dict) else False))
    except Exception:
        is_held = False
    try:
        d = decision if isinstance(decision, dict) else {}
        t = _norm_t(ticker)
        add_held = d.get("trend_held") is True or d.get("basis") == "withheld"
        book = _known_book(read)
        state = book["state"] if book else OFFLINE
        sold = _norm_names(book.get("sold")) if book else None
        touched = _norm_names(book.get("touched")) if book else None
        # Reduce / Exit leg (independent of `held`)
        r = reduce_read(reduce_calls, book, t)
        rc = r["entry"] if r["state"] in ("call", "hold") else None
        if rc is not None:
            reduce_map = {t: rc}
        elif r["state"] == "none" and t:
            reduce_map = {}
        else:
            reduce_map = None
        # Sell leg
        sells = cover = act_sold = None
        why = None
        held_shares_ok = False
        rider = None
        if state == CURRENT:
            held_shares_ok = True
            cover = act_sell_cover.view_sell_cover(read.get("view"))
            if cover is not None:
                sells = set(cover)
                act_sold = act_sell_cover.cover_for(cover, t) is not None
            else:
                why = "offline"
        elif state == CHANGED:
            ri = relay_input(read, t, NAME)
            rcover = ri.get("cover")
            # A sale that still stands (`relay_input` NAME: a full exit, including a touched
            # name's breach re-decided on the republished row, or a kept partial sale as a
            # floor) keeps its cover, as 🥧's drill-down does; the held share count is trusted
            # only when `relay_input` trusts it (an untouched name).
            if (isinstance(rcover, dict)
                    and act_sell_cover.cover_for(rcover, t) is not None):
                sells, cover, act_sold = {t}, rcover, True
                held_shares_ok = ri.get("held_shares_ok") is True
                rider = ri.get("rider")
            else:
                why = "changed"
        elif state == UNREAD:
            why = "unread"
        else:
            why = "offline"
        frame_shares_ok = bool(state == CURRENT
                               or (state == CHANGED and touched is not None and bool(t)
                                   and t not in touched)
                               or frame_current is True)
        sf = bool(state == CHANGED and t and sold is not None and t in sold)
        return _analysis_row(
            book=book, state=state, sells=sells, why=why, cover=cover, act_sold=act_sold,
            held_shares_ok=held_shares_ok, frame_shares_ok=frame_shares_ok, rc=rc,
            reduce_map=reduce_map, held=is_held, add_held=add_held, rider=rider, t=t, sf=sf,
            ts=ts)
    except Exception:
        try:
            return _analysis_row(
                book=None, state=OFFLINE, sells=None, why="offline", cover=None, act_sold=None,
                held_shares_ok=False, frame_shares_ok=False, rc=None, reduce_map=None,
                held=is_held, add_held=False, rider=None, t=t, sf=False, ts=ts)
        except Exception:
            # Last resort: a held name fails closed (no decision, no Hold box); a plain literal
            # sentence, since `text()` itself may be what raised.
            lit = (_LAST_RESORT_TEXT if is_held else None)
            return {"book": None, "state": OFFLINE, "sells": None, "why": "offline",
                    "cover": None, "act_sold": None, "held_shares_ok": False,
                    "frame_shares_ok": False, "rc": None, "reduce_map": None,
                    "withheld": bool(is_held), "hold_box_ok": False, "line": lit,
                    "hold_text": lit, "sell_text": None, "add_text": None,
                    "withheld_caption": lit, "rider": None, "refresh": False}


# ═══════════════ Part 8 (C8): 🔔 Catalyst Pre-Earnings Playbook ═══════════════
# Each Playbook card is decided from the one verified Act Today read (`name_sell`) and whether
# the page's frame is the live book (`frame_ok`, `_frame_current()` in app.py). The HEAD row (a
# CURRENT book whose Act Today view was read) is the page as it was before C8. Off it, a card
# stands only where the call still holds after the trade; every other card states "No decision"
# (owner Q1 / Q2, 2026-12-24). No `$`, `**`, `<` or `>`, and no count in any text.
_PB_SIZED = frozenset({"REDUCE", "EXIT"})
_NO_DECISION_LABEL, _NO_DECISION_ICON = "No decision", "⚪"
_ACT_LABEL, _ACT_ICON = "Act Today", "🏠"


def _pb_rest(t, reason) -> str:
    """The rider under a card that stands beside a kept sale: the rest of the call is undecided."""
    if reason in ("changed", "unread"):
        return f"The rest of today's call on {t}: No decision. {_TAILS['page']}"
    return f"The rest of today's call on {t}: No decision. 🏠 Act Today couldn't be built today."


def _pb_floor(t) -> str:
    return (f"🏠 Act Today sells part of {t}; the rest of today's call on {t}: No decision. "
            f"{_TAILS['page']}")


def _floor_rider(t) -> str:
    return f"At least this sale; the rest of today's call on {t}: No decision. {_TAILS['page']}"


def _pb_blank() -> dict:
    return {"own": True, "label": None, "icon": None, "detail": None, "tag_sells": None,
            "line_sells": None, "rider": None, "relay_cover": None, "relay_text": None,
            "count_reduce": False, "refresh": False}


def _pb_no_decision(c, detail, refresh) -> dict:
    c.update(own=False, label=_NO_DECISION_LABEL, icon=_NO_DECISION_ICON, detail=detail,
             refresh=bool(refresh))
    return c


def _playbook_card(read, ticker, action, watch_reason, frame_ok) -> dict:
    c = _pb_blank()
    t = _norm_t(ticker)
    a = name_sell(read, t)
    s = a["state"]
    e = a["entry"] if isinstance(a["entry"], dict) else {}
    exit_ = e.get("exit") is True
    floor = e.get("floor") is True
    book = _known_book(read)
    bstate = book["state"] if book else OFFLINE
    sold = _norm_names(book.get("sold")) if book else None
    touched = _norm_names(book.get("touched")) if book else None
    is_sold = bool(sold is not None and t in sold)
    fok = frame_ok is True
    act = action if isinstance(action, str) else None
    sized = act in _PB_SIZED
    act_today = act == "ACT_TODAY"
    try:
        protect = act == "MONITOR" and watch_reason == "stop"
    except Exception:
        protect = False
    kept = {t} if s == "sells" else None
    reason = "changed" if (s == "withheld" or floor) else ("unread" if s == "unread" else "offline")
    name_text = a["text"] if s in ("withheld", "unread") else text("offline", ticker=t or None)

    # HEAD row: a CURRENT book whose Act Today view was read.
    if bstate == CURRENT and s in ("sells", "none"):
        sells = s == "sells"
        c["tag_sells"] = {t} if sells else set()
        c["line_sells"] = {t} if sells else set()
        c["relay_cover"] = {t: dict(e)} if sells else {}
        c["count_reduce"] = act == "REDUCE"
        return c

    if act_today:
        if s == "sells":
            c["tag_sells"] = {t}
            c["relay_cover"] = {t: {k: v for k, v in e.items() if k != "floor"}}
            if floor:
                c["rider"] = _floor_rider(t)
                c["refresh"] = True
        elif s in ("withheld", "unread"):
            c["relay_text"] = name_text
            c["refresh"] = True
        return c

    # A protective stop Watch stands on a current frame, or on an untouched name of a CHANGED
    # book whose touched set is known (adversarial A); otherwise it reads as Hold guidance.
    protect_stands = protect and (fok or (bstate == CHANGED and touched is not None
                                          and bool(t) and t not in touched))
    if sized and not fok:
        if s == "sells":
            c.update(own=False, label=_ACT_LABEL, icon=_ACT_ICON,
                     detail=text("changed", noun="trim"), tag_sells={t}, line_sells={t},
                     rider=None if exit_ else _pb_rest(t, "changed"), refresh=True)
            return c
        return _pb_no_decision(c, text(reason, ticker=t or None, sold=is_sold),
                               reason != "offline")
    if sized or protect_stands:
        c["tag_sells"] = kept
        c["line_sells"] = kept
        c["rider"] = None if (s == "sells" and exit_) else _pb_rest(t, reason)
        c["count_reduce"] = act == "REDUCE"
        c["refresh"] = c["rider"] is not None and reason != "offline"
        return c

    # Hold guidance (and a protective stop Watch that does not stand): stands only beside a
    # kept full exit (OQ4); a kept partial sale reads count-free.
    if s == "sells" and exit_:
        c["tag_sells"] = {t}
        c["line_sells"] = {t}
        return c
    if s == "sells":
        c.update(own=False, label=_ACT_LABEL, icon=_ACT_ICON, detail=_pb_floor(t),
                 tag_sells={t}, refresh=True)
        return c
    return _pb_no_decision(c, name_text, s in ("withheld", "unread"))


def playbook_card(read, ticker, action, *, watch_reason=None, frame_ok=False) -> dict:
    """What one 🔔 Catalyst Pre-Earnings Playbook card may state after a trade. `read` is the
    verified Act Today read (`_verified_act_today_read()`); `action` the Playbook's action
    (REDUCE / EXIT are sized, MONITOR with `watch_reason` "stop" is a protective stop line,
    ACT_TODAY a Sell-signal row, anything else is Hold guidance); `frame_ok` is True only
    when the page's frame is the live book (`_frame_current()`).

    Always the keys {"own", "label", "icon", "detail", "tag_sells", "line_sells", "rider",
    "relay_cover", "relay_text", "count_reduce", "refresh"}. `own` False: the card states
    `label` / `icon` / `detail` instead of the Playbook's own call (`detail` is then always a
    non-empty str). `tag_sells` / `line_sells`: the names for `act_sell_mention.card_tag` /
    `catalyst_line`. `rider`: a caption under the call. `relay_cover` / `relay_text` feed
    `sell_signal_trim.playbook_relay` (ACT_TODAY rows). `count_reduce`: the card counts as a
    REDUCE in the header. `refresh` is True exactly when a text carries "🔄 Refresh from Home.".
    A CURRENT book whose view was read is HEAD's inputs unchanged; a CURRENT book with no view
    fails closed ("No decision"). Every text is count-free (no digits, `$` or `**`).
    Never raises (an exception reads "No decision")."""
    try:
        return _playbook_card(read, ticker, action, watch_reason, frame_ok)
    except Exception:
        try:
            try:
                t = _norm_t(ticker)
            except Exception:
                t = ""
            return _pb_no_decision(_pb_blank(), text("offline", ticker=t or None), False)
        except Exception:
            return _pb_no_decision(_pb_blank(), _LAST_RESORT_TEXT, False)


# ── C8b: 🎯 My Edge, the 🔗 Risk sector card, the 🧾 Summary standing view ──
_ORPHAN_CURRENT = "No add from this tab: an add is 🏠 Home → Grow Today's call."


def _c8b_state(read):
    """(book state, cover) of the verified Act Today read: state None when the book is unknown;
    cover None unless the book is CURRENT and its Act Today view was read."""
    book = _known_book(read)
    state = book.get("state") if book is not None else None
    cover = None
    if state == CURRENT:
        cover = act_sell_cover.view_sell_cover(read.get("view"))
    return state, cover


def orphan_add(read, reduce_calls) -> dict:
    """What 🎯 My Edge's Orphan Conviction card may state about adding, from the verified Act
    Today read and the `_reduce_calls` cache: {"calls", "line", "refresh"}. `calls` is the dict
    of reduce / exit calls that exclude names from the add list, or None when the whole add list
    is withheld (the caller lists no names). `line` is the one sentence under the card.

    CURRENT with a read Act Today view and a dict cache: a copy of the calls, `_ORPHAN_CURRENT`.
    CHANGED / UNREAD: no calls, the changed / unread "No add decision" text, refresh. Anything
    else (CURRENT with no view or an unread cache, OFFLINE, no read): no calls, the offline text.
    Never raises."""
    try:
        state, cover = _c8b_state(read)
        if state == CURRENT and cover is not None and isinstance(reduce_calls, dict):
            return {"calls": dict(reduce_calls), "line": _ORPHAN_CURRENT, "refresh": False}
        if state in (CHANGED, UNREAD):
            return {"calls": None, "line": text(state, noun="add"), "refresh": True}
        return {"calls": None, "line": text("offline", noun="add"), "refresh": False}
    except Exception:
        return {"calls": None, "line": text("offline", noun="add"), "refresh": False}


def risk_sector_card(read, sector) -> dict:
    """What the 🔗 Risk Analysis sector Hard Cap card may state, from the verified Act Today read:
    {"withheld", "cover", "text", "refresh"}. The card's own trim size is Home's pre-trade cache,
    so it stands only on a CURRENT book whose Act Today view was read (`cover` is that view's
    sell cover). Otherwise `withheld` is True and `text` is "No {sector} trim decision: ..."
    (changed / unread with refresh, else offline). Never raises."""
    try:
        s = str(sector).strip() if sector is not None else ""
    except Exception:
        s = ""
    noun = f"{s} trim" if s else "sector trim"
    try:
        state, cover = _c8b_state(read)
        if state == CURRENT and cover is not None:
            return {"withheld": False, "cover": cover, "text": None, "refresh": False}
        if state in (CHANGED, UNREAD):
            return {"withheld": True, "cover": None, "text": text(state, noun=noun),
                    "refresh": True}
        return {"withheld": True, "cover": None, "text": text("offline", noun=noun),
                "refresh": False}
    except Exception:
        return {"withheld": True, "cover": None, "text": text("offline", noun=noun),
                "refresh": False}


def thesis_view(read, reduce_calls) -> dict:
    """Whether the 🧾 Summary Portfolio Thesis may be shown after a trade, from the verified Act
    Today read: {"show", "reduce_calls", "line", "refresh"}. The view is shown only on a CURRENT
    book whose Act Today view was read (`reduce_calls` is then a copy of the cache, or None when
    it is not a dict); otherwise it is withheld whole and `line` reads "No portfolio thesis
    decision: ..." (changed / unread with refresh, else offline). Never raises."""
    off = {"show": False, "reduce_calls": None,
           "line": text("offline", noun="portfolio thesis"), "refresh": False}
    try:
        state, cover = _c8b_state(read)
        if state == CURRENT and cover is not None:
            return {"show": True,
                    "reduce_calls": dict(reduce_calls) if isinstance(reduce_calls, dict) else None,
                    "line": None, "refresh": False}
        if state in (CHANGED, UNREAD):
            return {"show": False, "reduce_calls": None,
                    "line": text(state, noun="portfolio thesis"), "refresh": True}
        return off
    except Exception:
        return off


# ═══════════════ Part 9 (C9b): 📒 Trade Journal BUY confirm ═══════════════
_WATCHLIST = "📋 Watchlist"

# Grow Today's per-ticker hold buckets (`redeploy_buy_check._GROW_PICK_HOLD_BUCKETS`) that stand
# after a trade on a same-day memo: each depends on neither the holdings nor a ticker's sector (both
# bump the coordination epoch: app.py `_refresh_portfolio_cache_after_trade`). Note:
# `macro_blocked_picks` is decided from the ticker's sector and is kept as a market bucket by owner
# decision (register row MacroHoldAfterSectorEdit). A bucket in neither set counts as a book bucket.
_GROW_MARKET_BUCKETS = frozenset({
    "macro_blocked_picks", "earnings_unknown_picks", "earnings_waiting", "news_skipped",
    "flat_day_held", "price_held_picks",
})
# The buckets decided from the whole book (sector / beta / fit / correlated-group caps): stated only
# at the memo's own epoch.
_GROW_BOOK_BUCKETS = frozenset({
    "sector_blocked_picks", "sector_unknown_picks", "beta_blocked_picks", "beta_unknown_picks",
    "fit_unpriced_picks", "group_held_picks", "group_held_adds", "group_held_other",
})
_JOURNAL_FALLBACK = "No buy decision: the app's holds on this name couldn't be checked."


def _jn(txt, *, withheld=False, refresh=False) -> dict:
    return {"text": txt, "withheld": withheld, "refresh": refresh}


def journal_buy_note(ticker, *, held_cache, held_cache_freshness, grow, brief_date, today,
                     brief_epoch, epoch) -> dict:
    """What the 📒 Trade Journal BUY confirm states about the holds on one name after a trade:
    {"text", "withheld", "refresh"}. `held_cache` is `_wl_held_cache` (`entry_eligibility.
    watchlist_held_cache`: {"day", "held", "fit"}; None = offline) and `held_cache_freshness` its
    `coord_freshness.classify`; `grow` is Home's Grow Today dict from the memo, `brief_date` /
    `brief_epoch` the memo's own date and coordination epoch, `epoch` the current one, `today` the
    ET date.

    With the current epoch and a FRESH cache the text is HEAD's `entry_eligibility.
    journal_hold_note` exactly. After a trade (a stale epoch / cache) a hold stands when it
    depends on the market and not on the book:
      1. 📋 Watchlist's cache: an ENTRY_HELD hold always stands (the shared entry check's
         market legs; its unread-journal leg stands too: a fail-closed hold beats a no-decision,
         and only opening 📋 Watchlist re-checks it); a portfolio-fit hold (`fit` list; a cache
         with no usable `fit` list counts every name as fit) stands only on a FRESH cache, else
         "No buy decision: ... 📋 Watchlist's last check" ("hasn't checked" when the stamp is
         not STALE). No Home button: Home can't rebuild it (`refresh` False).
      2. Grow Today's per-ticker hold, looked up by date only: a `_GROW_MARKET_BUCKETS` hold stands
         on a same-day memo; a book bucket (or an unknown one) stands only at the current epoch,
         else it is withheld.
      3. Grow Today's whole-day hold stands on a same-day memo, except, on a stale epoch, a
         `pre_open` phase (it may have expired at the open, yet a merged trend / unread hold rides
         inside it: withheld, so 🔄 Refresh from Home re-decides it) and `trades_unread` (it
         depends on the trades, and logging one is what made the epoch stale: withheld). Both
         read like a withheld book bucket. A hold beats a no-decision.
      4. A withheld Grow leg reads the Home sentence with `refresh` True; else a withheld
         Watchlist leg reads the Watchlist sentence; else None.
    A memo epoch that is not an int (or is a bool) gives no Grow line. Never raises: any exception
    reads `_JOURNAL_FALLBACK` (withheld, no refresh). Count-free (🙈 Hide values)."""
    try:
        from stock_analyzer import entry_eligibility, redeploy_buy_check
        t = _norm_t(ticker)
        td = str(today)[:10]
        be = brief_epoch if isinstance(brief_epoch, int) and not isinstance(brief_epoch, bool) else None
        wl_withheld = None
        if isinstance(held_cache, dict) and held_cache.get("day") == td:
            held = held_cache.get("held")
            if isinstance(held, dict) and t in held:
                fit = held_cache.get("fit")
                is_fit = (not isinstance(fit, list)
                          or t in {_norm_t(x) for x in fit})
                if not is_fit or held_cache_freshness == FRESH:
                    return _jn(entry_eligibility.journal_hold_note(t, held_cache, td))
                wl_withheld = "changed" if held_cache_freshness == STALE else "unread"
        grow_withheld = False
        if be is not None:
            kw = {"brief_date": brief_date, "today": today, "brief_epoch": be, "epoch": be}
            current = be == epoch
            gh = redeploy_buy_check.grow_ticker_hold(grow, t, **kw)
            if isinstance(gh, dict) and gh.get("reason"):
                if current or gh.get("bucket") in _GROW_MARKET_BUCKETS:
                    return _jn(entry_eligibility.journal_hold_note(t, None, td, grow_hold=gh))
                grow_withheld = True
            gd = redeploy_buy_check.grow_day_hold(grow, **kw)
            if isinstance(gd, dict) and gd.get("reason"):
                if current:
                    return _jn(entry_eligibility.journal_hold_note(t, None, td, grow_entry_hold=gd))
                if gd.get("check") == "trades_unread" or gd.get("phase") == "pre_open":
                    grow_withheld = True
                else:
                    return _jn(entry_eligibility.journal_hold_note(t, None, td, grow_entry_hold=gd))
        if grow_withheld:
            return _jn(text("changed", noun="buy"), withheld=True, refresh=True)
        if wl_withheld is not None:
            return _jn(text(wl_withheld, noun="buy", producer=_WATCHLIST), withheld=True)
        return _jn(None)
    except Exception:
        return _jn(_JOURNAL_FALLBACK, withheld=True)


# ═══════════════ Part 10 (C9a): 📋 Watchlist's sector-overlap caution ═══════════════
_WL_SOFT_NOUN = "sector-overlap caution"
_WL_SOFT_NONE = "No sector-overlap caution decision today: the check couldn't run."


def _wl_sector_set(raw):
    """`raw` (Grow Today's `_grow_today_sectors_cache`) as a set of sector names, or None when it
    isn't a list / tuple / set / frozenset of strings (None = couldn't be read; a bare string is
    never split into letters). Never raises."""
    try:
        if not isinstance(raw, (list, tuple, set, frozenset)):
            return None
        items = list(raw)
        if all(isinstance(x, str) for x in items):
            return set(items)
        return None
    except Exception:
        return None


def _wl_soft_out(grow_sectors, tickers, reason) -> dict:
    if reason is None:
        return {"grow_sectors": grow_sectors, "grow_sector_tickers": tickers, "withheld": False,
                "reason": None, "line": None, "refresh": False}
    if reason == "none":
        line, refresh = _WL_SOFT_NONE, False
    else:
        line, refresh = text(reason, noun=_WL_SOFT_NOUN), True
    return {"grow_sectors": set(), "grow_sector_tickers": None, "withheld": True,
            "reason": reason, "line": line, "refresh": refresh}


def watchlist_soft(read, *, grow_sectors, grow_freshness, grow_sector_tickers=None) -> dict:
    """What 📋 Watchlist may hand the card builder as Grow Today's sector set (the sector-overlap
    caution's input): {"grow_sectors" (set), "grow_sector_tickers", "withheld", "reason", "line",
    "refresh"}. `read` is the verified Act Today read; `grow_sectors` the raw
    `_grow_today_sectors_cache` (None = couldn't be read) and `grow_freshness` its
    `coord_freshness.classify`. Reasons, in this order: a CHANGED book -> "changed"; an UNREAD
    book -> "unread"; a STALE cache -> "changed" (each withheld with a "🔄 Refresh from Home."
    line); sectors that can't be read -> "none" (the check couldn't run, no button); else the set
    stands (a CURRENT book, or an OFFLINE / unknown one, follows the cache's own freshness alone).
    A withheld read hands over an empty set and no ticker map. The caution is a SOFT line only:
    withholding it never changes the card's action. Never raises: an exception reads "none"."""
    try:
        book = _known_book(read)
        state = book.get("state") if book is not None else None
        if state == CHANGED:
            return _wl_soft_out(None, None, "changed")
        if state == UNREAD:
            return _wl_soft_out(None, None, "unread")
        if grow_freshness == STALE:
            return _wl_soft_out(None, None, "changed")
        sectors = _wl_sector_set(grow_sectors)
        if sectors is None:
            return _wl_soft_out(None, None, "none")
        return _wl_soft_out(sectors, grow_sector_tickers, None)
    except Exception:
        return _wl_soft_out(None, None, "none")


def watchlist_soft_line(soft, action) -> str | None:
    """The line a Watchlist card states under its caution block: `soft["line"]` on an ENTER_NOW
    card whatever the reason; on an ENTRY_HELD card only when a refresh is offered (the book
    changed or was unread: a hold that stands needs no extra sentence about a caution that
    couldn't run); None for any other action or a read with no line. Never raises."""
    try:
        if not isinstance(soft, dict):
            return None
        line = soft.get("line")
        if not isinstance(line, str) or not line:
            return None
        if action == "ENTER_NOW":
            return line
        if action == "ENTRY_HELD" and soft.get("refresh") is True:
            return line
        return None
    except Exception:
        return None


# ═══════════════ Part 12 (C11): the one page-top banner ═══════════════
# What a page states, once, at its top (A6 C11, spec c:/tmp/a6_handoff/a6_c11_spec.md incl. its
# adversarial pass). Line A is the page-scope statement; line B is the caption tier
# (`coord_freshness.decide_stale_banner`) for the other stale caches. A DECISION surface states the
# withheld decision; a FIGURE surface (it shows figures from Home's frame and states no Home decision)
# states only that its holdings are from before the last change. An unknown suffix, including "", is a
# decision surface (fail toward the stronger statement). No `$`, `**`, `<` or `>`, and no count.
DECISION_SURFACES = frozenset({"judge", "sm", "aa", "ra", "pa", "an", "wl", "tj", "me", "cw", "ph", "sc"})
_FIGURE_SURFACES = frozenset({"pi", "macro", "tr", "acct", "ec"})
# A page that PRODUCES some registry keys never states those as stale on itself (🎯 My Edge
# re-publishes its own mirrors after its banner): surface suffix -> `PORTFOLIO_DEPENDENT_KEYS` producer.
_SELF_PRODUCER = {"me": "my_edge"}

_NO_DECISION_LAST = f"No decision below from {_HOME}'s last check on anything that depends on your whole book"
_WHY_CHANGED_AFTER_IT = "your holdings or sectors changed after it"
_COULDNT_LOAD = "couldn't load market data for one or more holdings"
_STOP_NAMED = (f" A stop exit {_HOME} called on a name you traded is re-checked from your new share "
               f"count.")
_STOP_ANY = f" A stop exit {_HOME} called is re-checked from your new share count."
_KEPT = f" A call {_HOME} made from one name's own data, on a name you didn't trade, still stands."
_CLAUSE_REFRESH = " and the refresh after your last change didn't finish"
_CLAUSE_FRAME = f" and {_HOME} hasn't rebuilt your holdings since"
_FRAME_STALE_FIG = (f"⚠️ The holdings below are from before your last change: {_HOME} hasn't rebuilt "
                    f"them since. {_TAILS['page']}")
_REFRESH_FIG = (f"⚠️ The holdings below are from before your last change: the refresh after it didn't "
                f"finish. {_TAILS['page']}")
_REFRESH_DEC = (f"⚠️ {_NO_DECISION_LAST}: the refresh after your last change didn't finish. "
                f"{_TAILS['page']}")
_HOLDINGS_UNREAD_TEXT = f"⚠️ No decision below on anything from {_HOME}: your holdings couldn't be read."
_BANNER_EXC_TEXT = (f"⚠️ {_NO_DECISION_LAST}: this page couldn't check it against your holdings. "
                    f"{_TAILS['page']}")
# The same last resort on a figure surface, which states no Home decision.
_BANNER_EXC_FIG_TEXT = (f"⚠️ The holdings below couldn't be checked against your last change. "
                        f"{_TAILS['page']}")


def kept_untouched_count(read):
    """How many of Home's calls still stand on a name you did NOT trade, for the banner's kept
    sentence (A6 C11 review B1): None unless the verified read (`_verified_act_today_read()`) is a
    CHANGED book with a `PartialRead` built on it and a known touched set; else the number of its
    kept active cards whose subject is a non-empty name outside `touched`. `PartialRead.n_kept` is
    NOT this count: it also includes a re-decided stop breach on a traded name. Never raises
    (an exception reads None)."""
    try:
        book = read.get("book") if isinstance(read, dict) else None
        if not isinstance(book, dict) or book.get("state") != CHANGED:
            return None
        p = _partial_on(read)
        touched = _norm_names(book.get("touched"))
        if p is None or touched is None or not isinstance(p.kept, dict):
            return None
        active = p.kept.get("active")
        if not isinstance(active, list):
            return None
        n = 0
        for it in active:
            t = subject(it).upper() if isinstance(it, dict) else ""
            if t and t not in touched:
                n += 1
        return n
    except Exception:
        return None


def _b_out(state, lines, button, frame_notices) -> dict:
    return {"state": state, "lines": tuple(lines), "button": button,
            "frame_notices": bool(frame_notices)}


def _b_line(tone, txt) -> dict:
    return {"tone": tone, "text": txt}


def _b_set(v) -> bool:
    """A failure stamp / message that is present: not None and not the empty string."""
    return v is not None and not (isinstance(v, str) and v == "")


def _b_rebuild(at) -> str:
    """"the rebuild at {at}" for a real stamp, else "the last rebuild" (a junk stamp)."""
    if isinstance(at, str) and at.strip():
        return f"the rebuild at {at.strip()}"
    return "the last rebuild"


def _b_names(touched) -> str:
    """The " or on ..." phrase: None (every holding may be touched) reads "any single holding"."""
    if touched is None:
        return " or on any single holding"
    if not touched:
        return ""
    names = sorted(touched)
    return " or on " + (names[0] if len(names) == 1
                        else ", ".join(names[:-1]) + " and " + names[-1])


def _b_changed_text(touched, clause, stop, kept) -> str:
    return (f"⚠️ {_NO_DECISION_LAST}{_b_names(touched)}: {_WHY_CHANGED_AFTER_IT}{clause}.{stop}{kept} "
            f"{_TAILS['page']}")


def _b_clause(err, outage, outage_at, frame_stale) -> str:
    if err:
        return _CLAUSE_REFRESH
    if outage:
        return f" and {_b_rebuild(outage_at)} {_COULDNT_LOAD}"
    if frame_stale is True:
        return _CLAUSE_FRAME
    return ""


def _b_home_behind(stamps, epoch) -> bool:
    return any(coord_freshness.classify(stamps, epoch, k) == STALE
               for k in coord_freshness.keys_for_producer("home"))


def _b_line_a(decision, bstate, book, holdings_read, frame_current, frame_stale, kept_count,
              err, outage, outage_at, stamps, epoch):
    """(state, text, button) of the page-scope line, or None."""
    tail = _TAILS["page"]
    if not decision:
        if err:
            return "refresh_error", _REFRESH_FIG, "draw"
        if outage:
            opening = _b_rebuild(outage_at)
            opening = opening[:1].upper() + opening[1:]
            return ("outage", f"⚠️ {opening} {_COULDNT_LOAD}, so the holdings below are from its last "
                              f"finished build. {tail}", "draw")
        if frame_stale is True:
            return "frame_stale", _FRAME_STALE_FIG, "draw"
        return None
    if bstate == UNREAD:
        if holdings_read is not True:
            return "holdings_unread", _HOLDINGS_UNREAD_TEXT, "suppress"
        also = f", and {_b_rebuild(outage_at)} {_COULDNT_LOAD}" if outage else ""
        return ("unread", f"⚠️ No decision below on anything from {_HOME}: {_WHY_UNREAD}{also}. {tail}",
                "draw")
    clause = _b_clause(err, outage, outage_at, frame_stale)
    if bstate == CHANGED:
        touched = _norm_names(book.get("touched"))
        # R1: a stop exit is re-decided only from a live frame; touched None (every name) re-decides
        # every stop breach, touched empty (a sector / epoch bump) none.
        stop = ""
        if frame_current is True and (touched is None or len(touched) > 0):
            stop = _STOP_ANY if touched is None else _STOP_NAMED
        kept = ""
        if (touched is not None and isinstance(kept_count, int)
                and not isinstance(kept_count, bool) and kept_count > 0):
            kept = _KEPT
        return "changed", _b_changed_text(touched, clause, stop, kept), "draw"
    # CURRENT / OFFLINE / an unknown book: Home's own caches can still be behind a trade whose
    # memo has not been re-read (the touched-None form: no stop sentence, no kept sentence).
    if _b_home_behind(stamps, epoch):
        return "changed", _b_changed_text(None, clause, "", ""), "draw"
    if err:
        return "refresh_error", _REFRESH_DEC, "draw"
    if outage:
        opening = _b_rebuild(outage_at)
        opening = opening[:1].upper() + opening[1:]
        return ("outage", f"⚠️ {opening} {_COULDNT_LOAD}, so anything below is from {_HOME}'s last "
                          f"finished check. {tail}", "draw")
    return None


def _b_line_b(surf, stamps, epoch, line_a_drawn):
    """(tone, text) of the caption tier, or None: the STALE caches this surface reads, less the keys
    its own page produces and, under line A, Home's keys (line A already states those)."""
    nf = coord_freshness.not_fresh_keys(stamps, epoch, coord_freshness.keys_for_surface(surf))
    self_prod = _SELF_PRODUCER.get(surf)
    keep = {}
    for k, v in nf.items():
        if v != STALE:
            continue
        prod = coord_freshness.PORTFOLIO_DEPENDENT_KEYS.get(k, {}).get("producer")
        if self_prod is not None and prod == self_prod:
            continue
        if line_a_drawn and prod == "home":
            continue
        keep[k] = v
    decided = coord_freshness.decide_stale_banner(keep)
    if not decided:
        return None
    sev, msg = decided
    return ("warning", "⚠️ " + msg) if sev == "warn" else ("caption", msg)


def banner(*, surface, book, holdings_read, frame_current, frame_stale, refresh_error, outage_at,
           stamps, epoch, kept_count) -> dict:
    """The page-top banner for one surface: {"state", "lines", "button", "frame_notices"}.

    `surface` is the `_render_portfolio_stale_banner` key suffix; `book` is `book_state`'s dict (a
    junk book reads as unknown); `holdings_read` is whether the live holdings signature could be read;
    `frame_current` is `_frame_current()` and `frame_stale` is `_portfolio_snapshot_stale()` (True /
    False); `refresh_error` / `outage_at` are the session's `_refresh_error` / `_home_data_outage_at`
    (None or "" = none); `stamps` / `epoch` are the coordination stamps and epoch; `kept_count` is the
    count of Home's calls that still stand on untouched names (an int above 0, else no sentence).

    "state": "changed", "unread", "holdings_unread", "refresh_error", "outage" or "frame_stale" (line A
    drawn), "caption" (line B only) or None. "lines": 0-2 {"tone": "warning" | "caption", "text"}, line
    A first. "button": "draw" (the page draws 🔄 Refresh from Home), "suppress" (it claims the slot and
    draws none: the holdings couldn't be read) or None (a caption never draws one). "frame_notices":
    whether the page also states its dropped-holdings / withheld notices (False under a rebuild
    failure, which already says the figures are old).

    A decision surface (`DECISION_SURFACES` and any unknown suffix) states, in order: the book is
    UNREAD (holdings unreadable reads "holdings_unread"); CHANGED; Home's own caches behind the book on
    a CURRENT / OFFLINE / unknown one (the touched-None "changed" line; OFFLINE with nothing stale says
    nothing); a failed refresh; a failed rebuild. A figure surface states only a failed refresh, a
    failed rebuild or a frame behind the live holdings, never a Home decision. Line B is the caption
    tier for the other stale caches. Pure; never raises: an exception reads the generic "changed" line
    with the Refresh button (fail closed); a figure surface reads its own fallback line instead (state
    "figure_unchecked": the holdings below couldn't be checked against the last change, no Home decision)."""
    try:
        surf = surface if isinstance(surface, str) else ""
        decision = surf not in _FIGURE_SURFACES
        bstate = book.get("state") if isinstance(book, dict) else None
        err, outage = _b_set(refresh_error), _b_set(outage_at)
        a = _b_line_a(decision, bstate, book, holdings_read, frame_current, frame_stale,
                      kept_count, err, outage, outage_at, stamps, epoch)
        b = _b_line_b(surf, stamps, epoch, a is not None)
        lines = []
        if a is not None:
            lines.append(_b_line("warning", a[1]))
        if b is not None:
            lines.append(_b_line(b[0], b[1]))
        if a is not None:
            return _b_out(a[0], lines, a[2], not outage)
        return _b_out("caption" if b is not None else None, lines, None, not outage)
    except Exception:
        if isinstance(surface, str) and surface in _FIGURE_SURFACES:
            # a figure surface states no Home decision, even as a last resort
            return _b_out("figure_unchecked", [_b_line("warning", _BANNER_EXC_FIG_TEXT)], "draw", True)
        return _b_out(CHANGED, [_b_line("warning", _BANNER_EXC_TEXT)], "draw", True)


# ═══════════════ Part 13 (C11b): the three folds that ride with the banner ═══════════════
HOME_OFFLINE_TEXT = f"No decision today: {_WHY_OFFLINE}. 🔄 Refresh Signals retries the build."
_JUDGE_NO_LINE = "No coherence decision: the Judge's line couldn't be built."


def judge_overall(line, book, opinions_freshness) -> dict:
    """What 🧑‍⚖️ The Judge's overall line may state: {"text", "withheld"}. The line is built from the
    opinion list Home published (`_judgment_opinions_today`), so after a trade it stands only when
    that list is fresh and the book is not CHANGED / UNREAD. CHANGED book -> the changed text; UNREAD
    book -> the unread text; a STALE list on any other book -> the changed text; an ABSENT list ->
    the unread text with the no-button tail ("Open 🏠 Home."); a non-str / empty line -> "No coherence
    decision: the Judge's line couldn't be built."; a FRESH list on a CURRENT / OFFLINE / unknown book
    -> the line stands. Never raises."""
    try:
        bstate = book.get("state") if isinstance(book, dict) else None
        if bstate == CHANGED:
            return {"text": text("changed", noun="coherence"), "withheld": True}
        if bstate == UNREAD:
            return {"text": text("unread", noun="coherence"), "withheld": True}
        if opinions_freshness == STALE:
            return {"text": text("changed", noun="coherence"), "withheld": True}
        if opinions_freshness == coord_freshness.ABSENT:
            return {"text": text("unread", noun="coherence", surface=None), "withheld": True}
        if not isinstance(line, str) or not line.strip():
            return {"text": _JUDGE_NO_LINE, "withheld": True}
        if opinions_freshness == FRESH:
            return {"text": line, "withheld": False}
        return {"text": text("unread", noun="coherence", surface=None), "withheld": True}
    except Exception:
        return {"text": _JUDGE_NO_LINE, "withheld": True}


def risk_sector_title(sector) -> str:
    """The 🔗 Risk Analysis sector card's title: "{sector} sector cap", or "Sector cap" when the sector
    is blank or unreadable. Never raises."""
    try:
        s = str(sector).strip() if sector is not None else ""
    except Exception:
        s = ""
    return f"{s} sector cap" if s else "Sector cap"

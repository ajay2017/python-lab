"""A6 StaleAfterTradeShowsDecisions: what a page may still state after the book changed since 🏠 Home's last check (docs/plans/lane-b-design-risk-check.md §2).

Part 1 (pure core): `book_state` says whether Home's Brief memo is still the Brief for
today's book (CURRENT), was built before the book changed (CHANGED, with the touched and
sold names when they can be told), was not built today / not read (UNREAD) or could not be
checked (OFFLINE). `frame_current` says whether a page's own frame still matches the live
holdings. `CALL_SCOPE` / `call_scope` place each Act / review / hold call at the name level
(decided from that name's own data), the book level (depends on the whole book) or KEEP.
`precedence` orders the reasons a page withholds. `text` is the one wording source for
every withheld-decision sentence (OQ1, owner 2026-12-23).

Pure: no Streamlit, no clock, no I/O. "Now" is passed in. Every function catches its own
exceptions and never raises; a failure reads as the cautious state (OFFLINE / BOOK / False).
"""
from __future__ import annotations

import math
from datetime import date, datetime
from zoneinfo import ZoneInfo

from stock_analyzer import decision_bucket
from stock_analyzer.act_today_view import is_offline_brief
from stock_analyzer.coord_freshness import FRESH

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
    a NAME call with no subject ticker is BOOK. Never raises (an exception reads BOOK)."""
    try:
        if not isinstance(item, dict) or lane not in CALL_SCOPE:
            return BOOK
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
            return (f"{head} today: 🏠 Act Today couldn't be built, so today's sales "
                    "couldn't be checked.")
        if producer != "home":
            page = str(producer).strip()
            if page == _INTELLIGENCE:
                return (f"{head}: your holdings or sectors changed after {page}'s last "
                        f"factor read. Reload factor exposure on {page} to re-check.")
            if reason == "unread":
                return f"{head}: {page} hasn't checked today's holdings yet. Open {page} to re-check."
            return (f"{head}: your holdings or sectors changed after {page}'s last check. "
                    f"Open {page} to re-check.")
        tail = _TAILS.get(surface, _NO_BUTTON_TAIL) if isinstance(surface, str) else _NO_BUTTON_TAIL
        if reason == "unread":
            return f"{head}: {_HOME} hasn't checked today's holdings yet. {tail}"
        t = str(ticker or "").strip().upper() if ticker is not None else ""
        if sold and t:
            return f"{head}: {t} sold since {_HOME}'s last check. {tail}"
        return f"{head}: your holdings or sectors changed after {_HOME}'s last check. {tail}"
    except Exception:
        return ("No decision today: 🏠 Act Today couldn't be built, so today's sales "
                "couldn't be checked.")

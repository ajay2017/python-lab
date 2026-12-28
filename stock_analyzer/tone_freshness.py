"""How fresh and usable 🏠 Home's market-tone read is, for the pages that borrow it
(buy-check C4a, docs/plans/entry-fail-closed-c4-spec.md; owner U1 2026-11-27).

📋 Watchlist / 📈 Analysis / 📡 Signals reuse Home's read of the S&P 500 only
while it is **under ``TONE_HOME_READ_MAX_AGE_MINUTES`` old AND from the same
trading session as now** (a read taken before 09:30 stops counting at 09:30).
Otherwise they read the S&P live; if that also fails the new-entry check HOLDS
(``tone_unread``), it never falls back to the old read and never reads an
unreadable market as a flat day.

Pure: no clock (``now_et`` is always passed in), no streamlit, no db.  It must
NOT import ``entry_eligibility`` (that module imports this one).  Every
comparison against ``TONE_HOME_READ_MAX_AGE_MINUTES`` lives here, never in
app.py.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from stock_analyzer import session_label
from stock_analyzer import session_phase
from stock_analyzer.data import is_trading_day
from stock_analyzer.constants import (
    BRIEF_AUTO_REFRESH_MINUTES,
    MARKET_TONE_BEAR_PCT,
    TONE_HOME_READ_MAX_AGE_MINUTES,
)

# ToneFlipCaptionWrongRule (owner-approved wording 2026-12-28): the bear-day hold's only rule
# (the tone classifier: the S&P 500's change in its latest session at or below
# MARKET_TONE_BEAR_PCT), built from the constant so no surface hand-types the figure.
BEAR_RULE = f"the S&P 500 is down {abs(MARKET_TONE_BEAR_PCT):g}% or more in its latest session"
# When the bear hold lifts (no trailing period: each surface adds its own punctuation).
HOLD_LIFTS = "This hold lifts on the first Grow Today build where it isn't"

_ET = ZoneInfo("America/New_York")

# home_read_state states
STATE_USABLE = "usable"
STATE_NOT_TODAY = "not_today"
STATE_FAILED = "failed"
STATE_AGED = "aged"
STATE_OTHER_SESSION = "other_session"
STATE_NO_READ_TIME = "no_read_time"
STATE_UNREADABLE = "unreadable"

# `why` values carried on a resolved tone state (None = Home's read was used).
WHY_HOME_NOT_TODAY = "home_not_today"
WHY_HOME_AGED = "home_aged"
WHY_HOME_OTHER_SESSION = "home_other_session"
WHY_HOME_FAILED = "home_failed"
WHY_HOME_UNREADABLE = "home_unreadable"
WHY_LIVE_FAILED = "live_failed"

_STATE_TO_WHY = {
    STATE_NOT_TODAY: WHY_HOME_NOT_TODAY,
    STATE_FAILED: WHY_HOME_FAILED,
    STATE_AGED: WHY_HOME_AGED,
    STATE_OTHER_SESSION: WHY_HOME_OTHER_SESSION,
    STATE_NO_READ_TIME: WHY_HOME_UNREADABLE,
    STATE_UNREADABLE: WHY_HOME_UNREADABLE,
}


def _finite(x) -> bool:
    """A real, finite number (NaN / inf / bool / None / str are not)."""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _aware(dt) -> bool:
    return (isinstance(dt, datetime) and dt.tzinfo is not None
            and dt.tzinfo.utcoffset(dt) is not None)


def _result(state, read_at=None, age_min=None) -> dict:
    return {"state": state, "read_at": read_at, "age_min": age_min}


def home_read_state(home_ctx, home_is_today, now_et) -> dict:
    """``{"state", "read_at", "age_min"}`` for Home's market-tone read.

    ``state`` is ``usable`` only when Home was built today, its read succeeded
    (``tone_available is True``, a tone, a finite ``sp500_pct``), the read time
    ``tone_read_at`` is an aware datetime, it is not later than ``now_et``, it is
    STRICTLY under ``TONE_HOME_READ_MAX_AGE_MINUTES`` old (the Home watchdog
    rebuilds at >= that age) and it falls in the same price-move session as
    ``now_et``.  Otherwise, in this order: ``not_today`` (Home not built today),
    ``failed`` (Home's own read failed or its % isn't finite), ``no_read_time``
    (no ``tone_read_at`` key), ``unreadable`` (naive / garbage time, or one later
    than ``now_et``: same server clock, so a future time is bad data), ``aged``,
    ``other_session``.  ``read_at`` is the aware read time when it was readable;
    ``age_min`` the age in minutes when it could be computed.

    Ages use UTC subtraction so the repeated DST hour is exact (same-zone
    aware subtraction would read it as wall-clock).  Never raises."""
    try:
        if not home_is_today:
            return _result(STATE_NOT_TODAY)
        if not (
            isinstance(home_ctx, dict)
            and home_ctx.get("tone_available") is True
            and home_ctx.get("tone") is not None
            and _finite(home_ctx.get("sp500_pct"))
        ):
            return _result(STATE_FAILED)
        if "tone_read_at" not in home_ctx:
            return _result(STATE_NO_READ_TIME)
        read_at = home_ctx.get("tone_read_at")
        if not _aware(read_at) or not _aware(now_et):
            return _result(STATE_UNREADABLE)
        delta_s = (now_et.astimezone(timezone.utc)
                   - read_at.astimezone(timezone.utc)).total_seconds()
        if delta_s < 0:
            return _result(STATE_UNREADABLE)
        age_min = delta_s / 60.0
        if delta_s >= TONE_HOME_READ_MAX_AGE_MINUTES * 60:
            return _result(STATE_AGED, read_at, age_min)
        if (session_label.price_move_session(read_at.astimezone(_ET))
                != session_label.price_move_session(now_et.astimezone(_ET))):
            return _result(STATE_OTHER_SESSION, read_at, age_min)
        return _result(STATE_USABLE, read_at, age_min)
    except Exception:
        return _result(STATE_UNREADABLE)


def why_for_state(state) -> "str | None":
    """The ``why`` a resolved tone state carries when Home's read wasn't used."""
    return _STATE_TO_WHY.get(state)


# ── Wording ──────────────────────────────────────────────────────────────────
def _clock(dt) -> "str | None":
    try:
        d = dt.astimezone(_ET) if _aware(dt) else dt
        hour = d.hour % 12 or 12
        return f"{hour}:{d.minute:02d} {'AM' if d.hour < 12 else 'PM'}"
    except Exception:
        return None


def clock_text(dt) -> "str | None":
    """"9:40 AM" (ET) for an aware datetime (a naive one is read as ET), else None.
    The public wrapper over `_clock` for other modules' wording. Never raises."""
    return _clock(dt)


def unread_reason(ts=None) -> str:
    """The short hold reason when the market move couldn't be read."""
    return "the market move couldn't be read"


def unread_detail(ts) -> str:
    """One sentence saying why no usable read exists, from the tone state's
    ``why`` (and Home's read time when it had one).  Never raises."""
    ts = ts if isinstance(ts, dict) else {}
    why = ts.get("why")
    clock = _clock(ts.get("home_read_at"))
    home = f"Home's read from {clock} ET" if clock else "Home's read"
    n = TONE_HOME_READ_MAX_AGE_MINUTES
    # IndexReadMissingSession C4: the live read's own cause (additive `cause` key, a non-empty
    # str only) turns "...read failed." into "...read failed: Yahoo has no S&P 500 close for
    # Tue Dec 22." Home's own failure keeps its sentence (the cause is the live read's).
    cause = ts.get("cause")
    tail = f": {cause}." if isinstance(cause, str) and cause.strip() else "."
    if why == WHY_HOME_AGED:
        return f"{home} is more than {n:g} minutes old and a fresh S&P 500 read failed{tail}"
    if why == WHY_HOME_OTHER_SESSION:
        return f"{home} is from an earlier session and a fresh S&P 500 read failed{tail}"
    if why == WHY_HOME_UNREADABLE:
        return f"{home} has no readable time and a fresh S&P 500 read failed{tail}"
    if why == WHY_HOME_FAILED:
        return ("🏠 Home's Brief couldn't read the S&P 500 this run, so its new "
                "picks are held too.")
    if why == WHY_HOME_NOT_TODAY:
        return f"🏠 Home's Brief isn't built today and the S&P 500 read failed{tail}"
    return f"The S&P 500 read failed{tail}"


def unread_cause(market_context) -> "str | None":
    """The Brief's own cause for an unread market move (``tone_unread_cause``: a non-empty
    str, e.g. "Yahoo has no S&P 500 close for Tue Dec 22"), else None. Never raises."""
    try:
        c = market_context.get("tone_unread_cause") if isinstance(market_context, dict) else None
        return c.strip() if isinstance(c, str) and c.strip() else None
    except Exception:
        return None


def session_phrase(ts) -> "str | None":
    """``session_label.move_when_phrase`` ("in the last session (Wed Nov 25)")
    when the read's S&P move belongs to an earlier session than its own date,
    else None (today's move, no usable time, or a non-datetime).  Never raises."""
    try:
        as_of = ts.get("as_of") if isinstance(ts, dict) else None
        if not isinstance(as_of, datetime):
            return None
        d = as_of.astimezone(_ET) if _aware(as_of) else as_of
        is_today, _day = session_label.price_move_session(d)
        if is_today:
            return None
        return session_label.move_when_phrase(d)
    except Exception:
        return None


# ── Grow Today's own hold (buy-check C4b) ────────────────────────────────────
# `grow_entry_hold` is the ONE decision "Grow Today may not make a new-position,
# ETF or add call right now".  It reads the market context Home / the cron built
# and the date the Brief is for; it reads no clock.
CHECK_UNREAD = "tone_unread"
CHECK_NOT_TODAY = "tone_not_today"

_NEXT_SESSION_WALK_DAYS = 10   # bounded so a broken calendar can never loop forever


def _open_text() -> str:
    t = session_label.SESSION_OPEN
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'} ET"


def _day_text(d) -> str:
    """"Wed Nov 25" (no %-d: Windows-safe)."""
    return f"{d.strftime('%a %b')} {d.day}"


def _next_session_after(today: date) -> "date | None":
    """The first trading day strictly after `today`, or None inside the bounded walk."""
    d = today
    for _ in range(_NEXT_SESSION_WALK_DAYS):
        d = d + timedelta(days=1)
        if is_trading_day(d):
            return d
    return None


def tone_unread(market_context) -> bool:
    """True when the context says the S&P 500 read didn't happen: not a dict,
    ``tone_available`` False, or True with a % that isn't a finite number, or a
    ``tone_read_at`` key that is present but not an aware datetime.  A context
    with no ``tone_available`` key at all (legacy / tests) is NOT unread."""
    if not isinstance(market_context, dict):
        return True
    avail = market_context.get("tone_available")
    if avail is False:
        return True
    if avail is True and not _finite(market_context.get("sp500_pct")):
        return True
    if "tone_read_at" in market_context and not _aware(market_context.get("tone_read_at")):
        return True
    return False


def _unread_hold(also=None, cause=None) -> dict:
    """The `tone_unread` hold.  ``also`` is the time hold (`_not_today_hold`) that would
    ALSO hold the day (before the open, on a closed day, or after the close): its clears
    are merged ("once the S&P 500 read succeeds, and on Wed Dec 2 after the open") so the
    banner never says the picks return the moment the read succeeds when they wouldn't.
    The unread hold still binds; a merged one also carries the time hold's ``phase``."""
    reason = unread_reason()
    clears = "once the S&P 500 read succeeds"
    extra = {}
    if (isinstance(also, dict) and also.get("check") == CHECK_NOT_TODAY
            and also.get("phase") in _MERGED_PHASES and also.get("clears_when")):
        clears = f"{clears}, and {also['clears_when']}"
        extra = {"phase": also["phase"]}
    if isinstance(cause, str) and cause.strip():
        # IndexReadMissingSession C3: the cause is named and the banner states when the move
        # is re-read (only when a time hold was merged), never that buys return (the trend
        # hold may also bind, so "once the read succeeds" would over-promise). Only the
        # banner and the additive `cause` key change; check / reason / clears_when don't.
        cause = cause.strip()
        banner = (f"⏸ New picks, ETF picks and adds are held: {cause}, so Grow "
                  f"Today can't tell a flat day from a falling one.")
        if extra:
            banner += f" The market move is read again {also['clears_when']}."
        return {
            "check": CHECK_UNREAD,
            "reason": reason,
            "clears_when": clears,
            "banner": banner,
            "session": None,
            "cause": cause,
            **extra,
        }
    return {
        "check": CHECK_UNREAD,
        "reason": reason,
        "clears_when": clears,
        "banner": (f"⏸ New picks, ETF picks and adds are held: {reason}, so Grow "
                   f"Today can't tell a flat day from a falling one. They return {clears}."),
        "session": None,
        **extra,
    }


CLEARS_READ_AGAIN = "when the market move is read again"

# `phase` on a `tone_not_today` hold (round (b) C1): which time condition holds the day.
PHASE_PRE_OPEN = "pre_open"
PHASE_AFTER_CLOSE = "after_close"
PHASE_CLOSED_DAY = "closed_day"
PHASE_EARLIER_DAY = "earlier_day"
# The phases whose clears an unread hold merges ("earlier_day" clears are just "read again").
_MERGED_PHASES = (PHASE_PRE_OPEN, PHASE_AFTER_CLOSE, PHASE_CLOSED_DAY)


def _not_today_hold(read_et, today_d, now_et=None) -> "dict | None":
    """The `tone_not_today` hold for a read taken at `read_et` (an aware ET
    datetime) when the Brief is for `today_d`, or None when the read is from
    today's own session and today's session hasn't closed.  ONE wording helper
    for Grow Today's hold and the redeploy headline's deferral (`redeploy_grow_hold`).

    AfterCloseNoHold (owner fix (a), 2026-11-30): a read from today's session is held
    from the session close on (`session_phase.session_close`: 16:00 ET, or the half-day
    close), exactly as before the open.  The close is judged on `now_et` when it is an
    aware datetime, else on the read's own time (the cron and Home stamp the read at
    build time).  Every hold carries a ``phase``.  RAISES when the calendar can't give
    today's close: the callers fail CLOSED."""
    is_today, sess = session_label.price_move_session(read_et)
    if is_today and sess == today_d:
        t = now_et.astimezone(_ET) if _aware(now_et) else read_et
        if t < session_phase.session_close(today_d):
            return None
        nxt = _next_session_after(today_d)
        reason = "today's session has closed"
        clears = (f"on {_day_text(nxt)} after the open" if nxt is not None
                  else "at the next session's open")
        return {
            "check": CHECK_NOT_TODAY,
            "reason": reason,
            "clears_when": clears,
            "banner": f"⏸ No new picks, ETF picks or adds yet: {reason}. They return {clears}.",
            "session": sess.isoformat(),
            "phase": PHASE_AFTER_CLOSE,
        }
    sess_text = _day_text(sess) if isinstance(sess, date) else "an earlier session"
    read_day = read_et.date()
    phase = PHASE_EARLIER_DAY
    if read_day != today_d:
        # A read dated before (or, across a midnight-straddling build, after)
        # `today`: its move is another day's, whatever the clock says now.
        which = "an earlier" if read_day < today_d else "a different"
        reason = (f"the market read is from {which} day — the latest move it "
                  f"carries is {sess_text}'s")
        clears = CLEARS_READ_AGAIN
    elif is_trading_day(today_d):
        reason = f"today's session hasn't opened yet — the latest move is {sess_text}'s"
        clears = f"after the {_open_text()} open"
        phase = PHASE_PRE_OPEN
    else:
        phase = PHASE_CLOSED_DAY
        nxt = _next_session_after(today_d)
        reason = f"the market is closed today — the latest move is {sess_text}'s"
        clears = (f"on {_day_text(nxt)} after the open" if nxt is not None
                  else "at the next session's open")
    return {
        "check": CHECK_NOT_TODAY,
        "reason": reason,
        "clears_when": clears,
        "banner": f"⏸ No new picks, ETF picks or adds yet: {reason}. They return {clears}.",
        "session": sess.isoformat() if isinstance(sess, date) else None,
        "phase": phase,
    }


def redeploy_grow_hold(home_grow_hold, tone_state, today, now_et=None) -> "dict | None":
    """The Grow Today hold the redeploy headline defers to (owner rule #14: the
    headline defers to Grow Today).  `home_grow_hold` (🏠 Home's Brief
    `grow_today["entry_hold"]`) when it is a dict; else, when `tone_state` is an
    available tone read whose `as_of` (an aware datetime) is not today's session,
    the same `tone_not_today` hold Grow Today would make from that read; else None
    (an unavailable tone has its own "couldn't be read" wording).

    The headline judges "now", not only its tone read (round (b) C1, `now_et`: an aware
    datetime, else the page read's own time): the page's own time hold ``own =
    _not_today_hold(page_read, today, now_et)`` meets a Home `tone_not_today` hold.
    ``own`` None (a post-open read before the close) drops a STALE Home hold, because its
    "returns after the open" is no longer true (📡 Signals reads a cached Home Brief);
    ``own`` in a different phase than Home's (a cached pre-open Home hold seen after the
    close) replaces it, so the wording is today's; the same phase keeps Home's (it may
    carry the trend ``also_check``).  A Home `tone_unread` hold always passes through,
    and with no Home hold ``own`` is the answer.  On 🏠 Home itself the hold and
    `tone_state` come from the same build, so the phases agree and behaviour there is
    unchanged.  No clock; never raises, and an exception FAILS CLOSED (an unread-style
    hold, never None)."""
    try:
        today_d = today.date() if isinstance(today, datetime) else today
        as_of = tone_state.get("as_of") if isinstance(tone_state, dict) else None
        page_read = (
            as_of.astimezone(_ET)
            if isinstance(tone_state, dict) and tone_state.get("available") is True
            and _aware(as_of) else None
        )
        if isinstance(home_grow_hold, dict):
            if home_grow_hold.get("check") == CHECK_NOT_TODAY and page_read is not None:
                own = _not_today_hold(page_read, today_d, now_et)
                if own is None:
                    return None
                if own.get("phase") != home_grow_hold.get("phase"):
                    return own
            return home_grow_hold
        if page_read is None:
            return None
        return _not_today_hold(page_read, today_d, now_et)
    except Exception:
        return _unread_hold()


def grow_entry_hold(market_context, today, now_et=None) -> "dict | None":
    """``None`` when Grow Today may call new entries, else a JSON-safe dict of
    strings ``{"check", "reason", "clears_when", "banner", "session"}`` (a
    ``tone_not_today`` hold, or an unread one that merged a time hold's clears, also
    carries ``"phase"``; an unread one whose context carries ``tone_unread_cause`` also
    carries ``"cause"`` and a banner that names it).

    ``tone_unread``: the S&P 500 read failed (or is unusable): never a flat day.
    ``tone_not_today`` (owner U2, 2026-11-27): the read's price-move session is
    not today's, i.e. a pre-open build, a weekend / holiday, or a read from an
    earlier day: the move it carries is another session's, so ETF picks and adds
    (the scan's picks are held by the scan-freshness gate) wait for today's open.
    ``tone_not_today`` also holds from the session close on (AfterCloseNoHold, owner fix
    (a) 2026-11-30; phase ``after_close``), judged on ``now_et`` when given, else on the
    read's own time (the cron and Home set ``tone_read_at`` at build time).  A context
    with no ``tone_available`` and no ``tone_read_at`` key (legacy / tests) is not held.
    ``today`` is a date; no clock is read here.  Never raises and fails CLOSED: a context
    it can't judge is an unread one."""
    try:
        today_d = today.date() if isinstance(today, datetime) else today
        if tone_unread(market_context):
            return _unread_hold(also=_time_hold_for_unread(market_context, today_d, now_et),
                                cause=unread_cause(market_context))
        if "tone_read_at" not in market_context:
            return None            # legacy context: no read time to judge
        return _not_today_hold(market_context["tone_read_at"].astimezone(_ET), today_d, now_et)
    except Exception:
        return _unread_hold()


def _time_hold_for_unread(market_context, today_d, now_et) -> "dict | None":
    """The time hold an UNREAD context would also be under, for `_unread_hold(also=)`:
    only when the context carries an aware ``tone_read_at`` (both app fallbacks, the failed
    read and the except path, set one since ToneExceptNoReadAt, 2026-12-01, so the merge
    applies on both).  None on any trouble."""
    try:
        read_at = market_context.get("tone_read_at") if isinstance(market_context, dict) else None
        if not _aware(read_at):
            return None
        return _not_today_hold(read_at.astimezone(_ET), today_d, now_et)
    except Exception:
        return None


# ── Pure view builders (app.py renders what they return) ─────────────────────
def _count_setups(grow) -> int:
    n = 0
    if isinstance(grow, dict):
        for k in ("new_picks", "add_positions"):
            v = grow.get(k)
            n += len(v) if isinstance(v, (list, tuple)) else 0
    return n


def lane_sized_count(grow) -> int:
    """C3b-7: how many buy cards 🏠 Home's 📋 From your Watchlist block shows WITH a size today,
    read through the block's own reader (``watchlist_lane_view.shown_buys``), so the count never
    includes a card the block hides. 0 on anything malformed, an unread / held / closed lane, or a
    lane that isn't there. Never raises."""
    try:
        # The block's own reader (one detector for every lane count). Imported here: watchlist_lane_view
        # imports hold_reasons, which imports this module.
        from stock_analyzer import watchlist_lane_view
        return sum(1 for sh in watchlist_lane_view.shown_buys(grow).values() if sh is not None)
    except Exception:
        return 0


def grow_count_text(grow) -> str:
    """The Today's Actions card's Grow Today line (no emoji): "Grow Today held"
    when Grow Today is holding every entry (never "0 Grow Today"), else
    "<n> Grow Today" over picks + adds, plus " · <k> Watchlist" when k sized Watchlist
    lane buys stand today (C3b-7, `lane_sized_count`)."""
    if isinstance(grow, dict) and isinstance(grow.get("entry_hold"), dict):
        return "Grow Today held"
    text = f"{_count_setups(grow)} Grow Today"
    k = lane_sized_count(grow)
    return f"{text} · {k} Watchlist" if k > 0 else text


def grow_header_view(grow, tone) -> dict:
    """``{"held", "count", "subtitle"}`` for the Grow Today header.

    ``count`` is the header suffix (" (held)", " (3 setups)" or ""); ``subtitle``
    the tone line (a hold names itself instead of any tone line).  The "cleared every
    check" line is NOT here any more: round (b) C2 moved it to
    ``entry_day_view.day_state(...)["header"]`` (it says whether the picks have a size
    today; GrowClearedNoPicks and GrowRrUndisclosed (b) moved with it)."""
    g = grow if isinstance(grow, dict) else {}
    hold = g.get("entry_hold")
    if isinstance(hold, dict):
        why = hold.get("reason") or "the market move isn't usable"
        return {"held": True, "count": " (held)",
                "subtitle": f"New picks and adds are held: {why}."}
    n = _count_setups(g)
    count = f" ({n} setup{'' if n == 1 else 's'})" if n else ""
    subtitle = ("New buys and adds are held." if tone == "bear" else
                "High-conviction only — elevated caution in effect." if tone == "flat" else "")
    return {"held": False, "count": count, "subtitle": subtitle}


def bear_hold_caption(read_at, today, now_et=None) -> str:
    """The bear-day hold's caption: the rule, and when the S&P 500 is read again.

    ToneFlipCaptionWrongRule, owner wording 2026-12-28; it replaces the app.py caption that
    named a trend line and volatility.  ``read_at`` is the tone read's time (Home's market
    context ``tone_read_at``, an aware datetime), ``today`` the ET Brief date (a date or
    datetime), ``now_et`` an aware datetime or None (same convention as `_not_today_hold`).
    "This hold lifts" names only the bear hold (``trend_hold.bear_caption`` renders its own
    "Also held" line below).  A read time or date it can't use, or any calendar failure,
    returns the bare rule with no timing claim.  No clock; never raises."""
    base = f"No new buys or adds while {BEAR_RULE}."
    try:
        if not _aware(read_at):
            return base
        today_d = today.date() if isinstance(today, datetime) else today
        if not isinstance(today_d, date):
            return base
        h = _not_today_hold(read_at.astimezone(_ET), today_d, now_et)
        if h is None:
            return (f"{base} {HOLD_LIFTS}: Grow Today rebuilds every "
                    f"{BRIEF_AUTO_REFRESH_MINUTES} minutes in market hours while this page is "
                    "open (📌 Built at, above), or now with 🔄 Refresh Signals.")
        phase = h.get("phase")
        sess = h.get("session")
        day = _day_text(date.fromisoformat(sess)) if sess else None
        if phase in _MERGED_PHASES:
            if day is None:
                return f"{base} The S&P 500 is read again {h['clears_when']}."
            return f"{base} That was {day}'s move; the S&P 500 is read again {h['clears_when']}."
        if phase == PHASE_EARLIER_DAY:
            if day is None:
                return f"{base} Grow Today reads the S&P 500 again at its next build."
            return (f"{base} That was {day}'s move; Grow Today reads the S&P 500 again "
                    "at its next build.")
        return base
    except Exception:
        return base


def _held_day_label(day_state):
    """``(label, card_tone)`` when Grow Today's own day state (``entry_day_view.day_state``)
    says the day is held ("held" / "protect") or the Brief didn't build ("offline"), else
    None.  Never raises (a non-dict or malformed state is None)."""
    try:
        state = day_state.get("state") if isinstance(day_state, dict) else None
        if state in ("held", "protect"):
            return "⏸ New Entries Held", "held"
        if state == "offline":
            return "⚪ No Buy Decision — Today's Brief Didn't Build", "held"
    except Exception:
        pass
    return None


def tone_card_view(market_context, now_et, *, day_state=None) -> dict:
    """What the Home market-tone card shows, from the Brief's market context.

    ``{"tone_key", "card_tone", "label", "sp_line", "nq_line", "date_text", "is_stale",
    "last_close_text", "note"}``.  ``tone_key`` is the raw tone: "bull" / "bear" / "flat",
    or "unread" when the S&P read failed (then the label never says "Hold Steady —
    Mixed Market", the S&P line has no %, ``nq_line`` is None and ``note`` says the
    picks are held).  ``card_tone`` is the card's colour key: ``tone_key``, except "held"
    when ``day_state`` (batch 1b C1c, ToneLabelGrowthOnHeldDay) says Grow Today is not
    picking today: a bull / flat read on a held / protect day is labelled "⏸ New Entries
    Held" and on an offline day "⚪ No Buy Decision — Today's Brief Didn't Build", so
    "Growth Mode" appears only when Grow Today is not holding the day.  An unread or bear
    tone keeps its own label; ``day_state`` None (or not a dict) is the label the raw tone
    gives.  ``is_stale`` / ``last_close_text`` come from
    ``session_label.price_move_session`` (it knows holidays): True and the last
    completed session ("Wed Nov 25") before the open and on a closed day.
    ``date_text`` is today's date plus " · data as of ..." when stale.  On a read tone
    an unread NASDAQ row says "Nasdaq — not read" (``nasdaq_available`` False, or no
    finite ``nasdaq_pct``).  Never raises."""
    ctx = market_context if isinstance(market_context, dict) else {}
    try:
        is_today, last = session_label.price_move_session(now_et)
    except Exception:
        is_today, last = True, None
    stale = not is_today
    last_text = last.strftime("%a %b %d") if stale and isinstance(last, date) else None
    try:
        date_text = now_et.strftime("%A, %B %d %Y")
    except Exception:
        date_text = ""
    if stale and last_text:
        date_text += f" · data as of {last_text}"
    base = {"is_stale": stale, "last_close_text": last_text, "date_text": date_text}
    if tone_unread(market_context):
        _cause = unread_cause(market_context)
        return {**base, "tone_key": "unread", "card_tone": "unread",
                "label": "⚠️ Market Move Not Read",
                "sp_line": "S&P 500 — not read", "nq_line": None,
                "note": (f"{_cause}, so new picks, ETF picks and adds are held."
                         if _cause else
                         "Market move couldn't be read this run — new picks, ETF picks "
                         "and adds are held until it can be.")}
    tone = ctx.get("tone", "flat")
    tone = tone if tone in ("bull", "bear") else "flat"
    label = ("📈 Growth Mode — Markets Up" if tone == "bull" else
             "🛡️ Protect Mode — Markets Down" if tone == "bear" else
             "📊 Hold Steady — Mixed Market")
    card_tone = tone
    held = _held_day_label(day_state) if tone != "bear" else None
    if held is not None:
        label, card_tone = held
    sp = ctx.get("sp500_pct", 0.0)
    # YfBatchDropsTicker C2: a missing NASDAQ row is "not read", never a flat 0.00%. A
    # context built before `nasdaq_available` existed reads as available (additive key).
    nq = ctx.get("nasdaq_pct")
    nq_read = ctx.get("nasdaq_available", True) is not False and _finite(nq)
    return {**base, "tone_key": tone, "card_tone": card_tone, "label": label,
            "sp_line": f"S&P 500 {float(sp):+.2f}%" if _finite(sp) else "S&P 500 — not read",
            "nq_line": f"Nasdaq {float(nq):+.2f}%" if nq_read else "Nasdaq — not read",
            "note": None}

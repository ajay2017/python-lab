"""Re-decide a memoized stop-breach card's / Signals alert's timing words at the render clock
(BreachTimingMemoAfterClose).

WHY: Home memoizes its Brief and alert list, and its memo signature carries
`session_phase.phase(now)`, so Home itself rebuilds at the open and at the close.  🧾 Summary
and 📡 Signals render the memo WITHOUT rebuilding it, so a Brief built at 15:50 (a stop broken
at a completed close: "Sell all N shares now") still said "sell now" when opened at 18:00,
while 📈 Analysis (real clock) said "the next open".  The R3 expiry pops the memo at the ET
date change and at 09:30, so off Home the only transition is the close (16:00, or 13:00 on a
half day).  A wrong call shows "sell now" after the close (an extended-hours sale) or delays a
real sale.
PRECEDENT: `act_today_view` already calls `macro_release.refresh_macro_card(item, now)` on
every active item for exactly this reason; this does the same for stop-breach cards, and
`app.py` calls `retime_alerts` on the Signals alert list.
GUARD: a field is replaced only while it still equals what `stop_breach_timing` produced at
build time.  A card whose directive a later step rewrote is returned unchanged (no partial
retime), a clock that is not an aware datetime (NO_CLOCK) changes nothing, and nothing is
re-decided while the session phase is the one the memo was built in (a same-phase re-decide
would only mix a republished row with the build).  A card whose row has left the frame is
decided from an empty row once the phase has changed, so it still loses "sell now" after the
close.
RESIDUALS (named, not handled): the card's EXISTENCE is still the build-time gap (a 15:50
gap <= 0 that closed above the stop still shows a card, now worded "next open"; the
live-price demotion in `act_today_view._demote` handles a recovery beyond the margin); a
Signals line says "Today's Brief says <new clause>" while a memo Brief card on a page that
does not retime would carry the old words (every page that shows the card retimes through
`act_today_view`, so none does today); a watch-the-close card built before the close keeps its
conditional words after the close (the memo's row can't see today's close), and a
couldn't-confirm (CHECK_CLOSE) card is re-worded to a closed-market conditional that names the
next open and sends the owner to Home; Home's own after-close build words it from the close.

Pure: the clock is passed in.  No streamlit, no db, no network, no constants.  Nothing here
raises, and no input is mutated.
"""
from __future__ import annotations

from stock_analyzer import session_phase, stop_breach_text, stop_breach_timing, trim_sizing


def _valid(t) -> bool:
    """The same check `stop_breach_timing._valid` makes (not widened into its API)."""
    return isinstance(t, dict) and t.get("when") in stop_breach_timing._WHENS


def _norm(t) -> str:
    return str(t or "").strip().upper()


def _row(port_df, ticker):
    """The first row of `port_df` whose Ticker (upper-cased, stripped) is `ticker`, or None."""
    try:
        if port_df is None or port_df.empty or "Ticker" not in port_df.columns:
            return None
        tk = _norm(ticker)
        if not tk:
            return None
        hit = port_df[port_df["Ticker"].astype(str).str.strip().str.upper() == tk]
        return None if hit.empty else hit.iloc[0]
    except Exception:
        return None


def _same_phase(old_t, now_et) -> bool:
    """True when the session phase at `now_et` is the one `old_t` was decided in."""
    return session_phase.phase(now_et)["phase"] == old_t.get("phase")


def _new_timing(old_t, row, now_et, stop=None):
    """The decision to show now, or None when the words must stay as built: a clock with no
    reading (NO_CLOCK), or a WATCH_CLOSE build read after the close (the memo's row can't see
    today's close, so "sell at the next open" would drop its condition).  A CHECK_CLOSE build
    read after the close keeps its call and condition (a closed-market variant of the words)
    in the new phase.  A missing row is decided from an empty row."""
    new_t = stop_breach_timing.decide_for_row({} if row is None else row, now_et, stop=stop)
    w, old_w = new_t.get("when"), old_t.get("when")
    if w == stop_breach_timing.NO_CLOCK:
        return None
    if w == stop_breach_timing.NEXT_OPEN:
        if old_w == stop_breach_timing.WATCH_CLOSE:
            return None
        if old_w == stop_breach_timing.CHECK_CLOSE:
            return {**old_t, "phase": new_t["phase"], "next_session": new_t["next_session"]}
    return new_t


def retime_card(item, row, now_et) -> dict:
    """`item` with its stop-breach timing words re-decided at `now_et` from `row`.

    Returns `item` itself (the same object) when it is not a stop-breach card carrying a
    valid `breach_timing`, when the session phase is the one it was built in, when the clock
    has no reading, when a watch-the-close card is read after the close, or when its directive
    is no longer the one the module built (a later step rewrote it).  A `row` of None is
    decided from an empty row.  Otherwise a NEW dict: `directive`, `action` and `trigger` are
    swapped for the new decision's words when each still equals its build-time form, `reason`
    has its old-directive prefix swapped, and `breach_timing` is the new decision."""
    try:
        if not isinstance(item, dict) or item.get("kind") != "stop_breach":
            return item
        old_t = item.get("breach_timing")
        if not _valid(old_t) or _same_phase(old_t, now_et):
            return item
        new_t = _new_timing(old_t, row, now_et)
        if new_t is None:
            return item
        s = trim_sizing.fmt_shares(item.get("shares"))
        old_d = stop_breach_timing.directive(old_t, s)
        if item.get("directive") != old_d:
            return item
        new_d = stop_breach_timing.directive(new_t, s)
        out = dict(item)
        out["directive"] = new_d
        if item.get("action") == stop_breach_timing.action(old_t):
            out["action"] = stop_breach_timing.action(new_t)
        if item.get("trigger") == stop_breach_timing.trigger(old_t):
            out["trigger"] = stop_breach_timing.trigger(new_t)
        reason = item.get("reason")
        if isinstance(reason, str) and old_d and reason.startswith(old_d):
            out["reason"] = new_d + reason[len(old_d):]
        out["breach_timing"] = new_t
        return out
    except Exception:
        return item


def retime_cards(items, port_df, now_et) -> list:
    """`retime_card` over `items`, each against its ticker's row in `port_df`.  A `now_et`
    of None returns `list(items)`.  Never raises."""
    try:
        if now_et is None:
            return list(items)
        return [retime_card(i, _row(port_df, i.get("ticker") if isinstance(i, dict) else None),
                            now_et) for i in items]
    except Exception:
        return items


def retime_alerts(alerts, port_df, now_et):
    """A new alert list with each breached alert's `timing` and `msg` re-decided at `now_et`.

    An alert is re-timed only when it is `breached is True`, carries a valid dict `timing`
    and numeric `gap` and `stop`, the session phase differs from the one it was built in, the
    new decision has a clock and is not a watch-the-close build read after the close, and its
    `msg` still equals `alert_breach_msg` built from the old timing.  A ticker with no row in
    `port_df` is decided from an empty row.  Every other alert passes through as the same
    object.  None in, None out (the offline sentinel).  Never raises."""
    try:
        if alerts is None:
            return None
        if now_et is None:
            return list(alerts)
        return [_retime_alert(a, port_df, now_et) for a in alerts]
    except Exception:
        return alerts


def _retime_alert(a, port_df, now_et):
    try:
        if not isinstance(a, dict) or a.get("breached") is not True:
            return a
        old_t = a.get("timing")
        gap, stop = a.get("gap"), a.get("stop")
        if (not _valid(old_t) or isinstance(gap, bool) or isinstance(stop, bool)
                or not isinstance(gap, (int, float)) or not isinstance(stop, (int, float))):
            return a
        if _same_phase(old_t, now_et):
            return a
        new_t = _new_timing(old_t, _row(port_df, a.get("ticker")), now_et, stop=stop)
        if new_t is None:
            return a
        tk = a.get("ticker")
        if a.get("msg") != stop_breach_text.alert_breach_msg(tk, gap, stop, timing=old_t):
            return a
        out = dict(a)
        out["timing"] = new_t
        out["msg"] = stop_breach_text.alert_breach_msg(tk, gap, stop, timing=new_t)
        return out
    except Exception:
        return a

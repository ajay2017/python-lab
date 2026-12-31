"""Lane-failure decisions for sell / safety checks that used to go quiet on a failed read
(R1-A A1: WatchlistQuietFailures x3 + VelocityUnread).

Pure. Each function turns a typed payload (or a plain flag) into the failure line the cron
appends to its lane's `failures` list: red heartbeat plus the existing failure email, the
same rule as WatchlistComputeGreen. Appending a failure never changes whether a normal
email is sent or what it says; these lines are read only by the lane's failure notice.
Never raises; a malformed input reads as "no failure line" rather than a crash.

`lane_failures` -- scan lane, over `headless_alert_engine.compute_watchlist_entries`'
payload:
  - `entries_unchecked`: the checks that failed and so held the WHOLE email-eligible set
    out of the morning email (None = the checks never ran, handled elsewhere).
  - `n_ready_new`: how many Ready names were not already held (what a failed check can
    have held out); 0 means nothing could be held out, so no failure.
  - `enter_now_capture_error`: why today's Enter Now baseline did not save, so
    tomorrow's "newly Ready" list may repeat today's names.
  - `checks_held["stretch_unread"]` (B3): not-held names whose binding hold was a price
    stretch that couldn't be measured.
  - `lane_call_stripped` / `email_call_update_error` / `prior_allocs_unread` / `lane_call_untagged`
    (WatchlistLaneCall): the capture's tag columns were stripped, the cron's email_call UPDATE
    failed, yesterday's allocations couldn't be read (the D-B diff then read every prior name as
    seen), or today's tagging itself failed (every captured row reads grow_unread, so tomorrow may
    re-announce them). None of these marks `entries_unchecked` or changes the run record's state.
  - `reason` (WatchlistHeldSetIgnoresBroker A1c): `held_unreadable` (a holdings row has no readable
    ticker) or any other non-None reason with `entries` None but `db_unavailable` (the cron's own
    outage path): one failure line, so the lane is red.
  - `held_ready` (D1 C5): None with the key present while every suppressing read worked = the engine's
    held-name listing itself raised; the email lists "no decision" for those names.
`velocity_failure` -- premarket lane's acceleration check over WATCH names.
"""
from __future__ import annotations

# Payload code -> the words the failure line uses. A code not listed prints as itself.
# NOTE: "trades" cannot fire in production today. An unreadable journal makes the shared
# entry check hold every name (ENTRY_HELD / trades_unread), so no name is Ready,
# `n_ready_new` is 0 and `lane_failures` returns []; the lane is already reddened by
# `journal_read.failure_line`. The label stays as a backstop, not live coverage.
_UNCHECKED_LABELS = {
    "prior_ready_list": "yesterday's Ready list",
    "sell_calls": "today's sell calls",
    "trades": "today's trades",
}

_CAPTURE_ERR_MAX = 120      # display truncation only, not a decision value
_CRASH_MSG_MAX = 80         # display truncation only, not a decision value


def lane_failures(wle_payload, crashed: bool) -> list[str]:
    """Failure lines for the scan lane's Watchlist step. [] for a crashed run (the crash
    line already covers it), a non-dict payload, or a payload whose checks never ran."""
    try:
        if crashed or not isinstance(wle_payload, dict):
            return []
        out: list[str] = []
        # WatchlistHeldSetIgnoresBroker v3.2 A1c: a payload with no entries and a reason that is
        # not a database outage is a failed lane, in the same place and shape as the lines below.
        # `held_unreadable` (a holdings row has no readable ticker) has its own wording, never
        # "database"; any other reason gets the generic line (an unknown future reason must not
        # go quiet while the email's amber box says the Watchlist couldn't run).
        reason = wle_payload.get("reason")
        if wle_payload.get("entries") is None and reason is not None and reason != "db_unavailable":
            if reason == "held_unreadable":
                out.append("watchlist_held_unreadable -- Watchlist held: a holdings row has no "
                           "readable ticker, so the app can't tell which names you already hold. "
                           "Fix that row in 📒 Trade Journal.")
            else:
                out.append(f"watchlist_unchecked_reason -- the Watchlist ended with reason "
                           f"{str(reason)[:_CRASH_MSG_MAX]!r} and no entries; no Watchlist name "
                           "is listed this run")
        unchecked = wle_payload.get("entries_unchecked")
        n = wle_payload.get("n_ready_new")
        if (isinstance(unchecked, list) and unchecked
                and isinstance(n, int) and not isinstance(n, bool) and n > 0):
            what = ", ".join(_UNCHECKED_LABELS.get(c, str(c)) if isinstance(c, str) else str(c)
                             for c in unchecked)
            out.append(f"watchlist_entries_unchecked -- could not read {what}; "
                       f"{n} Ready name(s) were held out of the morning email this run")
        err = wle_payload.get("enter_now_capture_error")
        if isinstance(err, str) and err:
            out.append(f"enter_now_capture_failed -- {err[:_CAPTURE_ERR_MAX]}; "
                       "tomorrow's newly Ready list may repeat today's names")
        # WatchlistLaneCall (2026-12-28): the Enter Now capture's tag columns. A stripped column leaves
        # every post-ship row NULL (graded as a call, read as seen) and the first writer wins, so
        # nothing can repair it later: it reddens the lane. These lines never touch `entries_unchecked`
        # or the run record's state.
        if wle_payload.get("lane_call_stripped") is True:
            out.append("enter_now_lane_call_stripped -- enter_now lane_call column stripped; "
                       "apply the recommendations lane_call/email_call DDL")
        uerr = wle_payload.get("email_call_update_error")
        if isinstance(uerr, str) and uerr:
            out.append(f"enter_now_email_call_update_failed -- enter_now email_call update failed: "
                       f"{uerr[:_CAPTURE_ERR_MAX]}")
        if wle_payload.get("prior_allocs_unread") is True:
            out.append("watchlist_prior_allocs_unread -- prior-day Watchlist allocations unreadable; "
                       "every Watchlist name captured yesterday read as seen, so a name 🏠 Grow Today "
                       "held yesterday is not re-announced today")
        if wle_payload.get("lane_call_untagged") is True:
            out.append("watchlist_lane_call_untagged -- today's capture couldn't build the lane calls; "
                       "every Watchlist name captured today reads as not called, so tomorrow may "
                       "re-announce them")
        # B3 / entry timing C1 (OQ1, owner approved): a price stretch that couldn't be measured
        # BOUND on a not-held name (`checks_held["stretch_unread"]`, counted only when it is the
        # binding hold). On a real Buy verdict it can't come from short history, so it is a code
        # or data fault that would otherwise hold Watchlist buys silently every day.
        ch = wle_payload.get("checks_held")
        su = ch.get("stretch_unread") if isinstance(ch, dict) else None
        names = [str(t) for t in su] if isinstance(su, (list, tuple)) else []
        if names:
            out.append(f"watchlist_stretch_unread -- {', '.join(names)}: the price stretch "
                       "couldn't be measured; these names were held")
        # D1 C2 (G-42): the same rule for the own-chart check. On a real Buy verdict the chart can't
        # be unread from short history (a young listing passes), so it is a code or data fault that
        # would otherwise hold Watchlist buys silently every day.
        du = ch.get("deterioration_unread") if isinstance(ch, dict) else None
        dnames = [str(t) for t in du] if isinstance(du, (list, tuple)) else []
        if dnames:
            out.append(f"watchlist_deterioration_unread -- {', '.join(dnames)}: the own chart "
                       "couldn't be read; these names were held")
        # D1 C5 (Q2 b): the held 📋 list couldn't be built (the engine's `held_ready` is None while every
        # suppressing read worked: its own listing raised). The email then says "no decision" for the
        # names a check holds, so the lane is red. The KEY must be present with None: a payload that
        # never carried it (hand-built / older) adds no line, and the unknown-read states are already
        # failed above (`entries_unchecked`) or are a db outage.
        if ("held_ready" in wle_payload and wle_payload["held_ready"] is None
                and isinstance(unchecked, list) and not unchecked
                and wle_payload.get("reason") != "db_unavailable"):
            out.append("watchlist_held_unlisted -- the 📋 names a check holds couldn't be listed "
                       "(email says no decision)")
        return out
    except Exception:
        return []


def watch_tickers(signals) -> list:
    """Tickers of the WATCH-tier rows in the payload's `all_deterioration_signals`.
    A None / non-list reads as []; a malformed row is skipped."""
    try:
        if not isinstance(signals, list):
            return []
        return [d.get("ticker") for d in signals
                if isinstance(d, dict) and d.get("tier") == "WATCH" and d.get("ticker")]
    except Exception:
        return []


def velocity_failure(watch_tickers, signals_hist_is_none: bool, exc=None) -> "str | None":
    """The failure line for the premarket velocity check, or None. With no WATCH names no
    acceleration alert was possible, so a failed read is log-only. A crash outranks the
    unread flag."""
    try:
        n = len(watch_tickers) if isinstance(watch_tickers, (list, tuple)) else 0
        if n == 0:
            return None
        tail = f"acceleration alerts for {n} WATCH name(s) may be missing this run"
        if exc is not None:
            return (f"velocity_check_crashed -- {type(exc).__name__}: "
                    f"{str(exc)[:_CRASH_MSG_MAX]}; {tail}")
        if signals_hist_is_none:
            return f"velocity_check_unread -- the exit-signals history could not be read; {tail}"
        return None
    except Exception:
        return None

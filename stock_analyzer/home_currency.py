"""R3 CostOnlySig (docs/plans/r3-overnight-caches.md): what Home's Brief memo reads to
decide the book it was built from is still the book.

`holdings_signature` is the holdings term of app.py's `_synth_sig`. It used to be
(ticker, shares) only, so a cost-basis-only correction (a rebuild, a statement import, a
rebaseline) left the signature unchanged: the memo HIT served the old Brief, re-stamped
its epoch as current, and every P&L-gated trim and `_reduce_calls` stayed on the old cost.
The signature now carries Avg Cost to the cent and the Asset Type as well.

Pure: no I/O, no Streamlit, no clock. An unread value (NaN / None / blank / non-numeric
cost, missing asset type) maps to one fixed token, so it signs the same on every run and
never makes the memo miss on its own.

R3 C3 Snapshot expiry (same module, same rules): pages other than 🏠 Home read Home's
session caches, and nothing checked which day those were built. A tab left open overnight,
or a Saturday visit after a Friday Home build, showed yesterday's figures as current
(including Summary's green "Nothing to act on today"). The snapshot stamp, `is_expired`,
`plan_expiry` and `not_loaded_reason` below decide when the whole Home-produced set is
dropped so each page falls back to its existing "Open 🏠 Home" cold path, with a dated
reason. `now` is always passed in; nothing here reads a clock.
"""
from __future__ import annotations

import math
from datetime import date, datetime

from stock_analyzer import coord_freshness, session_label
from stock_analyzer.market_time import ET

# The one token for a value that could not be read. None is hashable and never equals a
# real cost (a float) or a real asset type (a str).
_UNREAD = None


def _num(v) -> "float | None":
    """A finite float, or None for None / '' / NaN / inf / non-numeric."""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _first(row, *keys):
    for k in keys:
        if k in row and row[k] is not None:
            return row[k]
    return None


def _cost_token(v) -> "float | None":
    f = _num(v)
    return _UNREAD if f is None else round(f, 2)


def _kind_token(v) -> "str | None":
    if v is None:
        return _UNREAD
    if isinstance(v, float) and math.isnan(v):
        return _UNREAD
    s = str(v).strip()
    return s if s else _UNREAD


def holdings_signature(rows) -> frozenset:
    """One element per holdings row: (ticker upper-stripped, shares as float, Avg Cost ($)
    rounded to the cent, Asset Type as str). Reads `Ticker` / `ticker`, `Shares` /
    `shares`, `Avg Cost ($)` and `Asset Type` (the `db._HOLDINGS_COLS` names). An unread
    share count, cost or asset type reads None (never equal to a real 0.0 / value). Row order is irrelevant.
    None or an empty input gives an empty frozenset; it never raises on that."""
    if not rows:
        return frozenset()
    out = set()
    for r in rows:
        if not isinstance(r, dict):
            continue
        ticker = str(_first(r, "Ticker", "ticker") or "").strip().upper()
        shares = _num(_first(r, "Shares", "shares"))
        out.add((
            ticker,
            _UNREAD if shares is None else shares,
            _cost_token(r.get("Avg Cost ($)")),
            _kind_token(r.get("Asset Type")),
        ))
    return frozenset(out)


# ═════════════════════ R3 C3: snapshot expiry ═════════════════════════════════
def _aware(now) -> bool:
    return isinstance(now, datetime) and now.tzinfo is not None and now.utcoffset() is not None


def snapshot_stamp(now) -> dict:
    """What a Home build (or the post-trade republisher) records about WHEN it built:
    {"day": ET calendar date ISO, "session": ISO of the price-move session `now` belongs
    to (None when none is found), "at": the ET datetime ISO}. `now` is converted to ET
    first, because `session_label.price_move_session` compares `now_et.time()` without
    converting. A naive `now` raises ValueError (there is no safe guess for its zone)."""
    if not _aware(now):
        raise ValueError("snapshot_stamp needs a timezone-aware datetime")
    n = now.astimezone(ET)
    sess = session_label.price_move_session(n)[1]
    return {"day": n.date().isoformat(),
            "session": None if sess is None else sess.isoformat(),
            "at": n.isoformat()}


def republish_stamp(existing, now) -> dict:
    """The stamp the post-trade republisher leaves behind. It rebuilds only the
    portfolio frame keys, not Home's tone / sectors / Brief, so it never moves an
    existing stamp forward. Every republisher call runs later in the same script run as
    the module-top expiry, which has already cleared an expired stamp; keeping an
    existing one matters only when the run itself straddles 09:30 or midnight between
    that check and the republish (seconds, through the bundle reload), and then the
    older stamp is the conservative choice (the next run expires everything). With no
    stamp (a cold session, or one the expiry just cleared, so every Home key is already
    gone) it stamps `now`."""
    if existing is not None:
        return existing
    return snapshot_stamp(now)


def is_expired(stamp, now) -> bool:
    """Owner Q1 (b): a Home snapshot is expired when the current ET calendar date differs
    from the stamp's ET date, OR the price-move session differs (it flips at today's 09:30
    open, and at a weekend / holiday boundary). The 16:00 close does NOT expire it.
    A None stamp is False (nothing was built, nothing to expire). A stamp that is not a
    dict, has no parsable "day", or a naive `now` is True: fail closed, so a malformed
    record can never keep a stale snapshot on screen. (Never raises on a naive `now`.)"""
    if stamp is None:
        return False
    if not isinstance(stamp, dict) or not _aware(now):
        return True
    try:
        stamp_day = date.fromisoformat(str(stamp.get("day")))
    except (TypeError, ValueError):
        return True
    cur = snapshot_stamp(now)
    return stamp_day.isoformat() != cur["day"] or stamp.get("session") != cur["session"]


# Keys Home (or the post-trade republisher) writes that other pages read, beyond the
# coord_freshness registry's "home" producer set. Each was verified as a
# `st.session_state[...]` write inside app.py's Home branch or
# `_refresh_portfolio_cache_after_trade` on 2026-12-06. Also expired (Opus C3 review):
# `_live_prices`: off Home the dock's price strip only runs while `_last_held_tickers`
# exists, so once that is popped the map would FREEZE, and 📈 Analysis merges it into
# `current_price` with no age check (R:R, stop distance); on Home the strip rewrites it
# before any reader. `_journal_match_memo` leaves with `_journal_match_cache`: Home
# republishes the cache only on a memo MISS and the memo key has no session term, so
# a popped cache under a surviving memo would read "not checked" all day.
EXPIRY_EXTRA_KEYS = frozenset({
    "_port_df_enriched", "_last_port_df", "_last_held_data", "_last_held_tickers",
    "_holdings_sig_at_home_build", "_portfolio_value", "_manual_stops",
    "_leading_sectors_cache", "_leading_funds_unread_cache", "_market_tone_cache", "_day_shock_cache",
    "_grow_composites_coverage", "_broker_drift_cache", "_journal_match_cache",
    "_news_feed_cache", "_xc_bad_prev_tickers", "_daily_brief_offline",
    "_signals_computed_at", "_home_data_outage_at", "_refresh_error",
    "_home_dock_digest", "_live_prices", "_journal_match_memo",
})

# The sidebar earnings badge: computed from Home's frame on Catalyst Watch (producer
# `catalyst_watch`), but yesterday's count must not survive an expiry either.
_EXPIRY_EXPLICIT_OTHER = frozenset({"_earnings_posture_alerts_cache"})

# Keys that carry and check their own ET day, so they are NOT expired here.
# `budget_view.grow_list_known` / `wl_plan_known` compare `cache["day"]` to today;
# `entry_eligibility.journal_hold_note` and `stale_withhold.journal_buy_note` check the
# `day` of `_wl_held_cache`.
DAY_SELF_CHECKED = frozenset({
    "_new_position_budget_cache", "_wl_budget_plan_cache", "_wl_held_cache",
})

# Keys whose content does not describe a Home build's day: the other producers' caches
# (covered by the book epoch), the epoch and its stamps, nonces, the prior-signals record,
# navigation and privacy. Documented for the drift guard; nothing reads this set at run time.
DAY_INDEPENDENT = frozenset({
    "_mirror_orphans", "_mirror_overexp", "_mirror_overhangs", "_pi_factor_tilt_cache",
    "_coord_epoch", "_coord_stamps", "_prev_signals",
    "_brief_refresh_nonce", "_brief_auto_refresh_nonce",
    "_snapshot_stamp", "_snapshot_expired_from",
    "nav_page", "_pending_page", "_privacy",
    # Each sidebar headline shows its own age (`_time_ago`), so yesterday's items are
    # honest; popping the list would make 14 pages print "No news found for current
    # holdings." for a check that never ran (Opus C3 confirming-round NB1).
    "_sidebar_news",
    # M2 C2: 📈 Analysis's news for the analysed ticker(s), not a Home build; each
    # headline shows its own age.
    "_analysis_news",
})


def expiry_keys() -> frozenset:
    """Every session key an expiry pops: the registry's "home" producer keys, the extras
    above and the earnings badge, minus the keys that check their own day. The
    catalyst_watch / my_edge / intelligence producers' other keys are NOT expired."""
    return frozenset(
        (set(coord_freshness.keys_for_producer("home")) | EXPIRY_EXTRA_KEYS
         | _EXPIRY_EXPLICIT_OTHER) - DAY_SELF_CHECKED
    )


def plan_expiry(present_keys, stamps, stamp, now) -> dict:
    """The decision app.py's module-top expiry block executes (render-only wiring).
    {"expire": bool, "pop": sorted list of the expiry keys that are present,
     "stamps": the new `_coord_stamps` (those keys' stamps removed, the rest kept; {} when
     `stamps` is None), "expired_from": the expired stamp or None}.
    When nothing expired, "pop" is [] and "stamps" is the input, unchanged."""
    if not is_expired(stamp, now):
        return {"expire": False, "pop": [], "stamps": stamps, "expired_from": None}
    ek = expiry_keys()
    kept = {k: v for k, v in stamps.items() if k not in ek} if isinstance(stamps, dict) else {}
    return {"expire": True,
            "pop": sorted(k for k in set(present_keys or ()) if k in ek),
            "stamps": kept,
            "expired_from": stamp}


def _day_label(d: date) -> str:
    """"Fri Dec 4": built by hand because `%-d` is not portable to Windows."""
    return f"{d.strftime('%a %b')} {d.day}"


def _clock_label(dt: datetime) -> str:
    h = dt.hour % 12 or 12
    return f"{h}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def not_loaded_reason(expired_from, now):
    """The one dated sentence the "holdings not loaded" state shows after an expiry, or
    None when nothing expired. A different ET day names that day; the same day (the 09:30
    open flip) names the build time. A record that can't be read says only what is known."""
    if expired_from is None:
        return None
    generic = "Your holdings were last loaded in an earlier session — open Home to load today's."
    if not isinstance(expired_from, dict) or not _aware(now):
        return generic
    try:
        built_day = date.fromisoformat(str(expired_from.get("day")))
    except (TypeError, ValueError):
        return generic
    if built_day.isoformat() != now.astimezone(ET).date().isoformat():
        return (f"Your holdings were last loaded on {_day_label(built_day)} "
                "— open Home to load today's.")
    try:
        at = datetime.fromisoformat(str(expired_from.get("at")))
        if at.tzinfo is not None:
            at = at.astimezone(ET)
    except (TypeError, ValueError):
        return ("Your holdings were last loaded before today's open "
                "— open Home to load them again.")
    return (f"Your holdings were last loaded at {_clock_label(at)}, before today's open "
            "— open Home to load them again.")


# ═════════════ R3 C4: memo currency on the all-clear and DB-write surfaces ═════
def memo_state(memo, today_iso, epoch, *, live_sig=None) -> str:
    """Is Home's Brief memo (`_home_synth_cache`) still the Brief for today's book?
    "absent": no memo (None / not a dict). "other_day": its "date" is missing or not
    `today_iso`. "book_changed": its "epoch" is missing, not an int (a bool is not one) or
    not `epoch`, so a trade / import / rebaseline was published after it was built.
    "current": built today at the current epoch. The date is checked first, so a dated
    memo with no epoch is "book_changed", never "current". A6: when `live_sig` (the live
    `holdings_signature`) is passed and the epoch matches, a memo whose "book_sig" is not a
    frozenset or differs from it is also "book_changed"; `live_sig=None` skips that leg."""
    if not isinstance(memo, dict):
        return "absent"
    if memo.get("date") != today_iso:
        return "other_day"
    e = memo.get("epoch")
    if isinstance(e, bool) or not isinstance(e, int) or e != epoch:
        return "book_changed"
    if live_sig is not None:
        bs = memo.get("book_sig")
        if not isinstance(bs, frozenset) or bs != live_sig:
            return "book_changed"
    return "current"


def summary_act_mode(state) -> str:
    """How Summary's Act Today renders for a `memo_state`. "normal": today's rendering,
    the green "Nothing to act on" box allowed. "pre_trade": show the items but never the
    green box. "needs_home": the "Act Today needs today's Brief" line. An unknown state
    fails closed to "needs_home"."""
    if state == "current":
        return "normal"
    if state == "book_changed":
        return "pre_trade"
    return "needs_home"


def _built_clock(built_at) -> "str | None":
    """"14:05" -> "2:05 PM"; None when it is not an "H:MM" / "HH:MM" 24-hour clock."""
    if not isinstance(built_at, str):
        return None
    parts = built_at.strip().split(":")
    if len(parts) != 2 or not all(p.isdigit() and p.isascii() for p in parts):
        return None
    if len(parts[1]) != 2 or not 1 <= len(parts[0]) <= 2:
        return None
    h, m = int(parts[0]), int(parts[1])
    if h > 23 or m > 59:
        return None
    return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def pre_trade_line(built_at) -> str:
    """The line Summary shows over its Act Today items when the Brief was built before the
    holdings last changed (a logged / deleted / imported trade or a rebuild bumps the
    epoch, so "trade" alone would overclaim). `built_at` is the memo's ET "%H:%M"; an unreadable one drops the
    parenthesis. Plain text: no HTML, no `$`."""
    clock = _built_clock(built_at)
    when = f" (🏠 Home's Brief from {clock})" if clock else ""
    return (f"Checked before your holdings last changed{when} — "
            "open 🏠 Home to re-check against your current holdings.")


def thesis_write_allowed(state, reduce_fresh) -> bool:
    """The weekly State-of-Portfolio row is saved only from a Brief built today at the
    current epoch AND with `_reduce_calls` classified FRESH. Anything else (including a
    non-bool `reduce_fresh`) is False: a pre-trade bundle is never persisted as this
    week's record."""
    return state == "current" and reduce_fresh is True


def summary_green_state(memo_state, cache_state) -> str:
    """R7 C11 SummaryPreChangeGreens: may a green "all clear" render over a Home cache?
    `memo_state` is `memo_state()`'s value for Home's Brief memo; `cache_state` is
    `coord_freshness.classify`'s FRESH / STALE / ABSENT for the cache the green reads.
    "fresh": a memo built today at the current epoch AND a FRESH stamp (the only state a
    green may render in). "stale": the book changed after the Brief ("book_changed") or the
    stamp is STALE. "unchecked": everything else (no memo, a memo from another day, no
    stamp, or an input that isn't one of the known values: fail closed, never "fresh")."""
    if memo_state == "book_changed" or cache_state == coord_freshness.STALE:
        return "stale"
    if memo_state == "current" and cache_state == coord_freshness.FRESH:
        return "fresh"
    return "unchecked"


_SUMMARY_STALE_LINE = "Not re-checked since your holdings changed; open Home."
_SUMMARY_UNCHECKED_LINE = "Not checked against today's Home build; open Home."


def summary_green_line(state):
    """The line shown in place of a green for a `summary_green_state`: None for "fresh"
    (the green may render); the "holdings changed" line for "stale"; the "not checked"
    line for "unchecked" and for any unknown state. Plain text: no HTML, no `$`."""
    if state == "fresh":
        return None
    if state == "stale":
        return _SUMMARY_STALE_LINE
    return _SUMMARY_UNCHECKED_LINE


def summary_green_heading(state):
    """The short heading shown in place of a green card value: None for "fresh", "Not
    re-checked" for "stale" (it was checked, before the holdings changed), "Not checked"
    for "unchecked" and any unknown state (nothing is known to have been checked)."""
    if state == "fresh":
        return None
    return "Not re-checked" if state == "stale" else "Not checked"


def diversification_green_line(cache_state, memo_state):
    """📡 Signals' Diversification tab green ("No major diversification gaps") reads
    `_div_recs_cache`; `cache_state` is `coord_freshness.classify` for that key and
    `memo_state` is `memo_state()`'s value for Home's Brief memo (M2 C4 DivGreenOvernight:
    the epoch-based stamp alone stays FRESH overnight, so yesterday's green survived). The
    verdict is `summary_green_state(memo_state, cache_state)`: None for "fresh" (a memo built
    today at the current epoch AND a FRESH stamp: the green may render); the "last checked
    before your holdings changed" line for "stale"; the "not checked" line for everything
    else (no memo, a memo from another day, no stamp, an unknown value), since nothing is
    known to have been checked today. A cache that was never stamped (ABSENT, or an
    unknown value) reads "not checked" even over a "book_changed" memo: nothing says it
    was checked before the change."""
    if cache_state not in (coord_freshness.FRESH, coord_freshness.STALE):
        return _SUMMARY_UNCHECKED_LINE
    state = summary_green_state(memo_state, cache_state)
    if state == "fresh":
        return None
    if state == "stale":
        return ("Diversification was last checked before your holdings changed; "
                "open Home to re-check.")
    return _SUMMARY_UNCHECKED_LINE


def signals_step_down(head, state):
    """A Signals "clear" headline over a Brief that is not current steps down to
    "unchecked" (rendered amber, never green). Every other kind, and any head over a
    "current" memo, is returned unchanged. `note` is kept."""
    if (state == "current" or not isinstance(head, dict)
            or head.get("kind") != "clear"):
        return head
    why = ("was built before your holdings last changed" if state == "book_changed"
           else "isn't built for today")
    out = dict(head)
    out["kind"] = "unchecked"
    out["text"] = f"Nothing flagged — but 🏠 Home's Brief {why}. Open 🏠 Home to re-check."
    return out


def signals_no_alerts_step_down(note, state):
    """📡 Signals' no-alerts line (`sell_check_notice.no_alerts_note` output, a dict with
    "tone" / "text") over a Brief that is not current: a "success" tone (the green "No
    active alerts — portfolio is within normal parameters.") steps down to a neutral
    "info" line, since `_alert_list_cache` describes the same Home build as the Brief
    (Opus C4 review B1). Every other tone, and any note over a "current" memo, is
    returned unchanged."""
    if (state == "current" or not isinstance(note, dict)
            or note.get("tone") != "success"):
        return note
    why = ("which predates your latest holdings change" if state == "book_changed"
           else "which isn't built for today")
    out = dict(note)
    out["tone"] = "info"
    out["text"] = (f"No active alerts in 🏠 Home's last check, {why}. "
                   "Open 🏠 Home to re-check.")
    return out

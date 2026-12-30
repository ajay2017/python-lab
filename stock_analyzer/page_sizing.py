"""The one sizing entry point of the pages that size a buy of their own (BuyWindowSplit Part 2 C4a,
docs/plans/one-buy-window.md, the C4 design).

After C4 the 📋 Watchlist sizes nothing of its own: 🏠 Home's day plan (`budget_view.postpass`, published
as `_new_position_budget_cache`) is the only sizer of a Watchlist name. Every reader (📋 Watchlist,
📈 Analysis, 🏠 Research, and the 🔍 Scanner / 🔔 Catalyst relays) reaches the budget through `plan`, which
wraps `budget_view.plan_downstream` and adds four decisions that live nowhere else:

* **No size outside the session** (`session_hold`): no row carries a size before 09:30 ET, from the
  close (16:00, or 13:00 on a half day), or on a weekend / holiday. The clock is `session_phase`'s, so
  "open" has one definition. This sits at the sizing layer, never in a check: it changes no call.
* **Home's cache must describe an open session** (`cache_in_session`): a cache computed or built before
  today's open (a trade republish from a pre-open memo) is read as "Home's list isn't loaded".
* **Home sizes the day** (mode "watchlist" sizes no name Home didn't decide; mode "analysis" sizes other
  names from what is left after Home's plan, except a 📋 Watchlist name the Watchlist calls Ready that
  Home didn't size today), and a name Home withdrew is never shown as a reserved size.
* **Never above Home's count**: a Grow Today / lane candidate shows at most the shares Home gave it, and
  none when Home has no whole share for it (`HOME_NO_SIZE`), where the unbudgeted F-255 count used to leak
  through `budget_view._gt_result`'s passthrough.

Statuses of its own rows: `SESSION_HELD`, `NOT_IN_DAY_LIST`, `HOME_WITHDRAWN`, `HOME_NO_SIZE`,
`NO_DECISION`. Every other row is `plan_downstream`'s, unchanged. No constant lives here: the session
hours come from `session_phase`, every cap from `budget_view` / `daily_budget` / `cap_room`. Pure: no
streamlit, no I/O, no clock (`now_et` is passed in). Plain text everywhere (no dollars). Never raises: a
crash is a visible "No decision" on every ask.

Decision-bearing, so it is a `_GATE_FILES` member. It must NOT be imported by `entry_eligibility`,
`watchlist_advisor`, `watchlist_card`, `recommendations_history`, `gate_ledger`,
`headless_alert_engine` or `cron_runner`: the session hold never changes a call (test-pinned).
"""
from __future__ import annotations

import copy
from datetime import date, datetime

from stock_analyzer import budget_view, cap_room, daily_budget, entry_rr_hold, session_phase
from stock_analyzer.market_time import ET
from stock_analyzer.util import get_or_offline

SESSION_HELD = "session_held"
NOT_IN_DAY_LIST = budget_view.NOT_IN_DAY_LIST        # one spelling (`budget_view._plan` writes it)
HOME_WITHDRAWN = "home_withdrawn"
HOME_NO_SIZE = "home_no_size"
NO_DECISION = "no_decision"

MODE_WATCHLIST = "watchlist"
MODE_ANALYSIS = "analysis"

_WHY_BAD_MODE = "No decision on a size: this page asked for a size it doesn't know how to make."
_WHY_CRASH = "No decision on a size: the size check couldn't run."
_WHY_WL_UNREAD = "No decision on a size: your 📋 Watchlist couldn't be read."
_WHY_WL_CARD = "No decision on a size: its 📋 Watchlist check couldn't run."
_HOME_NO_SIZE_PREFIX = "🏠 Home has no size for it: "
_HOME_NO_SIZE_FALLBACK = "its size couldn't be worked out"
_TRADES_ONLY_DETAIL = "could not read: trade history"
_WITHDRAWN_UNREAD_LINE = "Not a buy today: 🏠 Home withdrew it today; its reason couldn't be read."


# ───────────────────────────── the session hold ─────────────────────────────
def _clock_text(t) -> str:
    """"4:00 PM" for an aware datetime (portable: no %-I)."""
    h = t.hour % 12 or 12
    return f"{h}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def _day_text(d) -> str:
    """"Mon Dec 28" (portable: no %-d)."""
    return f"{d:%a %b} {d.day}"


def session_hold(now_et) -> "dict | None":
    """None exactly when `session_phase.phase(now_et)["phase"]` is open; otherwise
    ``{"phase", "badge", "title", "line"}``: no buy is sized in this phase. `title` is the badge and
    the line together (a view's headline); `line` is the sentence alone. Plain text, no dollars.
    A naive or unreadable clock is the ``unknown`` wording. Never raises."""
    try:
        ph = session_phase.phase(now_et)
        name = ph.get("phase")
        if name == session_phase.OPEN:
            return None
        if name == session_phase.PRE_OPEN:
            badge = "Before the open"
            line = ("No buy is sized before the 9:30 AM ET open. Today's sizes are set after the "
                    "open (📋 Watchlist names after the 9:45 scan).")
        elif name == session_phase.AFTER_CLOSE:
            badge = "Market closed"
            line = f"No buy is sized after today's {_clock_text(ph['close_et'])} ET close."
        elif name == session_phase.CLOSED_DAY:
            badge = "Market closed"
            nxt = ph.get("next_session")
            line = (f"No buy is sized today: the market is closed (next session {_day_text(nxt)})."
                    if isinstance(nxt, date) else "No buy is sized today: the market is closed.")
        else:
            name = session_phase.UNKNOWN
            badge = "No decision"
            line = "No decision on a size: the market clock couldn't be read."
        return {"phase": name, "badge": badge, "title": f"{badge} — {line}", "line": line}
    except Exception:
        line = "No decision on a size: the market clock couldn't be read."
        return {"phase": session_phase.UNKNOWN, "badge": "No decision",
                "title": "No decision — " + line, "line": line}


def _aware_et(v) -> "datetime | None":
    """`v` (an aware datetime or an aware ISO string) as an ET datetime, else None."""
    try:
        if isinstance(v, str):
            v = datetime.fromisoformat(v.strip())
        if not isinstance(v, datetime) or v.tzinfo is None or v.tzinfo.utcoffset(v) is None:
            return None
        return v.astimezone(ET)
    except Exception:
        return None


def _in_open_session(ts, today) -> bool:
    t = _aware_et(ts)
    return (t is not None and isinstance(today, date) and t.date() == today
            and session_phase.phase(t)["phase"] == session_phase.OPEN)


def cache_in_session(cache, today, now_et) -> bool:
    """True only when the phase at `now_et` is open AND both of Home's stamps, `computed_at` (the
    publish time, rewritten by a trade or release republish) and `brief_built_at` (the memo brief's
    own build time), parse to aware datetimes on `today` that fall in an open session. A memo built
    at 08:00 and republished by a trade at 09:40 fails on `brief_built_at`. Missing / naive /
    unparseable / a non-dict cache is False, and so is a `now_et` that is not an ET date of `today`.
    One definition of "open": `session_phase.phase`."""
    try:
        if not isinstance(cache, dict):
            return False
        now = _aware_et(now_et)
        if now is None or not isinstance(today, date) or now.date() != today:
            return False
        if session_phase.phase(now_et)["phase"] != session_phase.OPEN:
            return False
        return (_in_open_session(cache.get("computed_at"), today)
                and _in_open_session(cache.get("brief_built_at"), today))
    except Exception:
        return False


# ───────────────────────────── helpers ─────────────────────────────
def _tk(v) -> str:
    return str(v or "").strip().upper()


def _tickers(v) -> set:
    return {_tk(t) for t in v if _tk(t)} if isinstance(v, (list, tuple, set, frozenset)) else set()


def _row_shares(row) -> int:
    """Whole shares a result row carries (0 = none)."""
    ps = row.get("ps") if isinstance(row, dict) else None
    sh = budget_view._num(ps.get("shares")) if isinstance(ps, dict) else None
    return int(sh) if sh is not None and sh >= 1 else 0


def _home_shares(entry) -> int:
    """The whole shares Home's `per_ticker` entry gives a name: its shares when sized / partial /
    reserved with at least one; 0 for a marker, a missing entry, status None, a passthrough, a
    sized entry with no shares, and anything else."""
    if not isinstance(entry, dict):
        return 0
    if entry.get("status") not in (daily_budget.SIZED, daily_budget.BUDGET_PARTIAL,
                                   daily_budget.BUDGET_RESERVED):
        return 0
    sh = budget_view._num(entry.get("shares"))
    return int(sh) if sh is not None and sh >= 1 else 0


def _no_decision_rows(asks_n, line, *, state="unknown") -> dict:
    rows = {t: {"status": NO_DECISION, "ps": None, "note": line, "tone": "grey"} for t in asks_n}
    return {"state": state, "reason": line, "summary": None, "results": rows}


def _strip_groups(cache) -> dict:
    """A DEEP COPY of `cache` whose `bucket_of` rows lose ONLY `group_set` (the sector fields stay):
    after a trade Home's group sets are pre-trade, and a missing group is charged by `cap_room`'s
    orphan rule to every group bucket (fail closed), while the sector side stays exact. The caller's
    cache is never mutated. Skipped only for a cache re-stamped at the current epoch (`_marker_ok`;
    GroupReReadAfterTrade): a missing, bool, str or other-epoch marker strips."""
    out = copy.deepcopy(cache)
    rows = out.get("bucket_of")
    if isinstance(rows, dict):
        out["bucket_of"] = {k: ({kk: vv for kk, vv in v.items() if kk != "group_set"}
                                if isinstance(v, dict) else v)
                            for k, v in rows.items()}
    return out


def _marker_ok(marker, epoch) -> bool:
    """True only when `marker` (a cache's `group_stamp_epoch`) and `epoch` are both real ints (a bool is
    not one) and equal: the one test of "this cache was re-stamped at the current epoch"."""
    return (isinstance(marker, int) and not isinstance(marker, bool)
            and isinstance(epoch, int) and not isinstance(epoch, bool) and marker == epoch)


def _align_alloc_stamps(allocs, cache):
    """A COPY of `allocs` for a re-stamped post-trade cache (GroupReReadAfterTrade B3 / B3b). Each real
    (dict, not released) allocation row is handled by what `group_restamp` did to its name:

    * B3, one stamp per name: a name in the cache's `grow_tickers` (the names `group_restamp` re-decided)
      whose `bucket_of` row carries a `group_set` key, and whose allocation row carries one too, takes the
      re-stamped `group_set`;
    * B3b, every other row (an emailed name `group_restamp` didn't re-decide: a locked Watchlist lane
      card, a name Home never built, a row with no `group_set` key) keeps its stored `group_set` but is
      flagged `group_stale` True. `cap_room.Ledger._seed` then keeps that set's members bridged (a
      stored set can merge two held groups) and charges the row's dollars to EVERY group bucket, as an
      UNKNOWN stamp is charged. Dropping the stamp instead would lose the merge and could widen a room.

    The flag lives only on this in-memory copy: nothing persists these rows (they feed `plan_downstream`,
    never the database). Released rows and non-dict rows are left as they are. `allocs` None or not a
    dict is returned as given. Neither `allocs` nor its rows are mutated."""
    if not isinstance(allocs, dict):
        return allocs
    rows = cache.get("bucket_of") if isinstance(cache, dict) else None
    grow_t = _tickers(cache.get("grow_tickers")) if isinstance(cache, dict) else set()
    new_sets = {}
    if isinstance(rows, dict):
        for k, v in rows.items():
            if isinstance(v, dict) and "group_set" in v and _tk(k) in grow_t:
                new_sets[_tk(k)] = v["group_set"]
    out = {}
    for k, row in allocs.items():
        if not isinstance(row, dict) or row.get("released_at"):
            out[k] = row
            continue
        new = dict(row)
        if _tk(k) in new_sets and "group_set" in row:
            new["group_set"] = new_sets[_tk(k)]
            new.pop("group_stale", None)
        else:
            new["group_stale"] = True
        out[k] = new
    return out


def _home_no_size_row(entry) -> dict:
    why = None
    if isinstance(entry, dict):
        r = entry.get("reason")
        why = r.strip() if isinstance(r, str) and r.strip() else None
        if why is None:
            u = budget_view.unsized_reason(entry)
            why = None if u == budget_view.unsized_reason({}) else u
    return {"status": HOME_NO_SIZE, "ps": None, "tone": "amber",
            "note": _HOME_NO_SIZE_PREFIX + (why or _HOME_NO_SIZE_FALLBACK),
            "home_no_size": True}


def _digest_map(dg, key) -> "dict | None":
    """`dg[key]` when it is a dict, else None (no digest, or the map is unreadable)."""
    v = dg.get(key) if isinstance(dg, dict) else None
    return v if isinstance(v, dict) else None


def _room_tail(shares) -> str:
    n = budget_view._num(shares)
    if n is not None and n > 0:
        return f" Its {n:g} sh stay held in today's budget."
    return " Its room stays held in today's budget."


def watchlist_members(watchlist, fail_rec) -> "frozenset | None":
    """The 📋 Watchlist tickers (upper-cased, stripped, blanks dropped) a page may hand `plan` as
    `wl_members`, or None when the Watchlist part of the load can't be trusted. ``fail_rec`` is the
    load-failure record `db.classify_load_result` builds: falsy (None / {}) = no failure; the
    trades-only partial record (``scope`` "partial", ``detail`` "could not read: trade history") is
    fine, since the Watchlist itself was read; any other record (a Watchlist or holdings failure, an
    unknown dict, a non-dict) fails closed to None, as does a ``watchlist`` that is not a list /
    tuple / set. Never raises."""
    try:
        if fail_rec:
            if not (isinstance(fail_rec, dict) and fail_rec.get("scope") == "partial"
                    and fail_rec.get("detail") == _TRADES_ONLY_DETAIL):
                return None
        if not isinstance(watchlist, (list, tuple, set, frozenset)):
            return None
        return frozenset(t for t in (_tk(x) for x in watchlist) if t)
    except Exception:
        return None


# ───────────────────────────── plan ─────────────────────────────
def _no_link_states(pairs, today):
    """The `link_states` of a caller that measures nothing: no state for any pair, so every pair of an
    ask and a name bought today reads as linked (fail closed, `ask_room_links.links_for`)."""
    return {}


def plan(inputs, trades_df, allocs, cache, today, now_et, asks, *, mode, port_df=None, memo=None,
         epoch=None, held=None, wl_members=None, wl_ready=None, digest=None,
         link_states=None) -> dict:
    """Size `asks` (`budget_view.plan_downstream`'s ask shape) from Home's day plan; returns
    `plan_downstream`'s result shape (``state`` / ``reason`` / ``summary`` / ``results``), with the
    extra row statuses of this module. `mode` is "watchlist" (📋 Watchlist: sizes no name Home didn't
    decide) or "analysis" (📈 Analysis / 🏠 Research / the relays: other names are sized from what is
    left after Home's plan); any other value gives every ask `NO_DECISION`.

    Steps: (1) session hold, with no budget read (every ask `SESSION_HELD`, `ps` None); (2) a Home
    cache that doesn't describe an open session (`cache_in_session`) is passed as None, so the plan's
    own "Home's list isn't loaded" path runs; (3) a cache from before a trade (its memo is from another
    epoch, `entry_rr_hold.lane_budget`) loses its `group_set` stamps, unless it carries a real-int
    `group_stamp_epoch` equal to `epoch` (GroupReReadAfterTrade: the post-trade republish re-stamped it
    from the post-trade group read; only app.py's republish writes the marker, which lane A's chunk 3
    adds, so until then behaviour is exactly the strip): such a cache is kept whole and the emailed
    allocation rows are aligned to it (`_align_alloc_stamps`; the strip never touched allocation rows:
    B3: a name `group_restamp` re-decided, i.e. in its `grow_tickers`, takes the re-stamped set; B3b: every
    other emailed row keeps its stored set but is flagged `group_stale`, so the Ledger keeps its members
    bridged and charges its dollars to every group bucket);
    (4) `plan_downstream(mirror_gt=True)`;
    (5) the Home-count cap on every Grow Today / lane candidate (never above Home's whole shares, none
    when Home has none: `HOME_NO_SIZE`); (6) both modes: a name Home withdrew (or a Grow price hold
    / veto on an emailed name, or any emailed name on a held day) is `HOME_WITHDRAWN`, never a size;
    mode "watchlist" only: a name that is not one of Home's candidates is `NOT_IN_DAY_LIST` with
    `watchlist_mirror`'s line;
    (7) mode "analysis": a not-held ask on the 📋 Watchlist whose live Watchlist call is Ready to Enter
    and that is not one of Home's candidates is `NOT_IN_DAY_LIST` (owner OQ1 = C, 2026-12-26); any other
    ask is sized as before.

    `wl_members` is the set of 📋 Watchlist tickers (None = the Watchlist part of the load failed:
    every not-held, non-candidate ask is `NO_DECISION`); `wl_ready` maps a member to True (its live
    Watchlist card is ENTER_NOW), False (built, another action) or None (no card could be built:
    `NO_DECISION` for that member only); or a callable T -> True / False / None (called only for a
    not-held, non-candidate, unallocated member; a raise or any non-bool is None). `held` is the set
    of held tickers (a held ask ignores membership). `digest` is `watchlist_mirror.digest` of Home's
    budgeted Grow Today (default: the cache's `lane` field). `port_df` None (the default) is
    "holdings frame unreadable": a size that needs a room is withheld, never sized without one.
    `link_states` (C4g) is `budget_view.plan_downstream`'s: a callable `(pairs, today)` -> {(a, b):
    "linked" | "clear" | "unmeasured"} that measures an ask's links to the names bought or allocated
    today (so an ask shares their group room); None (the default) measures nothing, so every such pair
    reads as linked (fail closed, like `port_df` None). It is never called outside the session: step 1
    returns before anything is read.
    Never raises."""
    asks_n = budget_view._norm_asks(asks)
    try:
        if mode not in (MODE_WATCHLIST, MODE_ANALYSIS):
            return _no_decision_rows(asks_n, _WHY_BAD_MODE)
        return _plan(inputs, trades_df, allocs, cache, today, now_et, asks_n, mode=mode,
                     port_df=port_df, memo=memo, epoch=epoch, held=held, wl_members=wl_members,
                     wl_ready=wl_ready, digest=digest,
                     link_states=link_states if callable(link_states) else _no_link_states)
    except Exception:
        return _no_decision_rows(asks_n, _WHY_CRASH)


def _plan(inputs, trades_df, allocs, cache, today, now_et, asks_n, *, mode, port_df, memo, epoch,
          held, wl_members, wl_ready, digest, link_states) -> dict:
    # Imported here: watchlist_mirror imports this module's status constants (a cycle at load time).
    from stock_analyzer import watchlist_mirror

    # 1. session hold: no budget read, no size
    hold = session_hold(now_et)
    if hold is not None:
        return {"state": SESSION_HELD, "reason": hold["line"], "summary": None, "session": hold,
                "results": {t: {"status": SESSION_HELD, "ps": None, "note": hold["line"],
                                "badge": hold["badge"], "title": hold["title"],
                                "session_hold": True} for t in asks_n}}

    # 2. Home's cache counts only when it describes an open session
    use = cache if cache_in_session(cache, today, now_et) else None
    # 3. the pre-trade strip: group stamps only (the sector side stays exact). GroupReReadAfterTrade
    # (owner 2026-12-28): a cache that carries a real-int `group_stamp_epoch` equal to the current epoch
    # was re-stamped from the post-trade group read (`group_restamp`, published only by app.py's trade
    # republish), so its stamps are post-trade and the strip is skipped; any other marker (missing, a
    # bool, another epoch, a str) strips as before. A restamped cache also gets its emailed allocation
    # rows aligned to it (`_align_alloc_stamps`: B3 copies the re-stamped set to a re-decided Grow name;
    # B3b flags every other row `group_stale`: its stored set stays bridged and its dollars are charged
    # to every group bucket. The strip itself never touched allocation rows).
    restamped = use is not None and _marker_ok(use.get("group_stamp_epoch"), epoch)
    if use is not None and entry_rr_hold.lane_budget(use, memo, today, epoch) is None:
        if restamped:
            allocs = _align_alloc_stamps(allocs, use)
        else:
            use = _strip_groups(use)

    known = budget_view.grow_list_known(use, today)
    grow_t = _tickers(use.get("grow_tickers")) if known else set()
    lane_t = _tickers(use.get("lane_tickers")) if known else set()
    home_t = grow_t | lane_t
    dg = digest if digest is not None else (use.get("lane") if isinstance(use, dict) else None)
    if dg is not None and not isinstance(dg, dict):
        dg = None
    unreleased = set()
    owned = set()
    alloc_shares: dict = {}
    if isinstance(allocs, dict):
        owned = {_tk(k) for k in allocs}
        unreleased = {_tk(k) for k, v in allocs.items()
                      if isinstance(v, dict) and not v.get("released_at")}
        # a name already bought today is no longer a reserved room (`allocate` drops its allocation
        # for the same logged set): never "its N sh stay held" beside a trade in the journal
        logged = daily_budget.buys_on_et_day(trades_df, today)
        if isinstance(logged, dict):
            unreleased -= {_tk(k) for k in logged}
        alloc_shares = {_tk(k): v.get("shares") for k, v in allocs.items() if isinstance(v, dict)}

    def _not_in_list_row(tk):
        nl = watchlist_mirror.not_in_list(dg, tk, use)
        return {"status": NOT_IN_DAY_LIST, "ps": None, "note": nl["line"], "tone": nl["tone"],
                "view": nl["view"], "not_candidate": True}

    # 7. analysis mode, OQ1 = C: split out the asks that get no size, before sizing
    split: dict = {}
    rest = dict(asks_n)
    if mode == MODE_ANALYSIS and known:
        held_t = _tickers(held)
        # anything but a real collection of tickers (None, a dict, a dict view) is "unreadable":
        # never an empty set, which would size every non-member
        members = (_tickers(wl_members)
                   if isinstance(wl_members, (list, tuple, set, frozenset)) else None)
        for tk in list(rest):
            if tk in held_t or tk in home_t or tk in owned:
                continue
            row = None
            if members is None:
                row = {"status": NO_DECISION, "ps": None, "note": _WHY_WL_UNREAD, "tone": "grey"}
            elif tk in members:
                if isinstance(wl_ready, dict):
                    ready = wl_ready.get(tk)
                elif callable(wl_ready):
                    try:
                        ready = wl_ready(tk)
                    except Exception:
                        ready = None
                else:
                    ready = None
                if ready is not True and ready is not False:
                    ready = None
                if ready is True:
                    row = _not_in_list_row(tk)
                elif ready is not False:      # None / missing: its card couldn't be built
                    row = {"status": NO_DECISION, "ps": None, "note": _WHY_WL_CARD, "tone": "grey"}
            if row is not None:
                split[tk] = row
                rest.pop(tk)

    # 4. Home's plan
    res = budget_view.plan_downstream(
        inputs, trades_df, allocs, use, today, now_et, list(rest.values()),
        mirror_gt=True, independent=(mode == MODE_ANALYSIS), port_df=port_df,
        size_others=(mode == MODE_ANALYSIS), link_states=link_states)
    res_rows = get_or_offline(res, "results")
    results = dict(res_rows) if isinstance(res_rows, dict) else {}

    # 5. never above Home's count; none when Home has none
    if known:
        per_n = {_tk(k): v for k, v in use["per_ticker"].items()}     # `grow_list_known`: a dict
        for tk in home_t & set(results):
            row = results[tk]
            sh = _row_shares(row)
            if sh < 1:
                continue
            h = _home_shares(per_n.get(tk))
            if h < 1:
                results[tk] = _home_no_size_row(per_n.get(tk))
            elif sh > h:
                capped = dict(row)
                capped["ps"] = budget_view.scale_ps(row["ps"], h)
                results[tk] = capped

    # 6. both modes: what Home withdrew is never a size (Home decided it is not a buy, so no page shows
    # a reserved size beside that); watchlist mode only: a non-candidate gets Home's line
    if known:
        w_digest = _digest_map(dg, "withdrawn")          # None = no digest / unreadable: nothing known
        d_keys = _digest_map(dg, "veto_keys")
        d_vetoes = _tickers(dg.get("vetoes")) if isinstance(dg, dict) else set()
        price_held = _tickers(get_or_offline(use, "price_held")) if isinstance(use, dict) else set()
        held_day = isinstance(dg, dict) and dg.get("state") == "held"
        for tk, row in list(results.items()):
            # (i) a release from the fresh allocations read stays as it is
            if isinstance(row, dict) and row.get("exhausted_by") == daily_budget.EXHAUSTED_BY_RELEASED:
                continue
            has_alloc = tk in unreleased
            if held_day and has_alloc:
                banner = dg.get("banner") if isinstance(dg.get("banner"), str) and dg.get("banner") else (
                    "Holding new buys.")
                results[tk] = {"status": HOME_WITHDRAWN, "ps": None, "tone": "amber",
                               "note": banner + _room_tail(alloc_shares.get(tk)),
                               "reserved": True}
                continue
            in_digest = w_digest is not None and tk in w_digest
            # a Grow price hold or veto withdraws only a name Home holds an allocation for: a price-held
            # name with none is out of Grow's lane on purpose (F-390), so the page sizes it itself
            withdrawn_now = in_digest or ((tk in price_held or tk in d_vetoes) and has_alloc)
            if withdrawn_now and (has_alloc or _row_shares(row) >= 1):
                own_line = False        # a digest line already ends "Its N sh stay held."
                if (in_digest and isinstance(w_digest[tk], dict)
                        and isinstance(w_digest[tk].get("line"), str)):
                    line, tone = w_digest[tk]["line"], "amber"
                    own_line = True
                elif d_keys is not None and tk in d_keys:
                    d_calls = _digest_map(dg, "veto_calls")     # the per-item override (D1 C5 B1)
                    vl = watchlist_mirror.veto_line(d_keys[tk], d_calls.get(tk) if d_calls else None)
                    line, tone = vl["line"], vl["tone"]
                elif tk in price_held:
                    vl = watchlist_mirror.veto_line("price_held_picks")
                    line, tone = vl["line"], vl["tone"]
                elif in_digest:
                    # Home withdrew it, but its own entry is unreadable: never another reason's words
                    line, tone = _WITHDRAWN_UNREAD_LINE, "amber"
                else:
                    nl = watchlist_mirror.not_in_list(dg, tk, use)
                    line, tone = nl["line"], nl["tone"]
                if has_alloc and not own_line:
                    line += _room_tail(alloc_shares.get(tk))
                results[tk] = {"status": HOME_WITHDRAWN, "ps": None, "tone": tone, "note": line,
                               "reserved": bool(has_alloc)}
                continue
            if (mode == MODE_WATCHLIST and isinstance(row, dict)
                    and row.get("status") == NOT_IN_DAY_LIST):
                results[tk] = _not_in_list_row(tk)

    results.update(split)
    out = dict(res)
    out["results"] = results
    return out

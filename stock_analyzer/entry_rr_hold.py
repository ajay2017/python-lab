"""📈 Analysis / 🏠 Research a Stock withhold the size on a poor entry R:R (batch 1e C1,
AnalysisEntryNoRrBar; docs/plans/rr-leg-and-room.md, owner Q1-Q8 2026-12-20).

The shared per-ticker buy decision (`buy_decision.decide`) ran every 📋 Watchlist hold
except the entry R:R bar: a not-held Buy printed a size beside a 1.2:1 entry, where the
Watchlist (G-13) holds the same name below `RR_ENTRY_MIN`. This module is that leg, applied to
a NOT-HELD Buy's decision after the portfolio-fit holds (`analysis_fit_hold.apply`) and before
the correlated-group cap:

  in_lane(ticker, budget, allocs, today, *, price_held=None)
                                          True / False / None: is the name 🏠 Grow Today's
                                          own call today (its list, or today's emailed Grow
                                          picks; an emailed Watchlist name is not in it)
  price_held_today(raw_budget, today)     the tickers Grow Today held today because their two
                                          price sources disagree, read from Home's RAW budget
                                          cache (XcheckGrowTodaySize C3a), else None
  price_held_for(raw_budget, today, ticker, price_check, needs_check)
                                          that set plus the name itself when this surface's own
                                          read is DISPUTED (a frozenset, fail closed): the ONE
                                          `price_held` the callers hand `in_lane`
  grow_listed(ticker, budget, today, *, price_held=None)
                                          True / False / None: is the name on today's Grow Today
                                          LIST (no allocation leg; the fund up-day leg, Q3)
  watchlist_emailed(ticker, allocs)       True / False / None: an unreleased emailed
                                          Watchlist allocation for the name (C3b-1)
  lane_member(ticker, budget)             True / False / None: is the name one of 🏠 Home's
                                          📋 Watchlist lane's sized names today (C3b-4)
  lane_budget(budget, memo, today, epoch) Home's budget cache when its Grow Today list may be
                                          read as the lane today (the memo is today's and at
                                          the current epoch), else None (A6 C9a-2)
  hold(bundle)                            the entry R:R as a hold dict, or None on a pass
  apply(decision, ...)                    the decision with the R:R hold applied (a NEW dict);
                                          stamps the lane it used as ``rr_in_lane``
  tile(decision, m, ...)                  the R:R metric's text and help for 📈 Analysis

Grow Today decides its own names (owner Q1 = C): the leg applies to a not-held Buy outside
today's Grow Today list and outside today's non-released allocations from Grow Today's own
emails (`GROW_ALLOC_SOURCES`; since C3b-1 an emailed Watchlist name is checked like any other). A lane that
can't be read for today (a cache from another ET day, None, offline) is None, and the leg
then APPLIES (fail closed). A held name's add stays Grow Today's call (Q3): no R:R leg. ETFs
meet the same leg (Q2). The R:R is `entry_rr.from_bundle` (unrounded) classified by
`entry_rr.classify` against `RR_ENTRY_MIN`; the unreadable cases ("unknown") are a hold of
their own, never a pass. No ledger row, no G-ID (Q4).

Pure: no clock, no streamlit, no I/O; inputs are never mutated. `in_lane`, `apply` and `tile`
never raise (`apply` withholds with `rr_failed` on any error); `hold` raises only on a
malformed bundle and its one caller catches that. Every threshold is `constants.RR_ENTRY_MIN`.
No text contains a dollar sign or a bold marker (`analysis_hold_banner` interpolates them
into raw HTML through `safe_html`); a clear condition is a bare condition because the banner
reads "Clears when: {clears_when}.".
"""
from __future__ import annotations

from stock_analyzer import analysis_fit_hold as _fit_hold
from stock_analyzer import budget_view as _budget_view
from stock_analyzer import entry_rr as _entry_rr
from stock_analyzer import price_dispute_hold as _pdh
from stock_analyzer import rr_pullback as _rr_pullback
from stock_analyzer.constants import RR_ENTRY_MIN
from stock_analyzer.rr_readout import fmt_ratio_vs

CHECK_RR = "rr"
CHECK_RR_UNREAD = "rr_unread"
CHECK_RR_FAILED = "rr_failed"

_BAR = f"{RR_ENTRY_MIN:g}:1"

# Allocation `source` labels (db._BUDGET_ALLOC_SOURCES spells the full set; a label set, not a
# threshold). An unreleased allocation puts a name in 🏠 Grow Today's lane only when it came from
# Grow Today's own emails; an emailed Watchlist name ("scan:watchlist") never does (C3b-1, OQ2).
GROW_ALLOC_SOURCES = frozenset({"scan:morning", "intraday"})
WATCHLIST_ALLOC_SOURCE = "scan:watchlist"

_WHY = {
    "missing_input": "a price, target or stop was missing",
    "stop_not_below_entry": "the stop isn't below today's price",
    "no_bundle": "no price data",
}
_WHY_DEFAULT = "an input was missing"

_CLEARS_UNREAD = "a price, a stop below it and a target can be read"
_CLEARS_FAILED = "the page reloads"

# The R/R metric's help line per state (a fact, or the leg's own hold).
_TILE_HELP_HELD_NAME = "A fact: a held name's add is Grow Today's call."
_TILE_HELP_LANE = "A fact: Grow Today decides this name's buy."
_TILE_HELP_HOLD = f"Held: the entry R:R is below the {_BAR} entry bar."
_TILE_HELP_HOLD_UNREAD = "Held: the entry R:R couldn't be measured."
_TILE_HELP_HOLD_FAILED = "Held: the entry R:R check couldn't run."
_TILE_HELP_PASS = f"Clears the {_BAR} entry bar."


def _plain(text) -> str:
    """No dollar sign and no bold marker survives into a text."""
    return str(text if text is not None else "").replace("**", "").replace("$", "").strip()


def _alloc_source(a) -> str:
    """An allocation row's `source`, stripped; "" when missing or not a string."""
    s = a.get("source") if isinstance(a, dict) else None
    return s.strip() if isinstance(s, str) else ""


def price_held_today(raw_budget, today) -> "frozenset | None":
    """The upper-cased tickers 🏠 Grow Today HELD today because their two price sources disagree
    (XcheckGrowTodaySize C3a), read from Home's RAW budget cache (`raw_budget`, NOT `lane_budget`'s
    result), or None when that can't be read for today.

    A frozenset (maybe empty = checked, none held) only when `raw_budget` is a dict whose ``day``
    equals today's ISO date and whose ``price_held`` is a list. A dispute is book-independent: after
    a trade bumps the epoch `lane_budget` reads None (Grow's list is pre-trade) but the cache's day
    stamp is still today's and `price_held` still stands (the trade republish keeps it), so this read
    does not wait for the epoch. A cache from another day, None, offline or malformed is None.
    Never raises."""
    try:
        if not isinstance(raw_budget, dict):
            return None
        _today_iso = today.isoformat() if hasattr(today, "isoformat") else str(today)
        if raw_budget.get("day") != _today_iso:
            return None
        held = raw_budget.get("price_held")
        if not isinstance(held, list):
            return None
        return frozenset(str(t).strip().upper() for t in held if str(t).strip())
    except Exception:
        return None


def price_held_for(raw_budget, today, ticker, price_check, needs_check) -> frozenset:
    """The `price_held` set a surface hands `in_lane` for one `ticker` (XcheckGrowTodaySize C3a): the
    names Grow Today price-held today (`price_held_today(raw_budget, today)`; empty when that can't
    be read) plus the upper-cased `ticker` itself when this surface's own just-read `price_check` is
    DISPUTED on a name that `needs_check` (`price_dispute_hold.own_dispute`). One helper for every
    caller so no surface can forget either half. Never raises: on an internal error it returns the
    ticker alone (out of lane, fail closed), or an empty set when even the ticker can't be read."""
    try:
        cached = price_held_today(raw_budget, today)
        held = set(cached) if cached is not None else set()
        if _pdh.own_dispute(price_check, needs_check):
            tk = str(ticker).strip().upper()
            if tk:
                held.add(tk)
        return frozenset(held)
    except Exception:
        try:
            tk = str(ticker).strip().upper()
            return frozenset({tk}) if tk else frozenset()
        except Exception:
            return frozenset()


def in_lane(ticker, budget, allocs, today, *, price_held=None) -> "bool | None":
    """Is `ticker` 🏠 Grow Today's own call today?

    True: it is in today's Grow Today list (`budget` is Home's budget cache describing
    `today` and carries `grow_tickers`, `budget_view.grow_list_known`) or it holds an
    emailed allocation for today that the owner has not released AND that came from Grow
    Today's own emails (`allocs`: a dict keyed by ticker, the shape `budget_room.released`
    reads; the row's `source` is in `GROW_ALLOC_SOURCES`; a released one is NOT in lane).
    False: both sources were read for today and the ticker is in neither.
    None: a source couldn't be read for today (a cache from another ET day, None, offline,
    malformed), or an unreleased row's source is missing, blank or unknown, and the Grow
    list didn't place it in lane. The caller applies the leg on both False and None. Never
    raises.

    A name Grow Today HELD today because its two price sources disagree (XcheckGrowTodaySize C1:
    `budget["price_held"]`, a list on a cache describing `today` whose Grow list is known) is NOT
    in lane: Grow's own call on it today is a hold, so the surface applies its own legs (the F-385
    price hold, the G-40 stretch leg and the R:R bar), whatever an unreleased Grow allocation says.
    A cache with no `price_held` list (built before C1, or unknown) behaves exactly as before.

    `price_held` (keyword, XcheckGrowTodaySize C3a) is `price_held_today(raw cache, today)`'s result,
    plus the caller's own just-read DISPUTED name: a ticker in it is NOT in lane, checked FIRST,
    before the Grow list and the allocation loop, and whether or not `budget` could be read (after a
    trade bumps the epoch `lane_budget` is None and an unreleased Grow allocation would otherwise
    return True for a name Grow price-held today). None / empty changes nothing.

    An emailed Watchlist name (`source` "scan:watchlist") is NOT in Grow Today's lane (owner
    OQ2, 2026-12-25): the email's G-40 and price-dispute checks ran only on the 09:45 price
    (the cron reads the cross-check since XcheckGrowTodaySize C2), and this leg was built for
    Grow Today's own emailed pick. Such a row
    reads like no row at all, so the name meets G-40, the R:R leg and the price-dispute hold
    on every surface. A row whose source can't be read fails closed (None)."""
    try:
        tk = str(ticker).strip().upper()
        if price_held is not None and tk in {str(t).strip().upper() for t in price_held}:
            return False
        grow_known = _budget_view.grow_list_known(budget, today)
        if grow_known:
            cache_held = budget.get("price_held")
            if isinstance(cache_held, list) and tk in {str(t).strip().upper() for t in cache_held}:
                return False
            grow = {str(t).strip().upper() for t in budget["grow_tickers"]}
            if tk in grow:
                return True
        allocs_known = isinstance(allocs, dict)
        unknown_source = False
        if allocs_known:
            for k, a in allocs.items():
                if str(k).strip().upper() != tk:
                    continue
                if not isinstance(a, dict):
                    return None                     # an unreadable allocation row
                if a.get("released_at"):
                    continue
                src = _alloc_source(a)
                if src in GROW_ALLOC_SOURCES:
                    return True
                if src != WATCHLIST_ALLOC_SOURCE:
                    unknown_source = True           # missing / blank / unknown: fail closed
        if unknown_source:
            return None
        if grow_known and allocs_known:
            return False
        return None
    except Exception:
        return None


def grow_listed(ticker, budget, today, *, price_held=None) -> "bool | None":
    """Is `ticker` on today's 🏠 Home Grow Today LIST (EtfBuyBarSplit Q3)? The fund up-day
    leg passes a flat-day fund only while Home's own list holds it.

    True: `budget` (the `lane_budget(...)` result: Home's budget cache, trusted only for
    today and the current epoch) describes `today` and carries `grow_tickers`
    (`budget_view.grow_list_known`), the ticker is in it, and it is neither in the cache's
    `price_held` list nor in the caller's `price_held`. False: the list is known and the
    ticker is not in it, or the ticker is price-held (Grow Today's own call on a price-held
    name is a hold; checked first, like `in_lane`, whether or not the list could be read).
    None: the list can't be read for today (a cache from another ET day or epoch, None,
    offline, malformed).

    NO allocation leg, unlike `in_lane`: an emailed allocation alone never counts (owner
    Q3, 2026-12-28). Never raises (-> None)."""
    try:
        tk = str(ticker).strip().upper()
        if not tk:
            return None
        if price_held is not None and tk in {str(t).strip().upper() for t in price_held}:
            return False
        if not _budget_view.grow_list_known(budget, today):
            return None
        cache_held = budget.get("price_held")
        if isinstance(cache_held, list) and tk in {str(t).strip().upper() for t in cache_held}:
            return False
        return tk in {str(t).strip().upper() for t in budget["grow_tickers"]}
    except Exception:
        return None


def watchlist_emailed(ticker, allocs) -> "bool | None":
    """Was `ticker` emailed as a 📋 Watchlist buy today and not released?

    True: `allocs` (a dict keyed by ticker) has an unreleased row for the ticker whose
    `source` is "scan:watchlist". False: `allocs` is a readable dict and has no such row
    (no row, a released one, or another source). None: `allocs` isn't a dict, or the
    ticker's row isn't one. Never raises."""
    try:
        if not isinstance(allocs, dict):
            return None
        tk = str(ticker).strip().upper()
        found = False
        for k, a in allocs.items():
            if str(k).strip().upper() != tk:
                continue
            if not isinstance(a, dict):
                return None
            if not a.get("released_at") and _alloc_source(a) == WATCHLIST_ALLOC_SOURCE:
                found = True
        return found
    except Exception:
        return None


def lane_member(ticker, budget) -> "bool | None":
    """Is `ticker` in the 🏠 Home 📋 Watchlist lane's sized names today (C3b-4)?

    `budget` is the `lane_budget(...)` result (Home's budget cache, or None). True: it is a dict
    whose `lane_tickers` is a list holding the upper-cased ticker. False: `lane_tickers` is a list
    without it. None: `budget` is None / not a dict, or `lane_tickers` is None / not a list (the
    lane isn't wired or isn't an "ok" one: unknown, never "not a member"). Never raises."""
    try:
        if not isinstance(budget, dict):
            return None
        names = budget.get("lane_tickers")
        if not isinstance(names, list):
            return None
        tk = str(ticker).strip().upper()
        return tk in {str(t).strip().upper() for t in names}
    except Exception:
        return None


def lane_budget(budget, memo, today, epoch):
    """Home's `_new_position_budget_cache` when its Grow Today list may be read as Grow
    Today's lane today, else None (A6 C9a-2, owner U2 2026-12-24).

    After a trade or a sector edit, `_refresh_portfolio_cache_after_trade` bumps the epoch
    and republishes the cache at the NEW epoch from the PRE-trade memo Brief (app.py
    ~3773-3792), so the cache's day and stamp read current while `grow_tickers` is
    pre-trade. The memo is the only record of which book the list was built for.

    Returns `budget` only when `memo` is a dict, memo["date"] equals today's ISO date, and
    memo["epoch"] and `epoch` are real ints (not bool) and equal. Otherwise None: `in_lane`'s
    Grow leg reads unknown and the stretch / R:R legs apply until Home rebuilds. The
    emailed-allocation leg is unaffected. Pure; never raises (-> None)."""
    try:
        if not isinstance(memo, dict):
            return None
        _today_iso = today.isoformat() if hasattr(today, "isoformat") else str(today)
        if memo["date"] != _today_iso:
            return None
        m_epoch = memo["epoch"]
        for e in (m_epoch, epoch):
            if not isinstance(e, int) or isinstance(e, bool):
                return None
        return budget if m_epoch == epoch else None
    except Exception:
        return None


def hold(bundle) -> "dict | None":
    """The entry R:R as a hold ``{"check", "reason", "clears_when", "gate_value"}`` (plain
    text), or None when it clears `RR_ENTRY_MIN`. Measured on the bundle triple
    (current_price, stop, targets.base) with `entry_rr.from_bundle`, classified unrounded.

    "below" -> `rr`, "no_upside" -> `rr`, "unknown" -> `rr_unread` (never a pass). The
    reason's ratio is `fmt_ratio_vs`, so 1.995 never reads 2.0. May raise on a malformed
    bundle: `apply` catches that and withholds."""
    m = _entry_rr.from_bundle(bundle)
    cls = _entry_rr.classify(m)
    if cls == "pass":
        return None
    if cls == "below":
        rr = m["rr"]
        t = bundle.get("targets") if isinstance(bundle, dict) else None
        t = t if isinstance(t, dict) else {}
        pb = _rr_pullback.pullback_to_rr(
            bundle.get("current_price"), bundle.get("stop"), t.get("base"), m.get("base_source"))
        if pb.get("state") == "ok":
            clears = (f"the price is near {pb['price']:.2f} or lower ({pb['pct']:+.1f}%), "
                      f"where the entry R:R reaches {_BAR}")
        else:
            clears = f"the entry R:R reaches {_BAR}"
        return {"check": CHECK_RR,
                "reason": _plain(f"the entry R:R is {fmt_ratio_vs(rr, RR_ENTRY_MIN)}:1, "
                                 f"below the {_BAR} entry bar"),
                "clears_when": _plain(clears), "gate_value": rr}
    if cls == "no_upside":
        return {"check": CHECK_RR,
                "reason": (f"there is no upside to the base target at today's price, so the "
                           f"entry fails the {_BAR} R:R bar"),
                "clears_when": f"the entry R:R reaches {_BAR}", "gate_value": None}
    why = _WHY.get(m.get("why"), _WHY_DEFAULT)
    return {"check": CHECK_RR_UNREAD,
            "reason": f"the entry R:R couldn't be measured ({why})",
            "clears_when": _CLEARS_UNREAD, "gate_value": None}


def _failed() -> dict:
    return {"check": CHECK_RR_FAILED, "reason": "the entry R:R check couldn't run",
            "clears_when": _CLEARS_FAILED, "gate_value": None}


def _fund_hold(h, bundle) -> "dict | None":
    """A fund's R:R hold carries ``same_check`` None: the banner then states no "applies the
    same check" sentence, because no other surface applies this bar to a fund (📋 Watchlist
    has no fund branch; 🏠 Grow Today's R:R rule, G-32, is still in shadow). A stock's hold
    carries no key (the banner's default line is true: Watchlist G-13 holds the same name)."""
    if isinstance(h, dict) and _fit_hold._is_etf(bundle):
        h["same_check"] = None
    return h


def apply(decision, *, ticker, bundle, lane) -> dict:
    """The decision with the entry R:R hold applied (a NEW dict).

    Acts only when ``decision["entry_checked"]`` is True (a not-held Buy); anything else, and
    a name in Grow Today's lane (`lane` is True), comes back unchanged (a copy). On an R:R
    hold:
      * the decision was offering a size -> `offer_size` False, `hold` = the R:R hold,
        `holds` = [the R:R hold], `reason_if_no_size` = its reason;
      * it was already held (trend, tone, a fit hold) -> the R:R hold joins `holds` (the
        banner lists it under "Also:"); the binding hold is unchanged.
    A measure that raises withholds with `rr_failed`, never a pass. Whenever the entry was
    checked the returned decision carries ``rr_in_lane`` (True / False / None) so the page reads
    the lane this decision used and never re-derives it. A fund's hold carries
    ``same_check`` None (see `_fund_hold`). Never raises."""
    if not isinstance(decision, dict):
        return decision
    out = dict(decision)
    for _k in ("holds", "unchecked", "passed"):
        v = out.get(_k)
        if isinstance(v, list):
            out[_k] = list(v)
    if out.get("entry_checked") is True:
        out["rr_in_lane"] = lane if isinstance(lane, bool) else None   # the lane this read used
    try:
        if out.get("entry_checked") is not True or lane is True:
            return out
        h = _fund_hold(hold(bundle), bundle)
    except Exception:
        h = _fund_hold(_failed(), bundle)
    if h is None:
        return out
    prior = out.get("holds")
    prior = list(prior) if isinstance(prior, (list, tuple)) else []
    if out.get("offer_size") is True:
        out["offer_size"] = False
        out["hold"] = h
        out["holds"] = [h]
        out["reason_if_no_size"] = h["reason"]
    else:
        out["holds"] = prior + [h]
    return out


def tile(decision, m, *, held) -> dict:
    """The R/R metric's text and help for 📈 Analysis: ``{"text", "help"}``.

    `text` is the ratio ("2.5:1") or "N/A" (`m` is an `entry_rr.measure` result). `help`
    names the state in one sentence: a fact for a held name or a name in Grow Today's lane
    (read from the decision's ``rr_in_lane`` stamp, never re-derived), the leg's own hold, or
    "clears the bar"; "" when the leg never ran on the decision. Never raises."""
    try:
        rr = m.get("rr") if isinstance(m, dict) else None
        ok = (isinstance(rr, (int, float)) and not isinstance(rr, bool)
              and rr == rr and rr > 0)
        text = f"{fmt_ratio_vs(rr, RR_ENTRY_MIN)}:1" if ok else "N/A"
        if held is True:
            return {"text": text, "help": _TILE_HELP_HELD_NAME}
        if isinstance(decision, dict) and decision.get("rr_in_lane") is True:
            return {"text": text, "help": _TILE_HELP_LANE}
        holds = decision.get("holds") if isinstance(decision, dict) else None
        checks = {h.get("check") for h in holds if isinstance(h, dict)} \
            if isinstance(holds, (list, tuple)) else set()
        if CHECK_RR_FAILED in checks:
            return {"text": text, "help": _TILE_HELP_HOLD_FAILED}
        if CHECK_RR_UNREAD in checks:
            return {"text": text, "help": _TILE_HELP_HOLD_UNREAD}
        if CHECK_RR in checks:
            return {"text": text, "help": _TILE_HELP_HOLD}
        if isinstance(m, dict) and _entry_rr.classify(m) == "pass":
            return {"text": text, "help": _TILE_HELP_PASS}
        return {"text": text, "help": ""}
    except Exception:
        return {"text": "N/A", "help": ""}

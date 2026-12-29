"""Grow Today transparency helpers — firmness badge and drop-off trace.

Pure logic: no Streamlit, no DB, no API calls. All inputs are supplied by the
caller (app.py), which assembles them from session state and the Grow Today
grow_buckets dict. The output dicts deliberately carry NO sizing/entry/stop/
shares keys — the trace is structurally incapable of rendering as a buy signal.
"""
from __future__ import annotations

from stock_analyzer.constants import COMPOSITE_BUY, COMPOSITE_STRONG_BUY
from stock_analyzer import risk_off_session


def firmness(composite: float, tier_floor: float, margin: float) -> str:
    """Return 'at_line' when (composite - tier_floor) <= margin, else 'well_clear'.

    The boundary is inclusive: a pick whose composite is exactly (tier_floor +
    margin) is still 'at_line'. Used to badge picks that are clearing the entry
    bar by a slim margin — a routine intraday move could push the composite
    below the floor.

    Args:
        composite:  The pick's current composite score (0–100).
        tier_floor: The tier boundary the pick sits above (e.g. 65 or 75).
        margin:     Band width above the floor (constants.COMPOSITE_FIRMNESS_MARGIN).

    Returns:
        'at_line' or 'well_clear'.
    """
    return "at_line" if (composite - tier_floor) <= margin else "well_clear"


def tier_floor_for(composite: float) -> float:
    """Return the tier floor the pick currently sits above.

    composite >= COMPOSITE_STRONG_BUY (75) → floor 75 (Strong Buy line).
    composite >= COMPOSITE_BUY (65)        → floor 65 (Buy line).

    Callers should only pass a composite that already cleared COMPOSITE_BUY —
    the result is undefined for composites below that floor.
    """
    if composite >= COMPOSITE_STRONG_BUY:
        return float(COMPOSITE_STRONG_BUY)
    return float(COMPOSITE_BUY)


def derive_dropoffs(
    surfaced_today: list[dict],
    current_new_pick_tickers: set[str],
    grow_buckets: dict,
    reduce_calls: dict | None,
    acted_or_held_tickers: set[str],
) -> list[dict]:
    """Identify picks that surfaced today as new_pick but are no longer clearing.

    Scoped to new_pick only (spec constraint) — buy_candidate and add_winner
    are intentionally excluded.

    Parameters
    ----------
    surfaced_today:
        One dict per ticker that surfaced today as a new_pick. Each dict must
        carry ``ticker``, ``first_seen_at``, and ``composite_at_surface``.
        Caller must pass the EARLIEST-surfaced row per ticker (min by
        surfaced_at). All ticker strings are normalised to uppercase internally.
    current_new_pick_tickers:
        Uppercased set of tickers still showing as new_picks this pass.
    grow_buckets:
        The Grow Today output dict (from daily_briefing._grow_today()). Keys
        read: ``composite_skipped``, ``sector_blocked_picks``,
        ``macro_blocked_picks``, ``composite_unavailable``,
        ``sector_unknown_picks``, ``news_skipped``, ``earnings_waiting``,
        ``beta_blocked_picks``, ``beta_unknown_picks``, ``fit_unpriced_picks``,
        ``earnings_unknown_picks``, ``deterioration_held_picks``,
        ``deterioration_unread_picks``, ``price_held_picks``, ``group_held_picks``,
        ``group_held_other``, ``overflow_picks``, ``flat_day_held``.
    reduce_calls:
        Dict of {ticker_upper: item} from session_state["_reduce_calls"].
        Pass None when the Brief was offline — the None path falls through to
        the next reason in the priority chain (no crash, no fabricated reason).
    acted_or_held_tickers:
        Uppercased union of today's BUY trades and current holdings tickers. A
        ticker present here is excluded from the dropped set — the user already
        acted on it or holds it, so its absence from new_picks is expected, not
        a drop.

    Returns
    -------
    list[dict]
        One entry per dropped ticker, sorted ascending by ticker. Each dict
        carries:
            ticker               (str)
            first_seen_at        (str | None) — surfaced_at from the log row
            composite_at_surface (float | None)
            current_composite    (float | None) — from composite_skipped if present
            reason_code          (str)  — one of:
                                    reduce_call | composite_below_bar |
                                    sector_blocked | macro_blocked |
                                    composite_unavailable | sector_unknown |
                                    skip_verdict | earnings_wait |
                                    beta_blocked | beta_unknown | fit_unpriced |
                                    earnings_unknown | own_chart_exit |
                                    own_chart_unread | price_dispute | group_held |
                                    pacing | flat_day_hold | unattributed
            reason_text          (str)  — human-readable sentence
            has_confident_reason (bool) — False only on 'unattributed'

        Deliberately NO sizing/entry/stop/shares keys.
    """
    # Build lookup maps from grow_buckets, keyed by uppercase ticker.
    # Each bucket is a list in the grow_today output; `.get(k, [])` guards a
    # missing key. These are internal buckets built fresh each pass (never an
    # offline session-cache sentinel), so an absent bucket legitimately means
    # "no names here" — there is no None-vs-empty distinction to preserve.
    _comp_skip_map: dict[str, dict] = {}
    for _item in grow_buckets.get("composite_skipped", []):
        _t = str(_item.get("ticker", "")).upper()
        if _t:
            _comp_skip_map[_t] = _item

    _sector_blocked_map: dict[str, dict] = {}
    for _item in grow_buckets.get("sector_blocked_picks", []):
        _t = str(_item.get("ticker", "")).upper()
        if _t:
            _sector_blocked_map[_t] = _item

    _macro_blocked_map: dict[str, dict] = {}
    for _item in grow_buckets.get("macro_blocked_picks", []):
        _t = str(_item.get("ticker", "")).upper()
        if _t:
            _macro_blocked_map[_t] = _item

    _comp_unavail_set: set[str] = {
        str(_item.get("ticker", "")).upper()
        for _item in grow_buckets.get("composite_unavailable", [])
        if _item.get("ticker")
    }

    _sector_unknown_map: dict[str, dict] = {}
    for _item in grow_buckets.get("sector_unknown_picks", []):
        _t = str(_item.get("ticker", "")).upper()
        if _t:
            _sector_unknown_map[_t] = _item

    _news_skip_map: dict[str, dict] = {}
    for _item in grow_buckets.get("news_skipped", []):
        _t = str(_item.get("ticker", "")).upper()
        if _t:
            _news_skip_map[_t] = _item

    _earn_wait_map: dict[str, dict] = {}
    for _item in grow_buckets.get("earnings_waiting", []):
        _t = str(_item.get("ticker", "")).upper()
        if _t:
            _earn_wait_map[_t] = _item

    # Names still ON SCREEN in Grow Today, just not as a sized pick: cleared every
    # check but lost to pacing (overflow_picks), or held by the flat-day check
    # (flat_day_held). Without these the trace would call them "re-priced below
    # the entry bar" while the overflow line beside it says they cleared.
    _beta_blocked_map: dict[str, dict] = {}
    for _item in grow_buckets.get("beta_blocked_picks", []):
        _t = str(_item.get("ticker", "")).upper()
        if _t:
            _beta_blocked_map[_t] = _item

    _beta_unknown_map: dict[str, dict] = {}
    for _item in grow_buckets.get("beta_unknown_picks", []):
        _t = str(_item.get("ticker", "")).upper()
        if _t:
            _beta_unknown_map[_t] = _item

    # Buy-check C5 (chunk A): held because a holding in the pick's sector couldn't
    # be priced (absent on a bucket dict built before C5 -> no names).
    _fit_unpriced_map: dict[str, dict] = {}
    for _item in grow_buckets.get("fit_unpriced_picks", []):
        _t = str(_item.get("ticker", "")).upper()
        if _t:
            _fit_unpriced_map[_t] = _item

    # Buy-check C3b: held because the name's next earnings date couldn't be confirmed
    # (absent on a bucket dict built before C3b -> no names).
    _earn_unknown_map: dict[str, dict] = {}
    for _item in grow_buckets.get("earnings_unknown_picks", []):
        _t = str(_item.get("ticker", "")).upper()
        if _t:
            _earn_unknown_map[_t] = _item

    # D1 C3: held because the pick's own chart reads EXIT (G-42g) / couldn't be read (absent on a
    # bucket dict built before C3 -> no names).
    _chart_held_map: dict[str, dict] = {}
    for _item in grow_buckets.get("deterioration_held_picks", []):
        _t = str(_item.get("ticker", "")).upper()
        if _t:
            _chart_held_map[_t] = _item
    _chart_unread_map: dict[str, dict] = {}
    for _item in grow_buckets.get("deterioration_unread_picks", []):
        _t = str(_item.get("ticker", "")).upper()
        if _t:
            _chart_unread_map[_t] = _item

    # XcheckGrowTodaySize C1: held because the pick's two price sources disagree (absent on a
    # bucket dict built before C1 -> no names).
    _price_held_map: dict[str, dict] = {}
    for _item in grow_buckets.get("price_held_picks", []):
        _t = str(_item.get("ticker", "")).upper()
        if _t:
            _price_held_map[_t] = _item

    # ClusterWeightUncapped C2a: held by the correlated-group cap (a would-be pick, or an
    # overflow name the cap moved; absent on a bucket dict built before C2a -> no names).
    _group_held_map: dict[str, dict] = {}
    for _gb in ("group_held_other", "group_held_picks"):
        for _item in grow_buckets.get(_gb, []):
            _t = str(_item.get("ticker", "")).upper()
            if _t:
                _group_held_map[_t] = _item

    _overflow_map: dict[str, dict] = {}
    for _item in grow_buckets.get("overflow_picks", []):
        _t = str(_item.get("ticker", "")).upper()
        if _t:
            _overflow_map[_t] = _item

    _flat_held_map: dict[str, dict] = {}
    for _item in grow_buckets.get("flat_day_held", []):
        _t = str(_item.get("ticker", "")).upper()
        if _t:
            _flat_held_map[_t] = _item

    # Build deduplicated surfaced-today map: earliest row per ticker.
    # Caller is expected to pass min-by-surfaced_at rows, but this layer also
    # guards: if two rows arrive for the same ticker, keep the earlier one.
    _surfaced_map: dict[str, dict] = {}
    for _row in surfaced_today:
        _t = str(_row.get("ticker", "")).upper()
        if not _t:
            continue
        if _t not in _surfaced_map:
            _surfaced_map[_t] = _row
        else:
            _existing_ts = str(_surfaced_map[_t].get("first_seen_at") or "")
            _new_ts = str(_row.get("first_seen_at") or "")
            if _new_ts and _new_ts < _existing_ts:
                _surfaced_map[_t] = _row

    # Normalise input sets to uppercase for case-insensitive comparison.
    _upper_current = {str(_t).upper() for _t in current_new_pick_tickers}
    _upper_acted   = {str(_t).upper() for _t in acted_or_held_tickers}

    # Dropped = surfaced today, but not currently showing AND not acted/held.
    _dropped_tickers = set(_surfaced_map.keys()) - _upper_current - _upper_acted

    result: list[dict] = []
    for _t in sorted(_dropped_tickers):
        _row = _surfaced_map[_t]
        _first_seen_at       = _row.get("first_seen_at")
        _composite_at_surf   = _row.get("composite_at_surface")
        _current_composite: float | None = None
        _reason_code         = "unattributed"
        _reason_text         = ""
        _has_confident       = False

        # Reason attribution priority:
        # reduce_calls → composite_skipped → sector_blocked_picks
        # → macro_blocked_picks → composite_unavailable → sector_unknown_picks
        # → news_skipped → earnings_waiting → beta_blocked_picks
        # → beta_unknown_picks → fit_unpriced_picks → earnings_unknown_picks
        # → deterioration_held_picks → deterioration_unread_picks (D1 C3: the policy hold first)
        # → price_held_picks → group_held (group_held_picks / group_held_other) → overflow_picks
        # → flat_day_held → unattributed
        if reduce_calls is not None and _t in reduce_calls:
            _reason_code   = "reduce_call"
            # RiskOffRepeatsAfterLog C1b: a name whose risk-off trim today's sales already cover
            # still pauses the add, but no sell call is active on it (C2: or its next trim is held
            # across sessions: the same hold entry kind, one text true for both). Since
            # FixedPctTrimRepeatsAfterLog C1 `is_hold_item` also matches a fixed-percent trim's
            # hold entry, so the reason names no specific trim.
            _reason_text   = (
                f"the trim on {_t} is done and the rest is held, so there is no add today"
                if risk_off_session.is_hold_item(reduce_calls.get(_t))
                else f"a Reduce/Exit call is now active on {_t}")
            _has_confident = True

        elif _t in _comp_skip_map:
            _ci  = _comp_skip_map[_t]
            _cur_c = _ci.get("composite_score")
            _cur_l = _ci.get("composite_label", "")
            _current_composite = _cur_c
            _parts: list[str] = []
            if _cur_c is not None:
                _parts.append(f"composite now {_cur_c:.0f}/100")
            if _cur_l:
                _parts.append(f"({_cur_l})")
            _reason_code   = "composite_below_bar"
            _reason_text   = (
                "composite re-priced below the entry bar: "
                + (" ".join(_parts) if _parts else "below Buy threshold")
            )
            _has_confident = True

        elif _t in _sector_blocked_map:
            _si = _sector_blocked_map[_t]
            _reason_code   = "sector_blocked"
            _reason_text   = _si.get("reason", "sector concentration cap reached")
            _has_confident = True

        elif _t in _macro_blocked_map:
            _mi = _macro_blocked_map[_t]
            _reason_code   = "macro_blocked"
            _reason_text   = _mi.get("reason", "imminent macro event suppression")
            _has_confident = True

        elif _t in _comp_unavail_set:
            _reason_code   = "composite_unavailable"
            _reason_text   = "fundamentals momentarily unavailable this pass"
            _has_confident = True

        elif _t in _sector_unknown_map:
            # Lowest-priority named reason (2026-09-30, sector_gate_spec.md):
            # mirrors _grow_today's own gate ordering, where the sector-unknown
            # check is the LAST gate a pick can fall into, after every ETF/
            # stale/fundamentals/composite check above has already passed it.
            _ui = _sector_unknown_map[_t]
            _reason_code   = "sector_unknown"
            _reason_text   = _ui.get(
                "reason",
                "sector unknown — the sector ceiling and macro sector checks couldn't run",
            )
            _has_confident = True

        elif _t in _news_skip_map:
            # F-302 (2026-10-14): mirrors _grow_today, where the reconciled-
            # skip hold-out is the LAST gate, after sector-unknown. Usually
            # negative news that arrived after the name first surfaced.
            _ni = _news_skip_map[_t]
            _current_composite = _ni.get("composite_score")
            _lbl = str(_ni.get("label") or "").strip()
            _reason_code   = "skip_verdict"
            _reason_text   = (
                f"its signal check now says skip ({_lbl})" if _lbl
                else "its signal check now says skip"
            )
            _has_confident = True

        elif _t in _earn_wait_map:
            # F-303: the last hold-out in _grow_today, after the skip checks.
            _ei = _earn_wait_map[_t]
            _current_composite = _ei.get("composite_score")
            _lbl = str(_ei.get("label") or "").strip()
            _reason_code   = "earnings_wait"
            _reason_text   = (
                f"earnings are now imminent — waiting for the post-print setup ({_lbl})" if _lbl
                else "earnings are now imminent — waiting for the post-print setup"
            )
            _has_confident = True

        elif _t in _beta_blocked_map:
            # G-06 (beta-gate C2): checked after the earnings hold in _grow_today.
            _bi = _beta_blocked_map[_t]
            _current_composite = _bi.get("composite_score")
            _reason_code   = "beta_blocked"
            _reason_text   = _bi.get("reason") or "portfolio beta hold"
            _has_confident = True

        elif _t in _beta_unknown_map:
            _bi = _beta_unknown_map[_t]
            _current_composite = _bi.get("composite_score")
            _reason_code   = "beta_unknown"
            _reason_text   = _bi.get("reason") or "portfolio beta couldn't be checked"
            _has_confident = True

        elif _t in _fit_unpriced_map:
            # Buy-check C5: the last policy hold in _grow_today, after the beta hold.
            _fi = _fit_unpriced_map[_t]
            _current_composite = _fi.get("composite_score")
            _reason_code   = "fit_unpriced"
            _reason_text   = (_fi.get("reason")
                              or "a holding in its sector couldn't be priced")
            _has_confident = True

        elif _t in _earn_unknown_map:
            # Buy-check C3b: the last data hold in _grow_today, after the unpriced hold.
            _ei = _earn_unknown_map[_t]
            _current_composite = _ei.get("composite_score")
            _reason_code   = "earnings_unknown"
            _reason_text   = (_ei.get("reason")
                              or "its next earnings date couldn't be confirmed")
            _has_confident = True

        elif _t in _chart_held_map:
            # D1 C3: the own-chart hold (G-42g), held where the slots fill, before the price abstention.
            _ci = _chart_held_map[_t]
            _current_composite = _ci.get("composite_score")
            _reason_code   = "own_chart_exit"
            _reason_text   = (_ci.get("reason")
                              or "its own chart reads EXIT")
            _has_confident = True

        elif _t in _chart_unread_map:
            _ci = _chart_unread_map[_t]
            _current_composite = _ci.get("composite_score")
            _reason_code   = "own_chart_unread"
            _reason_text   = (_ci.get("reason")
                              or "its own chart couldn't be read")
            _has_confident = True

        elif _t in _price_held_map:
            # XcheckGrowTodaySize C1: held where the slots fill, after every check above.
            _pi = _price_held_map[_t]
            _current_composite = _pi.get("composite_score")
            _reason_code   = "price_dispute"
            _reason_text   = (_pi.get("reason")
                              or "its two price sources disagree")
            _has_confident = True

        elif _t in _group_held_map:
            # ClusterWeightUncapped C2a: the correlated-group cap, the final pass over Grow Today.
            _gi = _group_held_map[_t]
            _current_composite = _gi.get("composite_score")
            _reason_code   = "group_held"
            _reason_text   = (_gi.get("reason")
                              or "held by the correlated-group cap")
            _has_confident = True

        elif _t in _overflow_map:
            _oi = _overflow_map[_t]
            _current_composite = _oi.get("composite_score")
            _reason_code   = "pacing"
            _reason_text   = "now held back only by pacing — see Also cleared below"
            _has_confident = True

        elif _t in _flat_held_map:
            _fi = _flat_held_map[_t]
            _current_composite = _fi.get("composite_score")
            _reason_code   = "flat_day_hold"
            _reason_text   = "held on today's flat-market check — see below"
            _has_confident = True

        else:
            _reason_code   = "unattributed"
            # Deliberately NO timestamp in this sentence. The render layer
            # already prints first_seen_at two clauses earlier, formatted to
            # ET by _fmt_first_seen(). Interpolating the raw field repeated
            # the SAME instant as an unformatted UTC ISO string with
            # microseconds, directly beside its own ET rendering - so it read
            # as a second, later event, and broke the app-wide ET convention
            # for user-facing dates. Found on a live screenshot 2026-08-26.
            _reason_text   = (
                f"no longer clearing this pass — its momentum or composite "
                f"re-priced below the entry bar; "
                f"re-run Refresh Signals for a fresh pass."
            )
            _has_confident = False

        result.append({
            "ticker":               _t,
            "first_seen_at":        _first_seen_at,
            "composite_at_surface": _composite_at_surf,
            "current_composite":    _current_composite,
            "reason_code":          _reason_code,
            "reason_text":          _reason_text,
            "has_confident_reason": _has_confident,
        })

    return result

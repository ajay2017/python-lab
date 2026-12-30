"""ONE call and ONE reason phrase for a name 🏠 Grow Today holds, read by every surface that words it
(D1 C5 fix round B1, spec c:/tmp/planner_1229/d1_c5_fix_spec.md).

Before this module the morning email (`email_held_list`) and the 📋 Watchlist page (`watchlist_mirror`) each
kept their own per-list table, and they disagreed: the email called `composite_skipped` "not a buy" where
the page called it "No decision"; the email lowered a group item whose own check is a group abstention to
"no decision" where the page kept it amber. The same name read two ways on the two surfaces the owner reads
a call from. The page's table WON (it shipped reviewed; no new policy) except for `composite_skipped`, a
composite that loaded below the Buy line: a firm hold, so "not a buy" on both (the page's grey call for it
was a defect). Both surfaces now read this one:

  * the per-list table: every `watchlist_lane.VETO_KEYS` list -> (kind, reason phrase). A list that is a
    check that couldn't run is "no decision"; every other list is a firm hold, "not a buy today";
  * the per-item override, applied on BOTH surfaces:
      - an item whose own `check` is a lane abstention (a group read that couldn't run, a trend that
        couldn't be read, ...) is "no decision" whichever list holds it;
      - an `etf_screened_out` item of `kind == "beta_unknown"` (the fund's beta check couldn't run) is
        "no decision";
      - a `news_skipped` item with no `reason` of its own (the "❌ Skip — Signals Disagree" item, or the
        legacy-conflicted one) states its own `label` / `one_liner`, not "its news reads negative".

Pure: no I/O, no clock, no streamlit; never raises; inputs are never mutated. Plain text, no dollars.
Decision-bearing (it sets the call a held name is stated with), so it is a `_GATE_FILES` member.
"""
from __future__ import annotations

from stock_analyzer import watchlist_lane

# the two calls a held name is stated with; the same strings as `watchlist_card_call.KIND_NOT_TODAY` /
# `KIND_NO_DECISION` and `watchlist_mirror.KIND_*` (tests/test_grow_veto_kind.py pins the equality)
NOT_TODAY = "not_today"
NO_DECISION = "no_decision"

# Grow Today's own hold list -> (the call, the reason it states for a name): a plain restatement of the
# list's own meaning (`daily_briefing.build_daily_briefing`). The keys must equal `set(VETO_KEYS)` exactly
# (a class test fails on an unclassified key).
VETO_WORDS = {
    "macro_blocked_picks": (NOT_TODAY, "a macro-event check holds it"),
    "sector_blocked_picks": (NOT_TODAY, "its sector is over the cap"),
    "sector_unknown_picks": (NO_DECISION, "its sector couldn't be classified"),
    "beta_blocked_picks": (NOT_TODAY, "the portfolio-beta check holds it"),
    "beta_unknown_picks": (NO_DECISION, "the portfolio-beta check couldn't run"),
    "fit_unpriced_picks": (NO_DECISION, "a holding in its sector couldn't be priced"),
    "earnings_unknown_picks": (NO_DECISION, "its next earnings date couldn't be confirmed"),
    "earnings_waiting": (NOT_TODAY, "earnings are imminent, so it waits for the post-print setup"),
    "news_skipped": (NOT_TODAY, "its news reads negative"),
    "flat_day_held": (NOT_TODAY, "the flat-day check holds it"),
    "price_held_picks": (NOT_TODAY, "its two price sources disagree"),
    # D1 C3: a check that couldn't run (the firm EXIT hold is a not-a-buy)
    "deterioration_held_picks": (NOT_TODAY, "its own chart reads EXIT"),
    "deterioration_unread_picks": (NO_DECISION, "its own chart couldn't be read"),
    "group_held_picks": (NOT_TODAY, "the correlated-group cap holds it"),
    "group_held_adds": (NOT_TODAY, "the correlated-group cap holds it"),
    "group_held_other": (NOT_TODAY, "the correlated-group cap holds it"),
    # a composite that loaded and is below the Buy line (daily_briefing ~2188): a firm hold, not a check
    # that couldn't run (the page's grey call for it, d5bbb1e1, was a defect: lead, fix round 2026-12-30)
    "composite_skipped": (NOT_TODAY, "its composite score is below the buy line"),
    "etf_screened_out": (NOT_TODAY, "the ETF screen holds it"),
    "trend_held_picks": (NOT_TODAY, "the S&P 500 trend holds new entries"),
}

UNKNOWN_PHRASE = "it is on one of its hold lists"     # a list this table doesn't know: a firm hold
_GROUP_ABSTAIN_PHRASE = "the correlated-group check couldn't run"
_ABSTAIN_PHRASE = "its check couldn't run"          # last fallback: a check this map doesn't name
# An overridden "no decision" states a FIXED phrase per check, never the item's own `reason`: those are
# full sentences that can carry their own call ("Held — … not a green light", "No buy decision on …"),
# a second voice beside "No decision" (Opus confirming round 2026-12-30, finding 1).
_CHECK_PHRASE = {
    "group_unread": _GROUP_ABSTAIN_PHRASE,
    "group_unmeasured": _GROUP_ABSTAIN_PHRASE,
    "trend_unread": "the S&P 500 trend couldn't be read",
    "check_failed": "its entry check couldn't run",
    "beta_unknown": "the portfolio-beta check couldn't run",
    "deterioration_unread": "its own chart couldn't be read",
    "earnings_unknown": "its next earnings date couldn't be confirmed",
    "fund_bar_unread": "the fund buy bar couldn't be read",
    "macro_unknown_sector": "its sector couldn't be classified for the macro-event check",
    "macro_unread": "the macro-event check couldn't run",
    "stretch_unread": "its price stretch couldn't be read",
    "tone_unread": "the market tone couldn't be read",
    "trades_unread": "today's trades couldn't be read",
    "fit_unknown": "its fit with your holdings couldn't be checked",
    "fit_unpriced": "a holding in its sector couldn't be priced",
    "sector_unknown": "its sector couldn't be classified",
}
_BETA_UNKNOWN_KIND = "beta_unknown"
_ETF_KEY, _NEWS_KEY = "etf_screened_out", "news_skipped"


def _text(v) -> "str | None":
    """The item's own wording: a non-blank string with its trailing full stop removed, else None."""
    if isinstance(v, str) and v.strip():
        return v.strip().rstrip(".").strip() or None
    return None


def _is_abstention_check(check) -> bool:
    try:
        return check in (watchlist_lane._ABSTAIN_HOLD | watchlist_lane._ABSTAIN_SUPPRESSION)
    except TypeError:        # an unhashable check
        return False


def classify(key, item=None) -> "tuple[str, str]":
    """``(call, reason)`` for a name held through Grow Today's `key` list: ``call`` is `NOT_TODAY` or
    `NO_DECISION`; ``reason`` is a phrase with no trailing full stop.

    From the per-list table (`VETO_WORDS`; an unknown list is a firm hold with `UNKNOWN_PHRASE`), then the
    per-item override when `item` (the list's own entry, a dict) is given: a lane-abstention `check`, or an
    ETF fund `kind == "beta_unknown"`, makes it `NO_DECISION` stated with `_CHECK_PHRASE`'s fixed phrase
    for the item's check (else the group or generic fallback), never the item's own reason; a `news_skipped` item with no `reason` of its own states its
    `label` (else `one_liner`). Never raises."""
    try:
        call, reason = VETO_WORDS.get(key, (NOT_TODAY, UNKNOWN_PHRASE))
        if not isinstance(item, dict):
            return call, reason
        own = _text(item.get("reason"))
        if call != NO_DECISION and _is_abstention_check(item.get("check")):
            fallback = (_GROUP_ABSTAIN_PHRASE if key in watchlist_lane._GROUP_VETO_KEYS
                        else _ABSTAIN_PHRASE)
            return NO_DECISION, _CHECK_PHRASE.get(item.get("check")) or fallback
        if key == _ETF_KEY and item.get("kind") == _BETA_UNKNOWN_KIND:
            return NO_DECISION, VETO_WORDS["beta_unknown_picks"][1]
        if key == _NEWS_KEY and own is None:
            return call, _text(item.get("label")) or _text(item.get("one_liner")) or reason
        return call, reason
    except Exception:
        return NO_DECISION, UNKNOWN_PHRASE      # a call that couldn't be worked out is no decision

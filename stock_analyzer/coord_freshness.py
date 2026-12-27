"""Freshness bookkeeping for the portfolio-dependent coordination caches.

WHY THIS EXISTS (F-260 Phase 1, 2026-08-28)
-------------------------------------------
`app.py`'s `_refresh_portfolio_cache_after_trade` rebuilds the portfolio keys
after a logged trade, but it cannot cheaply rebuild the caches DERIVED from the
portfolio — risk/beta, fragility, correlation, Reduce/Exit calls, composites.
Those are produced inline in the 🏠 Home branch and are network- or
compute-bound.

The damage was not that they go stale. It is that the republisher also writes
`_holdings_sig_at_home_build`, the sole input to `_portfolio_snapshot_stale()`
— so it SILENCED the app's only cross-page staleness warning on 9 pages while
those caches still described the pre-trade book. Before that function existed,
those pages warned. That is a suppression with no banner, which the house rules
forbid outright.

The obvious alternative — setting the un-refreshed caches to `None` — was
designed and REJECTED. It closes none of the known findings, because those
findings ARE the ~20 call sites that collapse the offline sentinel
(`st.session_state.get(k) or {}`): `None` and absent render identically at
every one. What it would change is the benign case, turning a mildly
out-of-date beta into a fabricated `{}`. It only becomes correct after the
consumer-side patches, which is the mass-edit this project has explicitly
ruled out.

So: stamp, don't delete. Nothing is nulled; the existing banner learns to say
which dimensions are behind.

THE MODEL
---------
* `epoch`  — an int bumped every time the book itself changes (a logged trade).
* `stamps` — {cache_key: epoch_at_which_it_was_published}.

A key is `fresh` when stamped at the current epoch, `stale` when stamped at an
older one, and `absent` when never stamped at all. **Those three must never
collapse into two** — "I checked and it is current", "I have an older answer"
and "I never had one" are different claims, and conflating the last two is the
defect class this whole feature exists to keep open.
"""
from __future__ import annotations

# Tiers drive banner SEVERITY only — never suppression, never a gate.
#   "gate"       the cache suppresses or gates a recommendation. Its staleness
#                can let through an action the app would otherwise withhold.
#   "decision"   feeds a displayed number a user reasons from (a grade, a beta).
#   "decorative" awareness-only by documented design; never gates anything.
TIER_GATE = "gate"
TIER_DECISION = "decision"
TIER_DECORATIVE = "decorative"

# The registry. Every portfolio-DEPENDENT coordination cache, with why it is
# here. Adding a key here is cheap; a portfolio-dependent key MISSING from here
# reads as permanently fresh, which is a confident false negative inside the
# mechanism built to prevent them — hence the bidirectional test in
# tests/test_coord_freshness.py and the planned check_antipatterns rule.
# `producer` is load-bearing, not documentation. A key must be stamped ONLY by
# the page that actually recomputes it: 🏠 Home's blanket stamp would otherwise
# mark 🎯 My Edge's and 🧩 Intelligence's caches fresh merely because Home ran —
# a freshness LAUNDER, the same defect the 2026-08-28 review caught on the
# memo-HIT path. Producers were MEASURED by walking every
# `st.session_state[...] =` write in app.py, not inferred from the key name.
PORTFOLIO_DEPENDENT_KEYS: dict[str, dict] = {
    "_reduce_calls": {
        "producer": "home",
        "tier": TIER_GATE,
        "why": "suppresses ADD suggestions for names under a Reduce/Exit call; "
               "stale means an add can be proposed on a name flagged to trim",
    },
    "_brief_news_flags_cache": {
        "producer": "home",
        "tier": TIER_GATE,
        "why": "held names the Brief flagged on negative news; flags Rebalancer "
               "ADDs (caps urgency + Defer/Caution banner), so stale means an "
               "add can be proposed on a name with news",
    },
    "_structural_alert_cache": {
        "producer": "home",
        "tier": TIER_GATE,
        "why": "correlation-cluster formation; persists into portfolio_thesis, "
               "so a wrong value poisons next week's HELD/SHIFTED baseline",
    },
    "_port_risk_cache": {
        "producer": "home",
        "tier": TIER_DECISION,
        "why": "portfolio beta; feeds fragility, the risk advisor and the "
               "persisted decision_context row captured at trade time",
    },
    "_fragility_cache": {
        "producer": "home",
        "tier": TIER_DECISION,
        "why": "book fragility; a fabricated neutral drops a 25-point penalty "
               "into the 🏆 Health A-F grade shown as fact",
    },
    "_highbeta_share": {
        "producer": "home",
        "tier": TIER_DECISION,
        "why": "high-beta concentration; a graded 🏆 Health dimension",
    },
    "_corr_df_cache": {
        "producer": "home",
        "tier": TIER_DECISION,
        "why": "the correlation matrix itself; adding or removing one name "
               "genuinely moves it, and the diversification SCORE is derived",
    },
    "_grow_composites": {
        "producer": "home",
        "tier": TIER_DECORATIVE,
        "why": "per-ticker composites for Grow Today; network-bound, and the "
               "surfaces recompute or re-rank before display",
    },
    "_leverage_cache": {
        "producer": "home",
        "tier": TIER_DECORATIVE,
        "why": "margin/leverage awareness. Documented as read-only and NEVER "
               "gating (F-09d) — so a quiet surface here is a pure loss with "
               "no compensating safety benefit; disclose, never withhold",
    },
    "_acct_gate_cache": {
        "producer": "home",
        "tier": TIER_GATE,
        "why": "the concentration gate's own denominator. Listed even though "
               "the post-trade republisher DOES refresh it (F-260 Phase 0), so "
               "the registry is a complete map of portfolio-dependent caches "
               "rather than only the un-refreshed ones — and so a future "
               "regression that stops refreshing it shows up as stale rather "
               "than as a silent gap in the registry",
    },
    # ── Added 2026-08-28 (second pass). Phase 1's registry covered the seven
    # siblings §11 enumerated; the drift guard then proved it was never a
    # complete census. These 11 have CROSS-PAGE consumers and go stale after a
    # trade exactly like the originals.
    "_actions_cache": {
        "producer": "home", "tier": TIER_DECISION,
        "why": "rebalance actions; read by 📒 Trade Journal and 📡 Signals & Advice",
    },
    "_alert_list_cache": {
        "producer": "home", "tier": TIER_DECISION,
        "why": "the portfolio alert list behind 📡 Signals & Advice",
    },
    "_div_recs_cache": {
        "producer": "home", "tier": TIER_DECISION,
        "why": "diversification ADD suggestions; a stale one can propose a sector the trade just filled",
    },
    "_risk_high_alerts_cache": {
        "producer": "home", "tier": TIER_DECISION,
        "why": "read by the SIDEBAR NAV BADGE only (module scope, app.py ~4607, so every "
               "page), since A6 C9a-1 (2026-12-24) deleted 📋 Watchlist's "
               "active-risk-alert caution. It maps to no surface (unmapped), which is "
               "chrome, not a gap",
    },
    "_risk_advisor_recs_cache": {
        "producer": "home", "tier": TIER_DECISION,
        "why": "risk-advisor recommendations incl. TRIM calls; read by 🔗 Risk Analysis and 🥧 Portfolio Overview",
    },
    "_concentration_recs_cache": {
        "producer": "home", "tier": TIER_DECISION,
        "why": "sector Hard Cap / single-name cards; 📡 Signals' REDUCE band and 🔗 Risk "
               "Analysis' plan when the full recs are None",
    },
    "_dpnl_cache": {
        "producer": "home", "tier": TIER_DECISION,
        "why": "Tier-B day P&L; 🧾 Summary renders it rather than recomputing, so a stale value shows as today's number",
    },
    "_grow_today_sectors_cache": {
        "producer": "home", "tier": TIER_GATE,
        "why": "sector-overlap GATE input on 📋 Watchlist (withheld after a trade by `stale_withhold.watchlist_soft`, A6 C9a-1), which "
               "that page's own banner calls a gate on Ready-to-Enter. I first "
               "tiered this DECORATIVE as 'an adornment' — wrong, and the wrong "
               "direction: under this registry's own definition (can let through "
               "an action the app would otherwise withhold) it qualifies as gate. "
               "Inert only while Watchlist has no banner call at all",
    },
    "_mirror_orphans": {
        "producer": "my_edge", "tier": TIER_DECISION,
        "why": "Investor-Mirror orphans; published by 🎯 My Edge, no page reads it since Option B C2 removed 📈 Analysis's Mirror banner. NOT Home-produced — see the producer note",
    },
    "_mirror_overexp": {
        "producer": "my_edge", "tier": TIER_DECISION,
        "why": "Investor-Mirror over-exposure; published by 🎯 My Edge, no page reads it since Option B C2 (📈 Analysis's banner removed)",
    },
    "_mirror_overhangs": {
        "producer": "my_edge", "tier": TIER_DECISION,
        "why": "Investor-Mirror overhangs; published by 🎯 My Edge, no page reads it since Option B C2 (📈 Analysis's banner removed)",
    },
    "_pi_factor_tilt_cache": {
        "producer": "intelligence", "tier": TIER_DECISION,
        "why": "style-factor exposure; consumed by 🔗 Risk Analysis and by both LLM narrative surfaces (F-260). Produced only by a BUTTON on 🧩 Intelligence",
    },
    "_div_score_cache":     {"producer": "home", "tier": TIER_DECORATIVE, "why": "derived from _corr_df_cache"},
    "_avg_corr_cache":      {"producer": "home", "tier": TIER_DECORATIVE, "why": "derived from _corr_df_cache"},
    "_risk_pairs_cache":    {"producer": "home", "tier": TIER_DECORATIVE, "why": "derived from _corr_df_cache"},
    "_div_label_cache":     {"producer": "home", "tier": TIER_DECORATIVE, "why": "derived from _corr_df_cache"},
    "_corr_coverage_cache": {"producer": "home", "tier": TIER_DECORATIVE, "why": "describes _corr_df_cache's sample"},
    "_corr_unchecked_cache": {
        "producer": "home", "tier": TIER_DECORATIVE,
        "why": "names held tickers missing from _corr_df_cache",
    },
    # Added with the daily new-position budget (chunk 4). GATE tier: it caps the
    # SIZE of every new buy/add; stale (a buy logged since) means a size shown
    # from a budget that no longer has that room. The post-trade republisher
    # re-counts it from a fresh strict trades read and stamps it, like
    # _acct_gate_cache; None = "couldn't check" (never stamped).
    "_new_position_budget_cache": {
        "producer": "home", "tier": TIER_GATE,
        "why": "daily new-position budget (40% of net capital); caps the sum of "
               "a day's new buys, so a stale count can show a size the budget "
               "no longer has room for",
    },
    # Added with BuyWindowSplit Part 2 C3b-4 (2026-12-26): the inputs of 🏠 Home's 📋 Watchlist lane
    # ({key, day, epoch, built_at, record, scan_state, cards}: the scan's Watchlist run record, its
    # heartbeat and the lane's candidate cards, card dicts only), published so the budget republish
    # after a logged trade or a "Not buying today" release re-decides the lane without rebuilding
    # the cards. GATE tier: it decides which Watchlist names are sized into today's budget; a card
    # measured on the pre-trade book would size a name past a room the trade used (the trade path
    # strips an unlocked card's group room when the epoch moved). Consumers read it through
    # get_or_offline, use it only when its day is today, and read None / absent as "the lane isn't
    # read" (no card, a banner). None = Home's lane build failed (never {}). Home is the producer.
    "_wl_lane_inputs_cache": {
        "producer": "home", "tier": TIER_GATE,
        "why": "Home's Watchlist lane inputs (run record, scan heartbeat, candidate cards); the "
               "post-trade and post-release budget republish sizes the lane from it, so a stale "
               "copy can size a Watchlist name against a room the trade already used",
    },
    # Added with ClusterWeightUncapped C2a (2026-12-20): Home's correlated-group read (which
    # holdings move together, each group's weight, the holdings it could not measure) with the
    # ET day and portfolio epoch it describes. GATE tier: it holds buys and adds into a group at
    # or above GROUP_CEILING; a stale read would clear a buy the cap holds (or hold one it
    # clears). Consumers read it through get_or_offline, decide from it only when its day is
    # today and its epoch current, and otherwise hold with the "Home not loaded" reason. None =
    # Home's read failed (never {}). Home is the producer, so the expiry pops it
    # (home_currency.expiry_keys) rather than the key checking its own day.
    "_group_cap_cache": {
        "producer": "home", "tier": TIER_GATE,
        "why": "Home's correlated-group read; holds a buy or add into a group at or above the "
               "group cap, so a stale read can clear a buy the cap holds",
    },
    # Added with ClusterWeightUncapped C4c (2026-12-21): the G-25 / G-26 add-pause maps Home built
    # for Grow Today (the SAME objects: MISS computed, HIT restored), with the ET day and portfolio
    # epoch they describe. GATE tier: 🔗 Risk Analysis and 📡 Signals state from it whether adds on
    # a pair's two names are paused today; a stale read would say an add is clear that Grow Today
    # holds (or the reverse). Consumers read it through get_or_offline and decide only when its day
    # is today and its epoch current. None = Home's read failed or a trade cleared it (never {}).
    "_corr_add_blocks_cache": {
        "producer": "home", "tier": TIER_GATE,
        "why": "the G-25 / G-26 add-pause maps Grow Today checked (and the holdings left out of "
               "the correlation read); 🔗 Risk Analysis and 📡 Signals pair lines and "
               "🏆 Health's Diversification line state today's pause from it",
    },
    # Added with the dock's other-page Notices line (C1b): what 🏠 Home's last
    # finished build said about Act Today and the Needs-a-look line, read by the
    # bottom dock on every other page. DECISION tier: it tells the owner whether
    # there is something to act on. None / absent = Home has not finished a
    # build this session (never an all-clear); a trade logged since makes it
    # STALE, and the dock line then states no decision on what changed (A6 C3).
    "_home_dock_digest": {
        "producer": "home", "tier": TIER_DECISION,
        "why": "the dock's one-line Act Today count and notices summary from "
               "Home's last build; stale after a logged trade, so the line "
               "states only the Act Today calls that still stand, or no decision",
    },
    # Added with daily-budget chunk 5 (B1): the Watchlist's ENTER_NOW ASKS
    # (ticker, composite, price, F-255 sizing -- not their budgeted sizes),
    # published for 📈 Analysis, which re-runs the Watchlist's plan over them so
    # the same ticker never gets two counts and the two pages never spend the
    # same leftover twice. Carries its own day + epoch too (checked by
    # budget_view.plan_downstream); this entry is the visible-banner half.
    # None = the page never built its asks (published even when the budget is
    # unknown).
    "_wl_budget_plan_cache": {
        "producer": "watchlist", "tier": TIER_GATE,
        "why": "the Watchlist's Ready-to-Enter asks; Analysis re-sizes them "
               "against the current budget and sizes from what they leave, so "
               "a stale copy re-sizes asks the Watchlist no longer shows",
    },
    # Added with the shared new-entry check (chunk 4): {day, held: {TICKER:
    # hold reason}, fit: [TICKER]} of today's ENTRY_HELD and portfolio-fit-held
    # Watchlist cards (`fit` lists the fit-held names, A6 C9b), read ONLY by the
    # Trade Journal's BUY-confirm note (never blocks or sizes) -- so DECORATIVE.
    # The note withholds a fit hold on a stale stamp (a market hold stands).
    # None = the page couldn't build its recommendations (never {}); the reader
    # then says nothing.
    "_wl_held_cache": {
        "producer": "watchlist", "tier": TIER_DECORATIVE,
        "why": "today's names the Watchlist is holding back from a new entry "
               "(market holds and portfolio-fit holds, with a `fit` list); the "
               "Trade Journal BUY confirm states them, but withholds a fit hold "
               "once the book changed after the Watchlist's last check (never a gate)",
    },
    # Added with R3 RegistryGaps (2026-12-05): five caches that were written and
    # read across pages but missing from this registry, so they read as
    # permanently fresh. Producers MEASURED by walking the writes in app.py.
    # _home_synth_cache was parked in a "self-invalidating" test bucket whose
    # reason was false (the old signature did not see cost, and the memo only
    # invalidates when Home itself runs, never for another page's read).
    "_home_synth_cache": {
        "producer": "home", "tier": TIER_GATE,
        "why": "Home's memoized Daily Brief (+ the bundle it was built from), read "
               "directly by 🧾 Summary, 📡 Signals, 🔗 Risk Analysis, 🥧 Portfolio "
               "Overview, 📈 Analysis, 📋 Watchlist and 📒 Trade Journal. The add "
               "verdicts on Analysis / Portfolio Overview already gate on the memo's "
               "epoch (they read 'unknown' when it is behind); the reads that go quiet "
               "on a pre-trade memo are 📋 Watchlist's sector-caution skip (book-checked by "
               "stale_withhold.watchlist_soft since A6 C9a-1; date-checked only on an "
               "offline Act Today read) and overflow caption (date-checked only), and 📡 Signals' 'Brief says sell' headline, which "
               "can name a pre-trade sell",
    },
    # The sidebar alert badges (module scope, every page). Written beside
    # _alert_list_cache on both Home paths (memo HIT and MISS). Chrome with no page
    # banner to map to, like the nav half of _risk_high_alerts_cache.
    "_n_danger_cache": {
        "producer": "home", "tier": TIER_DECISION,
        "why": "danger-alert count behind the sidebar Signals badge on every page; "
               "None = Home has not built an alert list this session (the badge "
               "shows '?', never 0)",
    },
    "_n_warning_cache": {
        "producer": "home", "tier": TIER_DECISION,
        "why": "warning-alert count behind the sidebar Signals badge on every page; "
               "published with _n_danger_cache from the same alert list",
    },
    # NOT Home-produced (the plan's table said Home): it is written inside
    # app.py's `_render_holdings_earnings`, whose only caller is 🔔 Catalyst Watch.
    # Home's blanket stamp must not cover it, and a visit to Home does not refresh it.
    "_earnings_posture_alerts_cache": {
        "producer": "catalyst_watch", "tier": TIER_DECISION,
        "why": "count of held names with an EXIT/REDUCE pre-earnings posture, behind "
               "the sidebar Catalyst Watch badge on every page. Produced only by "
               "opening 🔔 Catalyst Watch; None = the playbook check failed (the "
               "badge shows '?', never 0)",
    },
    "_judgment_opinions_today": {
        "producer": "home", "tier": TIER_DECISION,
        "why": "the opinions Home's witnesses produced this build (reset at the "
               "start of each Home run); 🧑‍⚖️ The Judge synthesizes and audits "
               "them, so after a logged trade it would grade the pre-trade book",
    },
    # R7 C11 JudgeOpinionsPartialFresh: the witnesses whose build or save failed this Home
    # build (reset to [] with the opinions list each run). Same producer, tier and
    # surface as `_judgment_opinions_today`: it says which witnesses that list lacks.
    "_judgment_capture_failed": {
        "producer": "home", "tier": TIER_DECISION,
        "why": "the witnesses whose opinion build or save failed this Home build, so 🧑‍⚖️ The "
               "Judge can say its verdict leaves them out rather than read a partial "
               "set as complete (reset at the start of each Home run)",
    },
}

FRESH, STALE, ABSENT = "fresh", "stale", "absent"

# The remedy must name the page that can actually clear the staleness. Before
# 2026-08-28 the banner hard-coded "Revisit 🏠 Home", which became FALSE the
# moment non-Home producers entered the registry: on 🧩 Intelligence it pointed
# away from the only control that refreshes factor exposure, and the banner
# could never be cleared by following its own instruction. A banner asserting a
# remedy that does not work is the same defect class as the ENTER NOW copy that
# told the user to "use the position sizing below" when that panel had been
# withheld.
PRODUCER_LABELS = {
    "home":         "🏠 Home",
    "my_edge":      "🎯 My Edge",
    "intelligence": "🧩 Intelligence (reload factor exposure)",
    "watchlist":    "📋 Watchlist",
    "catalyst_watch": "🔔 Catalyst Watch",
}


def stale_producers(not_fresh: dict | None) -> set:
    """Producers whose caches are STALE — i.e. which pages can clear this.

    Exposed separately so a renderer can decide whether to offer a
    "Refresh from Home" button at all: offering it when no Home-produced key is
    stale sends the user somewhere that changes nothing.
    """
    return {
        PORTFOLIO_DEPENDENT_KEYS[k]["producer"]
        for k, v in (not_fresh or {}).items()
        if v == STALE and k in PORTFOLIO_DEPENDENT_KEYS
    }


def classify(stamps: dict | None, epoch: int, key: str) -> str:
    """FRESH / STALE / ABSENT for one cache key.

    ABSENT must never collapse into STALE. "I never computed this" and "I have
    an older answer" license different copy: the first cannot be described as
    out of date, and telling a user their figures are stale when none were ever
    produced is its own fabrication.
    """
    if not stamps or key not in stamps:
        return ABSENT
    try:
        stamped = int(stamps[key])
    except (TypeError, ValueError):
        return ABSENT
    return FRESH if stamped >= int(epoch) else STALE


def not_fresh_keys(stamps: dict | None, epoch: int, keys=None) -> dict[str, str]:
    """{key: STALE|ABSENT} for every registered key that is not fresh.

    `keys` narrows to the caches a given page actually reads, so a page is
    never warned about a dimension it does not show.
    """
    # `is None`, NOT `keys or ...`: an EMPTY tuple legitimately means "this
    # surface reads none of these caches, stay silent", and `or` would flip
    # that into "report all 14" — the exact falsy-collapse class this feature
    # exists to close, reintroduced inside its own helper.
    candidates = PORTFOLIO_DEPENDENT_KEYS if keys is None else keys
    considered = [k for k in candidates if k in PORTFOLIO_DEPENDENT_KEYS]
    out = {}
    for k in considered:
        state = classify(stamps, epoch, k)
        if state != FRESH:
            out[k] = state
    return out


def apply_stamps(stamps: dict | None, values: dict, keys, epoch: int) -> dict:
    """The new stamp map after a producer publishes `values` at `epoch`.

    `keys` is the producer's OWN scope (None = every registered key); `values`
    maps key -> the value currently in session_state.

    The rule that matters: **a published `None` is never stamped, and clears any
    stamp it already had.** `None` is the offline sentinel for every key in this
    registry (NF-54 — a producer that FAILS publishes `None`, never an empty
    container), so a sentinel is *present* while meaning "no answer exists".
    Stamping on presence therefore recorded a failure as a freshness fact, and
    after the next epoch bump `classify` read it as STALE — collapsing ABSENT
    into STALE, which this module's own docstring forbids outright. The banner
    then told the user a figure "still describes the book from before your last
    trade" about a figure that was never produced.

    Clearing an existing stamp is the second half and is not tidiness: `stamps`
    persists across runs, so a key that published a real value earlier and whose
    producer failed later would keep the old stamp and reach the same wrong
    STALE by a different route.

    Lives here rather than in `app.py` so it is testable at its boundaries —
    the caller is render-only wiring. Found by Opus review 2026-08-28, on the
    first change that routed a GATE-tier key to a banner; the class had been
    latent on six decision-tier surfaces, where it only ever produced a quiet
    caption instead of a warning carrying a suppression clause.
    """
    out = dict(stamps) if isinstance(stamps, dict) else {}
    candidates = PORTFOLIO_DEPENDENT_KEYS if keys is None else keys
    for k in candidates:
        if k not in PORTFOLIO_DEPENDENT_KEYS:
            continue
        if values.get(k) is not None:
            out[k] = epoch
        else:
            out.pop(k, None)
    return out


def tier_of(key: str) -> str | None:
    entry = PORTFOLIO_DEPENDENT_KEYS.get(key)
    return entry["tier"] if entry else None


def decide_stale_banner(not_fresh: dict | None) -> tuple | None:
    """(severity, message) or None. Pure — the renderer does no deciding.

    A6 C11: this is the CAPTION TIER only. The page-top banner
    (`stale_withhold.banner`) states the page's own decision about the book (changed /
    unread / refresh failed / rebuild failed) and calls this for its second line, which
    names only the figures that still describe the book from before the last trade and
    the page that re-checks them. It makes no claim about the holdings and carries no
    "suppress" clause: a withheld decision is stated by the page-top banner, not here.

    Severity is tiered rather than uniform, per an explicit user decision
    (2026-08-28): every logged trade makes these caches technically stale, but
    a 3-share add to an 18-name book does not move beta or correlation, and a
    banner that always shouts is the churn the calm-advisor rule exists to
    prevent. So only a GATE-bearing cache escalates to a warning; everything
    else is a caption. No policy constant is involved, deliberately — the
    alternative design needed a materiality threshold, which would have been a
    new investment-policy value.

    Only STALE keys are reported. ABSENT is deliberately silent here: a cache
    that was never produced this session is the normal state of a page visited
    before 🏠 Home, and the existing `_render_portfolio_not_loaded` /
    "visit Home" affordances already cover it. Warning about it would fire on
    every cold session and train the user to ignore the banner.
    """
    stale = {k: v for k, v in (not_fresh or {}).items() if v == STALE}
    if not stale:
        return None

    gate_bearing = sorted(k for k in stale if tier_of(k) == TIER_GATE)
    severity = "warn" if gate_bearing else "caption"

    dims, plural = _dimension_names(stale)
    msg = (
        f"{dims} below still {'describe' if plural else 'describes'} the book "
        "from before your last trade."
    )
    producers = stale_producers(stale)
    labels = [PRODUCER_LABELS[p] for p in sorted(producers) if p in PRODUCER_LABELS]
    if len(labels) == 1:
        msg += f" Open {labels[0]} to re-check."
    elif labels:
        msg += f" Open {' and '.join(labels)} to re-check."
    return severity, msg


_DIMENSION_LABELS = {
    "_reduce_calls": "Reduce/Exit calls",
    "_brief_news_flags_cache": "news flags",
    "_structural_alert_cache": "correlation-cluster alerts",
    "_port_risk_cache": "portfolio risk and beta",
    "_fragility_cache": "book fragility",
    "_highbeta_share": "high-beta share",
    "_corr_df_cache": "correlation",
    "_grow_composites": "composite scores",
    "_leverage_cache": "leverage",
    "_div_score_cache": "diversification",
    "_avg_corr_cache": "diversification",
    "_risk_pairs_cache": "diversification",
    "_div_label_cache": "diversification",
    "_corr_coverage_cache": "diversification",
    "_corr_unchecked_cache": "diversification",
    "_acct_gate_cache": "concentration limits",
    "_actions_cache": "rebalance actions",
    "_alert_list_cache": "portfolio alerts",
    "_div_recs_cache": "diversification",
    "_risk_high_alerts_cache": "portfolio alerts",
    "_risk_advisor_recs_cache": "risk recommendations",
    "_concentration_recs_cache": "concentration checks",
    "_dpnl_cache": "today's P&L",
    "_grow_today_sectors_cache": "leading sectors",
    "_mirror_orphans": "Investor Mirror",
    "_mirror_overexp": "Investor Mirror",
    "_mirror_overhangs": "Investor Mirror",
    "_pi_factor_tilt_cache": "factor exposure",
    "_new_position_budget_cache": "today's new-position budget",
    "_wl_lane_inputs_cache": "Home's Watchlist lane",
    "_group_cap_cache": "correlated-group cap",
    "_corr_add_blocks_cache": "correlation add pauses",
    "_wl_budget_plan_cache": "Watchlist share counts",
    "_wl_held_cache": "Watchlist held-today list",
    "_home_dock_digest": "Home's Act Today line",
    "_home_synth_cache": "Home's Brief",
    "_n_danger_cache": "portfolio alerts",
    "_n_warning_cache": "portfolio alerts",
    "_earnings_posture_alerts_cache": "earnings alerts",
    "_judgment_opinions_today": "Judge opinions",
    "_judgment_capture_failed": "Judge opinions",
}


def _dimension_names(stale: dict) -> tuple:
    """(names, is_plural) — human dimension names, deduped and stably ordered.

    Names WHAT is behind rather than printing session-state keys — a banner
    reading `_corr_df_cache` tells a user nothing they can act on.
    """
    seen, names = set(), []
    for k in sorted(stale):
        label = _DIMENSION_LABELS.get(k)
        if label and label not in seen:
            seen.add(label)
            names.append(label)
    if not names:
        return "Some figures", True
    if len(names) == 1:
        return _cap_first(names[0]), False
    # Capitalise only the first character: str.capitalize() lowercased the rest, so
    # "Home's Brief" / "Investor Mirror" read "home's brief" mid-list (R3 C2 review).
    return _cap_first(", ".join(names[:-1])) + f" and {names[-1]}", True


def _cap_first(s: str) -> str:
    return s[:1].upper() + s[1:]


# ── Per-surface narrowing (F-260 Phase 1, review finding ①) ──────────────────
# Which registry caches each banner-bearing surface ACTUALLY reads, keyed by the
# `key_suffix` its _render_portfolio_stale_banner call already passes — so
# narrowing needs no change at the 14 call sites.
#
# MEASURED, not guessed: derived by walking each `elif page ==` block in app.py
# and recording which registry keys appear in it. Three surfaces read NONE, and
# without this map they would have rendered a 14-dimension warning about
# figures they do not display — including the clause "an action may be shown
# here that the app would otherwise hold back", which is simply false on a page
# that shows no suggestions. A banner that fabricates its own scope is the
# defect class this feature exists to close, so it must not be introduced by
# the fix.
#
# An unknown suffix falls back to the FULL registry (see keys_for_surface):
# over-reporting is the safe direction, and a new surface that forgets to
# register here gets a broader banner rather than a silent one.
SURFACE_KEYS: dict[str, tuple] = {
    # 🧾 Summary reads three of these through the `_home_synth_cache` BUNDLE
    # (app.py ~11129) rather than by key name, so the block-grep regeneration
    # could not see them. Recorded because under-reporting is the unsafe
    # direction: a surface that reads a stale cache and is never told.
    # _leverage_cache added 2026-08-28: the redesigned Safety strip reads it
    # directly to render the Book Safety zone.
    # _corr_unchecked_cache added 2026-10-09 (F-290 disclosure follow-on):
    # Summary's 🧬 Diversification card qualifies its label via
    # util.diversification_label_text, same as 🔗 Risk Analysis's caption.
    # _broker_drift_cache and _day_shock_cache are intentionally NOT listed:
    #   _broker_drift_cache is external broker ground truth — it is refreshed
    #     by the broker sync lane and is not portfolio-epoch-derived, so a
    #     post-trade epoch bump must not claim it is stale.
    #   _day_shock_cache is intraday price-move awareness, not a portfolio-
    #     derived computation — its freshness is time-based, not book-based.
    "sm":    ("_alert_list_cache", "_div_label_cache", "_div_score_cache",
              "_dpnl_cache", "_fragility_cache", "_leverage_cache", "_reduce_calls",
              "_structural_alert_cache", "_corr_unchecked_cache", "_home_synth_cache",
              # LeverageLimits U2: Book Safety states the leverage limit's decision from it
              "_new_position_budget_cache"),
    # U6b: "aa" (📡 Signals: its "Today's Brief says sell" headline and breach demotion
    # come from Home's Brief) and "ra" (🔗 Risk Analysis: the beta card reads raw
    # `_reduce_calls`, app.py ~19302) name "Reduce/Exit calls" when stale. "cw" (🔔
    # Catalyst Watch) does NOT (batch 1b C3d): its EXIT / REDUCE cards are built live from the
    # current book, and its Radar / Entry Candidates rows are not-held names (both tabs filter
    # held names), where `_reduce_calls` reaches no call: `analysis_plan_note` is silent for a
    # not-held name and `research_view` reads `reduce_call` only under `if held:`
    # (buy_decision.py), so a "from before your last trade" warning naming Reduce/Exit calls
    # there would be false (Opus review 2026-11-25). (A6 C11: the warning is now
    # `decide_stale_banner`'s caption tier only; the page-top `stale_withhold.banner` states
    # the page's decision.)
    "aa":    ("_actions_cache", "_alert_list_cache", "_concentration_recs_cache",
              "_div_recs_cache", "_grow_composites",
              "_reduce_calls", "_risk_advisor_recs_cache", "_home_synth_cache",
              # ClusterWeightUncapped C2b: the Diversification ADD list's redeploy headline runs the
              # buy check, whose group leg reads Home's group read directly
              "_group_cap_cache",
              # C4c: the Diversification pair card states today's add pause from Home's maps
              "_corr_add_blocks_cache"),
    "ra":    ("_avg_corr_cache", "_corr_coverage_cache", "_corr_df_cache", "_div_label_cache",
              "_div_score_cache", "_fragility_cache", "_leverage_cache", "_pi_factor_tilt_cache",
              "_port_risk_cache", "_reduce_calls", "_risk_advisor_recs_cache",
              "_risk_pairs_cache", "_corr_unchecked_cache", "_concentration_recs_cache",
              "_home_synth_cache",
              # batch 1d: the 🔗 Risk Analysis leverage banner states the leverage limit's decision from it
              "_new_position_budget_cache",
              # C4c: each correlated-pair line states today's add pause from Home's maps
              "_corr_add_blocks_cache"),
    "pi":    ("_corr_df_cache", "_pi_factor_tilt_cache"),
    "pa":    ("_acct_gate_cache", "_brief_news_flags_cache", "_div_recs_cache",
              "_reduce_calls", "_risk_advisor_recs_cache", "_home_synth_cache"),
    "ph":    ("_avg_corr_cache", "_div_score_cache", "_fragility_cache", "_highbeta_share",
              "_port_risk_cache", "_corr_coverage_cache", "_corr_unchecked_cache"),
    "macro": (),
    # A6 C11 N2: `_wl_budget_plan_cache` is NOT listed: plan_downstream checks the plan's own
    # day / epoch and rejects a stale plan (budget_view WL_MISSING_NOTE), so a "Watchlist
    # share counts below still describe the book" caption on 📈 was false.
    "an":    ("_port_risk_cache",
              "_reduce_calls", "_new_position_budget_cache",
              "_home_synth_cache",
              # ClusterWeightUncapped C2b: the group read Analysis holds a not-held buy from
              "_group_cap_cache"),
    # `_judgment_opinions_today` added with R3 RegistryGaps: The Judge reads the
    # list Home's witnesses built (app.py ~15942) and synthesizes / audits it.
    "judge": ("_reduce_calls", "_judgment_opinions_today", "_judgment_capture_failed"),
    "tj":    ("_acct_gate_cache", "_actions_cache", "_grow_composites", "_highbeta_share",
              "_port_risk_cache", "_wl_held_cache", "_home_synth_cache"),
    "tr":    (),
    # NOT ("_leverage_cache",): app.py ~30041 states outright that 💰 Account
    # computes its panel live, "NOT from _leverage_cache". Claiming it here
    # would caption a figure recomputed this run as stale. Pre-existing Phase 1
    # error, found in review 2026-08-28.
    "acct":  (),
    # Batch 1b C3d: 🔔 Catalyst Watch's Radar / Entry Candidates rows state the buy call 🏠 Research
    # states, relayed from 🏠 Home's caches through the one `_relay_buy_views` read: the bundles
    # (`_grow_composites`), the risk cache the add gate reads, the budget, the book memo and the
    # group read: the "sc" six minus `_reduce_calls`, which reaches only a held name's add (see the
    # note above: both tabs are not-held names).
    "cw":    ("_grow_composites", "_port_risk_cache", "_new_position_budget_cache",
              "_home_synth_cache", "_group_cap_cache"),
    # Batch 1b C3c: 🔍 Market Scanner's "Today's call" on every row is the buy call 🏠 Research
    # states, relayed from 🏠 Home's caches: the bundles (`_grow_composites`), the Act Today
    # sells (`_reduce_calls`), the budget, the book memo and the group read, plus the risk
    # cache the add gate reads. `_wl_budget_plan_cache` stays out, as for "an" (A6 C11 N2).
    "sc":    ("_grow_composites", "_port_risk_cache", "_reduce_calls",
              "_new_position_budget_cache", "_home_synth_cache", "_group_cap_cache"),
    "ec":    (),
    "me":    ("_mirror_orphans", "_mirror_overexp", "_mirror_overhangs", "_port_risk_cache",
              "_reduce_calls"),
    # C4c-0: `_grow_today_sectors_cache` left this set (the sector-overlap caution it fed is gone from
    # the page; its producer and registry entry stay until C4f)
    "wl":    ("_port_risk_cache",
              "_new_position_budget_cache", "_home_synth_cache",
              # ClusterWeightUncapped C2b: the group read the Watchlist downgrades an Enter Now from
              "_group_cap_cache"),
    # The bottom dock's Notices line on every page but Home (C1b). The dock carries
    # its own staleness wording (home_dock_digest.digest_line), not the stale banner,
    # so this suffix is for the registry's own map; no _render_portfolio_stale_banner
    # call uses it.
    "dock":  ("_home_dock_digest",),
}


def keys_for_producer(producer: str) -> tuple:
    """Keys a given page is responsible for stamping.

    The stamp must be scoped to the producer, never blanket: 🏠 Home running
    does not make 🎯 My Edge's or 🧩 Intelligence's caches current, and stamping
    them anyway would launder stale data into a positive freshness claim — the
    exact failure the 2026-08-28 review caught on the memo-HIT path.
    """
    return tuple(sorted(
        k for k, v in PORTFOLIO_DEPENDENT_KEYS.items() if v.get("producer") == producer
    ))


def keys_for_surface(suffix: str):
    """Registry keys a surface reads, or None meaning "all of them".

    None (not an empty tuple) is the unknown-surface fallback, because an empty
    tuple legitimately means "this page reads none of them, stay silent" — the
    correct answer for 🪞 Trade Review, 📅 Economic Calendar and 🌐 Macro.
    Collapsing those two would either silence every unregistered surface or
    make three pages claim staleness in dimensions they never show.
    """
    return SURFACE_KEYS.get(suffix)

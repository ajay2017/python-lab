# ClusterWeightUncapped C5 + SectorCapPreTradeOnly: post-trade group and sector rooms (spec)

**Status:** 2026-12-25: **C5c-3 BUILT** (`73effd57`; TabGroupRoomAfterEmail): the review replaced this spec's `created_at` vs `computed_at` rule with an `alloc_tickers` stamp (Home reads allocations through a 5-minute cache) and added 🏆 Health as a second reader. C5c complete; C6 (Trade Journal preview) unbuilt. Earlier 2026-12-25: **C5c-1 + C5c-2 BUILT** (lane A; C5c-1 `2fc27387` core, C5c-2 `b27af150` wiring; F-381 C5c addendum). The planner pass at HEAD c66ba1e6 found seven spec gaps (no stamp on a CLEAR decision, unstamped app Watchlist cards, asks that dropped the stamps, `_plan` hard-coding `is_etf` False, pseudo-allocations named as emailed holders, line drift, no frame rule); an adversarial Opus pass changed the clearing text and extended U1 to the Watchlist; owner U1 = A (no 📈 Analysis / 📋 Watchlist size on a non-current Home frame), U2 = fix the 🥧 Drill-Down Add prefill inside C5c-2. Build spec: c:/tmp/c5c_handoff/c5c_planner_spec.md (session-local). Open: C5c-3 (TabGroupRoomAfterEmail, before tripwire (i)), C6. Earlier 2026-12-25: **C5d BUILT** (lane B; F-381 addendum; Opus review SHIP 0 blocking, then a confirming round on the post-SHIP User Guide heading and comment): `sector_elevated_warning` and the Compare elevated flag deleted, W-01 retired, Home's group line and the 🕸 tab state the group's room; owner OQ-A "no line", OQ-B (RiskAdvisorElevatedVsRoom) designed 2026-12-25 in `docs/plans/risk-advisor-elevated-vs-room.md` (owner: trim at a new `SECTOR_TRIM_TRIGGER` 38%, target 25%, before tripwire (i)). Open: C5c (lane A), C6. Earlier: 2026-12-24: **C5b BUILT** (lane B; F-381; Opus FIX-FIRST round 1: 16 stale test pins and a false-red `room_unknown` on a no-scanner-results run, then a confirming round) after **C5a** `b2f6d41b`. Docs (C5e scope minus C5d's User Guide) landed with C5b: F-381, G-16 / G-39g notes, architecture paragraph + constants rows, coordination-caches room fields, register (SectorCapPreTradeOnly closed; CandidatePairUnmeasured M · buy and RiskAdvisorElevatedVsRoom M · money logged), shipped-log, live-checks, user-manual, tripwire (i) note. Next: C5d (group line + OQ2 captions + User Guide), C5c (lane A, before tripwire (i)). Earlier: DESIGNED + DECIDED (lane B). The Opus planner gave PROCEED WITH CHANGES. A separate adversarial Opus pass gave SHIP-TO-OWNER WITH CHANGES (its section is at the end and overrides the planner text where they differ). The owner answered OQ1–OQ3 as recommended, 2026-12-24:
- **OQ1:** stamp `sector` and `group_set` on the allocation row when it is written. The owner runs one SQL before C5b; only rows from before the deploy are charged worst case.
- **OQ2:** the buy decides the 25–35% band. Sizes keep the sector at or under 35%. C5d replaces both `sector_elevated_warning` captions (picks daily_briefing.py ~2335, adds ~3306) with the room's line. A new row makes Risk Advisor's elevated card say no trim below 35%.
- **OQ3:** measure links among the same run's Grow Today candidates in C5a and merge linked buys in the room. A Grow pick linked to a Watchlist entry stays a named M residual.
- **Note from lane A (A6 C9a-1, owner Q6: no multiplier):** C9a-1 deletes the Watchlist "consider a half-size entry" line for the 25–35% sector band. Until C5c ships, nothing keeps a Watchlist ENTER_NOW's post-buy sector weight at or under 35%. There's no money effect while the trend hold binds, so **C5c must land before tripwire (i)** (add it to tripwire (i) in the C5e docs commit).

C5a review (Opus, FIX-FIRST round 1, 2026-12-24):
- **OQ3 links count only direct neighbours that are bought.** An unbought linked name carries no dollars and bridges nothing. Example: with A unbought or released, B linked only to A is sized as its own group.
- **A room hold says "under one share" unless today's buys used the room.**

**C5b notes:**
- The Grow item's `sector` must equal the frame's `Sector` value (pin it, or a new pick's sector room fails open).
- Build `rooms["meta"]` after `apply_links`, from the same `port_df` as the frame.
- Add the cron `_rec_budget_state` tuple with the same precedence.
- DDL:
  - `sector` text, plus a boolean `sector_exempt` (or an owner_sectors guard against a sector named "(exempt)");
  - `group_set` jsonb or text[], so [] and NULL both survive the Supabase client;
  - `sizing_version` int.
- `room_unknown` reddens the lane.
- Only CLEAR, priced candidates are passed in.
- C5a confirming round (SHIP, 0 blocking). Two non-blocking wording items, carried to C5b:
  - (1) `used_today` should mean "without today's charges the room would buy at least one share", computed in `allocate` where the price is known, not `committed + unknown > tol`.
  - (2) When a bucket is at the cap only because it merged through a name bought today, the at-cap note should say "would be at or above".

**OQ1 DDL APPLIED 2026-12-24 ~20:30 ET (owner):** docs/sql/new-position-budget-allocations-room-stamps.sql. The verify query showed 48 rows with all four new columns NULL. C5a shipped as b2f6d41b; C5b is building.

Build order: BWS C2 commits → C-H (lane A) → C5a (pure core + OQ3 helper; no cron_runner.py) → owner DDL → C5b (stamp write/read, `_rec_budget_state`, lane red on `room_unknown`, versions 11) → C5c (lane A, after A6 C9–C12, before the trend-hold lift) → C5d (OQ2) → C5e docs → BWS C3a → C3b (version 12).

---
## Planner spec (verbatim)

MODEL: Opus 5.5 (claude-opus-5-5)
DESIGN VERDICT: PROCEED WITH CHANGES. The owner's policy is sound and needs no new constant. The plan's C5 mechanics don't fit HEAD as written, in three places:
- `allocate` knows nothing about holdings.
- No surface carries a cleared candidate's group to the budget.
- The `committed` input is one number, not a per-name map.

The design below fixes all three without forking LeverageLimits B's room framework.

USER DECISIONS NEEDED (each has a recommendation; nothing already decided is reopened):
- **OQ1. Emailed sizes whose sector or group can't be read (orphan allocations).** These are emailed, unlogged sizes for names this run doesn't size.
  - Recommended: read the sector from the curated / owner map; if that fails, charge the size to every sector room. Charge it to every group room. This only cuts a buy when the worst case would break the cap, which is the Q5 rule.
  - Alternative: leave orphans out of the sector and group rooms (fails open). The day budget and leverage room would still count them.
- **OQ2. The elevated-sector caption on sized Grow Today cards** ("⚠️ {sector} already at X% (warn level 25%) — this buy adds to a sector Risk Advisor already has flagged for trim", daily_briefing.py:2335-2339, rendered at app.py:15112 / :15418). It is a second voice beside a Buy, and I can't find it in the register.
  - Recommended: in C5d, replace it with the sector room's own decision line.
  - Alternative: log it as a separate golden-rule row.

PLAN (summary; full spec below):
1. C5a: the pure core. New `cap_room.py`, `allocate(rooms=…)`, codes and wording. [decision-bearing]
2. C5b: Home and cron wiring, with versions 10 → 11. [decision-bearing]
3. C5c: Analysis / Research / Watchlist-page sizes (`_plan`). [decision-bearing]
4. C5d: Home group line text, plus OQ2. [decision-bearing, wording]
5. C5e: docs. [lead]

RISKS / COORDINATION: see §7. The main ones:
- File clashes with lane B's in-flight BWS C2 and lane A's app.py claim.
- A one-way weight drift between the memoised Brief and the budget pass. It is safe in direction.
- Unbought emailed sizes hold room all day (87% of emailed dollars go unbought). This is the existing R3 behaviour.

TESTS: §5 per commit, including plan test 16 as a seeded property test.

---

# ClusterWeightUncapped C5 + SectorCapPreTradeOnly: post-trade group and sector rooms in `daily_budget.allocate` (planner spec)

**Status:** 2026-12-24. DESIGNED (Opus planner `claude-opus-5-5`, read-only at HEAD `d2f98314`). Verdict PROCEED WITH CHANGES. Owner OQ1–OQ2 owed. Build after BWS C2 and C-H, and before BWS C3a (BWS adversarial order).

Golden rule: the app decides. Every cut and every no-size states what the app did and why.

## 1. Refresh at HEAD

**What exists now**
- `daily_budget.allocate(basis_result, logged, allocations, candidates, *, committed=0.0)` is at daily_budget.py:426.
  - It runs two rooms: `rooms = {"leverage": lev_left, "day": left}` (:568). Size = min of the two.
  - Binding room: `_ROOM_TIE_ORDER = ("leverage", "day")` (:99). The comment there already reserves "group" after leverage.
  - The day budget is a flow: logged buys are charged through `used_logged`.
  - The leverage room is a stock: a logged buy is already in the gross. `used_alloc` (unlogged, unreleased emailed sizes) and the scalar `committed` reduce only the leverage room (:530-532).
  - Remainder floor: :582-591. Locked emailed allocations become `BUDGET_RESERVED` and are never re-sized (:555-566). Released allocations consume nothing (:521, :543-549).
  - Today's `exhausted_by` values: `remainder_floor`, `released`, `leverage_room`, `leverage_floor`. `cut_by`: `leverage` (:88-97).
- `BUDGET_SIZING_VERSION = 10` (daily_budget.py:81) and `SIZING_FORMULA_VERSION = 10` (daily_briefing.py:212). A test keeps them equal.
- The leverage room enters through `effective_capital.reconciled_basis` (effective_capital.py:178), whose last line is `leverage_limits.apply` (leverage_limits.py ~294). It is measured on a net-capital basis against `leverage_gross`, which may be broker-bound.
- `budget_view.postpass` (budget_view.py:164; `allocate` at :186) budgets Home's Grow Today picks and adds and publishes `_new_position_budget_cache` (:212-252).
  - `budget_view._plan` (allocate at :1061) sizes Watchlist, Analysis and Research asks after Grow Today's pseudo-allocations.
  - `collect_candidates` (:113-137) builds candidates with only {ticker, composite, momentum, is_etf, price, sizing}.
- Cron: `run_daily_budget` / `_run_daily_budget` are at headless_alert_engine.py:2629 / :2655 at HEAD, with allocate pass 1 at :2709 and pass 2 at :2730. Lane B's uncommitted diff moves these to about :2773 / :2794.
  - Pass 2 carries pass 1's sizes as `alloc2` entries, or as `committed2` for a name already logged today.
  - Callers: cron_runner.py:3421 (scan: the emailed #1 pick plus Watchlist entries; the other picks in pass 2) and :4110 (intraday entries, which are `{**go_pick, …}`, intraday_entry.py:191).
- `hold_reasons.BUDGET_CODES` (hold_reasons.py:151) holds 6 codes. `budget_view.rec_budget_state` (:73) and `cron_runner._rec_budget_state` (:196) are mirror tables.
  - `hold_reasons.py` and `notify.py` are NOT in `_GATE_FILES`. They are still reviewed, because daily_budget and budget_view are staged with them.

**Plan assumptions that are broken at HEAD**
1. cluster-weight-b-c.md:25 puts `allocate` at :279 with version 7. It is at :426 with version 10 (:81).
2. Plan line 127 says "bump both sizing versions 8 → 9". It is 10 → 11 now. **Recommendation: C5 takes 11 and BWS C3b takes 12, not shared.** The BWS adversarial order puts C5 before C3a and C3b. daily_briefing.py:211 says "do NOT reuse a number". Sharing would hide which regime produced a `rec_shares` row (DoD #8). Whichever ships first takes the next number.
3. Plan line 122 says "unlogged committed allocations count against their group (the same `committed` path as B)". `committed` is one scalar for the leverage room (:426-432, :532) and carries no ticker. Allocation rows carry a ticker but no sector or group: the row is written at headless HEAD ~2758-2768 (budget_date, ticker, dollars, shares, price, composite_score, source, basis_dollars, budget_pct; plus `released_at`). So an allocation's bucket has to be supplied from outside.
4. The plan assumes "group$" is available inside `allocate`. It is not. Candidates carry no sector, no group and no holdings figures (budget_view.py:131-136; headless `_budget_candidate` ~2614-2626).
5. A cleared candidate's group is thrown away:
   - `group_cap.apply_to_grow._split` keeps only the item on CLEAR (group_cap.py:641-644).
   - `watchlist_advisor._group_held_card` returns None on CLEAR (watchlist_advisor.py:1440-1448).
   - No surface hands the budget the set of held names a candidate links to.
6. Plan line 125 says "room ≤ 0 exactly when `lo` ≥ cap". The hold also stops on the worst case (`hi` ≥ cap → no_decision, group_cap.py:549). So the room must use `hi`: room ≤ 0 exactly when `hi` ≥ cap, at the same weights.
   - `allocate` runs on fresh weights, but the Brief that applied the hold may be memoised. The trade and release republish paths (app.py:3790, :3657) also use a pre-trade memo Brief.
   - The agreement is therefore one-way: allocate can find less room than the hold saw, never more. That is safe, and it is tested.
7. In the post-trade path, app.py:3790 republishes the budget before `_group_cap_cache` is rebuilt (:3798). So `postpass` must not read `_group_cap_cache`. The design uses the candidates' own group stamps and a fresh frame, which doesn't depend on that order.
8. The plan names only Grow Today and the cron. Three more allocate readers exist through `_plan` (budget_view.py:1061): Research (app.py:13019), Analysis (:30713) and the Watchlist page (:34928). The Trade Journal preview (`buy_preview`, app.py:36673) is C6.
9. Plan §0 line numbers have drifted. G-16 is now `_breached_sectors` at daily_briefing.py:1195-1208, the pick hold at :1861 and the add hold (`_add_block_gate`) at :1404.
10. Weights are `MV / Σ MV × 100` rounded to 0.1 (portfolio.py:799). The gate denominator is `Σ Market Value` (`gate_basis`, portfolio.py:2640-2659). G-16 sums the rounded weights. The room uses unrounded Market Value (MV), so near the cap the two can differ by at most n × 0.05 pp. The room's figure is the truer one.
11. `_GATE_FILES`: CLAUDE.md says 209. HEAD has 234 (the BWS spec count) and the working tree 236, counting lane B's in-flight additions.

## 2. Exact design

### 2.1 New pure module `stock_analyzer/cap_room.py` (a new gate file, +1 `_GATE_FILES`, reason line in review-policy.md)
It follows "prefer a new module" and keeps the `allocate` diff small. Pure: no I/O, no clock, never raises.

- `NOT_WIRED` sentinel. It is the default everywhere and gives pre-C5 behaviour; only tests use it. An explicit `None` means "couldn't measure" and fails closed (the offline contract).
- `frame_of(port_df) -> dict`:
  - `{"state": "ok", "gross": Σ MV, "mv": {T: MV}, "sector": {T: sector or None}}`. "Other" maps to None, because an unclassified holding is not a sector (mirrors daily_briefing.py:1201-1204 and the R7 C3 rule).
  - State `unknown` with a reason if any held MV is non-finite or the gross is ≤ 0.
  - Cost of that: none. An unpriced holding already makes the group read unread, which holds every buy (group_cap.py:327-329), and a gross ≤ 0 already gives `portfolio_unknown` with no shares.
- `meta_of(item, *, is_etf) -> {"sector": str | None | UNKNOWN, "group": frozenset | None | UNKNOWN}`:
  - Sector: from the item's `sector`. An ETF, or an add to an "Other" holding, gives None (exempt, as G-16 / G-05). A stock with a blank or "Other" sector gives UNKNOWN. This is unreachable today, because `sector_unknown_picks` (daily_briefing.py:2060) and the Watchlist `sector_unknown` hold (watchlist_advisor.py:230) already stop those names. If it ever happens it fails closed, per the D1 sector rule.
  - Group: from the item's `group_room` stamp (§2.2). A missing stamp gives UNKNOWN.
- `orphan_meta(ticker, frame, read_component=None)`:
  - A held orphan takes its sector from the frame and its group from its component.
  - An orphan that isn't held takes its sector from `portfolio.resolve_sector(t)` with no provider label (curated / owner map, pure; portfolio.py:320). "Other" gives UNKNOWN. Its group is UNKNOWN (OQ1).
- `Ledger(frame, meta, logged, live_allocs, extra_committed)`:
  - **Sector bucket** = a sector name. used$ = Σ MV of held names in the sector + committed$ charged to it.
  - **Group bucket** = a set of held tickers. It is kept as a union-find over held tickers plus sized candidates.
    - Seeding: every live allocation is charged to its bucket(s). An UNKNOWN sector or group charges every bucket of that kind and is flagged `worst`.
    - Every ticker logged today that has a known group set is merged as `set ∪ {t}` with committed 0, because its MV is already in the frame. This closes the stale-memo window after a trade.
    - `extra_committed` covers the cron pass-2 carry (§2.6).
  - `room_for(cand) -> {"group": (dollars, label, at_cap, worst) | None, "sector": (…) | None}`.
    - Group room = `GROUP_CEILING/100 × gross − Σ MV(closure) − committed(closure)`. The closure is the candidate's set merged transitively with every sized group it touches.
    - Sector room = `SECTOR_CEILING/100 × gross − sector MV − committed(sector)`.
  - `spend(cand, dollars)` merges the candidate's set ∪ {its ticker} into one sized group and charges its sector.
  - `summary()` gives percentages for the cache (§2.5).
- `post_buy(frame, ticker, sector, group_set, dollars)`: the post-trade bucket percentages, for C6 to reuse later. Not wired in C5.

The denominator is the journal pre-trade gross `Σ MV`: the same basis as `SECTOR_CEILING`, `GROUP_CEILING`, the hold and the F-255 sizing's `portfolio_value` (owner Q13). It is not the leverage room's `leverage_gross`. MV and gross come from one frame at one pricing time, so there is one freshness per number. Committed allocation dollars are at email-time prices, which is the same mix the leverage room already accepts.

### 2.2 How each candidate finds its group (stamp at decision time, never recompute)
- `group_cap._out` gains `hi_set`: the held tickers whose weights make up `hi`.
  - Candidate (`_decide_candidate`): the tickers of components L ∪ M, or every held ticker while any holding is unmeasured.
  - Add (`_decide_held`): its component's tickers, always including itself. A singleton add gets `{t}`, so a same-day add to a singleton is charged when other candidates link to it.
- New `group_cap.room_stamp(d) -> {"set": sorted list | None, "as_of"}`.
  - `set` is None only for a new pick with no L, no M and no unmeasured holding. Such a pick forms no group with held names, and no group room applies to it.
- Stamps go on every CLEAR survivor:
  - `group_cap.apply_to_grow._split` (new_picks and add_positions; it copies, never mutates);
  - `group_cap_surfaces.hold_overflow` (overflow picks, which are cron pass 2's "others");
  - the Watchlist ENTER_NOW card, from the same `decide_for` call that decided G-39 (`_group_held_card` / `watchlist_card.build_card`). The entry dict that reaches the cron also carries `sector` (from `sector_ctx`).
  - Intraday entries inherit the stamp from the go_picks.
- Membership reads only bars before today (group_cap.py:269, `session_ends`). A stamp made at 09:45 is therefore exact for the whole ET day for the held set it saw.
- Linked components and singletons: L = components holding a linked name; M = components holding a name the candidate's pair with couldn't be measured (worst case, owner Q5); singletons are included (group_cap.py:526-530).
- No `_SYNTH_SCHEMA_VER` bump (the C4b / C4c precedent: a redeploy clears session memos). A memo Brief without stamps fails closed through the UNKNOWN rule.

### 2.3 `allocate` changes (daily_budget.py)
- Signature: `allocate(…, *, committed=0.0, rooms=cap_room.NOT_WIRED)`.
  - Production passes `rooms = {"frame", "meta" (every ticker this run decided, not only the ones it sizes), "extra_committed"}`.
  - `rooms=None`, or a frame that isn't "ok", gives state "unknown" with reason "the sector and group caps couldn't be measured" (the leverage `UNMEASURED_REASON` precedent, :469-471).
- Candidate dicts gain optional `sector` and `group_room`, copied by `collect_candidates` and `_budget_candidate`.
- A non-marker candidate whose meta is UNKNOWN gets `BUDGET_UNKNOWN` with a reason: "its sector couldn't be read for the 35% sector cap" or "its group couldn't be read for the 35% group cap". Markers pass through.
- Inside the loop: `rooms = {"leverage", "group", "sector", "day"}`. A room that doesn't apply is skipped.
  - **Tie order** `_ROOM_TIE_ORDER = ("leverage", "group", "sector", "day")`. This is a wording choice only, from most account-level to least; size = min whichever room is named.
- New constants:
  - `cut_by`: `CUT_BY_GROUP` "group", `CUT_BY_SECTOR` "sector".
  - `exhausted_by`: `group_room`, `group_floor`, `sector_room`, `sector_floor`.
  - Entry fields: `room_label` (the sector, or the sorted members plus the candidate), `room_cap`, `room_at_cap` (the bucket alone is at or over the cap at these weights), `room_worst` (an UNKNOWN orphan or a worst-case set did the cutting).
- Post-trade at exactly the cap is allowed (`≤`, same 1e-9 tolerance). The next day the bucket reads at the cap and the inclusive hold applies.
- The remainder floor (`BUDGET_PARTIAL_MIN_FRACTION`) applies to room cuts (plan §6 V4, decided). A floored cut spends nothing.
- Reserved (emailed) sizes are never re-sized, even if their bucket is now over the cap. They are charged to it.
- `apply_to_sizing`:
  - An exhausted entry gets `budget_room_held`, `budget_room_kind` ("group" / "sector"), `budget_room_by` ("room" / "floor"), `budget_room_label`, `budget_room_cap`, `budget_room_at_cap`, `budget_room_worst` (and `budget_floor_shares` / `budget_full_shares` for a floor cut).
  - A partial gets `budget_room_capped` plus the same label, cap and worst fields.
  - The existing `budget_exhausted` / `budget_capped` stay set, so `BUDGET_CARD_FLAGS` and the app's card blocks are unchanged.

### 2.4 Codes and text
- New codes in `hold_reasons.BUDGET_CODES`, in `budget_view.rec_budget_state` and in `cron_runner._rec_budget_state`, ordered after the leverage codes: `budget_group_held`, `budget_group_capped`, `budget_sector_held`, `budget_sector_capped`.
  - No DDL. The leverage codes were added on 2026-12-23 with none, and docs/sql has no `rec_budget_state` constraint. The implementer confirms.
- `hold_reasons.budget_note` branches. These are drafts; the build pins the final text. No "$", every limit formatted from its constant, no `**`.
  - Capped: "Buy {n} shares, not {m}: cut so the {members} group stays at or under your {cap:g}% group cap." (sector: "…so {sector} stays at or under your {cap:g}% sector cap.") With `worst`, add: " This counts today's other emailed buys that could be in it."
  - At cap: "Not buying today: {sector} is at or above your {cap:g}% sector cap at today's prices." / "Not buying today: the {members} group is at or above your {cap:g}% group cap at today's prices."
  - Room used: "Not buying today: today's other buys in {label} use the room left under your {cap:g}% {kind} cap."
  - Floor: "Not buying today: the room left under your {cap:g}% {kind} cap buys only {n} of its {m} shares."
- The same branches go into `budget_view.card_note`, `notify._budget_notes`, `entry_day_view.scorecard_no_size_text`, `buy_size._why` (its `exhausted_by` list at :199) and `budget_view._plan`'s per-Watchlist relay (copy the room fields next to `_LEVERAGE_EXHAUSTED_BY`).
- `budget_room.limited_status` returns False for room cuts, because the "used budget includes the 9:50 email" line is about the day budget.

### 2.5 The cache and coordination
- `_new_position_budget_cache` is already registered (coord_freshness), so there is no new key. It gains:
  - `rooms`: `{"state", "reason", "groups": [{"label", "members", "used_pct", "committed_pct", "left_pct", "worst"}], "sectors": [{"sector", "used_pct", "committed_pct", "left_pct"}]}`, as percentages of the gross;
  - `bucket_of`: `{T: {"sector", "group"}}` for every candidate the render saw, so C5c can charge Grow Today's pseudo-allocations.
- Per-ticker entries carry the §2.3 fields. Update the `docs/coordination-caches.md` row.
- Hold gates: G-16 / G-05 (pre-trade sector) and G-39 / G-39g (group) are unchanged and still decide first. The room adds only the post-trade leg. No new ledger row: a room cut is sizing, like a leverage cut, and `gate_held_buys` has no budget entries.

### 2.6 Wiring and cron parity
- **Home:** `postpass(…, port_df=NOT_WIRED)`. `_publish_new_position_budget` gains `port_df`. All four callers pass the frame they priced: app.py :9994 and :10490 pass the local `port_df`; :3790 (trade) passes the rebuilt `port_df`; :3657 (release) passes `_port_df_enriched`. `meta` comes from every Grow Today item in the Brief: new_picks, add_positions and overflow_picks.
- **Cron:**
  - `compute_morning_picks` puts `cap_room_frame = cap_room.frame_of(port_df)` in the payload, built from the same frame the Brief used.
  - `run_daily_budget(…, *, room_frame=NOT_WIRED, known_items=())` builds `meta` from every pick, overflow pick, Watchlist entry and go_pick this run decided, so most orphans resolve.
  - Pass 2 gets `extra_committed` built from pass 1's sized entries for names already logged (`cap_room.carry(res1, logged)`); `alloc2` already carries the rest with known meta.
  - cron_runner :3421 and :4110 pass `room_frame` and `known_items`.
  - The cron's `is`-identity dedupe of emailed items (cron_runner ~3412-3417) must survive the stamping copies, which happen inside the group pass before `hi` / `picks` are derived. Test it.
- **The NOT_WIRED allowlist:** only `_plan`'s allocate call (budget_view.py:1061) may stay without `rooms` until C5c, pinned by an AST allowlist test that C5c removes.

## 3. Fix the class: every place a buy is sized or previewed
| Site | Fixed in | Note |
|---|---|---|
| 🏠 Grow Today picks and adds (`postpass`, budget_view.py:186) | C5b | |
| Cron scan email (#1 pick, Watchlist entries) and pass-2 rec-log sizes (headless :2709 / :2730) | C5b | Emailed allocations are written within the room |
| Cron intraday email (cron_runner.py:4110) | C5b | Stamps inherited from go_picks |
| 📈 Analysis, 🏠 Research (`buy_size.ask_for` → `_plan`, app.py:30713, :13019) | C5c | The ask carries `sector` and the `apply_group` decision's stamp; pseudo-allocations take `bucket_of` from Home's cache; `plan_downstream(port_df=…)` |
| 📋 Watchlist page size (`_plan`, app.py:34928) | C5c | Retired anyway by BWS C4 (it will mirror Home's lane size) |
| 🧾 Trade Journal BUY preview (`buy_preview`, app.py:36673) | C6 (named) | Reuses `cap_room.post_buy`; needs its own group decision for any ticker |
| `sector_elevated_warning` caption (daily_briefing.py:2335; app.py:15112, :15418) | C5d if OQ2 = yes | Golden-rule sibling |
| A sector ETF bought as a new pick is exempt (sector "Other"), while a held sector-curated ETF counts | Named | This is G-16's existing behaviour. Verify the curated map; log an L row if any ETF is curated into a sector |
| Links between two candidates (neither held) are never measured | Named, new row CandidatePairUnmeasured, L (H if leverage < ~1.14×) | It can breach only when 3 or more mutually linked new names are sized on one day AND the day budget (40% of net capital) exceeds 35% of the gross, i.e. leverage below 40/35 ≈ 1.14×. Today ≈ 2× |

## 4. Time-context matrix
- **Membership:** stamps read bars before today, so 09:45, 15:00 and 20:00 agree. A Saturday or Sunday visit uses Friday's close frame and the same stamps; Fri 2026-12-25 uses Thu 12-24. The rooms equal the after-close rooms.
- **DST:** the EDT 10:45 cron slot (`45 13,14` UTC) sees the 09:45 allocations as committed (with known meta, or as orphans), so together they never pass the room. Test on Mon 2027-03-15.
- **After hours:** the room comes from the closing frame, so 20:00 equals 16:05.
- **BUY logged today for an emailed name:** the logged buy replaces the allocation (daily_budget.py:523-525), and the bucket counts it once, through MV.
- **BUY or SELL logged a day late** (dated yesterday): MV only, and no allocation for today, so nothing is double-counted. A late SELL opens room once.
- **Same-day swap:** a logged sale of one member opens room for another once (Q10).
- **Known, accepted mis-dating:** a buy filled today but dated yesterday while today's allocation exists is counted twice. That is conservative, and it matches today's day budget and leverage room.

## 5. Commits and tests (each failing test written first)

**C5a `feat(sizing)` [decision-bearing, Opus].** Files: cap_room.py (new), daily_budget.py, group_cap.py (`hi_set`, `room_stamp`), hold_reasons.py, budget_view.py (codes, card_note, relay), notify.py, budget_room.py, entry_day_view.py, buy_size.py, cron_runner.py (the `_rec_budget_state` tuple only), pre_tool_checks.py, review-policy.md. Not wired; no version bump.

Tests:
- (1) Boundary: room equal to one share sizes 1; post-trade exactly at the cap is allowed; one cent less gives exhausted `sector_room`.
- (2) The floor gives `*_floor`, spends nothing, and the room passes to the next name.
- (3) Tie naming in the order leverage, group, sector, day.
- (4) Union merge: a bridge candidate followed by a single-link candidate counts both components; input order doesn't matter.
- (5) An unlogged allocation consumes room; once logged it counts only through MV.
- (6) A released allocation consumes nothing.
- (7) Orphans: a curated sector is charged to that sector only; an unresolved one to every sector; an unknown group to every group; `room_worst` is set only when that charge did the cutting.
- (8) An ETF has no sector room but does have a group room; an add to an "Other" holding has no sector room.
- (9) A missing stamp or sector gives `budget_unknown`; markers pass through.
- (10) `rooms=None` gives state unknown; `NOT_WIRED` gives per-ticker results identical to v10 on a fixed corpus.
- (11) A reserved size is never re-sized and is still charged.
- (12) `extra_committed` carry.
- (13) **Plan test 16, the property test** (seeded random, ≥ 500 cases): for every final closure bucket and sector, MV + reserved + newly sized ≤ cap × gross, or nothing new is sized there when MV + reserved ≥ cap × gross. The day and leverage invariants still hold.
- (14) The rec-code tables are equal (app = cron = `BUDGET_CODES`).
- (15) Wording: no "consider / awareness / may / informational", no "$"; limits formatted from the constants; `check_constants_documented` passes (no new constant).
- (16) group_cap: `hi_set` equals the tickers behind `hi` in every branch, and a singleton add's set is `{t}`.

**C5b `feat(sizing)` [decision-bearing, Opus; after BWS C2 commits; lane A claim for app.py].** Files: group_cap.py / group_cap_surfaces.py (stamping), watchlist_advisor.py or watchlist_card.py (entry stamp and sector), daily_briefing.py (version 11), daily_budget.py (version 11), budget_view.py (`postpass` frame and meta, cache fields), headless_alert_engine.py, cron_runner.py (two call sites), app.py (`_publish_new_position_budget` plus 4 callers), golden file regenerated.

Tests:
- (17) AST, both ends: every production `allocate(` passes `rooms=` except the allowlisted `_plan`; every `postpass(` caller passes `port_df=`; every `run_daily_budget(` caller passes `room_frame=`; group-pass survivors and Watchlist ENTER_NOW entries carry `group_room` (and `sector`).
- (18) One-way boundary agreement: at the hold's own weights a cleared name has room > 0; at higher fresh weights it is cut, never sized past.
- (19) App and cron give identical per-ticker results on identical inputs.
- (20) The time matrix in §4, including the DST two-run property.
- (21) The cron's `is` dedupe still holds.
- (22) On a trend-held day no candidate reaches allocate and no unknown appears.
- (23) Versions equal 11; golden file regenerated.

**C5c `feat(sizing)` [decision-bearing, Opus; lane A; before BWS C3a, which also edits budget_view].** Files: `_plan` rooms; `buy_size.ask_for` takes sector and stamp; app.py's three readers; drop the allowlist.

Tests:
- (24) Research "Buy today" ⇔ Analysis ≥ 1 share, with rooms.
- (25) Pseudo-allocations are charged to their `bucket_of` buckets; an ask without a stamp is unknown.
- (26) The independent-ask mode gives each ask its own room.

**C5d `feat(` [decision-bearing wording].**
- `cluster_watch.group_line` under-cap text becomes "Buys into this group are sized to keep it at or under your 35% group cap: room for about {cap−hi:.1f}% of your book before today's buys." This replaces the pre-C5 "Adds … aren't held for group weight today" (owner D1: the text claims sizing only after C5).
- OQ2's caption replacement.
- User Guide sentences.
- Tests: wording pins and re-pointed C4a pins.

**C5e `docs(` [lead].**
- requirements: the next free F-ID; G-16 / G-05 / G-39 rows add "post-trade room".
- architecture: the allocate / cap_room paragraph; the `SECTOR_CEILING` and `GROUP_CEILING` rows say they also size.
- coordination-caches; user-manual; review-policy.
- register: close SectorCapPreTradeOnly; narrow ClusterWeightUncapped to C6; log CandidatePairUnmeasured and the OQ2 row if it is deferred.
- shipped-log; CLAUDE.md queue; live-checks legs (first sized day after the trend hold lifts); plan Status lines (this file, cluster-weight-b-c.md, one-buy-window.md: BWS C3b → version 12); memory.

The commit body states that `SECTOR_CEILING` 35.0 is unchanged in value and now also sizes the post-trade leg (owner Q11, 2026-12-20).

## 6. Owner questions
- **OQ1 Orphan allocations.** Recommended: worst case, as above. Alternative: ignore them (fails open). Cost of the recommendation: an orphan of x% of the gross shrinks every group room (and every sector room, when its sector is unresolved) by x for the rest of the day, unless the owner taps "Not buying today". After `meta` from every item decided, orphans are mostly an emailed name that later drops out of the list.
- **OQ2 Elevated-sector caption.** Recommended: replace it in C5d with the room decision. Alternative: a separate row.

## 7. Risks, including the rank-1 cost
- **Policy cost (intended, owner-approved Q11 / Q6).** At 2.02× (Home, 12-18), the leverage room alone is (2.25 − 2.02)/2.02 ≈ 11.4% of the gross per day, and a full F-255 size is about min(15%, 25%/L ≈ 12.4%) of the gross. So the sector room binds only for sectors above ≈ 23.6%.
  - On the 12-16 weights, AI & Data at 32% leaves 3% of room: an ≈11% buy is cut to ≈3%, which is about 27% of its size, just above the 25% floor.
  - Above ≈ 32.2% the floor removes the size entirely. That is the decided floor, here quantified.
  - Cybersecurity at 26% leaves 9%: a mild cut.
  - The only group (ANT / CRWD / OKTA / SNDK, 42.4%) is already held by G-39g. Links to single held names leave ≥ 20% of room and never bind on one buy.
  - Recompute from the Monday SQL before the hold lifts.
- **Unintended costs:**
  - (a) OQ1 orphans.
  - (b) A missing stamp from a wiring gap fails closed. Tests 17 and 22 guard it.
  - (c) Memo-versus-fresh weight drift can cut by a few tenths of a pp, never sizing over the cap.
  - (d) Unbought emailed sizes hold room all day (BWS D2: 87% of emailed dollars unbought). This is the existing R3 behaviour; the owner frees room with "Not buying today".
- **No cost from the whole-book worst case.** While any holding is unmeasured, `hi` is the whole book, the hold already gives no decision, and the name never reaches allocate.
- **Coordination:**
  - C5b edits headless_alert_engine.py, cron_runner.py and the Watchlist card, which lane B's uncommitted BWS C2 is editing now, so start after C2 commits.
  - The app.py edits (C5b, C5c, C5d) need lane A's claim (A6 C8–C12 in flight).
  - Don't interleave with BWS C3a (budget_view, daily_briefing).
  - Push outside the cron windows.
- **Dedupe by dimension:** G-16 (pre-trade sector), the sector room (post-trade sector), G-39 (pre-trade group) and the group room (post-trade group) each own one leg. The card names the first binding one, and the hold always comes first.


---
## ADVERSARIAL PASS (Opus 5.5, 2026-12-24): SHIP-TO-OWNER WITH CHANGES (overrides the planner text where they differ)

**Kept.** These hold as written:
- the denominator (pre-trade Σ MV, Q13): a buy sized to the room lands the bucket at 35·G/(G+x) after the trade, about 31.8% after a 10%-of-book buy;
- no flip-flop at exactly 35%: the next day's room is 0.35·x, which is under the 25% floor;
- `hi_set` matches group_cap.py in every branch, and using `hi` rather than `lo` is correct;
- union-find on stamped sets, with the logged-today merge;
- the floor, reserved sizes charged but never re-sized, released sizes consuming nothing, and a logged buy counted once through MV;
- `NOT_WIRED` with its AST pin, and `rooms=None` failing closed;
- versions: C5 takes 11 and BWS C3b takes 12;
- the §7 rank-1 figures, to be recomputed from the Monday SQL;
- room cuts apply to adds, and unbought emailed sizes hold room (both already decided).

**Kept with fixes.**
1. The §1.6 "one-way" wording is wrong. Lower fresh prices give more room than the hold saw, but nothing is ever sized past the cap at fresh weights. Test 18 adds the lower-weights case.
2. A Saturday's stamps include Friday's bar (`session_ends` is strictly before today). No test may assert that Saturday's rooms equal Friday's after-close rooms.
3. `_GATE_FILES` at HEAD is 235.
4. The C5d group line states the published `_new_position_budget_cache["rooms"].groups[].left_pct` (one freshness per number), not `cap − hi`, and drops "about".
5. Wording changes:
   - the worst-case rider reads "This counts today's other emailed buys as if they were in this group.";
   - a worst-case set label reads "the group it could join (…)".

**Changed.**
- C1. Orphans are frequent:
  - In the app, `postpass` sizes only Grow items, so every cron `scan:watchlist` allocation is an orphan until C3a.
  - The intraday lane never computes the Watchlist, so 09:45 Watchlist allocations stay orphans there all day.
  - D2: 40 of 48 allocations were `scan:watchlist`.
  - `orphan_meta` maps an ETF's "Other" to UNKNOWN, so an exempt ETF would cut every sector room.
  - Fix: stamp the rows at write time (OQ1).
- C2. OQ2 relays a live Risk Advisor trim plan. `concentration_recs.py` ~231-235 gives the top sector at 25–35% the MEDIUM tier, with `trim_candidates`. The add-card sibling is daily_briefing.py ~3306; comparison.py ~471-479 is a possible sibling (check it in C5d).
- C3. CandidatePairUnmeasured is M · buy (H when tripwire (i) fires), not L. In the chain case, A fills held group X and B links only to A (set None), so the next day {X, A, B} sits at about 39%. Fix: OQ3.
- C4. Rec-code precedence: `rec_budget_state` checks `budget_exhausted` before `budget_capped` (budget_view.py ~78-84; cron_runner.py ~202-208). The room-held codes go BEFORE `budget_exhausted` and the room-capped codes BEFORE `budget_capped`, in both tables. Test 14 asserts that a room-cut sizing yields the room code.
- C5. Add `budget_room_held` / `budget_room_capped` to `budget_room._NOT_THE_ROOM`. `card_note` reads the room flags ahead of the generic `budget_capped`. The "Room used" note names that bucket's unbought holders, so the owner can tap "Not buying today".
- C6. A missing stamp or frame turns the lane red. `run_daily_budget` returns `room_unknown`, and the scan and intraday lanes append a failure (the C3 `group_unread` precedent). `cap_room_frame` is in both `compute_morning_picks` returns.
- C7. C5a doesn't touch cron_runner.py. The `_rec_budget_state` tuple moves to C5b, and C5a starts after BWS C2 commits, because pre_tool_checks.py and review-policy.md are shared.
- C8. C5e fixes the buy-window-part2-spec.md "10 → 11" lines (C3a ~:101, :245) to 12. BWS C3a's `include_lane` candidates copy `group_room` + `sector` from the Watchlist cards, otherwise every lane name is `budget_unknown`. The pin goes in C5b and in the C3a spec.
- C9. C5c goes after lane A's A6 C9–C12. `_plan` stays NOT_WIRED until then, which is free under the hold. Add "C5c before the lift" to tripwire (i).

**Missed risks.**
- Frame vs trades read in the cron (L): `frame_of` records today's BUYs the frame saw, and cap_room charges any later logged dollars as committed.
- A manual buy of a non-candidate after a trade uses pre-trade stamps until Home rebuilds (L; C6 owns the preview).
- Test 11 asserts that a reserved size is charged exactly once.
- DoD #8: add `sizing_version` to the allocation row with the OQ1 DDL.
- A cron log suffix for the rooms (bucket, left %, worst flag), on the `budget_log_suffix` precedent.

---

## C5d design (planner claude-opus-5-5, 2026-12-25, read-only at HEAD 85465020): PROCEED, with four changes to the spec text

The lead checked the key facts in code:
- `cap_room.Ledger` makes buckets only in `_merge` (~491-505).
- `summary()` (~633-660) lists only those buckets.
- `budget_view.card_note` puts `room_note_from_sizing` first (~362-366).
- `cluster_watch.py` ~150-172 is the under-cap text.
- HEAD app.py 15118-15119 / 15424-15425 render the captions.

1. **The room number shows only on days today's buys touch the group.** `rooms.groups` doesn't list a held group until a bucket is made. So, per note 4 (only the published `left_pct`, never `cap − hi`), the line states a number only when one bucket holds the whole top group. Otherwise it states the sizing rule with no number.
2. **`left_pct` is the room left AFTER today's emailed and sized buys.** "Room for X% of your book" only informs. The deciding form is "the group cap limits a further buy into the group to X% of your holdings today".
3. **The line names who sizes this way: "Grow Today and the buy emails".** Until C5c, Analysis / Research / Watchlist don't size into the rooms. C5c must widen the subject.
4. **OQ2: delete both captions; no new card line.** The room's decision is already the card note whenever the room cut or held the size.

### 1. `cluster_watch.group_line(read, budget=None, today=None)`

**When the budget counts.** `budget` is `_new_position_budget_cache` read via `get_or_offline`. It counts only when `budget["day"]` equals today's ET date.

**Room view**, from a private `_room_view(budget, today, top_tickers)`:
- **none**: no dict, the wrong day, `state != "ok"` (this covers called), malformed rooms, no bucket matching, a partial bucket, or the top group split across buckets.
- **not_wired**: state ok, with `rooms` present and None.
- **room**: exactly one group contains all the top tickers. Gives {left, committed, extras = members minus top, worst}.

No text ever says "the rooms couldn't be checked": the cards and the 📐 line own those causes.

**Under-cap head** (replaces ~168-170):
`f"{_HEAD} {members} move together and are {lo:.1f}% of your holdings ({link}), under your {cap:g}% group cap. " + SIZE + _NEW_BUY.format(cap=cap, links="its link to them") + ROOM + _others_text(groups[1:], cap) + _TAIL`

**SIZE:**
- none or room: `f"Grow Today and the buy emails size adds to these {n}, and any new buy that moves with them, to keep the group at or under {cap:g}% after the trade; "`
- not_wired: `f"No size decision today for adds to these {n} or a new buy that moves with them: the group room wasn't built this run; "`

**ROOM** (room view only) = EXTRAS + body + RIDER. `x` = "under 0.1%" when left < 0.05, else `f"{left:.1f}%"`.

EXTRAS: `f" Today's buys join {_join(extras)} to this group, so its room counts {'it'|'them'} too."`

Body:
- left > tol, committed > tol: `" After today's emailed and sized buys, the group cap limits a further buy into the group to {x} of your holdings today."`
- left > tol, committed ≤ tol: `" The group cap limits a buy into the group to {x} of your holdings today."`
- left ≤ tol, committed > tol: `" Today's emailed and sized buys use the rest of the group's room, so the group cap allows no further buy into the group today."`
- left ≤ tol, committed ≤ tol: `f" The group has no room left under {cap:g}% at the prices today's sizes used, so the group cap allows no buy into the group today."`

RIDER (worst): `" This counts today's other emailed buys as if they were in this group."`, pinned equal to `hold_reasons._room_worst_rider("group", {"worst": True})`.

**No-group branch:** append `f" Grow Today and the buy emails size a new buy to keep the holdings it moves with at or under {cap:g}% after the trade."`

**Unchanged:** at or above the cap (the hold), unread, not applicable, unmeasured, unreadable weight. On trend-held days there is no number, and the line doesn't mention the hold.

**Callers (2):** Home ⚠️ Notices (HEAD app.py ~11723) and the 🕸 tab (~25041). Each passes `budget=_get_or_offline(st.session_state, "_new_position_budget_cache"), today=_today_et()`. No `SURFACE_KEYS` change.

### 2. OQ2: delete the `sector_elevated_warning` captions; no replacement line

**Sites:**
- daily_briefing.py 2333-2341 (pick), 3306-3312 (add), 2702 (ETF None), 1188-1197 / 1209 (`_elevated_sectors`), and the unused `SECTOR_ELEVATED` import at :50.
- app.py 15118-15119 / 15424-15425.
- comparison.py 476-480: the elevated branch is deleted; the ≥ 35% note is kept.
- sector_trigger_text.py 13-14 and 130-131. The new clause: `f"From {SECTOR_ELEVATED:.0f}%, 🔗 Risk Analysis lists the largest sector as elevated; at {SECTOR_CEILING:.0f}% Today's Brief makes the largest sector an Act Today trim and new buys in a sector that size are blocked, and Grow Today sizes every buy to keep its sector at or under {SECTOR_CEILING:.0f}% after the trade. "`

**Named, not fixed here:**
- app.py ~36934-36943, the Trade Journal post-log "approaching the 35% cap (warn 25%)" / "Consider trimming" (C6; log it).
- concentration_recs MEDIUM (RiskAdvisorElevatedVsRoom).
- architecture.md:359, the `SECTOR_ELEVATED` row "Soft warn — consider half-size" (stale; the lead fixes it).

### 3. 📖 User Guide (HEAD app.py ~51741, inside the st.markdown block 51723-51794)

These replace the "under it, adds aren't held for group weight …" sentence, and insert the "Every new buy is sized to keep its sector and its group at or under 35%" paragraph after "…'No trim on this pair' on each correlated pair." The text is verbatim from the planner report (the build brief carries it). The block is a baselined MARKDOWN_DOLLAR_PAIR site, so it needs a re-key (memory `baseline_rekey_on_rename`).

### 4. Files, hunks, tests

- **Gate files touched:** cluster_watch.py, daily_briefing.py, sector_trigger_text.py (Opus review). Not gate files: comparison.py, app.py.
- **app.py hunks (HEAD numbering):** 11717-11725, 15118-15119, 15424-15425, 25035-25041, 51741.
- **Golden file:** regenerate (113 `sector_elevated_warning: null`). No `_SYNTH_SCHEMA_VER` bump.
- **Tests:** the planner list, kept with the build brief: the exact strings per view, the boundaries (1e-9 / 2e-9 / 0.04 / 0.05 / 30.0), extras, rider equality, mismatch, at-cap, agreement against a real Ledger, the trend-held postpass, the re-pins (test_group_cap_c4a :62-67 / :85 / :149 / :421-431, test_cluster_watch :118-119, test_c6_cluster_home_wiring :65), the AST call-arguments check, the OQ2 source scan, test_comparison, test_sector_trigger_text :105, the User Guide pins, and the baseline re-key.

### Risks
- The live check waits for the top group to fall under 35% (it was 42.4% on 12-18).
- With the caption gone, the Grow Today buy vs Risk Analysis MEDIUM trim conflict is no longer flagged on the card (OQ-B).
- Two prices on a memo-HIT render (L).
- `Ledger.summary`'s `except` returns empty lists (L row).
- C5c must widen the subject.

### Owner questions (planner)
- **OQ-A:** should an uncut Grow Today card in a 25–35% sector carry a line? Recommended: no line.
- **OQ-B:** when does RiskAdvisorElevatedVsRoom ship? Recommended: as its own reviewed commit right after C5d.

### C5d adversarial pass (claude-opus-5-5, 2026-12-25): PROCEED with changes. These override the planner section above where they differ.

The lead verified B1 in code:
- `trend_hold.apply_to_grow` empties `add_positions` on a hold day.
- The emails size only the kinds "pick" / "entry" / "intraday" (headless_alert_engine ~2691, ~2765).
- The trim sizes down to `SECTOR_ELEVATED` (concentration_recs ~267).

**Blocking changes:**
- **B1 (SIZE overclaims).** The emails never size adds, and on trend-held, called and unread days nothing is sized.
  - Under-cap SIZE becomes: `f"No add to these {word} is held for group weight today; any size Grow Today gives one of them, and any size Grow Today or a buy email gives a new buy that moves with them, keeps the group at or under {cap:g}% after the trade; "` + `_NEW_BUY`.
  - The no-group append becomes: `f" Any size Grow Today or a buy email gives a new buy keeps the holdings it moves with at or under {cap:g}% after the trade."`
- **B2.** Delete the not_wired view (unreachable; state ok + rooms None → none view).
- **B3.** EXTRAS becomes `" Today's buys can join {extras} to this group, so its room counts {'it'|'them'} too."`, with a test for a `group_worst` stamp that bridges a second held component.

**Non-blocking changes, folded into the build:**
- **Day check:** compare `budget["day"]` to `today.isoformat()`.
- **Time-context tests:** weekend, holiday, after close, DST, and a Friday cache read on Saturday.
- **Re-pins:** test_daily_briefing :250-259 / :273-279 / :282-289 (keep the "not suppressed" asserts).
- **Docs:** requirements :61 / :156 / :284 / :530 / :643; user-manual :252 / :362; architecture :359.
- **coord_freshness `SURFACE_KEYS["pi"]`:** add `_group_cap_cache` and `_new_position_budget_cache` (lane A owns coord_freshness.py now: coordinate).
- **sector_trigger_text:** say "each buy into a sector". Keep the "Awareness only" sentence byte-identical and don't pin it. Keep the hunk minimal.
- **User Guide:** write the floor as "a quarter of its full size"; "An ETF has no sector room; the group room still applies".
- **BuyWindowSplit Part 2 Q-D / Q-F** will reword the email and after-close "today" claims: cross-reference them in buy-window-part2-spec.
- **Log, if they aren't in the 1c sweep:** the pick card's "Awareness only — doesn't change this recommendation" captions (app.py ~15088-15114); comparison.py's ≥35% / "Already held" notes; the Trade Journal post-log "Consider trimming" (C6).

**Kept:**
- `left_pct` equals the next buy's room when its stamp is inside the bucket (a ceiling otherwise).
- The partial / split bucket shows no number, which is safe.
- Called and unknown days behave as claimed.
- Trend-held days show no number.
- The OQ2 deletion loses nothing: only the two render sites read the key.
- The rest of the sector_trigger_text clause and most User Guide claims are true.
- There are two `group_line` callers.

**Owner questions:**
- **OQ-A stands** (no line), on one condition: OQ-B ships before Grow Today can size again.
- **OQ-B changed:** ship it before the trend-hold lift, next to C5c under tripwire (i), after a short planner pass. Scope:
  - concentration_recs MEDIUM;
  - the `rec_events_capture` MEDIUM rows (`metric_predicted_after = SECTOR_ELEVATED`, a history table, DoD #8);
  - the sector_trigger_text elevated band;
  - comparison.py;
  - portfolio_health's sector score.
- **NEW:** at 35% the Act Today trim sizes down to 25% while buys can refill to 35% (a trim-then-refill cycle of about 10 points). Recommended: decide it inside the OQ-B planner pass. Lean: keep 25% with no refill hold (the gap stops flip-flopping at 35%). Re-check at the ~02-15 strategic review.

**Owner 2026-12-25, all as recommended:**
- **OQ-A:** no line on an uncut 25–35% card.
- **OQ-B:** gated before the trend-hold lift, next to C5c under tripwire (i), after a short planner pass, built as its own reviewed commit.
- **NEW (trim target):** decided inside the OQ-B planner pass. The lean is to keep 25% with no refill hold; re-check at the ~02-15 review. Any constant change comes back to the owner.

C5d builds with the adversarial changes B1-B3 and the folded non-blocking items.

**SURFACE_KEYS["pi"] (adversarial non-blocking 5): left out on purpose (lead + lane A, 2026-12-25).** The 🕸 group line fails closed on a stale read in two ways:
- It reads `_group_cap_cache` through `group_cap_surfaces.read_from_cache` (day + epoch gate; a stale read gives the unread text with its reason).
- It uses the budget's room number only in the under-cap branch of an ok read, and only when `budget["day"] == today.isoformat()`.

The two caches are republished together: by Home each run, and by the trade refresh's shared `_stamp_coord` calls (app.py ~3735-3824). The release path republishes only the budget, which makes it fresher, never staler. Listing either key would add a second "open 🏠 Home to re-check" caption beside a line that already states its own hold: the two-voices class, with no safety gain.

# LeverageLimits B-core: build spec (re-derived at HEAD e92e29f2)

**Status:** **2026-12-23: BUILT (`cd05ea5b`, F-373), docs synced.** **U2 DONE 2026-12-23 (`6ad2d002`, F-377); U3 was already done in `cd05ea5b` (no "Margin amplifies", `holds_buys` picks warning / info, ratio `:.2f`).** Earlier the same day: SPEC READY, build starting (lane B). Opus planner (claude-opus-5-5) re-derived the 2026-12-20 design ([leverage-limits-b.md](leverage-limits-b.md)) at HEAD `e92e29f2`, read-only, verdict **PROCEED** with the changes below. C1 (U7-Split) shipped first as `a8553d88`. Lead spot-checked at HEAD: `allocate` has no group room, the batch-1d tail is at `leverage_decision_text.py:41`, the pass-2 trap is at `headless_alert_engine.py:2621`.

**Decisions on the planner's open points (2026-12-23):**
- **U1 (owner, as recommended):** the batch-1d tail "No trim for leverage: the app has no leverage sell rule yet." becomes **"No trim for leverage today."** (a decision, no "sell"; sell leg C replaces it with its own decision).
- **U2 (deferred out of B-core):** plan Q8 (retire `LEVERAGE_REFERENCE_TARGET`, Summary's book-reduction figure reads the limit) conflicts with the owner's 12-22 stance (margin is the leverage on purpose; never advise paying debt down) and has 7 readers outside B-core (app.py:316, 18548, 48071, 48285, 48823; cron_runner.py:4396, 4571, the weekly debrief's "Days above X×"). It becomes its own small chunk after B-core, re-asked after an adversarial check: (a) as approved, or (b) delete the book-reduction / cash-to-target figures (or relay C's decision once C ships) and point "Days above" at `LEVERAGE_LIMIT_X`. Planner recommends (b). Until then Summary keeps its 2.0× reference beside B's 2.25× limit (that mismatch exists today with 3.0×; no sizing surface reads it).
- **U3 (lead, under the owner's 12-22 stance):** Risk Analysis banner (app.py:22212-22220): delete "Margin amplifies a drawdown against the capital you actually own."; `st.info` while B gives room, `st.warning` only when B holds buys; ratio at 2 decimals (at 1 decimal a 2.26 reads "2.3×" beside "under your 2.25× limit").
- **C6 folds into B-core:** Option B / 1e already wired 🔍 Research to the budget, so without it Research says "Add today" while Analysis gives no size.
- `LEVERAGE_LIMIT_DRAWDOWN_X` lands in C4, not B-core (nothing reads it here). `tier_ctx` / `limit_for` stay out of B-core entirely (C4 adds them with their AST pin).

**HEAD contradicts the 12-20 plan in five places:** (1) no group room in `allocate` (the group cap shipped hold-only, G-39 / G-39g; its room is cluster-weight-b-c.md C5, after B-core), so B-core builds the named-room framework; (2) batch 1d's `leverage_decision_text.py` (F-355, a `_GATE_FILES` member) owns the Home / Risk Analysis wording; (3) C6 (above); (4) the 1d tail breaks the plan's "no sell" pin (U1); (5) two plan draft strings overclaim (the Home "room for about $X of new buys today" whenever the day budget or the trend hold binds; see C.15).

**B-core is tighter than HEAD at every leverage** (2.25 < 3.0; the room never exceeds the day budget) **once the review fix below is in.** Correction (Opus engine review, 2026-12-23, FIX-FIRST 1 blocking): the planner's "the broker-gross fix only raises gross" was false as first built. Subtracting every certain-after SELL double-counts a sale the Robinhood snapshot already reflects (a sale whose fill time reads after the sync but really filled before it): no frame row, yet the proceeds come off gross again, so leverage under-reads (worked case: AAA 20 / BBB 70 at $100, cash −4,000, a $1,000 BBB sale timed after the sync: gross 8,000 vs a real 9,000, room 3,250 vs 2,250). Fix: each ticker's certain-after SELL is capped at the frame's own shortfall on it (`min(sell_t, max(0, −row_t.dollars))`; no row subtracts nothing). Review notes for the docs commit: (1) a reserved (emailed) size larger than today's leverage room keeps its full size (spec F.5, as the day budget always has), so leverage can sit slightly above 2.25× until the limit is reached; bound ≈ 1.25 × the book's $ drop since the email; state it in G-38 and tell the owner. (2) Log: a held add with no per-ticker entry passes when 0 < room < one share (`budget_view.no_room_why` / `buy_decision` ~387; was already true of the day budget's `left`). (3) Status line shows both the day budget's "$X left" and the leverage "$Y of room"; only the smaller sizes (wording row). (4) DivAddGapDollarsUnbudgeted confirmed at `portfolio.py:2559`; no other unbudgeted buy size found.

**Commit shape:** one code commit (C2 + C3, `feat(sizing)`; C2 alone leaves a leverage cut reading "Sized from what's left of today's budget" and the Home line importing a deleted module) built as two implementer passes into one tree (pass 1 engine, pass 2 wording), one Opus review, one hook; `docs/architecture.md` (the constants row) rides the code commit because `check_constants_documented` runs in the suite. Then one docs commit (§E). **Order:** C1 (done) → B-core → docs → Q8 chunk (U2) → C5 → C0 → C4.

## A. Sites at HEAD e92e29f2 (C1 shifted effective_capital.py lines after :74 by about +7)

| Plan site | HEAD | Note |
|---|---|---|
| `leverage_stopgap.apply` (strict `>`, broker gross = `gross_book − frame_adjust`) | leverage_stopgap.py:103-139 | as described |
| `reconciled_basis` ends in `leverage_stopgap.apply` | effective_capital.py:54-71 | |
| `allocate` | daily_budget.py:279-427 | no group room, no `cut_by`, no `budget_group_capped` |
| `apply_to_sizing` | daily_budget.py:437-508 | leverage branch :461 |
| versions | daily_budget.py:62 = 7; daily_briefing.py:209 = 7 | |
| pass-2 `logged2` trap | headless_alert_engine.py:2615-2626 (add at :2621); `_run_daily_budget` 2554-2709; `reconciled_basis` :2600; budget dict :2691-2707 | |
| `run_daily_budget` callers | cron_runner.py:3293 (scan), :3981 (intraday) | |
| `cron_runner._rec_budget_state` | cron_runner.py:192-207 | |
| `budget_view.rec_budget_state` | budget_view.py:72-85 | |
| `card_note` / `_exhausted_note` / `_from_entry` | budget_view.py:266 / 613 / 637 | |
| `reconciled_basis` calls | budget_view.py:182 (postpass), :866 (`_plan`), :1054 (`buy_preview`) | |
| `leverage_banner` / `status_line_text` / `_unsized_why` / `no_room_left` / `_ps_result` / `per_wl` | budget_view.py:307-317 / 320-335 / 406-423 / 431-441 / 595-610 / 884-901 | `no_room_left` new since the plan, read by buy_decision |
| `limited_status` callers | budget_view.py:846, :999; headless :2704 | |
| `budget_room._NOT_THE_ROOM` / `_THE_ROOM` / `limited_status` / `limited_sizing` | budget_room.py:45-46 / :128 / :138 | |
| `entry_day_view.scorecard_no_size_text` | entry_day_view.py:458-478 | |
| `notify._budget_notes` / `_budget_banner` | notify.py:61-103 / 106-146 (leverage :78, :129) | |
| hold_reasons leverage sites | hold_reasons.py:143-149, 166, 177, 183, 204, 246, 254 | |
| `leverage_decision_text.py` (batch 1d, F-355) | whole file | B-core rewrites it |
| `buy_decision._budget_gate` / `research_view` | buy_decision.py:349-386 (leverage :365, `no_room_left` :383) / :389 | |
| `buy_size.research_gate` / `_why` | buy_size.py:150-216 | |
| app.py | Home caption 11388-11414; Risk Analysis banner 22142-22220; postpass 3525-3540; `_budget_downstream_plan` 3562-3578; release 3581-3614; Grow Today 13896-13931; Analysis banner 30547-30566; scorecard 30676-30686; Watchlist 34616-34634; Trade Journal preview 36337-36351; `research_view` calls 12745-12754, 30445-30450; User Guide 51062, 51409 | |
| user-manual.md | :117, :262, :356 | |
| `_GATE_FILES` | pre_tool_checks.py:1675 (`leverage_stopgap.py`), :1898 (`leverage_decision_text.py`); count 227 | |
| pins | test_pillar_ceiling.py:354; review-policy count :65, stopgap reason :175; test_margin.py `_GATE_MODULES` :306-336 (stopgap :334) | |
| requirements | G-38 :147, F-329 :524; highest F-371, lane A holds F-372 → **B-core takes F-373** (re-check at commit) | |
| architecture | stopgap row :370; `LEVERAGE_REFERENCE_TARGET` row :354 | |
| constants.py | `NEW_BUY_LEVERAGE_STOPGAP_X` :190-193; `LEVERAGE_REFERENCE_TARGET` :158; giveback :159-162 | |
| coord_freshness | `_new_position_budget_cache` at :205 / :518 | no new key |

## C. Build spec, file by file

### C.1 constants.py
Delete :190-193 (`NEW_BUY_LEVERAGE_STOPGAP_X` and its comment). Add in its place:
```
LEVERAGE_LIMIT_X = 2.25  # GATE (LeverageLimits buy leg B; owner 2026-12-21 Q1, docs/plans/leverage-limits-b.md).
# Account leverage = gross book / the daily budget's net-capital basis (leverage_limits.apply). At or above
# it (inclusive) no new-position size today; under it every app-sized buy fits in the room
# LEVERAGE_LIMIT_X x basis - gross (daily_budget.allocate). Sizes only: never a sell, a stop or a call.
# Sell leg C's trigger (owner intent 2.5x) must sit at or above it. Replaces NEW_BUY_LEVERAGE_STOPGAP_X 3.0.
```
Commit body names: `NEW_BUY_LEVERAGE_STOPGAP_X` 3.0 (strict >) → retired; `LEVERAGE_LIMIT_X` 2.25 (inclusive >=), owner 2026-12-21 Q1.

### C.2 NEW stock_analyzer/leverage_limits.py (replaces leverage_stopgap.py)
Pure, no clock, never raises, never mutates input. Imports only `math` and `constants.LEVERAGE_LIMIT_X`; must NOT import `margin`, `leverage_giveback`, `daily_budget`, `hold_reasons`.
- Keep from the stopgap: `CALLED_BY = "leverage"`, `UNMEASURED_REASON = "account leverage couldn't be measured"`, `_BASIS_TEXT`, `_BASIS_FALLBACK`, `basis_text(source)`.
- `limit_text(limit=None) -> str` (same rule; 2.25 → "2.25").
- `shown_text(leverage, limit=None, *, held=None) -> str`: `held` None means `x >= lim`; loop d in 2..10, return the first `f"{x:.{d}f}"` with `float(t) >= lim` when held, `< lim` when not; fallback `repr(x)`. A held figure never prints below the limit; an un-held one never at or above it.
- `reason_text(leverage, source, limit=None)` = `f"account leverage is {shown_text(x, lim, held=True)}× ({basis_text(source)}), at or above your {limit_text(lim)}× limit"`.
- `apply(basis_result, gross_book, *, post_sync=None) -> dict`:
  - only a state "ok" basis is examined; any other state returns a copy unchanged;
  - `basis = _num(res["basis"])`;
  - gross for leverage: journal source → `gross_book`; broker source → `gross_book − frame_adjust + ps["buy"] + ps["unknown_buy"] − ps["sell"]`; broker source with `post_sync` None / not a dict → unknown;
  - gross not a positive number, or `basis <= 0` → state "unknown", reason `UNMEASURED_REASON`;
  - `limit = LEVERAGE_LIMIT_X`; `room = limit * basis − gross`; **called iff `room <= 0`** (inclusive);
  - sets `leverage = gross / basis`, `leverage_max = limit`, `leverage_gross = gross`, `leverage_room = max(0.0, room)`, `over_dollars = max(0.0, −room)` (C's seam; B never renders it);
  - when called: `state = "called"`, `called_by = CALLED_BY`, `reason = reason_text(...)`;
  - wrapped `try`: any exception → "unknown" for an ok input, else passes through.
- `after_buy(basis_result, dollars) -> dict | None` → `{"leverage": (g + d) / b, "at_limit": g + d >= limit * b, "limit", "source"}`; None unless state "ok" and `leverage_gross`, `basis`, `dollars >= 0` are finite.

### C.3 effective_capital.py
- Import `leverage_limits` in place of `leverage_stopgap` (:32).
- New pure `broker_post_sync(trades_df, frame) -> dict | None`: frame must be state "ok" with `captured_at`, else None; `skip = set(frame["unpriced"]) ∪ {e["ticker"] for e in frame["excluded"]}`; returns `daily_budget.trades_after_split(trades_df, None, frame["captured_at"], skip_tickers=skip)`. (An unpriced or split-excluded ticker is not in `gross − adjust` the normal way: subtracting its SELL would under-read, adding its BUY would double count.)
- `reconciled_basis`, after `reconcile_budget_basis`:
  ```python
  post = (broker_post_sync(trades_df, bi.get("broker_frame"))
          if basis.get("state") == "ok" and basis.get("source") == "broker" else None)
  return leverage_limits.apply(basis, bi.get("gross_book"), post_sync=post)
  ```
  Rewrite its docstring.
- `broker_fields`: also carry `"leverage_room": b.get("leverage_room")`.
- `budget_log_suffix`: append `f" leverage={…:.2f} limit={…:g} lev_left={…:.0f}"` (`n/a` each when missing), from `budget["leverage"]`, `["leverage_max"]`, `["leverage_left"]`. This is the Railway live check.

### C.4 daily_budget.py
- Import `leverage_limits` (drop `leverage_stopgap`). New constants: `EXHAUSTED_BY_LEVERAGE = "leverage_room"`, `EXHAUSTED_BY_LEVERAGE_FLOOR = "leverage_floor"`, `CUT_BY_LEVERAGE = "leverage"`, `_ROOM_TIE_ORDER = ("leverage", "day")` (first wins a tie; C5 inserts "group" after "leverage").
- Deliberate deviation from the plan's §2: a leverage-cut sliver gets its own `exhausted_by` "leverage_floor" (not "remainder_floor" + `cut_by`); the scorecard already passes `exhausted_by` through (app.py:30684), and the day floor's `budget_floor_held` paths stay untouched.
- `trades_after_split(trades_df, day, after_ts, *, skip_tickers=())`: drop rows whose ticker is in `skip_tickers` after `_trade_rows`; the default is byte-identical.
- `allocate(basis_result, logged, allocations, candidates, *, committed=0.0)`:
  - after the basis check (:313), before the allocation-dollars check: `committed` not a finite number `>= 0` → unknown, "a required input was unavailable"; state ok and `_num(br.get("leverage_room")) is None` → unknown, `leverage_limits.UNMEASURED_REASON` (fails closed: a basis that didn't pass `reconciled_basis` sizes nothing);
  - after `left` (:366): `lev_room = float(br["leverage_room"]); lim = br.get("leverage_max"); lev_left = max(0.0, lev_room - used_alloc - committed)` (STOCK: logged buys are in gross, never subtracted here; `used_alloc` is the set the day budget charges: unlogged, unreleased real allocations plus `plan_downstream`'s pseudo-allocations);
  - loop over sized candidates (reserved and released branches unchanged; a reserved size is never re-cut):
    ```python
    rooms = {"leverage": lev_left, "day": left}
    room = min(rooms.values())
    binding = min(_ROOM_TIE_ORDER, key=lambda k: (rooms[k], _ROOM_TIE_ORDER.index(k)))
    sh = f255_sh if f255_usd <= room + 1e-9 else min(f255_sh, floor(room/price + 1e-9))
    if sh < 1:
        entry = _entry(BUDGET_EXHAUSTED)
        if binding == "leverage": entry.update(exhausted_by=EXHAUSTED_BY_LEVERAGE, leverage_max=lim)
        continue
    if sh < f255_sh and sh + 1e-9 < BUDGET_PARTIAL_MIN_FRACTION * f255_sh:
        entry = _entry(BUDGET_EXHAUSTED, uncapped=f255_sh)
        entry["exhausted_by"] = EXHAUSTED_BY_LEVERAGE_FLOOR if binding == "leverage" else EXHAUSTED_BY_FLOOR
        entry["floor_shares"] = sh   # (+ leverage_max when leverage); spends nothing
        continue
    spent = sh*price; left -= spent; lev_left -= spent   # both floored at 0
    # SIZED / BUDGET_PARTIAL; on PARTIAL with binding == "leverage": entry.update(cut_by=CUT_BY_LEVERAGE, leverage_max=lim)
    ```
  - result adds `"leverage_room": lev_room`, `"leverage_left": lev_left`; `left` keeps its meaning (day budget left), so the status line and `pct_used` don't change; the called / unknown branch is unchanged, its `out` gets `leverage_left` 0.0 when called, None when unknown.
- `apply_to_sizing`:
  - exhausted branch (:456-472), leverage test first after unknown:
    ```python
    kind = ("limit" if entry.get("called_by") == leverage_limits.CALLED_BY else
            "room" if entry.get("exhausted_by") == EXHAUSTED_BY_LEVERAGE else
            "floor" if entry.get("exhausted_by") == EXHAUSTED_BY_LEVERAGE_FLOOR else None)
    if kind: out.update(budget_leverage_held=True, budget_leverage_by=kind,
                        budget_leverage_max=entry.get("leverage_max"), budget_reason=entry.get("reason"))
             if kind == "floor": out.update(budget_floor_shares=entry.get("floor_shares"),
                                             budget_full_shares=entry.get("uncapped_shares"))
    ```
    Do NOT set `budget_floor_held` for the leverage floor.
  - partial (:503): when `entry.get("cut_by") == CUT_BY_LEVERAGE`, also `budget_leverage_capped=True` and `budget_leverage_max`.
- `BUDGET_SIZING_VERSION = 8`, comment: "Version 8 (LeverageLimits B-core): every size also fits under LEVERAGE_LIMIT_X × basis − gross; a stored rec_shares can be smaller or None where v7 sized it." Update the docstrings at :286 and :441.

### C.5 daily_briefing.py
:209 `SIZING_FORMULA_VERSION = 8`, history line "8 = LeverageLimits B-core: sizes also fit the leverage room (`LEVERAGE_LIMIT_X`)." Regenerate `GOLDEN_REGEN=1 python -m pytest tests/test_grow_today_golden.py -q`: the fixture diff must be ONLY the `"sizing_version": 7 → 8` lines (the golden test never runs the budget). Any other change is a stop.

### C.6 headless_alert_engine.py (the trap)
- :2615-2626 pass 2:
  ```python
  committed2 = 0.0
  ...  if tk in logged2: logged2[tk] += ent["dollars"]; committed2 += ent["dollars"]   # flow side
       else: alloc2[tk] = {...}                                                        # counted by both rooms
  res2 = _daily_budget.allocate(basis, logged2, alloc2, [...others], committed=committed2)
  ```
  Comment: the day budget is a flow and sees `logged2`; the leverage room is a stock, and pass 1's size is not in gross yet.
- budget dict :2691-2707 adds `"leverage_left": res1.get("leverage_left")`; crash dict :2544 adds `"leverage_left": None`.
- :2704 `limited_status(e.get("status"), e.get("exhausted_by"), e.get("cut_by"))`.

### C.7 cron_runner.py
`_rec_budget_state` (:200-206) table order: `budget_unknown`, `budget_leverage_held`, `budget_exhausted`, `("budget_leverage_capped", hold_reasons.BUDGET_LEVERAGE_CAPPED)`, `budget_capped`, `budget_reserved`. No other hunk.

### C.8 hold_reasons.py (one voice)
- Import `leverage_limits`. `BUDGET_LEVERAGE_CAPPED = "budget_leverage_capped"`, appended to `BUDGET_CODES` (:148). Free-text column, no DDL.
- `leverage_why(kind=None, *, limit=None, n=None, m=None)` (card length, no prefix), `L = limit_text(limit)`:
  - "room": `what's left of the room under your {L}× leverage limit buys less than one share`
  - "floor": `the room left under your {L}× leverage limit buys only {n} of its {m} shares, under {_floor_pct()}% of its full size`
  - else: `account leverage is at or above your {L}× limit`
- `leverage_unsized_why(kind=None, limit=None)` (footer / scorecard / Research length):
  - "room": `the room left under your {L}× leverage limit is under one share`
  - "floor": `the room left under your {L}× leverage limit buys under {pct}% of its full size`
  - else: `account leverage is at or above your {L}× limit`
- `leverage_banner_text(leverage, basis_source, leverage_max=None)`: `⛔ Not buying today: account leverage is {shown(held=True)}× ({basis}), at or above your {L}× limit. New buys are sized again when leverage is under {L}×.`; with no figure: `⛔ Not buying today: account leverage is at or above your {L}× limit. New buys are sized again when leverage is under {L}×.`
- `leverage_preview_text(...)` (already at the limit): `Account leverage is {x}× ({basis}), at or above your {L}× limit: the app isn't buying today. This entry is not blocked.`
- New `leverage_after_buy_text(leverage, basis_source, limit, at_limit)`: under → ` Account leverage after this buy: about {shown(held=False)}× ({basis}), under your {L}× limit.`; at or above → ` This buy takes account leverage to about {shown(held=True)}× ({basis}), at or above your {L}× limit: the app sizes no new buys until it is back under. This entry is not blocked.`
- New `leverage_status_suffix(leverage, limit, left)`: `" · leverage {x}× of your {L}× limit, ${left:,.0f} of room under it"`; "" when any is missing.
- `budget_note`: `_leverage_note(ctx)` → `f"Not buying today: {why}."` with `why = ctx["why"]` (the called reason with the figure) or else `leverage_why(ctx.get("kind"), limit=…, n=…, m=…)`; new `BUDGET_LEVERAGE_CAPPED` → `Sized from the room left under your {L}× leverage limit — {n} of {m} shares.`; leverage notes never say "Resets tomorrow".
- Delete every "until leverage limits are set", "Buy calls still show, without a size" and "above the … limit" string (:180, :197-201, :217, :249-250).

### C.9 budget_view.py
- Import `leverage_limits`. `rec_budget_state` (:78-82): same order as C.7.
- `postpass` cache (:218-250): add `"leverage_room"` (via `broker_fields`) and `"leverage_left": res.get("leverage_left")`.
- `card_note` (:278-301): `budget_leverage_held` → `budget_note(BUDGET_LEVERAGE_HELD, {"why": sz.get("budget_reason"), "kind": sz.get("budget_leverage_by"), "limit": sz.get("budget_leverage_max"), "n": sz.get("budget_floor_shares"), "m": sz.get("budget_full_shares")})`; before the `budget_capped` branch, `budget_capped and budget_leverage_capped` → `budget_note(BUDGET_LEVERAGE_CAPPED, {"n", "m", "limit"})`.
- `status_line_text` (:327-335): append `hold_reasons.leverage_status_suffix(cache["leverage"], cache["leverage_max"], cache["leverage_left"])` before the broker disclosure (masked by `_USD_RE` with the rest).
- `_unsized_why` (:409-410): `hold_reasons.leverage_unsized_why(sz.get("budget_leverage_by"), sz.get("budget_leverage_max"))`.
- New `room_left(cache)` = min of finite `left` and `leverage_left`. New `no_room_why(cache, today=None) -> str | None`: None unless state "ok"; with `today` given and `cache["day"] != today.isoformat()` → None (the gate handles staleness, C.11); finite `leverage_left <= 0` → `leverage_unsized_why("room", leverage_max)` (the tie names leverage); else finite `left <= 0` → `unsized_reason({"budget_exhausted": True})`; else None. Keep `no_room_left` as `no_room_why(cache) is not None`.
- `_ps_result` (:595): carry `exhausted_by`, `floor_shares`, `uncapped_shares`, `leverage_max` for the two leverage `exhausted_by` values; carry `cut_by` / `leverage_max` when present.
- `_exhausted_note` (:613), after the `called_by` branch: leverage `exhausted_by` → `budget_note(BUDGET_LEVERAGE_HELD, {"kind": "room"/"floor", "limit": entry["leverage_max"], "n": floor_shares, "m": uncapped_shares})`.
- `_from_entry` partial (:655): `cut_by == CUT_BY_LEVERAGE` → `out["budget_leverage_capped"] = True` and the `BUDGET_LEVERAGE_CAPPED` note.
- `per_wl` copy (:893-901): an elif for the leverage `exhausted_by` values (copy `exhausted_by`, `floor_shares`, `uncapped_shares`, `leverage_max`), and copy `cut_by`.
- `_plan` summary (:983-1001): add `"leverage_left": res.get("leverage_left")`; :846 and :999 call `limited_status(..., r.get("cut_by"))`.
- `buy_preview` (:1039-1088): the leverage branch keeps state "leverage" with the new text; in the ok branch `ab = leverage_limits.after_buy(basis, pend)`, when not None append `hold_reasons.leverage_after_buy_text(ab["leverage"], basis.get("source"), ab["limit"], ab["at_limit"])`; add `"leverage_after"` and `"at_limit"` to the result; docstring "never blocks".
- Sibling named, not fixed: `_plan` :955-971 skips a Grow Today / Watchlist sized entry whose ticker is already logged today (`tk in done`), so neither room is charged; unreachable today (`ADD_WINNER_COOLDOWN_DAYS` 10, new picks exclude held names). Log `PlanDownstreamLoggedGtUncharged` (L · buy).

### C.10 budget_room.py
`_NOT_THE_ROOM` (:45) adds `"budget_leverage_capped"`; `limited_status(status, exhausted_by=None, cut_by=None)` is False for released, `leverage_room`, `leverage_floor`, or `cut_by == "leverage"` (the "Today's used budget includes the 9:50 email" line never claims a leverage cut).

### C.11 buy_decision.py
- :37 import `leverage_limits`. `research_view(..., today=None)` threads `today` to `_budget_gate(budget, held, t, today)`.
- `_budget_gate`: with `today` given and a dict cache whose `day != today.isoformat()` → grey `"No add decision"` / `"No decision"`, title `"No decision — today's budget hasn't been built yet (open 🏠 Home)"`; :365-366 called by leverage → `_hold_reasons.leverage_unsized_why(None, budget.get("leverage_max"))`; :383-385 `why = _budget_view.no_room_why(budget)`, when not None the amber `f"{badge} — {why}"`.

### C.12 buy_size.py
`_why` (:199-208): add `EXHAUSTED_BY_LEVERAGE` and `EXHAUSTED_BY_LEVERAGE_FLOOR` to the excluded set of the "less than one share" branch; add `"leverage_max"` and `"cut_by"` to the rebuilt `entry`.

### C.13 entry_day_view.py
:36 import `leverage_limits`; `scorecard_no_size_text` (:465-475): called by leverage → `"— (not buying today: " + leverage_unsized_why() + ")"`; `exhausted_by` "leverage_room" / "leverage_floor" → `"— (not buying today: " + leverage_unsized_why("room"/"floor") + ")"`; order: leverage, released, day floor, the rest.

### C.14 notify.py
:23 import `leverage_limits`; `_budget_notes`: `budget_capped` + `budget_leverage_capped` → the leverage partial note; :78 builds the leverage ctx exactly as `card_note`; `_budget_banner` ok (:117-122) adds `leverage_status_suffix(...)`, :129 uses `leverage_limits.CALLED_BY`. HTML is already escaped; no `**`.

### C.15 leverage_decision_text.py (rewrite)
- Imports `leverage_limits`, `hold_reasons`. `decision_text(budget_cache, today_iso, *, mask=False) -> str` = body + `_TAIL` = `" No trim for leverage today."` (U1, owner 2026-12-23). Masking: `re.sub(r"\$[\d,]+", "••••••")`.
- New `holds_buys(budget_cache, today_iso) -> bool`: False only for state ok with a finite `leverage_left > 0` (banner tone, U3).
- States:
  - not a dict: `No new-position sizes today: today's budget couldn't be checked, so the leverage limit couldn't be applied.`
  - `day` not today: `No leverage decision on new-position sizes: today's budget hasn't been built yet (open 🏠 Home).`
  - called by leverage: `hold_reasons.leverage_banner_text(...)`
  - called for another cause: `⛔ Not buying today: {reason}.` (`$` stripped as now)
  - ok, `leverage_left > 0`: `New buys aren't held for leverage today: account leverage is {shown(held=False)}× ({basis}), under your {L}× limit, with room for about ${left:,.0f} of new buys under it.`
  - ok, `leverage_left <= 0`: `No more new buys for leverage today: account leverage is {x}× ({basis}), under your {L}× limit, and today's sizes use the room under it.`
  - ok, `leverage_left` missing: the first sentence without the room clause.
  - else: `No leverage decision on new-position sizes: account leverage couldn't be measured.`
- "aren't held for leverage" is deliberate: the line never claims buys are sized on a trend-held day.

### C.16 Gate list and pins (at commit; re-read counts first, lane A may have bumped them)
`_GATE_FILES`: remove `stock_analyzer/leverage_stopgap.py`, add `stock_analyzer/leverage_limits.py` (count stays 227); test_pillar_ceiling.py:354 comment; review-policy count line and a dated reason line ("decides against LEVERAGE_LIMIT_X whether account leverage holds every new-position size and how much room is left under it; a wrong call sizes a buy past the owner's leverage limit or holds every buy"); test_margin.py:334 → `"stock_analyzer.leverage_limits"`.

### C.17 Retirement
`grep -rn "leverage_stopgap\|NEW_BUY_LEVERAGE_STOPGAP_X"` leaves zero hits outside docs history: the module (delete); effective_capital, daily_budget, budget_view, buy_decision, entry_day_view, hold_reasons, notify, leverage_decision_text, constants, pre_tool_checks, architecture.md:370 (→ the `LEVERAGE_LIMIT_X` row). Tests: `git mv tests/test_leverage_stopgap_a2.py tests/test_leverage_limits.py` and port; re-point imports in test_budget_floor.py:14 / :108, test_budget_floor_views.py:13 / :103; text pins in test_leverage_decision_text.py (whole file), test_buy_decision.py:853 `LEVERAGE_WHY`, test_buy_size.py:242, test_one_morning_email_cron.py:280 (count `"⛔ Not buying today"` == 1: card notes now also start "Not buying today"), test_one_morning_email_render.py:281; grep tests for "Not sized: account leverage", "New-position sizes held", "until leverage limits are set", "Buy calls still show", "No trim for leverage", "not held for leverage", "Sizes return when leverage".
**Fixture churn:** every ok basis fed straight to `allocate` needs `"leverage_room"` (e.g. `1e9`) or it reads unknown: test_daily_budget.py:17, test_budget_floor.py:20, test_budget_release.py:254, test_budget_room.py:246, test_buy_decision.py:1112-1125, test_cron_daily_budget.py:780, test_sizing_path.py:617, test_db_budget_allocations.py:231. Any `reconciled_basis` fixture at leverage ≥ 1.85 now sees the room bind, ≥ 2.25 is called (e.g. test_daily_budget.py:212 `_basis(net=8000, gross=20000)` = 2.5×): the implementer lists each failure as "fixture changed (intent kept)" or "expectation changed (a real B change)" for the lead. Version pins 7 → 8: test_budget_floor.py:139, test_sizing_coherence.py:609-614, test_u7_c3_wiring.py:290-292.

### C.18 docs/architecture.md (rides the code commit)
Replace the :370 row with: `| LEVERAGE_LIMIT_X | 2.25 | New-buy leverage limit (owner 2026-12-21, LeverageLimits B Q1). At or above it (inclusive; gross ÷ the budget's net-capital basis, leverage_limits.apply) no new-position size; under it every app-sized buy fits in the room 2.25 × basis − gross, shared with the day budget in daily_budget.allocate (the smaller binds; a tie names leverage). Sizes only. Replaced NEW_BUY_LEVERAGE_STOPGAP_X 3.0 (strict >). |`

## D. app.py hunks (lane A owns app.py; none is an A6 dock / Playbook hunk; claim before editing)
1. **11388-11414** Home 📐 caption: `decision_text(..., mask=st.session_state.get("_privacy", True))`; refresh the comment.
2. **12745-12754** and **30445-30450**: `today=_today_et()` into `buy_decision.research_view(...)`.
3. **22142-22220** Risk Analysis banner (U3): ratio `:.2f`; delete "Margin amplifies a drawdown against the capital you actually own."; `(st.warning if leverage_decision_text.holds_buys(cache, today) else st.info)(…)`; update the comment.
4. **51062** User Guide budget paragraph, append: `**Leverage limit (since <date>).** New buys also stay under your 2.25× account-leverage limit (gross holdings ÷ the budget's net capital): every surface sizes from the smaller of what's left of the day budget and the room under the limit. A size the leverage room cuts reads "Sized from the room left under your 2.25× leverage limit — n of m shares"; at or above 2.25× nothing is sized and every buy card reads "Not buying today: account leverage is …, at or above your 2.25× limit". The status line ends "· leverage X× of your 2.25× limit, $R of room under it". The Trade Journal BUY preview shows leverage after the buy; it never blocks a trade.`
5. **51409** User Guide leverage paragraph: "and above 3.0× account leverage it holds new-position sizes" → "and your 2.25× leverage limit caps new buys"; the stopgap sentences become: `🏠 Home's 📐 Leveraged line and the 🔗 Risk Analysis leverage banner state the limit's decision today: under 2.25× (measured on the budget's own basis, which the line names) buys aren't held for leverage and the line gives the room left under it; at or above it no new buy is sized; net capital at or below zero also holds every size; an unread budget says so. No trim for leverage today.`
6. Optional comment-only: 13897, 30550, 34619 ("3.0x leverage stopgap" → "leverage limit").
No hunk for the scorecard or the Trade Journal preview; no new session key; no `_SYNTH_SCHEMA_VER` bump; no new comparison against a constant in app.py.

## E. Docs commit (lead writes policy text)
requirements.md (rewrite G-38 under the same id; new F-373; F-329 "Superseded by F-373"), coordination-caches.md (`leverage_room` / `leverage_left`; `called_by` "leverage" = at or above `LEVERAGE_LIMIT_X`), user-manual.md (:117, :262, a `LEVERAGE_LIMIT_X` row near :356), bug-register (close CumulativeExposureCap; log-and-close LeverageBrokerGrossPostSyncBuy; log DivAddGapDollarsUnbudgeted after verifying its lines, the `REGIME_CASH_FLOOR_PCT` wording row (constants.py:123, regime_targets.py:42), PlanDownstreamLoggedGtUncharged L, CronBudgetGenerationGap L (cron gross from compute's ctx vs trades re-read strictly; leans tight); re-rate CashAsOfFrozenConnection: it now under-reads a live gate, C5 next), shipped-log, live-checks legs (Home 📐 line per state seen; Risk Analysis banner tone; a Trade Journal BUY preview, not confirmed, showing "after this buy"; Railway scan log ` leverage=… limit=2.25 lev_left=…`; the email status suffix), plan Status, CLAUDE.md (tripwire (i) and stopgap sentences, queue line), memory (close `project_leverage_stopgap_kept_3x`).

## F. Tests to write FIRST (basis $10,000 → L × basis $22,500; day budget 40% = $4,000; target `daily_budget.allocate` fed `leverage_limits.apply` output unless named)
1. **Limit boundary** (`leverage_limits.apply`): gross 22,500 → called (inclusive), `over_dollars` 0; 22,600 → called, `over_dollars` 100; 22,499.99 → ok, `leverage_room` 0.01; in `allocate`, price $100 with room 0.01 → `exhausted_by` "leverage_room"; gross 22,400 (room 100): f255 4 → 1 share partial `cut_by` "leverage" (1/4 = the floor, inclusive), f255 5 → `exhausted_by` "leverage_floor", `floor_shares` 1; gross 22,400.01 → room 99.99 → "leverage_room"; `shown_text`: 2.2496 not held → "2.2496" (never "2.25"), 2.25 held → "2.25", 2.2499999 held → prints ≥ 2.25, 2.24 → "2.24".
2. **Property** (seeded random loop over candidates, prices, f255 sizes, allocations, committed): when ok, `gross + used_alloc + committed + used_list <= 2.25 × basis + 1e-6`, and `used_logged + used_alloc + used_list <= max(budget, used_logged + used_alloc) + 1e-6`.
3. **A BUY logged today counts once in each room** (through `reconciled_basis`): gross includes it, cash record before it, `logged = buys_on_et_day`; also an emailed allocation for the same ticker then logged. Leverage room falls by it once (via gross), the day budget once (via `used_logged`).
4. **Late logs:** BUY and SELL traded Mon, logged Tue, cash record before and after the fill: gross / leverage equal a timely log; `buys_on_et_day(Tue)` excludes it; plus the weekend / Monday and DST 2027-03-14 / Mon 03-15 09:45 ET cases ported from test_leverage_stopgap_a2.py:348-392.
5. **Allocations** (`allocate`): an unlogged allocation consumes leverage room; once logged only through gross; a released one consumes nothing; a reserved allocation larger than the leverage left stays `BUDGET_RESERVED` at full size and leaves 0 for the rest; at the limit (called) the reserved size is withdrawn.
6. **Cron pass 2** (`headless_alert_engine._run_daily_budget`, monkeypatched `db` reads): logged {X: $100}; emailed X sized $1,000; leverage room $1,500; other Y at $1,000 × 1 → Y `exhausted_by` "leverage_room" (without `committed`, Y gets sized: fails at HEAD for the right reason).
7. **Broker source** (`effective_capital.reconciled_basis`): frame-bound basis plus a BUY certainly after the sync → in gross; an unknown-time BUY → added; an unknown-time SELL → not subtracted; a certain SELL → subtracted; a split-excluded and an unpriced ticker → rows skipped; an unreadable trade log → "unknown".
8. **Unpriced holding:** dropping a holding's price lowers `leverage_room` (G=200, C=−100, U=20 → room 25 vs 50), never raises it.
9. **Unread leverage → no sizes:** `gross_book` None / 0 / NaN; basis ≤ 0; broker source with `post_sync` None; an ok basis missing `leverage_room` into `allocate` → `budget_unknown` with `UNMEASURED_REASON`; `committed` NaN → unknown.
10. **App vs cron parity** (port A2 :628): `budget_view.postpass` and `_run_daily_budget` agree per ticker on HOT (≥ 2.25), at-room (2.20) and COOL books.
11. **Pins:** `BUDGET_SIZING_VERSION == SIZING_FORMULA_VERSION == 8`; `bv.rec_budget_state(sz) == cr._rec_budget_state(sz)` over every flag combination incl. `{budget_capped, budget_leverage_capped}` → "budget_leverage_capped"; `"budget_leverage_capped" in hold_reasons.BUDGET_CODES`; golden diff = version only.
12. **Golden-rule wording** (every state of `decision_text`, `leverage_banner_text`, `budget_note` leverage kinds, `leverage_status_suffix`, `buy_preview`, notify notes / banner): no "awareness", "Buy calls still show", "until leverage limits are set", "Resets tomorrow"; `mask=True` hides every `$` figure; no `**` in notify HTML; the limit appears as `limit_text(LEVERAGE_LIMIT_X)` (monkeypatch the constant to 2.5 and see the text follow).
13. **Fences:** `leverage_limits` imports none of `margin`, `leverage_giveback`, `daily_budget`, `hold_reasons`; it is in `_GATE_FILES` and `_GATE_MODULES`; the last line of `reconciled_basis` calls `leverage_limits.apply`; every production `allocate(` call site (budget_view :185, :972; headless :2608, :2624) is fed a `reconciled_basis` result (AST).
14. **Retirement:** no `NEW_BUY_LEVERAGE_STOPGAP_X` / `leverage_stopgap` in `stock_analyzer/*.py`, app.py, cron_runner.py or tests; the module file is gone; `check_constants_documented` passes.
15. **Research / Analysis** (`buy_decision.research_view`, `buy_size.research_gate`): Home cache ok with `leverage_left` 0 → held add amber "No add today — the room left under your 2.25× leverage limit is under one share"; a not-held plan row `exhausted_by` "leverage_room" → "Not a buy today — …leverage…", never "today's room left is less than one share"; cache None → grey; cache `day` = yesterday with `today` passed → grey "hasn't been built yet"; room > 0 → the gate returns None.
16. **Stays buy-side:** none of `exit_advisor`, `risk_advisor`, `sell_signal_trim`, `risk_off_session`, `fixed_trim_session`, `fixed_trim_pace`, `concentration_trim`, `beta_trim_size`, `act_sell_cover`, `tuneup_decision`, `standing_trim_settle`, `gate_ledger` imports `leverage_limits`; no leverage text output contains "sell" (case-insensitive); `allocate` never writes a ledger row.
17. **Measurements unchanged:** a trend-held day writes the same G-37 / G-37g rows (re-run the existing tests); B adds no `gate_suppressions` writer.
18. **Room tie / binding:** gross 18,500 (room exactly $4,000 = the day budget) with a cut candidate → `cut_by` "leverage"; leverage 1.50 → the day binds, no `cut_by`.
Moved later: tier boundaries and the C4 half of 9 / 17 → C4; frozen connection → C5; U7-Split → done in C1.

## G. Risks and coordination
- File crossings: notify.py and cron_runner.py are lane A's A5 claims (A5 not started; B-core goes first; tell lane A). buy_decision.py: A1 → B3 → A8; B-core slots before B3 (both lane B). Shared every-commit files: re-read right before the commit (test_pillar_ceiling.py, review-policy.md, register, shipped-log, live-checks, CLAUDE.md). app.py hunks in §D: claim from lane A.
- Group cap C5 plugs in as "group" in `_ROOM_TIE_ORDER` (recommended order leverage > group > day; the C5 planner's call), `cut_by` "group" / `exhausted_by` "group_room", rec code `budget_group_capped`, versions 8 → 9.
- Still fails open after B-core: CashAsOfFrozenConnection (C5 next); generation mismatches (cron ctx gross vs strict trades; app `_portfolio_value` vs the trades cache; both lean tight; disclosed rows); overrides and market falls still raise leverage (sell leg C, tripwire (ii); test 16 keeps B silent on sells).
- Two leverage figures on Home / Risk Analysis (`_leverage_cache` ratio vs B's basis) stay as batch 1d left them, each naming its basis; U3's 2 decimals removes the visible 2.3× vs 2.25× clash.
- Inclusive vs strict: HEAD was strict `>`; at exactly 2.25 B now holds (designed, test-pinned).
- Live verification is limited while the trend hold binds: the Home line, the banner tone, the Trade Journal preview and the cron log suffix are the legs.

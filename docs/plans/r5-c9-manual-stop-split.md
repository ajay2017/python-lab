# R5 C9 — ManualStopSplit (a manual stop set before a split reads in pre-split units)

**Status (2026-12-10):** SHIPPED. C9a+b read side `80375485` (Opus SHIP, 0 blocking); C9c write side (Opus SHIP, 0 blocking, two rounds; reviewer items carried from C9a+b included). Deviation from §2: `save_manual_stop` now nulls the two audit columns (a re-typed stop is in its own day's units; base can't move since set_at ≥ any through).

**Status (design):** DESIGNED 2026-12-09 (Opus `planner` claude-opus-5-5, read-only at HEAD `323d5221`, verdict PROCEED with one change to the plan's sketch: the read side is the fix, the Apply write only persists it). Owner answered 2026-12-09, both as recommended: **Q1 → adjust on read** with a visible line (not withhold); **Q2 → run the one-time DDL** (`docs/sql/manual-stops-split-adjusted.sql`) before C9c deploys; **the owner ran it 2026-12-09 (Success)**. C9-0 the same day: ANT (set 11-24) and TGT (set 11-30) have no Yahoo split after their set dates, so the bug is not live today. Nothing built. Parent plan: [r5-held-stops-splits.md](r5-held-stops-splits.md). Line numbers are from `323d5221`; app.py was moving a few lines under C4.

## 1. The bug and its reach

- Apply Adjustment (app.py ~7267-7323) writes only holdings Shares / Avg Cost and the SPLIT journal row. `db.save_manual_stop` is never called and `manual_stops.stop_price` is never rescaled anywhere.
- `held_stop.compose_with_manual` → `portfolio.manual_stop_wins` (portfolio.py:345, used :629-641) prefers a manual stop that is ≥ the auto stop. The auto stop is built from Yahoo's split-adjusted history, so after a 2:1 split the old manual stop always wins and the gap is ≤ 0: a false breach. With no auto stop, the raw manual stop is used anyway.
- Three load sites feed every surface:
  - **Home** app.py ~7071-7080: builds `port_df`, publishes `_manual_stops`, `_last_port_df`, `_port_df_enriched` → Summary, Signals, Risk, Portfolio Overview, the app's `exit_signals` write, the Brief's Act Today breach (the split flag withholds deterioration calls only, never breaches), Home stop notices, `young_holding_stop`, the memo signature term.
  - **Post-trade refresh** app.py ~3411-3418 (publish ~3460).
  - **Headless `_build_context`** headless_alert_engine.py ~175 → `plain_notes` ~301, `build_portfolio_df` ~321 → the 08:00 email and its never-withheld breach loop, scan exit box, intraday via `compute_morning_picks`, EOD, cron's `exit_signals` write (cron_runner ~1160).
- Readers of the published `_manual_stops`: the Analysis merge (`held_stop_wiring.analysis_manual_override`), the Brief card's manual-stop badge.
- `stop_breach_timing.breach_cause` compares the stop at the last close with Yahoo's adjusted close, so a pre-split manual stop reads CLOSE ("Sell all"); `breach_retime` inherits it.
- Not affected: the saved floor and the carry (auto stops only; they lapse and rebuild on adjusted closes). Not screened (diagnostics): scripts/held_stop_dryrun.py, scripts/exit_ladder_replay.py.
- Siblings found: (i) Apply's "SPLIT history row was not saved" `st.warning` and its `st.success` are both followed by `st.rerun()`, so neither is ever seen; fix in C9c. (ii) `split_detector` labels the ratio `int(round(ratio))`, so 3:2 shows "2:1" (display); fix in C9a.

## 2. The fix

### Read side (C9a + C9b) — adjust on read with a visible line (Q1 option A)

- `base` = the ET date of `set_at`, or `split_adjusted_through` when that is ≥ it. Every Yahoo split with `base < ex-date ≤ today_et` counts. Read price = floor-to-the-cent of `stop_price` ÷ the product of the counted ratios. The ex-date is inclusive on the post-split side (a stop set on the ex-date is not adjusted), matching C4's SPLIT-row rule.
- Why adjust and not withhold: compose uses a manual stop only when ≥ the auto stop, so the adjusted stop is never looser than "withhold → auto stop"; it hides strictly fewer breaches. Its only extra false-breach exposure is a too-small Yahoo ratio, which makes the auto stop wrong too.
- New pure module `stock_analyzer/manual_stop_split.py` (add to `_GATE_FILES` + review-policy line): `adjustment(row, splits, today)`, `screen(manual_stops, splits_by_ticker, today) -> {"stops", "adjusted", "unchecked"}`, `home_markdown(row)` (through `md_dollars`), `plain_line(row)`, `unchecked_line(row)`, `write_values(row)`. Never raises. It uses a shared `split_detector.splits_after(splits, after_date, today)` so C4's rule and this one can't drift.
- A failed split read (`fetch_splits_or_none` → None), or an unreadable `set_at`, puts the row in `unchecked`: the stop is used as saved and a warning line shows — never shown as clean. None in → None out; {} → {}.
- Wiring (C9b): both app.py load sites screen right after the None check, before `build_portfolio_df`, the publish and the signature term. The split series comes through an `st.cache_data` wrapper keyed (ticker, since, today_et) that raises on failure (None never cached; no new session key). Home renders adjusted rows (info) and unchecked rows (warning) after the stop notices. Headless screens right after its load, before `plain_notes` and `build_portfolio_df`, and adds the lines to `errors` the way held-stop notes are added (lane stays green). Fetch splits only for tickers with a manual stop; an exception on one ticker marks only that ticker unchecked.
- Keep both inline `load_manual_stops_or_none` calls and both publish strings (tests/test_manual_stops_unreadable.py pins them).

### Write side (C9c) — Apply + a Save button (needs Q2)

- DDL file `docs/sql/manual-stops-split-adjusted.sql`, run before C9c deploys:
  ```sql
  alter table public.manual_stops
    add column if not exists split_adjusted_through date,
    add column if not exists split_adjusted_from numeric
      check (split_adjusted_from is null or split_adjusted_from > 0);
  comment on column public.manual_stops.split_adjusted_through is
    'ET ex-date of the latest split stop_price was adjusted for; units are as of the later of this and set_at''s ET date.';
  comment on column public.manual_stops.split_adjusted_from is 'stop_price before the latest split adjustment (audit).';
  notify pgrst, 'reload schema';
  ```
  RLS unchanged (the FOR ALL TO service_role policy covers new columns). Update db.py's DDL docstring.
- db.py: `load_manual_stops_or_none` (selects `*`, so it works before the DDL) adds `split_adjusted_through` (date, or None when malformed — never fails the load) and `split_adjusted_from`. New `adjust_manual_stop_for_split(ticker, expected_price, new_price, adjusted_through) -> True | False | None`: compare-and-set `.update(...).eq("ticker").eq("stop_price", expected)`, leaves `set_at` / `note` / `source_action` alone; False = changed or cleared since read; None = write failed / no DB / read-only viewer; never raises, never `st.error`. `save_manual_stop` unchanged; "was $X" shows only while `split_adjusted_through` ≥ the ET date of `set_at`.
- Apply: holdings write, SPLIT row (unchanged), then the compare-and-set if this run's screen shows an adjusted row for the ticker. Every outcome goes to a `_split_apply_flash` (the `_aims_flash` pattern) rendered at the top of the split section, which also carries the two messages `st.rerun()` was eating. Not atomic on purpose: the read side keeps every surface right whichever write fails, and the failure is shown.
- Save button on the Home notice row, same compare-and-set; covers a split with no Apply (broker rebaseline, dismissed flag); disabled for the read-only viewer.

## 3. Time-context matrix (each row a test)

| Case | Result |
|---|---|
| Stop set Fri, ex-date Mon | Mon 08:00 email divides (if Yahoo lists the split) and writes a line; no Apply needed |
| Ex-date the day after a holiday, stop set on the holiday | Counted |
| Stop set Sat | Counted |
| Stop set D-1 23:30 ET (UTC date D) | Counted |
| Stop set D 00:30 ET | Not counted |
| `set_at` on DST-start 2027-03-14 / DST-end 2026-11-01 | ET via the tz database |
| Stop set on the ex-date | Post-split, not adjusted (residual: typed in pre-split units before the open on D) |
| Apply on D before the open | Counts the D split; through = D; later reads count nothing |
| Apply D+3 across a weekend | Same |
| Owner re-sets the stop after D, then Applies | Ratio 1, no write |
| Split dated after today in the list | Ignored |
| Yahoo lists the split late, prices already post-split | Pre-existing; affects the auto stop too (residual) |

Also: two splits with the stop set between them (divided by the later only); reverse split (multiplies); 3:2 with floor rounding; idempotence (read → Save → read; re-Apply); holdings ratio ≠ stop ratio; None / {} pass-through; split read None → unchecked; one ticker raising → only it unchecked; malformed `split_adjusted_through` → None; property tests (forward split ⇒ read < saved; never above saved ÷ ratio); `breach_cause` with the adjusted stop + original `set_at` → CLOSE / INTRADAY correct; headless context carries the adjusted stop into `port_df` "Stop", the breach loop and the email line; AST pins at both ends of every load site; compare-and-set True / False / None / read-only; the Apply flash survives `st.rerun`; loader with and without the new columns.

## 4. Residuals (name them in the commit)

A stop typed in pre-split units before the open on the ex-date. A phantom or wrong Yahoo split cuts the stop (visible line; the auto stop still applies). A failed split read before the stop is saved adjusted can still give a false breach that day, with a warning. Yahoo listing the split late. Past `exit_signals` rows and journal text are not rescaled. Behaviour change: after a reverse split, a manual stop that was "not in use" can become the stop in force (correct).

## 5. Build order

- **C9-0 (lead, read-only):** for each `manual_stops` row, check Yahoo splits after the ET date of `set_at`. Any hit → the bug is live today; C9a+b move to the front.
- **C9a+b** after C4 lands (same headless `_build_context`, same app.py split block; reuses C4's helper — if C4 lands without `splits_after` / `fetch_splits_or_none`, C9a adds them). One reviewer pass (db.py, headless_alert_engine.py, split_detector.py, the new module are gate files).
- **C9c** after Q2 is answered and the DDL is run; its own reviewer pass.
- No `_SYNTH_SCHEMA_VER`, `CARRY_SIG_VERSION` or `policy_sig` bump; no constants.
- Docs: requirements (manual-stop and split F-IDs), architecture known behaviours, User Guide split and stop paragraphs, coordination-caches (`_manual_stops` becomes the split-screened view), review-policy, bug-register (close ManualStopSplit; log the ratio-label and lost-warning siblings fixed), db.py DDL docstring, this Status line, shipped-log, CLAUDE.md queue line.

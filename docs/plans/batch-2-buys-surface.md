# Batch 2: buys that never surface (the rest after `e53c4d10`)

**Status:** 2026-12-27: **C2g BUILT** (`c23f266c`, F-392; Build = implementer; Opus SHIP, 0 blocking + confirming round; lead change vs item 7: the empty-scan wording is a pure decision, `scan_coverage.empty_scan_line`, because "the price download failed" is true only on `download_failed`; ScanDropUnnamed closed; siblings HomeScanSavesSubsetCache, RankingsScanDropSilent, CronEmptyScanCauseGuess logged L). **Batch 2 complete.** 2026-12-25: **C2e BUILT** (`fd032bd8`, F-386; Opus SHIP, 0 blocking + confirming round; lead call accepted in review: no Sankey on the trend-hold path; GrowNotRankedVsWatchlist logged and fixed in the same commit: the Grow line reads "no Grow Today pick from these today"). **C2f BUILT** (`e829d21b`, A7 lane A; GrowHeldListResiduals closed; render-only, review skipped as planned). Next: C2g. 2026-12-20 (late): **C2a–C2d BUILT** (`499f4900` C2a+C2b, `3e313d12` C2d, `53e3dced` C2c; each Opus SHIP, 0 blocking, after FIX-FIRST rounds: C2a+C2b the constants row; C2c twice, Grow all_ranked over unread universe names and all_ranked over nothing compared). Next: C2f, C2e, then C2g, all app.py, after batches 1e and the 1b first trio (Q9). Earlier: **DESIGNED.** Opus planner (`claude-opus-5-5`) gave PROCEED WITH CHANGES, read-only at `fb7be88f`. The lead spot-checked these claims, all at HEAD:
- `finnhub_provider.quote_or_none` keeps `t` (providers/finnhub_provider.py:118-140), and `data.fetch_finnhub_quote_or_none` is at data.py:134.
- `headless_alert_engine.py:1330` passes `movers=[]`.
- `_render_grow_today`'s trend branch returns right after `_render_grow_pacing_disclosures`, before the reach line and the "⚠️ Breakout movers not checked" caption (app.py ~13687-13745 at HEAD).
- scanner.py ~255 `if result:` silently drops a name `_quick_score` can't score.
- The cron scan calls `scan_sectors` on the sector universe only (cron_runner.py ~3110-3131).
- ticker_liveness.py ~281 counts a suspect alive on any price.

**Owner 2026-12-20 (~21:30 ET): Q1-Q9 all as recommended; build C2a-C2d now** (non-app.py, beside C4). `ROSTER_STALE_MAX_SESSIONS = 5` added to constants.py by the lead (ships with the first of C2b / C2d to commit; its architecture.md row waits for C4's staged docs to land). C2e-C2g wait for 1e and the 1b trio. The app.py line numbers are at `fb7be88f`; group cap C4 and batches 1e / 1b shift them, so re-check them all at build.

Register rows: ScanDropUnnamed (M · buy), MoversPartial (M · buy), GrowHeldListResiduals (M · buy), LivenessMissesDelisted sweep leg (L · failed-read), and ScanSectorsNoStaleRule (sibling, from the `e53c4d10` body). RosterRefreshDue Tier A shipped 2026-12-20. The producer side, C1 `e53c4d10`, shipped too: `scan_sectors` attrs `requested` / `unread`, and `scan_movers_checked` attrs `requested` / `read` / `unread` / `stale`.

Golden rule: every new line states a call ("no momentum call on these", "no buy decision on these today" (Grow wording since C2e: "no Grow Today pick from these today", GrowNotRankedVsWatchlist)), never a bare disclaimer.

## Where the planner differs from the brief

1. **A frame with no attrs names its missing names.** This covers cron `to_json` frames and hydrated caches. The expected set minus the ranked set names every missing name; attrs only add the reason ("this saved scan doesn't record why" when there are none). This is stronger than "couldn't tell".
2. **The sector scan does not reuse the movers stale rule (one session behind).** At 09:45, a name lagging one session would drop out of the momentum ranking, and that loses a buy. It uses an N-session rule shared with the liveness sweep instead.
3. **The liveness sweep takes the price's own date from the sources that keep it.** `fetch_live_prices` drops the date on both providers. The sweep uses `data.fetch_finnhub_quote_or_none` (keeps `t`) plus a per-ticker Yahoo history for each suspect.
4. **Leg (b) of GrowHeldListResiduals does not count only the named names in `_grow_shown`.** That would push gate-checked names into "Momentum leads — not checked today", so a checked name would read as unchecked.
5. **The movers and scan coverage lines also draw on the trend-hold path.** Today a movers download that fails outright is silent on every trend-hold day, and those greyed lists are what the owner overrides from.

## Owner questions (recommendation first)

- **Q1. Build ScanSectorsNoStaleRule here?** **Yes, chunk C2b.** A name more than N sessions behind the batch reference leaves the ranking and is listed "not trading since <date>, no momentum call". It is a ranking input, so it gets an Opus review. No dead name is known today, so deferring is safe too.
- **Q2. N (new policy constant).** **`ROSTER_STALE_MAX_SESSIONS = 5`**, shared by the sector-scan stale rule and the liveness sweep. It matches the sweep's `period="5d"` window. The test is strict: stale / dead = `trading_sessions_between(as_of, ref) > N`.
- **Q3. Movers coverage floor.** **No floor in what the page states.** Any shortfall shows "checked X of Y; no call on the rest", with the stale / unread counts. The only floor is cache plumbing: a read under 90% coverage is cached 5 minutes instead of 30. It lives in the new pure module (the `_SCAN_REHYDRATE_TTL_S` precedent), not constants.py. The alternative, a policy floor below which the lane reads "not checked", throws away a mover found among the names that were read.
- **Q4. Persist the read record in `scanner_cache`?** **No.** Change 1 already names every missing name on a cold load. Persisting would mean a `db.py` write-path change plus a format change, and an old loader would read the scan as failed during the deploy window.
- **Q5. Capped held lists.** **Every name in every held block:** the first K stay visible, and the rest go in a collapsed "…and N more" expander with the same row format.
- **Q6. Cron gaps found.** **Log them as rows for batch 3 (cron vs app parity); don't build them here.** New rows:
  - CronScanUnreadUnnamed (M · buy): the 09:45 scan names no unread tickers, and it has no watchlist extras.
  - CronNoMovers (M · buy): `movers=[]`, so emailed picks never include a mover, and the email doesn't say so.
  - RankingsUnreadAsNotInUniverse (L): an unread held name reads "—", the same as "not in the universe" (ranking.py:58-78 via app.py ~28479).
- **Q7. A liveness check that can't run emails "no verdict".** **Yes.** This covers an escalation failure (today it logs "liveness clean") and a price with no date. Expect an occasional extra Saturday email.
- **Q8. New `stock_analyzer/scan_coverage.py` in `_GATE_FILES`?** **Yes** (the `sector_coverage.py` / `young_coverage.py` precedent), with a review-policy line in the same commit.
- **Q9. Timing of the app.py chunks.** **Keep the agreed order:** after 1e and the 1b first trio, with C2f first, because it bites under the trend hold today. The Scanner chunk C2g goes after 1b C3c, which rewrites that page.

## Chunks

The non-app.py chunks C2a-C2d can build now: no file is shared with C4 or 1e. Build them serially among themselves, and never run pytest at the same time as another session.

1. **C2a `fix(scan)`: producer attrs in `scan_sectors`.** Mechanical; implementer; no review (scanner.py is not a gate file, and nothing reads the attrs yet). Files: `stock_analyzer/scanner.py` (`scan_sectors` ~156-293) and tests.
   - New attrs `requested_tickers` (the de-duplicated request list, in order) and `unscored` (read but `_quick_score` returned None, i.e. under 30 bars).
   - Set on every return path, including `download_failed` (with `unscored` = []).
   - Ride-along: MoversTestsRealClock (tests/test_scanner.py ~478-530, 723, 733: pass a fixed `now_et`).
   - Note for 1b C3c: `scanner.relabel(df)` inside `_set_scanner_results` must keep `df.attrs` (a test there or here).
2. **C2b `fix(scan)`: sector-scan stale rule (only if Q1 = yes).** Decision-bearing; lead spec; Opus review. Files: `scanner.py`, `constants.py` (Q2), the `docs/architecture.md` constants row, tests.
   - Reference = the newest last-bar date in the batch (Close-only valid rows), capped at `session_label.price_move_session(now_et)[1]`.
   - Stale = `data.trading_sessions_between(last_bar, ref) > ROSTER_STALE_MAX_SESSIONS` and last_bar < ref. Stale names go to attrs `stale` with their last-bar dates and leave the ranking.
   - Injectable `now_et`.
3. **C2c `feat(scan)`: new pure `stock_analyzer/scan_coverage.py`.** Decision-bearing; Opus review with C2e; `_GATE_FILES` (Q8).
   - `read_record(df)` → dict | None (None when there's no frame or no attrs).
   - `sector_view(df, *, universe_all, watchlist, held, surface)`:
     - Expected = `requested_tickers`, else `universe_all`. Not ranked = expected minus ranked, in order.
     - Reasons: couldn't be read / too little price history to score / not trading since <date> / not in this scan / this saved scan doesn't record why.
     - Tags: watchlist first, then held.
     - Grow leaves held names out (adds read held bundles).
     - The Scanner also names watchlist-only names absent from a cron frame: "not in this scan (the morning scan reads the sector list; 🔍 Scan Now adds your watchlist)".
     - Returns `{state: all_ranked | some_not_ranked, not_ranked, line}`. The line says "no momentum call on these" (Scanner) or "no buy decision on these today" (Grow wording since C2e: "no Grow Today pick from these today", GrowNotRankedVsWatchlist) (Grow).
   - `movers_view(movers_checked, coverage)`:
     - Partial: "Breakout movers: none (or N) of the X discovery names read cleared +{MOVER_MIN_DAY_GAIN_PCT}% {when}; Y weren't read (S behind today's bar, U not returned), no call on those; the next Brief refresh re-reads them (🔄 Refresh Signals at once)."
     - `False` keeps today's "not checked" text.
     - True with coverage None (older memo) doesn't count discovery as screened, and says the count wasn't recorded.
     - No time promises.
   - `funnel_reach(scan_df, universe_all, watchlist, movers_coverage, movers_checked)` counts what was read, never what was requested:
     - Tracked = frame ∩ universe, plus `unscored`.
     - Watchlist-only = frame ∩ (watchlist − universe).
     - Discovery = `coverage["read"]`.
     - Screened ≥ finalists, or there is no Sankey.
     - Replaces app.py ~13711-13755, where `_disc_extra_n` excludes only tracked names while the scan excluded tracked + held + watchlist, and `_wl_extra_n` counts watchlist-only names as screened on cron frames that never requested them.
   - `grow_paths_show(entry_hold)`: True on a buying day and on a trend / trend_unread hold; False on bear, scan-hold and market-unread holds.
   - `movers_cache_long(attrs)`: the Q3 plumbing knob.
4. **C2d `fix(liveness)`: LivenessMissesDelisted sweep leg.** Decision-bearing; Opus review. Files: `ticker_liveness.py`, `notify.py` (`render_liveness_email` ~2339), `cron_runner.py` (`_send_liveness` ~5030), `constants.py` (shared N), tests.
   - New DI `fetch_dated(tickers)` → `{t: {price, as_of, source}}`, or None when every leg raised:
     - Finnhub `fetch_finnhub_quote_or_none` per suspect; as_of = the **ET** date of `t` (UTC epoch seconds; missing or 0 → None).
     - Then a per-ticker `yf.Ticker(t).history(period="1mo")` for the rest; as_of = the last valid Close date. This is not a new `yf.download` site, so the YfBatchDropsTicker population is untouched.
     - All of it stays under `_SWEEP_ESCALATION_CAP_SEC`.
   - Verdicts:
     - as_of within N sessions of `price_move_session(now)[1]` → alive.
     - More than N sessions behind → dead, with `last_price_date`.
     - No price → dead.
     - Price with no date → `unconfirmed`.
     - Layer None → every suspect `unconfirmed`.
   - `_send_liveness` gains `or bool(_sweep.get("unconfirmed"))`. The email states "kept in the roster, no dead call: couldn't date / couldn't check" and shows a dead name's last price date.
5. **C2e `feat(brief)`: Grow Today movers and scan coverage wiring (MoversPartial C2 + ScanDropUnnamed, Grow leg).** Opus review with C2c. app.py only, after 1e and the 1b trio.
   - Publish `st.session_state["_movers_coverage"] = scan_coverage.read_record(_movers_df)` (None on failure) where `_movers_checked` is set. Memo it and restore it with `.get`.
   - In `_scan_movers_ok`, raise `PartialMoversRead(frame)` when `not movers_cache_long(frame.attrs)`. `_cached_scan_movers` catches it and returns the frame, so a partial read is kept 5 minutes and a full read 30.
   - New `_render_grow_scan_coverage(grow)` on the buying path (replacing the reach counts and the "not checked" caption) and on the trend path before `_render_grow_pacing_disclosures`. Read via `get_or_offline`.
   - From the C2c round-3 review: `sector_view` `no_scan` covers three cases (no frame; nothing comparable, e.g. an unreadable universe; a Grow view whose every expected name is held). Branch on `line` for what to draw; never draw a "couldn't check" disclosure from `state == "no_scan"` alone: key it on the frame being absent or on `has_record`.
   - From the C2c review (note 7), wiring rules: gate BOTH the reach caption and the Sankey on `grow_paths_show` (today the app suppresses both on a scan hold; `funnel_reach` doesn't know about scan holds); pass `n_movers=len(<full movers frame>)`, not the `MOVER_SHORTLIST_SIZE` head; set `when` from the session phase; pass `finalists` / `picks` (missing finalists = no Sankey + the "run Refresh Signals" caption). Expected changes vs today: on a Home-scan frame the tracked and watchlist-only counts are unchanged, discovery drops by the held + watchlist overlap (`_mv_exclude` already excludes them, `_disc_extra_n` didn't); on a cron frame watchlist-only becomes 0. C2g renders `not_ranked` rows from the UNFILTERED frame (boolean indexing keeps attrs but the filtered-out names would read "doesn't record why").
   - Also (C2d review finding 8): the 🩺 System Trust caption (app.py ~44511-44514 at `fb7be88f`) still says the liveness sweep "emails you only if it finds a dead ticker, or if too much of the batch failed"; since C2d it also emails on names kept with no dead call, and "dead" includes a last price more than `ROSTER_STALE_MAX_SESSIONS` sessions old. Reword it here (and any User Guide / requirements text that describes the sweep).
   - docs/coordination-caches.md entry. It is not registered in `coord_freshness` (the `_movers_checked` precedent: Home-only, same build as the picks).
6. **C2f `fix(brief)`: GrowHeldListResiduals.** Render-only; implementer; review skippable; a live screenshot leg. app.py, plus a tiny pure `held_list_view.split(items, cap)` (or in scan_coverage). First of the app.py chunks, after the 1b trio.
   - Leg (a): move the composite_unavailable banner (~13830-13895, Retry key `_db_grow_retry_comp`) into a helper and call it on the trend path too. The paths are exclusive, so the key never repeats.
   - Leg (b): convert each capped block to "first K + collapsed expander with the rest", with unique keys:
     - No "more" note today: cooldown `[:4]` ~13040, deterioration `[:4]` ~13067, single-name `[:3]` ~13092, cluster `[:4]` ~13157, pair `[:4]` ~13200, sector `[:4]` ~13261, risk-advisor `[:3]` ~13335.
     - A count only: `_bg_items` ~13295/13311, macro ~13369/13375, ETF ~13409, news_skipped ~13487, earnings_waiting ~13522.
     - Capped at 15: comp_skipped ~13437-13442.
     - "(+N more)": comp_unavail ~13848 / ~13868.
7. **C2g `fix(scanner)`: the Scanner page line (ScanDropUnnamed C2, Scanner leg).** Display; review folded into 1b C3c's Scanner review if built adjacent. app.py, after 1b C3c.
   - Under "All Results" (~30220), render `sector_view(st.session_state.scanner_results, surface="scanner")` from the unfiltered frame.
   - Reword ~11644 and ~29655 to state the call: "No momentum ranking this run: the price download failed, nothing was read; … retries."
8. **Docs (lead):**
   - requirements.md: new F-IDs for the Grow coverage line and the Scanner "not ranked" line; update the liveness F-ID.
   - architecture.md: the constant row.
   - coordination-caches.md (C2e) and the User Guide.
   - The register (close rows; the Q6 rows), shipped-log, the CLAUDE.md queue line, review-policy.md (Q8).

## Sibling sites of "a name that wasn't read reads as screened" (HEAD)

- **Fixed here:**
  - scanner.py:240-256 (unread) and :255 (unscored).
  - `scan_sectors` stale (C2b).
  - app.py ~13711-13755 (funnel counts), ~13743 (trend path silent), ~13830-13895 (composite unavailable on the trend path), and the 15 capped blocks.
  - ticker_liveness.py:256-284 with cron_runner.py ~5030 (escalation offline reads clean).
- **Already handled:**
  - Watchlist page `_wl_skipped` (app.py ~34416).
  - Cron Watchlist `entries_unchecked` (headless_alert_engine.py ~1640+).
  - `unevaluated_leads` "not checked today" (daily_briefing.py:1423).
  - Sector-fund partial reads (F-353).
- **New rows (Q6):** CronScanUnreadUnnamed, CronNoMovers, RankingsUnreadAsNotInUniverse.
- **Existing rows, unchanged:** LaggingLastBar (waits for the 01-08 read), MoversNextDayEdge.

## Risks

- **attrs are fragile (pandas 2.3.3).** Boolean indexing, `relabel`, `to_json` and `concat` can drop them. Every consumer goes through `read_record`, and missing attrs mean "reason not recorded", never "all read".
- **A halt longer than N sessions reads as dead in the liveness sweep.** The cost is one "curation needed" email; nothing is removed automatically.
- **Finnhub `t` is UTC epoch seconds.** Convert to the ET date, or a Friday 20:00 ET print reads as Saturday.
- **1b C3c edits scanner.py (`momentum_label`, `relabel`) after C2a / C2b.** It must keep the attrs (pin with a test).

## Tests the build must include

- **scan_coverage:**
  - A frame with attrs.
  - The same frame after `to_json(orient="split")` → `read_json`: every missing name named with "doesn't record why", never `all_ranked` while names are missing.
  - The universe edited after the scan; a watchlist name added after; a cron frame with watchlist-only names (Scanner names them, Grow omits them); held names left out on Grow.
  - attrs survive pickle and `relabel`.
- **movers_view / funnel_reach:**
  - read == requested → no line.
  - stale > 0 → counts.
  - `False` → the not-checked text.
  - True + coverage None → discovery not counted.
  - screened ≥ finalists, or no Sankey.
  - `movers_cache_long` exactly at and just below 90%.
- **Stale and liveness date rules (time-context matrix):**
  - Saturday visit (ref = Friday); 2026-12-25 (ref = 12-24); Thanksgiving skip.
  - DST Sunday 2027-03-14 and the Monday 03-15 open.
  - 16:30 ET (ref = today).
  - 09:00 ET with a phantom row dated today (the cap keeps the others not stale).
  - Exactly N behind (kept) vs N+1 (stale / dead).
  - A KRX-style later bar doesn't move the reference.
- **Liveness:**
  - ROKU shape: Finnhub c > 0 with `t` 2026-11-06 on a 2026-12-12 run → dead, with its date.
  - `t` Friday 20:00 ET (Saturday UTC) → Friday.
  - `t` missing → unconfirmed.
  - Both legs raise → all unconfirmed and `_send_liveness` true.
  - The existing threshold-conclusive tests still pass.
- **app.py wiring (AST, pinning both ends):**
  - The trend branch of `_render_grow_today`, before its `return`, calls the coverage helper and the composite-unavailable helper; the buying path too.
  - No bare `[:N]` slice in `_render_grow_held_lists` or the composite banner outside `held_list_view.split`.
  - The `split` invariant: shown ∪ rest == input, order kept.
  - `_movers_coverage` is published, memoized and restored with `.get`.

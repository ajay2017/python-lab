# Register staleness triage, 2026-12-10

**What this is:** a check of every open row in `docs/bug-register.md` batches R6, R7, R8, R10, the unbatched rows, and the rows whose status cell mixed "Open" with a later "FIXED", against the code at `d01423de`. The question per row was only: does the defect still exist? No re-ranking, no new bugs, no fix design. R9 (dormant behind the S&P 500 trend hold) and the 27 rows waiting on a date were not checked.

**Why:** owner, 2026-12-10, after R3–R5 shipped: are the pending rows still worth fixing, or were some fixed along the way?

**How:** 7 read-only Sonnet agents, one per group, with one brief (verdicts LIVE / FIXED / OBSOLETE / PARTLY / UNSURE; a FIXED needs the fixing commit and the current code). The lead re-checked every FIXED claim (the commit exists, touches the cited file, and the fix is present at HEAD) before any row closed.

**Trust level:** closures and the fixed legs of partly fixed rows are lead-verified. LIVE verdicts and their file:line are agent-reported: use them as a starting point and re-read the code before building.

## Result

| Group | Rows | Live | Partly fixed | Fixed | Unsure |
|---|---|---|---|---|---|
| R6 history rows (+ TJDate) | 16 | 11 | 4 | 0 | 0 |
| R7 failed reads | 25 | 22 | 2 | 0 | 0 |
| R8 risk / regime wording | 16 | 16 | 0 | 0 | 0 |
| R10 wording / tidy | 28 | 27 | 0 | 0 | 1 (SumPx) |
| Unbatched | 17 | 12 | 1 (DQ-C7) | 2 | 1 (AfterHoursQuoteBreach) |
| Mixed "Open" + "FIXED" status | 42 | 0 | 7 | 35 | 0 |

- 38 rows closed in the register's "Closed 2026-12-10" section (the 37 fixed rows plus RegimeDisplayTidy, whose last leg was watch-only with nothing seen).
- 13 partly fixed rows got a "Triage 2026-12-10" note in their status cell naming what is still open.
- No row in R6, R7, R8 or R10 was fixed along the way: the recent batches fixed what they targeted.
- The two UNSURE rows went to `docs/live-checks.md` as condition-bound legs.

**Per-group evidence below is agent output, verbatim.**


---

## Group: R6 staleness triage (HEAD d01423de, read-only)

### RecEventsBetaTrimFraction — LIVE
- `stock_analyzer/rec_events_capture.py:287`: `tf = 0.50   # trim fraction not yet the sized trim (BetaTrimOvershoot); register R6 RecEventsBetaTrimFraction`
- `:297` `trim_dollar = round(trim_row["market_value"] * tf)`; `:288-296` new_beta predicted from `tw * tf`; both go to the row at `:307-308` (`metric_predicted_after`, `rec_dollars`).
- The card sizes at the smaller of `BETA_TRIM_MAX_FRACTION` (constants.py:17, 0.50) and the target-reaching whole-share sale (`risk_advisor.py:345-405`, `_beta_trim_shares`); the capture does not read either. The pick alignment (R4 C1, a43582e7) is in place (`:276-281`), the fraction is not.
- Remaining open: replace the fixed 0.50 with the card's sized fraction / shares (carry `trim_shares` / the sized `_tf` from the card or recompute with the same rule).

### ExitSignalsDepthOnlyRs — LIVE
- Source of the made-up value: `stock_analyzer/exit_advisor.py:365-369` ("Unknown → 0 (not negative)"): `rel_strength = ((name_ret - spy_ret) * 100.0) if (name_ret is not None and spy_ret is not None) else 0.0`; returned at `:396` as `round(rel_strength, 1)`.
- Cron write path: `cron_runner.py:1131-1143` copies `d.get("rel_strength")` straight into the row; RISK_OFF rows `:1144-1153`. No `depth_only` / `deterioration_basis` check anywhere in that block (grep of cron_runner for `depth_only` hits only lines 1078, 946, 1032, none in the capture).
- App write path: `app.py:9358-9368` (`"rel_strength": _es_item.get("rel_strength")`) and `:9379-9389` (WATCH); no `depth_only` check (app.py only reads `deterioration_basis` at 8167-8242 for display / memo).
- Upsert: `db.py:4643 save_exit_signals_batch` coalesces only a None over an existing non-None (`:4665-4675`), so a 0.0 from a depth-only build is a non-null value and overwrites a full-basis value (last-non-null wins). Row's overwrite claim holds.
- Line refs in row have drifted (app ~8967-9014 -> 9322-9392; cron ~867-880 -> 1126-1183). Sibling daily_briefing caption (~2246/~2602) not re-checked.
- Remaining open: whole fix (rel_strength None on depth_only in both captures; reviewer, DB write).

### LedgerPricelessSell — LIVE
- `stock_analyzer/tax_report.py:148`: `sell_price = _opt(r.get("price")) or 0.0`; `:155` `proceeds = matched * sell_price`; `:156-160` a cost-known lot then gets `gain = proceeds - cost` (a full loss). No `proceeds_known` flag (grep: no hits); `unknown_gain` (`:213`) only counts `term == "Unknown"` (cost-unknown lots, `:161-162`).
- Not a DB write: read path for the tax report. No commit since c8873ff5/13ee8d0d/83c82bcc touched it.
- Remaining open: proceeds_known flag + unknown_gain routing; the "does any journal SELL have NULL price" check needs a DB query (not doable here).

### ExitSignalFlicker — LIVE (the decided capture does not exist at HEAD)
- Step (1) additive per-build capture / `last_seen_at`: grep `last_seen_at` across *.py and *.sql returns nothing. `exit_signals` DDL (docs/architecture.md:1518-1531) has only `surfaced_at TIMESTAMPTZ DEFAULT NOW()` and `UNIQUE (ticker, signal_date, signal_type)`; writers `cron_runner.py:1177` and `app.py:9392` both go through `db.save_exit_signals_batch` (`db.py:4643`), an upsert that records no tier-going-away and no per-build time/price/source.
- Step (2) read-only script splitting by `surfaced_at` (before/after 09:30 ET): none. `scripts/` has only `deterioration_flicker_scan.py` (a3a13652, older Phase 0.5 day-to-day flicker via `score_history`; grep for `surfaced_at` in it: none), `exit_early_cost_analysis.py`, `exit_ladder_replay.py`.
- Step (3) written decision rule: not checked beyond the above (a doc item).
- No commit since the 12-09 decision touches exit_signals (git log since 12-09 shows only R5 stop/split commits and docs).
- Remaining open: all three steps.

### Batch5aTidy — LIVE (all four code legs; (5)/(6) are not defects)
- (1) `cron_runner.py:3816` `ev = _ta.bundle_evidence(held_data.get(ticker, {}))`, then `build_review_inputs` at `:3844`; no `evidence_is_empty` guard in cron_runner (grep: the only non-test caller is `app.py:50456`, the app's on-demand path).
- (2) `stock_analyzer/thesis_advisor.py:808` `return isinstance(leg, dict) and any(v is not None for v in leg.values())`: a float NaN counts as data.
- (3) `stock_analyzer/intelligence_report.py:413-416`: "You acted on {n_acted} and did not act on {n_missed}; {n_open} still open ...; {n_unk} not judged." No withdrawn. (The COUNT DISCIPLINE line at `:422-426` does carry `withdrawn the same day`.)
- (4) `tests/test_batch5a.py` ~`:315` sum assertion is on `package[...]` of `_pkg(...)` fixture; grep for `build_month` in tests/ shows no test pinning `build_month(...)["counts"]` (only monkeypatch uses in test_cron_debrief_monthly_date_anchor.py).
- (5) harmless by the row's own words; (6) by spec. Not defects.
- Remaining open: (1) is the class fix; (2)(3)(4) small.

### HoldDup — PARTLY (both named triggers fixed; the residual in the row is still live)
- FIXED legs: entry trigger: D0 hard block exists, `stock_analyzer/trade_confirm.py:186-193` (`hard.append({"kind": KIND_BROKER_TXN ...})` when the staged `broker_txn_id` is already on a journal row). Source trigger: strict cron read `cron_runner.py:5081-5090` (`existing_trades = db.load_trades_or_none()`, skip on None) and `db.close_linked_pending_imports` (`db.py:7377`, called `cron_runner.py:5129`), commit 72c0c7c2 "fix(broker): date broker fills in ET and close linked pending imports".
- LIVE leg: `db.py:2348-2352` `save_trade` still returns `True` on a `broker_txn_id` unique violation without inserting; the confirm handlers still apply holdings on `_ps_saved` / `_pb_saved` (`app.py:34688-34700`, `34917-34921` onward). No distinct "already present" result. The row's own Third trigger (twin backfilled between staging and Confirm) is therefore still reachable if unlikely.
- Remaining open: distinct "already present" result from `save_trade` + handlers not moving holdings on it.

### TJDup f/u — PARTLY
- (1) LIVE: `trade_confirm.py:194-195` `if broker_path and txn_row is not None: continue  # a linked row is a different fill`; `txn_new` is None when the staged record has no id (`:184`), so a linked row is skipped.
- (2) LIVE: `app.py:36531-36536` `try: _dup_check = trade_confirm.find_duplicate_entries(...) except Exception: _dup_check = None  # confirm card shows "couldn't check"` (any code error reads as unreadable).
- (3) LIVE by design: the check runs once at staging (`app.py:36531`), stored in `_tj_pending_dup_*`; not re-run at Confirm.
- (4) LIVE: `trade_confirm.py:201-202` skips a row whose shares differ by more than `BROKER_DRIFT_SHARE_TOL`, so a combined row vs one fill is not flagged by this check (the separate C5 matcher exists, but not this card).
- (5) LIVE: `data.py:194-210` `trading_sessions_between` returns 0 for Fri->Sat/Sun; `trade_confirm.py:208-209` -> `KIND_SAME_PRICE`, text "same price, same day" (`:258`).
- (6) LIVE: `trading_sessions_between` / `previous_trading_day` are at `stock_analyzer/data.py:185 / 194`; data.py is not in `_GATE_FILES` (printed list has trade_confirm.py, reference_data.py, macro_calendar.py, no data.py).
- (7) FIXED: hand-logged records always get an explicit `traded_at`: `app.py:36467` `record["traded_at"] = trade_entry_checks.resolve_traded_at(_tj_picked_date, _tj_ft, _now_et(), ...)` (the `or _now_et()` at `app.py:34698` / `34935` is only an absent-key fallback). Commit f055083f "fix(journal): ask for the fill time and check the date on hand logs" (TJDate C2a).
- Remaining open: (1)-(6).

### N3 — LIVE
- `stock_analyzer/daily_pnl.py:513-514` (inside `_blend`, called by `fill_late_logged_baseline`, def at `:401`): `between = [r for r in rows if b_date < r[0] < t_date]` / `if any(r[1] != "BUY" for r in between): return None` so a SELL dated between the baseline date and today leaves the row unrepaired; docstring `:449-450`: "A sell dated between `baseline_date` and `today` is never repaired (its proceeds are not in today's cash leg)." The warning keeps firing, as the row says. Last commit on file: edca6dc4.
- Note: this is documented as intentional in the docstring; whether it stays a "defect" is the lead's call. N1 C7 not checked.
- Remaining open: the understated-warning case as described.

### Fund — LIVE (decided fix not built)
- `stock_analyzer/fundamentals.py:49-50`: `if live_count >= min_metrics: return live, live_count, "live", 0` (live wins whenever it clears the gate; the cache is only consulted otherwise, `:51-56`).
- Write path `stock_analyzer/bundle_loader.py:207-208`: `if count_core_metrics(financials) >= FUNDAMENTALS_GATE_MIN_METRICS: db.save_fundamentals_cache(ticker, financials)  # write-through`; the cache is only loaded in the `else` branch (`:209-219`), so no comparison with an existing richer row happens before the write. `db.py:5869-5886 save_fundamentals_cache` is an unconditional upsert on `ticker` with `fetched_at = now(UTC)` (no read, no guard).
- No write-through guard anywhere (grep of `save_fundamentals_cache`: only bundle_loader.py:208 and the db def).
- Remaining open: guard (a), whole-set single-source scoring (b), tests as listed in the row.

### TJDate C4 f/u — LIVE (items (1)-(5); (6) closed per row)
- (1) `db.py:7446-7464 backfill_trade_broker_txn_id`: `_client().table("trades").update({...}).eq("id", trade_id).execute(); return True` with no check of `res.data`; caller `cron_runner.py:5121-5123` adds the id to `_backfilled_ids` on True, which then feeds `close_linked_pending_imports` (`:5124-5129`).
- (2) LIVE by design: `close_linked_pending_imports` (`db.py:7377`) closes as logged permanently.
- (3) `stock_analyzer/broker_sync.py:360` `return ts.tz_convert(trade_time._ET).date()` and `:358` repeats the midnight rule; trade_time.py has no public ET helper (`^def` list: `is_midnight_utc`, `anchored_iso`, `_et_ts` (private), `et_trade_date`, ...).
- (4) `cron_runner.py:5075` comment still says a later outage "succeeds silently logs "0 synced" rather than emailing", while a trades-read failure now fails the run (`:5083-5090`, `failures.append(...)`, `rc = 1`).
- (5) `cron_runner.py:5083-5100`: when `existing_trades is None` classify is skipped (`classified = None`) and `if existing_trades is None: pass  # already reported above`; a SnapTrade fetch failure in the same pass is not separately reported.
- Remaining open: (1)-(5).

### ExitSignalsCachedPrice — LIVE
- `cron_runner.py:1154-1168`: the saved-copy names are only logged (`_log(f"exit_signals: {len(_cached_rows)} name(s) recorded from a saved price copy: ...")`); the rows are written unchanged at `:1176-1177` (`db.save_exit_signals_batch(exit_signal_rows)`). The rows carry no provenance field (row dict at `:1135-1143`: no cached/stale marker).
- Readers: grep of `exit_velocity.py` and `db.py` for `stale_as_of|price_cached|saved_copy|from_cache` returns nothing, so no measurement reader excludes them. C5 commit (the log-only line) is in place; the marker is not.
- Remaining open: provenance marker (DDL or nulled price) + excluding it in `exit_velocity`, the Defense track record, `scripts/*`.

### EodSavedCopyWriters — LIVE (legs 1-4 confirmed in code; leg 5 and the Check-first item not re-traced)
- C5 withholding exists for the revision shadow: `cron_runner.py:2102-2106` filters `_withheld`. None of the four still-open writers do.
- (1) risk row: `cron_runner.py:1823-1833` comment: "a bundle that loaded history without a current price stays in the matrix, so that reading can still verify and persist"; the `_partial_outage` null-out covers only beta/top_sector/etc., not correlation.
- (2) `rec_events`: `cron_runner.py:1874-1895` passes `payload.get("port_df")` / `held_data` to `build_rec_event_rows` unfiltered by `_withheld`.
- (3) model_predictions ticker rows: `cron_runner.py:2210-2234` loop over `held_data.items()` with `bundle.get("df")`; no `_withheld` / stale check in that function (starts ~2190).
- (4) PORTFOLIO aggregate: `cron_runner.py:2243-2251` `market_values` from `payload.get("snapshot_rows")` (which excludes withheld names) and `usable = [t for t in market_values if t in returns_by_ticker]`, then writes the `PORTFOLIO` row at `:2262-2276` with no partial-book flag.
- (5) pullback email: UNSURE (not traced; an email, not a table).
- Residual `held_stop_carry.py:244-246` still reads: `elif row_as_of != previous_trading_day(as_of) and not (allow_same_day ...): return False, f"{R_STALE}: the trade journal can't be read and the saved stop is from {row_as_of}, not the previous session"`.
- Remaining open: legs 1-4 (and 5 if real), per the row's DB-write review note.

### StaleRegimePersisted — PARTLY
- LIVE leg (first-key macro regime): `app.py:2208-2213` (premortem prompt: `for _pm_k, _pm_v in st.session_state.items(): if _pm_k.startswith("_macro_regime_") and _pm_v: ... break`) and `app.py:36303-36307` (trade `decision_context`, same loop with `break`). Keys are date-keyed (`app.py:21799`, `22256`, `48710`: `f"_macro_regime_{_today_et()}_..."`), no pruning of them found (only reads), so the first match is the oldest day in a long session.
- LIVE leg (undated tone cache persisted): `app.py:50559` `regime=st.session_state.get("_market_tone_cache")` into the thesis-review snapshot and `app.py:35628` thesis draft; docs/coordination-caches.md itself says "The cache has no age ... (sibling ToneCacheNoAge, bug register)".
- FIXED leg ("defaults to flat" when unread): `app.py:10874-10875` `st.session_state["_market_tone_cache"] = (None if tone_freshness.tone_unread(_market_context) else _db_tone)`; commit f58d7334 "feat(grow): hold Grow Today when the market move can't be read" (buy-check C4b, per the coordination-caches note).
- Row line refs have drifted (34284->36304, 2155->2210, 48434->50559, 33611->35628).
- Remaining open: the first-key macro regime reads and the undated tone cache (age/date check).

### EtfWeightsVersion — LIVE
- `stock_analyzer/constants.py:1154` `ETF_COMPOSITE_WEIGHTS_VERSION = 1`; grep across *.py: no reader (only the definition).
- `stock_analyzer/db.py:3367` `"weights_version": COMPOSITE_WEIGHTS_VERSION,` for every row in `save_recommendations` (no asset_type branch); `:3373` `"asset_type": r.get("asset_type")`.
- `stock_analyzer/recommendations_history.py` `build_enter_now_rows` (rows dict starting ~`:176`) has no `asset_type` key (the only `"asset_type": _opt_str(...)` is at `:346`, a different builder).
- Remaining open: as described (latent).

### TjCategoryCarry — LIVE
- `app.py:2009-2025 _reset_tj_decision_context` sets `_tj_followed_pending`, `_tj_signal_seen_clear`, `_tj_lesson_category_pending`, `_tj_lesson_pending`, `_tj_deviation_reason_pending`; no `_tj_situational_category`. Widget `app.py:35923` (`key="_tj_situational_category"`), saved at `:36380-36382`. grep shows only those three uses of the key.
- Remaining open: clear it (staged via a pending key, like its siblings, since it is widget-bound).

### TJDate — PARTLY (status cell is stale; detection legs shipped, one-click re-date / split not built)
- Shape (1) warn at log time against a pending import dated a different day: shipped as TJDate C2b (price/Robinhood fills on the confirm card; `app.py:36531` flow + `_tj_price_broker_stage`, see docs/plans/trade-entry-guard.md Status) and D0 `trade_confirm.py:186-193`.
- Shape (2) detect an unlinked journal row vs broker fills / merged fills after sync: shipped. C5 matcher `fb7b2219 feat(journal): add a read-only journal-vs-robinhood matcher`; U9 `53a1efc1` (verdict on each pending import); U8a `75ed095c`, U8b `d71bc663`, U8c `7a821d72` (Account list + Home line), `a30ea99a docs: record tjdate u8 as shipped and verified live`. `journal_broker_match.py` has `KIND_REDATE` / `KIND_SPLIT` / `KIND_MERGED_FILLS` (`:73`, `:94`).
- Status cell "NEXT U8" is stale: docs/plans/journal-vs-robinhood-u8.md Status says U8 SHIPPED and verified live 2026-11-13; trade-entry-guard.md Status says RecTime follow-up complete 2026-11-14.
- NOT built: "a reviewed one-click re-date / split". `ls stock_analyzer/journal_correction.py` -> no such file; plan line 8 makes Phase 2 (C6-C8 one-click corrections) conditional on "3 or more real mismatches in 4 weeks" and U8 decision UE-5 chose no other one-click.
- Remaining open: Phase 2 one-click corrections, conditional on the plan's own gate; the row's Status cell needs updating.


---

## Group: R7 staleness triage (HEAD d01423de). 25 rows. Read-only; every line number below was read at HEAD.

Note: app.py line numbers in the rows have drifted by +1,000 to +6,000. Current lines are given.

### DebriefAfterCloseHeldBuild — LIVE
- Debrief baseline is still the latest live build: app.py:15396 `_ed_baseline_brief  = _daily_brief`.
- `_entry_hold_return()` (stock_analyzer/daily_briefing.py:1461-1483) still returns empty `new_picks`, `add_positions`, `composite_skipped`-side lists with `entry_hold` set.
- `evening_debrief._plan_vs_reality` reads them (evening_debrief.py ~114-116: `grow.get("new_picks")`, `add_positions`, `composite_skipped`).
- UI prints unconditional "No Go signals in the AM read." (app.py:15500) and "No composite-filtered names to grade today." (app.py:15559).
- Owner-decided note ("Grow Today was held ... can't be graded"): grep for `Grow Today was held` / `market was closed, so` / `latest Home build` in app.py and evening_debrief.py is empty. Not built.
Remaining open: whole row (the decided option (a) note).

### SignalComplianceTextVsBool — LIVE
- Journal save writes text: app.py:36191-36196 `_dc_followed = "yes" if ... else "no" ... else "discretionary" ... else None`; stored at app.py:36370 `"followed_signal": _dc_followed`.
- Readers still test booleans:
  - evening_debrief.py:268-269 `t.get("followed_signal") is True` / `is False`
  - app.py:15614-15616 `if t.get("followed_signal") is True:` / `elif ... is False:`
  - trade_review.py:85-88 `_classify`: `if followed_signal is True: return "app_followed"` / `is False: "deviated"`
  - app.py:32121 `if _pt_fs is True:` (the FOLLOWED badge; `_pt_fs` from `ticker_history.py:315`)
- Only `decision_journal.py:96` normalises (`.fillna("").str.lower().str.strip()`).
- No normaliser exists (grep `normalise_followed|followed_state` empty).
Remaining open: whole row (one normaliser + 4 readers + stored-text tests + Track Record caption).

### SellTriggerAutofill — LIVE
- app.py:35359-35371: `_dc_signal_default` is built from the held row's composite `Signal` / `Score` (`f"{_dc_sig} · Score ...{...}/100"`) regardless of action; it feeds `st.text_input("Signal at time of trade", value=_dc_signal_default, key="_tj_signal_seen")`. No sell-trigger branch.
- (A 📒 Trade button from a Brief card can pre-stage `signal_context` via `_tj_signal_seen_pending`, app.py:2144, but the manual journal default is still the composite.)
Remaining open: whole row.

### BrokerLineStandingSurfaces — LIVE
- `broker_qty_check` call sites in app.py are only Home / Brief: 9909 (chip map), 13706 (`_bq_map`), 13817 (`card_line`), 14713 (`review_card_line`), 14922-14979 (no-trade header/note, unprotected lines), 16166.
- No use on 📡 Signals, Catalyst Watch, Rebalancer, Tune-up, Risk Analysis, or Awareness-lane Review trims (grep shows no other site).
- "Log this trim" prefill (app.py:14809) passes `shares=_trim_sh_f` only, no broker-count handling.
Remaining open: whole row.

### SectorTrimUnpriced — LIVE
- The cited code moved to `stock_analyzer/concentration_recs.py` (risk_advisor.py:904-912 now delegates). Top sector is `max(real_sector_weights...)` (concentration_recs.py ~222-224) over the priced frame; `sector_value` from `sector_holdings[top_sec]` (~264).
- `sector_unpriced` is imported only by `daily_briefing.py` (buy side), `analysis_fit_hold.py`; grep shows none in `concentration_recs.py` or `risk_advisor.py`. Sell-side card carries no "incomplete weight" note.
Remaining open: whole row.

### UnpricedBookBeta — LIVE
- `portfolio.build_portfolio_df` still drops a no-price holding: stock_analyzer/portfolio.py:557-562 `dropped.append({... "reason": "no_price_data"}); continue`.
- `risk.compute_portfolio_risk_metrics` (risk.py:507) calls `risk_window.book_returns(port_df, held_data)` (risk.py:530) on the priced frame; `risk_window.py` has no unpriced-weight handling (its "no_prices" is a priced row with no history).
- `beta_fit_gate.py` has no `unpriced` handling (grep empty); only the sector gate reads `fit_state["unpriced"]` (buy_check_state.py:319-402).
Remaining open: whole row (same owner-decided design as RiskNoPriceShare).

### SectorRetsPartial — LIVE
- app.py:5238-5270 `_sector_returns_ok`: per-fund `try: col = (close[etf] if etf in close.columns else close.iloc[:, 0]).dropna() ... except Exception: continue` (app.py:5257), raises only when `not rows`; frame cached for 3600 s. No coverage disclosure; consumers at app.py:8671 and 26047.
Remaining open: whole row.

### ScanMoversEmptyCached f/u — LIVE (all five named readers still open)
- `_cached_vix` is now `_cached_vix_read` (app.py:4733, `@st.cache_data(ttl=1800)`): `except Exception: return None, None` (cached failure).
- `_fetch_factor_etf_returns` (app.py:5548, `@st.cache_data(ttl=3600)`): `except Exception: return {}`, plus the `close.iloc[:, 0]` fallback (app.py:5572).
- `_cached_price_xcheck` (app.py:4918, ttl=300): `except Exception: return {}`.
- `_ed_fetch_intraday` (app.py:15405, ttl=300): `except Exception: return {}`.
- `_tr_fetch_prices` (app.py:38392, ttl=300): `except Exception: return {}`.
- Base fix `8b399da0 fix(grow): stop caching a failed movers scan, and say so` is real (scanner.py `scan_movers_checked` raises; app.py:8809 `_movers_checked = _movers_df is not None`).
Remaining open: the five readers (VIX one under its new name).

### MoversPartial — LIVE
- stock_analyzer/scanner.py:253-330: `read_any = True` set once any ticker yields a non-empty frame; `if not read_any: raise`. No read/requested coverage. app.py:8809 `_movers_checked = _movers_df is not None`.
Remaining open: whole row.

### MacroGap f/u — PARTLY (7 legs)
- (1) Analysis sector-resolution crash reads "no sector label": LIVE. app.py:28923-28926 `try: _an_sctx = sector_fit.sector_gate_context(...) except Exception: _an_sctx = {"sector": None, "classified": False}`; wording at macro_sector_gate.py:57 ("sector unknown — no sector label from the data provider ...").
- (2) raw "nan" / "Unknown" not screened by `resolve_sector`: LIVE. portfolio.py:290-315 `resolve_sector` returns `_fb` raw (`or _fb or UNCLASSIFIED_SECTOR`). The macro wording side screens placeholders (`sector_vocab.is_not_a_sector`, `_NOT_A_SECTOR` includes "nan", "unknown"; `macro_sector_gate._raw_label`, macro_sector_gate.py:31-37), so the wording half looks handled, the resolver is not.
- (3) Grow Today adds have no macro check (N-C): LIVE by owner decision. daily_briefing.py:1177 `(no tone: ... no macro: owner decision N-C)`.
- (4) redeploy headline has no G-07 check: FIXED. `a662be76 fix(buy-check): run one buy check before a redeploy headline calls entry`; redeploy_buy_check.py:21 lists `check_macro` among the legs and `_entry_leg` handles `check == "macro"` (line 297); app.py:14438 uses `redeploy_buy_check.decide`.
- (5) unavailable macro calendar reads "nothing blocked" in Grow Today: FIXED. `4c5ba332 feat(macro): hold new buys when the macro calendar can't be read`; daily_briefing.py:1598-1600 `if macro_unread: _entry_hold = macro_read.grow_hold(...)`.
- (6) `earnings_move_v1` predictions shift under the same model_version: UNSURE. cron_runner.py:2577 `"model_version": "v1"` unchanged; whether any bump was made or needed is not settled by code (the shift is a one-time historical effect of 212f2c5's sector translation).
- (7) test pinning macro-exposure `isin` crossing for a translated held row: LIVE (no test found). The `isin` is daily_briefing.py:4691 `port_df["Sector"].isin(ev_affected_sectors)`; the nearest test (tests/test_macro_coverage.py ~338) covers a Movers pick, not a translated held row on the review path; tests/test_sector_resolution_c3.py has no macro-brief case.
Remaining open: legs 1, 2, 3 (decided), 6 (unsure), 7.

### TrPage f/u — LIVE
- (1) stock_analyzer/db.py:4045 `if data is None or len(data) >= _BUDGET_ALLOC_PAGE_SIZE: return None` and db.py:4516 same for gate suppressions; both read `.limit(PAGE)` (4043 / 4514).
- (2) unpaged selects: `thesis_reviews` db.py:2475-2478 (`.order(...).execute().data`, no paging), `account_daily_snapshots` db.py:6722-6727 (no paging); others not individually checked.
- (3) offset paging inherent: `_read_all_pages` db.py:1426-1463 uses `.range(start, ...)`.
- (4) rec_events: db.py ~6919-6926 `_read_all_pages(..., dedupe_key=None)` with the comment "rec_events has no id column -> no dedupe key".
- (5) db.py:1445 `for _ in range(10_000)` ... `raise RuntimeError("pagination did not terminate")`.
Remaining open: items (1)-(5).

### N1-Readers — LIVE (all three)
- (1) app.py:44420-44451: `db.load_account_daily_snapshots()` cached in `_account_daily_snapshots_full_cache_{date}` then `leverage_series_for_chart(_lev_df, ...)` on the raw copy; no `exclude_stale_rows`.
- (2) app.py:16685-16699: same raw cache into `leverage_giveback.assess(_lgb_snaps, ...)`.
- (3) app.py:46036-46048: `_perf_review_mod.first_measurable_period_start(_perf_acct_snap_full_df)` on the raw frame (comment at ~46044 confirms). `exclude_stale_rows` is applied only elsewhere (app.py:46141, 46143, 47120), from `6a4f8419 fix(account): leave stale account rows out of reports (N1 C6)`.
Remaining open: all three.

### RecsNone — LIVE
- Failing-read sites still use the lenient loader: app.py:36963 (`_oc_recs_df = db.load_recommendations(` then "No recommendations in the last 90 days to evaluate." at 36967), app.py:37192 (ETB, text at 37194), app.py:39344 (history; text at 39385), app.py:17595 (Summary facet), app.py:52721 / 52738 (Ask tab and its per-day cache).
- `load_recommendations_or_none` exists (db.py:4600) and is used at other sites (e.g. app.py:40042, 46973, 55374) but not at these five.
Remaining open: the five claiming / hiding sites.

### AtRiskBriefSilent — LIVE
- portfolio.py:852-855 `elif gap < POSITION_AT_RISK_GAP_PCT: ... "is within {gap:.1f}% of stop ... — review immediately"` (Signals).
- daily_briefing.py:4219-4236: loop over `APPROACHING_STOP_GAP_PCT` band; line 4236 `if new_stop is not None and current_stop >= new_stop - 0.01: continue` runs BEFORE `is_critical = gap <= 3.0` (line 4246). Unchanged since the row. No other at-risk line in the Brief (grep `at_risk` / "of stop" in daily_briefing.py empty).
Remaining open: whole row.

### SplitApplyFlashNotPersisted — LIVE
- app.py:7446-7449 appends the "SPLIT history row was not saved ... Do not use 'Rebuild from trades'" warning to `_sp_flash`, then app.py:7480 `st.session_state["_split_apply_flash"] = _sp_flash; st.rerun()`.
- `_render_split_flash` (app.py:3109-3125) does `st.session_state.pop(key, None)`: one-shot. No `_home_notice` call for it in that block.
Remaining open: whole row.

### RiskNoPriceShare — LIVE
- portfolio.py:557-562 drops a `no_price_data` holding (`dropped.append(...); continue`) before Weight (%); `risk_window.book_returns` never sees it. No unpriced-weight handling in risk_window.py / risk.py / beta_fit_gate.py (grep empty). No commit since 2026-12-09 touched these files except stop-related ones.
Remaining open: whole row (owner-decided design, planner first).

### RiskBudgetYoung — LIVE
- stock_analyzer/portfolio_intelligence.py:367-368 `prices = pd.DataFrame(series).dropna()`; `returns = prices.pct_change().dropna()`; no `risk_window` use and no sample caption wiring (grep `risk_window|coverage` in that module shows only the corr-stress coverage at 165-262, not `risk_budget`).
Remaining open: whole row (C4).

### AnalysisBetaEnvelopeSilent — PARTLY
- Leg A (metrics missing shows the wrong "Portfolio page first" text): FIXED. `d623da52 fix(watchlist): name the real cause when a Ready to Enter check is off` added `watchlist_offline.analysis_context_note`; used at app.py:30813-30820 (`if not _sa_port_risk: _wo_note = watchlist_offline.analysis_context_note(...); st.info(_wo_note)`), with an unmeasured-book wording (`NOTE_ANALYSIS_UNMEASURED`) and generic "open 🏠 Home first" (watchlist_offline.py:119-130). The string "Portfolio context unavailable" is gone from app.py.
- Leg B (metrics present, `beta` None shows nothing): LIVE. app.py:30821-30823 `_sa_port_beta = _sa_port_risk.get("beta")` then `if _sa_tick_beta and _sa_port_beta:` with no else / note.
Remaining open: leg B.

### ScannerHydrateFailSilent — LIVE
- app.py:3829-3835: `try: _persisted_scan = db.load_scanner_cache() except Exception: _persisted_scan = None`, then the hydrate is skipped; a failed read and a cold (no saved scan) session are indistinguishable. `scan_freshness.hold_banner` (scan_freshness.py:181) has no failed-read state.
Remaining open: whole row.

### MacroTrimUnread — LIVE
- daily_briefing.py:3800 `today_macro = [e for e in (macro_events or []) ...]`, :4676 `for ev in (macro_events or [])`; evening_debrief.py:307 `for ev in (macro_events or [])`.
- Docstring daily_briefing.py:5112-5115: "None = couldn't be read ...: Grow Today holds the whole day; the protective cards read it as no events (they stay)." No "couldn't be read" line on the sell-side cards (the buy side has them: entry_eligibility.py:721, hold_reasons.py:107).
Remaining open: whole row.

### AnalysisGateTileJournal — LIVE
- app.py:30651-30660: Gate checks are still five fixed tiles (Data Quality, R/R, Concentration, Sector cap, Earnings); `entry_eligibility.analysis_gate_tiles` (entry_eligibility.py:1095-1151) adds Market tone / Macro / News / Data fresh / Market trend. Neither has a journal-unread (`trades_unread`) or `sold_today` tile.
Remaining open: whole row.

### QuickResearchUnpriced — LIVE
- app.py:11214-11223: `_qr_sctx = sector_fit.sector_gate_context(_t, ..., port_df)`; `_qr_sec_wt = _qr_sctx["weight_pct"]` goes straight into `_qr_ctx`. `sector_unpriced` is used only at app.py:12979, 13300, 30644 (not in Research a Stock).
Remaining open: whole row.

### ExitSignalsCachedFail — LIVE
- app.py:35489-35490 and 54729-54730: `if "_exit_signals_cache" not in st.session_state: st.session_state["_exit_signals_cache"] = db.load_exit_signals()` (load once per session; a failed read is kept, not retried).
Remaining open: whole row.

### JudgeOpinionsPartialFresh — LIVE
- app.py:6588 `st.session_state["_judgment_opinions_today"] = []` (never None); fills at app.py:7565 (`.append(_jo_conc_opinion)` inside a try with `except Exception: pass` at 7566-7567) and app.py:9625 (`.extend(_jo_batch)`, `except Exception: pass` at 9627-9628). Judge at app.py:16268-16272 treats None and `[]` alike ("No opinions captured yet"); a partial list is combined with no notice.
Remaining open: whole row.

### SummaryPreChangeGreens — LIVE (all three sites)
- Active Vetoes "None active" / "No position is under a reduce/exit call.": app.py:17960-17966. `_sm_reduce_verified` (app.py:17405-17408) uses `_coord_cache_state("_reduce_calls") == "ready"`, and `_coord_cache_state` (app.py:2608-2623) returns only missing / offline / ready, never STALE.
- "ALL HELD" badge: app.py:18476 (the `_pth_ledger` badge, no freshness check at the site).
- "No major diversification gaps": app.py:19755 under `_div_recs_raw = st.session_state.get("_div_recs_cache")` (app.py:18813), no stale step-down.
Remaining open: all three.


---

## Group: R8 staleness triage (HEAD d01423de, read-only)

All 16 rows: LIVE. No row's defect has been fixed, none is obsolete. Most "Decided 2026-12-09 -> R8" rows are decided-not-built: the code is unchanged since the decision (HEAD commits after 2026-12-09 are all stop/split work in other files; `git log --since=2026-12-09 -- stock_analyzer/daily_briefing.py` returns only d01423de/f94572f9/80375485 which are R5 stop work, `_SYNTH_SCHEMA_VER = 60` still).

### BetaTrimNearBookNoop — LIVE
- stock_analyzer/risk_advisor.py:239 `contribs.sort(key=lambda x: -x["_contrib"])` (contrib = b*w/100, still plain b*w rank, not weight*(beta - book beta)).
- risk_advisor.py:270 `if tr_map[_cand["ticker"]]["beta"] <= beta: continue` is the only "above book" test (strict > book, no near-zero-drop guard). No check that the shown drop rounds to 0.00 before the "drops {beta:.2f} -> {_new_beta:.2f}" text (risk_advisor.py ~548).
- Twin copy stock_analyzer/rec_events_capture.py:239 `_build_beta_trim_row`, sorts at :271 `contribs.sort(key=lambda x: -x["_contrib"])`: same b*w rule, no parity test added yet.
- Last touch of both: a43582e7 (2026-12-06) fix(risk): beta trims only lower beta; one sell ask per name (the R4 C1 change). Nothing since the 2026-12-09 decision.
Remaining open: the whole decided build (rank by weight*(beta-book beta), rounds-to-0.00 guard, capture-side parity + test, ties, root_cause wording).

### RiskOffCoverUnknownWording — LIVE
- stock_analyzer/act_sell_cover.py:119-120 `if kind == "risk_off_derisk": return {t: {"exit": False, "shares": None}}      # owner Q2: never a full cover`.
- act_sell_cover.py:242-244 `if state == STATE_UNKNOWN: return (f"🏠 Today's Act Today call also sells {t} (🏠 Home), and its size couldn't be compared with this {noun}. ...`. No risk_off flag in the cover entry (grep "risk_off" in the file hits only the docstring :28 and :119).
- Last touch a0e87464 (fix(risk): size the tune-up beta trim ...); no later commit.
Remaining open: the display fix (risk_off flag + dedicated wording) and the sibling surfaces named in the row.

### TuneupAdviceLiterals — LIVE (all three legs)
- (1) stock_analyzer/risk_advisor.py:822-823 `"was too wide. Tighten to ATR × 1.5 (instead of × 2.0) on your highest-drawdown names. "` and :822 "drew down more than 25%": literals, no mention of the held trail multiple.
- (2) risk_advisor.py:674-675 `"is below 50, trim 40–50%. Redeploy into the highest-scoring name in the same sector "`: literals, buy-sounding redeploy.
- (3) risk_advisor.py:757-764 Volatility card: the 8-10 comes from `DEFENSIVE_DIVERSIFIER_MIN_PCT/MAX_PCT` (already constants, so that part of the row is already true), but "Healthcare (XLV ~16% vol)", "A 10% defensive allocation at 15% vol", the `0.88`/`0.85` factors, `ann_vol - 3` and `* 0.85` are literals and no "when new entries reopen" wording.
Remaining open: all three (constants for literals, held trail multiple, entry-hold wording).

### RaStaleEpochWording — LIVE
- stock_analyzer/watchlist_offline.py:77-79 `if epoch is not None and get_or_offline(synth, "epoch") != epoch: return None` (todays_risk_coverage returns None on other-epoch coverage).
- :203-205 failure tail `" — the last computation attempt failed. Re-check after revisiting 🏠 Home."` (risk_dashboard_banner); grep "predate"/"your last trade" in the file is empty: no third wording.
- app.py:20272 caller passes `epoch=_coord_epoch()`.
- Last touch of the file e9e7b9e4 (2026-12-03).
Remaining open: the third "Home's figures predate your last trade" wording.

### YoungUnrankedSiblings — LIVE (all three legs)
- (1) stock_analyzer/daily_briefing.py:5354-5356 `_ro_unranked = young_coverage.risk_off_unranked_text(young_coverage.assess(held_data, port_df), young_coverage.derisk_armed(...))` and headless_alert_engine.py:778 `young = young_coverage.assess(held_data, port_df)`: neither passes the pool's `full_exit_names` exclusion (the function is used at daily_briefing.py:5334 for the pool itself, but not for the unranked caption; young_coverage.py has no reference to it).
- (2) young_coverage.py:197-199 text is unconditional: `f"Review {pronoun} yourself alongside the de-risk cards."`, no no-cards variant.
- (3) young_coverage.py:193-196 the per-name list `f"{i['ticker']} (its beta couldn't be measured)"` for every `beta_unmeasured` name, no collapse.
Remaining open: all three plus the log-label/None-ambiguity notes.

### AccountUnpricedLeverageWording — LIVE
- app.py:43703-43705 `f"⚠️ **Total Account Value, Cash %, and leverage below are " f"UNDERSTATED, not just imprecise** — {_pd_acct_n} holding"` (row said ~43026; drifted).
Remaining open: reword to say Cash %/leverage are overstated.

### RaSectorCapCoverParity — LIVE
- app.py:13791 `_sc = (sector_cap_cover.decide(_rebal_flag, _db_view_cover)` is the only render use of `sector_cap_cover` (import :428; other hits :13786, :14115, :14122 are Home comments). The Risk Analysis Action Plan card at app.py:21203-21206 renders only `trim_unscored_note` (`_ra_tu_note = _rec.get("trim_unscored_note")` -> `st.caption(_ra_tu_note)`), no sector_cap_cover line.
Remaining open: render the cover line on the Risk Action Plan card.

### CriticalNewsHidesDetWatch — LIVE (decided 2026-12-09, not built)
- stock_analyzer/daily_briefing.py:4136-4139 `_act_sell_tickers = {... for a in (act_today or []) if a.get("kind") not in _NON_SELL_ACT_KINDS}`; `_NON_SELL_ACT_KINDS = frozenset({"risk", "premortem_triggered"})` (:3902) so `critical_news` still counts as a sell for this set.
- :4176-4177 `if str(d["ticker"]).upper() in _act_sell_tickers: continue` drops the deterioration Watch.
- Critical-news card at :3772-3794 has `"trigger": "Price −3% intraday or further headline deterioration → re-evaluate."`: no det Watch state/escalation, no `det_*` keys (grep of `det_news|det_peak|det_dd` empty). `_SYNTH_SCHEMA_VER = 60` (app.py:8125), not bumped.
Remaining open: the whole decided build.

### DetWatchSilencesNews — LIVE (decided 2026-12-09, not built)
- daily_briefing.py:4567-4570 `_actioned = set(_act_sell_tickers) | {str(it.get("ticker", "")).upper() for it in items if (it.get("action") or {}).get("type") != "WATCH"}` (a DETERIORATION_WATCH item, built at :4188, has type "DETERIORATION_WATCH" so it silences the name's news Watch).
- :4904-4911 `_actioned_final` same shape (`if _ia.get("type") == "WATCH": continue`, else add).
- :4137 `str(a.get("ticker", "")).upper()` still yields "NONE" for a None ticker (the row's ~4121 site, drifted).
- No `det_news_` key anywhere.
Remaining open: the whole decided build (fold headline onto the det Watch; `_fold_news` extension; "NONE" fix; schema bump).

### RiskOffTrimPctVsShares — LIVE
- stock_analyzer/exit_advisor.py:699 `trim_shares = int(c["shares"] * trim_pct / 100.0) if c["shares"] else 0`; :707-708 `f"Trim ≈{trim_pct:.0f}% ({trim_shares} share{...}) of {t}" if trim_shares > 0 else f"Trim ≈{trim_pct:.0f}% of {t}"`: prints the policy percent, not the percent the floored count delivers.
Remaining open: the display fix.

### NewsWatchStopAdvice — LIVE (decided 2026-12-09, not built)
- stock_analyzer/daily_briefing.py:3778-3780 directive `"Hold for now, but consider setting a tighter manual stop, and re-evaluate the thesis after the news is confirmed."` and :4602 `"→ Act Today critical news (consider a tighter manual stop)."` (row said ~3141/~3879; drifted). No stop/gap read in the critical-news builder.
Remaining open: the whole decided build and its test updates.

### StopCardCriticalLiteral — LIVE
- daily_briefing.py:4246 `is_critical = gap <= 3.0` (bare literal; used at :4258, :4268, :4271, :4282, :4295, :4312).
Remaining open: name the constant in constants.py and add its architecture-table row.

### LateStarterListwiseSiblings — LIVE (latent, as the row says)
- stock_analyzer/monte_carlo.py:90-91 `prices = pd.DataFrame(series).dropna()` / `returns = prices.pct_change().dropna()` after the min_days floor at :82-85.
- stock_analyzer/stress_test.py:473-474 `prices = pd.DataFrame(closes)` / `returns = prices.pct_change().dropna()`: both unchanged; last commits to the files 131d3353 / cf6fe6be, neither addresses it.
Remaining open: awareness-only; nothing built.

### ForwardSimKeptStaleVixNoCaption — LIVE
- app.py:22689 `vix_level=_regime_inputs(None)["vix"],` feeds the forward sim (a stale TRIPPED VIX is kept by benchmark_age.regime_inputs). In the 🧯 section (app.py ~22612-23100) there is no `benchmark_age.note(...)`/`["stale"]` caption (grep over that range finds only the :22689 `_regime_inputs` use); the posture block at app.py ~20530 does render `benchmark_age.note(_ro_eff["stale"])`, the forward-sim does not.
Remaining open: add the stale-bar caption to the overlay.

### RiskAnalysisSpyFailHidesVixTrip — LIVE
- app.py:20515-20526: `_ro_spy_fetched = _ro_spy` ... `if _ro_spy_fetched is None: raise ValueError("S&P 500 1-year history unavailable")` -> except sets `_ro_armed, _ro_reasons = False, []`, `_ro_state = "not_measured"`, so a failed S&P fetch with a fresh tripped VIX reads "not evaluated".
Remaining open: unchanged.

### ForwardSimUnavailableVixTripped — LIVE (all three parts)
- stock_analyzer/forward_sim.py:574 `"available": shocked_spy is not None,` and app.py:22887-22891 `if not _fs_ro["available"]: st.caption("🛡️ Risk-off overlay: **unavailable** — no SPY history loaded this session, so whether it would arm is unknown (not “it would not”).")`: no check of the VIX leg in that branch even though `vix_level` is passed in.
- Posture label unescaped: app.py:20568 `f"{_posture_icon} {_posture['label']}</div>"` (🧾 Summary at app.py:17757 uses `_safe_html(_sm_posture['label'])`).
- Grey-gauge owner call: regime_read.posture_color still used at app.py ~20535 (not re-read in depth; the owner colour call is undecided in the row).
Remaining open: all.


---

## Group: R10 staleness triage (HEAD d01423de) — 28 rows

All file:line below were read at HEAD. Line numbers in the register rows have drifted; current ones given.

### SameNameNoteWording — LIVE (both legs)
(a) `stock_analyzer/act_sell_cover.py:267-268` (cover_note unknown branch): `f"🏠 Today's Act Today call also sells {t} (🏠 Home), and its size couldn't be compared with this {noun}. Do that sale first; {tail}"`. No risk-off-specific line (`risk_off_derisk` appears only at :28 / :119 as a classification, no unknown-branch wording). `beside_note` unknown (:268-270 area) is likewise generic.
(b) `stock_analyzer/standing_trim_settle.py:169-179`: `_annotate_beta` "... are one sale, not two: follow the larger one (the size-limit trim)" and `_annotate_ceiling` "... follow the larger one (the beta trim)". No 0-share branch (grep for 0-share handling only finds the `b == 0` / `c == 0` pair decision at :115-117, not wording).
Last commits on these files: 65da512a, a43582e7, a0e87464: none touches the wording.
Remaining open: both legs.

### PullbackTildeSign — LIVE
`app.py:11103-11104`: `f"A {abs(_frag['pullback_pct']):.0f}% pullback → " f"~<b>{_frag['implied_move']:+.0f}%</b>{_fg_why}</div>"`. A literal "~" before a `:+.0f` value, so a negative reads "~-16%".
Remaining open: the wording.

### DataHealthRecoveredRed — LIVE
`stock_analyzer/api_health.py:177-178`: `if s["auth_errors"] >= 1 or s["rate_limits"] >= 3 or s["consecutive_errors"] >= 5: level, icon = "red", "🔴"` (no recovery test). Sidebar `app.py:4349-4388` prints `_ah_h['icon']` + "N calls · N err · N rate-limited" and `app.py:4345-4346` auto-expands on red/yellow; no "recovered" text or amber override anywhere in that block. (System Trust side not re-read; the sidebar side of the row is intact.)
Remaining open: sidebar row should say "recovered" / amber when last call succeeded (not in `get_health`, per the row's gate warning).

### StopBreachTimingResiduals — LIVE (all five legs)
(a) `stock_analyzer/stop_breach_timing.py:347` directive "Below the stop before the open; if today closes below" (PRE_OPEN) vs `:396` `action()` = "WATCH THE CLOSE — Below Stop Intraday"; `signals_headline.py:77` "below the stop intraday"; `stop_breach_text.py:131` `breached = "breached intraday" if _sbt.is_watch_close(timing)`. Not phase-aware: LIVE.
(b) Module docstring `stop_breach_timing.py:41-45` still documents a `prior_session` stop with no applied carry reading UNKNOWN, CHECK_CLOSE in session; the bought-today INTRADAY path only fires with a `stop_since` (:150-157). The same-day-buy / failed-fill wording case is unchanged: LIVE (code-read; no live case run).
(c) `stock_analyzer/daily_briefing.py:3582`: `"trigger": f"Confirm {_act_window.act_by_phrase(_market_time.now_et())}; ..."` while `_now` is set at :3512. Also :4549 same pattern. LIVE.
(d) `tests/test_brief_trim_merge.py:34, :42, :215` still `"Stop break = full exit next open."`. LIVE (fidelity only).
(e) `stop_breach_timing.py:419` clause: `"... if {lab} or today's close was at or below the stop then in force (the app couldn't confirm it)"` and :422. LIVE.
Last commit on the module: 6ffbbc8b (re-word a memoized breach after the close); did not touch these.
Remaining open: (a)-(e).

### BuyTabStopLabelHeld — LIVE
`app.py:30491`: `c3.metric("Stop Loss", f"${r['stop']:.2f}" if r["stop"] else "N/A", delta=_bs_delta, ..., help=_tip("ATR Stop"))`: unconditional label, no held branch; `grep "Stop for a new add" app.py` is empty.
Remaining open: the label.

### DivAddSectorTrendUnstated — LIVE
`app.py:19915-19921`: Add card is `🟢 **Add {rec['sector']}** — currently ...% → target ...%` then `st.caption(rec["reason"])` and the correlation line; nothing in 19913-19990 mentions trend / Falling (grep of that range for "trend|falling" empty). The F-319 trend read (`market_trend`, app.py:5286-5440) is only used by the dock / Macro.
Remaining open: the disclose-only caption (owner decision 2026-12-09, not built).

### ClearsWhenOneOfTwoHolds — LIVE
Watchlist `app.py:33466-33467` prints one `_wr['clears_when']`; `stock_analyzer/watchlist_advisor.py:1441,1464` use `binding['clears_when']` only; `stock_analyzer/entry_eligibility.py:1194-1199`: other holds only as `" Also: " + ...` with `Clears when: {clears}` from `binding.get("clears_when")`. No all-holds clear wording.
Remaining open: wording in all three sites.

### RecHistoryTrendHoldSilent — LIVE
Page now `app.py:39269` (`elif page == "📜 Recommendations History":`). Scanning 39269-39900 for `trend|G-37|Road Not Taken|gate_suppress` finds only unrelated lines (39276 "trends in your action discipline", 39463 tab name, 39763 trends tab). `stock_analyzer/recommendations_history.py` has no hold-count function (grep `trend_hold|G-37` empty). Siblings not re-read individually.
Remaining open: the info line + pure counter; sibling pages.

### TrendHeldGateListsHidden — LIVE
`app.py:11798-11800`: `_render_grow_trend_held(grow)`, `_render_grow_flat_held(...)`, `_render_grow_overflow(...)`, `_render_grow_pacing_disclosures(_disp, tone)` then `return`. The macro-held block is later at `app.py:13363` (`if macro_blocked:`), `macro_blocked = grow.get("macro_blocked_picks", [])` at :11718, so it is not reached on the trend-hold path. `_render_grow_today` now at :11626.
Remaining open: render held-by-other-gate blocks on the trend path.

### PremortemNewsHoldWording — LIVE
`stock_analyzer/daily_briefing.py:3778-3781`: `"directive": ("Hold for now, but consider setting a tighter manual stop, and re-evaluate the thesis after the news is confirmed.")`: unconditional; no premortem-aware variant. `decision_bucket.py:135-160` fold only drops it for a same-name reduce card, not a premortem.
Remaining open: conditional wording.

### PerfSectorNaN — LIVE
`app.py:26148`: `(f"{r['Alpha vs Sector (%)']:+.1f}%" if r['Alpha vs Sector (%)'] is not None else "—")` (`is not None` on a column built by `pd.DataFrame(rows)`, `perf_advisor.py:203-204`, which turns None into NaN when mixed with floats). `perf_advisor.py:269-272`: `alpha_sec_v = _f(alpha_sec) if alpha_sec is not None else None` and `_f` (:14-21) returns 0.0 for NaN; `_opt` exists (:24) but is not used here.
Remaining open: use `_opt` / `pd.notna` in hover and cards.

### SectorRiderNoSector — LIVE
`perf_advisor.py:176-178`: `category = "Alpha Generator" if (alpha_sec is not None and alpha_sec >= 3) else "Sector Rider"` for `alpha_spy >= band`, so a None `alpha_sec` is a "Sector Rider". Card `perf_advisor.py:~332-341`: problem ends `"This gain is primarily sector momentum, not stock-specific skill."` and root_cause `"The {sector} sector is outperforming the market"`, both unconditional on `alpha_sec_v`.
Remaining open: "not compared with sector" category / wording.

### #25 — LIVE (decided 2026-12-09, not built)
No report-day timing wording exists: `grep "reported this morning|reports after today's close|reports today"` over stock_analyzer/*.py is empty. `earnings_advisor.build_earnings_playbook` (~:620-735) carries only `days_until` (:685) and never reads a BMO/AMC hint (the only timing code is `catalyst_watch._when_label`, :30-37, used for the Catalyst list at app.py:47981, not the playbook). `_recommend_full` text is pre-report unconditionally: `earnings_advisor.py:312` "Sell all ... before the report", :449 "Set a manual stop in your broker before the report", :510-516 "with the report this close". No commit since 2026-12-09 touches earnings_advisor.py.
Remaining open: everything (the three wordings).

### StaleLongFrameBundleNote — LIVE
`stock_analyzer/held_stop_wiring.py:704-710`: `res = run(long_df)  # a stale long frame beats a too-short bundle; frame = long_df` then `note = _note_for(res, ep, bundle=True, n_sessions=n, fetch_problem=problem)`; `_note_for` (:452) says "so this stop uses the app's shorter 6-month price history{n}". Stale dated prefix added at :714-716. `stop_basis_notice.py:276-278`: `f"{r['ticker']}: {_cause(r)} (stop set from today's fill; ...)"` inside the outer `({detail})` at :281-282: nested parentheses.
Remaining open: both.

### MoverDisagreePlural — LIVE
`app.py:10762-10766`: `f"⚠ {_pm_unverified_ct} mover" f"{'s' if _pm_unverified_ct != 1 else ''} below disagree with an independent price source ..."`: verb not pluralised.
Remaining open: "disagrees" for 1.

### ManualStopFailMemoConstant — LIVE
`app.py:3073` `_MS_SPLIT_FAIL_MEMO_S = 5 * 60`, compared at :3100 `(time.monotonic() - _t) < _MS_SPLIT_FAIL_MEMO_S`. Sibling `stock_analyzer/constants.py:1615` `HELD_STOP_UNADJ_NEG_CACHE_SEC = 300` with `held_stop_view.py:321 def neg_cache_active`.
Remaining open: consistency move.

### AnalysisExplainerHiddenUnderReduce — LIVE
`app.py:30539-30540`: `if _sa_holding and ps and not _stop_breached and not _under_reduce: _render_stop_ladder(r, _sa_holding, price, under_reduce=False, buy_add=True)`. Only Buy-branch call site (other `_render_stop_ladder` calls :30178, :30406 are Hold/other branches). The `ps`-empty leg stays UNVERIFIED as the row says.
Remaining open: render the explainer under reduce / unsized with non-add framing.

### LoginThrottle — LIVE
`app.py:3742-3779`: `_fails = st.session_state.get("_login_fails", 0)`, `_locked_until = st.session_state.get("_login_locked_until", 0.0)`, lockout `time.time() + 300`; all in `st.session_state`; no process-level store (grep of stock_analyzer/*.py for `_login_fails|login_lock` empty).
Remaining open: server-side counter.

### DetExitBeforeCloseHeadless — LIVE
`stock_analyzer/headless_alert_engine.py:729`: `"trigger": "Deterioration exit — confirm and reduce before close."`; `grep act_by_phrase` in that file is empty.
Remaining open: use `act_window.act_by_phrase`.

### NewsWatchTierUnstated — LIVE
`stock_analyzer/daily_briefing.py:4581` `need = max(1, NEWS_CRITICAL_MIN_HEADLINES - _w["n_act_qualifying"])`; :4600 `f"{need} more tier-1/2 headline..."` in the trigger; `_lead` (:4583-4586) and `why` (:4597) never mention `n_negative - n_act_qualifying` or "not from a tier-1/2 source".
Remaining open: the added clause.

### AnalysisEntryOnSell — LIVE (decision taken 2026-12-09, not built)
`app.py:29225-29230`: not-held branch: `_sc_position = (f"${r['entry_lo']:.2f}–${r['entry_hi']:.2f}" if (r["entry_lo"] and _sc_basis != "withheld") else "—")`; `_sc_is_buy` (:29216/:29219) is not used in it (comment at :29221 still says "buy: show entry zone").
Remaining open: "—" for not-held Hold/Sell/Strong Sell; ETF-branch sibling check.

### AnalysisSellExposureNotHeld — LIVE
`stock_analyzer/scoring.py:63`: `"rationale": "Weakening technicals or fundamentals. Consider reducing exposure."`; rendered unconditionally at `app.py:28798` (`{_sv_rec['rationale']}`), :29544 (`{rec['rationale']}`), ETF :28787, :29527; the not-held box still says "informational Sell signal for awareness only" (`app.py:30199`). No not-held rationale function found.
Remaining open: whole fix.

### SumPx — UNSURE
The Brief and 🧾 Summary now read the same `act_today_view` output (`app.py:10275`, `:17128`; both pass `_live_prices`). The "Price $X is below the ... stop (gap Y%)" sentence has one producer, `stock_analyzer/stop_breach_text.breach_why` called only at build time (`daily_briefing.py:3532`, `headless_alert_engine.py:588`); `act_today_view` / `breach_retime` (`breach_retime.py:80-110`) rewrite timing words only, not price/gap, and Summary prints the item's `directive` / `why` (`app.py:17335-17338`). So no code that re-prices Summary's sentence is visible, which suggests the original mismatch mechanism may be gone, but I can't name a fixing commit. Settle with: Home vs Summary side by side on a live stop-breach card (or a git bisect of the 11-03 report).
Remaining open: unknown.

### HookNearCap — LIVE (process row; config unchanged)
`.claude/hooks/pre_tool_checks.py:184` `_PYTEST_TIMEOUT_SEC = 900`; worker default `max(2, (os.cpu_count() or 2) * 3 // 4)` (:601) with `DRISHTA_HOOK_PYTEST_WORKERS` override (:587-598). `dfa2ea32 test(hooks): warm the AST cache before xdist workers start` exists and touches `tests/_ast_cache.py`; `tests/test_sizing_ratchet.py:21` already uses `parse_file_cached`. `docs/test-results.md` latest run is 2026-10-12 (7676 tests, 237 s), so it holds no durations re-measure after the 2026-12-03 datapoint in the row. No later hook/timeout change. Settling it needs a `--durations` run at 5 workers on a quiet night (not done here).
Remaining open: re-measure and move the worst source-scan tests onto the shared AST cache.

### ScoreRoundResidual — LIVE
The one leg the row keeps open: `stock_analyzer/thesis_advisor.py:971-972` (row said :831, drifted): `f"Composite moved from {p_comp_f:.0f} to {c_comp_f:.0f} " f"({_BAND_LABEL.get(p_band, p_band)} → {_BAND_LABEL.get(c_band, c_band)})."` in the `band_crossed` branch, so 65.2 -> 64.6 still reads "from 65 to 65 (Buy → Hold)". `stock_analyzer/score_text.py:19 composite_score_text` exists but is not used there. (Other sites in the row are closed won't-fix per its own text; not re-judged.)
Remaining open: `thesis_advisor.py:971` (and the sibling non-crossed message :976 uses `:.0f` too, no band label so fine).

### SidebarNewsOverwrite — LIVE
`app.py:28735` `st.session_state["_sidebar_news"] = _news` (after `_news = curate_news_items(results)` for the analysed tickers) and `app.py:28748` re-assigns the LLM-rescored list; the Analysis page is the writer in addition to Home (`app.py:6899, :6920`). No separate key for analysed-ticker news.
Remaining open: use a separate key / do not overwrite the held-news key.

### DeadTwins — LIVE
All still defined with no production caller (grep of app.py, cron_runner.py, stock_analyzer for call sites finds none, only docstring mentions): `portfolio.py:364 def stop_ladder` (only `_render_stop_ladder` in app.py, a different function; constants.py:631 comment names it), `held_trim_owner.py:57 brief_sell_names_ticker`, `:74 brief_sell_tickers`, `:169 view_sell_tickers` (docstrings in `act_sell_mention.py:34`, `act_sell_cover.py:26,97`, `breach_recovery.py:17` still name them), `trim_sizing.py:150 earnings_week_trim`, `entry_eligibility.py:170 macro_hold`, `act_sell_mention.py:125 verified_sells` (docstrings :11, :225, :308, :331 still point at it). Tests may still call some (not checked).
Remaining open: removal / docstring repointing for all seven.

### NewsSlotColdAllClear — LIVE
`app.py:3600-3604`: `def _fill_news_slot(slot, items: list)`: `if not items: st.caption("No news found for current holdings.")`. 12 call sites pass `st.session_state.get("_sidebar_news", [])` (first at :27815, :32451, :33776, ...), so an unset key reads as all-clear.
Remaining open: pass `.get("_sidebar_news")` and branch on None.


---

## Group: Unslotted rows: staleness triage at HEAD d01423de

### LenientCashReaders — LIVE
All five readers still call the lenient `db.load_account_cash()` (db.py:6408; returns None for no-DB, no-row and failed read alike):
- app.py:7588 `_acct_cash = db.load_account_cash()` (Home leverage; handled via `cash_seen` False)
- app.py:21294 `_bl_acct_cash = db.load_account_cash()` (beta-trim leverage side-effect; `resolve_net_capital` then returns basis "unlevered" for None)
- app.py:21852 `_rgt_acct = db.load_account_cash()` (Risk Analysis cash/debit message, in a try)
- app.py:23054 `_mg_acct = db.load_account_cash()`, followed at ~23058 by `if _mg_basis == "unlevered": st.caption("📐 No margin debit on file — ...")` (margin-shock panel: a failed read worded as a fact)
- app.py:53348 `_me_acct_cash_row = _me_db.load_account_cash()`; `_me_cash = ... if _me_acct_cash_row else None`, then the "invested equity only" fallback (Modified-Dietz)
The strict loader exists (db.py:6433 `load_account_cash_or_none`) and is used only at app.py:3347 and app.py:43677 (Account page, AccountCashTwoState, `account_cash_state.py`).
NaN leg: `float(row.get("cash_balance") or 0.0)` (db.py:6425) lets a NaN through; the strict loader returns None for NaN, so the Account page reads UNREAD and hides the form (app.py:44005 `if _acct_state == account_cash_state.UNREAD: pass`). `save_account_cash` (db.py:6464) does no finite check. Whether a NaN can actually be stored depends on the form's own validation; not checked.
Line numbers drifted (~22627 is now 23054, ~20893 is now 21294, ~52915 is now 53348).
Remaining open: the two fact-wording sites (23054, 21294) still need the strict loader; the NaN lock-out leg is unchanged.

### LenientTradesAnalytics — LIVE
`db.load_trades()` (lenient wrapper; strict is `load_trades_or_none`, db.py:1470 / 2304) is still called at 19 real app.py sites: 7972, 17626, 35141, 35461, 35495, 38373, 39381, 40045, 41568, 44655, 45624, 51663, 52619, 52717, 54508, 54738, 55095, 55455, 55716 (plus 5 comment mentions). 16 other sites already use `load_trades_or_none`. Examples: app.py:38373 `_tr_trades_df = db.load_trades()` (Trade Journal history), app.py:44655 `_cvm_trades = db.load_trades()` (capital-vs-margin), app.py:54508 `_bf_trades_df = db.load_trades()` (rec-vs-trade matching).
Remaining open: the row's "fifteen" is now about nineteen; all still lenient. Whether any feeds a sell card was not re-checked.

### LenientTradesAnalytics note on cron
cron_runner.py:3719 `trades_df = db.load_trades()` (thesis lane) is also lenient; not in the row, mentioned for completeness.

### StopIntradayHidesExit — LIVE (all legs)
Core: `sell_card_owner.py` still ranks `stop_breach` first (docstring line 10 `stop_breach > deterioration_exit > sell_signal > deterioration_trim`; line 82 `return "stop_breach"`). The StopBreachNextOpenInSession commits (80b82cc5, 4130271c, 6ffbbc8b) added timing wording only; `grep breach_timing|is_watch_close|watch_close` in act_sell_cover, act_sell_mention, risk_off_pool, broker_qty_check, decision_bucket, sell_card_owner returns nothing.
Legs:
1. Movers badge LIVE: app.py:10790 `if "SELL" in _act_action or "Stop" in _act_action:` badge "⚠ SELL SIGNAL" (app.py:10791-10793). The WATCH_CLOSE action text is "WATCH THE CLOSE — Below Stop Intraday" (stop_breach_timing.py:396), which contains "Stop".
2. "Log this sell" LIVE: app.py:13908-13911 `_db_sell_shares = ... if _db_sell_kind in ("stop_breach", "deterioration_exit")`; button at app.py:13924 `trigger="RECOMMENDATION"`, `followed_intent="yes"` (app.py:13929 label); no `is_watch_close` check.
3. `_verified_act_today_sell_cover` LIVE: app.py:6005, built from `act_today_view` with no timing filter.
4. `decision_bucket.EXIT_KINDS` LIVE: decision_bucket.py:55 `frozenset({"stop_breach", "sell_signal", "deterioration_exit"})`.
5. `risk_off_pool._FULL_EXIT_KINDS` LIVE: risk_off_pool.py:48 `frozenset({"stop_breach", "deterioration_exit"})`; `broker_qty_check.FULL_EXIT_KINDS` LIVE: broker_qty_check.py:52 (same set).
Remaining open: all five legs plus the ownership ranking (owner: later; movers badge cheap).

### ExitBoxIntradayLabel — LIVE
The exit box labels by kind only: protective_resend.py:49-53 `_BOX_LABEL = {"stop_breach": "STOP BREACHED", ...}`; items built at protective_resend.py:425 and 441 carry `signal_type` but no `breach_timing`; notify.py:1080-1087 renders `tier = a.get("signal_type")` with no timing. The engine alert does carry `breach_timing` (headless_alert_engine.py:530 docstring) and the email directive uses it (protective_resend.py:234-247 `stop_breach_directive(..., timing=None)`), but the box label ignores it. Row's "~1076" is now notify.py ~1080.
Remaining open: label an intraday-only breach as watch-the-close in the exit box (with the box item carrying `breach_timing`).

### AfterHoursQuoteBreach — UNSURE
The decision branch exists as described: stop_breach_timing.py:234-238 `if p in (AFTER_CLOSE, CLOSED_DAY): ... return {**base, "when": NEXT_OPEN, ...}`, with no cause check. Code evidence on the price source: the yfinance leg (providers/yfinance_provider.py:445-470) uses `yf.download(period="2d")` daily bars with no prepost, so its price is the regular-session close and cannot be an extended-hours print; the Finnhub leg (providers/finnhub_provider.py:51-80) uses `/quote` field `c` (documented semantics not visible in code); FMP leg (fmp_provider.py:128) not read. `data.fetch_live_prices` (data.py:139) goes through the orchestrator, which merges sources.
Would settle it: a live Finnhub (and FMP) quote probe after 16:00 ET for a name that closed above a stop, to see whether `c` moves with after-hours trades.
Remaining open: the verification itself.

### ThesisRebuyOldThesis — LIVE
cron_runner.py:3725-3730 `_thesis_candidates = trades_df[(action == "BUY") & user_thesis non-blank & ticker.upper().isin(open_tickers)]`, then sorted newest-first and `.drop_duplicates(subset="ticker")` (3731-3738): no filter to the open episode. app.py:50093-50112 (AI Insights): `_buys = _tdf[_tdf["action"] == "BUY"]` newest first, `_thesis_by_ticker[_bt]` set from the first BUY row with a non-blank thesis in all history, while `_trade_date_by_ticker` comes from the newest BUY row regardless of thesis. No commit since 12-08 touched this (last cron_runner.py commits are unrelated).
Remaining open: owner call (limit to open-episode BUYs, or label the thesis's date).

### DailyLaneManualSkipOk — LIVE (accepted residual, by design)
cron_fire_day.py:35-47 `counts_as_run`: only `WEEKLY_FIRE_WEEKDAY = {"thesis": 6, "maintenance": 5}` (line 31) are off-day filtered; `want is None -> return True` for daily lanes. Called at cron_runner.py:5224. Added in 566cab26.
Remaining open: none planned (documented as an accepted residual).

### ThesisCoverageResidual — LIVE
`thesis_review_status._norm_tickers` (thesis_review_status.py:146-150) does `str(t).strip().upper()`, used by `lane_coverage` (153-194); the real candidate filter at cron_runner.py:3729 is `trades_df["ticker"].astype(str).str.upper().isin(open_tickers)` (no strip), while the coverage thesis list at cron_runner.py:3757 does `.str.strip().str.upper()`. Still divergent, and no "held ∩ thesis ∩ reviewable − reviewed" line exists.
Remaining open: one more log line or a strip in the filter (low risk per row).

### SplitBrokerAdjusted — LIVE
split_detector.py:114-126 `splits_after`: keeps splits dated strictly after `recorded_through`; `recorded_through_by_ticker` (129-155) reads only journal rows whose action contains "SPLIT". The only app.py writer of a SPLIT row is the Apply path (app.py:7427 `"action": "SPLIT"`; comment at 7422); no rebaseline path writes one (grep of app.py, db.py, scripts finds no other writer). Introduced by 51211c1f ("one journal-aware split decision"), which is the R5 C4 the row names.
Remaining open: write a SPLIT row / marker when a rebaseline crosses a Yahoo split.

### SplitRowRedated — LIVE
Same code: split_detector.py:120-126 `keep.append(d is None or d > recorded_through)`, and `recorded_through_by_ticker` takes the latest SPLIT row date per ticker (153-154). A deleted/redated SPLIT row, or a Yahoo split date moved past it, re-arms the flag. No mitigation added.
Remaining open: as the row (low, R5 residual).

### DQ-C7 — PARTLY
- Cause FIXED: 8369fc10 (2026-11-07) "fix(account): repair per-ticker daily snapshots with their account row" (N1 C7); account_snapshot_autorepair.py:10 "C7: after the account repairs it also reconciles the per-ticker `daily_snapshots`..." and :136 per-ticker reconciliation function; `scripts/daily_snapshot_row_repair.py` exists. Related: e816ed0a (2026-11-07).
- Still open: baseline unchanged, impossible_states.py:68 `"C7": (FROZEN, 3)`; the row's final step (read the exact C7 count via Q0 of docs/sql/impossible-states-audit.sql, lower the baseline in its own reviewed change, close the row) has not happened (last commits touching impossible_states.py: f916573e 11-22, c5c00aeb 11-14).
Would settle it: the exact C7 count from the live DB (Q0) or the latest Saturday data-quality email.
Remaining open: confirm count, lower baseline (if count is below 3), close row.

### ScanSlotEdt — LIVE
scan_freshness.py:41 `_SCAN_SLOT_ET = time(9, 45)`; used at :176 `t.time() < _SCAN_SLOT_ET` and :196 `slot_txt = _fmt_time(_SCAN_SLOT_ET)`; docstrings :165/:185 "about 9:45 AM ET". system_health.py:108 comment confirms "cron-scan 14:45 UTC = 09:45 EST / 10:45 EDT"; `_Lane("scan", ..., fire_hours_et=(12,))` at system_health.py:252. 46 occurrences of "9:45" across app.py/cron_runner.py/stock_analyzer (grep count). Not yet due (EDT starts 2027-03-14).
Remaining open: derive the slot per date; sweep the "9:45" strings, before 2027-03-14.

### RiskOffRegimeUnread — FIXED (status-cell tidy)
Every leg the row names is covered by the cited commits:
- Cron missing `spy_1y` error: headless_alert_engine.py:283 `errors.append("SPY 1y fetch failed")` (added in 5b1548d0, confirmed by `git log -S`).
- Regime unread now warns: 021a6f70 "fix(risk): say when the risk-off regime couldn't be read"; 0a4689ce "say 'partly known', not 'calm', when one regime leg is unread" (Summary / Risk Analysis); 53718e12 "never show an all-clear when the de-risk check couldn't run" (cron footer + red lane).
- Premarket lane red + email: cron_runner.py:1100-1111 `_log("RISK-OFF DE-RISK NOT CHECKED: ...")`, `failures.append("risk_off_unchecked -- " + ...)`; per-run regime log: cron_runner.py:917-918 `regime_read.log_text(...)` (regime_read.py:177-186 "risk-off regime: state=... trend=... vix=...").
- Brief carries `risk_off_unchecked` (daily_briefing.py:5467; app.py:16165).
Remaining open: nothing for this row; the row itself names the 30-min `_cached_vix` None leg as ScanMoversEmptyCached (a separate row, not judged here).

### CronStaleHeld — FIXED (status-cell tidy)
- Premarket leg: 5b1548d0 (2026-11-27) "turn the lane red when a held name wasn't really checked"; cron_runner.py:944 `_cov_failures = protective_coverage.lane_failures(...)`, protective_coverage.py:285-311 define `held_unchecked` / `held_cached` / `held_price_behind` failure text; cron_runner.py:915 logs coverage every run.
- EOD leg: 5c0ef753 (2026-11-27) "withhold a held name priced from the saved copy"; headless_alert_engine.py:2424 `withheld = set(protective_coverage.eod_withheld(coverage))`, payload `"eod_withheld"` (:2491); cron_runner.py:1672-1694 counts it as `partial_price_outage` ("{t} (saved copy only)").
Remaining open: only the siblings the row names, ExitSignalsCachedPrice and EodSavedCopyWriters (separate rows, not judged here).

### RefreshFailNoEpochBump — LIVE
app.py:3464 `_refresh_portfolio_cache_after_trade`: the outage branch (`if _outcome == "outage": ... return`, ~3520-3530) and the `except Exception as _exc:` branch (~3591-3600) set `_refresh_error` and null the budget cache but do not call `_bump_coord_epoch()`; the only call in the function is the success path at app.py:3563 (`_bump_coord_epoch()`; the only call site of it between 2724 and the end of this function per grep).
Remaining open: bump the epoch in both failure branches (own review).

### Up2 — LIVE
`use_container_width` at app.py:42771 (`st.dataframe(_aim_table, hide_index=True, use_container_width=True)`) and app.py:43633; `applymap` at app.py:40880 (`_pac_hm_df.style.applymap(_pac_color_cell)`). These are the only occurrences in non-test .py files. requirements.txt:1 still `streamlit==1.57.0`. Line numbers in the row are stale (39372/40234/37489 are now 42771/43633/40880).
Remaining open: fix in the PillowSt upgrade (scheduled).

### PillowSt — LIVE
requirements.txt:89 `pillow==12.3.0`, requirements.txt:1 `streamlit==1.57.0`; installed metadata `.venv/Lib/site-packages/streamlit-1.57.0.dist-info/METADATA` says `Requires-Dist: pillow<13,>=7.1.0` (confirms the not-fixable-by-Pillow-bump claim). No PIL import or `st.image` in app.py / stock_analyzer / cron_runner.py / scripts; the two `st.file_uploader`s accept `type=["csv"]` only (app.py:37714-37716 and app.py:45870-45873; row's ~34325/~42440 have drifted). Last requirements.txt commit is 4644ce53 (2026-11-01), so the upgrade has not been done. The 44th-alert and PyPI version claims and the Dependabot alert count can't be verified from code.
Remaining open: the Streamlit upgrade window (after R5, a Saturday late morning per the row).


---

## Group: mixedA triage result (HEAD d01423de; read-only)

All cited commits exist (git show --stat run): 0ca886a2, 49a9219a, a09f9cd7, d623da52, 07b45657, d1082a75, f68e16f7, 41653c8e, f9b2ed83, 5aedfb17, 1b1cf5ff, 7cfdac11, 92c36507.
Line numbers below are current (grep at HEAD); register line numbers have drifted.

### GrowReadyUnsized — FIXED
- Commit 0ca886a2 "fix(grow): say when a Grow Today pick has no size today" (adds stock_analyzer/entry_day_view.py, edits tone_freshness.py, signal_reconciliation.py, app.py).
- stock_analyzer/entry_day_view.py:49 `_CLEARED_NONE = "Cleared all 5 portfolio checks, but none has a size today"`; :160-165 `_header` (n_sized==0 / partial "N of M not sized today"); :53/:215-226 `_banner` (muted "None has a size today ... listed for reference, not as an entry today."); :56 `_CARD_TAIL = "Cleared every check, but not sized today"`.
- app.py:10866 `_grow_day = entry_day_view.day_state(...)`; app.py:12143-12147 banner text/muted from `day["picks_banner"]`; app.py:12262 `_v_one = entry_day_view.card_one_liner(_gp, day)`; the old hard-coded "ready to enter" text no longer in app.py (grep: only comment hits).
- Addendum (trend box "would otherwise be Ready" + double banner): 49a9219a. stock_analyzer/trend_hold.py:250/252 "Would otherwise be today's picks (n) — no size, not buy calls" / "...adds...". `trend_hold.banner` line 536 "would otherwise be Ready" is still used, but for the Watchlist box where it fits (the row only objected to its use on Grow Today).
- Remaining open: nothing. (GO_TAIL "Cleared to act within position-sizing rules." still exists at signal_reconciliation.py:41 by design; the row said the swap is at render, not in signal_reconciliation. The row's "check the 09:45 email copy for the same phrase" was a check, not a code leg.)

### AfterCloseNoHold — FIXED
- Commit a09f9cd7 "fix(grow): hold Grow Today after the close like before the open" (new stock_analyzer/session_phase.py, tone_freshness.py +121).
- stock_analyzer/tone_freshness.py:262-286 `_not_today_hold`: for a read from today's session, `if t < session_phase.session_close(today_d): return None`, else reason "today's session has closed", clears "on {next session} after the open", phase after_close. session_phase.py docstring: AFTER_CLOSE = 16:00 ET or `NYSE_EARLY_CLOSES` half-day close.
- Remaining open: nothing for this row. Named sibling "Watchlist/Analysis sizes after the close" is deliberately deferred and has its own register row WatchlistAfterCloseSized (docs/bug-register.md line 162); the User Guide (app.py ~49277) says they are "unchanged for now".

### CorrUnreadReasonNarrow — FIXED
- Commit 49a9219a (also touches stock_analyzer/corr_add_unread.py, 2 lines).
- stock_analyzer/corr_add_unread.py:46-48: "...the correlation map couldn't be built or read reliably), so this add is held until they can be."
- Remaining open: nothing.

### TrendUnreadCacheWording — FIXED
- Commit a09f9cd7 (touches trend_hold.py).
- stock_analyzer/trend_hold.py:61-62 `_CLEARS_UNREAD = ("the S&P 500 trend can be read — re-checked within a few minutes when you open this page")`.
- Remaining open: nothing. (The long User Guide paragraph at app.py ~49277 still says "re-checked every time you open the page" for the unread-trend case; the row cites only `_CLEARS_UNREAD`, so not a leg of this row; optional wording tidy.)

### TrendHeldOtherHidden — FIXED
- Commit 49a9219a.
- stock_analyzer/entry_day_view.py:437-451 `display_grow_for_disclosures` restores `trend_held_other` items (by `held_from`) to `overflow_picks` / `flat_day_held`; app.py:11797 `_disp = entry_day_view.display_grow_for_disclosures(grow)` feeds the overflow/flat-held renderers (app.py:11799 `_render_grow_flat_held(_disp, ...)`). tests/test_grow_held_cards_c3.py:603-613 pin it.
- Remaining open: nothing.

### HeroToneVsTrendHold — FIXED
- Commit 49a9219a.
- stock_analyzer/entry_day_view.py:168-181 `_held_hero_line` ("New entries held: {reason}." + `trend_hold.hero_clause(...)`); :256/:262 set `hero_line` in `day_state`; app.py:10955-10958 the tone card appends `_grow_day['hero_line']`. (Implemented in `entry_day_view.day_state`, not inside `tone_card_view` as the row proposed; behaviour delivered.)
- Remaining open: nothing.

### TrendHeldCardsGreyed — FIXED
- Commit 49a9219a (tests/test_grow_held_cards_c3.py +767).
- app.py:11545-11600 `_render_grow_trend_held`: greyed cards (`opacity:0.6;filter:grayscale(0.75)`, "Held" chip) built from `entry_day_view.held_card_view`, ▶ Analyze only, no size/trade button; `trend_hold.grow_held_heading(...)` heading; trend_hold.py:436/:479 `trend_held_other` fold.
- Remaining open: nothing.

### UnsizedCardGoColour — FIXED
- Commit 49a9219a.
- app.py:12262-12265 `_v_one_clr = "#fbbf24" if entry_day_view.card_line_is_unsized(_gp, day) else _vc` (entry_day_view.py:~322 documents the amber line).
- Remaining open: nothing visible in code (the "Go badge stays on an unsized pick" question was "decide whether"; the amber line was the stated fix).

### PicksBannerNoneGreen — FIXED
- Commit 49a9219a.
- app.py:12143-12147: `_pb_bg, _pb_bdr, _pb_fg = (("#1f2937", "#6b7280", "#9ca3af") if (_pb is None or _pb["muted"]) else (green...))`.
- Remaining open: nothing.

### WatchlistOfflineMislabel — FIXED
- Commit d623da52 "fix(watchlist): name the real cause when a Ready to Enter check is off" (new stock_analyzer/watchlist_offline.py).
- stock_analyzer/watchlist_offline.py:86 `def decide(*, brief_offline, grow_sectors, risk_high_alerts, risk_coverage)`; app.py:32656-32665 `_wl_offline = watchlist_offline.decide(...)` -> `st.warning(...)`; app.py:30814 `watchlist_offline.analysis_context_note` for 📈 Analysis. grep for "Visit the Portfolio page first" / "rebuild the briefing" in app.py and stock_analyzer/*.py: no hits.
- Remaining open: nothing.

### HeldFlatOverflowHeaders — FIXED
- Commit d623da52.
- stock_analyzer/trend_hold.py:333 `HELD_OVERFLOW_HEADER`, :337 `flat_held_note`; app.py:11483 `trend_hold.HELD_OVERFLOW_HEADER if _held_note else _hold_reasons.OVERFLOW_HEADER`; app.py:11799 `_render_grow_flat_held(_disp, held_note=trend_hold.flat_held_note(...))`; tests/test_tidy_wiring_pass2.py:129-160 pin the wiring; the invariant test (non-trend holds empty overflow/flat_day_held) is at tests/test_grow_held_cards_c3.py:~573-613 (added by d623da52).
- Remaining open: nothing.

### TrendAsOfEveningWording — FIXED (Analysis per-name line deliberately unchanged)
- Commit d623da52 (first commit with `_AFTER_CLOSE_READ`).
- stock_analyzer/trend_hold.py:67 `_AFTER_CLOSE_READ = "today's close is read tomorrow"`; used in `also_clause` (:209-221), `hero_clause` (:277-287), `banner` (:526-541); app.py:32964 passes `after_close=session_phase.phase(_now_et()).get("phase") == session_phase.AFTER_CLOSE` for the Watchlist box.
- Remaining open: nothing. The 📈 Analysis per-name hold line is intentionally NOT extended (gate-ledger reason text; TrendLabelTextDrift), stated in the status cell as a decision, not an open leg.

### ToneExceptNoReadAt — FIXED
- Commit d623da52.
- app.py:8717-8720 except fallback `"tone_read_at": _now_et()` (comment "ToneExceptNoReadAt"); app.py:8925 second fallback `"tone_read_at": _now_et()}   # ToneExceptNoReadAt (sibling)`.
- Remaining open: nothing.

### ScorecardBudgetDash — FIXED
- Commit 0ca886a2 (first adds `scorecard_no_size_text`).
- app.py:29244 `_sc_shares = entry_day_view.scorecard_no_size_text(...)` in the last branch; entry_day_view.py:~455-470 returns "—" plus the budget reason.
- Remaining open: nothing.

### BuyWindowSplit — PARTLY (Part 2 still open)
- FIXED legs: Part 0 (User Guide truth fix) d623da52: app.py:49267 "**Two places issue buys: Grow Today and 📋 Watchlist's Ready to Enter** (corrected 2026-12-01 ...) They share the one daily new-position budget". Part 1a-i `d1082a75` (constants.py:182 `BUDGET_PARTIAL_MIN_FRACTION = 0.25`); 1a-ii `f68e16f7` (stock_analyzer/budget_room.py); 1c `41653c8e` (stock_analyzer/morning_email.py); 1b `f9b2ed83` "let the owner release an emailed size, not buying today" (budget_room.py:44/101/171/221 "Not buying today"). Plan Status line (docs/plans/one-buy-window.md:3) says "Part 1 is complete; Part 2 waits behind LeverageLimits B (register R9)".
- LIVE leg: Part 2, the single window (Grow Today absorbs the Watchlist ENTER NOW lane, ranked and budgeted in one pass). grep "Sized in the Watchlist lane" / "watchlist_lane" in app.py and stock_analyzer: no Part 2 code (only an unrelated `watchlist_lane_checks` hit). Also BuyWindowSplit Q2 "release an unused emailed size" is covered by 1b (manual); R1 auto-release is explicitly deferred to Part 2.
- Remaining open: Part 2 (one-window lane; plan docs/plans/one-buy-window.md §Part 2, queued R9 behind LeverageLimits B).

### ReadoutDefsTidy — FIXED (all 5 items fixed or closed by decision)
- (1) fixed R3 C6 commit 92c36507 "fix(ledger): write no pre-open Watchlist ledger rows of any kind": app.py:32915-32923 passes `now_et=_now_et()` to `build_watchlist_suppression_rows`; gate_ledger.py:313-361 `now_et` handling (pre-open writes nothing).
- (2) cron_runner.py:4388 `withdrawn={package.get('n_withdrawn', 0)}` in the monthly log line. (3) stock_analyzer/intelligence_report.py:424 `withdrawn the same day = {package['n_withdrawn']}` (both added in c02a3b5b, 2026-11-29, a bundled commit).
- (4) closed accepted, (5) closed by design (decisions recorded in status cell; nothing to code).
- Remaining open: nothing.

### SellSizeJournalSharesSiblings — FIXED (closed; remainder split to its own row)
- Act Today Review trims: commit 5aedfb17 "fix(sell-cards): broker line on Act review trims; honest 2nd-sector band": app.py render calls `broker_qty_check.review_card_line(_db_rev, _bq_map, fmt=_bq_fmt)` when `in_act`; stock_analyzer/broker_qty_check.py:298 `review_card_line`.
- The un-done standing surfaces (Signals, Catalyst Watch, Rebalancer, Tune-up, Risk Analysis, Awareness-lane Review trims, Log-this-trim prefill) live in register row BrokerLineStandingSurfaces (docs/bug-register.md line 192, "Open (R7)"), so this row can close.
- Remaining open: nothing in this row (tracked by BrokerLineStandingSurfaces).

### DetCardsUnreadJournal — FIXED
- Commit 07b45657 "fix(sell): one sell card per name, and say when Robinhood disagrees" (adds sell_card_owner.py).
- stock_analyzer/sell_card_owner.py:139-153 `peak_caveat`: "The trade journal couldn't be read, so this peak is the highest close of the last {n} sessions ..."; used at daily_briefing.py:3644 and :4179 (and headless_alert_engine.py:721); app.py:6840 sets `bundle["peak_basis"] = sell_card_owner.peak_basis(_hd_trades is not None, _lots)`.
- Settling grace fails safe: stock_analyzer/exit_advisor.py:205 `in_settling = age_days is not None and age_days < POSITION_SETTLING_DAYS` (None never yields settling); daily_briefing.py:4247-4258.
- Remaining open: nothing.

### MRVLActed — FIXED in code (status cell wants one live sighting)
- Weekly: commits 78791beb + 6c992ffb (2026-11-18); monthly: a09856a2 + a08f2f2f + 51c0e4ed (2026-11-18). constants.py:1839 `ENTRY_CALL_ACTION_WINDOW_TRADING_DAYS = 2`; stock_analyzer/entry_call_action.py:6/:177 uses it; stock_analyzer/debrief_entry_calls.py (weekly) and monthly_entry_calls.py exist and are wired in intelligence_report.py:51/216/365-391/640.
- The only thing the status cell still waits on is "once the 12-06 email is seen": that is a live observation, not a code leg (docs/live-checks.md line 14 says the 12-06 thesis run was killed and the Weekly Debrief / Monthly report are to be regenerated by Sat 12-12). UNSURE-only-on-that-point; code-level it is fixed.
- Remaining open: owner's live read of a regenerated weekly debrief / November monthly report (docs/live-checks.md).

### DebriefEnterNow — PARTLY
- FIXED legs (causes 1-2): commits 78791beb/6c992ffb (2026-11-18). grep of debrief_advisor.py for the old two-type filters returns nothing; `enter_now` handled via entry_call_action (`already_held` excluded, entry_call_action.py:11/:107); weekly carry-over in debrief_entry_calls.py. Sibling filters at debrief_advisor :564/:679 fixed (no `("new_pick","add_winner")` left in that file).
- LIVE leg (cause 3): no bullet for a trade made without / against an app signal. grep debrief_entry_calls.py / debrief_advisor.py for "against" / "no matching call" / "unprompted": nothing relevant. docs/plans/acted-rule-and-report-periods.md:3 and :114: "C5 ... still open" (queued R7).
- LIVE legs (kept/deferred sibling two-type filters, line numbers drifted): app.py:9414 (kept), app.py:35465, :41497, :54512 (Phase B / C6), app.py:54652 and stock_analyzer/personalized_discovery.py:75 (kept same-day). All still `("new_pick", "add_winner")`. C6 (ActedRuleSiblings) is "waiting" per the plan Status.
- Remaining open: cause 3 / plan C5 (unmatched-trade + sold-against-reading bullets); C6 siblings at app.py:35465, :41497, :54512 (decision per row: Phase B).

### SlidingStopTidy — FIXED (all 10 items verified)
- (1) stop_basis_notice.py:173 "its stop is now on its full-history basis at ..."; (2) :145 `saved_avg ... != now_avg: continue` in `drop_rows`, `carry_row_seen` copied at held_stop_wiring.py:605; (3) :213-216 own header "while the trade journal can't be read" for all-unreadable; (4) cron_runner.py:995-1010 try/except, appends `held_stop_basis: notice failed (<Type>)` to failures (commit 51211c1f); (5) held_stop_view.py:66-74 `_saved_label` prefers floor label, portfolio.py:734-735 "Stop Saved Label" / "Stop Ratchet Label"; (6) held_stop_view.py:186 `explainer_intro`, rendered at app.py:1909-1910; (7) held_stop_carry.py:52 "WIRED (SlidingStop C3 / C4)", no "NOT WIRED" left; (8) stop_basis_notice.py:236 "the full-history stop can return once the shares agree"; (9) held_stop_wiring.py:82-84 `NOTE_NO_TRAIL_CARRIED` "... and the saved stop can be checked."; (10) app.py:6661 "18 `_alert_ph_*` placeholders" (blame 7cfdac11; 18 `_alert_ph_x =` declarations counted).
- Commits: items 1-3,5-9 = 1b1cf5ff (R5 C3), item 4 = 51211c1f, item 10 and the item-6 render = 7cfdac11.
- Remaining open: nothing.

### Summary (mixedA)
- Fully fixed (status-cell tidy, close): GrowReadyUnsized, AfterCloseNoHold, CorrUnreadReasonNarrow, TrendUnreadCacheWording, TrendHeldOtherHidden, HeroToneVsTrendHold, TrendHeldCardsGreyed, UnsizedCardGoColour, PicksBannerNoneGreen, WatchlistOfflineMislabel, HeldFlatOverflowHeaders, TrendAsOfEveningWording, ToneExceptNoReadAt, ScorecardBudgetDash, ReadoutDefsTidy, SellSizeJournalSharesSiblings, DetCardsUnreadJournal, MRVLActed (code; pending a live sighting), SlidingStopTidy.
- Named leg open: BuyWindowSplit (Part 2), DebriefEnterNow (cause 3 / C5 + sibling filters / C6).


---

## Group: mixedB triage result (HEAD d01423de, read-only)

Summary: 21 rows. 16 FIXED (status-cell tidy), 5 PARTLY (named open leg each), 0 LIVE/OBSOLETE/UNSURE as a whole.

### CorrNoneProceeds — FIXED
- Commit `82e7a30c` (2026-11-30, feat(entry): hold new entries on a falling S&P 500 trend; body: "Also CorrNoneProceeds (owner Q5) ... an add is held when the G-25 or G-26 correlation map couldn't be built (corr_add_unread)"). `git log` on stock_analyzer/corr_add_unread.py: `82e7a30c`, `49a9219a`.
- stock_analyzer/daily_briefing.py:1384 `if corr_add_unread.decide(pair_add_blocks, cluster_add_blocks, corr_gate_wired) is not None: return "CORR_UNREAD"`; :3059-3075 appends to `entry_held_adds` with `"check": corr_add_unread.CHECK_UNREAD` (a hold, not a caption).
- The "rare edge" (cluster fired, add map None): app.py:9784 `corr_add_unread.structural_unverified_text(_cluster_add_blocks)`; corr_add_unread.py:70-79 says "...add-to-winner suggestions are held until it can be" when map is None, "Couldn't verify which..." when `{}`. Wording differs from the row's suggestion but the false "are paused" claim is gone.
Remaining open: nothing. (Row's status cell already says FIXED.)

### RegimeDisplayTidy — PARTLY (3 of 4 fixed; leg 4 is "watch only", not a defect)
- (1) FIXED `a49e6496` (2026-12-04, fix(risk): show an unmeasured regime as unknown, not steady or calm). stock_analyzer/regime_read.py:138 `posture_icon` returns `_UNKNOWN_ICON` unless `regime_state == "measured"`; :158 `posture_color`. Used at app.py:17754 (Summary), app.py:20541 and :20565 (Risk Analysis).
- (2) FIXED `e9e7b9e4` (2026-12-03, fix(home): keep the Brief up when the S&P 500 read fails; introduced `sell_check_notice.header_short` in app.py and `unchecked_short` in home_dock_digest). app.py:14906-14907 `_sc_short = sell_check_notice.header_short(_sc_items)` -> header `"⚠️ Act Today — " + _sc_short`; risk_off_check.py:44-45 `SHORT_FULLY = "de-risk check couldn't fully run"`; home_dock_digest.py:164-166 `"⚠️ " + unchecked_short`. (The old "couldn't run" literal at home_dock_digest.py:169 remains only for a digest memoised before C4b, by design.)
- (3) FIXED: regime_read.py:240-245 "Neither VIX nor the S&P 500's 1-year history could be read" prints only when `trend == UNREAD and vix == UNREAD`; the too-short + VIX-unread case has its own text at :236-239.
- (4) no hysteresis: no code found (grep "hysteresis" in regime_read / risk_off paths returns only signal_hysteresis, protective_resend, unrelated). Row itself says "watch only; log if seen".
Remaining open: (4) watch item only (no code change planned, nothing observed).

### DetSpyFail — FIXED (both legs)
- Cron leg: `021a6f70` (2026-11-27, fix(risk): say when the risk-off regime couldn't be read; G-36). cron_runner.py:944-949 `protective_coverage.lane_failures(..., deterioration_basis=..., deterioration_error=..., risk_off_error=...)` -> failures; stock_analyzer/protective_coverage.py:326-340 emits `deterioration_depth_only` / `deterioration_failed` / `risk_off_failed`.
- Home leg (the "Open: DetSpyFail-Home, batch 3C" in the status cell): `e9e7b9e4` (2026-12-03). app.py:8145 `_home_spy_6mo = _cached_spy("6mo")` guarded once per run (:8151 `= None` on failure); app.py:8242 `protective_coverage.deterioration_basis(_home_spy_6mo)`; daily_briefing.py:5475 `"deterioration_basis": protective_coverage.deterioration_basis(spy_df)`; header via sell_check_notice (app.py:14906). Register row DetSpyFail-Home (line 326) itself says FIXED 2026-12-03 by 3C C4b.
Remaining open: nothing. Status cell is stale ("Open: the Home leg"): that leg shipped. (Siblings named in DetSpyFail-Home: ExitSignalsDepthOnlyRs, separate row.)

### CostOnlySig — FIXED
- `24cea017` (2026-12-05, fix(brief): rebuild Home's Brief when only the cost basis changes). app.py:8186-8190 `home_currency.holdings_signature(holdings)` and `_coord_epoch()` are in `_synth_sig`; stock_analyzer/home_currency.py:67-86 signature = (ticker, shares, `_cost_token(r.get("Avg Cost ($)"))`, Asset Type). Summary Scorecard key `journal_match_view.journal_signature` at app.py:18237.
Remaining open: nothing. (Row's status cell has "Open" prefix + "Fixed 2026-12-05"; tidy.)

### RedeployHeadlineGates — FIXED
- Earnings leg: `56ff9505` (2026-11-28, feat(earnings): hold a new buy when the next earnings date is unconfirmed).
- News + missing-bundle legs: `a662be76` (2026-11-29, fix(buy-check): run one buy check before a redeploy headline calls entry); stock_analyzer/redeploy_buy_check.py:417-431 runs `entry_eligibility.entry_check(bundle=bundle if b_ok else None, ..., checks=(check_stale, check_macro, check_news, check_earnings, check_journal, check_trend))`; app.py:2960 `_redeploy_buy_check`, called at app.py:14445 (Home Rebalance) and app.py:20065 (Signals).
Remaining open: nothing (macro leg was "MacroGap f/u", separate row).

### OvernightCaches — FIXED
- `4659a0c0` (2026-12-06, fix(home): stop other pages showing yesterday's Home results as current): app.py:4010-4019 module-top `home_currency.plan_expiry(...)` pops the Home-produced keys on an ET date change / 09:30 open and sets `_snapshot_expired_from`; home_currency.py:191-214 `expiry_keys` / `plan_expiry`; stamp written at app.py:6578.
- `e43f0a14` (2026-12-06, fix(summary): no green all-clear from a Brief built before a change): app.py:17107-17109 `home_currency.memo_state` / `summary_act_mode` before "Nothing to act on today" (:17181); app.py:18383-18390 weekly thesis write gated by `home_currency.thesis_write_allowed`.
- 5a legs (`_home_dock_digest`, `_last_held_data`) covered through expiry_keys (coord_freshness registry "home" producer keys; `_home_dock_digest` registered at coord_freshness.py:217).
Remaining open: nothing.

### ReentryWashSale — FIXED (shipped as the owner ruled: warn then measure, no hold)
- `ade028a0` (2026-12-02, feat(journal): note a wash-sale re-buy on every buy surface): new stock_analyzer/wash_sale_note.py (imports `TAX_WASH_SALE_DAYS` at :40; window start `buy_date - timedelta(days=TAX_WASH_SALE_DAYS)` :79); used at app.py:2894-2899 and cron_runner.py:2726-2737.
- `83d3225f` (2026-12-02, feat(readout): add the re-buy-after-loss readout): stock_analyzer/rebuy_after_loss_readout.py (uses `TAX_WASH_SALE_DAYS` :229).
- The original defect "no buy surface checks the wash-sale window" is gone; the "never blocks" part is the owner decision, not a bug.
Remaining open: nothing (any hold is gated on the readout, 2027-02-15 review).

### ThesisReviewNoToday — FIXED
- `95689523` (2026-12-01, fix(thesis): tell the AI review and the thesis draft today's date). stock_analyzer/thesis_advisor.py:54 prompt rule "compare every date ... with today's date. A date before today has passed"; :120-123 and :583 `Today's date: {inputs['as_of']} (US Eastern).`; :570 draft prompt "name a catalyst date only if it is today or later".
- Draft caller no longer passes Yahoo's raw date: app.py:35621 `catalyst=_ta_auth.authoring_catalyst(_b, _today_et())`.
Remaining open: nothing (sibling ThesisReviewTidy is a separate row).

### MacroAff f/u — PARTLY
- Leg 1 FIXED: `35a9f254` (2026-11-27, fix(brief): defer a macro or risk-off trim only to a real covering sale). daily_briefing.py:4673 `_macro_cover = act_sell_cover.sell_cover_summary(act_today, [])`, :4714 `macro_trim_target.pick(...)`; act_sell_cover.py docstring: kind `risk` (attribution ticker) is "Never a sell".
- Leg 2 LIVE: "a stop breach resolved by a live recovery still counts as reduced at build time". The macro card is built at Brief build from raw `act_today` (daily_briefing.py:4673), including a stop_breach for the name; its text "Not {t}: today's Act Today call already sells all of it." comes from stock_analyzer/macro_trim_target.py:178 (`skipped_sentence`). At render, act_today_view demotes a recovered breach, but stock_analyzer/breach_recovery.py:17-19 and :49-54 explicitly leave the cross-name macro card "as built" (`_EXCLUDED_ACT_KINDS` includes "macro"; owner Q2: "a recovered name never becomes the pre-event / risk-off pick mid-day"). act_today_view.py:205-211 only refreshes macro wording via `refresh_macro_card` for a released event, not for a recovered breach. So the "Not T: ... sells all of it" sentence stays on the card after the breach is demoted.
Remaining open: leg 2: the macro card's "Not T" skip sentence and its pick keep counting a recovered breach as a sale (design: daily_briefing.py:4673 build-time cover; macro_trim_target.py:178 text; breach_recovery.py:17-19, :49-54 keeps macro as built).

### GrowTodayStaleToday — PARTLY (Grow Today + redeploy legs fixed; emails / Signals leg unswept)
- Grow Today leg FIXED: daily_briefing.py:1520-1529 `_bear_when = tone_freshness.session_phrase({"as_of": market_context.get("tone_read_at")}) or "today"` and `f"S&P 500 {sp500_pct:+.2f}% {_bear_when} — market in risk-off mode."`; tone_freshness.py:165-177 `session_phrase`. (Pickaxe on first intro not run for this leg; code at HEAD shows fixed behaviour. Legacy context with no read time keeps "today" by design.)
- Redeploy leg FIXED: entry_posture.py:330-338 uses `session_phrase` for Protect Mode ("... {when}, risk-off at ...").
- Emails / Signals leg: no specific live instance identified. Candidates only: stock_analyzer/notify.py:807 (subject "market pullback today"), :822 ("S&P 500 closed {idx:+.1f}% today", render_pullback_email, called from cron_runner.py:1999 on the lane's own day). Grep of app.py / signals / notify for an S&P figure + "today" found no other candidate. The row's own text says the sweep of emails and 📡 Signals is still to do; the code cannot show whether those can print "today" over a prior-session figure (needs a read of each lane's run time vs session).
Remaining open: the sweep of emails (notify.py:807 / :822 and other email renderers) and 📡 Signals for "today" over a prior-session figure. UNSURE whether any instance exists.

### HomeToneAfterClose — FIXED
- `a09f9cd7` (2026-12-01, fix(grow): hold Grow Today after the close like before the open). app.py:10388-10407 `_brief_freshness_watchdog`: `if session_phase.rerun_due(_wd_basis, _wd_now, st.session_state.get("_brief_phase_rerun_key")): ... st.rerun(scope="app")`, runs outside market hours (before the open/age check).
Remaining open: nothing.

### ToneCacheNoAge — FIXED
- `4659a0c0` (2026-12-06). stock_analyzer/home_currency.py:157 lists `"_market_tone_cache"` in the extra expiry keys; `expiry_keys()` (:191) feeds `plan_expiry` executed at app.py:4010-4019, so the key is popped at an ET date change / the 09:30 open and readers see None.
Remaining open: nothing.

### EmailBodyBgStripped — FIXED (code); live inbox check is owner's
- `87975a60` (2026-12-01, fix(email): keep the dark email background when the inbox strips body). stock_analyzer/notify.py:422-430 `_dark_shell` wraps in a table cell (`bgcolor="#0c0a09"`); used by `render_alert_email` :667, `render_test_email` :696, `render_pullback_email` :816, `render_buy_picks_email` :905, `render_daily_action_email` :1308, `render_intraday_entry_email` :1466, `render_watchlist_entries_email` :1846 (all seven named).
Remaining open: nothing in code. Row says "Live check owed: an email seen in the Yahoo inbox" (a screenshot leg, not a code leg).

### PlaybookEmptySilent — FIXED
- `c02a3b5b` (2026-11-29, fix(thesis): stop Re-evaluate saving a review built on no evidence; the Batch 5a commit, item D). stock_analyzer/playbook_trend_view.py:94-106 `empty_caption()` (thresholds from constants); app.py:5535-5538 `else: st.caption(_pv.empty_caption())`.
Remaining open: nothing.

### HideValuesText — PARTLY (phase A shipped; phase B and one logged leg open)
- Phase A FIXED: `1a9ee392` (2026-11-25, fix(privacy): hide the owner's money app.py formats behind Hide values). app.py:1280 `_m`, :1295 `_m_dol`, :4027 `st.session_state.setdefault("_privacy", True)`.
- Phase B LIVE (not built, deliberately): docs/plans/hide-values-advisor-text.md line 3: "PAUSED until a fresh owner go ... phase B (this plan, C0-C6) is not built"; CLAUDE.md lists "Hide values phase B" under "Paused until a fresh owner go". `text_fmt.mask_plain_usd` (text_fmt.py:59) exists for Catalyst Watch only.
- Owner 2026-11-27 leg LIVE: 📈 Analysis scorecard prints share count unmasked: app.py:29224 `_sc_position = f"{int(_sc_held.get('Shares', 0))} sh @ ${_avg_cost:.2f} avg"`, :29235 `_sc_shares = f"{int(_sc_held.get('Shares', 0))} held"`, placed in the row dict at :29292 / :29296 with no `_m(...)` or `_privacy` handling in that block. (The "Shares held 10" tile not located by grep for "Shares held".)
Remaining open: phase B (advisor text money markers, paused by owner) and the Analysis share-count leak (app.py:29224, :29235, :29292-29296).

### WeakLargeRound — FIXED
- `f4b00662` (2026-11-25, fix(brief): show a score near the weak-large line with one decimal). Current: stock_analyzer/daily_briefing.py:4516 and :4545 `f"{composite_score_text(score, WEAK_CONVICTION_SCORE)} < {WEAK_CONVICTION_SCORE} ..."` (later reflowed by `ca125edd`, 2026-11-26).
Remaining open: nothing.

### ScoreRoundSiblings — FIXED
- `cf4bbbe7` (2026-11-25, fix(text): show a score near a band edge with one decimal in 4 more places). Current code: rebalancer.py:306 `({composite_score_text(score)}/100, below {COMPOSITE_HOLD})`; earnings_advisor.py:418 `Composite score **{composite_score_text(score)}/100** is in the Sell zone`; beta_repair.py:543 `composite {composite_score_text(_comp, buy_gate)} is below the Buy gate`; thesis_card.py:435 `composite sits at {composite_score_text(comp)} — below the Buy band`.
Remaining open: nothing (rest of the class is row ScoreRoundResidual, not in this file).

### Text — PARTLY (one leg live: resistance levels below price)
- Fixed legs: `4964c1fa` (2026-11-03, fix(display): fix display wording found in the 10-29..11-02 live checks) introduced `text_fmt.share_word`; text_fmt.py:23 `share_word`, :32 `signed_dollars`, :69 `plural` exist. No "VADER" tile subtitle wording found in app.py user-facing text (only code comments at app.py:6904, :28109, :28737). "Earn Growth context" was closed won't-fix by the owner (per row).
- LIVE leg: resistance levels below price. stock_analyzer/targets.py:49-52 `local_highs = high[high == high.rolling(window, center=True).max()].dropna().tolist()` ... `resistances = sorted(local_highs, reverse=True)[:3]` (no price filter; only `nearest_resistance` at :56-57 filters by `current_price`). Rendered unfiltered at app.py:30979 (`for lvl in sr.get("resistances", []): st.markdown(f"🔴 `${lvl:.2f}`")`) and app.py:31177 (chart hlines, `[:2]`).
Remaining open: resistance list can sit below price (targets.py:52; app.py:30979, :31177).

### NavBadgeLag — FIXED (cross-day part) / closed by decision (one-run lag accepted)
- `4659a0c0`: expiry runs before the sidebar (app.py:4010-4019, sidebar starts after); sidebar reads `_n_danger_cache` / `_n_warning_cache` at app.py:4055-4059 with `None` -> `_sa_nav_offline` (grey "?"). The within-run one-run lag is accepted per the row ("Closed").
Remaining open: nothing (accepted cosmetic lag).

### BrokenThesisDaily — FIXED
- `c02a3b5b` (2026-11-29, Batch 5a item B). Both review saves pop the date key: app.py:50574 (after `_ai_db.save_thesis_review` at :50562) and app.py:50668 (checkpoint save at :50649, comment "BrokenThesisDaily"); reader at app.py:13626 `st.session_state.get("_broken_thesis_tickers_date") != _bt_today_iso` therefore re-reads on the next render.
Remaining open: nothing.

### RegistryGaps — FIXED
- `2d8ee71e` (2026-12-05, fix(coord): register five caches that read as permanently fresh). stock_analyzer/coord_freshness.py: `_home_synth_cache` :253, `_n_danger_cache` :268, `_n_warning_cache` :274, `_earnings_posture_alerts_cache` :282, `_judgment_opinions_today` :289 (labels :489-493).
- `_news_feed_cache`: still written at app.py:9658 and never read in app code; closed as by design per the row, pinned by tests/test_news_feed_tripwire.py:314 and tests/test_coord_freshness.py:336 / :572 (not a registry gap; listed in home_currency.py:159 expiry extras).
Remaining open: nothing.


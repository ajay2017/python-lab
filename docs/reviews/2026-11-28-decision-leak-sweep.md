# Decision-leak sweep — 2026-11-28

**Status:** read-only sweep run at `e341a4f1` (morning 2026-11-28) while another session shipped the buy-check batch; **re-assessed at `dc0c0f46`** (evening) after it closed. Second sweep after `docs/reviews/2026-11-26-decision-leak-sweep.md`. Rows are logged in `docs/bug-register.md` ("Order agreed 2026-11-28" and section A). Owner took every lead default ruling on 2026-11-28 (below).

Four lanes: A buy-gate × surface matrix, B readout data integrity, C disconnected data / Home memo, D sell side + cron. Excluded: every row already in the bug register, the CLAUDE.md queue and the 11-26 sweep.

**Verification:** "lead" = the Opus lead re-read the code; "agent" = reported by a lane agent and not re-read; verify before designing. Line numbers are at `dc0c0f46` and approximate.

**Ranking rule** (same as 11-25 / 11-26): can it lose money (a wrong buy, a hidden or weakened sell) → how often it can fire → is it silent; urgency = a fixed date.

## Re-assessment at `dc0c0f46` (evening)

| Finding | Result | Evidence |
|---|---|---|
| C3aC5NoPopulationFootnote | **Fixed** | `cc6ea023` added the C5 A, C5 B and C3a/C3b population lines (`docs/plans/entry-regime-check.md` ~64-66) |
| RedeployHeadlineGates (logged), earnings leg | **Fixed** | buy-check C3b `56ff9505` (`entry_posture._redeploy_earnings_text`); news / missing-bundle legs stay open |
| RegistryGaps new sites (`_broker_drift_cache`, `_day_shock_cache`, `_journal_match_cache`) | **Withdrawn** | deliberately exempt (`coord_freshness.py` ~483 comment) and pinned in `tests/test_coord_freshness.py` `_SELF_CONSUMED_BY_PRODUCER`. Nit only: `_day_shock_cache` is labelled "Home only" there but 🧾 Summary reads it for its ⚡ marker (app.py ~17508); the cross-midnight leg is OvernightCaches |
| ThesisPartialDropStale | **Re-scoped to low** | the lane staying green on a partial LLM drop is an owner decision (2026-10-12, D-M2 NB-8; `cron_runner.py` ~3318). Left: a held-over verdict shows no age |
| DetExitUnderSell | **Wider** | C3c's `daily_briefing._earnings_unconfirmed_items` (~3326) also reads `risk_off_pool.full_exit_names`, so a name shown with the weaker Sell card also loses its unconfirmed-earnings caption |
| Everything else | re-verified open | file:line below |

## Owner rulings 2026-11-28 (every lead default taken)

1. **Protective re-send:** an open protective call is re-sent every trading day until it clears, and on worsening; the subject says "still open, day N". EmailStopNoRecheck is decided with it.
2. **AlphaAnchorMismatch:** both legs from the rec-date close, as a dated amendment to the go-live pre-registration before the ~12-15 run; the old definition reported once alongside.
3. **G06LaneMerged:** Grow Today beta holds get their own gate id (no DDL); the readout re-labels existing Grow Today G-06 rows by lane.
4. **LedgerMeanFirstEpisode:** the ledger mean is per episode (3-session gap, as the Enter Now readout); show old and new at the ~12-10 look.
5. **SameDayWithdrawnCall:** a call held later the same day grades "withdrawn", not "skipped".
6. **EnterNowGoLiveIncludesHeld:** keep held names in the go-live verdict as pre-registered; print a held-excluded split marked post-hoc.
7. **DetExitUnderSell:** a deterioration EXIT beats a Sell signal on the same name; the Sell reason rides on it.
8. **IndexEtfRelStrengthNoise:** parked.

## Batches, in fix order (one commit each)

| # | Batch | When | Design |
|---|---|---|---|
| 0 | File this sweep (docs) | 2026-11-28 | — |
| 1 | Protective email reaches the owner | next build | rulings settle it |
| 2 | Readout definitions | land by ~12-04 (12-06 monthly email, ~12-10 ledger, ~12-15 go-live) | rulings settle it |
| 3 | Sell cards: one per name, right size | after 2 | planner (share count) |
| 4 | One buy check on every buy surface | after 3 | planner |
| 5 | Thesis verdicts + freshness off Home | Tier 4 slot | — |

Each code batch is one commit (one full-suite run) with its requirements / architecture / User Guide sync inside it, so pre-push is skipped. Every batch touches a protective, gate or DB-write path → Opus reviewer.

### Batch 1 — protective email reaches the owner

Files: `cron_runner.py`, `notify.py`, a new pure module for the re-send decision.
- **ProtectiveEmailOncePerSet** (lead) — the premarket lane skips when `fp == state["last_fingerprint"]` with no date check (`cron_runner.py` ~991); `_fingerprint` (~299) is sorted `kind:ticker`. An unacted stop breach or risk-off trim is emailed on day 1 only; a deeper breach reads "unchanged". The buy / watchlist / intraday lanes (~2786 / ~2864 / ~3050) check date and fingerprint. Ruling 1.
- **BuyEmailExitBoxBlind** (lead) — the 09:45 "handle exits first" box (`_resolve_exit_alerts_for_email`, ~2384) reads `exit_signals` EXIT / TRIM; `exit_signals` only gets deterioration tiers and RISK_OFF (and RISK_OFF is filtered out), never a stop breach. Day 2 of an ignored breach gets only "GO — BUY X". Fix shape: the box reads today's protective set.
- **EmailSendFailGreen** (lead) — `_send_email` returns False on a Resend error or a missing key / address; the premarket lane logs "email not sent — state NOT saved" and returns 0 unless another failure was recorded (~1013-1020). 08:00 is the only slot, so nothing retries and System Trust stays green. Same pattern: pullback ~1649, morning action ~2815, watchlist ~2894, intraday ~3083. Fix: a non-empty protective set that wasn't delivered = lane failure.
- **IntradayNoUnpricedLine** (lead) — the 11:30 lane never passes `sector_unpriced.email_line` (only the 09:45 lanes do, ~2793 / ~2875); `notify.render_intraday_entry_email` has no parameter for it.
- Folds (logged): EmailStopNoRecheck, HeldStopFooterNoAlert.

### Batch 2 — readout definitions (date-forced)

Files: `predictive_analytics.py` (or a readout-local anchor), `gate_ledger.py`, `gate_ledger_readout.py`, `scripts/enter_now_regime_readout.py`, `entry_call_action.py`, `recommendations_history.build_enter_now_rows`, plan footnotes.
- **AlphaAnchorMismatch** (lead) — `forward_alpha_at_horizon` (~1143-1172): the stock leg runs from `price_at_entry` (the 09:45 / intraday / pre-open price), SPY from the rec-date close (`recommendations_history._spy_return_pct`). The call day's post-call move counts for the stock only (≈ −3 pp for a β 1.5 name on a −2% afternoon). Used by the go-live readout, `gate_ledger_readout`, `leading_bonus_readout`, `offense_attribution`, `judgment_grading`, `investigator`; the Predictive Analytics page shares it, so version it or change it in the readout path. Ruling 2.
- **G06LaneMerged** (lead) — since beta C2 (`4bdb27a0`) Grow Today writes G-06 (lanes `new_pick` / `add_winner`, `gate_ledger.py` ~73-84) beside Watchlist downgrade rows; `grade_by_gate` filters on `gate_id` only; the plan's promise (`beta-gate-scan-age-intraday.md` ~187, U3: "the readout splits by lane") was never built; the upsert key `ticker,rec_date,gate_id,source` (`db.py` ~3612) has no lane, so a same-day cron pair collides and the Watchlist row is lost. Ruling 3.
- **LedgerMeanFirstEpisode** (lead) — `_collapse_evaluable_by_ticker` (`gate_ledger_readout.py` ~220-249) keeps the earliest row per ticker across all history; a gate's mean never moves for a ticker suppressed again later, while counts use every (ticker, date). Moves G-06's −10.09%. Ruling 4.
- **WatchlistPreOpenFirstWriter** (lead) — the app's Enter Now capture (app.py ~31472-31494) has no pre-open guard (only the weekend / holiday drop in the DB write); `save_recommendations` upserts with `ignore_duplicates=True` on `ticker,rec_date,rec_type`, so a pre-open visit writes the day's row at the last-close price and the 09:45 cron row is dropped. Same class as ScanCacheAnyAge (fixed for Grow Today only). Fix: no app Enter Now write before 09:30 ET on a trading day, decided inside the pure row builder.
- **SameDayWithdrawnCall** (lead) — `entry_call_action.py` never reads `gate_suppressions`; a 09:45 call held later that day is graded "not acted" when the owner obeyed the hold, and the same (ticker, date) counts as a call and a suppression. Deadline: Sun 12-06 monthly email. Ruling 5; folds into ActedRuleSiblings.
- **EnterNowGoLiveIncludesHeld** — not a bug (matches the pre-registration "every logged call"); add the post-hoc held-excluded split. Ruling 6.
- **TrendVsLeadingWriterShift** (agent) — after beta C3 the cron (no bonus, `leading_sectors=[]`) usually first-writes `new_pick`, so the bonus cell becomes app-only marginal picks. Footnote before the ≈ 2027-01-15 re-run.
- **G32ShadowNoBonus** (agent) — `g32_shadow` is cron-only (no bonus ranking); `grow-today-rr-gate.md` ~68's coverage line names movers + G-01 only. One-line footnote before the early-December readout.

### Batch 3 — sell cards: one per name, right size

Files: `daily_briefing.py`, `risk_off_pool.py`, `act_trim_fold.py`, `headless_alert_engine.py`, `exit_advisor.py`. Planner for the share-count part.
- **DetExitUnderSell** (lead) — `_act_today` adds the `sell_signal` card ("Reduce or exit") first; section 2.5 skips a ticker already present (`daily_briefing.py` ~3504-3510), so the deterioration EXIT ("exit most / all") card is dropped; the fold floor carries only `tier == "TRIM"` (~4475), so the Sell card can gain "At minimum, trim N"; `risk_off_pool.full_exit_names` counts the name as fully sold, and so does C3c's earnings caption (~3326); the 08:00 email says "Deterioration EXIT". Plan `brief-breach-restore-and-fold.md` Q7 promised a separate row. Ruling 7.
- **SellSizeJournalShares** (lead on the email; Home inferred) — stop-breach (`headless_alert_engine.py` ~419; Brief stop cards) and risk-off (`exit_advisor.py`) sizes come from journal `exact_shares`; no broker input; Home's `qty_mismatch` sits in Notices, not on the card. "Sell all 10" with 15 at Robinhood leaves 5 unprotected broker-only shares.
- Folds (logged): LadderPeakJournal addendum (an unreadable journal's 63-bar peak fallback can produce a false deterioration EXIT, emailed without a caveat), BrokerOnlyUnprotected, SplitFlagApp.

### Batch 4 — one buy check on every buy surface

**SHIPPED 2026-11-29** (F-324, `docs/plans/redeploy-buy-check-batch4.md`; new rows RedeploySoldToday / RedeployUnpricedSelf fixed with it; AnalysisSizesHeld = Batch 4b).

Files: `entry_posture.redeploy_call`, app.py Home Rebalance plan + 📡 Signals callers, `risk_advisor.py`, `entry_eligibility.py`, `sizing_path.py`. Planner.
- **RedeployNoBetaGate** (lead) — `redeploy_call` checks `data_trust_hold`, `grow_hold` and (since C3b) earnings, never `beta_fit_gate`: it can call "🎯 a genuine redeploy entry" on a β 2.1 name with book β 1.6 while Grow Today and the Watchlist hold it (G-06).
- **RedeployIntoUnpricedSector** (lead on the sector leg) — `risk_advisor` sector weights come from priced `port_df` rows (~800-855), so an unpriced holding's sector reads underweight and can become a redeploy target; `_held_set` = `port_df["Ticker"]`, so the unpriced holding itself may be offered as new (inferred).
- **HomeBundleAddAge** (agent) — `sizing_path.held_add_verdict` (~317) has date + epoch legs, no age leg; 📈 Analysis / the Rebalancer can show a 09:40 add call at 14:00 (sibling of ToneNoAge).
- **JournalNoteFitHolds** (lead) — `entry_eligibility.watchlist_held_cache` (~738-745) collects only `ENTRY_HELD`; fit holds are NEAR_ENTRY downgrades and Grow Today holds never reach the Trade Journal BUY note. Awareness only.
- Folds (logged): RedeployHeadlineGates (news, missing bundle), RedeployNoMacro. Owner call nearby: AnalysisSizesHeld. Shape: route the redeploy candidate through `entry_eligibility` + `beta_fit_gate` + `sector_unpriced` instead of adding gates one by one.

### Batch 5 — thesis verdicts + freshness off Home

- **ThesisReevalNoEvidence** (lead) — 🧠 AI Insights' manual "Re-evaluate" reads `st.session_state.get("held_data", {})` (app.py ~48886); nothing writes that key (the key is `_last_held_data`), so the review is built on empty evidence, saved with an empty `evidence_snapshot`, and as the latest row overrides Sunday's evidence-based verdict on Home's "🔴 Thesis broken" link, Summary, the debrief broken list and the evidence-diff baseline. Also refuse to save a review built on empty evidence. **Until fixed: don't use Re-evaluate.**
- **ThesisPartialDropStale** (agent; re-scoped) — a held-over verdict shows no age.
- Folds (logged): OvernightCaches, BrokenThesisDaily; the `_day_shock_cache` "Home only" test label; PlaybookEmptySilent (owner 2026-11-29: the 📡 Macro signals playbook chart vanishes without a reason in a Neutral regime; add a caption with the thresholds read from constants).

## Checked and sound (skip next time)

New holds (beta, scan age, tone unread, pre-open, macro unread, C5, C3a) reach both pick emails via `build_daily_briefing`; the Home memo signature carries scan state, `price_move_session`, the unpriced map, `held_sig`, manual stops and regime legs; held picks write no `new_pick` / shadow / ledger rows; Lock Setup fully retired; protective dedup is not saved on a failed send or price outage; a manual stop wins only when ≥ the auto stop; `shares_to_trim` floors; ETF stops are asset-agnostic; the thesis lane fails red on all-failed and never saves a default verdict; The Judge gates nothing; the three exempt coordination caches above.

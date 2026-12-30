# ExitSignalFlicker: pre-registered measurement of one-day EXIT calls

**Status:** **V late-logged set-aside BUILT 2026-12-30 (the pre-01-12 follow-up; owner (b) + F1, see the dated amendment under §1 "Replay validation gate (V)").**
- **Which input flips CRWD 2026-11-23, confirmed read-only:** the material-add peak re-anchor, not the avg cost or share count.
  - The 11-23 lot is 2 of 5 shares = 40%, at or above `MATERIAL_ADD_RESET_THRESHOLD` (25).
  - Replayed on the live position (3 @ 215), the tier is EXIT and matches the recorded `exit_signals` row field for field: price 208.97, dd 14.2, 3 MAs below, RS −14.6, P&L −2.8.
- **Effect on the 12-22 data:** recall 4/5 → 4/4. V stays NOT MET on the ≥ 10 recorded-EXIT floor, so no verdict changes.
- Implementer `claude-sonnet-5-5`; Opus review `claude-opus-5-5`: SHIP, then a confirming round after F1.

Earlier: **C3 validate-only run DONE 2026-12-22 (lead, owner CSVs: sightings 1237, signals 243, trades 441, `--expect` matched).** Coverage: 86 tickers replayed, 0 excluded. V NOT MET, on data, not on a replay fault: recall 80.0% (4/5 recorded EXIT ticker-sessions; needs ≥ 0.80 over ≥ 10), precision 100% (3/3 on 47 clean sightings validation rows; 1190 sightings rows are not clean `cron_premarket` rows, by §2's definition). One disagreement: CRWD 2026-11-23 recorded EXIT (the 11-24 08:01 ET pre-open row), replay NONE. The owner confirmed in Robinhood that the journal's BUY 2 CRWD @ 210 dated 11-23 is right; the live row judged 3 shares @ 215 (its −2.8% P&L matches exactly), so the buy was logged after the cron and the replay (which reads the journal as it stands) judged 5 @ 213. Before 2027-01-12: confirm read-only which exit input flips, and decide whether V sets aside a ticker-session with a journal trade dated the judged session (a §3 build detail; implementer + Opus review if adopted; §1 unchanged). The data floor (≥ 10 EXIT days) is the binding limit.

Earlier: **C1 + C2 BUILT 2026-12-17** (`stock_analyzer/exit_flicker_readout.py`, `scripts/exit_flicker_readout.py`; implementer `claude-sonnet-5-5`, Opus review FIX-FIRST, then SHIP). Nothing has been run on real data. The review's two blocking fixes: a re-buy inside the freeze no longer ends it (the counterfactual follows the rule, §1), and V cuts rows by when they were recorded as well as by the session judged, so a late run reproduces its checkpoint. §1 is unchanged. Before any data was seen, the lead corrected two §3 build details, and the Opus reviewer confirmed both stay outside §1:
- **Price basis.** §3's "the unadjusted history the live bundle uses (`auto_adjust=False`)" is wrong. The live bundle reads yfinance's default adjusted history (`yfinance_provider.py` `price_history` / `bundle`). A literal unadjusted replay would mis-scale a name that split after t against the journal's pre-split avg cost, giving a false EXIT. The replay rebuilds the frame Yahoo served on t from one `auto_adjust=False, actions=True` fetch: raw × d(s)/d(t) × S(t), where d is Adj Close / Close and S is the product of splits after t. B uses the fully adjusted series.
- **Read day.** The open lots' `today` is the read day (the next NYSE session after t), as the live 08:00 cron passes (`headless_alert_engine.py`). Trades stay ≤ t. (From the Opus review, not one of the two pre-data corrections: the 6-month slice starts at the read day − 6 months, as the live `period="6mo"` fetch on the read day does, and still ends at t.)

Also from the review:
- §3's example "S1 on 12-24 gives A on 12-26" is a calendar error: 2026-12-26 is a Saturday, so A is Mon 12-28.
- A (b) at the 2027-06-30 sunset has no counted read left to confirm it, so it cannot license a change; whether to pre-register again is the owner's call.

**Follow-up BUILT 2026-12-17** (before the ~12-22 validate-only run; implementer `claude-sonnet-5-5`, Opus review `claude-opus-5-5` SHIP, 0 blocking). Build detail (§3, before any data): the replay keeps one R series per ticker. Inside a post-sale freeze it follows the sold position's counterfactual, so a re-buy's own reads inside the window are not §1's R(t). Those frozen-and-held ticker-sessions are left out of V's recall and precision, with a printed count, and cannot start an episode (counted). §1 is unchanged. Also: the state a new freeze copies is saved on every journal-held session, frozen or not, so a re-bought position fully sold at the first session past the window freezes itself, not the position sold earlier. Frozen-and-NOT-held sessions still count in V: a live row there comes only from a sale the journal dates earlier than the live holdings saw it, and live then judged the pre-sale position, which is the frozen one.

Earlier wording of this follow-up: leave frozen-and-held replay sessions (a re-buy inside a freeze) out of V's recall and precision, with a count, because the live rows there judged the re-bought position; and freeze from a journal-held state that updates every held session (a nested sale exactly at window expiry).

Accepted residuals:
- a full sale of a re-bought position INSIDE the freeze window starts no second freeze (after the window the journal is flat and nothing is replayed). Opus review 2026-12-17: an episode that started legitimately has S1 before the first sale, so its WAIT path stays inside the frozen window; with frozen-held episode starts skipped, the residual affects no episode or WAIT outcome;
- the frozen-lot construction (days_held against the read day) is validated only on frozen-and-not-held sessions: no live record of a counterfactual exists;
- the quiet lookback reads the one per-ticker series, so in the 5 sessions after a freeze window that overlapped a re-buy it reads the sold position's counterfactual, not the re-buy's own reads; an episode start can be blocked (not counted) or let through by it (rare: a re-buy within 22 sessions of a full sale and an EXIT on it about 23 to 27 sessions after that sale; Opus review 2026-12-17);
- an unmarked midnight-UTC trade row reads as the previous ET day;
- `split_flagged` withholding is not replicated (a split the journal applied late can give a replay EXIT that live withheld);
- an unassessable read (e.g. under 50 bars) counts as UNREAD and censors, where live gives no tier.

Earlier: **PRE-REGISTERED 2026-12-16** (commit C0, 45d60b86). Designed by the Opus planner (`claude-opus-5-5`, PROCEED WITH CHANGES). The owner approved §1 as written on 2026-12-16 and asked for a correctness and risk review first. The lead's review checked the replay inputs against the code and found the tier rule unchanged since `58f1b51b` (2026-10-31): the six later commits to `exit_advisor.py` are wording, recording and helper changes. It proposed four changes, which the owner accepted the same evening: (1) both policies act at the **next open** after their trigger close (the app tells the owner to act "at today's open" on a close-based call, `act_window.act_by_phrase`); (2) the primary median is over **all** matured episodes, pooled; (3) post-10-31 pre-open `exit_signals` EXIT rows count toward the replay **recall** check; (4) C4 gains a **leave-the-busiest-ticker-out** leg. §1 below includes them. Nothing has been built or run. §1 must not change after this commit, except by a fresh dated pre-registration. Register row: `docs/bug-register.md` ExitSignalFlicker (H, money). Owner GO on the read-only measurement: 2026-12-15.

**Scope:** measurement only. No change to the EXIT tier (`exit_advisor.classify_deterioration_tier` / `assess_holding`) is in scope. A later tier change or persistence requirement is a separate decision-path change, needing planner, owner and Opus review.

**Changes from the register row's framing (planner):**
1. The 2027-01-12 read can't rest on `exit_tier_sightings` alone. By then it holds about 20 sessions and about 10 EXIT episodes, which is certain to read NOT ENOUGH DATA. The deciding data is a **close-basis replay of the current rule** from 2026-07-21, validated against the recorded tiers.
2. The primary metric measures the signal, not the owner's sales: it compares selling on the first EXIT read with requiring two EXIT closes in a row. The row's question (2), same-day sales, becomes a descriptive table (it is confounded, and n ≈ 12).
3. The pure readout module becomes a `_GATE_FILES` member, following the precedent of `enter_now_readout.py`, `gate_ledger_readout.py` and `rebuy_after_loss_readout.py` ("an unreviewed edit could change the test before a counted read").
4. The intraday-flip question gets only a lower-bound answer, and no threshold rides on it.

## 1. Pre-registered decision rule

**Question.** Would a persistence requirement help on average? Under it, EXIT would show only after two close-basis EXIT reads in a row; today it shows on the first.

**Rule under test.** `exit_advisor.classify_deterioration_tier` / `assess_holding` as they stand at the plan commit. If any deterioration change ships before the last counted read, the question must be pre-registered again.

**Close-basis tier R(t)** for NYSE session t:
- 6 calendar months of raw OHLC ending at t (the live `"6mo"` bundle span), run through the bundle's indicator function.
- ATR from `risk.atr_stop_loss(slice, multiplier=ATR_STOP_MULT)[1]` (bundle_loader.py:432).
- Price = the close on t.
- Position (avg cost, shares) from `db.recalculate_from_trades` on trades dated ≤ t.
- Lots from `tax_advisor._build_open_lots(t)`, which supply `position_age_days`, `material_add_window_days` and `peak_since_date`. These are the inputs `headless_alert_engine.py:331-335` passes.
- SPY closes ≤ t. Trades are dated by `trade_day.et_day`.
- No clean, non-NaN bar dated exactly t means R(t) = UNREAD. An unread session is never clear and never filled from a nearby bar.
- Tickers with a non-US exchange suffix are excluded and counted.

**Episode.** It starts at session S1 when:
- R(S1) = EXIT;
- no R = EXIT in the 5 NYSE sessions S1−5..S1−1;
- the journal holds the ticker after the trades dated ≤ S1.

The action session A is the next NYSE session after S1, when the 08:00 read and the Brief show the call.

**Continuation past a sale.** After a full sale, R keeps being computed with the last avg cost, shares, lots and peak_since frozen, for up to 21 sessions after A. The counterfactual belongs to the rule, not to the owner.

**One-day vs multi-day.** One-day means R(A) ≠ EXIT; multi-day means R(A) = EXIT.

**Policies** (both act at the next open after their trigger close, as the app instructs for a close-based call: `act_window.act_by_phrase` reads "at today's open" before 09:30 ET):
- NOW sells at the **open** of A.
- WAIT sells at the **open** of t*+1, where t* is the first t ≥ A with R(t−1) = R(t) = EXIT and t*+1 ≤ A+h; otherwise WAIT holds to the close of A+h.
- Any UNREAD R inside [S1, end] marks the episode censored: counted, not graded.

**Metric.** `B_h = 100 × [(P_end / O_A − 1) − (SPY_end / SPY_O_A − 1)]`, in percentage points of the position, where O_A is the adjusted open of A (NOW's sale) and P_end is WAIT's sale price (the adjusted open of t*+1, or the adjusted close of A+h); SPY is priced at the same two points.
- Prices are adjusted Yahoo opens and closes on exact sessions. A missing price means unpriced, with no fallback.
- Positive means waiting beat SPY, so the NOW sale cost money. For a multi-day episode (t* = A), B is the open-to-open alpha from A to A+1.
- Descriptive only: the same B anchored at closes (NOW at the close of A, WAIT at the close of t*+1) is printed beside it and decides nothing.
- Horizons: h = 10 is primary, 20 confirms, 5 is informational. Matured at h when A+h ≤ the checkpoint, inclusive.
- Episodes are weighted equally. A dollar-weighted figure is printed but never decides anything.

**Window.** Episodes with S1 ≥ 2026-07-21, the first `exit_signals` cron capture. Only the default window decides; `--since` and `--ticker` print figures with "no verdict".

**Replay validation gate (V).**
- Sightings validation rows: sightings-era `cron_premarket` rows with `assessed = true`, `price_cached` not true, `basis = 'full'`, and a price within 0.5% of the Yahoo close of `price_session`.
- Recorded-EXIT rows for **recall**: those sightings rows with tier EXIT, **plus** `exit_signals` EXIT rows with `signal_date` on or after 2026-11-01 whose `surfaced_at` phase (`session_phase.phase`) is `pre_open` and whose `price_at_signal` is within 0.5% of the Yahoo close of the previous NYSE session (the session they were judged on). The price filter drops saved-copy prices, which rows before `cfbfbf3d` (2026-12-10) did not mark. Counted once per (ticker, session).
- Recall = share of recorded-EXIT ticker-sessions where R(session) = EXIT. **Precision** = share of the replay's EXIT ticker-sessions on the sightings validation rows that the sightings recorded as EXIT (sightings only: they are the only record of "no EXIT"). If the replay shows no EXIT on any sightings validation row, precision is unmeasured and V is NOT MET.
- V is MET when recall ≥ 0.80 over ≥ 10 recorded-EXIT ticker-sessions **and** precision ≥ 0.80.
- Otherwise the verdict is "REPLAY NOT VALIDATED" and the read is not counted.
- `exit_signals` rows from before 2026-11-01 were written under the finding #29 pre-entry-peak bug (`58f1b51b`, 2026-10-31) and are never used to judge.
- **Dated amendment 2026-12-30 (owner; adopted AFTER the 2026-12-22 validate-only run showed the CRWD 2026-11-23 disagreement):** a recorded `exit_signals` EXIT ticker-session is left out of recall, precision and the sightings validation rows, with a printed count and the (ticker, session) list, when all three hold:
  - (a) the journal has a trade for that ticker dated the judged session;
  - (b) the recorded `pnl_pct` is more than 0.1 pp (`PNL_MATCH_TOLERANCE_PP`) from the journal position's P&L at the recorded price;
  - (c) it is within 0.1 pp of the P&L of the position built from the trades dated before that session.

  The live row then provably judged the position from before a trade logged after the 08:00 run. The amendment never reads the replay tier, the 0.80 / ≥ 10 values are unchanged, and a P&L mismatch that fails (a) or (c) (a split, a scaling fault, holdings-avg drift) still counts against the replay. Accepted residuals:
  - a SPLIT row dated the session and applied after the 08:00 run is set aside by construction: live priced the unsplit holdings against a post-split price, so its P&L equals the pre-trade position's. Live's own input was wrong there, and `split_flagged` withholding is already not replicated (§3 residuals);
  - a fault whose drifted P&L happens to equal the pre-trade position's is also set aside.

**Criteria for PROPOSE (b): all must hold.**
- **C1, floors.** V MET, and among episodes matured at 10 sessions:
  - at least `GATE_LEDGER_FIRM_CALLS` (15) in total;
  - at least `GATE_LEDGER_MIN_CALLS` (8) one-day and 8 multi-day;
  - at least `GATE_LEDGER_MIN_TICKERS` (5) distinct tickers in each group.
- **C2.** Over **all** episodes matured at 10 sessions (one-day and multi-day pooled: the policy as it would run), median B_10 ≥ +1.0 pp (inclusive) and mean B_10 > 0 (strict). The one-day-only and multi-day-only medians are printed as descriptive figures.
- **C3.** Median B_20 > 0 over all episodes matured at 20 sessions (pooled), with at least 15 of them; below that, C3 reads NOT ENOUGH DATA and (b) is not reachable.
- **C4, robustness.** Median B_10 stays > 0 both:
  - with the ISO week of S1 that holds the most episodes removed (each tied week removed in turn must pass);
  - with beta-adjusted B, `P/O − 1 − β·(SPY/SPY − 1)`. β comes from 120 sessions before S1 and needs ≥ 60 valid returns; otherwise simple alpha is used and the fallbacks are counted;
  - with every episode of the ticker that has the most episodes removed (on a tie, each tied ticker removed in turn must pass).

**Outcomes.**
- **KEEP AS IS (a):** C1 met and median B_10 ≤ 0.0. The question closes; reopening needs a fresh pre-registration.
- **PROPOSE (b):** C1–C4 met. The next counted read must give (b) again on the cumulative sample. Only then does it license a planner design, the owner's decision and an Opus-reviewed build. Nothing switches on.
- **KEEP MEASURING (c):** C1 met, neither (a) nor (b). Mixed signs count here.
- **NOT ENOUGH DATA:** C1 not met; leads to (c), and never prints as "NOT MET" or "KEEP".

**Counted reads.**
- Checkpoints: **2027-01-12**, 2027-02-15 (Presidents' Day: run on or after it, evaluated as of that date), 2027-03-31, and **2027-06-30 as the sunset**. Each is evaluated as of its checkpoint: no bars or episodes after it.
- The decision read is the first counted read where C1 is met. A confirming read that isn't (b) closes the question as KEEP.
- Still (c) or NOT ENOUGH DATA at the sunset closes it as KEEP ("not shown; no change").
- A run without `--counted-read` is informational.

**Scope of the verdict:** close-basis EXIT calls only. Intraday EXITs shown mid-session on 🏠 Home are not tested; they get only the lower-bound count in §2. The verdict line says "close-basis".

**Before 2027-01-12, real data runs only with `--validate-only`.** That prints validation and coverage, no forward return and no B. Replay fixes are allowed only from that output. After the first counted read the replay code is frozen except for crash fixes.

**Confounds and how the rule handles each.**
- **Regime selection.** One-day EXITs cluster in whipsaw and sell-off weeks. Handled by alpha rather than raw return, the beta-adjusted C4, the leave-the-biggest-week-out C4, and the leave-the-busiest-ticker-out C4 (one high-beta name can't carry the median).
- **Survivor bias from sales.** Removed by Yahoo prices after a sale. Censoring of run length by same-day sales (D4: 23 of 43 sold the same day) is removed by the frozen-position continuation.
- **The owner's late sells.** They never enter B, and they are excluded from Q2.
- **Small n and clustering.** Handled by the floors, the confirming read and the sunset. A single read passes falsely about 10–19% of the time (the rebuy planner's estimate).
- **Prior exposure, disclosed.** The D4 / D4b episode counts and the aggregate "protective calls ran early" result (`protective_track_record` / `exit_early_cost_analysis.py`) have been seen. Per-episode B has never been computed.
- **Multiple comparisons.** One primary figure, median B_10. Every other figure is a same-sign gate or descriptive; no split can produce (b).

**Descriptive only, never decisive:**
- the Q1 run-length distribution (1, 2, 3–5, more than 5) from the replay, next to the recorded-only count;
- an exploratory split by EXIT path;
- the count of one-day episodes whose next read was TRIM (B ignores the 25% TRIM, which overstates WAIT's B);
- the share of episodes within ±0.5 pp of the exit floor or within 0.5% of cost.

## 2. Data sources and their limits

- **`exit_tier_sightings`** (DDL `docs/sql/exit-tier-sightings.sql`; writers `exit_signal_capture.sighting_rows`, `cron_runner._capture_exit_sightings`, and app.py on the Home MISS path).
  - It covers 2026-12-11 onward.
  - `cron_premarket` is one close-basis read per session; `cron_scan` is one intraday read; `app` rows appear only when the owner opens Home and the tier map changes.
  - Use: validation and the intraday question.
- **`exit_signals`**, from 07-21. One row per (ticker, signal_date, signal_type); it can't record a tier going away.
  - Classify each row by `session_phase.phase(surfaced_at)`. The script prints the hour distribution rather than assuming it.
  - Pre-10-31 EXITs include fabricated-peak calls.
  - Use: informational recall, the historical intraday-only count, and Q2's recorded calls.
- **`trades`**: position state for the replay and the sales for Q2. `daily_snapshots` is not used.
- **Intraday flips.**
  - From 12-11 the script counts same-session disagreements per (ticker, session) against the bracketing premarket reads, and prints "observed in X of Y EXIT-touched sessions; a lower bound — builds sample the day at ~2–6 points; no continuous record exists."
  - Before 12-11 the only figure is "EXIT first surfaced intraday and not on the next pre-open read", which depends on when the owner visited.
  - No threshold rides on this.

## 3. Build spec (for `implementer`)

- **`stock_analyzer/exit_flicker_readout.py`** (pure; no streamlit, no db writes, no clock).
  - Functions: `replay_close_tiers` (injected frames; asserts the slice ends at t), `build_episodes`, `wait_outcome`, `b_values`, `beta`, `validate_replay`, `intraday_flips`, `q2_rows`, `verdict`, `validate_counted_read`, `COUNTED_READS`.
  - Grouping constants: quiet lookback 5, price tolerance 0.5%, β window 120 / 60.
  - **Joins `_GATE_FILES`, with its reason line in docs/review-policy.md, in the same commit.**
- **`stock_analyzer/constants.py`** (the `ENTRY_REGIME_GO_LIVE_*` precedent), with rows in the docs/architecture.md constants table:
  - `EXIT_FLICKER_READ_MARGIN_PP = 1.0`
  - `EXIT_FLICKER_READ_HORIZON = 10`
  - `EXIT_FLICKER_READ_CONFIRM_HORIZON = 20`
  - `EXIT_FLICKER_REPLAY_MIN_AGREEMENT = 0.80`
  - `EXIT_FLICKER_REPLAY_MIN_EXIT_DAYS = 10`
  - The floors reuse `GATE_LEDGER_*`.
- **`scripts/exit_flicker_readout.py`** (I/O only, not a gate member).
  - Pops `ANTHROPIC_API_KEY`.
  - `--from-csv DIR` is required (`sightings.csv`, `exit_signals.csv`, `trades.csv`); a missing file aborts.
  - `--expect sightings=N,signals=N,trades=N` is mandatory with `--counted-read`; a mismatch aborts.
  - Other flags: `--counted-read YYYY-MM-DD`, `--confirming-read`, `--validate-only`, `--since` / `--ticker` (no verdict), `--csv-out PATH` (default outside the repo).
  - Prices: one batched `yf.download(auto_adjust=True)` through `data._retry` (adjusted Open and Close for B; NaN bars dropped, exact-session lookup), plus the unadjusted history the live bundle uses (`auto_adjust=False`) for R(t).
- `validate_replay` takes both recorded-EXIT sources (sightings and the filtered post-11-01 `exit_signals` rows) and prints recall by source.
- **Output:**
  - a header (pre-registration pointer, run kind, checkpoint, coverage and unpriced / censored / foreign counts);
  - the V block with a disagreement list;
  - the Q1 and intraday tables;
  - the primary table (one-day / multi-day / all; n, tickers, median and mean B at 5/10/20, simple and beta-adjusted, leave-a-week-out);
  - C1–C4 lines and the Q2 table;
  - a final line: `VERDICT (<run kind>, close-basis): KEEP AS IS | PROPOSE PERSISTENCE (needs confirming read) | KEEP MEASURING | NOT ENOUGH DATA | REPLAY NOT VALIDATED | INFORMATIONAL — not counted`.
- **Q2** covers SELLs ET-dated on A of a recorded episode (a pre-open `exit_signals` EXIT or a `cron_premarket` EXIT sighting, after a 5-session quiet lookback).
  - Per sale: % sold, the fill vs the close of A, and alpha at 5/10/20.
  - Multi-day same-day sales form a comparison group. n is printed, with no verdict.
- Do not reuse `scripts/deterioration_flicker_scan.py`. It counts a different unit and serves the WATCH hysteresis question.

**Tests the build must include:**
- **Episodes:** the quiet lookback at 5 vs 6 sessions; run length 1 vs 2; E,–,E (WAIT holds to A+h) vs E,–,E,E (WAIT sells at t*+1); a WAIT sale exactly on A+h vs one session past it.
- **Session calendar:** S1 on a Friday gives A on Monday; S1 on 12-24 gives A on 12-26; half days.
- **Held gating:** a full sale dated S1 gives no episode; one dated A gives an episode with a frozen continuation.
- **Missing data:** UNREAD censors and never reads as clear; a missing forward close is unpriced, with no fallback.
- **Replay integrity:** replay parity with a direct `assess_holding` call; no look-ahead; the 6-month slice.
- **B:** sign; maturity exactly at the checkpoint; anchored at the open of A (not its close); WAIT sells at the open of t*+1, and holds to the close of A+h when t*+1 would fall after A+h; the close-anchored figure is printed but never reaches `verdict`.
- **Verdict boundaries:** the C2 median pools one-day and multi-day episodes; leave-the-busiest-ticker-out, incl. a tie; median 1.0 passes, 0.999 fails; median 0.0 gives KEEP; mean exactly 0 is not (b); floors at 14/15, 7/8, 4/5; leave-a-week-out ties; the β fallback; NOT ENOUGH DATA never prints KEEP or NOT MET.
- **Validation:** only clean rows count; 0.80 passes exactly; 9 recorded EXIT days gives not validated; an `exit_signals` row dated 2026-10-31 is ignored and one dated 2026-11-02 counts; a row surfaced after the open, or priced more than 0.5% from the prior close, is ignored; a (ticker, session) in both sources counts once; no replay EXIT on any sightings row gives precision unmeasured and V NOT MET.
- **Counted reads:** an unlisted date, a future date, the as-of cut, the confirming-read rules.
- **Time-context matrix:** `surfaced_at` phases on a DST change day, an after-hours build and a half day; `trade_day.et_day` on a UTC-midnight import; a trade logged a day late, BUY and SELL.
- **CSV:** an `--expect` mismatch aborts.
- **Pins:** a literal pin test on every pre-registered value, including the `GATE_LEDGER_*` reuse; an AST test for no streamlit import and no db write.

## 4. Who runs what

- **Owner:**
  - runs the export SQL in the Supabase SQL editor (new file `docs/sql/readonly-exit-flicker-export.sql`, with a `count(*)` beside each query) and downloads three CSVs. No credentials go on the laptop (12-09 "owner-exported CSV" decision). The trades export carries only the columns the replay reads, no `notes`.
  - Two dates: about 12-22 (validate-only) and on or after 01-12 (counted read).
- **Claude:** runs the script on the CSVs (local Python plus Yahoo, read-only, never the app) and writes the verdict into this plan's Status line.

## 5. Ways the read could mislead, and alternatives rejected

**Failure modes:**
- the replay differs from live (price source, broker vs journal avg cost, ATR / window detail); the V gate and the disagreement list catch this;
- boundary episodes dominate the one-day group, so B is noisy;
- closes stand in for fills, for both policies;
- the frozen position is an assumption;
- adjusted closes drift between runs (the `--csv-out` record covers this);
- a rule change before the sunset;
- optional stopping in the middle band (the confirming read and the sunset cover this).

**Rejected:**
- A, sightings only (n too small);
- B, recorded `exit_signals` with censoring (about half censored; pre-10-31 bug);
- C, owner-sale outcomes as the primary metric (confounded, too few);
- D, replay from the start of the journal (mixes eras; `--since` only);
- E, all logic in a script outside the gate set (against precedent).

## 6. Owner decision (one)

Approve the pre-registration as written. The parts that are the owner's call:
- margin: +1.0 pp median B at 10 sessions, plus mean > 0;
- floors: 15 total, 8 one-day, 8 multi-day, 5 tickers each;
- replay agreement: ≥ 0.80 over ≥ 10 EXIT days;
- confirmation at the next counted read;
- checkpoints: 01-12, 02-15, 03-31, and the 06-30 sunset closing as KEEP.

Recommended: as written.

## 7. Plan

1. **C0** [lead]: commit this plan with the owner's approval, plus the export SQL. Add the four counted reads to CLAUDE.md "Dated gates" and update the register row. Must land before C1 is built or anything runs.
2. **C1** [implementer, TDD; Opus review: constants.py and a new gate member]: the constants, the architecture rows, `stock_analyzer/exit_flicker_readout.py`, the `_GATE_FILES` entry plus its review-policy reason, and tests.
3. **C2** [implementer; same review]: `scripts/exit_flicker_readout.py`.
4. **C3** [lead, about 12-22]: owner CSVs, then `--validate-only`. Any replay fix goes through implementer and review before 01-12.
5. **C4** [lead, on or after 01-12]: `--counted-read 2027-01-12 --expect …`; the verdict goes into this Status line, the queue and memory. No tier change.

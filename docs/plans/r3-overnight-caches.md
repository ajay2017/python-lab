# R3: Overnight caches and the cost-only Brief

**Status:** DONE 2026-12-06. C1 `24cea017`, C6 `92c36507`, C2 `2d8ee71e`, C3 `4659a0c0`, C4 `e43f0a14`, C5 `9b2a7b42`, all pushed; gated chunks Opus SHIP, 0 blocking (C3 and C4 after a FIX-FIRST round); C5 display only, not reviewed. Owner regression leg verified 2026-12-06; open live legs in docs/live-checks.md. Siblings logged in docs/bug-register.md: SummaryPreChangeGreens, RefreshFailNoEpochBump, JudgeOpinionsPartialFresh, NewsSlotColdAllClear. Earlier status: DESIGNED 2026-12-05 (Opus planner `claude-opus-5-5`: PROCEED, root-cause fix reshaped); owner answered Q1–Q4 2026-12-05 (all recommended defaults). Build: **C1 SHIPPED `24cea017`, C6 SHIPPED `92c36507`** (both Opus SHIP, pushed 2026-12-05); **C2 SHIPPED `2d8ee71e`**; **C3 snapshot expiry built, Opus FIX-FIRST → SHIP** (this commit; at build `_live_prices` and `_journal_match_memo` joined the expiry set, `_sidebar_news` stays as self-dated, the republisher keeps an existing stamp via `republish_stamp`); **C3 SHIPPED `4659a0c0`**; **C4 SHIPPED `e43f0a14`** (Opus FIX-FIRST → SHIP; at build the Signals no-alerts line joined the step-downs, wording became "before your holdings last changed", siblings logged as SummaryPreChangeGreens and RefreshFailNoEpochBump); **C5 built** (this commit; display only, no gate file, no Opus review: review-day labels on the 🩺 Thesis Integrity card and the Brief's 🔴 Thesis broken button); next the lead doc close-out.

Register rows (docs/bug-register.md, batch R3 in "Order agreed 2026-12-05"): OvernightCaches, CostOnlySig, ToneCacheNoAge, NavBadgeLag, RegistryGaps, ThesisPartialDropStale, ReadoutDefsTidy (legs 1, 4, 5).

Line numbers below are as of HEAD `85b59006` and will drift; re-locate by symbol.

## Owner decisions (2026-12-05)

- **Q1 expiry boundary = (b):** Home-produced caches expire when the ET calendar date changes OR when today's 09:30 open passes (Home's own memo rule, minus the close term). Friday build → Saturday visit is expired; a pre-open 08:00 build expires at 09:30:00; a 15:00 build read at 20:30 ET stays fresh; a 16:01 build stays fresh.
- **Q2 expired view:** the page returns to the cold-session "Open 🏠 Home" state with a dated reason ("last loaded Fri Dec 4" / "at 08:12, before today's open"); no figures, never a green all-clear. Already decided with it: Summary after a trade with a pre-trade Brief shows its items with "checked before your last trade at HH:MM" and is never green; Signals' "clear" steps down to amber in that case.
- **Q3:** a pre-open app Watchlist visit writes no gate-ledger row of any kind (G-05/06/13/28/29/37) from ship date, with a population footnote in docs/plans/entry-regime-check.md before the ~12-10 ledger look.
- **Q4:** close ReadoutDefsTidy (4) as accepted (rare; a fix would change a pre-registered alpha definition mid-readout; population footnote) and (5) as by-design.

No `constants.py` value changes and no new constants.

## Design

### Root cause (OvernightCaches, ToneCacheNoAge, NavBadgeLag cross-day)

Freshness is book-only: `coord_freshness.classify` compares epochs (coord_freshness.py:281-295); the epoch moves only on the post-trade republisher (app.py:3452). Home's own memo already rebuilds on a date / 09:30 flip (`_synth_sig` carries `_today_et()`, `price_move_session`, `session_phase`), but other pages read bare `st.session_state.get(...)` (Signals 18413-18414 with a green "clear" at 18479; Watchlist 32209-32210; Catalyst 47503; sidebar 3905-3927; Summary memo bundle 16497, green "Nothing to act on today" 16827-16841).

Rejected: a date term in `classify` (most readers never call it; STALE's wording "from before your last trade" is false for a date).

Chosen: **snapshot expiry**, new pure module `stock_analyzer/home_currency.py`.

- Stamp `_snapshot_stamp = {"day": ET date ISO, "session": session date ISO}` written at Home branch entry (`if page == "🏠 Home":`, ~6434, one clock read shared with `_synth_sig` and the memo `"date"`) and in the republisher's atomic commit (~3435-3443).
- Expiry check at module top after `_pending_page` consumption (~3763-3768) and the DB load, before `with st.sidebar:` (~3891). If expired: pop every key in the expiry set, prune those keys' `_coord_stamps` (they read ABSENT, never a stale FRESH), pop the stamp, record `_snapshot_expired_from` for `_render_portfolio_not_loaded` (~2605). The next stamp write clears it. Stamp None → nothing to expire; malformed / naive stamp → expired (fail closed).
- Session date from `session_label.price_move_session` (session_label.py:18-30), which compares `now_et.time()` without converting: the helper must `astimezone(ET)` first.
- Expiry set = `coord_freshness.keys_for_producer("home")` + extras: `_port_df_enriched`, `_last_port_df`, `_last_held_data`, `_last_held_tickers`, `_holdings_sig_at_home_build`, `_portfolio_value`, `_manual_stops`, `_leading_sectors_cache`, `_market_tone_cache`, `_day_shock_cache`, `_grow_composites_coverage`, `_broker_drift_cache`, `_journal_match_cache`, `_news_feed_cache`, `_xc_bad_prev_tickers`, `_live_prices`, `_daily_brief_offline`, `_signals_computed_at`, `_home_data_outage_at`, `_refresh_error`, plus the four keys registered in C2.
- Not expired: Watchlist caches that check their own day (`entry_eligibility.journal_hold_note` day check ~839; `budget_view.plan_downstream`); `_mirror_*`, `_pi_factor_tilt_cache` (epoch covers them); nonces, `_prev_signals`, `_coord_epoch`, nav and privacy keys. No expiry key may be a widget key.
- Every reader already handles "missing" (the cold new-tab session is the most-used path). Trade Journal does not `st.stop()` (~33961), so an in-flight form submit still reaches its handler and the republisher rebuilds fresh.

### CostOnlySig

`_synth_sig`'s holdings term is (ticker, shares) only (~7966-7970); `held_sig` covers stop price + basis, not cost; the memo HIT re-stamps the epoch (~8051) and Home stamps every Home key on a HIT (~9458-9460).

Fix: `home_currency.holdings_signature(rows)` = frozenset of (ticker upper, shares, Avg Cost ($) to the cent, Asset Type) over `db._HOLDINGS_COLS`; NaN / None → fixed token. `_synth_sig` uses it in place of the (ticker, shares) term and also carries `_coord_epoch()`, so any republish misses the memo. Keep the ~8051 re-stamp, fix the ~9443-9451 comment. **No `_SYNTH_SCHEMA_VER` bump** (bundle shape unchanged; the signature's shape change already forces a miss).

Siblings (fix the class): Summary Scorecard `_sc_trades_sig` = (row count, max id) ~17853-17861 is blind to an edited trade → **fix** with `journal_match_view.journal_signature`. Named, not changed: `_holdings_sig_at_home_build` (writers ~3428, ~7024; reader ~2644; every in-session cost change goes through the republisher). OK: `_jm_key` ~7615, `_pt_memo_key` ~31380, `_budget_strict_*` ~2807/~2963, `held_sig`.

### Weekly thesis write (DB write)

The write at ~18006 is guarded only by `_coord_cache_state("_reduce_calls") == "ready"` and the brief-offline flag (~17994-17997). Guard with `home_currency.thesis_write_allowed(memo_state, reduce_fresh)`: True only when the memo is "current" (memo `date` == today ET AND `epoch` == `_coord_epoch()`) AND `classify(..., "_reduce_calls") == FRESH`. Otherwise the card renders with a caption that this week's record isn't saved yet. `portfolio_thesis.py` untouched.

### NavBadgeLag

Cross-day case closed by the expiry (badges show "?" instead of yesterday's counts). The one-run lag on the Home run that rebuilds stays, accepted (cosmetic; rejected: end-of-run sidebar placeholder (duplicate keyed widget / early `st.stop()`), auto-rerun (loop risk)).

### RegistryGaps

Register in `PORTFOLIO_DEPENDENT_KEYS` + `scripts/check_antipatterns.py` `_SENTINEL_KEYS`: `_home_synth_cache` (home, GATE, "Home's Brief", surfaces = pages reading the memo; re-measure by grep), `_n_danger_cache` / `_n_warning_cache` (home, DECISION, "portfolio alerts", no surface), `_earnings_posture_alerts_cache` (DECISION, no surface; **producer corrected at build to `catalyst_watch`**: it is written in `_render_holdings_earnings`, called only from 🔔 Catalyst Watch, which now stamps it), `_judgment_opinions_today` (home, DECISION, "judge"). Empty `_SELF_INVALIDATING` in tests/test_coord_freshness.py (~314-316) with a note. `_news_feed_cache` stays: reserved publish for news-feed-restore 3b, pinned by tests; document "published, no consumer yet"; joins the expiry set. **C2 must land after C1** (registering the memo before CostOnlySig would stamp a cost-stale HIT as FRESH).

### ThesisPartialDropStale

Don't touch `cron_runner.py`. Summary's thesis card (`thesis_review_status.held_summary` ~60-77) and the Brief's 🔴 Thesis broken link (`broken_tickers`, app.py ~13395) name a verdict with no date: always show the ET review date beside a named verdict ("BROKEN: X (reviewed Nov 22)"). No threshold, no constant.

### ReadoutDefsTidy (1)

`build_watchlist_suppression_rows` drops only `entry_trend` before the open (gate_ledger.py ~355-371). Apply `_pre_open` to every kind (mirror `build_enter_now_rows`, recommendations_history.py ~84-101). The app caller already passes `now_et` (~32493).

## Chunks

1. **C1 CostOnlySig** (Opus review): new `stock_analyzer/home_currency.py` (`holdings_signature`) → `_GATE_FILES` 160 → 161 + docs/review-policy.md reason; app.py `_synth_sig` + epoch term, comments, Scorecard sig. Tests: tests/test_home_currency.py, tests/test_home_currency_wiring.py (AST).
2. **C2 RegistryGaps** (review; may share C1's round): coord_freshness.py registry / labels / `SURFACE_KEYS`, check_antipatterns.py `_SENTINEL_KEYS`, tests/test_coord_freshness.py, docs/coordination-caches.md.
3. **C3 Snapshot expiry** (Opus review): `home_currency` `snapshot_stamp`, `is_expired`, `EXPIRY_EXTRA_KEYS` / `DAY_SELF_CHECKED` / `DAY_INDEPENDENT`, `expiry_keys`, `plan_expiry`, `not_loaded_reason`; app.py module-top call, two stamp writers, not-loaded reason, User Guide; requirements F-260 sub-ID, coordination-caches.md, architecture.md §4.0.2. Commit body cites each GATE-tier key consumer's missing-state branch (file:line) and names any `.get(k) or []` collapse site now reached more often (e.g. ~32209, ~24646, ~18421).
4. **C4 Memo currency on all-clear and DB-write surfaces** (Opus review): `home_currency` `memo_state`, `summary_act_mode`, `thesis_write_allowed`, `signals_step_down`; app.py Summary Act Today (~16767-16841 incl. broker-note ~16819), thesis write (~17994-18006), Signals headline (~18472). Don't touch `signals_headline.py`, `sell_check_notice.py`, `portfolio_thesis.py`. Docs F-204 / F-232, User Guide.
5. **C5 ThesisPartialDropStale** (display; rides C4's review or skips with a reason): `thesis_review_status.py`, app.py Summary thesis card + Brief broken link. After C4 (same app.py region).
6. **C6 ReadoutDefsTidy (1)** (Opus review; gate file + history rows): `gate_ledger.py` + tests; entry-regime-check.md footnote; register (4)/(5) closures. Disjoint from C1–C5.
7. **Lead close-out:** register rows, shipped-log, CLAUDE.md queue + `_GATE_FILES` count, memory for the Q1 boundary.

## Tests (failing first)

- `holdings_signature`: cost-only change differs; asset-type change differs; row order irrelevant; sub-cent noise equal; NaN / None stable. AST: `_synth_sig` contains `holdings_signature(` and `_coord_epoch()`; Scorecard uses `journal_signature`.
- `is_expired` matrix: Fri 14:00 build / Sat visit expired; Thu 12-24 build / Fri 12-25 visit expired; 08:00 build fresh at 09:29:59, expired at 09:30:00; 15:00 build read 20:30 ET (01:30 UTC next day) fresh; 16:01 fresh; DST 2027-03-14 01:30 EST → 03:30 EDT fresh; Mon 2027-03-15 09:30 EDT flips; 23:59:59 → 00:00:00 expired; 12-25 holiday 08:00 build read 10:00 fresh; UTC-aware now converted; malformed / naive stamp expired; None no-op.
- `plan_expiry`: pops exactly the present expiry keys, prunes only their stamps; leaves `_mirror_*`, `_pi_factor_tilt_cache`, `_wl_*`, nonces; idempotent; a republisher stamp after expiry survives the day.
- Drift guard: every `_SENTINEL_KEYS` member is in the expiry set, `DAY_SELF_CHECKED` or `DAY_INDEPENDENT`; every republisher atomic-block key is in the expiry set.
- AST ordering: expiry call after `_pending_page` consumption, before `with st.sidebar:`; both producers write the stamp; memo `"date"` and sig date share one local.
- `memo_state` every date × epoch combination (missing → never "current"); `summary_act_mode` never "clear" unless current; `thesis_write_allowed` truth table; AST both ends: `db.save_portfolio_thesis` only under `thesis_write_allowed`, green box only under clear mode.
- Registry: new keys have producer / tier / label / surfaces; `_SELF_INVALIDATING` empty; `_news_feed_cache` unregistered but in the expiry set.
- `gate_ledger` pre-open: 09:29:59 no rows of any kind; 09:30 rows; weekend / holiday / `now_et=None` unchanged; 12-24 half-day pre-open dropped; DST 2027-03-15 09:29 EDT dropped.
- Review dates: `reviewed_at` 04:30Z reads as the prior ET date.

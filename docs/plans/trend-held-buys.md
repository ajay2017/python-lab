# TrendHeldBuyUnattributed: buys of names a gate held back

**Status:** **SHIPPED 2026-12-17 (C1–C7, F-344; Build = implementer Sonnet 5.5; Review = Opus reviewer `claude-opus-5-5` FIX-FIRST round 1 → SHIP, 0 blocking).** Review changed D2: G-24 (post-add cooldown) moved to `OWNER_CAUSED_GATES` and add-lane rows count only for a name held at day start (§7 D2). D4 "any call wins" applied on the Debrief and Log Trade through a cached read of today's entry calls. C0(a) answered (§6). Register rows TrendHeldBuyUnattributed and RecHistoryTrendHoldSilent closed; seven residual L rows logged (SelfTrackLookbackCalendarDays, MonthlyOutsideIgnoresHold, HeldBuyWatchlistRowAfterBuy, HeldBuyFlatDayBar, DebriefFollowedChipOnHeldBuy, HeldBuySplitPosition, HeldBuyCallSetNarrow). Live check owed: the next 🌙 Evening Debrief after a buy of a held name, and 🎯 My Edge → Self vs Engine (META 12-16 and CPA 12-17 once matured). Earlier: **BUILDING since 2026-12-17 ~17:40 ET (owner OK on the kickoff brief after M2 `d3441bb0`): C1 + C2 + C5 with the implementer first, then C3 + C4, then C6 + C7; one Opus review for the batch.** **OWNER DECIDED 2026-12-17: D1 = B (a separate "Bought while held" graded bucket); D2–D11 accepted as the planner's defaults (§7).** C0 SQL run and clean 2026-12-17 (§6). Next: build C1–C7 as its own small batch right after batch M2 (D11), with a kickoff brief first. Earlier the same day: DESIGNED, waiting for owner decisions D1–D11. Design = Opus planner (`claude-opus-5-5`), PROCEED, core option to the owner. Lead verified six load-bearing claims against the code the same day (marked ✔ below). Nothing built. Register row: `docs/bug-register.md` TrendHeldBuyUnattributed (M, wording); folds in RecHistoryTrendHoldSilent (L) as C5 if D8 = yes. Sibling, later: OwnBuyEngineViewUncaptured (L, capture decision).

Trigger: owner 2026-12-17 bought CPA (12-17, 5 sh @ $155, 10:21 ET) and META (12-16, 2 sh @ $674, 10:29 ET) from greyed trend-held Grow Today cards; afterwards neither showed anywhere. Owner asked that the fix cover the whole class.

Ledger evidence (owner SQL 2026-12-17, all rows `counterfactual` true = binding): CPA 12-17 G-37 cron 09:53 (composite 65.3), G-37g app 09:58 (65.3, momentum 95); META 12-16 G-37 cron 09:50 (70.2), G-37g app 10:23 (70.2, momentum 75); META held 8 straight sessions under G-29 (12-07), G-28 (12-08, 12-09), G-37 (12-10..12-17), composite 68.3–74.1.

## 0. Findings that change the register row's fix spec

1. ✔ **Plan vs Reality cannot rely on the brief.** Grow Today drops any held ticker from the new-pick pool (`daily_briefing.py:1700-1703`), so the first Home rebuild after a logged buy removes the name from `trend_held_picks`; the Debrief reads only the latest live Brief build (`app.py:15892`, LockBreach option A: no morning snapshot). Plan vs Reality must read **today's ledger rows** (first-writer-wins, so the earliest row survives; `db.py:3719-3724`); the brief is only a fallback.
2. ✔ **The cron does write G-37g** (`cron_runner.py:3207-3216` passes `payload["grow"]` to `build_suppression_rows`). CPA / META have no cron G-37g row because of the population: the only effective winter scan is 09:45 ET; on a flat tone the bar is `COMPOSITE_BUY_FLAT_DAY` = 78 (`daily_briefing.py:1628`; META momentum 75 never enters) and the cap is `GROW_MAX_PICKS_DEFAULT` = 1, with capped / flat-held names going to `trend_held_other`, which is never ledgered (`gate_ledger.py:91-92`). So a buy with no Home visit may have only a Watchlist G-37 cron row, or nothing; absence of a G-37g row never means "not held".
3. **G-07 / G-16 new-pick rows don't prove a would-be pick**: they fire before the composite gate (`daily_briefing.py:1792-1830`; ledger plan §5a.1). New-pick-lane matches apply `composite_score >= COMPOSITE_BUY`.
4. ✔ **G-37 rows exist for names already held** (owner ruling 6, `gate_ledger.py:292-295`; G-05/06/13 also unfiltered). Without a guard every add to a held Watchlist name during the hold would be tagged (mirrors `classify_buys`' `already_held` exclusion, `self_track_record.py:244-245`).
5. ✔ **A live caption becomes false**: Self vs Engine's head-to-head caption "names the app had a view on and stayed silent" (`app.py:56568`); for held names the app was not silent.

## 1. Reader inventory (CPA as each reader shows it today)

| # | Reader | file:line | Today | Action |
|---|---|---|---|---|
| 1 | Self vs Engine | `self_track_record.classify_buys` :196-334; `app.py:56469` | `self_in_scope`, graded as own instinct; caption says "stayed silent" | Change (C2) |
| 2 | Ask tab investigator | `investigator._adapt_classify_buys` :189-210; bundle `app.py:~53924` | Same; would diverge from My Edge after C2 | Change (C2) |
| 3 | Evening Debrief → Plan vs Reality | `evening_debrief._plan_vs_reality` :93-237; `app.py:16014-16090` | "No Go signals in the AM read."; `_held_baseline` None for trend; `_HELD_BACK_OTHER` omits `trend_held_*`; name gone after a rebuild | Change (C4) |
| 4 | Debrief Signal Compliance / trade chip | `evening_debrief._today_summary` :321-335; `app.py:16137-16146` | Owner's tag; "Yes" shows "✓ followed signal" | Name only (C6 guards) |
| 5 | Weekly debrief unprompted bullet | `debrief_unprompted` :199-368, `BUY_TEXT` :77, `prompt_line` :423-442; `debrief_advisor.py:715-744` (already gets `suppressions`) | "Bought CPA with no app entry call in the days before." | Change (C3) |
| 6 | Weekly entry-call block | `entry_call_action` / `debrief_entry_calls` | Not mentioned (no call) | Name only |
| 7 | Monthly `bought_outside_names` | `monthly_entry_calls._bought_outside` :200-212; `intelligence_report.py:283,377,456` | Absent; stale call + later hold reads "skipped" | Name only; new L row MonthlyOutsideIgnoresHold |
| 8 | Track Record app-followed vs deviated + Fisher | `trade_review._classify` :89-99; `track_record_edge.py` | Owner's tag | Name only (C6) |
| 9 | `followed_signal.normalise` | `followed_signal.py:23-37` | Pure | No change |
| 10 | Log Trade "Did you follow the signal?" | `app.py:36238-36262` | No hold hint | Optional caption (C6, D9) |
| 11 | 📜 Recommendations History | `app.py:40243`; `recommendations_history.py` | Nothing | C5 (D8) |
| 12 | Behavioral fingerprint | `behavioral_fingerprint.py:40-208`; `app.py:36337` | Recs only | Name only |
| 13 | 🛑 The Road Not Taken | `gate_ledger_readout.py` | Grades the gate, not the owner | Name only |
| 14 | Predictive Analytics / Rec Outcomes / The Judge | — | Recs only | Name only (C5 sibling check) |
| 15 | `scripts/rebuy_after_loss_readout.py` | — | Different question | Name only |

## 2. Answers to the register row's (i)–(viii)

**(i) Every hold.** Classify every `gate_registry.GATE_IDS` key into exactly one set (anti-rot test fails on an unclassified new id).
- HELD_CALL (tags): Watchlist G-37, G-28, G-29 (ENTRY_HELD), G-05, G-06, G-13 (ENTER_NOW → NEAR_ENTRY); Grow Today new-pick lane G-37g, G-07, G-16, G-30, G-06g (composite filter); add lane G-37g, G-24, G-25, G-26, G-30, G-06g, G-31, G-04, G-16.
- SELL_SIDE_CONFLICT (never tags): G-01, G-02, G-09, G-18, G-20 (engine had a reduce view → OwnBuyEngineViewUncaptured).
- NO_TICKER: G-23.
- Only truthy `counterfactual` rows (`_truthy_flag` semantics). Reason: the sole-hold rule (`trend_hold.py:17-21`, `watchlist_advisor._hold_suppression_kind:1372-1380`) logs the first binding gate, so META 12-07..12-09 are G-29 / G-28.

**(ii) Holds with no ledger row.** Exclude from the tag and disclose in the coverage caption: Grow Today items with no gate id (`trend_unread` items, `beta_unknown_picks`, `fit_unpriced_picks`, `earnings_unknown_picks`, `sector_unknown_picks`, `composite_unavailable`, `earnings_waiting`, non-G-30 `news_skipped`, `entry_held_adds` with stale / earnings / check_failed / fit_unpriced / earnings_unknown); pacing / flat-day (`trend_held_other`, `unevaluated_leads`, `adds_paused`); whole days held early (tone / macro / trades unread, `tone_not_today`; a bear day writes only G-23); Watchlist holds with no row (stale / news / earnings / check_failed / trend_unread, non-sole trend hold, G-28/G-29 on held names, pre-open builds). `composite_skipped` is not a hold (→ OwnBuyEngineViewUncaptured). Plan vs Reality alone may name a bought ticker found in today's brief buckets ("in your latest Home build"). Forward capture of these = joint design with OwnBuyEngineViewUncaptured (c).

**(iii) Timing.** Date-level matching like `app_aligned`: trade day = `trade_day.et_day(traded_at)`; intraday times never compared. Windows reuse each reader's existing call window, no new constant: Self vs Engine [D − `SELF_TRACK_MATCH_LOOKBACK_DAYS` (3), D] calendar days (Fri hold / Mon buy in; Thu / Mon out; Thu 12-24 / Mon 12-28 out, a known limit → new L row SelfTrackLookbackCalendarDays); weekly debrief back to `recs_load_start(week_start, n)`; Plan vs Reality today only. Late-logged and broker-imported (re-anchored by `trade_time.normalize_traded_at`) rows are judged by ET day; a hold dated after D never matches. A name first qualifying that day and bought before the 09:45 cron gets no Grow Today row (held-pool exclusion): disclosed.

**(iv) Precedence.** `app_aligned` > `gate_held` > `self_out_of_scope` / `self_in_scope` / `coverage_limited`. Any call in the window wins (`entry_call_action.py:44-51` ACTED precedent). Holds beat scope (an ETF pick or out-of-roster mover was evaluated).

**(v) Pick vs add, ETFs, several buys.** Each BUY classified separately (`self_track_record.py:218-220`). New-pick and add-lane rows count for any BUY in the window. **Watchlist-lane rows count only when the journal shows no shares at the start of the row's ET day** (net BUY − SELL, SPLIT ignored for sign, ET date < rec_date); unknowable position → not counted. ETFs via G-37g.

**(vi) Ledger unreadable or partial.** `db.load_gate_suppressions()` is None on any failure, no partial page (`db.py:3928-3951`, `_read_all_pages` :1427); a frame missing ticker / gate_id / rec_date / lane → None; empty → `{}`. Each record's `held_by`: None (couldn't check) / `[]` / `[ids]`; summaries carry `gate_holds_checked`. Surfaces say "couldn't be read", never 0. Coverage start = earliest `rec_date` (~2026-08-27), added to the "Matched app calls (and since when)" caption. Both sources count.

**(vii)** See §1. Change 1, 2, 3, 5 (+11 via C5); the rest named.

**(viii) Plan vs Reality: count and name, never Missed / Dodged.** A hold's real grade is the 30-session Road Not Taken readout (`GATE_LEDGER_HORIZON_TRADING_DAYS`); held names never enter `skip_picks` (test pins it).

## 3. Core option (D1)

Classification is computed at read time (no stored bucket), so any option re-buckets past BUYs with a qualifying row in window (ledger since ~2026-08-27). No version column needed (nothing persisted; callers `app.py` and `investigator.py`); a one-time rule-change caption with the count (`rule_reclassified_caption` precedent :358-379).
- **A. Tag only**: buckets and averages unchanged; `n_gate_held` + caption; head-to-head caption subtracts them. Con: `self_graded` keeps mixing held names with instinct, growing while the hold binds.
- **B. Fifth graded bucket `gate_held` ("Bought while held")** with its own average and floor (`BEHAVIORAL_MIN_SAMPLE_N` = 8), out of `self_graded`. Moves `self_graded` n / avg, the in / out-of-scope graded split, situational breakdown, winners / losers; `self_graded` may fall under 8 ("Building"). `app_aligned` unchanged. Answers "when I override a hold, how do I do?".
- **C. Reclassify as `app_aligned`**: rejected (cards say "no size, not buy calls", `trend_hold.py:250`).
- **D. Exclude and count only**: purer `self_graded`, loses the override readout.
- **Planner recommends B.**

## 5. Wording (exact strings, facts only)

Gate phrases from a map in the new module (G-37/G-37g "the S&P 500 trend hold", G-28/G-07 "an imminent macro event", G-29 "the bear-day hold", G-16/G-05 "the sector cap", G-06/G-06g "the portfolio-beta hold", G-30 "the negative-news skip", G-13 "the R:R check", G-24 "the post-add cooldown", G-25/G-26 "the correlation check", G-31/G-04 "the position-size cap"); surface from lane (new_pick / add_winner → "Grow Today", downgrade → "Watchlist"). Always "held back", never "would-be pick".

Plan vs Reality:
- Go column, trend day with held items and no Go picks: "No Go signals in your latest Home build: the S&P 500 trend hold held {n} would-be pick(s) and {m} add(s) (S&P 500 {label_text}, as of the {close_text})." (parenthesis omitted if either is None)
- Sibling overclaim fixes: "No Go signals in the AM read." → "No Go signals in your latest Home build."; "Also held back this morning (not graded here): " → "Also held back in your latest Home build (not graded here): ".
- `_HELD_BACK_OTHER` adds `("trend_held_picks", "trend hold (would-be picks)")`, `("trend_held_adds", "trend hold (would-be adds)")`, `("trend_held_other", "pacing / flat-day names (the trend also holds them)")`; trend unknown → "trend unread (would-be picks/adds)".
- Per bought held ticker: "Bought {T} today while the app held it back ({surface}: {gate phrase}). Not a Go signal, so not graded here."
- Ledger None fallback: "Bought {T} today; your latest Home build listed it as held back ({bucket label})." plus once "The gate-hold ledger couldn't be read, so a name held in an earlier build today may be missing here."

Weekly debrief (`debrief_unprompted.py`):
- `HELD_HEADER = "Bought while the app was holding the name back:"`
- `HELD_BUY_TEXT = "Bought {t} while the app was holding it back ({surface}: {gate}, {held_on}); it was not a buy call"` (`{held_on}` "same day" or the latest hold's session day via `market_trend.fmt_session`); row choice: latest `rec_date` ≤ D, same date app first, then new_pick / add_winner before downgrade.
- Held buys leave "Trades made without an app signal:".
- `HELD_UNREAD_LINE = "couldn't check buys against names the app held back: the gate-hold ledger was unreadable"` (only when None and an unprompted buy is listed).
- `prompt_line` adds: "Bought while the app held the name back: {T,...}. These were not app buy calls; do not call them mistakes."

Self vs Engine (if B):
- Metric "Bought while held — avg alpha vs SPY"; below floor "Building — need ≥{N} matured buys of names a gate held (have {n})."
- Caption: "Names the app held back under a gate (S&P 500 trend, macro, bear-day, sector, beta, news, R:R, cooldown, correlation or size caps) in the {k} days before the buy. Holds the app couldn't check (unread data) and pacing or flat-day names aren't recorded, so a buy of one of those still counts as your own."
- One-time: "ℹ️ Since {ship date} a buy of a name a gate held is graded on its own; {n} earlier buy(s) moved out of self-initiated (gate holds on file since {coverage_start})."
- Ledger None: "⚪ The gate-hold ledger couldn't be read, so buys of names a gate held aren't separated out — they count as your own here."
- Head-to-head caption counts exclude `gate_held`; coverage caption adds "gate holds {date}" / "couldn't be read".

## 6. Build plan

`_GATE_FILES` among the named files: `db.py`, `debrief_unprompted.py`, `debrief_advisor.py`, `followed_signal.py`, `gate_ledger.py`, `monthly_entry_calls.py`, `track_record_edge.py`, `trend_hold.py`, `entry_call_action.py`, `debrief_entry_calls.py`, `entry_day_view.py`, `cron_runner.py`, `constants.py`. Not gate files: `self_track_record.py`, `evening_debrief.py`, `recommendations_history.py`, `investigator.py`, `trade_review.py`, `gate_registry.py`, `app.py`.

- **C0 result (a), owner 2026-12-17:** app G-37 5 rows (12-01 only); cron G-37 158 rows (12-01..12-17); app G-37g 11 rows (12-03..12-17); cron G-37g 2 rows (12-10..12-17). Confirms finding 2: the cron writes G-37g, rarely (flat-day bar / cap); most Grow Today holds come from Home builds; the Watchlist's daily record is cron G-37. Answered in the batch (implementer, read-only, 2026-12-17): app-source G-37 rows are written only by the 📋 Watchlist page after the 09:30 open, so no app rows after 12-01 means no post-open Watchlist visit on a hold day; not a bug.
- **C0 result (b), owner 2026-12-17:** META 12-16 and CPA 12-17 BUYs: `followed_signal` NULL, `trigger_type` MANUAL, `signal_seen` NULL. `trade_review._classify` maps NULL to "discretionary" (`trade_review.py:90-100`), so Track Record's app-followed count is not inflated by these two; D9's caption still guards a future "yes" on a held name.
- **C0 result (c), owner 2026-12-17:** no NULL `counterfactual` on any gate (16 gate ids with rows: G-01 1, G-02 1, G-05 11, G-06 104, G-07 512, G-13 416, G-16 15, G-18 1, G-20 150, G-23 63, G-24 28, G-28 292, G-29 323, G-31 2, G-37 163, G-37g 13). The truthy-only rule drops nothing. No rows yet for G-30, G-06g, G-25, G-26, G-04, G-09 (covered by the gate sets for when they fire). **C0 COMPLETE: no blocker for the build.**
- **C0 (owner, read-only SQL, before the build):** (a) `select source, gate_id, count(*), min(rec_date), max(rec_date) from gate_suppressions where gate_id in ('G-37','G-37g') group by 1,2;` (b) `select ticker, traded_at, followed_signal, trigger_type, signal_seen from trades where ticker in ('CPA','META') and traded_at >= '2026-12-16';` (c) `select gate_id, count(*) filter (where counterfactual is null) from gate_suppressions group by 1;`
- **C1:** new pure `stock_analyzer/gate_held_buys.py` + `tests/test_gate_held_buys.py`: `HELD_CALL_GATES`, `SELL_SIDE_CONFLICT_GATES`, `NO_TICKER_GATES`, `prepare_holds`, `coverage_start`, `position_at_day_start`, `holds_for`, phrase / surface maps; imports `COMPOSITE_BUY`, `gate_registry.GATE_IDS`. Planner: not in `_GATE_FILES` (measurement, like `self_track_record`).
- **C2:** `self_track_record.py` (`classify_buys(..., suppressions=None)`, `held_by`, `gate_held`, summary fields, captions); `app.py ~56375-56650`; `investigator.py:189-210,333-345` + bundle `app.py:~53924`; docstring + F-233.
- **C3 (gate files, Opus):** `debrief_unprompted.py` (`suppressions=`, `held_buys`, lines / prompt_line / tickers); `debrief_advisor.py:~728` passes existing `suppressions`.
- **C4:** `evening_debrief.py` (`held_today`, trend buckets, trend Go sentence, `bought_while_held`); `app.py:15890-16090`; optional `db.load_gate_suppressions(since=None)` (gate file) or the R7 C7 raise-don't-cache wrapper.
- **C5:** RecHistoryTrendHoldSilent per its row; `recommendations_history.py` + `app.py:40243`; screenshot check.
- **C6 (optional, D9):** Log Trade caption `app.py:~36238`, reads today's ledger rows (no new cache): "📉 The app held {T} back today ({gate phrase}) — it was not a buy call."
- **C7 docs (lead):** requirements F-233, F-336, the weekly unprompted F-ID (find or add); User Guide (My Edge, Debrief, weekly); architecture module entry; close the two register rows; add L rows SelfTrackLookbackCalendarDays, MonthlyOutsideIgnoresHold; shipped-log; queue; memory. No constants change.

Tests (minimum): C1 None / malformed / empty; counterfactual truthiness; every `GATE_IDS` key in exactly one set; composite boundary 65 in / 64.99 out / None-NaN-inf-"70" out, add-lane None in; window D−3 in / D−4 out / D+1 never; Fri/Mon in, Thu/Mon out, Thu 12-24 / Mon 12-28 out (pinned), Wed 11-25 / Fri 11-27 in; Watchlist row on a held-at-day-start name not counted, same-day first buy counted, sold-out-then-rebought; DST fills 2026-11-01 23:30 ET and 2027-03-14, after-hours 17:30 ET, weekend-dated, midnight-UTC broker import, untimed placeholder. C2 precedence cases; ledger None → old buckets; reconciliation with `gate_held` present; pre-coverage buy untagged; investigator wiring. C3 held buy moves out of `buys`, exact strings, named even if tagged "yes", None line, window = `recs_load_start`. C4 name kept after the brief drops it; never in `skip_picks`; trend unknown → unread baseline; weekend / holiday visit; late-logged trade not today.

## 7. Owner decisions (planner defaults)

- **D1** Core option: **B** (separate "Bought while held" graded bucket).
- **D2** Gate list as in (i); G-01/02/09/18/20 excluded (→ OwnBuyEngineViewUncaptured); §5a composite filter on G-07/G-16 new-pick rows. **Changed in the build (Opus review, 2026-12-17): G-24 (post-add cooldown) moved out of the tagging set into `OWNER_CAUSED_GATES`, because it fires on the owner's own add and would tag that buy as held; add-lane rows count only when the journal shows shares at the start of the row's day.** Owner may overrule.
- **D3** Window: each reader's existing call window, no new constant; log SelfTrackLookbackCalendarDays (L).
- **D4** Precedence: any call in the window wins.
- **D5** Abstentions: exclude and disclose; capture → joint design with OwnBuyEngineViewUncaptured.
- **D6** Plan vs Reality: count and name, no Missed / Dodged; fix "this morning" / "AM read".
- **D7** Weekly debrief: own header; name a held buy even if tagged followed.
- **D8** Fold RecHistoryTrendHoldSilent in as C5: yes.
- **D9** Log Trade caption (C6): yes, caption only, after C1–C4.
- **D10** History: one-time rule-change caption with the count; no version column.
- **D11** Placement: its own small batch right after M2 (not inside W1).

## 8. Stress test (planner)

1. `self_graded` shrinks, may flip to "Building" → rule-change caption + flip test.
2. Tiny `gate_held` n reads as "overriding holds pays" → same 8 floor, "observed pattern, not a verdict", never beside a Road Not Taken verdict.
3. G-07/G-16 rows aren't proof of a pick → "held back" wording; D2 can drop them.
4. Ruling-6 G-37 rows on held names would tag every add → day-start position rule + test (**cheapest high-value guard**).
5. Date-level matching: a morning G-29 that later cleared + 14:00 buy reads `gate_held` (true and consistent with `app_aligned`; documented).
6. Failed ledger read reading as "none" → `held_by` None + caption tests.
7. Investigator diverging from My Edge → C2 wiring test.
8. Plan vs Reality losing the name after a rebuild → ledger first + C4 test.
9. Tag read as endorsement → every string says "not a buy call".

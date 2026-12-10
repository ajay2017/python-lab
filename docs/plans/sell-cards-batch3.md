# Sell cards: one per name, right size — Batch 3 plan (decision-leak sweep 2026-11-28)

**Status (2026-12-10):** its split residuals (SplitDetectorTwoPaths, HeadlessBriefSplit, ForwardSimPeakSplit tier leg) shipped with R5 lane B `51211c1f`; LadderPeakJournal closed by R5 C7 measurement.

**Status (2026-12-09 tidy):** SHIPPED 2026-11-29 (`07b45657`); docs/shipped-log.md 2026-11-29 ("Sell cards: one per name, right size").

**Status:** DESIGNED 2026-11-28 (Opus planner, `claude-opus-5-5`, verdict **PROCEED WITH CHANGES**). Build after Batch 1, because the broker-only email section plugs into Batch 1's new send decision. **Owner took every default U1–U10 on 2026-11-29** (as listed below). Also fold in ProtectiveEmailTidy (1)–(3) and (9) from the Batch 1 review (`docs/bug-register.md`). One commit, Build = implementer, Opus review, with the review prompt split by item. Source: `docs/reviews/2026-11-28-decision-leak-sweep.md` Batch 3; owner ruling 7 (2026-11-28): a deterioration EXIT beats a Sell signal on the same name, and the Sell reason rides on it.

## The planner's three changes to the brief

1. **One "full exit" rule.** `_review_list`'s `_full_exit_tickers` (`daily_briefing.py` ~4019-4022) looks only at card kinds. It must read `risk_off_pool.full_exit_names(act_today, deterioration)`, the same rule the risk-off pool and C3c's earnings caption use.
2. **The broker count is a line on the card, never a new size.** Home adds it when drawing the card (from `_broker_drift_cache`) and the email adds it when built. It never changes a share count (one freshness per number).
3. **Build after Batch 1** (the premarket send block in `cron_runner.py` ~960-1020 changes there).

No new constant. The commit is large: 6 gate files, 2 new gate modules, app.py, notify.py and cron_runner.py.

## Behaviour

### 1. DetExitUnderSell (ruling 7)

Today:
- **App:** `_act_today` section 2 (~3477-3498) adds `sell_signal` for any Signal containing "Sell" / "Avoid" / "Weak Hold". Section 2.5 (~3505-3510) then skips any ticker already present, so the EXIT card is lost. `_consolidate_act_today` (~3860-3867) also prefers `_MECHANICAL_KINDS = {stop_breach, sell_signal}`.
- **Email:** never builds `sell_signal`; it emits `deterioration_exit` (`headless_alert_engine.py` ~550-566). So Home shows the weaker card and the email the stronger one.

New behaviour:
- **Order on one name:** stop_breach > deterioration_exit > sell_signal > deterioration_trim.
- **Sell + EXIT:** one `deterioration_exit` card ("REDUCE — Deterioration Exit", "exit most/all of N shares"). Its `why` gains "The composite signal is also {sig} (score {composite_score_text}/100)." and it carries a structured `sell_also: {signal, score}`. The 08:00 email's det-EXIT alert gets the same rider from the same function.
- **Sell + det TRIM:** unchanged; the Sell card keeps the Q7 floor fold.
- **Stop breach:** still wins over everything.
- **Weak Hold / Avoid:** kept verbatim in the sell-word list (no held label produces them today).

How each consumer must behave so app and email agree:

| Consumer | After | Change |
|---|---|---|
| `risk_off_pool.full_exit_names` | same set; the card now matches it | docstring only; keep the payload leg as a backstop |
| `_earnings_unconfirmed_items` (~3326) | caption dropped and the EXIT card shown (consistent) | none |
| `_review_list` `_full_exit_tickers` (~4019) | full exit: Review trims skipped / stop-only, no `min_trim` | switch to `full_exit_names(act_today, deterioration)` |
| fold floor (~4470-4495) | stays TRIM-only, now correct | regression test |
| `act_sell_cover` | `deterioration_exit` exit=True, so 🔧 Tune-up / 🔗 Risk Analysis / ⚖️ Rebalancer / `macro_trim_target` / `sector_cap_cover` defer in full | verify `_FULL_EXIT_KINDS` = EXIT_KINDS − sell_signal |
| `act_sell_mention.verified_sells`, `held_trim_owner`, `decision_bucket` chips | unchanged | none |
| `_reduce_calls` | 📈 Analysis banner's reason shows the EXIT why + rider | none |
| `act_trim_fold` | name is not a subject (full exit) | none |
| `breach_recovery` / `_breach_alternate_pass` | restores the EXIT with the rider | test |
| exit_signals capture (app.py ~8741-8760), Judge opinions (~8936-8950) | app writes EXIT, same upsert key `(ticker, signal_date, signal_type)` as the cron | reviewer confirms the key |
| 📒 Log this sell (app.py ~13031-13052) | offered, prefilled with the journal count | none |
| Email | gains the rider | `headless_alert_engine` ~556 |
| `_KIND_RANK` / consolidation | U7: EXIT 1, Sell 2; `deterioration_exit` joins `_MECHANICAL_KINDS`, tie-break by `_KIND_RANK` | `daily_briefing.py` ~3779-3792, ~3864 |

### 2. SellSizeJournalShares

The share count stays the journal count. The broker snapshot updates at a different time (~11:15 / 16:15 ET, 25 h staleness bound), so it is never mixed into a size; the card gets a dated "Robinhood showed …" line instead. Source: `broker_sync.decide_drift_banner`'s returned `diff`, already filtered by `_split_awaiting` (a trade logged after the snapshot never makes a line). Nothing is re-diffed.

Card lines (finalise wording in the spec; no `$`, no `**`):
- **Full exit (`stop_breach`, `deterioration_exit`), Robinhood shows more:** "Robinhood showed {rh} shares of {T} at {Fri Nov 27, 4:15 PM ET}; your journal has {book}. The exit is the whole position: sell every share you hold."
- **Full exit, Robinhood shows fewer (rh > 0):** "… fewer than your journal's {book}. Sell what you hold; if you already sold some, log it in 📒 Trade Journal."
- **Full exit, Robinhood shows none:** "Robinhood showed no {T} shares at {when}. If you already sold, log the sale in 📒 Trade Journal."
- **Partial (`deterioration_trim`, `risk_off_derisk`, a `sell_signal` with `min_trim`):** "This size is from your journal's {book} shares; Robinhood showed {rh} at {when}. Fix the journal (💰 Account → Broker Sync) and the size follows."
- **A `sell_signal` with no `min_trim`:** neutral "Robinhood showed {rh}, your journal {book} (at {when})."
- **Stale snapshot** (older than `SNAPTRADE_BALANCE_STALE_HOURS`, wording only): add "(not re-checked since)". Every Monday 08:00 email will be stale.
- **Verdict None / "unknown":** no Home card line (Notices already says "not checked"); one email footer line when the email has a share-sized alert (U6).
- **🙈 Hide values:** the pure function takes a `fmt` callable; app.py passes the Holdings "Shares" masking formatter, the email plain `fmt_shares`.

### 3a. LadderPeakJournal addendum

An unreadable journal, or a readable one with no open lots for a held name, makes the peak fall back to `DETERIORATION_PEAK_FALLBACK_BARS` (63) with `peak_since` / age None (headless ~186-195; app.py ~6438-6453). Both producers stamp `bundle["peak_basis"]` = `entry` | `no_journal_buy` | `journal_unreadable` | `lots_failed`; `deterioration_signals` copies it. An EXIT / TRIM Act card (and the 👁️ WATCH Review card) on a non-entry basis gets a caveat in `why`, e.g. "The trade journal couldn't be read, so this peak is the highest close of the last {DETERIORATION_PEAK_FALLBACK_BARS} sessions, which may be from before you bought {T}. Check the drop against your own buy before acting." The email det-EXIT alert gets the same caveat. The tier is kept (U8; precedent U-H: never hide a protective alert because an input was weak, say so).

### 3b. BrokerOnlyUnprotected

`rh_only` entries from the same verdict are positions Robinhood holds that the journal lacks; no stop, ladder or risk-off check runs on them.
- **Home:** a caption in the Act Today header area: "⚠️ Not protected: Robinhood showed {n} shares of {T} at {when} that your journal doesn't have, so no stop, deterioration or risk-off check runs on them. Log the buy in 📒 Trade Journal." Not a card; the Act count is unchanged.
- **Email:** `compute_protective_alerts` returns `broker_only` (list | None; None = not checked); `render_alert_email` gets a `broker_only` section styled like `split_withheld`; the email is sent even when that section is all it has; the section joins the fingerprint.
- **Lane colour:** U4.

### 3c. SplitFlagApp

`build_daily_briefing` gains `split_flagged=None`, passes it to `deterioration_signals` and returns `split_withheld` (sorted list, always present). app.py builds the set from Home's `_split_check_{date}` (~6903-6911, honours "dismiss") and passes it to both Brief builds (~7822, ~8263), the alerts annotation `deterioration_signals` call (~7907) and the Challenge call (~13132). Home's Act Today shows `split_detector.split_withheld_message(...)`. The set joins the `_home_synth_cache` signature; bump `_SYNTH_SCHEMA_VER` once for the whole batch (check the current value). A Sell on a split-flagged name still shows the Sell card.

## Owner questions (defaults)

- **U1 Full exit when counts differ:** keep the journal count + the Robinhood line "sell every share you hold". (Alt: print Robinhood's count as the size; not recommended, the snapshot can be hours old.)
- **U2 Partial trim when counts differ:** journal-sized trim + the line, no second size. (Alts: also show the size at Robinhood's count; hold the size until the journal matches, which would hide a protective trim.)
- **U3 Where Robinhood-only positions show:** Home Act Today caption + email section, email sent even when that is all it has. (Alt: Notices only + email.)
- **U4 Do Robinhood-only positions turn the premarket lane red?** No: a journal gap, not an engine fault, and after Batch 1 the email repeats daily. (Alt: red, like G-36.)
- **U5 Stale snapshot (> 25 h):** still show the mismatch, dated, "(not re-checked since)". (Alt: hide; would hide it every Monday.)
- **U6 Broker check couldn't run:** one email footer line ("Robinhood's share count couldn't be checked this morning; counts above are from your journal") when the email carries share-sized alerts; no Home per-card line.
- **U7 Act Today order:** deterioration EXIT ranks above a bare Sell card (display order only).
- **U8 Ladder on a fallback peak:** keep the EXIT / TRIM and add the caveat. (Alts: withhold like the split rule; downgrade EXIT to TRIM.)
- **U9 Two split detectors:** accept for now (app uses Home's detector, which honours a session-only "dismiss"; the email keeps `detect_split_adjustment`); log SplitDetectorTwoPaths.
- **U10 Scope of the broker line:** Act Today cards + the protective email only; Review-lane trims, 📡 Signals, 🔔 Catalyst Watch, ⚖️ Rebalancer and 🔧 Tune-up go in a SellSizeJournalSharesSiblings row.

## Build spec

**New gate modules** (`_GATE_FILES` +2, reasons in `docs/review-policy.md`):
1. `stock_analyzer/sell_card_owner.py` (pure): `SELL_SIGNAL_WORDS` moved verbatim from `daily_briefing.py` ~3478; `is_sell_signal`; `exit_tier_tickers(deterioration)`; `owner_kind(*, breached, sell_signal, det_tier)`; `sell_rider(sig, score)` / `rider_text(rider)` (via `score_text.composite_score_text`); `peak_basis(trades_readable, lots, *, failed=False)`; `peak_caveat(basis, ticker)`.
2. `stock_analyzer/broker_qty_check.py` (pure): `ticker_map(drift_verdict)` (None / non-dict / "unknown" / ("none", "no_holdings") → None; clean / stale_clean / awaiting_sync → {}; "drift" → `{T: {case: rh_more|rh_less|rh_none|rh_only, rh, book, captured_at, stale}}` from `verdict["diff"]`); `snapshot_label(captured_at, now_et, stale_hours)`; `card_line(entry, ticker, kind, *, has_size, fmt=None)`; `unprotected(tmap)` / `unprotected_lines(tmap, fmt=None)`; `unchecked_line(tmap, alerts)`; `FULL_EXIT_KINDS` / `PARTIAL_KINDS` asserted equal to `act_sell_cover` membership in a test.

**Existing files:**
- `daily_briefing.py`: section 2 skips `exit_tier_tickers(deterioration)` names and remembers their rider; the 2.5 EXIT card adds `sell_also` + rider, and the peak caveat on EXIT / TRIM; `_MECHANICAL_KINDS` += `deterioration_exit`, tie-break by `_KIND_RANK`, rank swap (U7), comments ~3773-3792; `_review_list` `_full_exit_tickers` → `full_exit_names`; section 0 WATCH caveat; `deterioration_signals` copies `peak_basis`; `build_daily_briefing(split_flagged=None)` → `split_withheld`.
- `risk_off_pool.py`: docstring only.
- `headless_alert_engine.py`: stamp `peak_basis` (~186-195); det-EXIT rider + caveat; isolated try: `db.load_broker_position_snapshot()` → `broker_sync.drift_excuses(trades_df if ctx["trades_read"] else None, captured_at)` → `decide_drift_banner(snap, ctx["holdings_df"], now_et, SNAPTRADE_BALANCE_STALE_HOURS, recent_trade_tickers=…, untimed_trade_shares=…)` → `ticker_map`; failure → None; each alert gets `broker_line`; result gains `broker_only`, `broker_unchecked_line`.
- `exit_advisor.py`: no logic change.
- `notify.py`: `render_alert_email(..., broker_only=None)`; render each card's `broker_line` (escaped) and a broker-only section; subject branch for a broker-only-only run on the `split_withheld` model; the unchecked line goes in `footer_lines`.
- `cron_runner.py`: pass `broker_only`; add `{"kind": "broker_only", "ticker": t}` to the fingerprint input and to the send / empty conditions, inside Batch 1's decision.
- `app.py` (render only): stamp `peak_basis` (~6438-6453); the split set to both Brief builds + ~7907 + ~13132; `tuple(sorted(split set))` into `_synth_sig` (~7660) + `_SYNTH_SCHEMA_VER` bump with a reason; `_bq_map = broker_qty_check.ticker_map(get_or_offline(st.session_state, "_broker_drift_cache"))` before the Act cards, one `safe_html` line inside `_render_act_card`; Act Today header `unprotected_lines` captions + `split_withheld_message`. No constant comparisons; no new session key; note the second `_broker_drift_cache` reader in `docs/coordination-caches.md`.

**Tests** (no app.py import):
- Ruling 7 grid: breach {no, yes} × Signal {Hold, Sell, Strong Sell, WITHHELD_SIGNAL} × det tier {None, WATCH, TRIM, EXIT}: at most one non-risk, non-premortem card per ticker, expected `owner_kind`, `sell_also` exactly on Sell + EXIT with no breach. Consolidation backstop (a hand-built list with both kinds collapses to EXIT). `_review_list` with Sell + EXIT + a profit-lock / earnings / weak-large trim: no `min_trim`, stop-only or dropped, C3c caption absent. Sell + TRIM regression (Q7 fold unchanged). `act_sell_cover.sell_cover_summary` exit=True. `_breach_alternate_pass` restores the EXIT with the rider. App / email parity (same EXIT tickers and rider string). Moving `SELL_SIGNAL_WORDS` is byte-identical for non-EXIT names.
- Broker line: None / "unknown" / no_holdings → None; clean / stale_clean / awaiting_sync → {}; qty_mismatch both ways, app_only, rh_only (only in `unprotected`); tolerance boundary |diff| == `BROKER_DRIFT_SHARE_TOL` → no line, just above → line; fractional 2.95 vs 3; stale boundary exactly `stale_hours` fresh (strict `>`), +1 s stale; time-context matrix (Friday 16:15 snapshot read Monday 08:00 stale, a holiday Monday, captured_at on the 2026-11-01 DST-end day in ET, a 17:00 trade after the 16:15 snapshot excused, untimed import at the 16:00 anchor excused only on an exact-shares match, a late-logged SELL → rh_none line, a late-logged BUY → rh_more until logged); the `fmt` masker leaves no count digits; email: a broker-only-only run sends, joins the fingerprint, escaped; a raising snapshot load → `broker_only` None + the unchecked line only with share-sized alerts.
- Peak basis: journal unreadable → caveat on app EXIT card and email; readable with no lots → `no_journal_buy`; lots → no caveat; exception → `lots_failed`; buy-day name with a readable journal → `entry`, dd 0 (2026-09-11 ON regression); caveat contains `str(DETERIORATION_PEAK_FALLBACK_BARS)`.
- Split: `split_flagged={"AAA"}` → no det card on AAA, `split_withheld == ["AAA"]`, a Sell on AAA still shows `sell_signal`; default None byte-identical; `_synth_sig` source contains the split set.
- Membership: the new modules are in `_GATE_FILES` (assert `_GATE_FILES` only).

**Docs (same commit):** requirements F-22a / F-22b / F-25d / F-25h / F-252 amendments + a new F-ID (verify free) for the Robinhood count on sell cards and broker-only positions (G-36 only if U4 = red); architecture (full-exit rule, headless broker read, the two modules); User Guide Act Today paragraph; coordination-caches (`_broker_drift_cache` second reader); bug register (close DetExitUnderSell, SellSizeJournalShares, BrokerOnlyUnprotected, SplitFlagApp; LadderPeakJournal addendum fixed, underlying degraded peak stays open; add SellSizeJournalSharesSiblings, SplitDetectorTwoPaths, LadderPeakLedger (exit_signals has no basis column, needs DDL), HeadlessBriefSplit (`headless_alert_engine.py` ~894), ForwardSimPeakSplit); review-policy reasons; CLAUDE.md `_GATE_FILES` count + queue line; shipped-log; `brief-breach-restore-and-fold.md` Q7 note.

## Siblings named, not fixed

Review trims (profit-lock ~4065+, earnings-week, weak-large ~4380, macro `macro_trim_target.size_trim`); the sector Hard Cap trim plan (`sector_trim_size.py` / `risk_advisor`); 📡 Signals / 🔔 Catalyst Watch / ⚖️ Rebalancer / 🔧 Tune-up sizes; Log-this-sell prefill (app.py ~13031); `forward_sim` peak / split; headless morning `build_daily_briefing` ~894; the email det EXIT has no share count (cosmetic).

## Reviewer checklist

The full-exit rule's three readers (a split-flagged name excluded from `deterioration` mustn't flip them; `_review_list` output unchanged for stop-breach-only / EXIT-only names); no path shows both `sell_signal` and `deterioration_exit` for one ticker (incl. `_breach_alternate_pass`, the `skip_breach` rebuild); memo covers the split set and the `peak_basis` inputs, `_SYNTH_SCHEMA_VER` bumped; the broker line only from `decide_drift_banner`'s filtered diff, never a re-diff against int-truncated port_df "Shares"; None / "unknown" never prints a "matches" line; stale wording from the pure module; fail directions (a snapshot failure never aborts `compute_protective_alerts`; a raising `card_line` never drops a card; `broker_only` three-state); `safe_html`, no `$…$` pair, no literal `**`, share counts masked under Hide values; the exit_signals / Judge upsert key matches the cron's; the broker-only fingerprint entry works with Batch 1's daily re-send. Live checks after deploy: a Sell + EXIT name shows one 📉 EXIT card with the rider; a qty-mismatch day shows the line on 🏠 Home and in the 08:00 email; Monday's email shows "(not re-checked since)"; the Robinhood-only section on a day with an unlogged Robinhood buy; the caveat only after a journal-read fault.

# (1b) SellInputsNotice: one "not an all-clear" line for every failed sell input

**Status:** SHIPPED 2026-12-04, C1–C5: C1+C2 `3e1c1db1`, C3 `47dcbe85`, C4 `399a76b1`, C5 docs; every chunk Opus-reviewed, final SHIP, 0 blocking. C4 review notes applied: the cron log reads "6-month S&P age: …" ("n/a (depth-only)" / "fresh or undated" when not measured), and no footer line when the deterioration engine raised. Siblings logged: ChipBrokerOnlyGreen, HeldStopBasisJournalUnread. Earlier status, kept below.

**Earlier status:** DESIGNED 2026-12-04 (Opus planner `claude-opus-5-5`, verdict **PROCEED WITH CHANGES**, read at HEAD `d1046a03`). **Owner took every default U1–U7 on 2026-12-04.** Build waits until YoungWindowShrink (the other session's fix, owner order 2026-12-04: 3C C9 → YoungWindowShrink → (1b)) has landed, because both touch `app.py` and the commit hook. None of (1b) depends on YoungWindowShrink. Not built yet.

Source rows (docs/bug-register.md): SellInputsNotice, RiskChipAllClearUnchecked, KeptStaleCountedUnrun, DetSpy6moBarAge, PremortemUnread / PremortemJournalFail. Builds on sell-check batch 3C (`docs/plans/sell-check-unread-3c.md`; F-334).

## Planner's changes to the proposal

- RiskBetaNoneSilent is **not** a header kind (U4). Beta cards are Tune-up types kept out of Act Today (`daily_briefing.py` ~3812-3820), and the sell leg is already disclosed by `risk_off_check.derisk_unchecked` (`beta_unmeasured` / `both_unread`). The remaining gap is a Tune-up completeness note in `concentration_recs.tuneup_note`. It depends on YoungWindowShrink (`risk_window.book_returns` changes the joined return count) and needs an app-only flag, since the cron passes `risk_recs=[]`. It stays in batch (5).
- Two inputs fold into one item each (one input, one count).
- **Memo hole (blocking if missed).** `_synth_sig` builds its manual-stops term from the local that becomes `{}` when the read fails (`app.py` ~7876-7879). A readable empty table followed by a failed read signs the same, so a memoised Brief is served with no disclosure. C3 must add `_manual_stops_unreadable` to the signature.
- The risk chip steps down at render only. `classify_risk_banner`, `risk_banner_record_label`, the memo bundle and the weekly-thesis record label are untouched.

## Today's header logic (verified)

`app.py` ~14431-14455: Brief offline → Act cards → a `sell_check_notice` short → Robinhood-only header → "✅ you're set". The calm box is at ~14504-14514. None of the inputs below feeds it today.

## Kinds (verified in code by the planner; wording is the spec)

Order (relative order of today's kinds is kept, so existing pins hold): `holding_unpriced`, `manual_stops_unread`, `no_stop`, `deterioration_depth_only`, `deterioration_benchmark_stale`, `risk_off`, `benchmark_stale`, `premortem_unread`.

**K1 `holding_unpriced`.**
- **Verified gap:** a holding dropped from `port_df` (`portfolio.py` ~754, `dropped_holdings`) shows only in the dock Notices tab (`app.py` ~6979-6984). Its stop, exit and de-risk checks don't run, and the size limits are measured without it.
- **Source:** `_synth_unpriced = buy_check_state.unpriced_holdings(holdings, port_df)` (`app.py` ~7858, already in the signature). Three-state: dict, `{}`, None.
- **short:**
  - one name: "{T} couldn't be checked"
  - several: "{n} holdings couldn't be checked"
  - None (U5): "holding check couldn't be confirmed"
- **text:**
  - one name: "{T} was left out of today's portfolio figures (no price from any provider, or its shares or cost on record can't be used), so its stop, exit and de-risk checks didn't run and the sector and single-name size limits were measured without it. Check it at your broker before relying on today's calls."
  - several: "{A, B and C} were left out of …, so their stop, exit and de-risk checks didn't run and … measured without them. Check them at your broker …"
  - None: "It couldn't be confirmed that every holding was priced this run, so a holding may have had no stop, exit or de-risk check. Check your broker before relying on today's calls."
- **Cron:** already covered. `held_unchecked` is a lane failure (`protective_coverage.py` ~301-308) with a footer line (~354-365).

**K2 `manual_stops_unread`.**
- **Verified gap:** Home shows a red `st.error(MANUAL_STOPS_UNREADABLE_BANNER)` (`app.py` ~6947-6950), but the header still reads "✅ you're set". Stop breaches are checked against the automatic stops only, because the local copy becomes `{}`.
- **short:** "stop check couldn't fully run"
- **text:** "Your manual stops couldn't be read, so stop breaches were checked against the automatic stops only. Every sale at a crossed automatic stop stands: the stop in force is never below the automatic one. No decision on a sale at or near a manual stop above the automatic one: if one has been crossed, no card shows. A raise-stop call is measured from the automatic stop: where your manual stop is already higher, keep yours. This clears when 🏠 Home reads your manual stops again (refresh 🏠 Home)." (VerifyWithBrokerLines 2026-12-25; was "…would show no card. Check your broker's stop orders.")
  - K3 names fold in: " {T} has no automatic stop, so it had no stop check at all." / " {A and B} have no automatic stop, so they had no stop check at all."
- **Source:** `_manual_stops_unreadable` (`app.py` ~6927).
- **Cron:** already covered (`manual_stops_unreadable` is a red lane failure, `cron_runner.py` ~767-770).

**K3 `no_stop` (U1 = yes, any reason).**
- **Verified gap:** `young_holding_stop.none_notice_markdown` (~180-188) renders an amber warning ("Nothing in the app will tell you to exit it until a stop exists"), but the header still says "you're set". Latent today: ANT's manual stop is in force.
- **Source:** new pure `young_holding_stop.stopless(held_stops, manual_stops)` → `[{ticker, reason, bars, need}]` from `split_stop_rows(...)["none"]`, the same rows Home renders.
- **short:**
  - one name: "{T} has no stop"
  - several: "{n} holdings have no stop"
- **text:**
  - short history: "{T} has no stop: only {bars} completed session(s) of price history ({need} needed), so no stop breach can be flagged for it. Set your own stop on 🏠 Home or at your broker."
  - other reason: "{T} has no stop: no automatic stop could be built, so …"
  - several: "{A} ({bars} of {need} sessions) and {B} (no automatic stop could be built) have no stop, so no stop breach can be flagged for them. Set your own stops on 🏠 Home or at your broker."
  - `need` comes from the result, never a literal.
- **Cron:** already covered (the footer carries `young_holding_stop.plain_notes`, never red by F-320 design).

**K4 `premortem_unread`** (covers PremortemUnread and PremortemJournalFail).
- **Verified gap:** `detect_premortem_triggers` returns `[]` when `trades_df` is None or empty (`premortem_monitor.py` ~228-229; call at `daily_briefing.py` ~5213). The premortem card is a high-priority Act Today item (~3693-3714), and nothing discloses the gap.
- **Source:** new always-present Brief key `premortem_unread = _trades_unread and port_df has rows`. The existing `_trades_unread` (~5228-5229) folds both the app shape and the cron shape. The legacy shape (None, False) stays False.
- **short:** "pre-commitment check couldn't run"
- **text:** "The trade journal couldn't be read, so the exit commitments you wrote at each buy (the Pre-Mortem triggers) weren't checked today: one that fired would show no card. Refresh the page; if this stays, check your own exit levels." **Changed 2026-12-05 (R1-A, HeldStopBasisJournalUnread):** a second sentence now reads "The automatic stops couldn't be checked against your buys either: each holding's stop stays at or above yesterday's saved stop where that still applies, otherwise a simpler stop from the last close; one with no usable price history has none (listed separately)."
- **Cron:** not applicable. The lanes never run premortem, and an unread journal is already red there (`journal_read.failure_line`).

**K5 `deterioration_benchmark_stale`** (U3 = yes; DetSpy6moBarAge disclosure only, exits unchanged).
- **Classification:** "read old data", not "couldn't run". Computed only when `deterioration_basis == "full"`, so it never overlaps depth-only.
- **Source:** new `benchmark_age.frame_age(spy_df, *, today)` → `{"last_bar", "sessions_old"}` (sessions_old ≥ 1) or None.
  - Reuses `protective_coverage.last_bar_session` and `sessions_old`: zero tolerance against `previous_trading_day`, as U6 set for 3C C8. No new constant.
  - Kept separate from `benchmark_age._LEGS`, so the regime machinery is untouched.
- **short:** "exit check read old S&P 500 data"
- **text:** "The S&P 500's last close in the exit check's 6-month history is from {Mon Nov 30} ({n} trading session(s) old), so the lagging-the-market exits compared today's prices with an old S&P 500 close: a deterioration trim or exit may be missing or wrong today. Check the S&P 500 before acting on one."
- **Cron:** `spy_6mo` (`headless_alert_engine.py` ~185-188) gets the same log line and footer line. It is never a lane failure and never a `_footer_items` entry.

**One input, one count (decided in `sell_check_notice.items`):**
- When manual stops are unread, K3's names fold into K2's text.
- K3 leaves out every K1 ticker.
- K5 and depth-only can't both appear.

**Source plumbing:** one Brief kwarg, `sell_inputs={"manual_stops_unread", "stopless", "unpriced", "spy_6mo_stale"}`, echoed as the result key `sell_inputs` (the `benchmark_stale` pattern). A missing key means not wired, so nothing is said. No new session cache, so no `coord_freshness` entry.

## Risk chip (RiskChipAllClearUnchecked; U2 = grey "Check Incomplete")

- **Function:** `home_risk_synthesis.chip_after_sell_checks(label, color, its, *, brief_offline) -> (label, color)`. It returns `(RISK_BANNER_INCOMPLETE_LABEL, _COLOR)` ("Check Incomplete", grey `#9ca3af`) only when the label is "All Clear" AND any of these holds:
  - `brief_offline` is True;
  - `its` is None;
  - `sell_check_notice.header_short(its)` is not None.
  - Every other label passes through.
- **Wiring:** called at render only, just before the Command Center markdown (`app.py` ~9563), into new locals; never `_rag_label`.
  - `brief_offline` = `act_today_view.is_offline_brief(_daily_brief)` or `_daily_brief` is None.
- **Sibling, not folded:** the chip can read green beside the Robinhood-only header. Row ChipBrokerOnlyGreen.

## KeptStaleCountedUnrun (U6 = mixed wording)

- **Stale kinds:** `STALE_KINDS = {benchmark_stale, deterioration_benchmark_stale}`. Items keep their `{kind, short, text}` shape.
- **`header_short`:**
  - one item: its own short;
  - all "couldn't run": "{n} sell checks couldn't fully run" (unchanged);
  - all stale: "{n} sell checks read old data";
  - mixed: "{u} sell check(s) couldn't fully run, {k} read old data".
- **Only when a stale item exists:**
  - snapshot heading: "Sell checks that couldn't fully run or read old data today (say this in the narrative; today is not an all-clear):";
  - `snapshot_context` empty text and title: "…some sell checks couldn't run or read old data (listed below)." and "Checks that couldn't run or read old data", through `sell_check_notice.snapshot_phrase(its)`;
  - Signals no-alerts line: "No active alerts from today's signals; see the amber line above for the sell checks that couldn't fully run or read old data."
  - Every day without a stale item stays byte-identical.
- **Kept-leg note inside a risk_off item** (no de-risk trim exists there): it ends "…check today's {VIX} before trimming your highest-beta holdings yourself." This is the `benchmark_age.note(..., trims_armed=False)` variant. The standalone `benchmark_stale` item keeps "before acting on a de-risk trim".
- **Not folded:** the Summary / Risk Analysis posture-caption wording on a calm book (left on the row).

## Chunks (one commit each, in order; failing tests first)

- **C1, pure decision** [decision-bearing → Opus reviewer, with C2]:
  - `sell_check_notice.py`;
  - `benchmark_age.py` (`frame_age`, `exit_note`, the note variant);
  - `young_holding_stop.py` (`stopless`);
  - `snapshot_context.py` (the phrase);
  - `home_risk_synthesis.py` (the chip function);
  - new `tests/test_sell_inputs_notice.py`;
  - update the C8 pins in `tests/test_sell_check_3c_c8.py`: the mixed header, and the "yourself" texts.
- **C2, `daily_briefing.py`** [gate → reviewer]:
  - the `sell_inputs` kwarg plus its echo;
  - the `premortem_unread` key;
  - the docstring;
  - grep `tests/test_daily_briefing.py` for key-set pins.
- **C3, `app.py` wiring** [coordination → reviewer]:
  - build `_sell_inputs` next to `_synth_unpriced`;
  - `_synth_sig` gains `_manual_stops_unreadable`, the stopless tickers and reasons, and the 6-month last-bar ISO date;
  - `sell_inputs=` on both Brief builds;
  - `_SYNTH_SCHEMA_VER` 54 → 55 (grep tests for the pin);
  - the chip call at ~9563.
- **C4, cron** (U3) [reviewer]:
  - `headless_alert_engine._build_context` computes `frame_age(spy_6mo, today)`;
  - `cron_runner` gets a `benchmark age:` log line and a footer line, never in `lane_failures` / `_footer_items`.
- **C5, docs** [lead; policy text]:
  - requirements F-334 (the new kinds, the chip, the stale wording; remove its "Known gap"), G-36 (the 6-month leg), F-320 (the header leg);
  - User Guide: 🚀 Start Here → Daily workflow step 2, the Act Today paragraph and the Signals paragraph;
  - `docs/user-manual.md` §I.2;
  - `check_constants_documented.py`;
  - bug-register: close SellInputsNotice, RiskChipAllClearUnchecked, KeptStaleCountedUnrun, PremortemUnread, PremortemJournalFail and DetSpy6moBarAge; add rows ChipBrokerOnlyGreen and HeldStopBasisJournalUnread;
  - shipped-log, the CLAUDE.md queue line, this Status.
  - No new `_GATE_FILES` member.

## Tests the build must include

- **Every kind:**
  - one and several names, and the "1 completed session" plural;
  - no `$`, `**` or `<` in any text (a property test over every kind);
  - never raises on junk input;
  - a legacy Brief without the key adds nothing.
- **One count per input:**
  - manual stops unread plus a stopless ANT → one item, header "stop check couldn't fully run";
  - a ticker both unpriced and stopless → named only in K1;
  - depth-only plus a stale 6-month frame → depth-only only.
- **K1 three-state:** `{}` → nothing; None → the "couldn't be confirmed" item.
- **Byte-identical with no stale item:** the snapshot heading, the no-alerts line, and every existing 3C C4 / C6 / C8 string.
- **Chip:**
  - every label × {[], items, None, offline}: only "All Clear" changes;
  - AST check: the chip call comes after the memo-bundle write and before the Command Center markdown, and `_rag_record_label` never reads it.
- **`premortem_unread`:**
  - True for the app shape (None, unread) and for the cron shape (empty frame, `trades_unread=True`);
  - False for an empty book and for the legacy shape (None, False).
- **Memo invariant:**
  - two signatures differing only in `_manual_stops_unreadable` (a readable empty table vs an unreadable one) are not equal;
  - AST checks: both builds pass `sell_inputs=`, and `_synth_sig` contains each new term.
- **6-month frame age (the 3C C8 time-context matrix, through `frame_age`):**
  - Sat / Fri → fresh; Sun / Thu → 1;
  - Mon 11-30 / Fri 11-27 half day → fresh;
  - Thu 12-24 half day / Wed 12-23 → fresh;
  - Fri 12-25 holiday / Thu 12-24 → fresh;
  - Tue 2027-01-19 / Fri 01-15 → fresh;
  - after close with today's bar → fresh;
  - tz-aware bars across the 2027-03-14 DST change → correct ET dates;
  - RangeIndex → None.
  - Cron: the footer line appears and the item never reaches `lane_failures`.

## Owner decisions (2026-12-04, every default)

- **U1:** a holding with no stop steps the header down, whatever the reason, until a stop exists.
- **U2:** an "All Clear" risk chip becomes grey "Check Incomplete" when a sell check couldn't run or the Brief is offline.
- **U3:** fold DetSpy6moBarAge's disclosure into (1b): app item plus premarket footer and log, never red, exits unchanged.
- **U4:** RiskBetaNoneSilent stays in batch (5) as a Tune-up note, designed after YoungWindowShrink.
- **U5:** an unpriced check that couldn't be verified (None) still steps down.
- **U6:** mixed header wording ("1 sell check couldn't fully run, 1 read old data").
- **U7:** NewsPartialUnderFive keeps its batch (5) slot.

## Risks and coordination

- **Calm posture:** the new step-downs fire only on a data failure or a holding with no stop. No constant, card, size or arming changes.
- **Duplicate mentions on Home are deliberate:** the manual-stops banner and the no-stop warning stay. The Act Today warning says the all-clear is withdrawn; the banner says what failed.
- **Siblings named, not fixed:**
  - HeldStopBasisJournalUnread: with an unread journal the held stops fall back to prior-close stops, which `stop_basis_notice` discloses in the dock;
  - ChipBrokerOnlyGreen;
  - the posture captions on a calm book.
- **AI snapshot:** its hash changes on days with a new item, so the narrative regenerates then.
- **Shared files:** `app.py` is shared with YoungWindowShrink and BuyWindowSplit, so commit in sequence.

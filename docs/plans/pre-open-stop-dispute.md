# Pre-open stop dispute: the Finnhub-lag read (PreOpenStopDispute, ESDP O4)

**Status:** PRE-REGISTERED 2026-12-30 (owner Q1 / Q2 / Q2a / Q3 as recommended, after an Opus planner v6-v11 and five adversarial rounds; v11 CONFIRMED, 0 blocking). Never move a value in section 4 after data is seen. Build (F10 + F11 + Q2a) is lane A, one reviewed commit; the readout module and script come before the first read (2027-02-15), planner first, with their own adversarial pass.

---

MODEL: Opus 5.5 (claude-opus-5-5)

# ESDP O4 v11: measurement first, then a pre-registered read (complete, standalone)

Replaces esdp_o4_v10.md in full; v5 §3 (the C1 None line) still stands. Folds in c:/tmp/planner_1230/esdp_o4_v10_adversarial.md (G1, G2, the N3 / N4 wording, and the optional all-three-NULL clause), using the reviewer's exact replacement text throughout. I found no concrete defect in it. HEAD 3cb0439f, plus lane A's uncommitted hunks; app.py is cited by anchor. Read-only, no pytest.

**Markers:**
- **[NEW v11]** / **[CHANGED v11]**: new this round; needs the confirming pass.
- **[v10]** / **[v9]** / **[v8]**: confirmed by that round's adversarial.
- **[carried]**: earlier rounds.

**DESIGN VERDICT: PROCEED.**
- Run no count now.
- Build F10 (with Q2a's phase-aware write) and F11.
- The owner pre-registers §4 now. The first read is on or after 2027-02-15, through a readout that gets its own adversarial pass first.

---

## 1. Owner questions (short form, ready for AskUserQuestion)

**Q1. Store both prior closes (F10 + F11)?** Checked: **KEPT**.
- **Label:** Yes, build F10 + F11 (recommended)
- **Description:** Save Finnhub's and Yahoo's prior close and the measurement time on each daily cross-check row (a DDL you run first), and never prune that table.
- **Worst case:** pushed before the DDL, one trading day of exact-test data is lost. 🩺 stays green, so a first-session read-only count is the guard.

**Q2. Pre-register the lag read (§4)?** Checked: **CHANGED** (v10's "eligible as R" definition; **[CHANGED v11, G2]** the short form now states the hysteresis, the cutoff as a function of N, and the too-loose worst case).
- **Label:** Yes, fix the rule now (recommended)
- **Description:** Five dated reads, 2027-02-15 to 12-31, counting runs of disputed sessions. With 8 runs, build B at 7 or more Finnhub-lag runs and choose A at 1 or fewer; larger counts follow the table (e.g. 15 of 20). Chance of a false call is at most 9/256 per side per read. Otherwise no call yet: the status quo (C) continues. Once a call is made it stands until the opposite cutoff is crossed. Still no call at the 12-31 read → C for good.
- **Worst case:** Too strict: no call (or a standing A), and on a lag day a real stop sale is delayed one session (a move of up to about 0.33% of equity, not an expected loss). Too loose: a coincidence-driven call locks in; under B that means a false sale on a chance signature match (up to about 0.40% of equity per event). Without Q2a, N likely never reaches 8, so the outcome is C.

**Q2a. Keep the day's in-session reading (phase-aware write)?** Checked: **KEPT** (v10's skip, confirmed; G1 is an implementation precision fix, so the owner-facing text doesn't change).
- **Label:** Yes, write phase-aware (recommended)
- **Description:** A reading taken in session overwrites the day's row. One taken after the close or overnight is written only if the day has none. One stamped on another day is skipped.
- **Worst case:** the "widened since" note compares against the last in-session reading, not the evening's (display only). An evening-only day still gets its row but never counts as R.

**Q3. Run a count now?** Checked: **KEPT**.
- **Label:** No, wait for the first dated read (recommended)
- **Description:** Only 3 usable sessions exist since 12-28, the values aren't fixed, and today's rows carry the off-day, cross-midnight and evening-overwrite errors this design removes.
- **Worst case:** the status quo runs until the first decisive read (likely the sunset): a few events a year, each a move of up to about 0.3-0.4% of equity.

---

## 2. The record [carried]

2026-08-31 had two faults in a row:
- Yahoo's bar lagging (yfinance_provider.py:542-550; fixed, and C0 date-guards it);
- then Finnhub's `pc` one session behind past the open (architecture.md:890).

The prior: one Finnhub morning against six or more Yahoo-side incidents. The stored |F−Y|/F gap can't say which side lagged; F10 fixes that.

## 3. Build

### 3.1 F10 + Q2a's write mode

- **DDL** [carried; cite v10, N8]. Owner-run before the push; new file `docs/sql/price-xcheck-history-prev-closes.sql`. Update db.py:603-630 and architecture.md §6.27 (:1800-1816).
  ```sql
  ALTER TABLE public.price_xcheck_history
      ADD COLUMN IF NOT EXISTS primary_pc  NUMERIC,
      ADD COLUMN IF NOT EXISTS other_pc    NUMERIC,
      ADD COLUMN IF NOT EXISTS measured_at TIMESTAMPTZ;
  ```
  §6.27 prose [v8]: "not `_READONLY`-gated (no model call; idempotent upsert), so a read-only viewer's Home visit also writes the day's row", plus the three columns and the write mode.
- **Write site** [v9]: anchor `if st.session_state.get("_price_xcheck_logged_date") != _xc_today_str and _xc:` (working tree :9617; the flag is set at :9631).
  - Add `primary_pc`, `other_pc` and `measured_at` (from `_xc_stamped["measured_at"]`).
  - The batch carries one measurement, so one stamp and one mode, and is never split.
- **Write mode** (pure module `stock_analyzer/xcheck_history_write.py`, joins `_GATE_FILES` with a review-policy line):
  - **[v10, N6]** `write_mode(measured_at, check_date) -> "overwrite" | "insert_if_absent" | "skip"`:
    - **"skip"** when `measured_at` is an aware datetime whose ET date ≠ `check_date`. **[NEW v11, G1]** `check_date` is accepted as a `date` or an ISO `"YYYY-MM-DD"` str (the app passes `_xc_today_str`, a str) and normalized with `date.fromisoformat` before comparing (a `datetime` passed as `check_date` is reduced with `.date()` first, since `datetime` subclasses `date`; lead nit fold after the v11 confirm, with a test). If `check_date` is neither (unparseable), return "insert_if_absent", the same as an undatable stamp. A type mismatch must never turn into a skip.
      - That is a cached measurement from the previous evening written just after midnight. It is mislabeled for every reader (the B2 pin rejects it; "widened since" would show the wrong day's gap), so writing it adds nothing. Without skip, it would block that day's own after-close row (Pv / X).
      - **On "skip" the app neither writes nor sets `_price_xcheck_logged_date`**, so the same browser session writes the day's row at its next render with a fresh measurement. The flag logic stays in app.py; the decision stays in the module.
    - **"overwrite"** when the stamp is aware, same ET date, and `session_phase.phase(measured_at)["phase"] == OPEN`.
    - **"insert_if_absent"** otherwise: AFTER_CLOSE, PRE_OPEN, CLOSED_DAY or UNKNOWN on the same date; and naive / str / None stamps, which can't be dated.
  - The save takes `insert_only`. With it set, it calls `upsert(rows, on_conflict="ticker,check_date", ignore_duplicates=True)`. postgrest 2.29.0 is pinned (requirements.txt:9 / :89) and sends `resolution=ignore-duplicates` [v9].
  - **TypeError compat [v10; wording CHANGED v11, N3]:** `except TypeError` wraps ONLY the builder call `.upsert(..., ignore_duplicates=True)`. On it: write nothing, no plain-upsert fallback, `_record_db_error("price_xcheck_history_insert_only_compat: <exc text>")` once per process. A TypeError from `.execute()` takes the generic path: swallowed as today, with no compat record, no strip and no retry. Only a column-named error (CHANGE 1) strips.
- **CHANGE 2** [v8]: aware datetime → isoformat; naive datetime → None; a str only if it parses as aware; else None.
- **CHANGE 1** [v8]: strip-and-retry only on an error naming one of the three new columns. It keeps the mode and records `price_xcheck_history_newcols` once per process (a log line, not an alarm).
- **Live check** [v10, N4 + N5; parts CHANGED v11], in docs/live-checks.md:
  - **At the push, record [v10, N5]:** the F10 / Q2a deploy commit SHA and its first full trading session. Pre-registered regime buckets: `check_date` before that session = pre-Q2a; on or after it = post-Q2a; the deploy day in its own bucket. If Q2a ships in F10's commit, the boundary equals F10's go-live.
  - The lead runs, read-only, on the first trading session after the push:
  ```sql
  SELECT count(*) FILTER (WHERE measured_at IS NOT NULL) AS with_stamp,
         count(*) FILTER (WHERE (measured_at AT TIME ZONE 'America/New_York')::date = check_date::date) AS stamp_on_day,
         count(*) FILTER (WHERE (measured_at AT TIME ZONE 'America/New_York')::time >= '09:30'
                            AND (measured_at AT TIME ZONE 'America/New_York')::time <  '16:00') AS in_session,
         count(*) AS all_rows
  FROM price_xcheck_history WHERE check_date = '<that session, YYYY-MM-DD>';
  ```
  - **Pass:** `with_stamp` > 0 and `stamp_on_day = with_stamp`, except a row whose `created_at` falls between 00:00 and 00:05 ET. Under "skip" such rows should no longer appear; one that does is worth a look, not a fail.
  - **Fail:** `all_rows` > 0 and `with_stamp` = 0. Either the DDL is missing (confirm with 🩺's `price_xcheck_history_newcols` line) or the stamp is being coerced away.
  - **Inconclusive [CHANGED v11, G1]:** `all_rows` = 0 AND the owner confirms no in-session Home visit with holdings that session. `all_rows` = 0 after a known in-session Home visit is a **Fail** (the write is skipping or erroring; check 🩺).
  - **Write-mode check [CHANGED v11, N4]:** on the first session with both an in-session and an evening Home visit, every ticker that has an in-session-stamped row the morning would also have written keeps an in-session stamp. Concretely: `in_session = with_stamp`, or the rows stamped after the close are only names absent from the in-session read (named by Home's 'No cross-check reading for …' line, or bought after it). On an early-close day the upper bound is '13:00'.
- **Review and lane** [carried]: lane A builds it. db.py and the new module are gate files, so an Opus reviewer is required. The app.py comment "lagged two sessions behind" (near the `_xc_validator_down` hoist) → "one session" rides along.
- **Tests:**
  - [v8 / v9] prior closes and stamp carried; isoformat str with no datetime in the payload (`json.dumps`, no `default=`);
  - [v8 / v9] naive → None; malformed or naive str → None; aware str passes;
  - [v8 / v9] column-named error strips once (flag reset with `monkeypatch`); a generic error doesn't strip; no retry on success; legacy row loads;
  - [v8 / v9] `ignore_duplicates=True` exactly when `insert_only`; the strip-and-retry keeps the mode; AST pin that the app takes the mode from `write_mode`.
  - **`write_mode` boundaries [v10, N2]:** stamps are built in UTC (`datetime(..., tzinfo=timezone.utc)`) or with `ET.localize`, **never `tzinfo=ET`** (pytz gives LMT −4:56, so a "09:30" test would really test 09:34):
    - 2027-03-15 (the Monday after the 03-14 change) 13:30:00Z = 09:30 EDT → overwrite; 13:29:59Z → insert_if_absent;
    - 2027-03-12 14:30:00Z = 09:30 EST → overwrite; 14:29:59Z → insert_if_absent;
    - the close 16:00 ET and 2026-12-24 13:00 ET (early close) → insert_if_absent; **[NEW v11, optional taken]** 2026-12-24 12:59:59 ET → overwrite;
    - a weekend / holiday stamp on its own date → insert_if_absent;
    - naive / str / None → insert_if_absent.
  - **Skip tests [CHANGED v11, G1; replaces v10's N6 tests]:**
    - a stamp at 23:58 ET on D−1 (built in UTC) with `check_date` passed as the str `"D"` → "skip"; the same with a `date` → "skip";
    - a stamp at 00:02 ET on trading day D with `check_date` as the str `"D"` → "insert_if_absent" (PRE_OPEN), and with a `date` → the same;
    - a stamp at 10:00 ET on trading day D with the str `"D"` → "overwrite" (pins that the app's str form never skips a same-day OPEN batch);
    - an unparseable `check_date` → "insert_if_absent";
    - app wiring (AST): `write_mode` is called with `_xc_today_str`; the `save_price_xcheck_history_batch` call and the `_price_xcheck_logged_date` assignment both sit inside the same non-"skip" branch.
  - **TypeError tests [CHANGED v11, N3]:**
    - a TypeError from the builder call → no write, one "compat" record, no plain-upsert call;
    - a TypeError from `.execute()` → swallowed as today: no compat record, no strip, no retry.

### 3.2 F11: protect the table [v8; the N1 sibling v10]

- Move `"price_xcheck_history"` from `_ORPHAN_CACHE_TABLES` (data_maintenance.py:107) to `_PROTECTED_TABLES` (:49-65).
- Same commit, every "8 tables" sibling → 7 / drop the name:
  - data_maintenance.py:97-99, :139, :173;
  - system_health.py:1131;
  - db.py:2124;
  - **db.py:2140-2147 [v10, N1]**: the `load_ticker_last_touched` docstring, "8" twice → 7, and drop `price_xcheck_history` from the multi-row list. A gate file: it rides F10's reviewed commit;
  - tests/test_data_maintenance.py:57 and :70;
  - tests/test_db_data_maintenance_helpers.py:101-103;
  - docs/plans/data-maintenance-framework.md:84-86 (add) and :90;
  - docs/architecture.md:623 (constants row, a lead edit) and :2789-2792.
- Tests: membership in `_PROTECTED_TABLES` and absence from `_ORPHAN_CACHE_TABLES`.

### 3.3 The straddle subset: a join, no DGR change [v8]

- Join `stop_dispute_closes` s (close_session c; `primary_close` = Finnhub's `pc` read on the next session; `history_close` = the held history's close of c) to `price_xcheck_history` X:
  - `X.check_date = s.close_session::text`;
  - `X.other_pc` not NULL;
  - `validator_source = 'yahoo_finance'`;
  - X passes the §4 row-session pin.
- Tests per straddle row:
  - Finnhub lag: `|primary_close − X.other_pc| / primary_close × 100 <= 0.1`;
  - history-side lag: the same test with `history_close`. Judged as not-lag and reported.
- One row per close (the earliest `measured_at`), and the writer split is reported.
- Context only.

## 4. Pre-registration (proposed; the owner sets the values; fixed before any read)

**Question and directions** [carried]:
- The question: among prior-close disputes from 2026-12-28 on, what share of incidents are "Finnhub's prior close sits on the session before"? It decides only whether B is worth building, or A.
- **B (per-case):** when this dispute has the signature, the history close decides, pre-open and in session.
- **A:** keep S2b's watch and extend it to the pre-open.
- **C (KEEP):** the status quo.

**Definitions:**
- **D** [v8] = the dispute row's `check_date`. It must be a trading day; off-day rows are excluded and counted as `off_day_rows`.
- **Row-session pin [v10, F1']:**
  - **Eligible as R [v10; precedence CHANGED v11]:** a row with `measured_at` not NULL passes the R pin (phase OPEN, `session == check_date`). A row with `measured_at`, `primary_pc` and `other_pc` all NULL (pre-F10, or stripped by CHANGE 1) follows the pre-F10 trading-day rule (its `check_date` is a trading day).
  - "Pre-F10" is defined by the column, not by a deploy date (`measured_at`, `primary_pc` and `other_pc` all NULL = the pre-F10 rule, whatever the row's date; lead nit fold after the v11 confirm).
  - **Refinement [v10]:** a row with `measured_at` NULL but `primary_pc` or `other_pc` set is NOT eligible, and counts as `row_session_mismatch`. Its prices would enter the exact test with no session check. Only CHANGE 2 coercing a stamp away can produce such a row, so the rule is otherwise inert.
  - **Eligible as Pv / X:** `measured_at` not NULL and `session_phase.phase(measured_at)` gives `session == check_date` with phase OPEN or AFTER_CLOSE.
  - AFTER_CLOSE R rows are reported as a context split. Anything else that fails is not judged and counted as `row_session_mismatch`.
- **d1** = `previous_trading_day(D)`; **d0** = `previous_trading_day(d1)`, both in Python (data.py:221) [v8].
- **Cron rows r1 / r0 / r_-1** [v8]:
  - `source = 'cron_premarket'`, `phase = 'pre_open'`, `price_cached IS NOT TRUE`, `price_session = previous_trading_day(session_date)`;
  - at `session_date` D / d1 / d0;
  - the earliest `seen_at` when several qualify; a disagreement beyond tol = missing.
- **Pv** [v8] = the eligible row with `check_date = d1`, `other_pc` not NULL, `validator_source = 'yahoo_finance'`. V = `Pv.other_pc`, else `r0.price`, else not judged. On the r0 fallback, a missing r_-1 means not judged.

**Judging (one method per dispute)** [v8]:
- **Exact test** (R has F10's columns):
  - Finnhub lag = `|R.primary_pc − V| / R.primary_pc × 100 <= tol`;
  - Yahoo-side lag = `|R.other_pc − V| / R.other_pc × 100 <= tol`: not-lag, reported;
  - both matching cannot occur on a dispute row; if it appears, the row is malformed and not judged.
- **Stand-in test** (pre-F10-shape rows): the rebuild against r1 / r0 at tol; symmetric (caveat).
- **Exclusions, cron artefacts only:**
  - stand-in: r1.price equal to the cent to r0.price;
  - r0 fallback: r0.price equal to the cent to r_-1.price.

**Values:**

| Item | Value | Status |
|---|---|---|
| Data start | `check_date >= '2026-12-28'` | carried |
| Trading-day D; pins; R OPEN only; cron rows; r_-1 rules | as defined | v8; "eligible as R" v10 (wording **CHANGED v11**) |
| Method | exact when R has F10's columns, else stand-in; reported per unit | carried |
| tol | 0.1% (if B is built, its live tolerance becomes an equal constants.py value) | carried |
| Unit | a run of judged-dispute trading sessions, adjacent when `previous_trading_day(D2) = D1`, and a trading session with no `price_xcheck_history` row eligible as R for any ticker is unobserved and does not break a run. Eligible as R: a row with `measured_at` not NULL passes the R pin (phase OPEN, `session == check_date`); a row with `measured_at`, `primary_pc` and `other_pc` all NULL (pre-F10, or stripped by CHANGE 1) follows the pre-F10 trading-day rule (its `check_date` is a trading day); a row with `measured_at` NULL but `primary_pc` or `other_pc` set is not eligible | v10; the all-three-NULL wording **CHANGED v11** (precedence only) |
| Unit verdict | lag unit when MORE than half its judged disputes are Finnhub-lag; a tie is not-lag | carried |
| Floor / cutoffs | N >= 8; k_B(N) = the smallest k with P(Bin(N, 0.5) >= k) <= 9/256; B if lag units >= k_B, A if <= N − k_B, else not enough → C | carried |
| Reads | on or after 2027-02-15, then 2027-03-31, 06-30, 09-30, 12-31; reads continue after a decision; a decision reverses only on the opposite cutoff | carried |
| Hysteresis line | an early call can stand even if later data drifts to about 50/50. Accepted: a standing A delays a real breach by one session on lag days (a move of up to about 0.33% of equity per straddle event at 2.2×, not an expected loss); a standing B keeps its exact per-case live test, whose residual is a chance signature match (rare; worst case a false sale of about 0.40% of equity) | v8 |
| Sunset | still not enough at the 2027-12-31 read → C (KEEP) | carried |
| Reported (context) | coverage; `off_day_rows`; `row_session_mismatch`; the AFTER_CLOSE R split; the V-source split; the method split; the Yahoo-side / history-side counts; the placebo; the straddle share with its writer split; the write-regime split by the N5 buckets | v10 |

**Cutoffs** [carried]:
- N = 8..20 → B ≥ 7, 8, 9, 9, 10, 11, 11, 12, 13, 13, 14, 14, 15 (A ≤ N − that); chance per side 3.52-1.06%.
- N = 21-30 → 16, 16, 17, 17, 18, 19, 19, 20, 20, 21.
- Five reads: a false crossing is about 3.2-7.4% per direction.

**Caveats for the readout header:**
- [v9] the overwrite, before and after Q2a. An early dispute read clean by a later in-session browser session is lost.
- **[v10, N7] partial first read:** "a held name missing from a browser session's first in-session read (a Yahoo bar still stale at the open, or a rate-limited read) has no R row from that session". The once-per-session flag (app.py, set after the first non-empty write) blocks the later full read. Re-arming the flag on a partial read would be a separate reviewed change, not part of this design.
- [v8] before F10, no `measured_at`;
- [v8] the cron price is the engine's last close, not a verified close;
- [carried] a same-dated wrong Yahoo close can't be caught;
- [carried] ex-dividend near misses.

**The readout's adversarial pass** (before the first read) checks the pins and these boundaries:
- D on a holiday or weekend; d1 across a holiday;
- 23:58 stored at 00:01 (now skipped at write; `check_date` as str and as date) [CHANGED v11];
- an EDT double premarket run;
- a missing r1, r0 or r_-1;
- tol exactly 0.1; a tie unit;
- an unobserved session inside a run (AFTER_CLOSE-only, and pre-F10-shape);
- a NULL-stamp row with prices;
- N = 7 vs 8.

## 5. Figures [carried]

- Per event (moves, not expected losses):
  - a delayed real breach: 0.15% of the book, up to 0.33% of equity at 2.2×;
  - a false sale: 0.18% of the book, up to 0.40% of equity.
- Data: 3 usable sessions so far; about 33 / 127 / 255 sessions by 02-15 / 06-30 / 12-31.
  - The floor needs a unit rate of at least 24% / 6.3% / 3.1%.
  - Power is about 44-76% at a true 75/25 split by 12-31.
  - C at the sunset is the likely outcome; likelier without Q2a.

## 6. Doc-integrity fixes [carried]

- bug-register.md:429: "A recorded trigger is Finnhub's prior close lagging a session (2026-08-31, the second of that morning's two faults; how often is unmeasured, see PreOpenStopDispute)".
- The query 1 note and esdp_spec_v3.md:153 as in v7 §2.
- The app.py "lagged two sessions behind" comment → "one session" (rides along with F10).
- The review files are records: quoted forward, not edited.

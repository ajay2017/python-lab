# R7J — OvernightFillSession: date Robinhood fills by their fill time

**Status (2026-12-13, afternoon): DONE.** C1a + C1b `00e9f5ea`, C2 `4f42353d`, C3 `d1be058e` (Opus FIX-FIRST round 1 on wording only: the User Guide pick scope and the banner naming a date that differs from the locked one; then SHIP), C4 docs (bug register: OvernightFillSession fixed, new rows AfterHoursAnchorBeforeCashRead, GtcFillOutsideWindow, BrokerNonSessionWarnLost; F-244d / F-244e; D5 rank line; shipped-log). Live check owed: the broker-sync orders log line and AAPL #523 auto-linking after the next broker run. Earlier: **Status (2026-12-13, midday):** C1a + C1b shipped `00e9f5ea`; owner DDL APPLIED ~09:20 ET; C2 (cron stores fill times + backfill) built and reviewed (Opus SHIP, 0 blocking; the AAPL #523 auto-link on the first post-deploy broker fire whose orders read joins was traced end to end). Next: C3 (app.py), C4 docs. Earlier: **Status (2026-12-13, late morning):** C1a + C1b built and reviewed (Opus FIX-FIRST round 1: SPLIT_FILLED counted a fallback-only mismatch; `_same_fill` twinned known fills on different dates; Account Log could save today's date before C3 — fixed with a fail-closed guard). Next: owner DDL, C2, C3, C4. Earlier: DESIGNED (Opus planner, PROCEED WITH CHANGES, after the owner's read-only orders probe); owner decisions Q1–Q6 taken 2026-12-13 (all recommendations). Build order C1a → C1b → owner DDL → C2 → C3 → C4. Nothing built yet.

Register row: OvernightFillSession (docs/bug-register.md). Parent plan: docs/plans/r7-failed-reads.md (R7J).

## 1. Problem

SnapTrade's activities feed (the only broker feed the app reads) dates a fill by its order **placement** time (`trade_date`). Every reader treats that ET date as the fill day, so an order placed after the close that fills in Robinhood's overnight session is dated a day early, and the matcher / Pending Imports / Log This Trade / the cron Tier-2 auto-link can disagree with a correctly dated journal row.

## 2. Evidence (owner ran `scripts/snaptrade_orders_probe.py`, 2026-12-13; SDK 13.0.2, last 90 days)

- v1 orders endpoint `client.account_information.get_user_account_orders(account_id=, state="all", days=90)`: 145 filled orders on the Robinhood account, `time_executed` present on 144.
- All 145 BUY/SELL activities paired with an order of the same ticker / action / filled quantity whose `time_placed` equals the activity's `trade_date` to the minute (activity date = placement, confirmed).
- After-close placements (golden test rows, ET):
  - SPCX BUY 5, limit Day: placed 2026-10-20 16:08, executed 16:08
  - GOOGL BUY 1: 2026-10-28 16:06 / 16:06
  - OKTA BUY 2: 2026-10-28 16:09 / 16:09
  - DASH BUY 5: 2026-10-29 16:06 / 16:06
  - AAPL SELL 4, limit 345 Day: placed 2026-12-03 22:14, executed 2026-12-04 00:06 (the only later-day fill; activity price 345 = execution price). Journal #523 already sits at 12-04 00:06 ET, 4 @ 345 (12-10 fix, `docs/sql/journal-fix-2026-12-10-aapl-abbv-ter.sql`).
  - ANT BUY (IPO), GTC limit 83: placed 2026-11-18 18:33, v1 status "NONE", filled 1 of 15, no `time_executed` (the experimental v2 endpoint lists it PENDING with no filled quantity).
- v2 (experimental) returns no filled quantities: use v1. `/accounts/{id}/orders/all` is not in SDK 13.0.2; don't bump the SDK for R7J.

## 3. Owner decisions (2026-12-13)

Earlier the same day, on the placement-only design: `AFTER_CLOSE_FILL_EXTRA_SESSIONS = 1`; Log This Trade with two possible dates = required pick, no default; IPO pre-listing orders and fills on non-session days = register rows only. On the revised design:

- **Q1 (date convention):** a fill executed at or after 20:00 ET belongs to the NEXT trading session (new constant `OVERNIGHT_SESSION_START_ET = (20, 0)`): ET date of `executed_at`; if the clock is ≥ 20:00, the next calendar day; then roll to the next session if that day isn't one. 00:00–04:00 fills keep their own day; 16:00–20:00 after-hours fills keep day D. The fallback's "order day" becomes the placement's own session under the same rule. Reason: matches the 16:00 ET broker anchor and `account_snapshot_repair` (`late_trades`: `traded_at <= cash_as_of`), so no wrong daily account row; every journal date stays a session. Assumes Robinhood dates overnight trades to the next day (unconfirmed; no fill so far falls in 20:00–24:00).
- **Q2 (cron Tier-2):** link on the fill date when the fill time is known; on the fallback the key stays the placement date, byte-identical to today. Never key on a secondary or fallback choice.
- **Q3 (Log This Trade):** known fill time → date locked to the fill date; the required pick applies only on the fallback with two or more choices; Log is disabled with a reason when the fill date is after today (ET).
- **Q4 (trust a fill time):** only on an exact one-to-one join: same ticker and action; filled quantity = the activity's units = the order's total (within `BROKER_DRIFT_SHARE_TOL`); `time_placed` within `ORDER_ACTIVITY_PLACED_MATCH_SEC = 60` of the activity `trade_date`; `time_executed` parses, is ≥ `time_placed` − 60 s and is not exactly 00:00:00.000000 UTC; each order used once; ties → no fill time. The v1 status text is never used.
- **Q5 (Home count):** a journal date that differs from a KNOWN fill date counts on Home (new kinds `REDATE_FILLED`, `SPLIT_FILLED`); the fallback keeps today's "dates differ; the journal may be right", uncounted.
- **Q6 (orders read fails):** fall back; one cron log line ("orders unavailable: N fills dated by order time"); no rc=1; the completed-sync stamp is not withheld; not recorded against the main `snaptrade` api_health source.

## 4. Chunks

### C1a — pure rules + constants (decision-bearing; Opus, may share a review with C1b)
Files: `stock_analyzer/constants.py`; new `stock_analyzer/fill_session.py` and `stock_analyzer/broker_orders.py` (both `_GATE_FILES`, one-line reason each in `docs/review-policy.md`; count pin in `tests/test_pillar_ceiling.py`; CLAUDE.md count).
- Constants: `AFTER_CLOSE_FILL_EXTRA_SESSIONS = 1`, `OVERNIGHT_SESSION_START_ET = (20, 0)`, `ORDER_ACTIVITY_PLACED_MATCH_SEC = 60`, `SNAPTRADE_ORDERS_MAX_DAYS = 90` (SnapTrade's cap). Each gets a `docs/architecture.md` constants-table row (or the allowlist for the API cap).
- `fill_session.py` (must not import `trade_entry_checks`, which will import it; calendar from `constants.NYSE_HOLIDAYS` / `NYSE_EARLY_CLOSES` / `NYSE_REGULAR_CLOSE_ET`, America/New_York via pytz `localize`; `trade_time.is_midnight_utc`):
  - `session_on_or_after(d)` (moved from `journal_broker_match`, which re-exports it), `next_session(d)`, `session_close_et(d)`.
  - `fill_session_date(executed_utc) -> date` (Q1).
  - `fill_dates(placed_date, placed_at, executed_at) -> {placed, placed_at, executed_at, primary, choices: tuple, accepted: frozenset, basis: "executed"|"placed"}`. Known: `choices = (primary,)`, `accepted = {primary} ∪ {ET calendar date of executed_at, if a session}`. Fallback: P = the placement's session (Q1 rule on `placed_at`; `session_on_or_after(placed_date)` when `placed_at` is missing, unparseable, bare-midnight UTC or on a different ET date than `placed_date`); if `placed_at` ≥ P's close (regular or early) and placed on P itself, `choices = (P, + AFTER_CLOSE_FILL_EXTRA_SESSIONS more sessions)`, else `(P,)`; `accepted = set(choices) ∪ {calendar placement date, if a session}`.
  - `fill_dates_for_row(row)`: reads `trade_date`, `raw_json["trade_date"]`, `executed_at` (missing key = None).
  - `prefill_date_fields(row, today_et) -> {trade_date: primary or None, date_choices, date_basis, log_block_reason}`.
  - `broker_entry_date(prefill, picked) -> date | None`: an old-shape prefill without `date_choices` is locked to its `trade_date`; with two or more choices it returns None until `picked` is one of them; never falls back to today.
- `broker_orders.py`: `parse_v1_order(o) -> dict | None` (ticker, action, filled / total quantity, `time_placed`, `time_executed` as UTC); `executed_times_by_txn(activities, orders) -> dict[txn_id, executed_utc] | None` (None when `orders` is None; Q4 rules; each order used at most once). Reuse the probe's field logic (`scripts/snaptrade_orders_probe.py`).

### C1b — consumers use `fill_dates` (decision-bearing; Opus)
- `journal_broker_match.py`: `_parse_fills` session = primary, plus `accepted`, `basis`, `executed_at`; `_classify` same-day = journal date in `accepted`, primary matches first, then a second pass for a unique candidate; LINK primary first then `accepted`; LINKED_DIFFERS when the journal date is not in `accepted` (for a known fill time the placement date no longer counts); REDATE / FORWARD / SPLIT / MERGED texts branch on `basis` (known: "Robinhood's fill time is Fri Dec 4, 12:06 AM ET"); new kinds `KIND_REDATE_FILLED`, `KIND_SPLIT_FILLED`; module docstring's "an evening placement is never shifted" rewritten.
- `pending_import_verdict.py`: `_facts` from `fill_dates_for_row`; `_same_fill` = the `accepted` sets intersect; `_headline` adds "filled {date clock} ET" when known.
- `trade_entry_checks.py`: `unlinked_fills` carries primary as `trade_date` plus `accepted` / `basis`; in `pending_fill_findings` only MATCH_SAME_DAY uses `accepted` (PRICE_DIFFERS, SHARES_SHORT, `has_same_day_fill` stay on primary); OTHER_DATE texts branch on `basis`; widen the lower read bound (`fills_read_since` and the app's `fills_since` call) by `AFTER_CLOSE_FILL_EXTRA_SESSIONS` sessions.
- `journal_match_view.py`: `log_prefill` from `prefill_date_fields`; the new kinds in `HOME_COUNTED_KINDS`.
- `broker_sync.py`: `classify_transactions(..., executed_by_txn=None)`; the Tier-2 key uses primary only when the fill time is known; `new_pending` rows carry `executed_at` (UTC ISO or None); docstrings at the ET-date helper and Tier-2 say "order placement" (not "fill").

**Obligations carried from the C1 review (2026-12-13):**
- C2 passes `executed_by_txn={}` on a successful but empty join and None only when the orders read failed (`new_pending` rows carry `executed_at` only when it is not None, so output is byte-identical to pre-R7J when None).
- C3 switches the Trade Journal's broker read (app.py ~35130) from `trade_entry_checks.fills_since` to `fills_read_floor` (one session wider; `fills_since` stays the matching-window edge that nine tests pin).
- C3 removes the C1 fail-closed guard in `journal_match_view.decide_account_view` (a fallback with two or more choices turns Log off until the Trade Journal offers the required pick) and wires `prefill_date_fields` / `broker_entry_date`.
- Until C3, Pending Imports Log (app.py ~46106) passes the raw placement date while 💰 Account passes the primary date: transitional.
- C4: list ranks 81 (`KIND_REDATE_FILLED`) and 91 (`KIND_SPLIT_FILLED`) in the D5 rank line (docs/plans/journal-broker-match-c5.md).

### Owner DDL (before C2 deploys) — APPLIED 2026-12-13 ~09:20 ET (verify row: executed_at, timestamp with time zone, YES)
`docs/sql/snaptrade-pending-imports-executed-at.sql`: `alter table public.snaptrade_pending_imports add column if not exists executed_at timestamptz;` + a comment ("NULL = unknown; trade_date stays the order PLACEMENT ET date").

### C2 — cron + db (DB-write path; Opus)
`snaptrade_client.get_account_orders(account_id, days)` (None on failure, not recorded against the main `snaptrade` source); `db.save_snaptrade_pending_imports` writes `executed_at` with an `_is_missing_column_error` retry without it; the three pending loaders select it with the same retry; `load_pending_imports_missing_executed_or_none(since)`; `set_pending_import_executed_at(txn_id, iso)` (payload exactly `{executed_at}`, filtered on `executed_at is null`, never `status`); `cron_runner._run_broker` fetches orders only when activities and the trades read succeeded, joins, classifies with `executed_by_txn`, backfills rows missing `executed_at`, logs coverage; Q6 on failure.

### C3 — app.py (Opus)
Pending Imports prefill → `prefill_date_fields` (+ `log_block_reason`); the Trade Journal broker date: locked when `trade_date` is set, else a required pick (`index=None`); `traded_at` from `fill_session.broker_entry_date` and Confirm disabled while it is None. **Hazard to remove:** today a broker prefill with no `trade_date` silently falls back to `_today_et()` (app.py ~35634) and the save path skips `traded_at` (~36862), so the DB's now() is used. The banner's "locked from your broker's fill" becomes conditional; User Guide line updated.

### C4 — docs (lead)
architecture constants rows, requirements F-244d / Journal vs Robinhood F-ID, register (close OvernightFillSession; add AfterHoursAnchorBeforeCashRead, GtcFillOutsideWindow), this Status, shipped-log, memory.

## 5. Tests (golden rows from §2)
- The four same-evening fills: fill date = placement date, locked; Tier-2 key unchanged.
- AAPL: fill date 12-04, locked; a 12-04 journal row → LINK, a 12-03 row → FORWARD; Tier-2 links a 12-04 row of 4 @ 345.00, not a 12-03 row; with no fill time, Q1 gives `choices = (12-04,)`.
- ANT: fallback, required pick 11-18 / 11-19, Tier-2 key 11-18; a synthetic ANT with `time_executed` is still rejected (filled ≠ total).
- Join: two orders tied in the same minute → none; one order behind two activities (2 + 3 of 5) → none; executed before placed → rejected; bare midnight → fallback; 59 s joins, 61 s doesn't; orders None → `classify_transactions` output equals today's.
- `fill_session_date` matrix: weekday 10:00, 16:30, 19:59:59 → D; 20:00:00 → D+1; 23:59 → D+1; 00:06, 03:59 → D; Sunday 21:00 → Monday; Friday 20:30 → Monday; 2026-12-24 14:00 → 12-24; 12-24 21:00 and 12-25 21:00 → 12-28 (12-25 holiday; 12-26/27 weekend); 2026-12-31 21:00 → 2027-01-04 (01-01 holiday; 01-02/03 weekend); DST 2027-03-14 20:30 EDT → 03-15; 2026-11-01 20:30 EST → 11-02.
- Fallback close boundary: exactly at the close → after-close; one second before → not; an early-close day read from `NYSE_EARLY_CLOSES`.
- Invariants: the fill date is never before the placement's session; Tier-2 never keys on a fallback or secondary date; `broker_entry_date` never returns today by itself; an old-shape prefill stays locked; `log_block_reason` set when the fill date is after today.
- Late-logged both ways, BUY and SELL: one session after a known fill date → `REDATE_FILLED` (Home-counted); before → FORWARD.
- LINKED_DIFFERS: a linked row on the placement date with a known later fill date → differs; a row on the calendar date of a 21:00 fill → no difference.
- `_same_fill`: fallback fills with intersecting choices are twins; known fills on different dates are not.

## 6. Out of scope (future "orders at Robinhood" feature)
Must not treat ANT's v1 record (status NONE, 1 of 15, no `time_executed`; v2 PENDING) or any unrecognised status as a live open order; must not soften a sell card, held stop or stop-breach surface because an order exists; never place, cancel or replace; never read v2 for quantities; cross-check open-ness against `/orders/all` (SDK 13.4.x) first.

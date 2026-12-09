# Protective email reaches the owner — Batch 1 spec (decision-leak sweep 2026-11-28)

**Status (2026-12-09 tidy):** SHIPPED 2026-11-29 (`fa437527`); docs/shipped-log.md 2026-11-29 ("Protective email reaches the owner").

**Status:** SPEC 2026-11-28 (lead). Build = implementer, review = Opus reviewer (gate files `cron_runner.py`, `headless_alert_engine.py` + a new gate module). One commit. Source: `docs/reviews/2026-11-28-decision-leak-sweep.md` Batch 1; owner ruling 1 (2026-11-28): re-send an open protective call every trading day until it clears and on worsening, subject "still open, day N"; EmailStopNoRecheck decided with it (lead recommendation taken: keep Home's live re-check, make the email say it).

Rows closed: ProtectiveEmailOncePerSet, BuyEmailExitBoxBlind, EmailSendFailGreen, IntradayNoUnpricedLine, EmailStopNoRecheck, HeldStopFooterNoAlert.

No new constant, no DDL. Every decision lives in `stock_analyzer/`; `cron_runner.py` wires.

## 1. Daily re-send of open protective calls (ProtectiveEmailOncePerSet)

New pure module **`stock_analyzer/protective_resend.py`** (add to `_GATE_FILES` + its reason in `docs/review-policy.md`).

- `alert_key(a) -> str` = `f"{kind}:{TICKER}"` (same key `_fingerprint` uses).
- `alert_shares(a) -> float | None`: the shares the alert tells the owner to sell. Add an additive numeric `"shares"` field to each alert dict in `headless_alert_engine.compute_protective_alerts` (stop breach: the `shares` already computed ~419; deterioration EXIT and risk-off: the share count their directive prints; `None` when unsized). No wording change from this field.
- `encode_open(open_map) -> str` / `decode_open(text) -> dict | None`: JSON `{"v": 1, "open": {key: {"since": "YYYY-MM-DD", "shares": float|null}}}`. A malformed or legacy value decodes to `None` (= unknown), never `{}`.
- `decide(alerts, *, today, last_emailed_date, last_fp, fp, prior_open, sessions_between) -> dict` returning `{"send": bool, "reason": str, "open": {...}, "day_n": {key: int|None}}`:
  - `reason` ∈ `"new_set"` (fp ≠ last_fp; today's behaviour), `"still_open"` (fp == last_fp, `last_emailed_date` ≠ today, hard alerts non-empty), `"worse"` (fp == last_fp, same day, some key's shares larger than its stored shares), `"unchanged_today"` (send False).
  - Daily re-send applies only when `alerts` (hard alerts) is non-empty. A run whose only items are velocity / split-withheld / coverage-gap / footer keys keeps today's once-per-set rule.
  - `open`: a key present today keeps its stored `since` (else `since = today`) and takes today's shares; a key absent today is dropped (re-appearing later = day 1).
  - `day_n[key]` = trading sessions from `since` to `today` inclusive via `sessions_between` (inject `stock_analyzer.data.trading_sessions_between`; check its inclusive/exclusive contract and adjust so the first day is 1). `prior_open is None` (unreadable) → `day_n` None for carried keys (no day number printed; still sends).
  - Never raises; on an internal error return `send=True, reason="new_set"` (the safe direction is a duplicate, never a missing email).
- State: row 1 keeps `(last_emailed_date, last_fingerprint)` exactly as today. New lane **`_PROTECTIVE_OPEN_ROW = 10`** in `cron_runner.py` stores `encode_open(...)` in `last_fingerprint` (self-creates on upsert; same table, no DDL). Saved under the same condition as row 1 (a real send, or a legitimately empty run, which saves an empty map). Not saved on a price outage, a failed send or `unchanged_today`.
- Premarket wiring (`cron_runner.py` ~980-1013): replace `elif fp == state.get("last_fingerprint") and not force:` with the decision; `force` still sends. Log `protective resend: reason=… day_n=…`.
- Email (`notify.render_alert_email`, new optional kwarg `day_n: dict | None`): each carried card gets a line "Still open: day N (first emailed {Mon Nov 23})"; when every hard alert is carried over (`reason == "still_open"`) the subject is `DRISHTA · still open, day N — {tickers}` with N = the largest day number (fall back to today's subject when no day number is known); `reason == "worse"` subject `DRISHTA · protective action larger today — {tickers}`. Omitted kwarg → byte-identical output (existing tests).

## 2. The stop-breach email states the live re-check (EmailStopNoRecheck)

In `compute_protective_alerts` stop-breach directive (~422): "Sell all N shares at the open only if {T} is still at or below ${Y} (the stop ${S} + {STOP_RECOVERY_MARGIN_PCT}%). Above that, 🏠 Home treats the breach as resolved — check it first." Y = S × (1 + `STOP_RECOVERY_MARGIN_PCT`/100), the same margin `util.stop_recovery_state` uses; put the threshold math in a small pure helper (e.g. in `protective_resend.py` or `stop_breach_text`), not inline. Unsized or unknown stop → keep today's text. Update the golden / text tests that pin the old directive (grep `mechanical stop rule` under `tests/`).

## 3. The 09:45 email's exit box reads today's protective set (BuyEmailExitBoxBlind)

- Add an optional `ctx: dict | None = None` to `compute_protective_alerts` (mirror `compute_morning_picks`); with ctx it skips `_build_context`. Confirm it has no side effects (it must not write).
- In `_run_scan`, when there is a top pick, call it with `_scan_ctx`. The box = (a) its hard alerts at the 09:45 prices, keeping a stop breach only while `util.stop_recovery_state(gap, STOP_RECOVERY_MARGIN_PCT) == "active"` (same rule as Home), plus (b) today's `exit_signals` TRIM rows for tickers not already in (a). Either read failing → `exit_check_unavailable=True` (today's disclosure). Put the merge in a pure function (new module or `protective_resend.exit_box_items`), unit-tested.
- `render_daily_action_email` and `_daily_action_fingerprint` accept the merged items (a `kind` or `signal_type` field each; label stop breach "STOP BREACHED", deterioration EXIT "EXIT", risk-off "RISK-OFF TRIM", TRIM "TRIM"). The footer line that says the exit signals come from the 8am run (`notify.py` ~566) must say they were re-checked at this run's prices.

## 4. An undelivered email turns the lane red (EmailSendFailGreen)

A lane that decided to send and `_send_email` returned False (Resend error, or a missing key / to / from address) appends a failure (`"{lane}_email_not_delivered"`) so the lane exits 1, the heartbeat goes red and `_notify_lane_failure` runs. Sites: premarket ~1013, pullback ~1649, morning action ~2815, watchlist entries ~2894, intraday ~3083. Dedup state stays unsaved exactly as today (the later DST slot still retries). A lane that legitimately sent nothing (empty set, dedup skip, pre-open gate) is unaffected. Check every lane's return path actually returns non-zero once the failure is appended.

## 5. Small folds

- **IntradayNoUnpricedLine:** `notify.render_intraday_entry_email` gets an optional `book_unpriced_line` (same rendering as the 09:45 emails); `_run_intraday` passes `sector_unpriced.email_line(<intraday fit_state>)` only when non-empty. If the intraday payload has no `fit_state`, take it from where the intraday compute builds its fit frame; don't recompute pricing.
- **HeldStopFooterNoAlert:** footer lines (`_footer_lines`) with no hard alert: add `{"kind": "footer", "ticker": <key>}` items to `_fp_input` and treat a footer-only run like split-withheld (send once per changed set, subject `DRISHTA · stop notes — {tickers}`). Never daily.

## 6. Tests (boundaries)

`tests/test_protective_resend.py`: same day + same fp → skip; next trading day + same fp → send "still_open", day 2; Friday → Monday = day 2 (weekend); across a holiday (use a real NYSE holiday, e.g. Thu 2026-11-26) the count skips it; shares larger same day → "worse"; smaller → skip; a key that clears then returns → day 1; `prior_open` None → sends with no day number; malformed JSON → None; velocity-only same fp next day → skip (once per set); internal error → send. Wiring tests for: premarket uses the decision (AST/regex the call, as the existing cron tests do), the exit box merge (stop breach active / recovered / TRIM union / read failure), each lane's undelivered → failure, intraday unpriced line present only when non-empty, footer-only fingerprint. Run the touched tests plus `tests/test_cron*`, `tests/test_notify*`, `tests/test_headless_alert_engine*`.

## 7. Docs (same commit)

`docs/architecture.md`: `alert_state` row 10 + the row-1 rule change (§6 ~1320 block and the protective-email row ~4375 / ~4394); `docs/requirements.md`: the protective email F-row (re-send rule, the conditional stop line, the 09:45 box source, undelivered = red); User Guide email paragraph (`app.py`, `elif page == "📖 User Guide":`); `docs/review-policy.md` reason for `protective_resend.py`; bug-register rows → FIXED with the hash; `docs/shipped-log.md` entry.

## 8. Reviewer checklist

Fail-direction (duplicate allowed, missing never); the DST second slot can't double-send the same day; no state saved on outage / failed send; day counting on weekend / holiday; the 09:45 box never shows a recovered breach and never drops a TRIM; byte-identical renders when the new kwargs are omitted; no new comparison against a constant in `cron_runner.py` (POLICY_DECISION_IN_RENDER).

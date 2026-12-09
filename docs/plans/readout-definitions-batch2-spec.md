# Readout definitions — Batch 2 spec (decision-leak sweep 2026-11-28)

**Status (2026-12-09 tidy):** SHIPPED 2026-11-29 (`baf067ad`); docs/shipped-log.md 2026-11-29 ("Readout definitions before the December reads").

**Status:** SPEC 2026-11-28 (lead). Build = implementer, review = Opus reviewer (gate / readout modules: `gate_ledger.py`, `gate_ledger_readout.py`, `entry_call_action.py`, `enter_now_readout.py`, `recommendations_history.py`). One commit, must land by ~12-04 (Sun 12-06 monthly email, ~12-10 ledger look, ~12-15 go-live read). Source: `docs/reviews/2026-11-28-decision-leak-sweep.md` Batch 2; owner rulings 2–6 (2026-11-28).

Rows closed: AlphaAnchorMismatch, G06LaneMerged, LedgerMeanFirstEpisode, WatchlistPreOpenFirstWriter, SameDayWithdrawnCall, TrendVsLeadingWriterShift, G32ShadowNoBonus (+ the ruling-6 held-excluded split). No new decision threshold; no DDL.

## 1. Alpha anchored at the rec-date close (AlphaAnchorMismatch, ruling 2)

- `predictive_analytics.forward_alpha_at_horizon` gains `anchor: str = "surface"`. `"surface"` = today's behaviour (the 📊 Predictive Analytics page and every caller not listed below stay byte-identical). `"close"` = the stock leg starts from the ticker's rec-date close, fetched with the same `historical_close_fn(ticker, rec_date, rec_date + 7d)`, so both legs run close → close. A missing rec-date close → None (unpriceable), never a fallback to the surface price.
- Switch to `"close"`: `scripts/enter_now_regime_readout.py` (go-live headline + GO-LIVE CHECK), `gate_ledger_readout` (ledger mean), `scripts/leading_bonus_readout.py`. The go-live readout prints the old (surface-anchored) definition ONCE beside the headline as "Pre-amendment definition (call-time price), for reference", never feeding the GO-LIVE CHECK.
- Siblings left on `"surface"` (name them in the commit body): `judgment_grading.py` ~141 (The Judge; gates nothing), `rec_events_readout.py` ~324, `scripts/offense_attribution.py` ~352, `scripts/predictive_analytics_audit.py` ~424.
- Tests: close vs surface on a synthetic call where the call-day afternoon moves; missing rec-date close → None; default unchanged.

## 2. Grow Today beta holds get their own gate id (G06LaneMerged, ruling 3)

- New gate id **`G-06g`** ("portfolio beta: Grow Today new pick / add") in `gate_registry.GATE_IDS`; `gate_ledger.py`'s `beta_blocked_picks` / `beta_blocked_adds` (~83-84) write `G-06g`. Watchlist downgrades keep `G-06`. Check `tests/test_gate_registry.py`'s literal scan and any test pinning the bucket map.
- The readout re-labels existing rows `gate_id == "G-06"` with `lane in ("new_pick", "add_winner")` as `G-06g` before grouping (one pure function, tested), and prints a footnote "G-06g rows before {ship date} were written as G-06; a same-day cron Watchlist G-06 row may be missing for those days (upsert collision)".

## 3. Ledger mean per episode (LedgerMeanFirstEpisode, ruling 4)

- `_collapse_evaluable_by_ticker` becomes per (ticker, episode): consecutive evaluable rows of one gate and ticker at most `enter_now_readout.EPISODE_GAP_SESSIONS` (3) NYSE sessions apart are one episode (reuse `enter_now_readout.group_episodes`' rule or factor a shared helper; don't duplicate the constant); one representative per episode = its earliest row.
- The readout prints both: new (per episode, close-anchored) as the headline and the old (first-ever row per ticker, surface-anchored) once as "pre-2026-11-28 definition", so the ~12-10 look can compare G-06's −10.09%.
- Tests: one ticker with two episodes 10 sessions apart → two reps; a 3-session streak → one; the gap boundary (3 vs 4 sessions).

## 4. No app Enter Now row before the open (WatchlistPreOpenFirstWriter)

- `recommendations_history.build_enter_now_rows` gains `now_et: datetime | None = None`; on an NYSE trading day with `now_et` before 09:30 ET it returns `[]` (the 09:45 cron owns the day's row). Reuse an existing open-time source if one exists (`scan_freshness` / `data`); don't add a constant. `None` keeps today's behaviour (other callers).
- app.py Watchlist capture (~31479) passes `_now_et()` (or `market_time.now_et()`); render-only, no comparison in app.py.
- Tests: 09:29 → [], 09:30 → rows, weekend / holiday (existing DB drop unchanged), `None` → rows.
- Population footnote in `docs/plans/entry-regime-check.md` (lead).

## 5. A call withdrawn the same day grades "withdrawn" (SameDayWithdrawnCall, ruling 5)

- `entry_call_action`: a call whose (ticker, rec_date) also has a `gate_suppressions` row that day for a hold or downgrade of that ticker (lanes `entry_held` / `downgrade`, any source) written after the call, or with no time, on the same ET day, is classified `"withdrawn"` (not acted, not skipped), excluded from the skipped count and its alpha from the skipped average. A BUY inside the window still reads "acted" (the owner bought anyway).
- Inputs: callers pass an optional `suppressions` frame / list (`None` = unknown → today's behaviour, with no "withdrawn" claimed). Callers: `debrief_entry_calls.py` (~337, ~343, ~378, ~525), `monthly_entry_calls.py` (~278, ~291), and the cron debrief / monthly lanes that build them; read with the existing `db` loader (`load_gate_suppressions` or equivalent; check names; a failed read = None).
- Report text: "withdrawn the same day (the app held it later): N" wherever the skipped count is printed (weekly debrief list, monthly report). Check the LLM prompt input (`debrief_advisor`) and the golden test if the prompt text changes (`LLM_GOLDEN_REGEN=1`).
- Tests: held later same day → withdrawn; held next day → not; bought anyway → acted; suppressions None → unchanged.

## 6. Held-excluded split on the go-live readout (ruling 6)

`scripts/enter_now_regime_readout.py` prints, after the GO-LIVE CHECK, the same cells with `already_held` calls excluded, headed "Post-hoc, not pre-registered: held names excluded". It never feeds the verdict.

## 7. Footnotes (lead, same commit)

- `docs/plans/entry-regime-check.md` §4: dated amendment (close-anchored alpha, ruling 2) + population lines for G-06g and the pre-open guard.
- `docs/plans/gate-suppression-ledger.md`: per-episode mean + close anchor + G-06g.
- `docs/plans/market-sector-trend.md` / TrendVsLeading row: after beta C3 the cron (no bonus) usually first-writes `new_pick`; the bonus cell is app-only marginal picks.
- `docs/plans/grow-today-rr-gate.md` ~68: `g32_shadow` is cron-only, never sees the leading-sector bonus.
- requirements G-06 row (G-06g), architecture readout notes, bug-register rows → FIXED, shipped-log.

## 8. Reviewer checklist

Default `anchor` leaves the Predictive page byte-identical; the GO-LIVE CHECK reads only the amended definition; no change to which rows are written except G-06g and the pre-open guard; `withdrawn` never claimed when suppressions are unreadable; episode helper not duplicated; the readout scripts stay read-only.

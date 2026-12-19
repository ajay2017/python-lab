# SectorSetInApp: set a sector in the app for a name not on the curated map

**Status:** 2026-12-19: BUILT and SHIPPED (C0–C6, F-349; Opus reviewer claude-opus-5-5: SHIP, 0 blocking; Design = planner (claude-opus-5-5) PROCEED; Build = implementer (claude-sonnet-5-5), C0 lead). Review follow-ups logged in docs/bug-register.md as SectorPreviewRounding (M, buy) and SectorSetInAppTidy (L). Live legs (1)–(6) in docs/live-checks.md. Earlier 2026-12-19: build spec written (planner claude-opus-5-5, verdict PROCEED); owner approved mockup screens 1–4, the suggestion rule, **U1–U5 as recommended** (U4 weight preview added to the mockup scope) and the C0 table (**drop** Advertising Agencies, Electrical Equipment & Parts, Gambling, Auto Parts, Uranium; **keep** Lodging → 58 suggestions). Owner RAN `docs/sql/owner-sectors.sql` (verified 2026-12-19, owner screenshot: rls_on true, 1 policy, service_role can insert, 0 rows). C0 BUILT (`stock_analyzer/industry_suggest.py` + `tests/test_industry_suggest.py`).

Register row: `docs/bug-register.md` SectorSetInApp (design + owner Q1–Q12, 2026-12-18). Mockup: `docs/mockups/2026-12-19-owner-sectors-mockup.html`. DDL: `docs/sql/owner-sectors.sql`.

## Owner decisions still open (planner's recommended default first)
- **U1** Last-good copy lives in the app PROCESS (module-level snapshot), not per browser session: ~20 pure call sites can't read `st.session_state`. Effect: the mockup 4a "no earlier copy" form appears only after a restart + failed first read. Wording unchanged.
- **U2** Add the failed-read line to the intraday entry email too (three emails, not two): `_run_intraday` → `notify.render_intraday_entry_email` (notify.py:1370) makes buy calls through `sector_gate_context` (headless_alert_engine.py:1871).
- **U3** An owner-set sector applies by ticker everywhere, including a sold name that returns as a scanner / mover / watchlist candidate ("no pre-setting" limits the setter, not readers; one resolver).
- **U4** (mockup change) A one-line weight preview under the dropdown, e.g. "Semiconductors would go from 30.1% to 38.4% of the book, above the 35% sector cap", from `port_df` vs `SECTOR_CEILING` / `MACRO_BROAD_EXPOSURE_PCT`. A Set can trip tripwire (iii). If declined, the lead checks tripwire (iii) after every set.
- **U5** A held fund no longer turns ⑦ amber (listed as info, 4c). Today `data_maintenance.check_unmapped_sectors` (~514) counts it missing. Small loosening of a chore flag; reviewer must see it named.
- **C0** Suggestion table from the 2026-12-19 probe (230 mapped names, 69 Yahoo industries, 63 single-sector, 6 split). Lead proposes dropping 5 single-name owner-exception industries (Advertising Agencies/APP, Electrical Equipment & Parts/BE, Gambling/DKNG, Auto Parts/ORLY, Uranium/CCJ) → 58 suggestions; Lodging/MAR kept. Owner to sign off.

## 1. Reader inventory (HEAD 2026-12-19)
**A. Routed through the resolver** (most follow automatically once `resolve_sector` has the owner step):
- `portfolio.py:307-331` `resolve_sector`: EDIT, owner step after `TICKER_SECTORS.get` (324), before the translated label.
- Follow automatically: `portfolio.py:725` `build_portfolio_df` "Sector" (callers app.py:3629, 7504, 33777; headless_alert_engine.py:447) and every `port_df["Sector"]` consumer (sector exposure, macro exposure daily_briefing ~4888, risk.py:432, rebalancer, stress_test, macro, concentration / trim); `sector_fit.py:46` `gate_sector` → daily_briefing.py:1778; `sector_gate_context` callers app.py:11824, 30064, 31757, 33979, comparison.py:467, redeploy_buy_check.py:413/477, headless_alert_engine.py:1871; `buy_check_state.py:360`; `enter_now_readout.py:739`; `cron_runner.py:2679` (needs the cron install); app.py:36244.
- `sector_fit.py:91` label_source: EDIT, add `"owner"`; only branching consumer watchlist_advisor.py:403-420 (`==` tests).
- `sector_labels.py:60-64` `canonical_sector`: EDIT to curated → owner → alias → placeholder → raw (read-time callers predictive_analytics.py:144, recommendations_history.py:347).
- `investigator.py:267-269` `_adapt_ticker_sectors`: EDIT, owner map merged under curated + `owner_set`, `owner_sectors_read`.
- `app.py:49393` `_cw_secmap.setdefault(...)`: EDIT to `owner_sectors.mapped_sector(_t, TICKER_SECTORS) or ""`.
- `data_maintenance.py:495-532` ⑦: REWRITE (section 4).

**B. Stays curated-only:** `portfolio.py:2250` diversification candidate filter; `reference_data.py:300-341` roster validation; `app.py:22782` (candidates from the 2250 filter); `sector_vocab.CURATED_SECTORS`.

**C. Unaffected:** personalized_discovery.py:190; scanner.py:225 (bucket label is `gate_sector`'s fallback); portfolio.py:1290-1445 real-GICS taxonomy (awareness only); bundle_loader.py:458; scripts/predictive_analytics_audit.py:368-386 (offline, curated chain). Comment/text only: app.py:12695, 21938, 27543, 33976, 42888 (L wording residual), 44308; risk.py:438; watchlist_advisor.py:211, 399; headless_alert_engine.py:1864; scanner.py:172; macro_calendar.py:298-299 (update the STANDING RULE comment to mention the ⑦ setter).

Verified by the planner: no `@st.cache_data` function in app.py calls `resolve_sector` / `gate_sector` / `sector_gate_context` / `build_portfolio_df` / `canonical_sector` (pinned by T-A3).

## 2. Resolver design
NEW `stock_analyzer/owner_sectors.py` (imports only `sector_vocab`, `constants`):
- `SET_VIA = frozenset({"system_trust", "log_trade"})`; `CURRENT` sentinel.
- frozen `Snapshot(owner_map: Mapping|None, rows: Mapping|None, last_read_ok: bool|None, good_read_at, attempted_at)` (aware ET).
- `next_snapshot(prev, read_result, now_et)` pure: `None` → keep previous map/rows, `last_read_ok=False`; `{}` → empty map (an emptied table clears the copy); populated → replace.
- `apply_write(prev, op, ticker, row, now_et)` pure delta after a confirmed write.
- `install(snap)`, `snapshot()`, `pin_for_run(snap)` (ContextVar), `current_map()` (pin, else process snapshot, else `None`).
- `lookup(ticker, owner_map)`: `str(t).strip().upper()`; value only if in `CURATED_SECTORS` (stale label ignored, flagged by ⑦); `None` map → `None`.
- `mapped_sector(ticker, curated, owner_map=CURRENT)`: curated → owner → None.
- `status(snap)` → ok / stale_copy / no_copy / not_loaded. `fingerprint(snap)` → "offline" or sha1 of sorted items.
- `validate_set(ticker, sector, *, curated, is_fund, held_or_buying, set_via)` → (bool, reason): blank / curated / not a curated label ("Other", provider labels) / fund / not held or being bought / bad set_via.
- `is_fund(holding_asset_type, bundle_asset_type)`: fund if either is `asset_type.ASSET_TYPE_ETF` (holdings "Asset Type" db.py:1338/1380; bundle `asset_type.from_quote_type`, bundle_loader.py:575). Known gap: fail-safe default "stock" (low risk; ⑦ lists it).

`portfolio.resolve_sector(ticker, fallback="", *, owner_map=owner_sectors.CURRENT)`: `TICKER_SECTORS.get(tk) or owner_sectors.lookup(...) or <existing chain>`. Production callers unchanged.

Not a `st.session_state` cache (reference data, pure + cron readers) → nothing in coord_freshness; derived-cache freshness via the epoch bump.

**App load:** `_owner_sectors_sync()` defined above its call, called right after the initial db-load block (app.py:4067), before any `page ==`. Pure `owner_sectors.should_read(view, page, refresh_pressed)`: first run of the session; 🏠 Home / 🩺 System Trust runs while this session's last attempt failed; "🔄 Refresh checks"; never otherwise (no timer, no constant). Read → `next_snapshot` → `install` → `pin_for_run`. If `_owner_sectors_seen_fp` present and differs → `_bump_coord_epoch()` (app.py:2827; Home `_synth_sig` includes `_coord_epoch()`); first run never bumps.

**Cron load:** `cron_runner.main()` (5573), after `counts_as_run`, before the thesis branch and `_job_fn(...)`: `_install_owner_sectors(now_et)`; never raises; logs `owner_sectors: N row(s)` or `owner_sectors: READ FAILED — provider labels used`; not a lane failure.

**db.py:** `load_owner_sectors_or_none()` (full select; skips bad rows; None on no DB / exception / missing table); `insert_owner_sector(...)` (readonly check first, `validate_set` again, `.insert()` never upsert, duplicate → "exists"; readonly / invalid / failed; `_record_db_error`, no `st.error`); `delete_owner_sector(ticker, expected_sector)` compare-and-delete, empty data → "changed". No update function (Remove then Set).

## 3. App wiring (render-only; decisions in NEW `stock_analyzer/sector_coverage.py`)
- **⑦ block** after the ⑦ `_sysh_section` + caption (app.py:44061-~44090), separate (the section collapses to one green row). Rows from `sector_coverage.classify_held(...)` (holdings_df Ticker + Asset Type; provider sector/industry from `_last_held_data[t]`, else `load_all(t)` for uncurated held only, else `db.load_sector_cache(t)`; `owner_sectors.snapshot()`), not the 5-min health cache. Order: failed-read notice; setters (`st.selectbox(options=sorted(CURATED_SECTORS), index=<suggestion or None>, placeholder="— choose a sector —")` + Set, disabled until chosen); owner-set table incl. not-held rows with Remove…; disagreement (4b) and fund (4c) rows. Setters/Remove hidden when `no_copy` or `db.is_readonly()`. Remove two-step via `_os_remove_pending` + `sector_coverage.remove_confirm_text(...)`.
- **Log Trade prompt** between the Behavioral Fingerprint block and `st.form("log_trade_form")` (app.py:37098), on `_live_action` / `_live_ticker`; `sector_coverage.log_trade_prompt(...)` → None for SELL / curated / owner-set / fund; no usable bundle → "set it later on ⑦" line, no setter. `set_via="log_trade"`.
- **After a write** `_owner_sector_after_write(op, ticker, row)`: install(apply_write) + pin; set `_owner_sectors_seen_fp`; `_refresh_portfolio_cache_after_trade(holdings_df)` (app.py:3593) else `_bump_coord_epoch()`; pop `_system_health_cache`; `st.rerun()`. Failure → `st.error(sector_coverage.write_error_text(result))`.
- **Notices:** `sector_coverage.failed_read_notice(snap, in_scope, fallback_by_ticker, now_et)` at the head of `_render_grow_today` (app.py:12918) and the 📋 Watchlist branch (app.py:33604); None when ok or nothing uncurated in scope.

## 4. ⑦ check rewrite
`data_maintenance.check_unmapped_sectors(held_tickers, *, asset_types, provider_labels, owner_snap)` wraps `sector_coverage.classify_held` / `check_row`; `run_all_checks` gains the same keyword-only args with NO defaults. Callers: `system_health.check_data_quality` (system_health.py:1041) and cron maintenance (cron_runner.py:4958, `db.load_sector_cache` per uncurated held ticker). Categories: curated; curated+owner agree → ok "now on the app's map"; curated+owner disagree → warn (4b); owner; translated → warn (DAL); raw → warn (LCID/WDC); other → warn; fund → info, not counted (U5); owner row with a non-curated label → warn "ignored". Severity: held None → unknown; status not ok → unknown (never ok, 4a text); else warn if any warn, else ok. "35%" / "60%" formatted from `SECTOR_CEILING` / `MACRO_BROAD_EXPOSURE_PCT`. Saturday email follows (sends on warn/unknown, cron_runner.py:4960-4966). ② Data stores: `_Store("owner_sectors", "Your sector settings", "interactive", "daily", False)` in `system_health._INVENTORY` (existence-only).

## 5. Scenario matrix
1. Set → sell → re-buy: row stays; ⑦ shows "not held" + Remove; re-buy applies at once; prompt hidden. C1/C5, T-R1, T-P2.
2. Sold name back as a candidate: owner sector applies (U3). C1, T-D2.
3. Fund/ETF: can't be set; ⑦ info. T-V1, T-C6.
4–5. Case/whitespace; share-class / foreign suffix (BRK-B, 000660.KS): strip/upper only. T-R3.
6. Failed read in app: copy → used + 4a first form; no copy → today's chain + second form (Grow Today, Watchlist, ⑦ unknown). T-S1..S3, T-N1..N4, T-C2.
7. Failed read in cron: today's chain, email line (premarket, scan, intraday if U2), log line, ⑦ unknown Saturday. C4, T-E1, T-E2, T-A2.
8. Table missing: = failed read + ② red. T-DB3.
9. Code curates later, same / different: curated wins; ⑦ ok / warn + Remove; nothing auto-deleted. T-R2, T-C4, T-C5.
10. Remove during a macro window: fallback next render; confirm names the loosening; DAL-style "nothing else changes today". T-X1..X5.
11. Set pushes a bucket ≥ `SECTOR_CEILING`: next render Grow Today picks/adds in that sector → `sector_blocked`, Watchlist ENTER_NOW → NEAR_ENTRY, 📡 Signals over the cap (F-169b); cron next lane run; tripwire (iii) can fire (U4). T-I1.
12. Exposure crosses `MACRO_BROAD_EXPOSURE_PCT`: sized trim → WATCH (disclosed). T-I1 + existing tests.
13. Held unpriced: own sector only; map None → `UNPRICED_ALL`. T-U1, T-U2.
14. Two sessions: shared process copy; insert-only + compare-and-delete; fingerprint bump heals. T-DB1, T-DB2, T-S4.
15. Cron mid-write: each lane reads once at start; applies from the next run (accepted).
16. History tables (`recommendations.sector` cron_runner.py:255, `gate_suppressions`, `rec_events` db.py:3720/7027) store the sector used; `canonical_sector` relabels at read time as code curation already does. DoD #8: no version column (same class as CSGP/CPA/SNDK curations).
17. Weekend / after hours: only display timestamps vary. T-T1 (Fri 15:58 copy viewed Saturday), T-T2 (UTC created_at 2026-12-19T03:30Z → Fri Dec 18 ET).
18. Curated label renamed: old rows ignored + ⑦ warn; DDL pin test forces the SQL edit; owner re-applies the CHECK. T-R4, T-C7.
19. Typo set from Log Trade, trade abandoned: needs a loaded bundle with a price; stray row shows "not held" + Remove. T-P3.

## 6. Chunks (one feature commit, one Opus review at the end; ≤2 implementers in parallel)
- **C0 (lead)** `stock_analyzer/industry_suggest.py`: `INDUSTRY_TO_SECTOR` (lower-cased keys), `_EVIDENCE`, `suggest(industry)`; owner sign-off.
- **C1** NEW `owner_sectors.py`; `portfolio.py`; `sector_fit.py`; `sector_labels.py`; `investigator.py`; `tests/conftest.py` autouse fixture (reset holder + ContextVar; stub `db.load_owner_sectors_or_none` → `{}`, `raising=False`). Tests first: T-R1..R4, T-S1..S4, T-V1, T-U1/U2, T-I1, T-D2, T-L1.
- **C2** `db.py` only (parallel with C3, after C1). T-DB1..DB3; T-SQL (parse `docs/sql/owner-sectors.sql` lists == `CURATED_SECTORS` / `SET_VIA`).
- **C3** NEW `sector_coverage.py`; `data_maintenance.py`; `system_health.py`; `industry_suggest` tests. T-C1..C7, T-N1..N4, T-X1..X5, T-P1..P3, T-T1/T2, T-G1 (suggestions ⊆ CURATED_SECTORS; evidence tickers still curated to that value), store row; update tests/test_data_maintenance.py:670.
  - **U4 (owner 2026-12-19):** `sector_coverage.weight_preview(ticker, chosen_sector, port_df) -> str | None` (pure): the chosen sector's % of the book before → after adding this name's current weight (from the name's current bucket), worded "<Sector> would go from a% to b% of the book", plus ", above the 35% sector cap" when b ≥ `SECTOR_CEILING` (and a second clause when the move takes a macro-affected exposure past `MACRO_BROAD_EXPOSURE_PCT`, if computable from `port_df` alone; else omit it, never guess). None when `port_df` is None/empty or the name has no weight (not held yet: Log Trade prompt). Values formatted from the constants. Tests: before/after sums, at-cap boundary (b == SECTOR_CEILING), not-held → None, unpriced → None. C5 renders it as a caption under each dropdown for the currently selected value.
- **C4** `cron_runner.py` (main install; maintenance args; email line: premarket via `footer_lines`, scan via new `owner_sectors_line` kwarg, intraday if U2) + `notify.py` (kwarg `owner_sectors_line: str | None = None`, `safe_html`). T-E1 (None → byte-identical), T-E2, T-A2.
- **C5** `app.py` only. T-A1 (sync after db-load, before first `page ==`), T-A3, T-A4 (prompt Set outside `log_trade_form`), T-A5 (TICKER_SECTORS reader allowlist). Live legs → docs/live-checks.md.
- **C6** docs: F-349 in docs/requirements.md; docs/architecture.md (module, schema, resolver order); docs/review-policy.md (`_GATE_FILES` reasons); User Guide line under 🩺 System Trust; register row, CLAUDE.md queue, shipped-log, macro_calendar comment; commit the SQL file + mockup.

`_GATE_FILES` additions: `owner_sectors.py` (owner-set map `resolve_sector` reads: a sector-cap / macro gate input); `sector_coverage.py` (⑦ severity, failed-read notices, Remove wording for a gate input); `industry_suggest.py` (pre-fills the sector a gate will use; owner-signed table). No constants added or changed.

## 7. Risks / residuals
- Process-global last-good (U1) forced by pure callers; ContextVar pin keeps one render consistent; fingerprint bump heals other tabs.
- Residual (L): 📈 Analysis, Compare, Research a Stock and the position builder fall back with no notice on a failed read (pre-feature behaviour; existing "provider label" soft text). app.py:42888 wording.
- provider_sector / provider_industry columns are audit-only: no gate may read them.

## Appendix: Yahoo industry probe, 2026-12-19 (read-only, yfinance 1.3.0, all 230 TICKER_SECTORS names)
Columns: Yahoo industry, single-sector verdict, mapped names by curated sector.

```
Advertising Agencies	AI & Data	AI & Data: APP
Aerospace & Defense	NONE (split)	Communications: SPCX; Defense: BA, GD, LMT, NOC, RTX; Industrials: GE
Airlines	Industrials	Industrials: CPA
Apparel Retail	Consumer Staples & Retail	Consumer Staples & Retail: LULU, ROST, TJX
Asset Management	Financials	Financials: APO, BLK, BX, KKR
Auto Manufacturers	EV & Auto	EV & Auto: F, GM, RACE, RIVN, TM, TSLA
Auto Parts	Consumer Staples & Retail	Consumer Staples & Retail: ORLY
Banks - Diversified	Financials	Financials: BAC, C, JPM, WFC
Banks - Regional	Financials	Financials: PNC, USB, WAL
Biotechnology	Healthcare	Healthcare: MRNA, REGN, VRTX
Capital Markets	Financials	Financials: GS, HOOD, MS, SCHW
Chemicals	Materials	Materials: DOW
Communication Equipment	Enterprise Tech	Enterprise Tech: CSCO, HPE
Computer Hardware	NONE (split)	AI & Data: IONQ; Enterprise Tech: DELL; Semiconductors: SMCI, SNDK
Conglomerates	Industrials	Industrials: HON, MMM
Consumer Electronics	Consumer Tech	Consumer Tech: AAPL
Copper	Materials	Materials: FCX
Credit Services	Financials	Financials: AXP, COF, ENVA, MA, PYPL, V
Diagnostics & Research	Healthcare	Healthcare: DHR, TMO
Discount Stores	Consumer Staples & Retail	Consumer Staples & Retail: COST, DG, DLTR, TGT, WMT
Drug Manufacturers - General	Healthcare	Healthcare: ABBV, AMGN, BIIB, BMY, GILD, JNJ, LLY, MRK, NVO, PFE
Drug Manufacturers - Specialty & Generic	Healthcare	Healthcare: HIMS
Electrical Equipment & Parts	Clean Energy	Clean Energy: BE
Electronic Gaming & Multimedia	Consumer Tech	Consumer Tech: RBLX
Engineering & Construction	Industrials	Industrials: PWR
Entertainment	Consumer Tech	Consumer Tech: DIS, NFLX, ROKU, WBD
Farm & Heavy Construction Machinery	Industrials	Industrials: CAT, DE
Financial Data & Stock Exchanges	Financials	Financials: CME, COIN, ICE, SPGI
Footwear & Accessories	Consumer Staples & Retail	Consumer Staples & Retail: DECK, NKE, ONON
Gambling	Consumer Tech	Consumer Tech: DKNG
Gold	Materials	Materials: NEM
Grocery Stores	Consumer Staples & Retail	Consumer Staples & Retail: KR
Healthcare Plans	Healthcare	Healthcare: CVS, UNH
Home Improvement Retail	Consumer Staples & Retail	Consumer Staples & Retail: HD, LOW
Information Technology Services	Enterprise Tech	Enterprise Tech: ACN, IBM
Integrated Freight & Logistics	Industrials	Industrials: FDX, UPS
Internet Content & Information	NONE (split)	AI & Cloud: GOOG, GOOGL, META; Consumer Tech: PINS, SNAP, SPOT
Internet Retail	Consumer Tech	Consumer Tech: AMZN, BABA, DASH, EBAY, JD, MELI, PDD, SE
Lodging	Consumer Tech	Consumer Tech: MAR
Medical Care Facilities	Healthcare	Healthcare: HCA
Medical Devices	Healthcare	Healthcare: ABT, BSX, MDT, SYK
Medical Instruments & Supplies	Healthcare	Healthcare: ISRG
Oil & Gas E&P	Energy	Energy: COP, EOG, OXY
Oil & Gas Equipment & Services	Energy	Energy: SLB
Oil & Gas Integrated	Energy	Energy: CVX, XOM
Oil & Gas Midstream	Energy	Energy: KMI, WMB
Oil & Gas Refining & Marketing	Energy	Energy: MPC, PSX, VLO
REIT - Industrial	Real Estate	Real Estate: PLD
REIT - Retail	Real Estate	Real Estate: O, SPG
REIT - Specialty	Real Estate	Real Estate: AMT, EQIX
Railroads	Industrials	Industrials: UNP
Real Estate Services	Real Estate	Real Estate: CSGP
Restaurants	Consumer Staples & Retail	Consumer Staples & Retail: CMG, MCD, SBUX
Semiconductor Equipment & Materials	Semiconductors	Semiconductors: AMAT, ASML, KLAC, LRCX, TER
Semiconductors	Semiconductors	Semiconductors: 000660.KS, ADI, AMD, ARM, AVGO, INTC, MCHP, MPWR, MRVL, MU, NVDA, NXPI, ON, QCOM, SWKS, TXN, WOLF
Software - Application	NONE (split)	AI & Cloud: ADBE, CRM, DDOG, HUBS, NOW, TEAM; AI & Data: ANT, ESTC, SNOW, U; Consumer Tech: SHOP, UBER; Enterprise Tech: BILL, DOCU, INTU, SAP, WDAY, ZM
Software - Infrastructure	NONE (split)	AI & Cloud: MSFT, TWLO; AI & Data: AI, GTLB, MDB, PATH, PLTR; Cybersecurity: CRWD, FTNT, NET, OKTA, PANW, S, ZS; Enterprise Tech: DBX, FIVN, NTCT, ORCL; Financials: PAY, XYZ
Solar	Clean Energy	Clean Energy: ENPH, FSLR
Specialty Chemicals	Materials	Materials: ALB, APD, LIN
Specialty Industrial Machinery	Industrials	Industrials: EMR, ETN, GEV, ITW, PH
Specialty Retail	Consumer Staples & Retail	Consumer Staples & Retail: ULTA
Steel	Materials	Materials: NUE
Telecom Services	Communications	Communications: CMCSA, T, TMUS, VZ
Tobacco	Consumer Staples & Retail	Consumer Staples & Retail: PM
Travel Services	Consumer Tech	Consumer Tech: ABNB, BKNG
Uranium	Materials	Materials: CCJ
Utilities - Independent Power Producers	Utilities	Utilities: CEG, VST
Utilities - Regulated Electric	NONE (split)	Clean Energy: NEE; Utilities: AEP, D, DUK, EXC, SO
Utilities - Renewable	Clean Energy	Clean Energy: BEP

NO INDUSTRY (0): 
```

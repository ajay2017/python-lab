"""The decision-surface registry: every place the app states a buy / sell / size / hold, and who owns it.

Decision-consistency Phase 1 (docs/plans/decision-consistency.md; spec c:/tmp/lane_c/dc_phase1/spec_v2.md with its
v2.1 / v2.2 folds; owner Q1-Q9 2026-12-30). The owner's rule: the app decides, it does not inform, and each decision
has ONE owning surface (🏠 Grow Today for buys and sizes, 🔴 Act Today for sells, stops and "no sale today"). Every
other place that states one of those must relay the owner, or be listed here with the register row that explains it.

This module is the CLASSIFICATION half (gated, Opus review): kinds, producer roles, surface statuses, page classes and
the L2 scan scope. Where each surface lives (its AST anchor paths and the per-call-site ownership map) is the ungated
`decision_surface_anchors.py`, so a pure refactor needs no review unless it changes a baselined key (spec F9).
`tests/test_decision_surfaces.py` enforces both against the tree; `scripts/decision_surface_baseline.tsv` holds the
known second voices, shrink-only.

Pure data plus three tiny helpers. Stdlib only, no streamlit, no I/O, never imports app.py.

    python -m stock_analyzer.decision_surfaces --kind TRIM
"""
from __future__ import annotations

import sys
from dataclasses import dataclass

# ── Kinds (the side is derived) ──────────────────────────────────────────────────────────────────
BUY, ADD, SIZE, NOSIZE, EHOLD, DAY_BUY = "BUY", "ADD", "SIZE", "NOSIZE", "EHOLD", "DAY_BUY"
SELL, TRIM, EXIT, STOP, HOLDPOS, DAY_RISK = "SELL", "TRIM", "EXIT", "STOP", "HOLDPOS", "DAY_RISK"
BUY_KINDS = frozenset({BUY, ADD, SIZE, NOSIZE, EHOLD, DAY_BUY})
SELL_KINDS = frozenset({SELL, TRIM, EXIT, STOP, HOLDPOS, DAY_RISK})
KINDS = BUY_KINDS | SELL_KINDS

# ── Producer roles (a callable that returns decision text or a decision value) ───────────────────
OWNER, RELAY, VOICE, NO_CALL, INPUT, DEAD, COMPANION = (
    "OWNER", "RELAY", "VOICE", "NO_CALL", "INPUT", "DEAD", "COMPANION")
PRODUCER_ROLES = frozenset({OWNER, RELAY, VOICE, NO_CALL, INPUT, DEAD, COMPANION})
# Module-only roles (MODULE_ROLES): no decision text at all, this registry, an LLM relay prompt.
PLUMBING, REGISTRY, RELAY_PROMPT = "PLUMBING", "REGISTRY", "RELAY_PROMPT"
MODULE_ROLE_VALUES = PRODUCER_ROLES | {PLUMBING, REGISTRY}
LLM_ROLE_VALUES = frozenset({RELAY_PROMPT, NO_CALL, INPUT, VOICE})

# ── Surface statuses ─────────────────────────────────────────────────────────────────────────────
OWNER_S, OWNER_SPLIT, COMPLIES, LEAK, RE_DECIDES, NO_CALL_S, DEAD_S = (
    "OWNER", "OWNER-SPLIT", "COMPLIES", "LEAK", "RE-DECIDES", "NO-CALL", "DEAD")
STATUSES = frozenset({OWNER_S, OWNER_SPLIT, COMPLIES, LEAK, RE_DECIDES, NO_CALL_S, DEAD_S})
# A status that must name at least one register row (spec §5.1 (e)).
STATUSES_NEEDING_ROWS = frozenset({LEAK, OWNER_SPLIT, RE_DECIDES})

# ── Page classes (owner Q5 scope; spec F2) ───────────────────────────────────────────────────────
PAGE_D, PAGE_F, PAGE_H, PAGE_E = "D", "F", "H", "E"
PAGE_CLASSES = frozenset({PAGE_D, PAGE_F, PAGE_H, PAGE_E})


@dataclass(frozen=True)
class Producer:
    qualname: str          # "stock_analyzer.macro_playbook.build_event_playbooks" | "app._relay_buy_view"
    role: str
    kinds: frozenset[str]


@dataclass(frozen=True)
class Surface:
    id: str                # "ec.pre"
    file: str              # "app.py" | "stock_analyzer/notify.py" | "cron_runner.py"
    kinds: frozenset[str]
    sources: frozenset[str]
    status: str
    priority: str          # "P1" | "P2" | "P3" (the 2026-12-29 surface rule)
    page_class: str
    rows: tuple[str, ...] = ()
    guard: str | None = None


# ── Pages ────────────────────────────────────────────────────────────────────────────────────────
# Page label -> code. A superset of `stale_withhold.DECISION_SURFACES | _FIGURE_SURFACES` (S5) plus "home" and codes
# for the pages that have none; `stale_withhold` is not edited. "rp" (the 📄 Full report on 🏠 Research a Stock) is a
# stale-banner code with no page of its own: NON_PAGE_CODES.
PAGE_CODES: dict[str, str] = {
    "⚖️ Compare": "cp",
    "⚙️ App Settings": "set",
    "🌐 Macro": "macro",
    "🎖️ Recommendation Outcomes": "ro",
    "🎯 My Edge": "me",
    "🏆 Health": "ph",
    "🏠 Home": "home",
    "💰 Account": "acct",
    "📄 Reports": "rpt",
    "📅 Economic Calendar": "ec",
    "📈 Analysis": "an",
    "📊 Predictive Analytics": "pra",
    "📋 Watchlist": "wl",
    "📒 Trade Journal": "tj",
    "📖 User Guide": "ug",
    "📜 Recommendations History": "rh",
    "📡 Signals & Advice": "aa",
    "🔍 Market Scanner": "sc",
    "🔔 Catalyst Watch": "cw",
    "🔗 Risk Analysis": "ra",
    "🔬 Model Lab": "ml",
    "🛑 The Road Not Taken": "rnt",
    "🧑‍⚖️ The Judge": "judge",
    "🧠 AI Insights": "ai",
    "🧩 Intelligence": "pi",
    "🧵 Thesis": "th",
    "🧾 Summary": "sm",
    "🥧 Portfolio Overview": "pa",
    "🩺 System Trust": "st",
    "🪞 Trade Review": "tr",
}
NON_PAGE_CODES: dict[str, str] = {"rp": "📄 Full report on 🏠 Research a Stock"}

# Mirrors of `stale_withhold.DECISION_SURFACES` / `_FIGURE_SURFACES` (stale_withhold.py:2002-2003); a test pins them
# equal, so the class of a page follows that file and can't drift from it.
DECISION_PAGE_CODES = frozenset({"judge", "sm", "aa", "ra", "pa", "an", "wl", "tj", "me", "cw", "ph", "sc", "rp"})
FIGURE_PAGE_CODES = frozenset({"pi", "macro", "tr", "acct", "ec"})


def _page_class_of(code: str) -> str:
    if code == "home" or code in DECISION_PAGE_CODES:
        return PAGE_D
    if code in FIGURE_PAGE_CODES:
        return PAGE_F
    return PAGE_H


PAGE_CLASS: dict[str, str] = {label: _page_class_of(code) for label, code in PAGE_CODES.items()}

# History / what-if tabs on D pages: lowered to H (spec F2.4; anchors at 4f4733e6). 🎯 `_me_tab_e` (Investor Mirror,
# ME.mirror) is NOT here. Any addition is a gated edit.
H_SUBANCHORS: frozenset[str] = frozenset({
    "page:🎯 My Edge/with:_me_tab_a",
    "page:🎯 My Edge/with:_me_tab_b",
    "page:🎯 My Edge/with:_me_tab_c",
    "page:🎯 My Edge/with:_me_tab_d",
    "page:🎯 My Edge/with:_me_tab_f",
    "page:🔗 Risk Analysis/with:_ra_tab_mc",
    "page:🔗 Risk Analysis/with:_ra_tab_rules",
    "page:🔗 Risk Analysis/with:_ra_tab_stress",
})

# Published decision values counted as a source read wherever loaded (spec §5.1 rule 3 (v), B4).
DECISION_CACHES: frozenset[str] = frozenset({
    "_alert_list_cache",
    "_home_synth_cache",
    "_n_danger_cache",
    "_n_warning_cache",
    "_new_position_budget_cache",
    "_reduce_calls",
})

# Every `_GATE_FILES` stock_analyzer module, explicit (spec §6, F8). A suite test fails a gated module missing here.
# Two ungated modules are listed too (lead, D2 baseline reconciliation): `grow_dropoff` and `hold_reasons` build
# 🏠 Grow Today's own lines, so their L2 hits may be filed `relay` (tests/_decision_surface_ast.check_relay_lines).
MODULE_ROLES: dict[str, str] = {
    "stock_analyzer.account": INPUT,
    "stock_analyzer.account_leverage": OWNER,
    "stock_analyzer.account_row_trust": PLUMBING,
    "stock_analyzer.account_snapshot_autorepair": PLUMBING,
    "stock_analyzer.account_snapshot_repair": PLUMBING,
    "stock_analyzer.act_name_collapse": OWNER,
    "stock_analyzer.act_sell_cover": OWNER,
    "stock_analyzer.act_sell_mention": RELAY,
    "stock_analyzer.act_today_view": OWNER,
    "stock_analyzer.act_trim_fold": OWNER,
    "stock_analyzer.ai_models_settings": PLUMBING,
    "stock_analyzer.ai_models_view": NO_CALL,
    "stock_analyzer.analysis_fit_hold": OWNER,
    "stock_analyzer.analysis_verdict_line": RELAY,
    "stock_analyzer.app_value_readout": NO_CALL,
    "stock_analyzer.ask_room_links": INPUT,
    "stock_analyzer.behind_close_guard": OWNER,
    "stock_analyzer.behind_stop_line": OWNER,
    "stock_analyzer.benchmark_age": INPUT,
    "stock_analyzer.beta_fit_gate": OWNER,
    "stock_analyzer.beta_repair": INPUT,
    "stock_analyzer.beta_trim_size": OWNER,
    "stock_analyzer.breach_recovery": OWNER,
    "stock_analyzer.breach_retime": OWNER,
    "stock_analyzer.brief_trim_merge": OWNER,
    "stock_analyzer.broker_connection": PLUMBING,
    "stock_analyzer.broker_frame": INPUT,
    # WatchlistHeldSetIgnoresBroker (b09b86d5): the held-for-buys rule and its "No new buy or add
    # today" holds (Grow Today, through daily_briefing); the email engine reads its held set.
    "stock_analyzer.broker_held": OWNER,
    "stock_analyzer.broker_import": PLUMBING,
    "stock_analyzer.broker_orders": PLUMBING,
    "stock_analyzer.broker_qty_check": OWNER,
    "stock_analyzer.broker_sync": PLUMBING,
    "stock_analyzer.budget_room": INPUT,
    "stock_analyzer.budget_view": OWNER,
    "stock_analyzer.bundle_loader": INPUT,
    "stock_analyzer.buy_call_relay": RELAY,
    "stock_analyzer.buy_check_state": INPUT,
    "stock_analyzer.buy_decision": OWNER,
    "stock_analyzer.buy_size": OWNER,
    "stock_analyzer.cap_room": INPUT,
    "stock_analyzer.capital_vs_margin": NO_CALL,
    "stock_analyzer.cash_as_of": INPUT,
    "stock_analyzer.cluster_add_gate": OWNER,
    "stock_analyzer.cluster_watch": RELAY,
    "stock_analyzer.concentration_band": INPUT,
    "stock_analyzer.concentration_recs": OWNER,
    "stock_analyzer.concentration_trim": OWNER,
    "stock_analyzer.conditional_exit": OWNER,
    "stock_analyzer.constants": INPUT,
    "stock_analyzer.corr_add_unread": OWNER,
    "stock_analyzer.corr_window": INPUT,
    "stock_analyzer.cron_fire_day": PLUMBING,
    "stock_analyzer.cron_reach_lines": RELAY,
    "stock_analyzer.cross_asset_view": INPUT,
    "stock_analyzer.daily_briefing": OWNER,
    "stock_analyzer.daily_budget": OWNER,
    "stock_analyzer.daily_pnl": INPUT,
    "stock_analyzer.db": PLUMBING,
    "stock_analyzer.debrief_advisor": NO_CALL,
    "stock_analyzer.debrief_entry_calls": NO_CALL,
    "stock_analyzer.debrief_standing": RELAY,
    "stock_analyzer.debrief_unprompted": NO_CALL,
    "stock_analyzer.decision_bucket": OWNER,
    "stock_analyzer.decision_surfaces": REGISTRY,
    "stock_analyzer.earnings_advisor": VOICE,
    "stock_analyzer.earnings_date": INPUT,
    "stock_analyzer.earnings_stop_cover": OWNER,
    "stock_analyzer.earnings_xcheck": INPUT,
    "stock_analyzer.effective_capital": INPUT,
    "stock_analyzer.email_day_call": RELAY,
    "stock_analyzer.email_held_list": RELAY,
    "stock_analyzer.enter_now_readout": NO_CALL,
    "stock_analyzer.entry_call_action": NO_CALL,
    "stock_analyzer.entry_day_view": OWNER,
    "stock_analyzer.entry_eligibility": OWNER,
    "stock_analyzer.entry_posture": OWNER,
    "stock_analyzer.entry_regime": OWNER,
    "stock_analyzer.entry_rr": INPUT,
    "stock_analyzer.entry_rr_hold": OWNER,
    "stock_analyzer.entry_stretch": OWNER,
    "stock_analyzer.eod_session_closes": PLUMBING,
    "stock_analyzer.equity_drawdown": INPUT,
    "stock_analyzer.etf_candidates": OWNER,
    "stock_analyzer.etf_scoring": INPUT,
    "stock_analyzer.exit_advisor": OWNER,
    "stock_analyzer.exit_flicker_readout": NO_CALL,
    "stock_analyzer.exit_signal_capture": PLUMBING,
    "stock_analyzer.explained_gap_repair": PLUMBING,
    "stock_analyzer.factor_tilt_view": INPUT,
    "stock_analyzer.fill_session": PLUMBING,
    "stock_analyzer.fixed_trim_pace": OWNER,
    "stock_analyzer.fixed_trim_session": OWNER,
    "stock_analyzer.followed_signal": PLUMBING,
    "stock_analyzer.fred_periods": PLUMBING,
    "stock_analyzer.fund_buy_bar": OWNER,
    "stock_analyzer.fundamentals": INPUT,
    "stock_analyzer.gate_ledger": PLUMBING,
    "stock_analyzer.gate_ledger_readout": NO_CALL,
    "stock_analyzer.group_cap": OWNER,
    "stock_analyzer.group_cap_surfaces": RELAY,
    "stock_analyzer.group_restamp": OWNER,
    "stock_analyzer.grow_dropoff": OWNER,
    "stock_analyzer.grow_page_hold": RELAY,
    "stock_analyzer.grow_pick_card": OWNER,
    "stock_analyzer.grow_price_held_view": OWNER,
    "stock_analyzer.grow_rr_note": OWNER,
    "stock_analyzer.grow_veto_kind": OWNER,
    "stock_analyzer.headless_alert_engine": VOICE,
    "stock_analyzer.health_decisions": RELAY,
    "stock_analyzer.held_news_check": INPUT,
    "stock_analyzer.held_sell_relay": RELAY,
    "stock_analyzer.held_stop": OWNER,
    "stock_analyzer.held_stop_carry": OWNER,
    "stock_analyzer.held_stop_floor": OWNER,
    "stock_analyzer.held_stop_wiring": OWNER,
    "stock_analyzer.held_trim_owner": RELAY,
    "stock_analyzer.history_holes": INPUT,
    "stock_analyzer.hold_reasons": OWNER,
    "stock_analyzer.home_currency": PLUMBING,
    "stock_analyzer.home_dock_digest": RELAY,
    "stock_analyzer.home_risk_synthesis": INPUT,
    "stock_analyzer.index_move": INPUT,
    "stock_analyzer.industry_suggest": PLUMBING,
    "stock_analyzer.intraday_entry": OWNER,
    "stock_analyzer.journal_broker_match": PLUMBING,
    "stock_analyzer.journal_match_view": NO_CALL,
    "stock_analyzer.journal_read": OWNER,
    "stock_analyzer.journal_rebuild": PLUMBING,
    "stock_analyzer.lane_room_links": INPUT,
    "stock_analyzer.leading_sectors": INPUT,
    "stock_analyzer.leverage_decision_text": OWNER,
    "stock_analyzer.leverage_limits": OWNER,
    "stock_analyzer.listing_age": INPUT,
    "stock_analyzer.llm": PLUMBING,
    "stock_analyzer.llm_decision_settings": PLUMBING,
    "stock_analyzer.llm_eval_monitor": PLUMBING,
    "stock_analyzer.llm_role_eval": PLUMBING,
    "stock_analyzer.llm_settings": PLUMBING,
    "stock_analyzer.login_throttle": PLUMBING,
    "stock_analyzer.macro_affected": RELAY,
    "stock_analyzer.macro_calendar": INPUT,
    "stock_analyzer.macro_playbook": VOICE,
    "stock_analyzer.macro_protect_relay": RELAY,
    "stock_analyzer.macro_read": OWNER,
    "stock_analyzer.macro_regime_inputs": INPUT,
    "stock_analyzer.macro_release": INPUT,
    "stock_analyzer.macro_sector_gate": OWNER,
    "stock_analyzer.macro_trim_pace": OWNER,
    "stock_analyzer.macro_trim_target": OWNER,
    "stock_analyzer.manual_stop_split": OWNER,
    "stock_analyzer.market_trend": INPUT,
    "stock_analyzer.monthly_entry_calls": NO_CALL,
    "stock_analyzer.morning_email": RELAY,
    "stock_analyzer.news_card_text": OWNER,
    "stock_analyzer.news_intelligence": VOICE,
    "stock_analyzer.news_relevance": INPUT,
    "stock_analyzer.own_chart_hold": OWNER,
    "stock_analyzer.owner_sectors": INPUT,
    "stock_analyzer.page_sizing": OWNER,
    "stock_analyzer.pair_add_gate": OWNER,
    "stock_analyzer.pending_import_verdict": PLUMBING,
    "stock_analyzer.perf_advisor": VOICE,
    "stock_analyzer.period_inputs": PLUMBING,
    "stock_analyzer.pick_order": OWNER,
    "stock_analyzer.pillar_availability": INPUT,
    "stock_analyzer.pillar_ceiling": NO_CALL,
    "stock_analyzer.portfolio": VOICE,
    "stock_analyzer.portfolio_thesis": VOICE,
    "stock_analyzer.post_event_verdict": VOICE,
    "stock_analyzer.premortem_monitor": NO_CALL,
    "stock_analyzer.price_check_run": INPUT,
    "stock_analyzer.price_dispute_hold": OWNER,
    "stock_analyzer.protective_coverage": INPUT,
    "stock_analyzer.protective_resend": PLUMBING,
    "stock_analyzer.pullback_book": INPUT,
    "stock_analyzer.ranking": INPUT,
    "stock_analyzer.realloc_targets": OWNER,
    "stock_analyzer.rebalancer": RELAY,
    "stock_analyzer.rebuy_after_loss_readout": NO_CALL,
    "stock_analyzer.rec_events_capture": PLUMBING,
    "stock_analyzer.rec_events_readout": NO_CALL,
    "stock_analyzer.redeploy_buy_check": RELAY,
    "stock_analyzer.reference_data": PLUMBING,
    "stock_analyzer.regime_read": INPUT,
    "stock_analyzer.report_chart": NO_CALL,
    "stock_analyzer.report_day": RELAY,
    "stock_analyzer.report_window": OWNER,
    "stock_analyzer.research_report": RELAY,
    "stock_analyzer.research_report_html": RELAY,
    "stock_analyzer.revision_flag": INPUT,
    "stock_analyzer.risk": INPUT,
    "stock_analyzer.risk_advisor": VOICE,
    "stock_analyzer.risk_banner": RELAY,
    "stock_analyzer.risk_card_decision": OWNER,
    "stock_analyzer.risk_metric_history": NO_CALL,
    "stock_analyzer.risk_off_check": OWNER,
    "stock_analyzer.risk_off_pace": OWNER,
    "stock_analyzer.risk_off_pool": OWNER,
    "stock_analyzer.risk_off_session": OWNER,
    "stock_analyzer.risk_window": INPUT,
    "stock_analyzer.rr_pullback": INPUT,
    "stock_analyzer.rr_readout": INPUT,
    "stock_analyzer.scan_coverage": INPUT,
    "stock_analyzer.scan_freshness": OWNER,
    "stock_analyzer.scorecard": NO_CALL,
    "stock_analyzer.scorecard_inputs": PLUMBING,
    "stock_analyzer.scoring": INPUT,
    "stock_analyzer.sector_cap_cover": OWNER,
    "stock_analyzer.sector_coverage": NO_CALL,
    "stock_analyzer.sector_fit": INPUT,
    "stock_analyzer.sector_no_trim": OWNER,
    "stock_analyzer.sector_trigger_text": OWNER,
    "stock_analyzer.sector_trim_size": OWNER,
    "stock_analyzer.sector_unpriced": OWNER,
    "stock_analyzer.sector_vocab": INPUT,
    "stock_analyzer.sell_card_owner": OWNER,
    "stock_analyzer.sell_check_notice": OWNER,
    "stock_analyzer.sell_signal_trim": OWNER,
    "stock_analyzer.sell_trigger_prefill": RELAY,
    "stock_analyzer.sentiment_cache": PLUMBING,
    "stock_analyzer.session_phase": INPUT,
    "stock_analyzer.signal_reconciliation": OWNER,  # reconcile_signals feeds daily_briefing (Grow Today's build)
    "stock_analyzer.signals_card_decision": RELAY,
    "stock_analyzer.signals_headline": RELAY,
    "stock_analyzer.single_name_decision": OWNER,
    "stock_analyzer.sizing_path": OWNER,
    "stock_analyzer.snapshot_context": RELAY,
    "stock_analyzer.snapshot_row_repair": PLUMBING,
    "stock_analyzer.sold_today": OWNER,
    "stock_analyzer.split_basis": INPUT,
    "stock_analyzer.split_detector": INPUT,
    "stock_analyzer.split_pre_start": INPUT,
    "stock_analyzer.split_row_notice": PLUMBING,
    "stock_analyzer.stale_history_refetch": PLUMBING,
    "stock_analyzer.stale_withhold": RELAY,
    "stock_analyzer.standing_trim_settle": OWNER,
    "stock_analyzer.stop_basis_notice": RELAY,
    "stock_analyzer.stop_breach_timing": OWNER,
    "stock_analyzer.stop_dispute_repeat": OWNER,   # DisputeGraceRepeats: decides the second disputed close (Act Today stop card)
    "stock_analyzer.stop_price_dispute": OWNER,
    "stock_analyzer.stop_proximity": OWNER,
    "stock_analyzer.structural_scanner": NO_CALL,
    "stock_analyzer.sync_timing": INPUT,
    "stock_analyzer.system_health": NO_CALL,
    "stock_analyzer.targets": INPUT,
    "stock_analyzer.technicals": INPUT,
    "stock_analyzer.thesis_episode": INPUT,
    "stock_analyzer.thesis_review_status": INPUT,
    "stock_analyzer.tone_freshness": INPUT,
    "stock_analyzer.track_record_edge": NO_CALL,
    "stock_analyzer.trade_confirm": PLUMBING,
    "stock_analyzer.trade_entry_checks": PLUMBING,
    "stock_analyzer.trend_hold": OWNER,
    "stock_analyzer.trigger_price_check": INPUT,
    "stock_analyzer.trim_sizing": OWNER,
    "stock_analyzer.tuneup_cover": OWNER,
    "stock_analyzer.tuneup_decision": OWNER,
    "stock_analyzer.unpriced_share": INPUT,
    "stock_analyzer.unverified_read": RELAY,
    "stock_analyzer.valuation": INPUT,
    "stock_analyzer.valuation_target": INPUT,
    "stock_analyzer.verdict_distance": INPUT,
    "stock_analyzer.wash_sale_note": COMPANION,
    "stock_analyzer.watchlist_advisor": INPUT,
    "stock_analyzer.watchlist_card": RELAY,
    "stock_analyzer.watchlist_card_call": RELAY,
    "stock_analyzer.watchlist_fit_source": INPUT,
    "stock_analyzer.watchlist_lane": OWNER,
    "stock_analyzer.watchlist_lane_call": OWNER,
    "stock_analyzer.watchlist_lane_view": RELAY,
    "stock_analyzer.watchlist_mirror": RELAY,
    "stock_analyzer.watchlist_offline": RELAY,
    "stock_analyzer.withheld_sell_check": OWNER,
    "stock_analyzer.write_guards": PLUMBING,
    "stock_analyzer.xcheck_history_write": PLUMBING,
    "stock_analyzer.xcheck_read": INPUT,
    "stock_analyzer.yf_watch": PLUMBING,
    "stock_analyzer.young_coverage": OWNER,
    "stock_analyzer.young_holding_stop": OWNER,
    "stock_analyzer.young_listing": OWNER,
}


# ── Producers (spec §4.1): one per line, sorted by qualname ─────────────────────────────────────────────────────
# 🤖 AI Snapshot's relay sentence (S10): HM.snapshot is COMPLIES only because its prompt carries it.
SNAPSHOT_GUARD = "The TODAY'S BRIEF block is the app's decision for today. Never propose a trade,"

PRODUCERS: tuple[Producer, ...] = (
    Producer('app._redeploy_buy_check', RELAY, frozenset({BUY, EHOLD})),
    Producer('app._relay_buy_view', RELAY, frozenset({ADD, BUY, EHOLD, SIZE})),
    Producer('app._relay_buy_views', RELAY, frozenset({ADD, BUY, EHOLD, SIZE})),
    Producer('stock_analyzer.account_leverage.read', OWNER, frozenset({DAY_BUY, DAY_RISK})),
    Producer('stock_analyzer.act_sell_cover.view_sell_cover', RELAY, frozenset({EXIT, HOLDPOS, SELL, STOP, TRIM})),
    Producer('stock_analyzer.act_sell_mention.analysis_plan_note', RELAY, frozenset({HOLDPOS, SELL, TRIM})),
    Producer('stock_analyzer.act_sell_mention.card_tag', RELAY, frozenset({HOLDPOS, SELL, TRIM})),
    Producer('stock_analyzer.act_sell_mention.catalyst_header_label', RELAY, frozenset({HOLDPOS, SELL, TRIM})),
    Producer('stock_analyzer.act_sell_mention.catalyst_line', RELAY, frozenset({HOLDPOS, SELL, TRIM})),
    Producer('stock_analyzer.act_sell_mention.signals_headline', RELAY, frozenset({HOLDPOS, SELL, TRIM})),
    Producer('stock_analyzer.act_sell_mention.signals_no_alerts_note', RELAY, frozenset({HOLDPOS, SELL, TRIM})),
    Producer('stock_analyzer.act_sell_mention.verified_view', RELAY, frozenset({EXIT, HOLDPOS, SELL, STOP, TRIM})),
    Producer('stock_analyzer.act_today_view.act_today_view', OWNER, frozenset({EXIT, HOLDPOS, SELL, STOP, TRIM})),
    Producer('stock_analyzer.analysis_verdict_line.add_button', RELAY, frozenset({ADD, HOLDPOS, SELL, STOP})),
    Producer('stock_analyzer.analysis_verdict_line.budgeted_add_button', RELAY, frozenset({ADD, HOLDPOS, SELL, STOP})),
    Producer('stock_analyzer.analysis_verdict_line.decision_line', RELAY, frozenset({ADD, BUY, EHOLD, SELL, SIZE})),
    Producer('stock_analyzer.analysis_verdict_line.held_hold_box', RELAY, frozenset({ADD, HOLDPOS, SELL, STOP})),
    Producer('stock_analyzer.analysis_verdict_line.sell_button', RELAY, frozenset({ADD, HOLDPOS, SELL, STOP})),
    Producer('stock_analyzer.analysis_verdict_line.stop_tile', RELAY, frozenset({ADD, HOLDPOS, SELL, STOP})),
    Producer('stock_analyzer.budget_view.buy_preview', RELAY, frozenset({EHOLD, SIZE})),
    Producer('stock_analyzer.budget_view.postpass', OWNER, frozenset({NOSIZE, SIZE})),
    Producer('stock_analyzer.buy_call_relay.calendar_row', RELAY, frozenset({ADD, BUY, EHOLD, SIZE})),
    Producer('stock_analyzer.buy_call_relay.call_decided', RELAY, frozenset({ADD, BUY, EHOLD, SIZE})),
    Producer('stock_analyzer.buy_call_relay.compose', RELAY, frozenset({ADD, BUY, EHOLD, SIZE})),
    Producer('stock_analyzer.buy_call_relay.earnings_line', RELAY, frozenset({ADD, BUY, EHOLD, SIZE})),
    Producer('stock_analyzer.buy_call_relay.row_call', RELAY, frozenset({ADD, BUY, EHOLD, SIZE})),
    Producer('stock_analyzer.buy_decision.decide', OWNER, frozenset({ADD, BUY, EHOLD, SIZE})),
    Producer('stock_analyzer.buy_decision.held_sell_line', RELAY, frozenset({SELL, STOP})),
    Producer('stock_analyzer.buy_decision.research_view', RELAY, frozenset({ADD, BUY, EHOLD, SELL, SIZE})),
    Producer('stock_analyzer.cluster_watch.add_blocks_from_cache', RELAY, frozenset({ADD})),
    Producer('stock_analyzer.cluster_watch.group_line', RELAY, frozenset({ADD})),
    Producer('stock_analyzer.cluster_watch.pair_line', RELAY, frozenset({ADD})),
    Producer('stock_analyzer.comparison.build_comparison', NO_CALL, frozenset({BUY})),
    Producer('stock_analyzer.daily_briefing.build_daily_briefing', OWNER, frozenset({ADD, BUY, DAY_BUY, EHOLD, EXIT, NOSIZE, SELL, SIZE, STOP, TRIM})),
    Producer('stock_analyzer.debate_agent.run_debate', VOICE, frozenset({BUY, EXIT, HOLDPOS})),
    Producer('stock_analyzer.decision_bucket.split_defensive', OWNER, frozenset({EXIT, HOLDPOS, SELL, STOP, TRIM})),
    Producer('stock_analyzer.earnings_advisor.build_earnings_playbook', VOICE, frozenset({ADD, HOLDPOS, TRIM})),
    Producer('stock_analyzer.email_day_call.day_call', RELAY, frozenset({BUY, DAY_BUY, EXIT, NOSIZE, SIZE})),
    Producer('stock_analyzer.entry_day_view.day_state', OWNER, frozenset({DAY_BUY, EHOLD, NOSIZE})),
    Producer('stock_analyzer.entry_day_view.held_card_view', OWNER, frozenset({DAY_BUY, EHOLD, NOSIZE})),
    Producer('stock_analyzer.gate_held_buys.log_trade_caption', RELAY, frozenset({EHOLD, SIZE})),
    Producer('stock_analyzer.grow_pick_card.add_card_view', OWNER, frozenset({ADD, BUY, NOSIZE, SIZE})),
    Producer('stock_analyzer.grow_pick_card.pick_card_view', OWNER, frozenset({ADD, BUY, NOSIZE, SIZE})),
    Producer('stock_analyzer.headless_alert_engine.compute_protective_alerts', VOICE, frozenset({EXIT, STOP, TRIM})),
    Producer('stock_analyzer.health_decisions.build', RELAY, frozenset({BUY, SELL})),
    Producer('stock_analyzer.held_sell_relay.decide', RELAY, frozenset({SELL, STOP})),
    Producer('stock_analyzer.held_stop_view.held_exit_stop_caption', RELAY, frozenset({SELL, STOP})),
    Producer('stock_analyzer.home_dock_digest.digest_line', RELAY, frozenset({DAY_RISK, SELL})),
    Producer('stock_analyzer.judgment_synthesis.synthesize', RELAY, frozenset({DAY_BUY, DAY_RISK, HOLDPOS})),
    Producer('stock_analyzer.macro_playbook.build_event_playbooks', INPUT, frozenset({ADD, SELL, TRIM})),
    Producer('stock_analyzer.macro_playbook.build_post_event_analysis', VOICE, frozenset({HOLDPOS})),
    Producer('stock_analyzer.macro_protect_relay.relay_playbooks', RELAY, frozenset({HOLDPOS, SELL, TRIM})),
    Producer('stock_analyzer.margin.call_distance', VOICE, frozenset({SELL})),
    Producer('stock_analyzer.monitoring_header.act_label', OWNER, frozenset({HOLDPOS, STOP})),
    Producer('stock_analyzer.monitoring_header.all_clear_head', OWNER, frozenset({HOLDPOS, STOP})),
    Producer('stock_analyzer.news_intelligence.build_news_intelligence', VOICE, frozenset({SELL})),
    Producer('stock_analyzer.notify.render_alert_email', VOICE, frozenset({EXIT, STOP, TRIM})),
    Producer('stock_analyzer.notify.render_buy_picks_email', DEAD, frozenset({BUY})),
    Producer('stock_analyzer.notify.render_daily_action_email', RELAY, frozenset({BUY, DAY_BUY, EXIT, NOSIZE, SIZE})),
    Producer('stock_analyzer.notify.render_intraday_entry_email', RELAY, frozenset({BUY, SIZE})),
    Producer('stock_analyzer.notify.render_pullback_email', VOICE, frozenset({DAY_RISK, HOLDPOS})),
    Producer('stock_analyzer.notify.render_watchlist_entries_email', DEAD, frozenset({BUY})),
    Producer('stock_analyzer.page_sizing.plan', OWNER, frozenset({ADD, NOSIZE, SIZE})),
    Producer('stock_analyzer.perf_advisor.build_perf_recommendations', VOICE, frozenset({SELL})),
    Producer('stock_analyzer.portfolio.alerts', VOICE, frozenset({BUY, HOLDPOS, SELL})),
    Producer('stock_analyzer.portfolio_health.compute_portfolio_dynamics', VOICE, frozenset({EXIT})),
    Producer('stock_analyzer.portfolio_thesis.compose_thesis', VOICE, frozenset({DAY_BUY, DAY_RISK, TRIM})),
    Producer('stock_analyzer.post_event_verdict.decide', INPUT, frozenset({HOLDPOS})),
    Producer('stock_analyzer.premarket_stance.generate_stance', VOICE, frozenset({DAY_BUY, DAY_RISK})),
    Producer('stock_analyzer.redeploy_buy_check.decide', RELAY, frozenset({BUY, EHOLD})),
    Producer('stock_analyzer.research_report.build_core', RELAY, frozenset({ADD, BUY, SIZE})),
    Producer('stock_analyzer.risk_card_decision.banner_view', RELAY, frozenset({DAY_BUY, DAY_RISK})),
    Producer('stock_analyzer.risk_card_decision.beta_tile', RELAY, frozenset({DAY_BUY, DAY_RISK})),
    Producer('stock_analyzer.risk_card_decision.decide_cards', OWNER, frozenset({DAY_RISK, SELL})),
    Producer('stock_analyzer.sector_no_trim.card_line', RELAY, frozenset({SELL, TRIM})),
    Producer('stock_analyzer.sector_no_trim.journal_lines', RELAY, frozenset({EHOLD, SIZE})),
    Producer('stock_analyzer.sell_trigger_prefill.drop_notice', RELAY, frozenset({SELL})),
    Producer('stock_analyzer.sell_trigger_prefill.prefill_for', RELAY, frozenset({SELL})),
    Producer('stock_analyzer.sell_trigger_prefill.reduce_fresh', RELAY, frozenset({SELL})),
    Producer('stock_analyzer.signals_card_decision.decide_read', RELAY, frozenset({HOLDPOS, SELL, TRIM})),
    Producer('stock_analyzer.single_name_decision.decide_card', OWNER, frozenset({DAY_RISK, SELL})),
    Producer('stock_analyzer.sizing_path.add_call_box', OWNER, frozenset({ADD, NOSIZE, SIZE})),
    Producer('stock_analyzer.sizing_path.held_add_verdict', OWNER, frozenset({ADD, NOSIZE, SIZE})),
    Producer('stock_analyzer.snapshot_context.brief_calls_view', RELAY, frozenset({BUY, DAY_BUY, DAY_RISK, SELL})),
    Producer('stock_analyzer.stale_withhold.rebalance_add', RELAY, frozenset({ADD, TRIM})),
    Producer('stock_analyzer.thesis_card.detect_tension', VOICE, frozenset({BUY, SELL})),
    Producer('stock_analyzer.tuneup_decision.beta_card_view', OWNER, frozenset({DAY_RISK, SELL})),
    Producer('stock_analyzer.tuneup_decision.decide', OWNER, frozenset({DAY_RISK, SELL})),
    Producer('stock_analyzer.watchlist_lane_view.view', RELAY, frozenset({BUY, EHOLD, NOSIZE, SIZE})),
    Producer('stock_analyzer.watchlist_mirror.card_text', RELAY, frozenset({BUY, EHOLD, NOSIZE, SIZE})),
    Producer('stock_analyzer.watchlist_mirror.card_view', RELAY, frozenset({BUY, EHOLD, NOSIZE, SIZE})),
    Producer('stock_analyzer.watchlist_mirror.sizes_label', RELAY, frozenset({BUY, EHOLD, NOSIZE, SIZE})),
)

# ── Surfaces (spec §1 + v2.1 F2.5 / F3; lead D1 corrections in the commit body): one per line, sorted by id ─────
_S = frozenset
SURFACES: tuple[Surface, ...] = (
    Surface('ac.floor', 'app.py', _S({SELL}), _S(), RE_DECIDES, 'P3', PAGE_F, ('MaintenanceFloorSecondRead',)),
    Surface('ac.leverage', 'app.py', _S({DAY_BUY, DAY_RISK}), _S({'stock_analyzer.account_leverage.read'}), COMPLIES, 'P3', PAGE_F, ()),
    Surface('ac.overcap', 'app.py', _S({HOLDPOS}), _S(), RE_DECIDES, 'P3', PAGE_F, ('NetCapOverCapAwareness',)),
    Surface('an.decision_line', 'app.py', _S({ADD, BUY, EHOLD, SELL, SIZE}), _S({'app._verified_act_today_read', 'stock_analyzer.act_sell_mention.analysis_plan_note', 'stock_analyzer.analysis_verdict_line.decision_line', 'stock_analyzer.buy_decision.decide', 'stock_analyzer.buy_decision.held_sell_line', 'stock_analyzer.buy_decision.research_view', 'stock_analyzer.held_stop_view.held_exit_stop_caption'}), LEAK, 'P2', PAGE_D, ('PageHoldsGrowPickFresherRead', 'FundSoldSiblingSameDay', 'EtfSameGroupAsGrowPick', 'PageSizingDigestFreshness', 'XcheckClearsWordingSplit', 'FlatDayHoldGrowOnly', 'ResearchHeaderVerdictChip')),
    Surface('an.gate_grid', 'app.py', _S({EHOLD}), _S(), RE_DECIDES, 'P2', PAGE_D, ('AnalysisGateGridAllClearBesideHold',)),
    Surface('an.hold_box', 'app.py', _S({ADD, HOLDPOS, SELL, STOP}), _S({'app._verified_act_today_read', 'stock_analyzer.act_sell_mention.analysis_plan_note', 'stock_analyzer.analysis_verdict_line.add_button', 'stock_analyzer.analysis_verdict_line.held_hold_box', 'stock_analyzer.analysis_verdict_line.sell_button', 'stock_analyzer.analysis_verdict_line.stop_tile', 'stock_analyzer.buy_decision.held_sell_line', 'stock_analyzer.held_stop_view.held_exit_stop_caption', 'stock_analyzer.sell_trigger_prefill.reduce_fresh'}), LEAK, 'P2', PAGE_D, ('StopDisputeOtherVoices', 'BreachMarginSiblings', 'SellRelaySiblingsConditional')),
    Surface('an.plan_size', 'app.py', _S({ADD, NOSIZE, SIZE}), _S({'stock_analyzer.page_sizing.plan', 'stock_analyzer.sizing_path.add_call_box'}), LEAK, 'P2', PAGE_D, ('HeldAddBudgetSourceSplit', 'HeldAddAfterCloseNoSession', 'AnalysisWithheldBesideMirror', 'AnalysisTargetSmallerEntry', 'AnalysisFundBoxAmber')),
    Surface('an.summary_dl', 'app.py', _S({BUY, SELL}), _S(), RE_DECIDES, 'P2', PAGE_D, ('AnalysisSummaryNotFromReport',)),
    Surface('cp.verdict', 'app.py', _S(), _S({'stock_analyzer.comparison.build_comparison'}), NO_CALL_S, 'P3', PAGE_H, ('CompareWithheldPrefers',)),
    Surface('cw.playbook', 'app.py', _S({ADD, HOLDPOS, TRIM}), _S({'app._verified_act_today_read', 'stock_analyzer.act_sell_mention.card_tag', 'stock_analyzer.act_sell_mention.catalyst_header_label', 'stock_analyzer.act_sell_mention.catalyst_line'}), RE_DECIDES, 'P3', PAGE_D, ('PlaybookCeilingTrimOutsideAct', 'PlaybookHoldOrAddDefers')),
    Surface('cw.radar', 'app.py', _S({ADD, BUY, EHOLD}), _S({'app._relay_buy_views', 'stock_analyzer.buy_call_relay.calendar_row', 'stock_analyzer.buy_call_relay.call_decided', 'stock_analyzer.buy_call_relay.earnings_line', 'stock_analyzer.buy_call_relay.row_call'}), LEAK, 'P3', PAGE_D, ('CatalystDateSources',)),
    Surface('dock', 'app.py', _S({DAY_RISK, SELL}), _S({'app._verified_act_today_read', 'stock_analyzer.home_dock_digest.digest_line'}), COMPLIES, 'P3', PAGE_D, ()),
    Surface('ec.post', 'app.py', _S({HOLDPOS}), _S({'stock_analyzer.post_event_verdict.decide'}), RE_DECIDES, 'P3', PAGE_F, ('PostEventHoldVoice',)),
    Surface('ec.pre', 'app.py', _S({ADD, SELL, TRIM}), _S({'app._verified_act_today_read', 'stock_analyzer.macro_playbook.build_event_playbooks', 'stock_analyzer.macro_protect_relay.relay_playbooks'}), COMPLIES, 'P3', PAGE_F, ('EcPlaybookFramePreTrade',)),
    Surface('em.daily', 'stock_analyzer/notify.py', _S({BUY, DAY_BUY, EXIT, NOSIZE, SIZE}), _S({'stock_analyzer.daily_briefing.build_daily_briefing', 'stock_analyzer.email_day_call.day_call', 'stock_analyzer.notify.render_daily_action_email'}), LEAK, 'P1', PAGE_E, ('CronBetaUnreadAppReads', 'PickFooterConfirmsNonBuy', 'StillReadyIgnoresAdds', 'FundPickFlipAfterEmail', 'WatchlistHeldSetIgnoresBroker', 'EmailKindFlipNoResend', 'EmailedUnbuiltWithheldEdt')),
    Surface('em.intraday', 'stock_analyzer/notify.py', _S({BUY, SIZE}), _S({'stock_analyzer.notify.render_intraday_entry_email'}), LEAK, 'P3', PAGE_E, ('IntradayStopDrift',)),
    Surface('em.protective', 'stock_analyzer/notify.py', _S({EXIT, STOP, TRIM}), _S(), RE_DECIDES, 'P1', PAGE_E, ('EmailStopDisputeParity', 'EmailNoSellTrim', 'StopNotesNoDecision')),
    Surface('em.pullback', 'stock_analyzer/notify.py', _S({DAY_RISK, HOLDPOS}), _S(), RE_DECIDES, 'P3', PAGE_E, ('PullbackEmailAwareness',)),
    Surface('hl.dynamics', 'app.py', _S({EXIT}), _S(), RE_DECIDES, 'P3', PAGE_D, ('HealthDynamicsVerdictLabels',)),
    Surface('hl.group', 'app.py', _S({ADD}), _S({'stock_analyzer.cluster_watch.add_blocks_from_cache', 'stock_analyzer.cluster_watch.group_line', 'stock_analyzer.cluster_watch.pair_line'}), COMPLIES, 'P3', PAGE_D, ()),
    Surface('hl.lines', 'app.py', _S({BUY, SELL}), _S({'app._verified_act_today_read', 'stock_analyzer.health_decisions.build'}), COMPLIES, 'P3', PAGE_D, ()),
    Surface('hm.act', 'app.py', _S({EXIT, SELL, STOP, TRIM}), _S({'stock_analyzer.act_sell_cover.view_sell_cover', 'stock_analyzer.act_sell_mention.verified_view', 'stock_analyzer.act_today_view.act_today_view', 'stock_analyzer.daily_briefing.build_daily_briefing'}), OWNER_S, 'P1', PAGE_D, ()),
    Surface('hm.aware', 'app.py', _S({HOLDPOS, STOP}), _S({'stock_analyzer.act_today_view.act_today_view', 'stock_analyzer.monitoring_header.act_label', 'stock_analyzer.monitoring_header.all_clear_head'}), OWNER_S, 'P1', PAGE_D, ()),
    Surface('hm.debate', 'app.py', _S({BUY, EXIT}), _S(), RE_DECIDES, 'P1', PAGE_D, ('DebateSecondOpinion',)),
    Surface('hm.grow', 'app.py', _S({ADD, BUY, DAY_BUY, NOSIZE, SIZE}), _S({'stock_analyzer.account_leverage.read', 'stock_analyzer.budget_view.postpass', 'stock_analyzer.entry_day_view.day_state', 'stock_analyzer.grow_pick_card.add_card_view', 'stock_analyzer.grow_pick_card.pick_card_view'}), OWNER_SPLIT, 'P1', PAGE_D, ('Grow0PickLeverageLine', 'GrowthModeNoneSized', 'GrowUnknownDayCardsGo', 'GrowHeldCardVerdictLabel', 'AddPastEarningsTrimLine')),
    Surface('hm.grow_held', 'app.py', _S({EHOLD, NOSIZE}), _S({'stock_analyzer.entry_day_view.held_card_view'}), OWNER_SPLIT, 'P1', PAGE_D, ('GroupCapUnnamedHomeHeldBuckets',)),
    Surface('hm.redeploy', 'app.py', _S({BUY, EHOLD}), _S({'app._redeploy_buy_check', 'stock_analyzer.redeploy_buy_check.decide'}), LEAK, 'P1', PAGE_D, ('RedeployGrowHoldClassSplit',)),
    Surface('hm.research', 'app.py', _S({ADD, BUY, EHOLD, SIZE}), _S({'app._relay_buy_view', 'stock_analyzer.buy_call_relay.compose'}), LEAK, 'P2', PAGE_D, ('ResearchHeaderVerdictChip',)),
    Surface('hm.review', 'app.py', _S({STOP, TRIM}), _S({'stock_analyzer.act_today_view.act_today_view'}), OWNER_S, 'P1', PAGE_D, ()),
    Surface('hm.snapshot', 'app.py', _S({BUY, DAY_BUY, DAY_RISK, SELL}), _S({'app._call_ai_brief', 'stock_analyzer.snapshot_context.brief_calls_view'}), COMPLIES, 'P1', PAGE_D, (), guard=SNAPSHOT_GUARD),
    Surface('hm.stance', 'app.py', _S({DAY_BUY, DAY_RISK}), _S(), RE_DECIDES, 'P1', PAGE_D, ('PremarketStanceVerdict',)),
    Surface('hm.thesis_pressure', 'app.py', _S({SELL}), _S(), RE_DECIDES, 'P1', PAGE_D, ('ThesisPressureDockVoice',)),
    Surface('hm.tuneup', 'app.py', _S({DAY_RISK, SELL}), _S({'stock_analyzer.act_sell_cover.view_sell_cover', 'stock_analyzer.risk_card_decision.decide_cards', 'stock_analyzer.single_name_decision.decide_card', 'stock_analyzer.tuneup_decision.beta_card_view', 'stock_analyzer.tuneup_decision.decide'}), OWNER_SPLIT, 'P1', PAGE_D, ('TuneupSellNotDecided',)),
    Surface('hm.wl_lane', 'app.py', _S({BUY, NOSIZE, SIZE}), _S({'stock_analyzer.watchlist_lane_view.view'}), COMPLIES, 'P1', PAGE_D, ()),
    Surface('jd.overall', 'app.py', _S({DAY_BUY, DAY_RISK, HOLDPOS}), _S({'app._verified_act_today_read', 'stock_analyzer.judgment_synthesis.synthesize'}), LEAK, 'P3', PAGE_D, ('JudgeOverallLineMissesPortfolioVeto',)),
    Surface('mc.headwind', 'app.py', _S({TRIM}), _S(), RE_DECIDES, 'P3', PAGE_F, ('BestPracticeAdviceCopy',)),
    Surface('mc.trend', 'app.py', _S(), _S(), NO_CALL_S, 'P3', PAGE_F, ()),
    Surface('me.mirror', 'app.py', _S({TRIM}), _S(), RE_DECIDES, 'P3', PAGE_D, ('MirrorTabTrimAdvice',)),
    Surface('pi.coherence', 'app.py', _S({EXIT, SELL}), _S(), RE_DECIDES, 'P3', PAGE_F, ('SignalCoherenceVoices',)),
    Surface('pi.group', 'app.py', _S({ADD}), _S({'stock_analyzer.cluster_watch.group_line'}), COMPLIES, 'P3', PAGE_F, ()),
    Surface('po.diag', 'app.py', _S({SELL, STOP}), _S({'app._verified_act_today_read', 'stock_analyzer.held_sell_relay.decide', 'stock_analyzer.held_stop_view.held_exit_stop_caption'}), LEAK, 'P3', PAGE_D, ('StopDisputeOtherVoices',)),
    Surface('po.drilldown', 'app.py', _S({ADD, SELL, SIZE}), _S({'app._verified_act_today_read', 'stock_analyzer.analysis_verdict_line.add_button', 'stock_analyzer.analysis_verdict_line.budgeted_add_button', 'stock_analyzer.analysis_verdict_line.sell_button'}), LEAK, 'P3', PAGE_D, ('HeldAddAfterCloseNoSession', 'StopDisputeOtherVoices')),
    Surface('po.labels', 'app.py', _S({BUY, SELL}), _S(), RE_DECIDES, 'P3', PAGE_D, ('HoldingsSignalLabelColumns',)),
    Surface('po.news', 'app.py', _S({SELL}), _S(), RE_DECIDES, 'P3', PAGE_D, ('NewsAlertActTodayTag',)),
    Surface('po.perf', 'app.py', _S({SELL}), _S(), RE_DECIDES, 'P3', PAGE_D, ('BestPracticeAdviceCopy',)),
    Surface('po.rebalancer', 'app.py', _S({ADD, TRIM}), _S({'app._verified_act_today_read', 'stock_analyzer.sizing_path.held_add_verdict', 'stock_analyzer.stale_withhold.rebalance_add'}), COMPLIES, 'P3', PAGE_D, ()),
    Surface('po.stops', 'app.py', _S({STOP}), _S({'app._verified_act_today_read', 'stock_analyzer.held_stop_view.held_exit_stop_caption'}), LEAK, 'P3', PAGE_D, ('StopDisputeOtherVoices',)),
    Surface('po.tax', 'app.py', _S({HOLDPOS, SELL}), _S(), RE_DECIDES, 'P3', PAGE_D, ('PortfolioTaxHarvestAfterTrade', 'TaxWaitBesideSell')),
    Surface('ra.action_plan', 'app.py', _S({DAY_RISK, SELL, TRIM}), _S({'app._verified_act_today_read', 'stock_analyzer.act_sell_cover.view_sell_cover', 'stock_analyzer.risk_card_decision.decide_cards', 'stock_analyzer.sector_no_trim.card_line', 'stock_analyzer.single_name_decision.decide_card', 'stock_analyzer.tuneup_decision.beta_card_view', 'stock_analyzer.tuneup_decision.decide'}), LEAK, 'P3', PAGE_D, ('MarginCalledOnlyCaption',)),
    Surface('ra.dashboard', 'app.py', _S({DAY_BUY, DAY_RISK}), _S({'stock_analyzer.risk_card_decision.banner_view', 'stock_analyzer.risk_card_decision.beta_tile'}), COMPLIES, 'P3', PAGE_D, ()),
    Surface('ra.floor', 'app.py', _S({SELL}), _S(), RE_DECIDES, 'P3', PAGE_H, ('MaintenanceFloorSecondRead',)),
    Surface('rp.report', 'app.py', _S({ADD, BUY, SIZE}), _S({'app._verified_act_today_read', 'stock_analyzer.research_report.build_core'}), COMPLIES, 'P2', PAGE_D, ()),
    Surface('sc.relay', 'app.py', _S({BUY}), _S({'app._relay_buy_view', 'app._relay_buy_views', 'stock_analyzer.buy_call_relay.call_decided', 'stock_analyzer.buy_call_relay.earnings_line', 'stock_analyzer.buy_call_relay.row_call'}), COMPLIES, 'P3', PAGE_D, ()),
    Surface('sg.alerts', 'app.py', _S({BUY, HOLDPOS, SELL}), _S({'cache:_alert_list_cache'}), RE_DECIDES, 'P3', PAGE_D, ('SignalChangeBuyLabel', 'BearishSignalAlertAdvice', 'EarningsAlertHandsOff')),
    Surface('sg.cards', 'app.py', _S({HOLDPOS, SELL, TRIM}), _S({'app._verified_act_today_read', 'stock_analyzer.act_sell_mention.card_tag', 'stock_analyzer.signals_card_decision.decide_read'}), LEAK, 'P3', PAGE_D, ('ReviewNoBreachOverride', 'ReviewConditionalSentence', 'SellRelaySiblingsConditional')),
    Surface('sg.divers', 'app.py', _S({BUY, TRIM}), _S({'app._redeploy_buy_check'}), LEAK, 'P3', PAGE_D, ('RedeploySignalsStaleBeta',)),
    Surface('sg.headline', 'app.py', _S({SELL}), _S({'app._verified_act_today_read', 'stock_analyzer.act_sell_mention.signals_headline', 'stock_analyzer.act_sell_mention.signals_no_alerts_note', 'stock_analyzer.act_today_view.act_today_view'}), COMPLIES, 'P3', PAGE_D, ()),
    Surface('sm.actions', 'app.py', _S({EXIT, SELL, STOP, TRIM}), _S({'app._verified_act_today_read', 'stock_analyzer.act_today_view.act_today_view'}), COMPLIES, 'P3', PAGE_D, ()),
    Surface('sm.thesis', 'app.py', _S({DAY_BUY, DAY_RISK, TRIM}), _S(), RE_DECIDES, 'P3', PAGE_D, ('ThesisDeployingNoneSized', 'PortfolioThesisSectorClaimBasis')),
    Surface('th.review', 'app.py', _S(), _S(), NO_CALL_S, 'P3', PAGE_H, ()),
    Surface('th.tension', 'app.py', _S({BUY, SELL}), _S(), RE_DECIDES, 'P3', PAGE_H, ('ThesisTensionNote',)),
    Surface('tj.buy', 'app.py', _S({EHOLD, SIZE}), _S({'stock_analyzer.budget_view.buy_preview', 'stock_analyzer.gate_held_buys.log_trade_caption', 'stock_analyzer.sector_no_trim.journal_lines'}), COMPLIES, 'P3', PAGE_D, ()),
    Surface('tj.sell', 'app.py', _S({SELL}), _S({'stock_analyzer.sell_trigger_prefill.drop_notice', 'stock_analyzer.sell_trigger_prefill.prefill_for', 'stock_analyzer.sell_trigger_prefill.reduce_fresh'}), COMPLIES, 'P3', PAGE_D, ()),
    Surface('ug.promises', 'app.py', _S(), _S(), NO_CALL_S, 'P3', PAGE_H, ()),
    Surface('wl.cards', 'app.py', _S({BUY, EHOLD, NOSIZE, SIZE}), _S({'stock_analyzer.watchlist_mirror.card_text', 'stock_analyzer.watchlist_mirror.card_view', 'stock_analyzer.watchlist_mirror.sizes_label'}), LEAK, 'P2', PAGE_D, ('WatchlistEtfNoCall', 'XcheckClearsWordingSplit')),
    Surface('wl.held_box', 'app.py', _S({ADD, HOLDPOS}), _S(), RE_DECIDES, 'P2', PAGE_D, ('WatchlistHeldNoAddRelay',)),
)

# ── LLM prompts (L3, spec §5.3; v2.2 G1) ─────────────────────────────────────────────────────────────────────────

# Every LLM call site (a call of `llm.complete` or `ai_provider.call_llm`), keyed "<file>::<anchor or qualname>":
# (role, prompt source, guard sentence). RELAY_PROMPT / NO_CALL must name a prompt whose text contains the guard; a
# VOICE, or a narrative with no guard, sits in the baseline's L3 leg with a row. INPUT = structured extraction or
# scoring whose output is never shown as a call. The prompt source is a module constant, a function that returns the
# prompt, or "app.py::<anchor>" (a literal under that anchor).
LLM_CALLERS: dict[str, tuple[str, str | None, str | None]] = {
    "app.py::page:🏠 Home/def:_call_ai_brief": (RELAY_PROMPT, "app.py::page:🏠 Home", SNAPSHOT_GUARD),
    "app.py::page:🧠 AI Insights/with:_ai_tab_inv/def:_inv_llm_fn": (
        NO_CALL, "stock_analyzer.investigator._REPORT_INSTRUCTIONS", "Do not recommend any future action"),
    "stock_analyzer/ai_provider.py::call_llm": (INPUT, None, None),
    "stock_analyzer/analyst_intel.py::extract_report": (INPUT, None, None),
    "stock_analyzer/broker_screenshot.py::_resolve_unknown_tickers": (INPUT, None, None),
    "stock_analyzer/catalyst_stress.py::generate_catalyst_narrative": (NO_CALL, "stock_analyzer.catalyst_stress._NARRATIVE_SYSTEM", None),
    "stock_analyzer/debate_agent.py::_call_haiku": (VOICE, None, None),
    "stock_analyzer/debrief_advisor.py::generate_debrief": (
        NO_CALL, "stock_analyzer.debrief_advisor._SYSTEM_PROMPT", "Do not recommend buying, selling, or any specific action."),
    "stock_analyzer/earnings_intel.py::extract_playbook": (INPUT, None, None),
    "stock_analyzer/earnings_intel.py::extract_results": (INPUT, None, None),
    "stock_analyzer/intelligence_report.py::generate_report": (
        NO_CALL, "stock_analyzer.intelligence_report._system_prompt", "It does NOT recommend trades"),
    "stock_analyzer/missed_opportunity.py::generate_missed_opportunity_patterns": (
        NO_CALL, "stock_analyzer.missed_opportunity._PATTERN_SYSTEM", None),
    "stock_analyzer/news_intelligence.py::llm_score_batch": (INPUT, None, None),
    "stock_analyzer/news_intelligence.py::rescore_headlines_llm": (INPUT, None, None),
    "stock_analyzer/news_intelligence.py::rescore_news_items_llm": (INPUT, None, None),
    "stock_analyzer/portfolio_qa.py::narrate_answer": (
        NO_CALL, "stock_analyzer.portfolio_qa._NARRATE_SYSTEM_PROMPT", "Do not recommend any future action"),
    "stock_analyzer/portfolio_qa.py::parse_question": (INPUT, None, None),
    "stock_analyzer/premarket_stance.py::generate_stance": (VOICE, None, None),
    "stock_analyzer/premortem_advisor.py::generate_case_against": (
        NO_CALL, "stock_analyzer.premortem_advisor._CASE_AGAINST_SYSTEM_PROMPT", "Do not recommend against the buy"),
    "stock_analyzer/premortem_monitor.py::extract_trigger_outcome": (INPUT, None, None),
    "stock_analyzer/regime_stress.py::generate_regime_scenario": (NO_CALL, "stock_analyzer.regime_stress._SCENARIO_SYSTEM", None),
    "stock_analyzer/structural_scanner.py::generate_structural_narrative": (
        NO_CALL, "stock_analyzer.structural_scanner._NARRATIVE_SYSTEM", None),
    "stock_analyzer/thesis_advisor.py::draft_thesis": (INPUT, None, None),
    "stock_analyzer/thesis_advisor.py::generate_earnings_thesis_update": (
        NO_CALL, "stock_analyzer.thesis_advisor._EARNINGS_CHECKPOINT_PROMPT",
        "Do not recommend buying, selling, or any portfolio action."),
    "stock_analyzer/thesis_advisor.py::review_thesis": (
        NO_CALL, "stock_analyzer.thesis_advisor._SYSTEM_PROMPT", "Do not recommend buying, selling, or any portfolio action."),
    "stock_analyzer/thesis_cluster.py::generate_thesis_clusters": (NO_CALL, "stock_analyzer.thesis_cluster._CLUSTER_SYSTEM", None),
    "stock_analyzer/thesis_red_team.py::generate_counter_evidence": (
        NO_CALL, "stock_analyzer.thesis_red_team._COUNTER_EVIDENCE_SYSTEM_PROMPT", "Do not recommend selling"),
}

# L2 skips ONLY the literals assigned to these module constants (v2.2 G1 / G6): the guarded no-call prompts, whose
# guard sentences ("Do not recommend buying, selling, …") would otherwise read as advice. Adding one widens the
# exemption: a gated edit.
PROMPT_CONSTANTS: frozenset[str] = frozenset({
    "stock_analyzer.debrief_advisor._SYSTEM_PROMPT",
    "stock_analyzer.investigator._REPORT_INSTRUCTIONS",
    "stock_analyzer.portfolio_qa._NARRATE_SYSTEM_PROMPT",
    "stock_analyzer.premortem_advisor._CASE_AGAINST_SYSTEM_PROMPT",
    "stock_analyzer.thesis_advisor._EARNINGS_CHECKPOINT_PROMPT",
    "stock_analyzer.thesis_advisor._SYSTEM_PROMPT",
    "stock_analyzer.thesis_red_team._COUNTER_EVIDENCE_SYSTEM_PROMPT",
})

# ── The one shared source per kind (spec v1 §4, unchanged in v2): what a surface stating the kind must read ─────────
OWNER_SOURCE: dict[str, frozenset[str]] = {
    BUY: frozenset({"stock_analyzer.daily_briefing.build_daily_briefing", "stock_analyzer.buy_decision.decide"}),
    SIZE: frozenset({"stock_analyzer.budget_view.postpass", "stock_analyzer.page_sizing.plan"}),
    NOSIZE: frozenset({"stock_analyzer.budget_view.postpass", "stock_analyzer.page_sizing.plan"}),
    ADD: frozenset({"stock_analyzer.sizing_path.add_call_box", "stock_analyzer.sizing_path.held_add_verdict",
                    "stock_analyzer.buy_decision.research_view"}),
    EHOLD: frozenset({"stock_analyzer.buy_decision.decide", "stock_analyzer.entry_day_view.held_card_view"}),
    DAY_BUY: frozenset({"stock_analyzer.entry_day_view.day_state", "stock_analyzer.account_leverage.read"}),
    SELL: frozenset({"stock_analyzer.act_today_view.act_today_view", "app._verified_act_today_read"}),
    TRIM: frozenset({"stock_analyzer.act_today_view.act_today_view", "app._verified_act_today_read"}),
    EXIT: frozenset({"stock_analyzer.act_today_view.act_today_view", "app._verified_act_today_read"}),
    STOP: frozenset({"stock_analyzer.act_today_view.act_today_view", "stock_analyzer.held_stop_view.held_exit_stop_caption"}),
    HOLDPOS: frozenset({"stock_analyzer.act_today_view.act_today_view", "app._verified_act_today_read"}),
    DAY_RISK: frozenset({"stock_analyzer.tuneup_decision.decide", "stock_analyzer.account_leverage.read"}),
}

SURFACE_BY_ID: dict[str, Surface] = {s.id: s for s in SURFACES}
PRODUCER_BY_QUALNAME: dict[str, Producer] = {p.qualname: p for p in PRODUCERS}


def _scanned_prefixes(anchors: dict[str, tuple[str, ...]]) -> frozenset[str]:
    """F2.5: on F / H paths L2 scans only under an anchor of a surface registered with a decision kind there."""
    out = set()
    for s in SURFACES:
        if not s.kinds or s.file != "app.py" or s.status in (NO_CALL_S, DEAD_S):
            continue
        for path in anchors.get(s.id, ()):
            label = path.split("/")[0][len("page:"):] if path.startswith("page:") else None
            lowered = any(path == h or path.startswith(h + "/") for h in H_SUBANCHORS)
            if label is not None and (PAGE_CLASS.get(label, PAGE_H) != PAGE_D or lowered):
                out.add(path)
    return frozenset(out)


def scanned_prefixes() -> frozenset[str]:
    from stock_analyzer import decision_surface_anchors as _a
    return _scanned_prefixes(_a.ANCHORS)


def surfaces_for_kind(kind: str) -> tuple[Surface, ...]:
    """Every registered surface that states `kind`: the reviewer brief's list (spec §6)."""
    return tuple(s for s in SURFACES if kind in s.kinds)


def owner_of(kind: str) -> frozenset[str]:
    return OWNER_SOURCE.get(kind, frozenset())


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2 or argv[0] != "--kind" or argv[1] not in KINDS:
        print(f"usage: python -m stock_analyzer.decision_surfaces --kind {{{','.join(sorted(KINDS))}}}")
        return 2
    kind = argv[1]
    from stock_analyzer import decision_surface_anchors as _a
    print(f"{kind}: owner source {', '.join(sorted(owner_of(kind)))}")
    for s in surfaces_for_kind(kind):
        rows = ", ".join(s.rows) or "-"
        print(f"{s.id:<20} {s.status:<11} {s.priority}  {s.file}  rows: {rows}")
        for path in _a.ANCHORS.get(s.id, ()):
            print(f"{'':<20} {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

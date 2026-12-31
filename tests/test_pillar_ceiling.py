"""MomentumNoFundamentalsLabel + JournalOffPlanBuy (display-only pair; owner 2026-12-02).

`stock_analyzer/pillar_ceiling.py` decides, from a load_all bundle, whether (a) a strong price
trend is capped by weak business quality and valuation (the label on Analysis, Watchlist and
the Market Scanner) and (b) the Journal BUY confirm should say the app doesn't rate the name a
Buy. The bar is the existing COMPOSITE_BUY: no new constant. Synthetic bundles only.
"""
import ast
import pathlib
import sys
from datetime import date, datetime, timedelta, timezone

import pytest

from stock_analyzer import constants as C
from stock_analyzer import pillar_ceiling as pc
from tests._ast_cache import shared_tree, source_segment

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_APP = _ROOT / "app.py"


def _bundle(t=70.0, bq=32.5, val=34.1, total=36.0, *, t_ok=True, bq_ok=True, val_ok=True,
            asset="equity", fetched_at=None, **extra):
    b = {"t_score": t, "bq_score": bq, "val_score": val, "total": total,
         "t_available": t_ok, "bq_available": bq_ok, "fundamentals_available": bq_ok,
         "val_available": val_ok, "asset_type": asset, "s_score": 50.0}
    if fetched_at is not None:
        b["fetched_at"] = fetched_at
    b.update(extra)
    return b


# ── ceiling ─────────────────────────────────────────────────────────────────

def test_ceiling_tsla_shape():
    assert pc.ceiling(32.5, 34.1) == 56.6


def test_ceiling_reads_composite_weights(monkeypatch):
    base = pc.ceiling(32.5, 34.1)
    w = dict(C.COMPOSITE_WEIGHTS)
    w["business_quality"], w["valuation"] = 0.10, 0.10
    w["technical"], w["sentiment"] = 0.40, 0.40
    monkeypatch.setattr(pc, "COMPOSITE_WEIGHTS", w)
    assert pc.ceiling(32.5, 34.1) == round(80.0 + 3.25 + 3.41, 1) != base


def test_ceiling_with_perfect_quality_and_valuation_is_100():
    assert pc.ceiling(100.0, 100.0) == pytest.approx(100.0)


# ── trend_cap_note ──────────────────────────────────────────────────────────

_TSLA_NOTE = ("Price trend strong (Technical 70.0), but the app doesn't buy this by design: "
              "business quality 32.5 and valuation 34.1 cap the composite at 56.6, under the "
              "Buy line (65).")


def test_trend_cap_note_text_tsla():
    assert pc.trend_cap_note(_bundle()) == _TSLA_NOTE


def test_trend_cap_note_technical_boundary():
    assert pc.trend_cap_note(_bundle(t=64.9)) is None
    assert pc.trend_cap_note(_bundle(t=65.0)) is not None
    assert pc.trend_cap_note(_bundle(t=C.COMPOSITE_BUY)) is not None


def test_trend_cap_note_ceiling_boundary():
    # ceiling = 35 + .35*bq + .30*val: bq = val = 46 -> 64.9; bq 30, val 65 -> 65.0
    assert pc.ceiling(46.0, 46.0) == 64.9
    assert pc.trend_cap_note(_bundle(bq=46.0, val=46.0)) is not None
    assert pc.ceiling(30.0, 65.0) == 65.0
    assert pc.trend_cap_note(_bundle(bq=30.0, val=65.0)) is None


@pytest.mark.parametrize("flag", ["t_ok", "bq_ok", "val_ok"])
def test_trend_cap_note_needs_every_pillar_measured(flag):
    assert pc.trend_cap_note(_bundle(**{flag: False})) is None


@pytest.mark.parametrize("bad", [None, {}, "x", [], 5])
def test_trend_cap_note_unusable_bundle_is_none(bad):
    assert pc.trend_cap_note(bad) is None


def test_trend_cap_note_etf_is_none():
    assert pc.trend_cap_note(_bundle(asset="etf", etf_available=True, etf_total=70.0)) is None


def test_trend_cap_note_withheld_basis_is_none():
    assert pc.trend_cap_note(_bundle(t_ok=False)) is None


@pytest.mark.parametrize("missing", ["t_score", "bq_score", "val_score"])
def test_trend_cap_note_missing_or_nan_score_is_none(missing):
    b = _bundle()
    b[missing] = None
    assert pc.trend_cap_note(b) is None
    b[missing] = float("nan")
    assert pc.trend_cap_note(b) is None


def test_trend_cap_note_uses_the_composite_buy_constant(monkeypatch):
    monkeypatch.setattr(pc, "COMPOSITE_BUY", 50)
    assert pc.trend_cap_note(_bundle(t=55.0)) is None        # ceiling 56.6 is not under 50
    monkeypatch.setattr(pc, "COMPOSITE_BUY", 80)
    assert "Buy line (80)" in pc.trend_cap_note(_bundle(t=85.0))


# ── off_plan_buy_note ───────────────────────────────────────────────────────

def test_off_plan_none_bundle_is_unread():
    assert pc.off_plan_buy_note("tsla", None) == {
        "kind": "unread", "text": "Couldn't read the app's current rating for TSLA."}


@pytest.mark.parametrize("bad", [{}, "x"])
def test_off_plan_unusable_bundle_is_unread(bad):
    assert pc.off_plan_buy_note("TSLA", bad)["kind"] == "unread"


def test_off_plan_etf_and_withheld_are_none():
    assert pc.off_plan_buy_note("SPY", _bundle(asset="etf", etf_available=True,
                                                etf_total=70.0)) is None
    assert pc.off_plan_buy_note("TSLA", _bundle(t_ok=False)) is None


def test_off_plan_total_boundary():
    assert pc.off_plan_buy_note("TSLA", _bundle(total=65.0)) is None
    assert pc.off_plan_buy_note("TSLA", _bundle(total=C.COMPOSITE_BUY + 10)) is None
    assert pc.off_plan_buy_note("TSLA", _bundle(total=64.9)) is not None


def test_off_plan_unusable_total_is_unread():
    for bad in (None, float("nan"), "x"):
        assert pc.off_plan_buy_note("TSLA", _bundle(total=bad))["kind"] == "unread"


def test_off_plan_cap_case_text_tsla():
    got = pc.off_plan_buy_note("tsla", _bundle())
    assert got == {"kind": "cap", "text": (
        "TSLA composite 36.0. The app doesn't rate this a Buy: business quality 32.5 and "
        "valuation 34.1 cap it at 56.6, under the Buy line (65).")}


def test_off_plan_below_line_without_a_cap():
    # bq/val high enough that the ceiling reaches the line: plain "under the Buy line"
    got = pc.off_plan_buy_note("AAA", _bundle(bq=80.0, val=80.0, total=60.0))
    assert got == {"kind": "below", "text": (
        "AAA composite 60.0 is under the Buy line (65) at this reading.")}


def test_off_plan_cap_needs_measured_bq_and_val_but_basis_is_equity_anyway():
    # an unmeasured quality / valuation leg makes the basis "withheld": no note at all
    assert pc.off_plan_buy_note("AAA", _bundle(bq_ok=False)) is None
    assert pc.off_plan_buy_note("AAA", _bundle(val_ok=False)) is None


def test_off_plan_asof_label_present_and_absent():
    # the label is the text inside the parentheses ("read ..." / "from a saved copy of ...")
    with_label = pc.off_plan_buy_note("TSLA", _bundle(), read_at_et_label="read 2:41 PM ET Dec 2")
    assert "TSLA composite 36.0 (read 2:41 PM ET Dec 2). The app" in with_label["text"]
    below = pc.off_plan_buy_note("AAA", _bundle(bq=80.0, val=80.0, total=60.0),
                                 read_at_et_label="read 9:30 AM ET Jan 5")
    assert "AAA composite 60.0 (read 9:30 AM ET Jan 5) is under the Buy line" in below["text"]
    saved = pc.off_plan_buy_note("TSLA", _bundle(), read_at_et_label="from a saved copy of Dec 1")
    assert "TSLA composite 36.0 (from a saved copy of Dec 1). The app" in saved["text"]
    assert "(read" not in pc.off_plan_buy_note("TSLA", _bundle())["text"]
    assert "(read" not in pc.off_plan_buy_note("TSLA", _bundle(), read_at_et_label="")["text"]


def test_texts_are_plain_and_never_say_momentum_or_quote_calibration():
    texts = [pc.trend_cap_note(_bundle()),
             pc.off_plan_buy_note("TSLA", _bundle(), read_at_et_label="read 2:41 PM ET Dec 2",
                                  trade_date=date(2026, 12, 1), today=date(2026, 12, 2))["text"],
             pc.off_plan_buy_note("AAA", _bundle(bq=80.0, val=80.0, total=60.0))["text"],
             pc.off_plan_buy_note("TSLA", None)["text"]]
    for t in texts:
        assert "**" not in t and "$" not in t and "Momentum" not in t and "momentum" not in t
        assert "calibrat" not in t.lower() and "%" not in t


# ── read_label ──────────────────────────────────────────────────────────────

def test_read_label_converts_utc_to_et():
    assert pc.read_label("2026-12-02T19:41:00+00:00") == "2:41 PM ET Dec 2"      # EST
    assert pc.read_label("2026-07-01T13:05:00+00:00") == "9:05 AM ET Jul 1"      # EDT


def test_read_label_late_utc_lands_on_the_et_date():
    assert pc.read_label("2026-12-03T04:30:00+00:00") == "11:30 PM ET Dec 2"
    # 23:30 UTC on the 2nd is still the 2nd in ET
    assert pc.read_label("2026-12-02T23:30:00+00:00") == "6:30 PM ET Dec 2"
    # just after ET midnight, UTC date is already the next day
    assert pc.read_label("2026-12-03T05:10:00+00:00") == "12:10 AM ET Dec 3"


def test_read_label_noon_and_midnight_twelve_hour_clock():
    assert pc.read_label("2026-12-02T17:00:00+00:00") == "12:00 PM ET Dec 2"
    assert pc.read_label("2026-12-02T05:00:00+00:00") == "12:00 AM ET Dec 2"


def test_read_label_dst_change_days():
    # US clocks sprang forward 2026-03-08 at 07:00 UTC, fell back 2026-11-01 at 06:00 UTC
    assert pc.read_label("2026-03-08T06:59:00+00:00") == "1:59 AM ET Mar 8"
    assert pc.read_label("2026-03-08T07:00:00+00:00") == "3:00 AM ET Mar 8"
    assert pc.read_label("2026-11-01T05:30:00+00:00") == "1:30 AM ET Nov 1"
    assert pc.read_label("2026-11-01T06:30:00+00:00") == "1:30 AM ET Nov 1"


def test_read_label_naive_is_read_as_utc_and_datetime_accepted():
    assert pc.read_label("2026-12-02T19:41:00") == "2:41 PM ET Dec 2"
    assert pc.read_label(datetime(2026, 12, 2, 19, 41, tzinfo=timezone.utc)) == "2:41 PM ET Dec 2"
    assert pc.read_label("2026-12-02T19:41:00Z") == "2:41 PM ET Dec 2"


@pytest.mark.parametrize("bad", [None, "", "not a date", 5, "2026-13-45T00:00:00"])
def test_read_label_unparseable_is_none(bad):
    assert pc.read_label(bad) is None


# ── a back-dated trade, no "own call", fail-closed flags, the stale copy ─────

_BACKDATED = " This is today's rating, not the trade date's."
_D = date(2026, 12, 2)


def test_back_dated_trade_appends_the_today_sentence_on_both_kinds():
    for b in (_bundle(), _bundle(bq=80.0, val=80.0, total=60.0)):
        plain = pc.off_plan_buy_note("TSLA", b, trade_date=_D, today=_D)
        old = pc.off_plan_buy_note("TSLA", b, trade_date=_D - timedelta(days=1), today=_D)
        assert _BACKDATED not in plain["text"]
        assert old["text"] == plain["text"] + _BACKDATED
        assert pc.off_plan_buy_note("TSLA", b, trade_date=None, today=_D)["text"] == plain["text"]
        # a future-dated trade is also not today's
        assert pc.off_plan_buy_note("TSLA", b, trade_date=_D + timedelta(days=1),
                                    today=_D)["text"].endswith(_BACKDATED)


def test_today_defaults_to_the_et_date(monkeypatch):
    monkeypatch.setattr(pc.market_time, "today_et", lambda: _D)
    b = _bundle()
    assert _BACKDATED not in pc.off_plan_buy_note("TSLA", b, trade_date=_D)["text"]
    assert _BACKDATED in pc.off_plan_buy_note("TSLA", b, trade_date=date(2026, 11, 30))["text"]


def test_unread_note_is_not_dated():
    assert _BACKDATED not in pc.off_plan_buy_note(
        "TSLA", None, trade_date=date(2026, 11, 1), today=_D)["text"]


def test_no_text_claims_the_buy_is_the_owners_own_call():
    texts = [pc.off_plan_buy_note("TSLA", _bundle(), trade_date=_D - timedelta(days=3), today=_D),
             pc.off_plan_buy_note("AAA", _bundle(bq=80.0, val=80.0, total=60.0)),
             pc.off_plan_buy_note("TSLA", None)]
    for t in texts:
        assert "own call" not in t["text"] and "Logging as" not in t["text"]
    src = (_ROOT / "stock_analyzer" / "pillar_ceiling.py").read_text(encoding="utf-8")
    assert "own call" not in src


def _no_flags():
    b = _bundle()
    for k in ("t_available", "bq_available", "val_available", "fundamentals_available"):
        del b[k]
    return b


def test_missing_availability_flags_mean_no_label_and_no_cap_clause():
    b = _no_flags()
    assert pc.trend_cap_note(b) is None
    got = pc.off_plan_buy_note("TSLA", b)
    # equity basis is fail-open (verdict_basis), so the plain "below" kind still speaks,
    # but it never quotes a ceiling built from pillars that may be fabricated 50s
    assert got == {"kind": "below",
                   "text": "TSLA composite 36.0 is under the Buy line (65) at this reading."}


@pytest.mark.parametrize("flag", ["t_available", "bq_available", "val_available"])
def test_each_missing_flag_alone_blocks_the_label_and_the_cap_clause(flag):
    b = _bundle()
    del b[flag]
    assert pc.trend_cap_note(b) is None
    assert pc.off_plan_buy_note("TSLA", b)["kind"] == "below"


def test_numpy_style_truthy_flags_count_as_measured():
    class _Bool:                      # stands in for numpy.bool_
        def __bool__(self):
            return True
    b = _bundle(t_ok=_Bool(), bq_ok=_Bool(), val_ok=_Bool())
    assert pc.trend_cap_note(b) is not None


def test_read_label_for_a_live_bundle():
    b = _bundle(fetched_at="2026-12-02T19:41:00+00:00")
    assert pc.read_label_for(b) == "read 2:41 PM ET Dec 2"
    assert pc.read_label_for(_bundle()) is None                # no fetched_at: no clock
    assert pc.read_label_for(None) is None and pc.read_label_for("x") is None


def test_read_label_for_a_saved_copy_wins_over_fetched_at():
    # the provider-outage path: stale_as_of is the cached copy's fetch stamp
    b = _bundle(fetched_at="2026-12-02T19:41:00+00:00", stale_as_of="2026-12-01T22:00:00+00:00")
    assert pc.read_label_for(b) == "from a saved copy of Dec 1"
    # a late-UTC stamp is the previous ET evening; a bare date is already a calendar day
    assert pc.read_label_for(_bundle(stale_as_of="2026-12-02T03:00:00+00:00")) == \
        "from a saved copy of Dec 1"
    assert pc.read_label_for(_bundle(stale_as_of="2026-12-01")) == "from a saved copy of Dec 1"
    assert pc.read_label_for(_bundle(stale_as_of="garbage")) == \
        "from a saved copy (date unknown)"
    # an empty stale marker is "not stale"
    assert pc.read_label_for(_bundle(fetched_at="2026-12-02T19:41:00+00:00",
                                     stale_as_of=None)) == "read 2:41 PM ET Dec 2"


def test_saved_copy_label_flows_into_the_note():
    b = _bundle(stale_as_of="2026-12-01T22:00:00+00:00")
    t = pc.off_plan_buy_note("TSLA", b, read_at_et_label=pc.read_label_for(b))["text"]
    assert t.startswith("TSLA composite 36.0 (from a saved copy of Dec 1). The app")


# ── purity and gate membership ──────────────────────────────────────────────

def test_module_is_pure():
    tree = ast.parse((_ROOT / "stock_analyzer" / "pillar_ceiling.py").read_text(encoding="utf-8"))
    roots = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            roots.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            roots.add((n.module or "").split(".")[0] if not n.level else "<relative>")
    assert not roots & {"streamlit", "requests", "yfinance", "supabase", "pandas"}


def test_module_has_no_new_threshold_literals():
    src = (_ROOT / "stock_analyzer" / "pillar_ceiling.py").read_text(encoding="utf-8")
    assert "COMPOSITE_BUY" in src and "COMPOSITE_WEIGHTS" in src
    tree = ast.parse(src)
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) \
                and not isinstance(n.value, bool):
            assert n.value in (0, 1, 12, 100, 60), f"unexpected number literal {n.value}"


def test_pillar_ceiling_is_a_gate_file():
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/pillar_ceiling.py" in p._GATE_FILES
    assert len(p._GATE_FILES) == 285   # 284 + app_value_readout.py (app-value test freeze); 283 + stop_dispute_repeat.py (DisputeGraceRepeats); 279 + decision_surfaces.py + decision_surface_baseline.tsv + test_decision_surfaces.py + _decision_surface_ast.py (decision-consistency Phase 1); 278 + broker_held.py (WatchlistHeldSetIgnoresBroker B1+B2); 277 + macro_protect_relay.py (Q8, MacroPageProtectStandingTrim); 276 + xcheck_history_write.py (ESDP O4 F10/Q2a); 275 + xcheck_read.py (XcheckRateLimitCachedClean); 274 + grow_page_hold.py (group 4 C3); 273 + stop_price_dispute.py (S2b, XcheckStraddleStop); 272 + grow_veto_kind.py (D1 C5 fix B1); 271 + email_held_list.py (D1 C5, FallingNameEnterNow); 269 + listing_age.py + young_listing.py (YoungListingPolicy C0); 268 + withheld_sell_check.py (S1, WithheldCompositeSellUnchecked); 267 + macro_trim_pace.py (S3, MacroTrimRepeatsAfterLog); 266 + own_chart_hold.py (D1 C1); 265 + email_day_call.py (HeldDayEmailBuyWords); 264 + grow_pick_card.py (GrowCardNotABuy); 263 + watchlist_card_call.py (EmailUnsizedReadyOpenNow); 262 + watchlist_lane_call.py (WatchlistLaneCall); 261 + fund_buy_bar.py (EtfBuyBarSplit C1); 260 + account_leverage.py (LeverageReadoutStaleCashMix); 258 + pick_order.py + group_restamp.py (PickZoneGuardEmailOnly / GroupReReadAfterTrade); 257 + report_chart.py (A8 C3); 256 + ask_room_links.py (C4g); 255 + research_report_html.py (A8 C2-2b); 254 + research_report.py (A8 C1-b1); 253 + verdict_distance.py (A8 R1); 251 + page_sizing.py + watchlist_mirror.py (BuyWindowSplit Part 2 C4a + C4b); 250 + grow_price_held_view.py (XcheckGrowTodaySize C3a); 249 + price_check_run.py (XcheckGrowTodaySize C1); 248 + lane_room_links.py (BuyWindowSplit Part 2 C3b-8a); 247 + buy_call_relay.py (batch 1b C3b); 246 + signal_reconciliation.py (batch 1b C3a); 245 + debrief_standing.py (batch 1b C2a); 244 + watchlist_lane_view.py (BuyWindowSplit Part 2 C3b-3); 243 + price_dispute_hold.py (XcheckBuyHold C1); 242 + health_decisions.py (HealthOtherDimensionCopy C1); 241 + unverified_read.py (VerifyWithBrokerLines); 239 + concentration_band.py + sector_no_trim.py (RiskAdvisorElevatedVsRoom C1 / C2); 237 + held_sell_relay.py + perf_advisor.py (PerfDiagSellZoneEitherOr C1); 236 + cap_room.py (ClusterWeightUncapped C5a); 235 + watchlist_lane.py (BuyWindowSplit Part 2 C2); 234 + watchlist_card.py (BuyWindowSplit Part 2 C1a); 233 + equity_drawdown.py (LeverageLimits C4); 232 + cash_as_of.py (LeverageLimits C5-1); 231 + index_move.py (IndexReadMissingSession C1); 230 + behind_stop_line.py (YahooCloseLagNoFallback C2); 229 + entry_stretch.py (B3 / entry timing C1); 228 + history_holes.py (HistoryHoleInvisible); 227 + stale_history_refetch.py (YahooCloseLagNoFallback C1); 227 unchanged by LeverageLimits B-core (leverage_limits.py replaced the retired 3.0x stopgap module); 226 + stale_withhold.py (A6 C1a); 225 + sell_signal_trim.py (SellSignalEitherOr); 224 + signals_card_decision.py (A4 C3a-ii); 223 + fixed_trim_pace.py (FixedPct C2); 222 + single_name_decision.py (A4 C3a-i); 221 + rec_events_readout.py (A4 C3b-2); 220 + concentration_trim.py (A4 C3b-1); 219 + fixed_trim_session.py (FixedPctTrimRepeatsAfterLog C1); 218 + risk_card_decision.py (A4 C2); 217 + risk_off_pace.py (RiskOffCompoundsAcrossSessions C2); 216 + tuneup_decision.py (TuneupSellNotDecided A4 C1); 215 + sold_today.py (RiskOffRepeatsAfterLog C1 review); 214 + risk_off_session.py (RiskOffRepeatsAfterLog C1); 213 + cron_reach_lines.py (B2-lite C2); 212 + analysis_verdict_line.py (batch 1b C1a); 211 + buy_size.py (batch 1e C2); 210 + entry_rr_hold.py (batch 1e C1); 209 + scan_coverage.py (batch 2 C2c); 208 + group_cap_surfaces.py (ClusterWeightUncapped C2a); 207 + group_cap.py (ClusterWeightUncapped C1); 206 + leverage_decision_text.py (batch 1d); 205 + buy_decision.py (Option B C1a); 204 + yf_watch.py (YfBatchDropsTicker C3); 201 + macro_regime_inputs.py + cross_asset_view.py + factor_tilt_view.py (YfBatchDropsTicker C2); 200 + leading_sectors.py (YfBatchDropsTicker C1); 199 + llm_eval_monitor.py (LLM-1 Part B item 1 C1); 196 + owner_sectors.py + sector_coverage.py + industry_suggest.py (SectorSetInApp); 195 + cluster_watch.py (N1 C6); 192 + thesis_episode.py + thesis_review_status.py (N1 C2/C2b) + login_throttle.py (N1 C3); 191 + split_pre_start.py (M3a); 190 + exit_flicker_readout.py (ExitSignalFlicker C1); 189 + behind_close_guard.py (PremarketBehindPrevCloseGuard C2); 188 + report_day.py (#25 C4); 187 + report_window.py (#25 C2); 186 + track_record_edge.py (batch M1 C2); 185 + post_event_verdict.py (PostEventAuto C2); 184 + macro_playbook.py (PostEventAuto C1); 182 + macro_affected.py + rec_events_capture.py (B2 C2); 181 + news_card_text.py (B2 C1); 180 + split_basis.py (B3 C1); 179 + conditional_exit.py (B1 C1); 177 + fill_session.py + broker_orders.py (R7J C1a); 176 + split_row_notice.py (R7 C8); 175 + sell_trigger_prefill.py (R7 C7); 172 + unpriced_share.py (R7 C3) + debrief_unprompted.py + followed_signal.py (R7 C6); 170 + stop_proximity.py (R7 C1) + pullback_book.py (R7 C2); 169 + exit_signal_capture.py (R6 C1); 168 + beta_trim_size.py (R6 C3); 167 + manual_stop_split.py (R5 C9); 166 + split_detector.py (R5 C4); 165 + breach_retime.py (BreachTimingMemoAfterClose); 164 + stop_breach_timing.py (StopBreachNextOpenInSession); 163 + cron_fire_day.py (ThesisLaneKilledByDeploy); 162 + act_name_collapse.py (R4 C3); 161 + standing_trim_settle.py (R4 C2); 160 + home_currency.py (R3 CostOnlySig)


# ── app.py wiring (AST pins; conftest forbids parsing app.py directly) ─────

def _app():
    src = _APP.read_text(encoding="utf-8")
    tree = shared_tree(_APP)
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    return src, tree, parents


def _calls(tree, fn):
    return [n for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == fn and isinstance(n.func.value, ast.Name)
            and n.func.value.id == "pillar_ceiling"]


def _inside_try(node, parents):
    cur = node
    while cur in parents:
        par = parents[cur]
        if isinstance(par, ast.Try) and cur in par.body:
            return True
        cur = par
    return False


def _arg_src(src, call, i=0):
    return source_segment(src, call.args[i])


def test_app_wires_trend_cap_note_on_the_three_surfaces_and_every_call_is_guarded():
    src, tree, parents = _app()
    calls = _calls(tree, "trend_cap_note")
    args = sorted(_arg_src(src, c) for c in calls)
    assert args == ["_scx_rb", "_wl_data.get(_ticker)", "r"], args
    assert all(_inside_try(c, parents) for c in calls)


def test_app_analysis_note_sits_in_the_non_etf_block():
    src, tree, parents = _app()
    call = next(c for c in _calls(tree, "trend_cap_note") if _arg_src(src, c) == "r")
    cur, found = call, False
    while cur in parents:
        cur = parents[cur]
        if isinstance(cur, ast.If) and "_da_etf_ok" in (source_segment(src, cur.test) or "") \
                and source_segment(src, cur.test).strip().startswith("not _da_etf_ok"):
            found = True
            break
    assert found


def test_app_journal_buy_confirm_wires_off_plan_note_guarded():
    src, tree, parents = _app()
    calls = _calls(tree, "off_plan_buy_note")
    assert len(calls) == 1
    call = calls[0]
    assert _arg_src(src, call) == "_pb_ticker"
    kws = {k.arg: source_segment(src, k.value) for k in call.keywords}
    assert set(kws) == {"read_at_et_label", "trade_date"}
    assert " ".join(kws["trade_date"].split()) == (
        'wash_sale_note.trade_date_et(_pending_buy.get("traded_at")) or _today_et()')
    assert kws["read_at_et_label"] == "pillar_ceiling.read_label_for(_pb_bundle)"
    assert _inside_try(call, parents)
    # ONE source (the cached load_all 📈 Analysis uses): never Home's _grow_composites
    i = src.index("pillar_ceiling.off_plan_buy_note")
    window = src[i - 900:i]
    assert 'load_all(_pb_ticker, period="6mo")' in window
    assert "_grow_composites" not in window


def test_journal_followed_selectbox_default_is_untouched():
    src, tree, parents = _app()
    boxes = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "selectbox"
             and any(k.arg == "key" and isinstance(k.value, ast.Constant)
                     and k.value.value == "_tj_followed" for k in n.keywords)]
    assert len(boxes) == 1
    box = boxes[0]
    assert not any(k.arg in ("index", "value") for k in box.keywords)
    options = ast.literal_eval(box.args[1])
    assert options[0] == "— (skip)"
    # nothing in the new code assigns the discretionary option
    seg = src[src.index("pillar_ceiling.off_plan_buy_note") - 1800:
              src.index("pillar_ceiling.off_plan_buy_note") + 1200]
    assert "_tj_followed" not in seg and "discretionary" not in seg


def test_app_imports_pillar_ceiling_and_compares_nothing_itself():
    src, tree, parents = _app()
    assert "pillar_ceiling" in src
    for c in _calls(tree, "trend_cap_note") + _calls(tree, "off_plan_buy_note"):
        par = parents[c]
        assert not isinstance(par, ast.Compare)

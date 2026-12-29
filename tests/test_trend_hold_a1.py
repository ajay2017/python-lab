"""Entry holds, batch A1 (docs/plans/entry-holds-batch-a.md): the S&P 500 trend hold
(rule A of docs/plans/entry-regime-check.md, wired live; owner Q1-Q8 2026-11-29).

Covers the pure layer only: `trend_hold` (state, per-name hold, Grow Today final pass,
banner, failure line), `check_trend` + the binding order in `entry_check`, the Watchlist
card and G-37 / G-37g ledger rows, the budget input, the withdrawal of an open Enter Now
call, the readout's live-held calls, the import allowlists and the registry. app.py,
the cron and the redeploy check are pass 2 and are not pinned here. No network, no DB.
"""
from __future__ import annotations

import ast
import json
import pathlib
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import budget_view, entry_call_action as eca
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import enter_now_readout as eno
from stock_analyzer import gate_ledger, trend_hold as th
from stock_analyzer.gate_registry import GATE_IDS
from stock_analyzer.watchlist_advisor import build_watchlist_recommendation
from tests import test_grow_today_golden as golden
from tests.conftest import make_port_df
from tests.test_entry_hold_c4b import (
    _OPEN_READ, _PICK_LISTS, _PREOPEN_READ, _read, _scn,
)

pytestmark = pytest.mark.fast

ET = ZoneInfo("America/New_York")
UTC = timezone.utc
ROOT = pathlib.Path(__file__).resolve().parent.parent
TODAY = golden._TODAY                      # Thu 2026-10-15, a trading day


def _et(y, m, d, hh, mm, ss=0):
    return datetime(y, m, d, hh, mm, ss, tzinfo=ET)


def _result(as_of, label="falling", reason="below both averages", spx=True):
    """A `market_trend.compute_trend`-shaped result (only what entry_regime reads)."""
    indices = [{"symbol": "^IXIC", "label": "steady", "reason": "x"}]
    if spx:
        indices.insert(0, {"symbol": "^GSPC", "label": label, "reason": reason,
                           "confirm_k": 3})
    return {"as_of": as_of, "indices": indices, "sectors": [], "not_checked": []}


def _state(label, now=None, as_of=None):
    now = now or _et(2026, 11, 24, 10, 0)           # Tue: as-of Mon 11-23
    as_of = as_of or date(2026, 11, 23)
    return th.state_from(_result(as_of, label), now)


HOLD_S = _state("weakening")
HOLD_F = _state("falling")
CLEAR_S = _state("steady")
CLEAR_R = _state("rising")
UNKNOWN_S = th.state_from(None, _et(2026, 11, 24, 10, 0))


# ═════════════════════ state_from: the as-of mapping ══════════════════════════
@pytest.mark.parametrize("now,expected", [
    (_et(2026, 11, 14, 12, 0), date(2026, 11, 13)),    # Saturday
    (_et(2026, 11, 15, 12, 0), date(2026, 11, 13)),    # Sunday
    (_et(2026, 11, 16, 8, 0), date(2026, 11, 13)),     # Monday pre-open
    (_et(2026, 11, 16, 18, 0), date(2026, 11, 13)),    # Monday after the close
    (_et(2026, 11, 26, 10, 0), date(2026, 11, 25)),    # Thanksgiving Thursday
    (_et(2026, 11, 27, 10, 0), date(2026, 11, 25)),    # the Friday after
    (_et(2026, 11, 1, 12, 0), date(2026, 10, 30)),     # DST fall-back Sunday
    (_et(2026, 11, 2, 9, 45), date(2026, 10, 30)),     # DST fall-back Monday
    (_et(2026, 3, 9, 9, 29), date(2026, 3, 6)),        # DST spring-forward Monday
])
def test_state_from_reads_the_last_completed_session(now, expected):
    st = th.state_from(_result(expected, "falling"), now)
    assert st["state"] == "hold" and st["as_of"] == expected.isoformat()


def test_state_from_a_utc_aware_saturday_0230_clock_is_read_in_et():
    # 02:30 UTC Sat 11-14 is Fri 11-13 21:30 ET: "today" is still Fri, so the last
    # COMPLETED session is Thu 11-12 (the same rule market_trend.as_of_session pins).
    utc = datetime(2026, 11, 14, 2, 30, tzinfo=UTC)
    right = th.state_from(_result(date(2026, 11, 12), "falling"), utc)
    assert right["state"] == "hold" and right["as_of"] == "2026-11-12"
    # a result for Fri 11-13 is the wrong session for that clock: unknown, never clear
    wrong = th.state_from(_result(date(2026, 11, 13), "steady"), utc)
    assert wrong["state"] == "unknown"


def test_state_from_is_json_safe_strings_and_carries_the_rule_version():
    from stock_analyzer.constants import ENTRY_REGIME_RULE_VERSION
    st = HOLD_F
    assert json.loads(json.dumps(st)) == st
    assert set(st) == {"state", "as_of", "spx_label", "spx_reason", "rule_version",
                       "label_text", "close_text"}
    assert st["rule_version"] == ENTRY_REGIME_RULE_VERSION
    assert st["spx_label"] == "falling" and st["label_text"] == "Falling"
    assert st["close_text"] == "Mon Nov 23 close"
    assert st["spx_reason"] == "below both averages"


# ═════════════════════ labels -> hold / clear / unknown ═══════════════════════
@pytest.mark.parametrize("label,state", [
    ("weakening", "hold"), ("falling", "hold"),
    ("steady", "clear"), ("rising", "clear"),
])
def test_labels_map_to_hold_or_clear(label, state):
    assert _state(label)["state"] == state


def test_no_trend_result_is_unknown_never_clear():
    st = th.state_from(None, _et(2026, 11, 24, 10, 0))
    assert st["state"] == "unknown" and st["spx_label"] is None
    assert st["as_of"] == "2026-11-23"


def test_a_mismatched_as_of_is_unknown():
    st = th.state_from(_result(date(2026, 11, 20), "steady"), _et(2026, 11, 24, 10, 0))
    assert st["state"] == "unknown"


def test_a_result_with_no_sp500_label_is_unknown():
    assert th.state_from(_result(date(2026, 11, 23), spx=False),
                         _et(2026, 11, 24, 10, 0))["state"] == "unknown"
    assert _state(None)["state"] == "unknown"


def test_state_from_never_raises_on_a_bad_clock():
    st = th.state_from(_result(date(2026, 11, 23)), None)
    assert st["state"] == "unknown"


# ═════════════════════ entry_hold / check_trend ═══════════════════════════════
def test_entry_hold_shapes_per_state():
    h = th.entry_hold(HOLD_F)
    assert h["kind"] == "hold" and h["check"] == "trend" and h["gate_id"] is None
    assert h["clears_when"] == "on the first day after an S&P 500 close that reads Steady or Rising"
    assert h["gate_value"] is None and h["gate_threshold"] is None
    u = th.entry_hold(UNKNOWN_S)
    assert u["check"] == "trend_unread" and u["gate_id"] is None
    assert th.entry_hold(CLEAR_S) is None and th.entry_hold(CLEAR_R) is None
    assert th.entry_hold(None) is None                       # not wired


def test_wording_has_no_probability_money_or_markup():
    texts = []
    for st in (HOLD_S, HOLD_F, UNKNOWN_S):
        h = th.entry_hold(st)
        b = th.banner(st, ["AAA", "BBB"])
        g = th.grow_hold(st)
        texts += [h["reason"], h["clears_when"], b["title"], b["body"], g["banner"],
                  g["reason"], g["clears_when"], th.also_clause(st), th.also_clears(st)]
    for t in texts:
        assert "$" not in t and "**" not in t, t
        assert "%" not in t and "probab" not in t.lower() and "beat" not in t.lower(), t
    assert "Protect Mode" not in " ".join(texts)


def test_check_trend_none_is_not_wired_and_holds_nothing():
    assert ee.check_trend({}) is None
    assert ee.check_trend({"trend_state": None}) is None
    r = ee.entry_check(bundle={"asset_type": None}, tone_state={"available": True, "tone": "flat"},
                       macro_map={"sectors": set(), "reasons": {}})
    assert not [h for h in r["holds"] if str(h.get("check", "")).startswith("trend")]


def test_check_trend_clear_none():
    assert ee.check_trend({"trend_state": CLEAR_S}) is None


def test_check_trend_hold_takes_the_gate_id_from_the_context():
    h = ee.check_trend({"trend_state": HOLD_S, "gate_ids": {"trend": "G-37"}})
    assert h["check"] == "trend" and h["gate_id"] == "G-37"
    assert ee.check_trend({"trend_state": HOLD_S})["gate_id"] is None


def test_check_trend_unknown_is_an_abstention_with_no_gate_id():
    h = ee.check_trend({"trend_state": UNKNOWN_S, "gate_ids": {"trend": "G-37"}})
    assert h["check"] == "trend_unread" and h["gate_id"] is None
    assert "trend_unread" in ee._ABSTENTION_CHECKS
    assert "trend" not in ee._ABSTENTION_CHECKS


def test_check_trend_is_appended_last_to_the_default_checks():
    # B3 (entry timing C1) appended check_stretch after it and XcheckBuyHold C1 appended
    # check_price_dispute after that: the trend check is the last of the checks that existed
    # before the stretch leg
    # D1 C2: check_deterioration sits between the stretch and the dispute (one more index shift)
    assert ee.DEFAULT_CHECKS[-4] is ee.check_trend
    assert ee.DEFAULT_CHECKS[-3] is ee.check_stretch
    assert ee.DEFAULT_CHECKS[-2] is ee.check_deterioration
    assert ee.DEFAULT_CHECKS[-1] is ee.check_price_dispute
    assert ee.DEFAULT_CHECKS.index(ee.check_journal) < ee.DEFAULT_CHECKS.index(ee.check_trend)


_FLAT = {"tone": "flat", "sp500_pct": -0.1, "available": True, "source": "live", "as_of": None}
_BEAR = {"tone": "bear", "sp500_pct": -0.8, "available": True, "source": "home", "as_of": None}
_CLEAR_MAP = {"sectors": set(), "reasons": {}}
_MACRO_MAP = {"sectors": {"Technology"}, "reasons": {"Technology": "CPI (2026-10-19) — 3d away"}}


def _check(trend, tone=_FLAT, macro=_CLEAR_MAP, bundle=None, **kw):
    return ee.entry_check(bundle=bundle if bundle is not None else {"asset_type": None},
                          tone_state=tone, sector="Technology", macro_map=macro,
                          news={"compound": 0.1, "n": 3, "headline": "fine"},
                          gate_ids={"tone": "G-29", "macro": "G-28", "trend": "G-37"},
                          trend_state=trend, **kw)


def test_ordering_bear_plus_trend_binds_the_tone_not_the_trend():
    r = _check(HOLD_S, tone=_BEAR)
    assert [h["check"] for h in r["holds"]] == ["tone", "trend"]
    assert r["binding"]["check"] == "tone" and r["binding"]["gate_id"] == "G-29"


def test_ordering_macro_plus_trend_binds_the_macro():
    r = _check(HOLD_S, macro=_MACRO_MAP)
    assert r["binding"]["check"] == "macro" and r["binding"]["gate_id"] == "G-28"
    assert [h["check"] for h in r["holds"]] == ["macro", "trend"]


def test_ordering_trend_alone_binds_with_g37():
    r = _check(HOLD_S)
    assert [h["check"] for h in r["holds"]] == ["trend"]
    assert r["binding"]["check"] == "trend" and r["binding"]["gate_id"] == "G-37"
    assert r["eligible"] is False


def test_ordering_trend_binds_over_an_earnings_abstention():
    b = {"asset_type": None, "earnings_resolved": {"state": "failed", "reason": "no provider"}}
    r = _check(HOLD_S, bundle=b)
    assert {h["check"] for h in r["holds"]} == {"earnings_unknown", "trend"}
    assert r["binding"]["check"] == "trend"


def test_ordering_an_unread_trend_never_binds_over_a_policy_hold():
    r = _check(UNKNOWN_S, tone=_BEAR)
    assert r["binding"]["check"] == "tone"
    r2 = _check(UNKNOWN_S)
    assert r2["binding"]["check"] == "trend_unread"


def test_clear_and_not_wired_leave_a_clean_name_eligible():
    assert _check(CLEAR_S)["eligible"] is True
    assert _check(None)["eligible"] is True


# ═════════════════════ run / ticker context, banner, footer, Analysis ═════════
def test_run_and_ticker_ctx_carry_the_trend_state():
    rc = ee.watchlist_run_ctx(_FLAT, [], date(2026, 11, 24), _et(2026, 11, 24, 10, 0),
                              trend_state=HOLD_S)
    assert rc["trend_state"] is HOLD_S
    tc = ee.watchlist_ticker_ctx(rc, sector="Technology", classified=True, news_items=[])
    assert tc["trend_state"] is HOLD_S
    plain = ee.watchlist_run_ctx(_FLAT, [], date(2026, 11, 24), _et(2026, 11, 24, 10, 0))
    assert plain["trend_state"] is None


def test_held_labels_name_the_trend_hold():
    assert ee.HELD_KIND_LABELS["trend"] == "market trend"
    assert ee.HELD_KIND_LABELS["trend_unread"] == "market trend couldn't be read"
    assert ee.held_label({"hold_kind": "trend"}) == "Held: market trend"


def _held_card(tk, *checks):
    return {"ticker": tk, "action": "ENTRY_HELD",
            "holds": [{"check": c} for c in checks]}


def test_watchlist_banner_trend_block():
    recs = [_held_card("AAA", "trend"), _held_card("BBB", "trend"),
            _held_card("CCC", "trend", "earnings_unknown"), _held_card("DDD", "tone")]
    b = ee.watchlist_banner(_FLAT, _CLEAR_MAP, recs, trend_state=HOLD_F)
    assert b["trend"]["title"].startswith("📉 Trend hold — S&P 500 is Falling")
    assert "2 names would otherwise be Ready: AAA, BBB." in b["trend"]["body"]
    assert "CCC" not in b["trend"]["body"]
    assert b["protect"] is None


def test_watchlist_banner_trend_block_absent_when_clear_or_not_wired():
    assert ee.watchlist_banner(_FLAT, _CLEAR_MAP, [], trend_state=CLEAR_S)["trend"] is None
    assert ee.watchlist_banner(_FLAT, _CLEAR_MAP, [])["trend"] is None


def test_watchlist_banner_unread_trend_names_the_union_once():
    recs = [_held_card("AAA", "trend_unread"), _held_card("BBB", "tone_unread", "trend_unread")]
    b = ee.watchlist_banner({"available": False}, _CLEAR_MAP, recs, trend_state=UNKNOWN_S)
    assert "BBB" in b["unread"]["body"]                 # the tone-unread block lists the union
    assert b["trend"] is not None and "Ready:" not in b["trend"]["body"]
    only = ee.watchlist_banner(_FLAT, _CLEAR_MAP, recs[:1], trend_state=UNKNOWN_S)
    assert "AAA" in only["trend"]["body"]


def test_email_footer_lines_for_hold_unread_and_clear():
    base = {"tone_state": {"tone": "flat", "sp500_pct": -0.2, "available": True,
                           "as_of": datetime(2026, 11, 24, 9, 45)},
            "macro_available": True}
    n0 = len(ee.email_footer_lines(base))
    assert len(ee.email_footer_lines({**base, "trend_state": None})) == n0
    hold = ee.email_footer_lines({**base, "trend_state": HOLD_S})
    assert len(hold) == n0 + 1 and "Weakening" in hold[-1] and "no name is listed" in hold[-1]
    unread = ee.email_footer_lines({**base, "trend_state": UNKNOWN_S})
    assert len(unread) == n0 + 1 and "couldn't be read" in unread[-1]
    clear = ee.email_footer_lines({**base, "trend_state": CLEAR_S})
    assert len(clear) == n0 + 1 and "Steady" in clear[-1] and "no name is listed" not in clear[-1]
    for line in hold + unread + clear:
        assert "$" not in line and "**" not in line


def _calm_bundle(end):
    """B3 (entry timing C1): a bundle whose price stretch is ~0, so the wired stretch check clears
    (a bundle with no `df` is held as `stretch_unread`, by design)."""
    idx = pd.bdate_range(end=end, periods=60)
    df = pd.DataFrame({"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0}, index=idx)
    return {"asset_type": None, "current_price": 100.0, "df": df}


def _analysis(trend, held=False, label="Buy"):
    return ee.analysis_entry_decision(
        bundle=_calm_bundle(date(2026, 11, 23)), basis="equity", label=label, held=held,
        run_ctx=ee.watchlist_run_ctx(_FLAT, [], date(2026, 11, 24), _et(2026, 11, 24, 10, 0),
                                     trend_state=trend),
        sector="Technology", classified=True, news_items=[], earnings=None,
        today=date(2026, 11, 24), ticker="AAA")


def test_analysis_not_held_buy_is_withheld_on_a_trend_hold():
    d = _analysis(HOLD_S)
    assert d["offer_size"] is False and d["hold"]["check"] == "trend"
    assert ee.analysis_shares_label(d) == "— (on hold: market trend)"
    banner = ee.analysis_hold_banner(d, tone_state=_FLAT, trend_state=HOLD_S)
    assert banner["title"].startswith("Not an entry today — held: ")
    assert "Clears when: on the first day after an S&P 500 close" in banner["body"]
    assert "Mon Nov 23 close" in banner["source"]
    tiles = {t["label"]: t for t in ee.analysis_gate_tiles(d, trend_state=HOLD_S)}
    assert tiles["Market trend"]["state"] is False


def test_analysis_unread_trend_withholds_too():
    d = _analysis(UNKNOWN_S)
    assert d["offer_size"] is False and d["hold"]["check"] == "trend_unread"
    assert ee.analysis_shares_label(d) == "— (on hold: market trend couldn't be read)"


def test_analysis_clear_and_unwired_offer_the_size():
    assert _analysis(CLEAR_S)["offer_size"] is True
    assert _analysis(None)["offer_size"] is True
    d = _analysis(CLEAR_S)
    tiles = {t["label"]: t for t in ee.analysis_gate_tiles(d, trend_state=CLEAR_S)}
    assert tiles["Market trend"]["state"] is True
    assert "Market trend" not in {t["label"] for t in ee.analysis_gate_tiles(d)}


def test_analysis_held_buy_add_size_is_withheld_on_a_trend_hold_q3():
    d = _analysis(HOLD_S, held=True)
    assert d["offer_size"] is False and d["entry_checked"] is False
    assert d["hold"]["check"] == "trend" and d["trend_held"] is True
    assert d["reason_if_no_size"] == d["hold"]["reason"]
    banner = ee.analysis_hold_banner(d, trend_state=HOLD_S)
    assert banner is not None and "held" in banner["title"]
    # unknown withholds the add too (fail closed); clear / not wired do not
    assert _analysis(UNKNOWN_S, held=True)["offer_size"] is False
    assert _analysis(CLEAR_S, held=True)["offer_size"] is True
    assert _analysis(None, held=True)["offer_size"] is True


def test_analysis_entry_hold_trend_hold_param_only_touches_a_held_buy():
    hold = th.entry_hold(HOLD_S)
    base = dict(basis="equity", label="Buy", held=True)
    assert ee.analysis_entry_hold(**base, trend_hold=hold)["offer_size"] is False
    assert ee.analysis_entry_hold(**base)["offer_size"] is True
    sell = ee.analysis_entry_hold(basis="equity", label="Sell", held=True, trend_hold=hold)
    assert sell["offer_size"] is False and sell["reason_if_no_size"] == "no size on a Sell verdict"


# ═════════════════════ Watchlist card + ledger ════════════════════════════════
def _data(**ov):
    d = {"total": 70.0, "rec": {"label": "Buy"}, "current_price": 100.0,
         "entry_lo": 95.0, "entry_hi": 100.0, "stop": 90.0,
         "targets": {"base": 130.0}, "earnings": None}
    d.update(ov)
    return d


def _ctx(**ov):
    c = {"tone_state": _FLAT, "macro_map": _CLEAR_MAP, "sector": "Technology",
         "news": {"compound": 0.1, "n": 3, "headline": "fine"}, "trend_state": HOLD_S}
    c.update(ov)
    return c


def _rec(ctx=None, data=None):
    return build_watchlist_recommendation("XYZ", data or _data(), entry_ctx=ctx or _ctx())


def test_card_trend_alone_is_held_with_the_g37_kind():
    r = _rec()
    assert r["action"] == "ENTRY_HELD" and r["hold_kind"] == "trend"
    assert r["suppression_kind"] == "entry_trend"
    assert "size" not in r and "shares" not in r
    rows = gate_ledger.build_watchlist_suppression_rows([r], rec_date=date(2026, 11, 24), source="app")
    assert [x["gate_id"] for x in rows] == ["G-37"]
    assert rows[0]["lane"] == "downgrade" and rows[0]["counterfactual"] is True
    assert rows[0]["tone"] is None and rows[0]["price_at_suppress"] == 100.0


def test_card_unknown_trend_is_an_abstention_with_no_row():
    r = _rec(_ctx(trend_state=UNKNOWN_S))
    assert r["action"] == "ENTRY_HELD" and r["hold_kind"] == "trend_unread"
    assert r["suppression_kind"] is None
    assert gate_ledger.build_watchlist_suppression_rows(
        [r], rec_date=date(2026, 11, 24), source="app") == []


def test_card_bear_plus_trend_writes_g29_only():
    r = _rec(_ctx(tone_state=_BEAR))
    assert r["hold_kind"] == "tone" and r["suppression_kind"] == "entry_tone"
    rows = gate_ledger.build_watchlist_suppression_rows([r], rec_date=date(2026, 11, 24), source="app")
    assert [x["gate_id"] for x in rows] == ["G-29"]


def test_card_macro_plus_trend_writes_g28_only():
    r = _rec(_ctx(macro_map=_MACRO_MAP))
    assert r["hold_kind"] == "macro" and r["suppression_kind"] == "entry_macro"
    rows = gate_ledger.build_watchlist_suppression_rows([r], rec_date=date(2026, 11, 24), source="app")
    assert [x["gate_id"] for x in rows] == ["G-28"]


def test_card_trend_plus_earnings_unknown_binds_trend_but_writes_no_g37_row():
    d = _data(earnings_resolved={"state": "failed", "reason": "no provider"})
    r = _rec(data=d)
    assert r["hold_kind"] == "trend"
    assert {h["check"] for h in r["holds"]} == {"trend", "earnings_unknown"}
    assert r["suppression_kind"] is None                       # not the sole hold
    assert gate_ledger.build_watchlist_suppression_rows(
        [r], rec_date=date(2026, 11, 24), source="app") == []


def test_card_trend_plus_negative_news_binds_the_news_and_writes_no_row():
    r = _rec(_ctx(news={"compound": -0.6, "n": 3, "headline": "bad"}))
    assert r["hold_kind"] == "news" and r["suppression_kind"] is None


def test_a_held_ticker_still_gets_its_g37_row():
    r = _rec()
    rows = gate_ledger.build_watchlist_suppression_rows(
        [r], rec_date=date(2026, 11, 24), source="app", held_tickers={"XYZ"})
    assert [x["gate_id"] for x in rows] == ["G-37"]
    # control: a G-29 row for the same held name is still dropped
    t = _rec(_ctx(tone_state=_BEAR))
    assert gate_ledger.build_watchlist_suppression_rows(
        [t], rec_date=date(2026, 11, 24), source="app", held_tickers={"XYZ"}) == []
    assert "entry_trend" not in gate_ledger._ENTRY_HOLD_KINDS


def test_card_clear_and_not_wired_stay_enter_now():
    assert _rec(_ctx(trend_state=CLEAR_S))["action"] == "ENTER_NOW"
    assert _rec(_ctx(trend_state=None))["action"] == "ENTER_NOW"
    legacy = {k: v for k, v in _ctx().items() if k != "trend_state"}
    assert _rec(legacy)["action"] == "ENTER_NOW"


def test_g37_label_is_market_trend():
    assert gate_ledger.WATCHLIST_HOLD_LABELS["G-37"] == "market trend"


# ── the pre-open guard ───────────────────────────────────────────────────────
def _g37_rows(now_et, rec_date=date(2026, 11, 24), cards=None):
    cards = cards if cards is not None else [_rec()]
    return gate_ledger.build_watchlist_suppression_rows(
        cards, rec_date=rec_date, source="app", now_et=now_et)


def test_preopen_0929_drops_the_g37_row_and_0930_keeps_it():
    assert _g37_rows(_et(2026, 11, 24, 9, 29, 59)) == []
    assert _g37_rows(_et(2026, 11, 24, 8, 0)) == []
    assert len(_g37_rows(_et(2026, 11, 24, 9, 30))) == 1
    assert len(_g37_rows(_et(2026, 11, 24, 9, 45))) == 1
    assert len(_g37_rows(_et(2026, 11, 24, 20, 0))) == 1


def test_preopen_guard_drops_g28_and_g29_too_and_0930_keeps_them():
    # R3 ReadoutDefsTidy (1), owner Q3 2026-12-05: a pre-open app visit writes no
    # ledger row of ANY kind (it built its cards from the prior session's data).
    for ctx, gid in ((_ctx(tone_state=_BEAR), "G-29"), (_ctx(macro_map=_MACRO_MAP), "G-28")):
        assert _g37_rows(_et(2026, 11, 24, 8, 0), cards=[_rec(ctx)]) == []
        rows = _g37_rows(_et(2026, 11, 24, 9, 30), cards=[_rec(ctx)])
        assert [r["gate_id"] for r in rows] == [gid]


def test_preopen_guard_none_keeps_todays_behaviour_and_weekends_holidays_are_unchanged():
    assert len(_g37_rows(None)) == 1
    for when in (_et(2026, 11, 22, 7, 0), _et(2026, 11, 26, 7, 0)):    # Sunday, Thanksgiving
        assert len(_g37_rows(when, rec_date=when.date())) == 1
    assert _g37_rows(_et(2026, 11, 27, 9, 29), rec_date=date(2026, 11, 27)) == []   # half day
    assert len(_g37_rows(_et(2026, 11, 27, 9, 30), rec_date=date(2026, 11, 27))) == 1
    assert _g37_rows(_et(2026, 3, 9, 9, 29), rec_date=date(2026, 3, 9)) == []        # DST Monday
    assert len(_g37_rows(_et(2026, 3, 9, 9, 30), rec_date=date(2026, 3, 9))) == 1


def test_preopen_guard_reads_a_utc_clock_in_et_and_rejects_a_naive_one():
    assert _g37_rows(datetime(2026, 11, 24, 13, 29, tzinfo=UTC)) == []        # 08:29 EST
    assert len(_g37_rows(datetime(2026, 11, 24, 14, 30, tzinfo=UTC))) == 1    # 09:30 EST
    with pytest.raises(ValueError):
        _g37_rows(datetime(2026, 11, 24, 10, 0))


def test_g37_withdraws_a_prior_open_enter_now_call():
    assert "downgrade" in eca.WITHDRAWAL_LANES
    (row,) = _g37_rows(_et(2026, 11, 24, 10, 30))
    supp = {**row, "suppressed_at": "2026-11-24T15:30:00+00:00"}
    call = {"id": 1, "ticker": "XYZ", "rec_date": "2026-11-24", "rec_type": "enter_now",
            "surfaced_at": "2026-11-24T14:45:00+00:00", "already_held": False,
            "price_at_surface": 100.0}
    res = eca.classify_call(call, __import__("pandas").DataFrame(
        columns=["id", "ticker", "action", "traded_at", "trigger_type", "notes",
                 "broker_txn_id", "shares", "price"]),
        cutoff=date(2026, 12, 4), suppressions=[supp])
    assert res["status"] == "withdrawn"


# ═════════════════════ registry ═══════════════════════════════════════════════
def test_registry_has_g37_and_g37g_with_distinct_labels():
    assert "G-37" in GATE_IDS and "G-37g" in GATE_IDS
    assert GATE_IDS["G-37"] != GATE_IDS["G-37g"]
    assert "trend" in GATE_IDS["G-37"].lower() and "trend" in GATE_IDS["G-37g"].lower()
    assert "Watchlist" in GATE_IDS["G-37"] and "Grow Today" in GATE_IDS["G-37g"]


def test_every_gate_id_literal_in_the_new_code_is_registered():
    import re
    for name in ("trend_hold.py", "gate_ledger.py", "entry_eligibility.py",
                 "watchlist_advisor.py", "daily_briefing.py"):
        text = (ROOT / "stock_analyzer" / name).read_text(encoding="utf-8")
        for gid in set(re.findall(r"""["'](G-\d+[a-z]?)["']""", text)):
            assert gid in GATE_IDS, (name, gid)


# ═════════════════════ Grow Today final pass ══════════════════════════════════
def _run(s, ctx, **kw):
    from unittest import mock
    from stock_analyzer import daily_briefing

    port_df = make_port_df(s["port_rows"]) if s["port_rows"] else None
    scanner = golden._scanner_df(s["rows"]) if s["rows"] else None

    class _Clk(golden._FixedDT):
        _h, _m = s["clock"]

    with mock.patch.object(daily_briefing, "_dt", _Clk):
        return daily_briefing._grow_today(
            port_df, scanner, s["news"], s["held_data"], TODAY, 100_000.0, ctx,
            act_today=s["act_today"], review_list=s["review_list"],
            composites=s["composites"], earnings_lookup=s["earnings"],
            macro_events=s["macro"], movers=s["movers"], etf_candidates=s["etf"], **kw)


def _grow(tone_ctx=None):
    return _run(_scn(), tone_ctx or _read(_OPEN_READ))


_NEW_KEYS = ("trend_hold", "trend_read", "trend_held_picks", "trend_held_adds",
             "trend_held_other", "trend_held_pick_cards", "trend_held_add_cards")


def test_apply_to_grow_none_changes_nothing_but_adds_the_keys():
    g = _grow()
    out = th.apply_to_grow(g, None)
    assert out["trend_hold"] is None and out["trend_read"] is None
    for k in ("trend_held_picks", "trend_held_adds", "trend_held_other"):
        assert out[k] == []
    assert {k: v for k, v in out.items() if k not in _NEW_KEYS} == g
    assert out["entry_hold"] is None and out["new_picks"] and out["add_positions"]


def test_apply_to_grow_clear_adds_the_caption_and_moves_nothing():
    g = _grow()
    out = th.apply_to_grow(g, CLEAR_S)
    assert out["trend_hold"] is None
    assert out["trend_read"].startswith("Market trend: S&P 500 reads Steady")
    assert "Mon Nov 23 close" in out["trend_read"] and "$" not in out["trend_read"]
    assert {k: v for k, v in out.items() if k not in _NEW_KEYS} == g


def test_apply_to_grow_never_mutates_its_input():
    import copy
    g = _grow()
    snap = copy.deepcopy(g)
    for st in (None, CLEAR_S, HOLD_S, UNKNOWN_S):
        th.apply_to_grow(g, st)
        assert g == snap
    assert "trend_hold" not in g


def test_apply_to_grow_non_dict_comes_back_as_given():
    assert th.apply_to_grow(None, HOLD_S) is None          # offline stays offline


def test_full_evaluation_day_hold_moves_picks_adds_and_etf_with_sizing_stripped():
    g = _grow()
    picks = [p["ticker"] for p in g["new_picks"]]
    adds = [a["ticker"] for a in g["add_positions"]]
    assert picks and adds and any(p.get("asset_type") == "etf" for p in g["new_picks"])
    out = th.apply_to_grow(g, HOLD_S)
    assert out["new_picks"] == [] and out["add_positions"] == []
    assert out["overflow_picks"] == [] and out["flat_day_held"] == []
    assert [i["ticker"] for i in out["trend_held_picks"]] == picks
    assert [i["ticker"] for i in out["trend_held_adds"]] == adds
    eh = out["entry_hold"]
    assert eh["check"] == "trend" and set(eh) == {"check", "reason", "clears_when", "banner", "session"}
    assert json.loads(json.dumps(eh)) == eh
    for i in out["trend_held_picks"] + out["trend_held_adds"]:
        assert i["gate_id"] == "G-37g" and i["counterfactual"] is True
        assert i["gate_value"] is None and i["gate_threshold"] is None
        assert "sizing" not in i and "shares" not in i
        assert i["reason"] and i["clears_when"]
        for k in ("price", "composite_score", "momentum_score", "sector", "asset_type"):
            assert k in i
    etf = next(i for i in out["trend_held_picks"] if i["asset_type"] == "etf")
    assert etf["momentum_score"] is None
    assert out["trend_hold"]["state"] == "hold" and out["trend_read"] is None


def test_full_evaluation_day_overflow_and_flat_day_move_to_other_unledgered():
    g = _grow()
    assert g["overflow_picks"], "scenario must have a pacing overflow"
    out = th.apply_to_grow(g, HOLD_S)
    other = {i["ticker"] for i in out["trend_held_other"]}
    assert {i["ticker"] for i in g["overflow_picks"]} <= other
    rows = gate_ledger.build_suppression_rows(out, rec_date=TODAY, source="app",
                                              tone="bull", sp500_pct=0.8)
    assert not other & {r["ticker"] for r in rows if r["gate_id"] == "G-37g"}


def test_hold_day_ledgers_one_g37g_row_per_would_be_call_with_lanes():
    g = _grow()
    out = th.apply_to_grow(g, HOLD_S)
    rows = gate_ledger.build_suppression_rows(out, rec_date=TODAY, source="app",
                                              tone="bull", sp500_pct=0.8)
    g37 = [r for r in rows if r["gate_id"] == "G-37g"]
    picks = {i["ticker"] for i in out["trend_held_picks"]}
    adds = {i["ticker"] for i in out["trend_held_adds"]}
    assert {r["ticker"] for r in g37 if r["lane"] == "new_pick"} == picks
    assert {r["ticker"] for r in g37 if r["lane"] == "add_winner"} == adds
    assert all(r["counterfactual"] is True for r in g37)
    # the other buckets still ledger on a full-evaluation day (they ran)
    assert len(rows) >= len(g37)


def test_build_suppression_rows_is_non_empty_for_a_trend_entry_hold():
    out = th.apply_to_grow(_grow(), HOLD_S)
    assert isinstance(out["entry_hold"], dict)
    assert gate_ledger.build_suppression_rows(out, rec_date=TODAY, source="app",
                                              tone="bull", sp500_pct=0.8)
    # control: any other entry_hold still returns []
    held = _run(_scn(), _read(_OPEN_READ, tone_available=False))
    assert gate_ledger.build_suppression_rows(held, rec_date=TODAY, source="app",
                                              tone="bull", sp500_pct=0.8) == []


def test_unknown_trend_moves_the_same_but_writes_no_g37g_row():
    out = th.apply_to_grow(_grow(), UNKNOWN_S)
    assert out["entry_hold"]["check"] == "trend_unread"
    assert out["new_picks"] == [] and out["add_positions"] == []
    assert out["trend_held_picks"] and out["trend_held_adds"]
    assert all(i["gate_id"] is None for i in out["trend_held_picks"] + out["trend_held_adds"])
    rows = gate_ledger.build_suppression_rows(out, rec_date=TODAY, source="app",
                                              tone="bull", sp500_pct=0.8)
    assert not [r for r in rows if r["gate_id"] == "G-37g"]


def test_budget_candidates_see_no_held_item():
    out = th.apply_to_grow(_grow(), HOLD_S)
    assert budget_view.collect_candidates(out) == []
    assert budget_view.collect_candidates(_grow())          # control: the picks were there


def test_early_return_day_with_an_entry_hold_moves_nothing_and_appends_the_clause():
    g = _run(_scn(), _read(_PREOPEN_READ), )              # tone_not_today hold (pre-open)
    base = g["entry_hold"]
    assert base["check"] == "tone_not_today"
    out = th.apply_to_grow(g, HOLD_S)
    assert out["entry_hold"]["check"] == "tone_not_today"
    assert out["entry_hold"] is not g["entry_hold"]        # a copy
    assert out["entry_hold"]["banner"].startswith(base["banner"])
    assert out["entry_hold"]["banner"] != base["banner"]
    assert "Weakening" in out["entry_hold"]["banner"]
    assert out["entry_hold"]["clears_when"].startswith(base["clears_when"])
    assert out["entry_hold"]["clears_when"] != base["clears_when"]
    assert out["trend_hold"]["state"] == "hold"
    for k in _PICK_LISTS:
        assert out[k] == [] and out[k] == g[k]
    assert out["trend_held_picks"] == [] and out["trend_held_adds"] == []
    assert base["banner"] == g["entry_hold"]["banner"]     # input untouched
    assert gate_ledger.build_suppression_rows(out, rec_date=TODAY, source="app",
                                              tone="bull", sp500_pct=0.8) == []


def test_early_return_day_does_not_promise_a_return_after_the_open():
    g = _run(_scn(), _read(_PREOPEN_READ))
    out = th.apply_to_grow(g, HOLD_F)
    clause = th.also_clause(HOLD_F)
    assert clause in out["entry_hold"]["banner"]
    assert "after the open" not in clause.lower() and "at the open" not in clause.lower()
    assert "Steady or Rising" in clause


def test_early_return_day_with_an_unknown_trend_says_it_couldnt_be_read():
    g = _run(_scn(), _read(_PREOPEN_READ))
    out = th.apply_to_grow(g, UNKNOWN_S)
    assert "couldn't be read" in out["entry_hold"]["banner"]
    assert out["trend_hold"]["state"] == "unknown"


def test_macro_unread_early_return_also_gets_the_clause():
    g = _run(_scn(), _read(_OPEN_READ), macro_unread=True)
    assert g["entry_hold"]["check"] == "macro_unread"
    out = th.apply_to_grow(g, HOLD_S)
    assert out["entry_hold"]["check"] == "macro_unread"
    assert th.also_clause(HOLD_S) in out["entry_hold"]["banner"]


def test_bear_day_stays_one_g23_row_and_no_g37g():
    g = _run(_scn(), _read(_OPEN_READ, tone="bear", sp500_pct=-2.0))
    out = th.apply_to_grow(g, HOLD_S)
    assert out["entry_hold"] is None and out["tone"] == "bear" and out["message"]
    assert out["trend_hold"]["state"] == "hold"
    assert out["trend_held_picks"] == [] and out["trend_held_adds"] == []
    rows = gate_ledger.build_suppression_rows(out, rec_date=TODAY, source="app",
                                              tone="bear", sp500_pct=-2.0)
    assert [r["gate_id"] for r in rows] == ["G-23"]


def test_keys_are_always_present_whatever_the_state():
    g = _grow()
    for st in (None, CLEAR_S, HOLD_S, UNKNOWN_S):
        out = th.apply_to_grow(g, st)
        for k in _NEW_KEYS:
            assert k in out, (st, k)


def test_grow_hold_banner_and_clears_text():
    h = th.grow_hold(HOLD_F)
    assert h["banner"].startswith("📉 Trend hold — S&P 500 is Falling (as of Mon Nov 23 close)")
    assert "Clears on the first day after an S&P 500 close that reads Steady or Rising." in h["banner"]
    assert th.grow_hold(CLEAR_S) is None and th.grow_hold(None) is None
    u = th.grow_hold(UNKNOWN_S)
    assert u["check"] == "trend_unread" and "re-checked within a few minutes when you open this page" in u["banner"]


def test_banner_titles_bodies_and_name_counts():
    b = th.banner(HOLD_S, ["AAA"])
    assert b["title"] == "📉 Trend hold — S&P 500 is Weakening (as of Mon Nov 23 close)"
    assert b["body"].startswith("New entries are held while the S&P 500's trend label is "
                                "Weakening or Falling (below both averages). 1 name would "
                                "otherwise be Ready: AAA.")
    assert b["body"].endswith("Clears on the first day after an S&P 500 close that reads "
                              "Steady or Rising.")
    none = th.banner(HOLD_S, [])
    assert "would otherwise be Ready" not in none["body"]
    u = th.banner(UNKNOWN_S, ["AAA", "BBB"])
    assert u["title"] == "Market trend couldn't be read — new entries held"
    assert "2 names would otherwise be Ready: AAA, BBB." in u["body"]
    assert u["body"].endswith("Clears when the S&P 500 trend can be read — re-checked "
                              "within a few minutes when you open this page.")
    assert th.banner(CLEAR_S, ["AAA"]) is None and th.banner(None, ["AAA"]) is None


# ── signature / failure line ─────────────────────────────────────────────────
def test_signature_changes_on_a_trend_flip_and_a_session_change():
    sigs = {th.signature(s) for s in (HOLD_S, HOLD_F, CLEAR_S, UNKNOWN_S, None)}
    assert len(sigs) == 5
    assert th.signature(HOLD_S) == ("2026-11-23", "hold", "weakening")
    assert th.signature(_state("weakening", now=_et(2026, 11, 25, 10, 0),
                               as_of=date(2026, 11, 24))) != th.signature(HOLD_S)
    json.dumps(th.signature(HOLD_S))


def test_failure_line_only_for_unknown():
    assert th.failure_line({"diag": {"trend_hold": UNKNOWN_S}}).startswith("trend_unread:")
    assert th.failure_line({"diag": {"trend_hold": HOLD_S}}) is None
    assert th.failure_line({"diag": {"trend_hold": CLEAR_S}}) is None
    assert th.failure_line({"diag": {}}) is None
    assert th.failure_line(None) is None
    assert th.failure_line({"diag": {"trend_hold": None}}) is None
    assert th.failure_line({"diag": {}}, entry_run={"trend_state": UNKNOWN_S}) is not None
    assert th.failure_line({"diag": {}}, entry_run={"trend_state": HOLD_S}) is None
    assert th.failure_line("junk", entry_run="junk") is None


# ═════════════════════ build_daily_briefing wiring ════════════════════════════
def _build(trend_state="absent", **kw):
    from unittest import mock
    from stock_analyzer import daily_briefing
    from tests._chart_frames import with_clear_charts
    # D1 C3: on a clear-trend day the own-chart gate reads each candidate's chart, and an unreadable
    # one is held, so the scenario's candidates carry a readable (clear) chart. Re-pinned with intent.
    s = with_clear_charts(_scn())
    port_df = make_port_df(s["port_rows"])
    scanner = golden._scanner_df(s["rows"]) if s["rows"] else None

    class _Clk(golden._FixedDT):
        _h, _m = s["clock"]

    args = {} if trend_state == "absent" else {"trend_state": trend_state}
    with mock.patch.object(daily_briefing, "_dt", _Clk):
        return daily_briefing.build_daily_briefing(
            port_df=port_df, alert_list=[], risk_recs=[], news_items=s["news"],
            macro_events=[], held_data=s["held_data"], scanner_results=scanner,
            portfolio_value=100_000.0, today=TODAY, market_context=_read(_OPEN_READ),
            grow_composites=s["composites"], movers=s["movers"],
            etf_candidates=s["etf"], **args, **kw)


def test_build_default_is_not_wired_and_holds_nothing():
    g = _build()["grow_today"]
    assert g["entry_hold"] is None and g["new_picks"] and g["trend_hold"] is None


def test_build_with_a_hold_state_holds_the_day_after_a_full_evaluation():
    out = _build(HOLD_S)
    g = out["grow_today"]
    assert g["entry_hold"]["check"] == "trend" and g["new_picks"] == []
    assert g["trend_held_picks"] and g["trend_held_adds"]
    clean = _build(CLEAR_S)
    assert clean["grow_today"]["entry_hold"] is None and clean["grow_today"]["new_picks"]
    assert out["act_today"] == clean["act_today"] and out["review_list"] == clean["review_list"]


def test_build_passes_the_final_pass_through_apply_to_grow_after_grow_today():
    import inspect
    from stock_analyzer import daily_briefing
    src = inspect.getsource(daily_briefing.build_daily_briefing)
    assert inspect.signature(daily_briefing.build_daily_briefing).parameters[
        "trend_state"].default is None
    assert inspect.signature(daily_briefing.build_daily_briefing).parameters[
        "corr_gate_wired"].default is False
    assert src.index("_grow_today(") < src.index("trend_hold.apply_to_grow(grow, trend_state, add_prices=_held_prices)")


# ═════════════════════ readout: live-held calls ═══════════════════════════════
def _gs(ticker, gate="G-37", lane="downgrade", rec_date="2026-12-02", price=50.0, **kw):
    r = {"id": 1, "ticker": ticker, "gate_id": gate, "lane": lane, "rec_date": rec_date,
         "price_at_suppress": price, "counterfactual": True, "composite_score": 70.0,
         "sector": "Technology", "source": "app", "suppressed_at": "2026-12-02T15:00:00+00:00"}
    r.update(kw)
    return r


def test_ledger_held_calls_maps_g37_and_g37g_new_pick_only():
    calls = eno.ledger_held_calls([
        _gs("AAA"),
        _gs("BBB", gate="G-37g", lane="new_pick"),
        _gs("CCC", gate="G-37g", lane="add_winner"),       # an add: not a call
        _gs("DDD", gate="G-29"),                           # another gate
    ])
    got = {c["ticker"]: c for c in calls}
    assert set(got) == {"AAA", "BBB"}
    assert got["AAA"]["rec_type"] == "enter_now" and got["BBB"]["rec_type"] == "new_pick"
    for c in calls:
        assert c["held_live"] is True and c["already_held"] == "unknown"
        assert c["rec_date"] == date(2026, 12, 2)
        assert c["price_at_surface"] == 50.0 and c["composite_score"] == 70.0


def test_ledger_held_calls_none_and_junk_are_empty():
    assert eno.ledger_held_calls(None) == []
    assert eno.ledger_held_calls([]) == []
    assert eno.ledger_held_calls(["junk", None, {"gate_id": "G-37"}]) == []


def test_ledger_held_calls_reads_the_hold_date_in_et():
    # 02:00 UTC on 12-03 is 21:00 ET on 12-02: the hold's ET date is 12-02
    c = eno.ledger_held_calls([_gs("AAA", rec_date="2026-12-02",
                                   suppressed_at="2026-12-03T02:00:00+00:00")])
    assert c[0]["rec_date"] == date(2026, 12, 2)


def test_union_with_the_recommendations_rows_dedupes_per_type():
    rec = {"id": 9, "ticker": "AAA", "rec_date": "2026-12-02", "rec_type": "enter_now",
           "surfaced_at": "2026-12-02T14:45:00+00:00", "price_at_surface": 51.0}
    held = eno.ledger_held_calls([_gs("AAA")])
    calls = eno.dedupe_calls([rec] + held, by_rec_type=True)
    assert len(calls) == 1 and calls[0]["price_at_surface"] == 51.0   # the real call wins
    assert calls[0].get("held_live") is None
    only = eno.dedupe_calls(held, by_rec_type=True)
    assert len(only) == 1 and only[0]["held_live"] is True


def test_classify_call_reads_a_live_held_call_like_any_other():
    import pandas as pd
    (call,) = eno.ledger_held_calls([_gs("AAA", rec_date="2026-11-24")])
    idx = pd.bdate_range("2026-06-01", "2026-11-24")
    s = pd.Series(100.0, index=idx)
    out = eno.classify_call(call, spy_close=s, spx_close=s, vix_close=None,
                            trend_fn=lambda as_of: None)
    assert out["already_held"] == "unknown" and out["held_live"] is True
    assert out["rule_a"] == "unknown"


# ═════════════════════ imports, gate lists ════════════════════════════════════
def test_trend_hold_imports_no_margin_streamlit_or_db():
    tree = ast.parse((ROOT / "stock_analyzer" / "trend_hold.py").read_text(encoding="utf-8"))
    banned = ("streamlit", "stock_analyzer.margin", "stock_analyzer.db", "supabase",
              "stock_analyzer.entry_eligibility")
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            names.append(mod)
            names += [f"{mod}.{a.name}" for a in node.names]
    for n in names:
        assert not any(n == b or n.startswith(b + ".") for b in banned), n


def test_trend_hold_has_no_hardcoded_threshold_literal():
    tree = ast.parse((ROOT / "stock_analyzer" / "trend_hold.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            for c in node.comparators + [node.left]:
                if isinstance(c, ast.Constant) and isinstance(c.value, (int, float)) \
                        and not isinstance(c.value, bool):
                    assert c.value in (0, 1), ast.dump(node)


def test_new_gate_modules_are_in_the_gate_files_and_the_margin_list():
    import sys
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    from tests.test_margin import _GATE_MODULES
    for mod in ("trend_hold", "corr_add_unread"):
        assert f"stock_analyzer/{mod}.py" in p._GATE_FILES, mod
        assert f"stock_analyzer.{mod}" in _GATE_MODULES, mod


def test_trend_hold_is_on_the_entry_regime_import_allowlist():
    from tests.test_entry_regime import _ENTRY_REGIME_IMPORT_ALLOWLIST
    assert "stock_analyzer/trend_hold.py" in _ENTRY_REGIME_IMPORT_ALLOWLIST
    text =(ROOT / "stock_analyzer" / "trend_hold.py").read_text(encoding="utf-8")
    assert "entry_regime" in text                    # the allowlist entry is not vacuous


def test_market_trend_fetch_is_not_a_gate_file_and_exposes_fetch_and_fetch_or_none():
    import sys
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    from stock_analyzer import market_trend_fetch as mtf
    assert callable(mtf.fetch) and callable(mtf.fetch_or_none)
    assert "stock_analyzer/market_trend_fetch.py" not in p._GATE_FILES


def test_market_trend_fetch_or_none_turns_a_failure_into_none(monkeypatch):
    from stock_analyzer import market_trend_fetch as mtf

    def boom(as_of):
        raise RuntimeError("empty download")
    monkeypatch.setattr(mtf, "fetch", boom)
    assert mtf.fetch_or_none(date(2026, 11, 23)) is None
    monkeypatch.setattr(mtf, "fetch", lambda as_of: {"as_of": as_of})
    assert mtf.fetch_or_none(date(2026, 11, 23)) == {"as_of": date(2026, 11, 23)}


# ═════════════════════ readout: summary lines and the go-live block on the union ═════
def test_live_held_lines_count_first_date_and_rule_a_mismatches():
    held = [{"held_live": True, "rec_date": date(2026, 12, 3), "rule_a": "hold"},
            {"held_live": True, "rec_date": date(2026, 12, 2), "rule_a": "clear"},
            {"held_live": True, "rec_date": date(2026, 12, 4), "rule_a": "unknown"},
            {"rec_date": date(2026, 12, 1), "rule_a": "clear"}]          # a real call
    lines = eno.live_held_lines(held)
    assert lines[0] == "live-held calls: 3 (first dated 2026-12-02)"
    assert lines[1].startswith("rule A mismatches among live-held calls: 2 of 3")
    assert eno.live_held_lines([{"rec_date": date(2026, 12, 1)}]) == ["live-held calls: 0"]
    assert eno.live_held_lines([]) == ["live-held calls: 0"]


def test_go_live_block_counts_the_live_held_episodes_in_the_hold_cell():
    def ep(i, rule, alpha, held=False):
        return {"ticker": f"T{i:02d}", "rule_a": rule, "alpha_30": alpha, "alpha_10": alpha,
                "held_live": held, "already_held": "unknown" if held else "no"}
    real_pass = [ep(i, "clear", 1.0) for i in range(40)]
    live_hold = [ep(100 + i, "hold", -1.0, held=True) for i in range(40)]
    res = eno.go_live_check(real_pass + live_hold, real_pass + live_hold)
    assert res["hold"]["n"] == 40 and res["hold"]["figures_shown"] is True
    assert res["pass"]["n"] == 40
    only_real = eno.go_live_check(real_pass, real_pass)
    assert only_real["hold"]["n"] == 0 and only_real["hold"]["figures_shown"] is False
    assert only_real["overall"] != "ALL MET"                  # the union is what feeds the cell


def test_the_script_unions_live_held_calls_before_the_dedupe_and_prints_the_lines():
    src = (ROOT / "scripts" / "enter_now_regime_readout.py").read_text(encoding="utf-8")
    assert "eno.ledger_held_calls(gs_rows)" in src
    assert src.index("eno.ledger_held_calls(gs_rows)") < src.index(
        "eno.dedupe_calls(rows + held_calls, by_rec_type=True)")
    assert "eno.live_held_lines(graded)" in src
    assert "db.load_gate_suppressions()" in src

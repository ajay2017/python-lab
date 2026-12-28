"""WatchlistFitBlockHedge + GroupCapUnnamedBehindHold C3 (📋 Watchlist leg), 2026-12-28.

1. The hard portfolio-fit card states the hold ("Not buying today: ...") and when it lifts; the
   half/quarter-size hedge and the trim / reduce-beta pointer are gone. Ledger fields unchanged.
2. The fit-hard card also names the correlated group when the group cap would hold the name too
   (display only: `conditions_missing` gains a line, nothing else moves).
3. The entry-held card names the group in its own `group_also_held` str, never in `holds` /
   `conditions_missing`: two readers decide from a held card's `holds` list
   (`entry_eligibility._tickers_held_only_by`, the cron's `_trend_held`), which must not change.
No network, no DB, app.py is never imported.
"""
from __future__ import annotations

import pytest

from stock_analyzer import group_cap as gc
from stock_analyzer import watchlist_advisor as wa
from stock_analyzer.constants import SECTOR_CEILING, TICKER_BETA_CRITICAL
from stock_analyzer.watchlist_advisor import build_watchlist_recommendation
from tests.test_trend_hold_a1 import HOLD_S, _ctx, _data

pytestmark = pytest.mark.fast

_SECTOR_CTX = {"sector_weight_pct": 40.0, "sector_of_ticker": "Technology"}
_BETA_CTX = {"portfolio_beta": 2.0, "sector_weight_pct": 1.0}
_READ = {"state": "ok", "cap": 35.0}

_HELD = {"decision": gc.HELD, "check": gc.CHECK_GROUP, "ticker": "XYZ", "lo": 36.0,
         "reason": "Not buying today: XYZ is in a correlated group (ANT, CRWD) at 36.0% of your "
                   "book, at or above your 35% group cap.",
         "clears_when": "the group falls under the cap"}
_CLEAR = {"decision": gc.CLEAR, "check": None, "ticker": "XYZ", "reason": None,
          "clears_when": None}

_BANNED = ("half", "quarter", "trim", "reduce beta", "full size", "small position")


def _fit(ctx=None, data=None, **kw):
    return build_watchlist_recommendation(
        "XYZ", data or _data(), portfolio_ctx=dict(ctx or _SECTOR_CTX), **kw)


def _decide(monkeypatch, result):
    def fake(group_read, ticker, bundle):
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(wa._group_cap_surfaces, "decide_for", fake)


# ═════════════ 1. the hard fit card states the hold ═════════════════════════════════════
@pytest.mark.parametrize("ctx,data,kind,value,threshold", [
    (_SECTOR_CTX, None, "sector", 40.0, SECTOR_CEILING),
    (_BETA_CTX, _data(risk_metrics={"beta": 2.5}), "beta", 2.5, TICKER_BETA_CRITICAL),
])
def test_hard_fit_card_states_the_hold_and_drops_the_hedge(ctx, data, kind, value, threshold):
    rec = _fit(ctx, data)
    assert rec["action"] == "NEAR_ENTRY"
    assert rec["title"].endswith("Portfolio Fit Blocks Entry")
    assert rec["detail"].startswith("Not buying today: ")
    assert rec["detail"].endswith(" It is reconsidered when the breach clears.")
    low = (rec["detail"] + " " + rec["institutional_lens"]).lower()
    for banned in _BANNED + ("size down", "timing relative"):
        assert banned not in low, banned
    assert "When the fit gate fails, the discipline is to wait. Skipping" in rec["institutional_lens"]
    # the ledger fields are unchanged (G-05 / G-06)
    assert rec["suppression_kind"] == kind
    assert rec["gate_value"] == pytest.approx(value)
    assert rec["gate_threshold"] == pytest.approx(threshold)


def test_hard_fit_detail_joins_with_one_full_stop():
    for ctx, data in ((_SECTOR_CTX, None), (_BETA_CTX, _data(risk_metrics={"beta": 2.5}))):
        d = _fit(ctx, data)["detail"]
        assert ".." not in d and ". It is reconsidered" in d


# ═════════════ 2. the fit-hard card names the group (C3, display only) ═══════════════════
def _core(rec):
    return {k: v for k, v in rec.items() if k != "conditions_missing"}


def test_fit_hard_card_gains_the_group_line_when_the_group_holds_it(monkeypatch):
    base = _fit()
    _decide(monkeypatch, _HELD)
    rec = _fit(group_read=_READ)
    assert rec["conditions_missing"][:len(base["conditions_missing"])] == base["conditions_missing"]
    assert len(rec["conditions_missing"]) == len(base["conditions_missing"]) + 1
    assert rec["conditions_missing"][-1].startswith("Correlated-group cap: ")
    assert "correlated group (ANT, CRWD)" in rec["conditions_missing"][-1]
    assert _core(rec) == _core(base)          # nothing else on the card moves


def test_fit_hard_card_unchanged_on_a_clear_group_or_no_read(monkeypatch):
    base = _fit()
    _decide(monkeypatch, _CLEAR)
    assert _fit(group_read=_READ) == base
    assert _fit() == base                       # group_read None: not wired


@pytest.mark.parametrize("bad", [RuntimeError("boom"), "nonsense", None])
def test_fit_hard_card_names_the_unread_group_when_the_decision_fails(monkeypatch, bad):
    base = _fit()
    _decide(monkeypatch, bad)
    rec = _fit(group_read=_READ)
    assert rec["conditions_missing"][-1].startswith("No group decision: ")
    assert "the group check didn't complete" in rec["conditions_missing"][-1]
    assert _core(rec) == _core(base)


def test_abstention_cards_do_not_name_the_group(monkeypatch):
    _decide(monkeypatch, _HELD)
    rec = _fit({"sector_classified": False, "sector_weight_pct": 0.0}, group_read=_READ)
    assert rec["suppression_kind"] == "sector_unknown"
    assert not any("group" in c.lower() for c in rec["conditions_missing"])


# ═════════════ helpers ═══════════════════════════════════════════════════════════════════
def test_group_also_is_none_for_clear_and_hold_shaped_otherwise():
    assert wa._group_also(_CLEAR) is None
    g = wa._group_also(_HELD)
    assert g["check"] == gc.CHECK_GROUP and g["gate_id"] is None
    assert g["reason"].startswith("Correlated-group cap: XYZ is in a correlated group")
    assert g["clears_when"] == "the group falls under the cap"
    assert g["gate_value"] is None and g["gate_threshold"] is None
    # an unknown check is the unread hold; a non-dict is the unread hold
    odd = dict(_HELD, check="mystery")
    assert wa._group_also(odd)["check"] == gc.CHECK_GROUP_UNREAD
    assert wa._group_also("x")["reason"].startswith("No group decision: ")


def test_group_decision_fails_closed(monkeypatch):
    _decide(monkeypatch, RuntimeError("boom"))
    d = wa._group_decision(_READ, "xyz", {})
    assert d["decision"] == gc.UNREAD and "didn't complete" in d["reason"]
    _decide(monkeypatch, [1, 2])
    assert wa._group_decision(_READ, "xyz", {})["decision"] == gc.UNREAD
    _decide(monkeypatch, _HELD)
    assert wa._group_decision(_READ, "xyz", {}) is _HELD


def test_group_held_card_is_unchanged_for_a_held_clear_and_raising_decision(monkeypatch):
    args = ("XYZ", {}, _READ, 70.0, "Buy", 100.0, 95.0, 100.0, 90.0, 3.0, None, True)
    _decide(monkeypatch, _HELD)
    c = wa._group_held_card(*args)
    assert c["suppression_kind"] == gc.CHECK_GROUP and c["gate_value"] == 36.0
    assert c["gate_threshold"] == 35.0
    assert c["conditions_missing"] == [
        "Correlated-group cap: XYZ is in a correlated group (ANT, CRWD) at 36.0% of your book, "
        "at or above your 35% group cap."]
    _decide(monkeypatch, _CLEAR)
    assert wa._group_held_card(*args) is None
    _decide(monkeypatch, RuntimeError("boom"))
    u = wa._group_held_card(*args)
    assert u["suppression_kind"] == gc.CHECK_GROUP_UNREAD and u["gate_value"] is None


# ═════════════ 3. the entry-held card names the group in `group_also_held` ═══════════════
def _held(**kw):
    return build_watchlist_recommendation("XYZ", _data(), entry_ctx=_ctx(), **kw)


def _without(rec):
    return {k: v for k, v in rec.items() if k != "group_also_held"}


def test_entry_held_card_carries_group_also_held_none_by_default():
    base = _held()
    assert base["action"] == "ENTRY_HELD" and base["hold_kind"] == "trend"
    assert base["group_also_held"] is None


def test_entry_held_card_names_the_group_without_touching_holds(monkeypatch):
    base = _held()
    _decide(monkeypatch, _HELD)
    rec = _held(group_read=_READ)
    assert rec["group_also_held"] == wa._group_also(_HELD)["reason"]
    assert rec["group_also_held"].startswith("Correlated-group cap: XYZ is in a correlated group")
    assert _without(rec) == _without(base)      # holds, conditions_missing, kinds, gate columns
    assert [h["check"] for h in rec["holds"]] == ["trend"]
    assert rec["hold_kind"] == "trend" and rec["suppression_kind"] == "entry_trend"
    assert rec["conditions_missing"] == base["conditions_missing"]


def test_entry_held_group_also_held_none_on_clear_or_no_read(monkeypatch):
    _decide(monkeypatch, _CLEAR)
    assert _held(group_read=_READ)["group_also_held"] is None
    _decide(monkeypatch, _HELD)
    assert _held()["group_also_held"] is None        # group_read None: not wired


@pytest.mark.parametrize("bad", [RuntimeError("boom"), "nonsense", None])
def test_entry_held_names_the_unread_group_when_the_decision_fails(monkeypatch, bad):
    base = _held()
    _decide(monkeypatch, bad)
    rec = _held(group_read=_READ)
    assert rec["group_also_held"].startswith("No group decision: ")
    assert "the group check didn't complete" in rec["group_also_held"]
    assert _without(rec) == _without(base)


def test_banner_and_cron_readers_still_see_a_trend_only_hold(monkeypatch):
    """The readers that decide from a held card's `holds` (the banner's held-only-by list)
    must not change when the group is named beside the hold."""
    from stock_analyzer import entry_eligibility as ee
    _decide(monkeypatch, _HELD)
    rec = _held(group_read=_READ)
    assert rec["group_also_held"] is not None
    assert ee._tickers_held_only_by([rec], "trend", ()) == ["XYZ"]
    assert ee._tickers_held_only_by([_held()], "trend", ()) == ["XYZ"]
    # the cron's trend-held predicate (headless_alert_engine ~2695): every hold is the trend
    assert rec["holds"] and all(h.get("check") == "trend" for h in rec["holds"])


def test_app_renders_group_also_held_on_the_entry_held_card_escaped():
    """GroupCapUnnamedBehindHold C3: the 📋 Watchlist ENTRY_HELD block prints the card's
    group_also_held line through _safe_html (source pin; app.py is never imported)."""
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
    i = src.index('for _h in _wr["holds"]:')
    block = src[i:i + 1500]
    assert '_wr.get("group_also_held")' in block
    assert "⏸ Also: {_safe_html(_wl_gah)}" in block


def test_group_also_line_returns_none_when_even_the_fallback_fails(monkeypatch):
    """Review note 5: a display-only group line can never cost the binding card."""
    from stock_analyzer import watchlist_advisor as wa

    def _boom(*a, **k):
        raise TypeError("unhashable check")
    monkeypatch.setattr(wa, "_group_also", _boom)
    assert wa._group_also_line({"state": "ok"}, "XYZ", None) is None


def test_group_also_line_falls_back_to_the_unread_line_on_a_broken_decision(monkeypatch):
    """Review confirming note 1: a decision that breaks `_group_also` (an unhashable check)
    reads as the unread line, never raises."""
    from stock_analyzer import watchlist_advisor as wa, group_cap as gc
    monkeypatch.setattr(wa._group_cap_surfaces, "decide_for",
                        lambda *a, **k: {"decision": gc.HELD, "check": ["x"],
                                         "reason": "Not buying today: x"})
    line = wa._group_also_line({"state": "ok"}, "XYZ", None)
    assert isinstance(line, str) and "the group check didn't complete" in line

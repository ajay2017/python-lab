"""A6 C9a-1 (lead, failing first; spec c:/tmp/a6_handoff/a6_c9_spec.md "C9a REVISED SPEC", owner U1
2026-12-24): 📋 Watchlist's three size hedges are DELETED with no replacement text and no size multiplier,
and (until C4d) the one soft caution that stayed, the Grow Today sector-overlap caution, was withheld after a trade.
C4d deleted that caution and its stale_withhold Part 10 with it; the tests for those are gone (see
tests/test_c4d_retired.py).

U1 (stock_analyzer/watchlist_advisor.py `_portfolio_risk_gate`): the "consider a half-size entry" line
(SECTOR_ELEVATED <= sector < SECTOR_CEILING), the "use conservative sizing" line (portfolio beta over
PORTFOLIO_BETA_ELEVATED and ticker beta over TICKER_BETA_HIGH) and the "Active HIGH risk alert ... consider
sizing down" block are gone. ENTER_NOW and its size are the decision; the hard gates are unchanged.

watchlist_offline.decide (deleted in C4d): the Risk Advisor legs were gone; one banner when the Brief is offline
or Grow Today's sectors are unread.

coord_freshness: `_risk_high_alerts_cache` leaves the `wl` surface (it stays registered: the sidebar badge).

No network, no DB, no live clock."""
import ast
import json
import pathlib

import pytest

from stock_analyzer import coord_freshness as cf
from stock_analyzer import watchlist_offline as wo
from stock_analyzer.constants import (
    PORTFOLIO_BETA_CEILING,
    PORTFOLIO_BETA_ELEVATED,
    SECTOR_CEILING,
    SECTOR_ELEVATED,
    TICKER_BETA_CRITICAL,
    TICKER_BETA_HIGH,
)
from stock_analyzer.watchlist_advisor import _portfolio_risk_gate, build_watchlist_recommendation
from tests._ast_cache import shared_tree
from tests.test_watchlist_entry_page import BEAR, _ctx, _data

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = _ROOT / "app.py"
_ADVISOR = _ROOT / "stock_analyzer" / "watchlist_advisor.py"
_BASELINE = _ROOT / "scripts" / "antipattern_baseline.json"

_HEDGE_PHRASES = ("half-size", "conservative sizing", "sizing down", "active high risk alert", "consider")


# ── fixtures ─────────────────────────────────────────────────────────────────

def _ctx_gate(sector_wt=5.0, **over):
    c = {"sector_weight_pct": sector_wt, "sector_of_ticker": "Technology"}
    c.update(over)
    return c


def _all_strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from _all_strings(v)
    elif isinstance(o, (list, tuple, set, frozenset)):
        for v in o:
            yield from _all_strings(v)


_BETA_PAIR_ENTER = dict(portfolio_beta=PORTFOLIO_BETA_ELEVATED + 0.05)     # below the hard pair
_BETA_PAIR_DATA = {"risk_metrics": {"beta": TICKER_BETA_HIGH + 0.1}}       # below the hard pair


# ═══ 1. sector band: no soft line, hard gate unchanged ═══════════════════════

@pytest.mark.parametrize("wt", [SECTOR_ELEVATED, SECTOR_ELEVATED + 2.0, SECTOR_CEILING - 0.01])
def test_sector_band_below_the_ceiling_returns_no_gate(wt):
    assert _portfolio_risk_gate(1.0, _ctx_gate(wt), "XYZ") is None


@pytest.mark.parametrize("wt", [0.0, SECTOR_ELEVATED - 0.01, 5.0])
def test_sector_below_the_elevated_line_returns_no_gate_control(wt):
    assert _portfolio_risk_gate(1.0, _ctx_gate(wt), "XYZ") is None


@pytest.mark.parametrize("wt", [SECTOR_CEILING, SECTOR_CEILING + 0.01, SECTOR_CEILING + 5.0])
def test_sector_at_or_over_the_ceiling_is_still_a_hard_sector_gate(wt):
    g = _portfolio_risk_gate(1.0, _ctx_gate(wt), "XYZ")
    assert g["severity"] == "hard" and g["kind"] == "sector"
    assert g["gate_value"] == wt and g["gate_threshold"] == SECTOR_CEILING


# ═══ 2. beta pair: no soft line, hard gate unchanged ═════════════════════════

@pytest.mark.parametrize("port,tick", [
    (PORTFOLIO_BETA_ELEVATED + 0.05, TICKER_BETA_HIGH + 0.1),         # the old soft pair
    (PORTFOLIO_BETA_ELEVATED + 0.01, TICKER_BETA_HIGH + 0.01),        # just over both soft lines
    (PORTFOLIO_BETA_CEILING, TICKER_BETA_CRITICAL + 0.5),             # port beta AT the ceiling is not over it
    (PORTFOLIO_BETA_CEILING + 0.01, TICKER_BETA_CRITICAL),            # ticker beta AT critical is not over it
    (PORTFOLIO_BETA_ELEVATED + 0.05, TICKER_BETA_CRITICAL + 0.1),     # ticker over critical, port under ceiling
])
def test_beta_pair_below_the_hard_pair_returns_no_gate(port, tick):
    assert _portfolio_risk_gate(tick, _ctx_gate(5.0, portfolio_beta=port), "XYZ") is None


def test_beta_pair_above_the_hard_pair_is_still_a_hard_beta_gate():
    g = _portfolio_risk_gate(TICKER_BETA_CRITICAL + 0.01,
                             _ctx_gate(5.0, portfolio_beta=PORTFOLIO_BETA_CEILING + 0.01), "XYZ")
    assert g["severity"] == "hard" and g["kind"] == "beta"
    assert g["gate_value"] == pytest.approx(TICKER_BETA_CRITICAL + 0.01)
    assert g["gate_threshold"] == TICKER_BETA_CRITICAL


# ═══ 3. active HIGH risk alerts are no longer read ═══════════════════════════

@pytest.mark.parametrize("alerts", [["Beta too high"], ["Beta too high", "Sharpe low", "Drawdown"], [""]])
def test_active_high_risk_alerts_are_ignored(alerts):
    assert _portfolio_risk_gate(1.0, _ctx_gate(5.0, active_high_risk_alerts=alerts), "XYZ") is None


# ═══ 4. no size multiplier ═══════════════════════════════════════════════════

@pytest.mark.parametrize("name,pctx,data_over", [
    ("sector_elevated", _ctx_gate(SECTOR_ELEVATED), {}),
    ("sector_27", _ctx_gate(27.0), {}),
    ("sector_just_under_ceiling", _ctx_gate(SECTOR_CEILING - 0.01), {}),
    ("beta_pair", _ctx_gate(5.0, **_BETA_PAIR_ENTER), _BETA_PAIR_DATA),
    ("alerts", _ctx_gate(5.0, active_high_risk_alerts=["Beta too high"]), {}),
    ("everything", _ctx_gate(27.0, active_high_risk_alerts=["x"], **_BETA_PAIR_ENTER), _BETA_PAIR_DATA),
])
def test_a_card_in_the_old_hedge_zones_is_the_same_card_as_a_clean_one(name, pctx, data_over):
    clean = build_watchlist_recommendation("XYZ", _data(**data_over), portfolio_ctx=_ctx_gate(5.0))
    card = build_watchlist_recommendation("XYZ", _data(**data_over), portfolio_ctx=pctx)
    assert clean["action"] == "ENTER_NOW"
    assert card["action"] == "ENTER_NOW"
    assert card["portfolio_caution"] is None
    assert card == clean          # same text, same sizing keys, same everything


# ═══ 5. no hedge text anywhere on the card ═══════════════════════════════════

_HEDGE_CASES = [
    _ctx_gate(SECTOR_ELEVATED),
    _ctx_gate(SECTOR_CEILING - 0.01),
    _ctx_gate(5.0, **_BETA_PAIR_ENTER),
    _ctx_gate(5.0, active_high_risk_alerts=["Beta too high", "Sharpe low"]),
    _ctx_gate(30.0, active_high_risk_alerts=["Beta too high"], **_BETA_PAIR_ENTER),
]


@pytest.mark.parametrize("tone", [None, BEAR], ids=["enter_now", "entry_held_bear"])
@pytest.mark.parametrize("pctx", _HEDGE_CASES)
def test_no_card_string_carries_a_size_hedge(pctx, tone):
    data = _data(**_BETA_PAIR_DATA)
    card = (build_watchlist_recommendation("XYZ", data, portfolio_ctx=pctx) if tone is None else
            build_watchlist_recommendation("XYZ", data, portfolio_ctx=pctx,
                                           entry_ctx=_ctx(tone_state=tone)))
    assert card["action"] == ("ENTER_NOW" if tone is None else "ENTRY_HELD")
    assert card["portfolio_caution"] is None
    for s in _all_strings(card):
        low = s.lower()
        for phrase in _HEDGE_PHRASES:
            assert phrase not in low, (phrase, s)


# ═══ 6. firing controls: the two soft lines that stay ════════════════════════

def test_provider_label_soft_lines_still_fire():
    g = _portfolio_risk_gate(1.0, _ctx_gate(5.0, sector_label_source="provider"), "XYZ")
    assert g == {"severity": "soft", "kind": "mixed", "reason": (
        "Sector taken from the provider label (Technology); the curated sector ceiling may "
        "undercount. Add this ticker to the curated sector map for an exact check.")}
    g = _portfolio_risk_gate(1.0, _ctx_gate(5.0, sector_label_source="translated",
                                            sector_provider_label="Information Technology"), "XYZ")
    assert g == {"severity": "soft", "kind": "mixed", "reason": (
        "Sector taken from the provider label (Information Technology → Technology); add it to the "
        "curated sector map to confirm.")}


# ═══ 7. source pins ══════════════════════════════════════════════════════════

def test_advisor_source_has_no_alert_key_and_no_hedge_constants_or_text():
    src = _ADVISOR.read_text(encoding="utf-8")
    assert "active_high_risk_alerts" not in src
    for name in ("SECTOR_ELEVATED", "PORTFOLIO_BETA_ELEVATED", "TICKER_BETA_HIGH"):
        assert name not in src, name
    for lit in ("consider a half-size entry", "use conservative sizing", "consider sizing down"):
        assert lit not in src, lit


def test_advisor_still_imports_the_hard_gate_constants_control():
    src = _ADVISOR.read_text(encoding="utf-8")
    for name in ("SECTOR_CEILING", "PORTFOLIO_BETA_CEILING", "TICKER_BETA_CRITICAL"):
        assert name in src, name


# ═══ 8. watchlist_offline ════════════════════════════════════════════════════


def test_offline_risk_advisor_lines_are_deleted():
    assert not hasattr(wo, "LINE_RISK_UNMEASURED")
    assert not hasattr(wo, "LINE_RISK_ADVISOR")



def test_offline_kept_helpers_still_there_control():
    assert wo._UNMEASURED_NOTE_OPENS == "Portfolio risk can't be measured"
    assert callable(wo.todays_risk_coverage) and callable(wo._unmeasured)



# ═══ 16. app.py wiring (📋 Watchlist page) ═══════════════════════════════════

_APP_SRC = None


def _src():
    global _APP_SRC
    if _APP_SRC is None:
        _APP_SRC = _APP.read_text(encoding="utf-8")
    return _APP_SRC


def _wl_segment_text():
    src = _src()
    start = src.index('elif page == "📋 Watchlist":')
    end = src.index("# PAGE — THESIS", start)
    return src[start:end]


def _wl_if():
    tree = shared_tree(_APP)
    hits = [n for n in ast.walk(tree)
            if isinstance(n, ast.If) and isinstance(n.test, ast.Compare)
            and ast.unparse(n.test) == "page == '📋 Watchlist'"]
    assert len(hits) == 1
    return hits[0]


def _wl_nodes():
    return [n for stmt in _wl_if().body for n in ast.walk(stmt)]


def _calls(nodes, dotted):
    return [n for n in nodes if isinstance(n, ast.Call) and ast.unparse(n.func) == dotted]


def test_the_segment_is_found_and_non_trivial():
    seg = _wl_segment_text()
    assert "_watchlist_card_for(" in seg and "for _wr in _wl_view:" in seg
    assert len(_wl_nodes()) > 1000


def test_no_alert_cache_or_alert_key_on_the_watchlist_page():
    seg = _wl_segment_text()
    assert "_risk_high_alerts_cache" not in seg
    assert "active_high_risk_alerts" not in seg
    assert "_wl_high_alerts" not in seg
    consts = {n.value for n in _wl_nodes() if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    assert "_risk_high_alerts_cache" not in consts and "active_high_risk_alerts" not in consts


# C4c-0 (BuyWindowSplit Part 2): the page's soft sector-overlap caution is DELETED (decided: the cron and
# Home never passed it, and the one card builder takes no soft keys), so the app.py wiring pins above the
# pure Part 10 tests are inverted: they state that no part of the old wiring is left on the page.
def test_the_offline_banner_and_its_decide_call_are_gone_from_the_page():
    assert _calls(_wl_nodes(), "watchlist_offline.decide") == []
    assert "watchlist_offline.decide" not in _src()


def test_the_grow_sectors_cache_is_no_longer_read_on_the_page():
    nodes = _wl_nodes()
    reads = [c for c in _calls(nodes, "_get_or_offline")
             if "'_grow_today_sectors_cache'" in [ast.unparse(a) for a in c.args]]
    assert reads == []
    assert "_wl_grow_sectors_raw" not in _wl_segment_text()


def test_no_soft_read_no_soft_keys_and_no_verified_act_read_on_the_page():
    nodes = _wl_nodes()
    assert _calls(nodes, "stale_withhold.watchlist_soft") == []
    assert _calls(nodes, "_verified_act_today_read") == []
    assert _calls(nodes, "build_watchlist_recommendation") == []
    assert len(_calls(nodes, "_watchlist_card_for")) == 1
    src = _src()
    assert "watchlist_soft(" not in src and "grow_sector_tickers" not in src
    assert not any(isinstance(n, ast.keyword) and n.arg == "soft" for n in ast.walk(shared_tree(_APP)))


def test_no_pctx_and_no_wl_soft_name_on_the_page():
    seg = _wl_segment_text()
    assert "_wl_pctx" not in seg and "_wl_soft" not in seg and "_wl_gt_sector_tickers" not in seg


def test_the_wl_soft_refresh_button_and_the_card_line_are_gone():
    nodes = _wl_nodes()
    assert [c for c in _calls(nodes, "_render_stale_refresh")
            if c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value == "wl_soft"] == []
    assert _calls(nodes, "stale_withhold.watchlist_soft_line") == []
    assert "watchlist_soft_line" not in _src()


# ═══ 17. coordination registry ═══════════════════════════════════════════════

def test_the_watchlist_surface_no_longer_claims_the_alert_cache():
    keys = cf.keys_for_surface("wl")
    assert "_risk_high_alerts_cache" not in keys


def test_the_watchlist_surface_keeps_its_other_keys_control():
    keys = cf.keys_for_surface("wl")
    for k in ("_port_risk_cache", "_new_position_budget_cache",
              "_home_synth_cache", "_group_cap_cache"):
        assert k in keys, k
    # C4c-0: the sector-overlap caution it fed is gone from the page (producer and registry entry stay)
    assert "_grow_today_sectors_cache" not in keys
    assert "_grow_today_sectors_cache" in cf.PORTFOLIO_DEPENDENT_KEYS


def test_the_alert_cache_stays_registered_for_the_sidebar_badge():
    assert "_risk_high_alerts_cache" in cf.PORTFOLIO_DEPENDENT_KEYS


# ═══ 18. antipattern baseline ════════════════════════════════════════════════

def _baseline_instances():
    """{file: {"RULE\\x1fsite text": count}} (scripts/antipattern_baseline.json)."""
    return json.loads(_BASELINE.read_text(encoding="utf-8"))["instances"]


def test_the_two_alert_collapse_sites_are_gone_from_the_baseline():
    inst = _baseline_instances()
    sep = "\x1f"
    assert 'OFFLINE_SENTINEL_COLLAPSE' + sep + 'st.session_state.get("_risk_high_alerts_cache", []) or []' \
        not in inst.get("app.py", {})
    assert 'OFFLINE_SENTINEL_COLLAPSE' + sep + 'portfolio_ctx.get("active_high_risk_alerts") or []' \
        not in inst.get("stock_analyzer/watchlist_advisor.py", {})
    # whichever file the key sits in, it is gone
    for entries in inst.values():
        for k in entries:
            assert "_risk_high_alerts_cache" not in k or "OFFLINE_SENTINEL_COLLAPSE" not in k, k
            assert "active_high_risk_alerts" not in k, k


def test_the_baseline_shape_and_other_entries_are_intact_control():
    inst = _baseline_instances()
    assert "app.py" in inst and isinstance(inst["app.py"], dict) and len(inst["app.py"]) > 5
    assert all(isinstance(v, int) for e in inst.values() for v in e.values())
    # the sibling sentinel-collapse entry for the Grow Today sectors cache is not part of this change
    assert any(k.startswith("OFFLINE_SENTINEL_COLLAPSE") for k in inst["app.py"])

"""Batch 1d (docs/plans/batch-1d-sell-card-text.md), Part A: the risk-off card is the trim
only, and a name whose 25% is under one whole share gets no card but a visible line.

Pins: the directive carries no stop alternative (and `assess_risk_off_derisk` no longer
takes `stop_tighten_atr_mult`); `exit_advisor.split_subshare` / `risk_off_subshare_text`;
both callers (the Brief and the 08:00 engine) and the forward simulator drop the sub-share
name; the Brief carries `risk_off_subshare`; the email payload carries it and the cron
footer prints it; a sub-share name records `risk_off` False in the exit sightings; the
cover note no longer says "tighter stop instead".
"""
import ast
import inspect
import re
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import act_sell_cover
from stock_analyzer import daily_briefing as db
from stock_analyzer import exit_advisor
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer.constants import RISK_OFF_TRIM_PCT
from tests.test_brief_consolidation_c2 import _SPY_DOWN, _held, _port

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_TODAY = date(2026, 10, 16)
_NOW = datetime(2026, 10, 16, 9, 0, tzinfo=ZoneInfo("America/New_York"))


def _assess(port=None, held=None, **kw):
    return exit_advisor.assess_risk_off_derisk(
        port if port is not None else _port(), held if held is not None else _held(),
        fragility={"severity": "fragile"}, spy_trend_df=_SPY_DOWN, vix_level=14.0, **kw)


def _card(t, n):
    return {"kind": "risk_off_derisk", "ticker": t, "trim_shares": n}


# -- the directive is the trim only -----------------------------------------------------------

def test_the_directive_is_the_trim_clause_and_nothing_else_even_with_an_atr():
    held = {t: {**v, "atr": 2.0} for t, v in _held().items()}
    cards = _assess(held=held)
    assert cards
    for c in cards:
        clause = exit_advisor.risk_off_trim_clause(
            _port().set_index("Ticker").loc[c["ticker"], "Shares"], RISK_OFF_TRIM_PCT,
            c["trim_shares"], c["ticker"])
        assert c["directive"] == f"{clause}."
        low = c["directive"].lower()
        assert "tighten" not in low and "stop" not in low and "—" not in c["directive"]


def test_assess_no_longer_takes_a_stop_alternative_argument():
    assert "stop_tighten_atr_mult" not in inspect.signature(
        exit_advisor.assess_risk_off_derisk).parameters


# -- split_subshare / risk_off_subshare_text --------------------------------------------------

def test_split_subshare_moves_zero_share_cards_out_and_keeps_order():
    cards = [_card("A", 2), _card("B", 0), _card("C", 1), _card("D", 0)]
    kept, sub = exit_advisor.split_subshare(cards)
    assert [c["ticker"] for c in kept] == ["A", "C"]
    assert sub == ["B", "D"]


def test_split_subshare_does_not_backfill_or_mutate():
    cards = [_card("A", 0), _card("B", 3)]
    snap = [dict(c) for c in cards]
    kept, sub = exit_advisor.split_subshare(cards)
    assert kept == [_card("B", 3)] and sub == ["A"]
    assert cards == snap


@pytest.mark.parametrize("bad", [None, "x", 5, {}, [None, "x", 3]])
def test_split_subshare_never_raises_on_garbage(bad):
    kept, sub = exit_advisor.split_subshare(bad)
    assert sub == [] and isinstance(kept, list)


def test_split_subshare_keeps_a_card_with_no_count_or_an_unreadable_one():
    cards = [{"kind": "risk_off_derisk", "ticker": "A"},
             {"kind": "risk_off_derisk", "ticker": "B", "trim_shares": None},
             {"kind": "risk_off_derisk", "ticker": "C", "trim_shares": "0"}]
    kept, sub = exit_advisor.split_subshare(cards)
    assert kept == cards and sub == []


def test_risk_off_subshare_text_one_several_none():
    assert exit_advisor.risk_off_subshare_text([]) is None
    assert exit_advisor.risk_off_subshare_text(None) is None
    assert exit_advisor.risk_off_subshare_text(["ANT"]) == (
        "Risk-off de-risk: no trim on ANT: 25% of the position is under one whole share.")
    assert exit_advisor.risk_off_subshare_text(["ANT", "CRWD"]) == (
        "Risk-off de-risk: no trim on ANT, CRWD: 25% of each position is under one whole share.")


def test_risk_off_subshare_text_formats_the_pct_from_the_constant_and_never_raises():
    got = exit_advisor.risk_off_subshare_text(["ANT"])
    assert f"{RISK_OFF_TRIM_PCT:.0f}%" in got
    assert "20%" in exit_advisor.risk_off_subshare_text(["ANT"], trim_pct=20.0)
    assert exit_advisor.risk_off_subshare_text("not a list") is None
    assert exit_advisor.risk_off_subshare_text([None, ""]) is None
    for out in (got, exit_advisor.risk_off_subshare_text(["A", "B"])):
        assert "$" not in out and "**" not in out


# -- the Brief --------------------------------------------------------------------------------

def _build(port, **kw):
    return db.build_daily_briefing(
        port, [], [], [], [], _held(), None, 10000.0, _TODAY,
        fragility={"severity": "fragile"}, spy_trend_df=_SPY_DOWN, vix_level=14.0, **kw)


def _tiny_port(shares_by_ticker):
    """The `_port()` book (AAA..FFF, the top-three beta contributors AAA / BBB / CCC) as a
    Brief-ready frame, with the given tickers' share counts overridden (others hold 40)."""
    from tests.conftest import make_port_df
    base = _port()
    return make_port_df([
        {"ticker": r["Ticker"], "weight": r["Weight (%)"], "price": 100.0,
         "shares": shares_by_ticker.get(r["Ticker"], 40.0)}
        for _, r in base.iterrows()])


def test_the_brief_drops_a_sub_share_name_and_says_so():
    # AAA / BBB / CCC are the top three beta contributors; AAA holds 1 share (25% -> 0).
    res = _build(_tiny_port({"AAA": 1.0}), now_et=_NOW)
    ro = [i for i in res["act_today"] if i.get("kind") == "risk_off_derisk"]
    assert [c["ticker"] for c in ro] == ["BBB", "CCC"]           # no backfill from DDD
    assert res["risk_off_subshare"] == (
        "Risk-off de-risk: no trim on AAA: 25% of the position is under one whole share.")
    assert res["risk_off_armed"] is True


def test_the_brief_key_is_always_present_and_none_when_nobody_is_sub_share():
    res = _build(_tiny_port({}), now_et=_NOW)
    assert "risk_off_subshare" in res and res["risk_off_subshare"] is None


def test_every_top_name_sub_share_leaves_no_card_but_the_line():
    res = _build(_tiny_port({"AAA": 1.0, "BBB": 2.0, "CCC": 3.0}), now_et=_NOW)
    assert not [i for i in res["act_today"] if i.get("kind") == "risk_off_derisk"]
    assert res["risk_off_subshare"] == (
        "Risk-off de-risk: no trim on AAA, BBB, CCC: 25% of each position is under "
        "one whole share.")
    assert res["risk_off_armed"] is False


def test_a_sub_share_name_records_risk_off_false_in_the_sightings():
    res = _build(_tiny_port({"AAA": 1.0}), now_et=_NOW)
    by = {n["ticker"]: n for n in res["exit_sighting_inputs"]["names"]}
    assert by["AAA"]["risk_off"] is False                 # checked, not named: no kept card
    assert by["BBB"]["risk_off"] is True and by["CCC"]["risk_off"] is True


def test_the_brief_passes_the_kept_cards_to_the_sightings():
    src = (ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    call, = [c for c in ast.walk(ast.parse(src)) if isinstance(c, ast.Call)
             and isinstance(c.func, ast.Attribute) and c.func.attr == "sighting_inputs"]
    kw = next(k for k in call.keywords if k.arg == "risk_off_tickers")
    assert "_risk_off" in ast.unparse(kw.value)
    # the split runs right after the assessment, before the pool settles
    assert src.index("exit_advisor.split_subshare(") < src.index("risk_off_pool.settle_brief(")


# -- the 08:00 engine -------------------------------------------------------------------------

def _engine(port):
    ctx = {"ok": True, "errors": [], "port_df": port.copy(), "held_data": _held(),
           "fragility": {"severity": "fragile"}, "spy_6mo": None, "spy_1y": _SPY_DOWN,
           "vix": 14.0}
    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals", return_value=[]):
        return hae.compute_protective_alerts(_TODAY)


def test_the_engine_drops_the_sub_share_name_and_carries_the_line():
    res = _engine(_tiny_port({"AAA": 1.0}))
    ro = [a for a in res["alerts"] if a["kind"] == "risk_off_derisk"]
    assert [a["ticker"] for a in ro] == ["BBB", "CCC", "DDD"][:len(ro)] and ro
    assert "AAA" not in [a["ticker"] for a in ro]
    assert res["risk_off_subshare"] == (
        "Risk-off de-risk: no trim on AAA: 25% of the position is under one whole share.")


def test_the_engine_payload_key_is_none_when_nobody_is_sub_share():
    assert _engine(_tiny_port({}))["risk_off_subshare"] is None


# -- the cron footer --------------------------------------------------------------------------

def test_the_cron_footer_carries_the_subshare_line_when_an_email_goes_for_another_reason(
        monkeypatch):
    from tests.test_sell_check_3c_c5 import _BREACH, _payload, _run_pm
    text = "Risk-off de-risk: no trim on AAA: 25% of the position is under one whole share."
    rc, sent, _saved, renders, notified = _run_pm(
        monkeypatch, _payload(alerts=[_BREACH], risk_off_subshare=text))
    assert rc == 0 and len(sent) == 1 and notified == []
    assert "🛡️ " + text in renders[0][1]["footer_lines"]


def test_the_subshare_line_is_not_a_failure_and_sends_nothing_alone(monkeypatch):
    from tests.test_sell_check_3c_c5 import _payload, _run_pm
    text = "Risk-off de-risk: no trim on AAA: 25% of the position is under one whole share."
    rc, sent, _saved, renders, notified = _run_pm(
        monkeypatch, _payload(risk_off_subshare=text))
    assert rc == 0 and sent == [] and renders == [] and notified == []


@pytest.mark.parametrize("val", [None, "", 5, ["x"]])
def test_a_missing_or_malformed_subshare_value_adds_no_footer_line(monkeypatch, val):
    from tests.test_sell_check_3c_c5 import _BREACH, _payload, _run_pm
    rc, sent, _saved, renders, _n = _run_pm(
        monkeypatch, _payload(alerts=[_BREACH], risk_off_subshare=val))
    assert rc == 0 and len(sent) == 1
    assert not any("no trim on" in str(x) for x in (renders[0][1]["footer_lines"] or []))


# -- the forward simulator --------------------------------------------------------------------

def test_forward_sim_takes_the_split_over_the_assessed_cards():
    src = (ROOT / "stock_analyzer" / "forward_sim.py").read_text(encoding="utf-8")
    calls = [c for c in ast.walk(ast.parse(src)) if isinstance(c, ast.Call)
             and isinstance(c.func, ast.Attribute) and c.func.attr == "split_subshare"]
    assert len(calls) == 1
    assert "assess_risk_off_derisk" in ast.unparse(calls[0])


# -- the cover note and the collapse module ---------------------------------------------------

def test_the_cover_note_no_longer_offers_a_tighter_stop():
    ro = {"exit": False, "shares": None, "risk_off": True}
    t = act_sell_cover.cover_note(act_sell_cover.STATE_UNKNOWN, "aaa", "beta trim", entry=ro)
    assert t.startswith("🏠 Today's Act Today de-risk trim on AAA isn't counted against this "
                        "beta trim. Do that first; ")
    assert "tighter stop" not in t and "tighten" not in t


def test_the_zero_share_rider_is_gone():
    src = (ROOT / "stock_analyzer" / "act_name_collapse.py").read_text(encoding="utf-8")
    assert "_RIDER_ZERO" not in src and "sizes less than one share" not in src


def test_no_user_facing_text_still_offers_to_tighten_the_stop_instead():
    for rel in ("stock_analyzer/exit_advisor.py", "stock_analyzer/act_sell_cover.py",
                "stock_analyzer/act_name_collapse.py"):
        txt = (ROOT / rel).read_text(encoding="utf-8").lower()
        assert "rather not sell" not in txt and "tighten the stop instead" not in txt, rel
    app = (ROOT / "app.py").read_text(encoding="utf-8").lower()
    assert "lets you tighten the stop instead of selling" not in app
    assert re.search(r"or tighten the stop", app) is None


# -- Part B: the tax note is gone; Part C / D / E: app.py wiring and text ---------------------

_APP = (ROOT / "app.py").read_text(encoding="utf-8")


def test_the_exit_card_tax_note_is_deleted_and_its_import_with_it():
    assert "_tax_exit_note_html" not in _APP and "Tax note:" not in _APP
    assert "Context only — the recommendation above is unchanged" not in _APP
    from tests._ast_cache import parse_file_cached
    tree = parse_file_cached(ROOT / "app.py")
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert "holding_period_status" not in imported
    # the 🧾 Tax page and tax_advisor keep the days-to-long-term facts
    tax = (ROOT / "stock_analyzer" / "tax_advisor.py").read_text(encoding="utf-8")
    assert "TAX_LONGTERM_WINDOW_DAYS" in tax


def test_home_captions_the_subshare_line_beside_the_unranked_one_and_the_schema_is_bumped():
    i = _APP.index('_ro_unr = _get_or_offline(_daily_brief, "risk_off_unranked")')
    j = _APP.index('_ro_sub = _get_or_offline(_daily_brief, "risk_off_subshare")')
    assert i < j < i + 1500
    seg = _APP[j:j + 300]
    assert 'isinstance(_ro_sub, str) and _ro_sub' in seg and 'st.caption("🛡️ " + _ro_sub)' in seg
    line = next(ln for ln in _APP.splitlines() if "_SYNTH_SCHEMA_VER = " in ln and "bumped:" in ln)
    # 70 -> 71 by ClusterWeightUncapped C2a, 71 -> 72 by C4b, 72 -> 73 by RiskOffRepeatsAfterLog C1:
    # batch 1d's entry is now the "was 70" link
    assert line.strip().startswith("_SYNTH_SCHEMA_VER = 86  # bumped: ")
    assert "; was 70: batch 1d: " in line
    assert "risk_off_subshare" in line.split("; was 70:")[1].split("; was 69:")[0]
    assert "; was 69: ReportDayAhead" in line


def test_the_leverage_lines_state_the_decision_and_no_longer_disclaim():
    # Home caption + Risk Analysis banner + (U2, 2026-12-23) Summary's Book Safety relay
    # + (LeverageReadoutStaleCashMix, 2026-12-28) 💰 Account's margin panel: one voice
    assert _APP.count("leverage_decision_text.decision_text(") == 4
    assert "Awareness only; this never changes a recommendation" not in _APP
    assert "Leverage — awareness only (not a gate)" not in _APP
    assert "so this never forces a trim" not in _APP
    assert '"**Leverage.** You\'re carrying a "' in _APP or 'f"**Leverage.** You\'re carrying a "' in _APP
    # `$` escaped before it reaches a markdown renderer, and no comparison here
    assert _APP.count('.replace("$", "\\\\$")') >= 2


def test_the_correlation_clusters_caption_relays_the_group_cap_decision():
    # C4a: the interim "No group decision" sentence is replaced by the group cap's own line
    assert "No group decision: the app has no cap on correlated groups yet." not in _APP
    assert "The app sets no limit on" not in _APP
    assert _APP.count("cluster_watch.group_line(") == 2


def test_the_user_guide_matches_the_new_behaviour():
    g = _APP[_APP.index('elif page == "📖 User Guide":'):]
    assert ("A risk-off de-risk card never counts as covering another trim: the other card is "
            "re-sized from your new book after the risk-off sale.") in g
    assert "lets you tighten the stop instead of selling" not in g
    assert "a modest trim *or* a tighter stop" not in g
    assert "the trim only" in g and "gets no card" in g and "under one whole share" in g
    assert "Tax note on exit cards" not in g
    assert "awareness (never a gate)" not in g and "pure awareness, never a gate" not in g
    assert "and your 2.25× leverage limit caps new buys" in g
    assert "above 3.0× account leverage it holds new-position sizes" not in g
    assert "No trim for leverage today." in g
    assert "There is no leverage trim rule yet" not in g
    assert "No group decision: the app has no cap on correlated groups yet." not in g
    assert "**Groups that move together are capped at 35% for buys:**" in g
    assert "There is no group trim." in g
    assert "It is awareness only; when it can't measure" not in g


# -- fix round: the forward simulator keeps the dropped names, the Fragility Scan says why -----

def test_forward_sim_dict_carries_the_subshare_list_end_to_end():
    from tests.test_forward_sim import _flat_frame, _held as _fs_held, _port_row, _scenario
    from stock_analyzer import forward_sim
    port_df = pd.DataFrame([_port_row(Ticker="BBB", Stop=1.0, Shares=3.0)])
    # a milder shock than the other tests: at -8 or worse this name is a full EXIT and excluded
    out = forward_sim.simulate(
        _scenario(-5.0), port_df, {"BBB": _fs_held(beta=1.5)}, spy_trend_df=_flat_frame(n=250),
        fragility={"severity": "fragile", "implied_move": -14.0, "pullback_pct": -10.0})
    ro = out["risk_off"]
    assert ro["armed"] is True and ro["cards"] == []          # 25% of 3 shares is 0 whole shares
    assert ro["subshare"] == ["BBB"]


def test_forward_sim_subshare_defaults_to_an_empty_list_when_not_armed():
    from tests.test_forward_sim import _flat_frame, _held as _fs_held, _port_row, _scenario
    from stock_analyzer import forward_sim
    out = forward_sim.simulate(
        _scenario(-1.0), pd.DataFrame([_port_row(Ticker="BBB")]), {"BBB": _fs_held(beta=1.5)},
        spy_trend_df=_flat_frame(n=250), fragility={"severity": "calm"})
    assert out["risk_off"]["subshare"] == []


def _fragility_block():
    i = _APP.index("# ── Risk-off overlay ──")
    j = _APP.index("# ── Per-position detail", i)
    return _APP[i:j]


def test_the_fragility_scan_prints_the_subshare_line_in_both_branches_and_gates_the_either_or():
    blk = _fragility_block()
    assert '_fs_ro.get("subshare")' in blk                         # an older dict reads as none
    assert "exit_advisor.risk_off_subshare_text(_fs_ro_sub)" in blk
    line = 'st.caption("🛡️ " + _fs_ro_sub_txt.replace("$", "\\\\$"))'
    assert blk.count(line) == 2, blk.count(line)
    # one in the empty-cards branch, one after the cards loop
    empty_i = blk.index('elif not _fs_ro["cards"]:')
    cards_i = blk.index("else:", empty_i)
    assert line in blk[empty_i:cards_i] and line in blk[cards_i:]
    # the "either the book does not read fragile, or ..." caption only when nothing was dropped
    assert 'elif not _fs_ro["cards"] and not _fs_ro_sub:' in blk
    either_i = blk.index("either the book does not read")
    gate_i = blk.index('elif not _fs_ro["cards"] and not _fs_ro_sub:')
    assert gate_i < either_i < empty_i


# -- the invariant split_subshare relies on, and the coordination registration ------------------

def test_a_zero_share_row_has_no_weight_and_gets_no_risk_off_card():
    port = _port()
    port.loc[port["Ticker"] == "AAA", ["Shares", "Weight (%)"]] = [0.0, 0.0]
    cards = _assess(port=port)
    assert "AAA" not in [c["ticker"] for c in cards] and cards
    # portfolio.py derives Market Value (and so Weight) from the same share count it stores in
    # both "Shares" and "Shares Exact"
    src = (ROOT / "stock_analyzer" / "portfolio.py").read_text(encoding="utf-8")
    assert '"Shares Exact": float(shares)' in src and '"Market Value": market_val' in src


def test_risk_analysis_surface_reads_the_budget_cache():
    from stock_analyzer import coord_freshness as cf
    assert "_new_position_budget_cache" in cf.SURFACE_KEYS["ra"]
    assert "_new_position_budget_cache" in cf.PORTFOLIO_DEPENDENT_KEYS

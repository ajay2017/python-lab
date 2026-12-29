"""LeverageLimits follow-up U2 (docs/plans/leverage-limits-b.md Q8): the retired 2.0x reference.

Leg A: the Performance Review count of days over a reference multiple is re-pointed to the
leverage limit (`LEVERAGE_LIMIT_X`, inclusive) and every caller passes the limit.
Leg B: 🧾 Summary's Book Safety card drops the giveback disclosure (its "$X smaller / more cash"
lines modelled paying the loan down) and states the leverage limit's decision once, with the
same words as Home (`leverage_decision_text`); the strip is amber only while the limit holds
new buys; the Leverage tooltip no longer says "awareness only".

app.py is never imported by a test: its wiring is pinned by AST / source reads.
"""
from __future__ import annotations

import ast
import re
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import (
    constants, coord_freshness, leverage_decision_text as ldt, leverage_limits,
    period_attribution as pa, summary_view,
)
from stock_analyzer.constants import (
    FRAGILITY_PULLBACK_PCT, LEVERAGE_LIMIT_X, MARGIN_MAINTENANCE_RATE,
)
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
APP_PY = ROOT / "app.py"
APP_SRC = APP_PY.read_text(encoding="utf-8")
TODAY = "2026-12-23"
# the old name, built from pieces so this file itself never carries the token
OLD_PARAM = "reference" + "_leverage"
OLD_CONST = "LEVERAGE_" + "REFERENCE_TARGET"
OLD_KEY = "days_above" + "_reference"


# ── Leg A: the count ─────────────────────────────────────────────────────────

def _df(levs):
    rows = []
    for i, lv in enumerate(levs):
        rows.append({"snapshot_date": date(2026, 12, 14 + i).isoformat(), "leverage": lv,
                     "call_distance_pct": -20.0, "cushion": 1000.0, "maintenance_rate": 0.25})
    return pd.DataFrame(rows)


PS, PE = date(2026, 12, 14), date(2026, 12, 18)


def test_a_close_at_exactly_the_limit_is_counted():
    s = pa.leverage_section(_df([2.24, 2.25, 2.26]), PS, PE, 2.25)
    assert s["days_at_or_above_limit"] == 2           # 2.25 itself counts (G-38 inclusive)
    assert s["limit"] == 2.25
    assert OLD_KEY not in s


def test_just_under_the_limit_is_not_counted():
    s = pa.leverage_section(_df([2.2499, 1.0]), PS, PE, 2.25)
    assert s["days_at_or_above_limit"] == 0


def test_empty_and_offline_carry_the_limit_and_a_zero_count_on_empty():
    empty = pa.leverage_section(_df([2.5]), date(2026, 1, 5), date(2026, 1, 9), 2.25)
    assert empty["status"] == "empty"
    assert empty["days_at_or_above_limit"] == 0 and empty["limit"] == 2.25
    off = pa.leverage_section(None, PS, PE, 2.25)
    assert off["status"] == "offline" and off["limit"] == 2.25
    assert off["days_at_or_above_limit"] is None


# ── Leg A: the tile label, CSV row and markdown line ─────────────────────────

def test_tile_label_prints_the_limit_with_two_decimals_never_one():
    lev = pa.leverage_section(_df([2.0, 2.3]), PS, PE, LEVERAGE_LIMIT_X)
    t = pa.leverage_tiles(lev)
    assert t["days_label"] == (
        f"Closes at or above your {leverage_limits.limit_text(LEVERAGE_LIMIT_X)}× buy limit")
    assert "2.25×" in t["days_label"]
    assert "2.2×" not in t["days_label"]               # the f"{2.25:.1f}" trap
    assert t["days_value"] == "1 of 2"


def test_tile_label_is_built_even_when_the_section_is_offline_or_missing():
    for lev in (pa.leverage_section(None, PS, PE, 2.25), None, {"status": "offline"}):
        t = pa.leverage_tiles(lev)
        assert t["days_value"] == "unknown"
        assert "buy limit" in t["days_label"] and "2.25×" in t["days_label"]


def test_tile_help_says_the_limit_is_new_and_earlier_closes_are_for_comparison():
    t = pa.leverage_tiles(pa.leverage_section(_df([2.3]), PS, PE, 2.25))
    assert "2026-12-23" in t["days_help"]
    assert "comparison" in t["days_help"]


def _report(levs):
    lev = pa.leverage_section(_df(levs), PS, PE, 2.25)
    rec = {"status": "ok", "d0": PS, "d1": PE}
    return {"period_start": PS, "period_end": PE, "recon": rec, "leverage": lev}


def test_csv_row_and_markdown_line_name_the_limit_and_not_a_reference():
    rep = _report([2.0, 2.25, 2.4])
    df = pa.format_period_csv(rep)
    row = df[df["item"] == "closes_at_or_above_leverage_limit"]
    assert len(row) == 1
    assert row.iloc[0]["value"] == 2 and "2.25" in row.iloc[0]["note"]
    assert OLD_KEY not in set(df["item"])
    md = pa.format_period_markdown(rep)
    assert "closes at or above your 2.25× buy limit: 2 of 3 recorded" in md
    assert "reference" not in md.lower()
    assert "reference" not in " ".join(df["item"].astype(str)).lower()


# ── Leg A: the parameter is renamed everywhere and every caller passes the limit ─

def _py_files():
    for sub in ("stock_analyzer", "scripts", "tests"):
        yield from (ROOT / sub).rglob("*.py")
    yield ROOT / "app.py"
    yield ROOT / "cron_runner.py"


def test_the_old_parameter_name_and_constant_survive_nowhere_in_code():
    bad = []
    for p in _py_files():
        txt = p.read_text(encoding="utf-8")
        for needle in (OLD_PARAM, OLD_CONST, OLD_KEY):
            if needle in txt:
                bad.append(f"{p.relative_to(ROOT)}: {needle}")
    assert not bad, bad


def test_the_constant_is_gone():
    assert not hasattr(constants, OLD_CONST)


def _kw_names(call):
    return {k.arg: ast.unparse(k.value) for k in call.keywords}


def _calls_named(tree, attr):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute) and n.func.attr == attr]


def test_every_production_caller_passes_the_limit_constant():
    app_calls = _calls_named(shared_tree(APP_PY), "compute_period_core")
    assert len(app_calls) == 2, "Performance Review + Weekly Debrief Generate Now"
    cron = _calls_named(shared_tree(ROOT / "cron_runner.py"), "compute_period_core")
    assert len(cron) == 1, "the Sunday weekly debrief lane"
    sc = _calls_named(shared_tree(ROOT / "stock_analyzer" / "scorecard_inputs.py"),
                      "leverage_verdict")
    assert len(sc) == 1, "the scorecard's leverage line"
    for c in app_calls + cron + sc:
        assert _kw_names(c).get("leverage_limit") == "LEVERAGE_LIMIT_X", ast.unparse(c)[:120]


def test_the_tile_label_reads_the_section_not_a_constant_in_app():
    assert '_pl_t["days_label"]' in APP_SRC
    assert '_pl_t["days_help"]' in APP_SRC


# ── Leg B: Summary relays the decision ───────────────────────────────────────

def _summary_block():
    start = APP_SRC.index('elif page == "🧾 Summary":')
    end = APP_SRC.index("\nelif page == ", start + 10)
    return APP_SRC[start:end]


def test_app_has_no_giveback_call_left():
    assert "leverage_giveback." not in APP_SRC
    assert "disclosure_lines(" not in APP_SRC
    # LeverageLimits C4b: the Leverage tooltip is built from the live drawdown-tier constants
    # (LEVERAGE_GIVEBACK_DRAWDOWN_PCT / _LOOKBACK_DAYS are gate inputs now), so only the two
    # retired state-machine constants must stay out of app.py.
    assert "LEVERAGE_GIVEBACK_MIN_HISTORY_DAYS" not in APP_SRC
    assert "LEVERAGE_GIVEBACK_CONFIRM_DAYS" not in APP_SRC


def _decision_calls(tree):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute) and n.func.attr == "decision_text"
            and isinstance(n.func.value, ast.Name) and n.func.value.id == "leverage_decision_text"]


def test_decision_text_is_called_four_times_in_app():
    # + 💰 Account by LeverageReadoutStaleCashMix (adversarial 6: one voice, the same relay)
    assert len(_decision_calls(shared_tree(APP_PY))) == 4, "Home + Risk Analysis + Summary + Account"


def _summary_ast():
    for n in ast.walk(shared_tree(APP_PY)):
        if (isinstance(n, ast.If) and isinstance(n.test, ast.Compare)
                and ast.unparse(n.test) == "page == '🧾 Summary'"):
            # the BODY only: an `elif` chain nests every later page in `.orelse`
            return ast.Module(body=n.body, type_ignores=[])
    raise AssertionError("Summary page branch not found")


def test_summary_relay_is_inside_the_safety_container_masked_and_dated():
    summ = _summary_ast()
    calls = _decision_calls(summ)
    assert len(calls) == 1
    c = calls[0]
    # inside `with st.container(..., key="sm_safety")`
    inside = False
    for w in (n for n in ast.walk(summ) if isinstance(n, ast.With)):
        if 'key=\'sm_safety\'' in ast.unparse(w.items[0].context_expr) and c in list(ast.walk(w)):
            inside = True
    assert inside, "the relay must sit in the Book Safety container"
    assert ast.unparse(c.args[1]) == "_today_et().isoformat()"
    mask = next(k for k in c.keywords if k.arg == "mask")
    assert ast.unparse(mask.value) == "bool(st.session_state.get('_privacy', True))"


def test_summary_reads_the_budget_cache_absent_vs_published_none():
    block = _summary_block()
    assigns = [n for n in ast.walk(_summary_ast()) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_sm_budget" for t in n.targets)]
    assert len(assigns) == 1, "the Summary budget read"
    read = ast.unparse(assigns[0].value)
    # absent -> NOT_BUILT; present (even a published None) -> _get_or_offline
    assert "_get_or_offline(st.session_state, '_new_position_budget_cache')" in read
    assert "'_new_position_budget_cache' in st.session_state" in read
    assert "leverage_decision_text.NOT_BUILT" in read
    # the one allowed `in session_state` test explains itself
    assert "absent" in block[:block.index("_sm_budget =")].lower().split("ZONE 1")[-1]


def test_summary_strip_receives_the_budget_cache_and_todays_date():
    summ = _summary_ast()
    bs = [n for n in ast.walk(summ) if isinstance(n, ast.Call)
          and isinstance(n.func, ast.Attribute) and n.func.attr == "book_safety"]
    assert len(bs) == 1
    kw = _kw_names(bs[0])
    assert kw.get("budget_cache") == "_sm_budget"
    assert kw.get("today_iso") == "_today_et().isoformat()"


def test_summary_block_never_compares_a_constant_for_the_leverage_limit():
    block = _summary_block()
    assert "LEVERAGE_LIMIT_X" not in block


def test_summary_surface_registers_the_budget_cache():
    assert "_new_position_budget_cache" in coord_freshness.SURFACE_KEYS["sm"]


# ── NOT_BUILT vs a published None ─────────────────────────────────────────────

def test_not_built_sentinel_reads_hasnt_been_built_and_none_reads_couldnt_be_checked():
    built = ldt.decision_text(ldt.NOT_BUILT, TODAY)
    assert "hasn't been built yet" in built and "open 🏠 Home" in built
    none = ldt.decision_text(None, TODAY)
    assert "couldn't be checked" in none and "hasn't been built" not in none


def test_not_built_with_mask_and_holds_buys():
    assert "hasn't been built yet" in ldt.decision_text(ldt.NOT_BUILT, TODAY, mask=True)
    assert ldt.holds_buys(ldt.NOT_BUILT, TODAY) is True


def test_not_built_does_not_disturb_a_real_cache():
    ok = {"state": "ok", "day": TODAY, "leverage": 1.5, "leverage_max": 2.25,
          "leverage_left": 500.0, "basis_source": "journal"}
    assert "room for about $500" in ldt.decision_text(ok, TODAY)
    assert "$500" not in ldt.decision_text(ok, TODAY, mask=True)


# ── Leg B: the strip's tone ──────────────────────────────────────────────────

def _lev(debit=6000, equity=10000, net_capital=4000):
    return {"levered": True, "margin_debit": debit, "equity": equity,
            "net_capital": net_capital, "ratio": equity / net_capital, "stale": False,
            "cash_seen": True}


def _strip(lev, budget=None, today=TODAY, drift=None):
    return summary_view.book_safety(
        lev, drift, maintenance_rate=MARGIN_MAINTENANCE_RATE,
        fragility_pullback_pct=FRAGILITY_PULLBACK_PCT,
        budget_cache=budget, today_iso=today)


def _ok(left):
    return {"state": "ok", "day": TODAY, "leverage": 1.8, "leverage_max": 2.25,
            "leverage_left": left, "basis_source": "journal"}


def test_levered_strip_is_amber_when_the_limit_holds_buys():
    called = {"state": "called", "called_by": leverage_limits.CALLED_BY, "day": TODAY}
    for budget in (called, _ok(0.0), _ok(-5.0)):
        assert _strip(_lev(), budget)["level"] == "amber"


def test_levered_strip_is_not_amber_when_there_is_room_left():
    out = _strip(_lev(), _ok(0.01))                    # the boundary: any room above zero
    assert out["level"] == "green"
    assert "levered" in out["headline"].lower()


def test_levered_strip_stays_amber_when_the_decision_cannot_be_read():
    for budget in (None, ldt.NOT_BUILT, "junk", {"state": "ok", "day": "2026-12-22",
                                                 "leverage_left": 900.0},
                   {"state": "ok", "day": TODAY}, _ok(float("nan"))):
        assert _strip(_lev(), budget)["level"] == "amber", budget


def test_red_states_are_unchanged_by_room_under_the_limit():
    room = _ok(5000.0)
    in_call = _strip(_lev(debit=8000, equity=10000, net_capital=2000), room)
    assert in_call["level"] == "red" and in_call["in_call"] is True
    near = _strip(_lev(debit=6800, equity=10000, net_capital=3200), room)
    assert near["level"] == "red"
    drifted = _strip(_lev(), room, drift={"state": "drift"})
    assert drifted["level"] == "red" and drifted["headline"] == "Broker position drift"


def test_unknown_and_unlevered_states_are_unchanged():
    room = _ok(5000.0)
    assert _strip(None, room)["level"] == "unknown"
    stale = dict(_lev(), stale=True)
    assert _strip(stale, room)["level"] == "unknown"
    unlevered = {"levered": False, "margin_debit": 0.0, "equity": 100.0, "net_capital": 100.0,
                 "ratio": 1.0, "stale": False, "cash_seen": True}
    assert _strip(unlevered, room)["level"] == "green"
    assert _strip(unlevered, None)["level"] == "green"


def test_default_call_without_the_budget_keeps_todays_amber():
    out = summary_view.book_safety(
        _lev(), None, maintenance_rate=MARGIN_MAINTENANCE_RATE,
        fragility_pullback_pct=FRAGILITY_PULLBACK_PCT)
    assert out["level"] == "amber"


# ── Leg B: the tooltip ───────────────────────────────────────────────────────

def _tip_node():
    tree = shared_tree(APP_PY)
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "_TIPS" for t in n.targets):
            d = n.value
            for k, v in zip(d.keys, d.values):
                if isinstance(k, ast.Constant) and k.value == "Leverage":
                    return v
    raise AssertionError("_TIPS['Leverage'] not found")


def test_leverage_tooltip_states_the_limit_through_limit_text_not_a_typed_number():
    node = _tip_node()
    src = ast.unparse(node)
    assert "leverage_limits.limit_text(LEVERAGE_LIMIT_X)" in src
    strings = " ".join(c.value for c in ast.walk(node)
                       if isinstance(c, ast.Constant) and isinstance(c.value, str))
    assert "wareness only" not in strings
    assert "2.25" not in strings and "2.0" not in strings
    assert re.search(r"no new buy", strings, re.I)
    # limit_text must be importable above _TIPS
    assert APP_SRC.index("from stock_analyzer import leverage_limits") < APP_SRC.index("\n_TIPS = {")


# ── the owner-stance phrase guard over every new / edited string ─────────────

_BANNED = ("pay down", "paid down", "smaller", "more cash", "reduce", "reference",
           "awareness only")


def _strings_in(node):
    return " ".join(c.value for c in ast.walk(node)
                    if isinstance(c, ast.Constant) and isinstance(c.value, str)).lower()


def test_phrase_guard_on_the_tooltip_label_help_and_summary_relay():
    texts = [_strings_in(_tip_node())]
    t = pa.leverage_tiles(pa.leverage_section(_df([2.3]), PS, PE, 2.25))
    texts += [t["days_label"].lower(), t["days_help"].lower(), t["days_delta"].lower()]
    # the relay's own words come from leverage_decision_text; the Summary block adds none
    texts.append(ldt.decision_text(ldt.NOT_BUILT, TODAY).lower())
    for text in texts:
        for phrase in _BANNED:
            assert phrase not in text, (phrase, text[:80])


def test_summary_block_adds_no_banned_phrase_outside_comments_and_the_guide():
    summ = _summary_ast()
    relay_strings = []
    for call in _decision_calls(summ):
        relay_strings.append(_strings_in(call))
    assert all(p not in " ".join(relay_strings) for p in _BANNED)
    # the removed disclosure's wording is gone from the whole Summary branch
    text = _strings_in(summ)
    for phrase in ("pay down", "paid down", "more cash", "awareness only"):
        assert phrase not in text, phrase

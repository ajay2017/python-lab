"""BuyWindowSplit Part 2 C3b-4 / C3b-5: AST pins on app.py's Watchlist-lane wiring and render.

No test imports app.py: these walk its syntax tree (the repo's established style). They pin the
shape the design record requires: every budget republish passes the lane inputs, ONE allocations
read and ONE trades read feed the lane decision and the post-pass, the lane builders write no
database row, the lane block draws right after Grow Today, and the registry knows the new cache.
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from stock_analyzer import coord_freshness
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_TREE = shared_tree(_ROOT / "app.py")

_LANE_FNS = ("_home_lane_inputs", "_lane_inputs_from_cache", "_lane_record_read",
             "_render_watchlist_lane")


def _fn(name):
    hits = [n for n in ast.walk(_TREE)
            if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(hits) == 1, (name, len(hits))
    return hits[0]


def _name(call):
    f = call.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return None


def _calls(node, name):
    return [n for n in ast.walk(node) if isinstance(n, ast.Call) and _name(n) == name]


def _publish_calls():
    """[(enclosing top-level function name or None, call)] for every budget republish."""
    out = []
    for top in _TREE.body:
        owner = top.name if isinstance(top, ast.FunctionDef) else None
        for n in ast.walk(top):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                    and n.func.id == "_publish_new_position_budget"):
                out.append((owner, n))
    return out


def _kw(call, key):
    hits = [k.value for k in call.keywords if k.arg == key]
    return hits[0] if hits else None


# ── 1 + 2: every republish passes the lane inputs ───────────────────────────
def test_every_publish_site_passes_a_lane_inputs_keyword():
    sites = _publish_calls()
    assert len(sites) == 4
    for _owner, c in sites:
        assert _kw(c, "lane_inputs") is not None, ast.unparse(c)[:80]


def test_the_two_home_sites_build_the_lane_and_the_trade_and_release_sites_read_the_cache():
    sites = _publish_calls()
    home = [c for owner, c in sites if owner is None]
    other = {owner: c for owner, c in sites if owner is not None}
    assert len(home) == 2
    for c in home:
        v = _kw(c, "lane_inputs")
        assert isinstance(v, ast.Call) and _name(v) == "_home_lane_inputs"
        assert len(v.args) == 6
        assert ast.unparse(v.args[0]) == "_daily_brief_raw"
        assert ast.unparse(v.args[1]) == "port_df"
        assert ast.unparse(v.args[2]) == "_port_risk"
        assert ast.unparse(v.args[4]) == "_market_context"
        assert ast.unparse(v.args[5]) == "_macro_events"
    # the group read: the displayed Brief's on the memo-HIT path, this run's on the MISS path
    assert sorted(ast.unparse(_kw(c, "lane_inputs").args[3]) for c in home) == ["_gc_pub_read", "_gc_read"]
    assert set(other) == {"_release_budget_allocation_ui", "_refresh_portfolio_cache_after_trade"}
    for c in other.values():
        v = _kw(c, "lane_inputs")
        assert isinstance(v, ast.Call) and _name(v) == "_lane_inputs_from_cache" and not v.args


# ── 3: one allocations read and one trades read, shared ─────────────────────
def test_publish_reads_allocations_and_trades_once_and_shares_them():
    fn = _fn("_publish_new_position_budget")
    a_reads = _calls(fn, "_budget_strict_allocations")
    t_reads = _calls(fn, "_budget_strict_trades")
    assert len(a_reads) == 1 and len(t_reads) == 1 and not a_reads[0].args and not t_reads[0].args
    assigns = {id(n.value): n.targets[0].id for n in ast.walk(fn)
               if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
    a, t = assigns[id(a_reads[0])], assigns[id(t_reads[0])]
    (decide,) = _calls(fn, "decide")
    assert isinstance(decide.args[8], ast.Name) and decide.args[8].id == a
    (post,) = _calls(fn, "postpass")
    assert isinstance(post.args[2], ast.Name) and post.args[2].id == t
    assert isinstance(post.args[3], ast.Name) and post.args[3].id == a
    (held,) = _calls(fn, "_lane_held_sold")
    assert isinstance(held.args[1], ast.Name) and held.args[1].id == t
    (stamp,) = _calls(fn, "budget_alloc_stamp")
    assert isinstance(stamp.args[0], ast.Name) and stamp.args[0].id == a


def test_the_lane_leg_has_its_own_try_and_an_unread_fallback():
    fn = _fn("_publish_new_position_budget")
    tries = [n for n in ast.walk(fn) if isinstance(n, ast.Try)]
    assert tries, "the lane leg must be wrapped"
    body = ast.unparse(fn)
    assert 'merge_brief(raw_brief, {\'cards\': None})' in body
    assert "lane_inputs is not None" in body


def test_held_set_includes_todays_buys_and_the_sold_set_is_todays_sales():
    fn = _fn("_lane_held_sold")
    body = ast.unparse(fn)
    # WatchlistHeldSetIgnoresBroker A1: the held set is `_buy_held_now`'s (the cron's own builder:
    # holdings, today's buys and Robinhood's names), not `lane_held_set` over the priced frame
    assert "_buy_held_now" in body and "tickers_sold_on" in body
    assert not _calls(fn, "lane_held_set") and not _calls(fn, "buys_on_et_day")
    assert "held_now" in {a.arg for a in fn.args.kwonlyargs}
    assert "except Exception" in body and "return (None, None)" in body
    buy = _fn("_buy_held_now")
    assert "broker_held.held_state" in ast.unparse(buy) and "buys_on_et_day" in ast.unparse(buy)


def test_strict_allocations_take_an_optional_min_read_at():
    fn = _fn("_budget_strict_allocations")
    assert [a.arg for a in fn.args.args] == ["min_read_at"]
    assert fn.args.defaults and isinstance(fn.args.defaults[0], ast.Constant) \
        and fn.args.defaults[0].value is None
    assert '"read_at"' in ast.unparse(fn) or "'read_at'" in ast.unparse(fn)


# ── 4: the lane builders write no database row ──────────────────────────────
@pytest.mark.parametrize("name", _LANE_FNS)
def test_lane_functions_call_no_db_write(name):
    fn = _fn(name)
    bad = []
    for n in ast.walk(fn):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and isinstance(n.func.value, ast.Name) and n.func.value.id == "db"
                and n.func.attr.startswith(("save", "upsert", "insert", "delete", "update",
                                            "release", "write"))):
            bad.append(n.func.attr)
    # C3b-6: the card builder alone writes the lane's gate-ledger rows (source "app"; pinned in
    # tests/test_c3b6_lane_ledger.py); no recommendation-log or other row, anywhere in the lane
    if name == "_home_lane_inputs":
        bad = [b for b in bad if b != "save_gate_suppressions"]
    assert bad == []


# ── 5: the lane block draws right after Grow Today ──────────────────────────
def test_render_watchlist_lane_is_called_right_after_render_grow_today():
    found = 0
    for w in (n for n in ast.walk(_TREE) if isinstance(n, ast.With)):
        if not any(isinstance(i.context_expr, ast.Name) and i.context_expr.id == "_db_col_right"
                   for i in w.items):
            continue
        calls = [s.value for s in w.body if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call)]
        names = [_name(c) for c in calls]
        if "_render_grow_today" in names:
            i = names.index("_render_grow_today")
            assert names[i + 1] == "_render_watchlist_lane"
            assert ast.unparse(calls[i + 1].args[0]) == "_db_grow"
            found += 1
    assert found == 1


def test_the_lane_block_wraps_a_failure_and_escapes_text():
    fn = _fn("_render_watchlist_lane")
    body = ast.unparse(fn)
    assert "UNREAD_LINE" in body and "except Exception" in body
    assert "unsafe_allow_html" not in body
    assert "watchlist_lane_view.view(" in body
    assert "Not buying these today?" in body and "_wl_lane_release_" in body
    assert "_wl_lane_an_" in body and "_pending_page" in body
    assert "nav_page" not in body


# ── 6: one card builder ─────────────────────────────────────────────────────
def test_home_lane_inputs_builds_cards_with_the_one_card_builder():
    # C4c-0: the page's two-pass price check is `watchlist_card.build_checked`, reached through
    # `_watchlist_card_for` (the page calls the same helper): Home's lane builds no card itself
    fn = _fn("_home_lane_inputs")
    assert not _calls(fn, "build_card") and not _calls(fn, "build_checked")
    (card,) = _calls(fn, "_watchlist_card_for")
    assert ast.unparse(_kw(card, "recheck_lane")) == "False"
    (checked,) = _calls(_fn("_watchlist_card_for"), "build_checked")
    assert isinstance(checked.func, ast.Attribute) and ast.unparse(checked.func.value) == "watchlist_card"
    body = ast.unparse(fn)
    assert "_wl_lane_inputs_cache" in body and "_stamp_coord" in body


# ── 7: the registry ─────────────────────────────────────────────────────────
def test_the_lane_cache_is_registered_for_freshness():
    reg = coord_freshness.PORTFOLIO_DEPENDENT_KEYS["_wl_lane_inputs_cache"]
    assert reg["producer"] == "home" and reg["tier"] == coord_freshness.TIER_GATE
    assert coord_freshness._DIMENSION_LABELS["_wl_lane_inputs_cache"]


# ── C3b-5 render hooks on Grow's own rows ───────────────────────────────────
def test_grow_overflow_and_comp_unavail_relabel_from_the_lane():
    ov = _fn("_render_grow_overflow")
    assert "pacing_override" in ast.unparse(ov)
    cu = _fn("_render_grow_comp_unavail")
    assert [a.arg for a in cu.args.args] == ["comp_unavail", "lane"]
    assert "PACING_OVERRIDE_TEXT" in ast.unparse(cu)
    calls = [c for c in ast.walk(_TREE) if isinstance(c, ast.Call)
             and isinstance(c.func, ast.Name) and c.func.id == "_render_grow_comp_unavail"]
    assert len(calls) == 2
    for c in calls:
        assert ast.unparse(_kw(c, "lane")) == "grow.get('watchlist_lane')"


def test_grows_release_popover_leaves_out_the_lanes_holders_when_the_lane_is_wired():
    fn = _fn("_render_grow_today")
    body = ast.unparse(fn)
    assert "'watchlist_lane' in grow" in body
    assert "watchlist_lane.WATCHLIST_SOURCE" in body


def test_analysis_fundamentals_gap_call_passes_the_lane_member():
    src = (_ROOT / "app.py").read_text(encoding="utf-8")
    i = src.index("unverified_read.fundamentals_gap_text(")
    assert "lane_member=_da_entry.get('watchlist_lane_member')" in src[i:i + 600]


# ── fix round (Opus FIX-FIRST) ──────────────────────────────────────────────
def test_home_lane_inputs_never_reads_the_grow_list_of_the_previous_publish():
    fn = _fn("_home_lane_inputs")
    body = ast.unparse(fn)
    assert "_new_position_budget_cache" not in body and "_home_synth_cache" not in body
    assert not _calls(fn, "lane_budget")
    # C4c-0: the per-name `in_lane` read is `build_checked`'s; Home hands it NO Grow budget at all
    assert not _calls(fn, "in_lane")
    inp = [n for n in ast.walk(fn) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict)
           and any(isinstance(t, ast.Name) and t.id == "_home_inp" for t in n.targets)]
    assert len(inp) == 1
    pairs = {k.value: v for k, v in zip(inp[0].value.keys, inp[0].value.values)
             if isinstance(k, ast.Constant)}
    for key in ("lane_budget", "budget_raw"):
        assert isinstance(pairs[key], ast.Constant) and pairs[key].value is None, key


def test_an_unread_input_publishes_none_not_a_cardless_dict():
    fn = _fn("_home_lane_inputs")
    body = ast.unparse(fn)
    assert "= None if _unread else _pub" in body
    assert "_unread = _grow is None or _held is None or _sold is None or (_allocs is None)" in body


def test_cards_are_not_built_when_decide_would_never_read_them():
    fn = _fn("_home_lane_inputs")
    body = ast.unparse(fn)
    assert "_cards_unread" in body
    assert "isinstance(_grow.get('entry_hold'), dict)" in body
    assert "_grow.get('tone') == 'bear'" in body
    assert "session_phase.phase(_now)['phase'] != session_phase.OPEN" in body
    # the builder, the bundle load and the price cross-check all sit under `if not _cards_unread:`
    gate = [n for n in ast.walk(fn) if isinstance(n, ast.If)
            and ast.unparse(n.test) == "not _cards_unread"]
    assert len(gate) == 1
    for name in ("_watchlist_card_for", "_parallel_load_all"):
        assert _calls(gate[0], name), name
    # the per-ticker price cross-check is read inside the shared card helper (C4c-0)
    assert _calls(_fn("_watchlist_card_for"), "_price_xcheck_one")


def test_the_card_cache_key_carries_the_tone_read_time():
    body = ast.unparse(_fn("_home_lane_inputs"))
    assert "_tone_at = _get_or_offline(market_context, 'tone_read_at')" in body
    assert "_names, _tone_at)" in body


def test_the_lane_block_says_no_decision_for_a_brief_with_no_lane_key():
    body = ast.unparse(_fn("_render_watchlist_lane"))
    assert "isinstance(grow, dict) and grow" in body
    assert body.count("UNREAD_LINE") == 2

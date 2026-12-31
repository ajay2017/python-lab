"""WatchlistHeldSetIgnoresBroker A1 wiring pins (spec c:/tmp/planner_1230/whsib_a1_build_spec.md section 7
items 1-6, plus the argument-order half of item 7): app.py's Home reads the SAME held-for-buys function the
cron does, through the one helper `_buy_held_now`. AST pins on app.py through `tests._ast_cache.shared_tree`
(read-only tree, never mutated). The helper's value-level parity with the cron is in
tests/test_whsib_a1_held.py. No app.py import."""
import ast
import pathlib

import pytest

from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP = ROOT / "app.py"
ENGINE = ROOT / "stock_analyzer" / "headless_alert_engine.py"
SCHEMA_LINE_KEY = "WatchlistHeldSetIgnoresBroker A1"


def _tree(path=APP):
    return shared_tree(path)


def _fn(tree, name):
    for n in ast.walk(tree):
        if isinstance(n, ast.FunctionDef) and n.name == name:
            return n
    raise AssertionError(f"{name} is not defined")


def _dotted(node):
    """`a.b.c` for a Name / Attribute chain, else ''."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def _calls(node, *names):
    """Every Call under `node` whose dotted function name ends with one of `names`."""
    out = []
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            d = _dotted(n.func)
            if d and any((d.endswith(nm) if "." in nm else (d == nm or d.endswith("." + nm)))
                         for nm in names):
                out.append(n)
    return out


def _kw(call, name):
    for k in call.keywords:
        if k.arg == name:
            return k.value
    return None


def _u(node):
    """Unparsed source with a single quote style, so `_f255_nc["acct"]` pins either way."""
    return ast.unparse(node).replace('"', "'") if node is not None else ""


def _ids(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} if node is not None else set()


def _assigns(tree, name):
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in n.targets):
            out.append(n)
    return out


# ── 1. the helper ────────────────────────────────────────────────────────────

def test_1_buy_held_now_calls_held_state_and_never_reads_the_strict_trades_itself():
    fn = _fn(_tree(), "_buy_held_now")
    assert _calls(fn, "broker_held.held_state"), "the helper must call broker_held.held_state"
    assert not _calls(fn, "_budget_strict_trades"), "the caller's frame only (spec N1)"
    # the caller passes its own strict frame; the keyword-only knobs of the spec
    assert [a.arg for a in fn.args.args] == ["trades"]
    assert {a.arg for a in fn.args.kwonlyargs} == {"price_map", "cash_rec"}


def test_1_buy_held_now_has_no_snapshot_short_circuit():
    fn = _fn(_tree(), "_buy_held_now")
    for n in ast.walk(fn):
        if isinstance(n, ast.Compare) and any(isinstance(c, ast.Constant) and c.value is None
                                              for c in n.comparators):
            assert "snapshot" not in _u(n.left), "no `if snapshot is None` short-circuit (unlike the cron)"


def _positional_and_kw(call):
    return [_u(a) for a in call.args], [k.arg for k in call.keywords]


def test_1_the_app_calls_held_state_with_the_crons_argument_order():
    app_call = _calls(_fn(_tree(), "_buy_held_now"), "broker_held.held_state")[0]
    cron_call = _calls(_fn(_tree(ENGINE), "_build_held_for_buys"), "broker_held.held_state")[0]
    app_pos, app_kw = _positional_and_kw(app_call)
    cron_pos, cron_kw = _positional_and_kw(cron_call)
    assert len(app_pos) == len(cron_pos) == 7
    assert app_kw == cron_kw == ["holding_tickers", "bought_today", "price_map", "rows_unreadable"]
    # the same seven slots: snapshot, holdings, trades frame, connection, cash row, now, stale hours
    for i, word in enumerate(("snapshot", "holdings", "trades_df", "conn", "cash", "_now_et", None)):
        if word is not None:
            assert word in app_pos[i], (i, app_pos[i])
    assert app_pos[6] == cron_pos[6] == "SNAPTRADE_BALANCE_STALE_HOURS"
    # the excusal frame is the SESSION frame (HEAD's Home verdict), not the strict caller frame
    assert "trades_df" in app_pos[2] and "session_state" in app_pos[2]


# ── 2. A-0: Home's F-323 verdict ─────────────────────────────────────────────

def test_2_home_verdict_comes_from_buy_held_now_with_cash_rec_and_price_map():
    tree = _tree()
    homes = [c for c in _calls(tree, "_buy_held_now")
             if c.args and _u(c.args[0]) == "_hd_trades"]
    assert len(homes) == 1, "exactly one Home call: _buy_held_now(_hd_trades, ...)"
    call = homes[0]
    assert _u(_kw(call, "cash_rec")) == "_f255_nc['acct']"
    assert _kw(call, "price_map") is not None
    drift = [a for a in _assigns(tree, "_drift_verdict") if "_bh_home" in _ids(a.value)]
    assert drift, "_drift_verdict must be read from _bh_home['verdict']"


def test_2_no_direct_drift_excuses_or_decide_drift_banner_call_remains_in_app():
    tree = _tree()
    assert not _calls(tree, "drift_excuses"), "the Home drift block's excusal now lives in broker_held"
    assert not _calls(tree, "decide_drift_banner"), "the verdict is broker_held.drift_verdict's"


def test_2_bh_home_is_initialised_before_the_try_and_before_the_first_brief_build():
    tree = _tree()
    first_build = min(c.lineno for c in _calls(tree, "build_daily_briefing"))
    home_call = [c for c in _calls(tree, "_buy_held_now") if c.args and _u(c.args[0]) == "_hd_trades"][0]
    assigns = sorted(a.lineno for a in _assigns(tree, "_bh_home"))
    assert len(assigns) >= 2, "an exception-shape initialiser plus the real assignment"
    assert assigns[0] < home_call.lineno < first_build
    assert all(ln < first_build for ln in assigns)


# ── 3 + 4. A-a: Grow Today's held set and the memo signature ─────────────────

def test_3_both_build_daily_briefing_calls_pass_the_held_set_and_its_unread_cause():
    calls = _calls(_tree(), "build_daily_briefing")
    assert len(calls) == 2
    for c in calls:
        assert _u(_kw(c, "held_extra")) == "_bh_held_set"
        assert _u(_kw(c, "held_unread")) == "_bh_held_why"


def test_4_the_synth_signature_carries_the_held_set_and_the_unread_cause():
    sigs = _assigns(_tree(), "_synth_sig")
    assert sigs
    ids = _ids(sigs[0].value)
    assert "_bh_held_set" in ids and "_bh_held_why" in ids


def test_4_the_synth_schema_version_is_bumped_for_a1():
    src = APP.read_text(encoding="utf-8")
    line = next(ln for ln in src.splitlines() if ln.strip().startswith("_SYNTH_SCHEMA_VER = ")
                and "bumped:" in ln)
    ver = int(line.split("=")[1].split("#")[0])
    assert ver >= 92
    assert f"; was 92: {SCHEMA_LINE_KEY}" in line   # 92 -> 93 by D1 C6 (D2): A1's reason is now the "was 92:" link


# ── 5. A-b: Home's ETF resolver ──────────────────────────────────────────────

def test_5_the_etf_resolver_reads_the_helpers_held_set():
    calls = _calls(_tree(), "resolve_etf_candidates")
    assert len(calls) == 1
    assert len(calls[0].args) >= 2 and "_bh_held_set" in _ids(calls[0].args[1])


# ── 6. A-c: the Watchlist lane's held set ────────────────────────────────────

def test_6_lane_held_sold_reads_the_helper_not_the_port_frame():
    fn = _fn(_tree(), "_lane_held_sold")
    assert not _calls(fn, "lane_held_set"), "held comes from broker_held through _buy_held_now"
    assert "held_now" in {a.arg for a in fn.args.kwonlyargs}
    assert _calls(fn, "_buy_held_now") or "held_now" in _ids(fn)
    assert _calls(fn, "_buy_held_now"), "with no held_now the helper rebuilds"


def test_6_the_home_lane_callers_pass_held_now():
    tree = _tree()
    for name in ("_home_lane_inputs", "_publish_new_position_budget"):
        fn = _fn(tree, name)
        assert "held_now" in {a.arg for a in fn.args.args + fn.args.kwonlyargs}, name
        inner = _calls(fn, "_lane_held_sold")
        assert inner, name
        for c in inner:
            assert _u(_kw(c, "held_now")) == "held_now", name
    # every Home call that builds the lane inputs hands the helper's result through
    lane_calls = _calls(tree, "_home_lane_inputs")
    assert len(lane_calls) == 2
    for c in lane_calls:
        assert _u(_kw(c, "held_now")) == "_bh_home"
    for c in _calls(tree, "_publish_new_position_budget"):
        li = _kw(c, "lane_inputs")
        if isinstance(li, ast.Call) and _dotted(li.func) == "_home_lane_inputs":
            assert _u(_kw(c, "held_now")) == "_bh_home"


# ── 7. Rebalance plan redeploy (Opus review blocker): the Act Today sector card's redeploy ──────

def _redeploy_calls(tree):
    return _calls(tree, "_redeploy_buy_check")


def test_7_redeploy_buy_check_takes_held_extra_and_unions_it_only_when_the_book_is_read():
    fn = _fn(_tree(), "_redeploy_buy_check")
    assert "held_extra" in {a.arg for a in fn.args.kwonlyargs}
    kwdefaults = dict(zip([a.arg for a in fn.args.kwonlyargs], fn.args.kw_defaults))
    assert _u(kwdefaults["held_extra"]) == "None"
    # the union sits right after `_rb_held = redeploy_buy_check.held_tickers(...)`, under a guard that
    # keeps an unreadable (None) book None, so it still holds
    assigns = [a for a in ast.walk(fn) if isinstance(a, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_rb_held" for t in a.targets)]
    assert len(assigns) == 2
    assert "held_tickers" in _u(assigns[0].value)
    guard = [n for n in ast.walk(fn) if isinstance(n, ast.If) and assigns[1] in n.body]
    assert len(guard) == 1
    test = _u(guard[0].test)
    assert "_rb_held is not None" in test and "held_extra is not None" in test
    assert "held_extra" in _ids(assigns[1].value) and "_rb_held" in _ids(assigns[1].value)


def test_7_the_home_pick_lane_call_passes_the_helpers_held_set():
    picks = [c for c in _redeploy_calls(_tree()) if _u(_kw(c, "lane")) == "'pick'"]
    assert len(picks) == 1
    assert _u(_kw(picks[0], "held_extra")) == "_bh_held_set"


def test_7_the_home_redeploy_pool_held_set_is_unioned_with_the_helpers_held_set():
    tree = _tree()
    unions = [a for a in ast.walk(tree) if isinstance(a, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == "_held_set" for t in a.targets)
              and "_bh_held_set" in _ids(a.value)]
    assert len(unions) == 1
    assert "_held_set" in _ids(unions[0].value)
    guard = [n for n in ast.walk(tree) if isinstance(n, ast.If) and unions[0] in n.body]
    assert len(guard) == 1 and "_bh_held_set is not None" in _u(guard[0].test)
    # it sits after the fallback, before the pool is built from `_held_set`
    pool = [c for c in _calls(tree, "diversifying_candidate_pool")
            if len(c.args) >= 2 and _u(c.args[1]) == "_held_set"]
    assert pool and unions[0].lineno < min(c.lineno for c in pool)


def test_7_the_signals_buy_check_call_does_not_pass_held_extra_a2_scope():
    sg = [c for c in ast.walk(_tree()) if isinstance(c, ast.Assign)
          and any(isinstance(t, ast.Name) and t.id == "_sg_buy_check" for t in c.targets)
          and isinstance(c.value, ast.Call) and _dotted(c.value.func) == "_redeploy_buy_check"]
    assert len(sg) == 1
    assert _kw(sg[0].value, "held_extra") is None, "📡 Signals is A2 (paused): changes it later"

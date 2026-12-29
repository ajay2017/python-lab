"""LeverageReadoutStaleCashMix part (b): the wiring of `stock_analyzer.account_leverage` into app.py.

No test imports app.py: each consumer end is pinned on the parsed tree. The rule being pinned:
every leverage / account-total / margin-call figure a page shows is the leverage LIMIT's own
(`effective_capital.reconciled_basis` through `account_leverage.read`), never journal MV + the raw
synced cash (that mix reads LOW after a post-sync margin buy).
"""
import ast
import sys
from pathlib import Path

import pytest

from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_APP_PATH = ROOT / "app.py"
_SRC = _APP_PATH.read_text(encoding="utf-8")
_TREE = shared_tree(_APP_PATH)


def _u(node):
    return ast.unparse(node)


def _calls(owner, attr):
    return [n for n in ast.walk(_TREE) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute) and n.func.attr == attr
            and isinstance(n.func.value, ast.Name) and n.func.value.id == owner]


def _leverage_cache_assigns():
    out = []
    for n in ast.walk(_TREE):
        if isinstance(n, ast.Assign) and len(n.targets) == 1:
            t = n.targets[0]
            if (isinstance(t, ast.Subscript) and isinstance(t.value, ast.Attribute)
                    and t.value.attr == "session_state"
                    and isinstance(t.slice, ast.Constant) and t.slice.value == "_leverage_cache"):
                out.append(n)
    return out


def test_the_raw_journal_plus_synced_cash_mixes_are_gone():
    assert "float(total_val) + _cash_bal" not in _SRC
    assert "_equity / _total_acct" not in _SRC
    assert "_total_acct" not in _SRC


def test_equity_plus_cash_survives_only_as_the_journal_total_for_shadow_lines():
    adds = [n for n in ast.walk(_TREE) if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add)
            and _u(n) == "_equity + _cash"]
    # The other site is the 📈 Growth baseline's `_total_value` (a net-worth-vs-baseline figure the
    # owner records by hand, not a leverage / margin-call figure): a named sibling, left as is.
    growth = [n for n in ast.walk(_TREE) if isinstance(n, ast.Assign)
              and [_u(t) for t in n.targets] == ["_total_value"]]
    assert len(growth) == 1
    adds = [n for n in adds if not any(m is n for m in ast.walk(growth[0]))]
    assert len(adds) == 1
    holders = [n for n in ast.walk(_TREE) if isinstance(n, ast.Assign) and n.value is adds[0]]
    assert len(holders) == 1 and [_u(t) for t in holders[0].targets] == ["_journal_total"]
    uses = [n for n in ast.walk(_TREE) if isinstance(n, ast.Name) and n.id == "_journal_total"
            and isinstance(n.ctx, ast.Load)]
    assert len(uses) == 1
    shadow = [c for c in _calls("_broker_frame_view", "shadow_lines")
              if any(_u(a) == "_journal_total" for a in c.args)]
    assert len(shadow) == 1


def test_leverage_cache_is_assigned_only_from_the_account_leverage_builder_or_none():
    assigns = _leverage_cache_assigns()
    assert len(assigns) >= 6          # Home + republisher (publish, three None paths) + Home None
    for a in assigns:
        v = a.value
        ok = (isinstance(v, ast.Constant) and v.value is None) or (
            isinstance(v, ast.Call) and _u(v.func) == "account_leverage.leverage_cache")
        assert ok, _u(a)
    built = [a for a in assigns if not isinstance(a.value, ast.Constant)]
    assert len(built) == 2            # Home's publish and the post-trade republisher


def test_home_publishes_from_the_limits_own_basis_over_homes_inputs():
    reads = _calls("account_leverage", "read")
    homes = [c for c in reads if c.args and isinstance(c.args[0], ast.Call)
             and "_f255_nc['budget_inputs']" in _u(c.args[0])]
    assert len(homes) == 1
    assert [_u(a) for a in homes[0].args[0].args] == [
        "_f255_nc['budget_inputs']", "_budget_strict_trades()", "_today_et()", "_now_et()"]
    assert _u(homes[0].args[0].func) == "_effective_capital.reconciled_basis"
    assert _u(homes[0].args[1]) == "_get_or_offline(_f255_nc['budget_inputs'], 'cash_balance')"


def test_the_post_trade_republisher_publishes_and_stamps_the_leverage_cache():
    reads = _calls("account_leverage", "read")
    rb = [c for c in reads if c.args and isinstance(c.args[0], ast.Call)
          and "_rb_nc['budget_inputs']" in _u(c.args[0])]
    assert len(rb) == 1
    stamps = [c for c in ast.walk(_TREE) if isinstance(c, ast.Call)
              and _u(c.func) == "_stamp_coord" and c.args and isinstance(c.args[0], ast.List)
              and any(isinstance(e, ast.Constant) and e.value == "_leverage_cache"
                      for e in c.args[0].elts)]
    assert len(stamps) == 3           # success, outage and exception paths


def test_account_page_figures_come_from_the_limits_own_basis():
    reads = _calls("account_leverage", "read")
    acct = [c for c in reads if c.args and _u(c.args[0]) == "_bf_basis"]
    assert len(acct) == 1 and _u(acct[0].args[1]) == "_cash"
    rows = _calls("account_leverage", "counted_rows")
    assert len(rows) == 1
    assert [_u(a) for a in rows[0].args] == [
        "_bf_nc['budget_inputs']", "_budget_strict_trades()", "_bf_basis"]
    for name in ("since_sync_sentence", "untimed_sentence", "broker_source_sentence",
                 "unmeasured_line"):
        assert _calls("account_leverage", name), name


def test_account_cash_sets_reads_the_strict_trades():
    sets = _calls("sync_timing", "account_cash_sets")
    assert len(sets) == 1
    assert _u(sets[0].args[0]) == "_budget_strict_trades()"
    assert "sync_timing.account_cash_unknown_sentence(" not in _SRC


def test_account_states_the_limits_decision_through_the_one_relay():
    decs = [c for c in _calls("leverage_decision_text", "decision_text")
            if any("_acct_priv" in _u(k.value) for k in c.keywords)]
    assert len(decs) == 1
    assert "_new_position_budget_cache" in _u(decs[0].args[0])
    assert "Awareness only — never blocks a trade." not in _SRC


def test_the_readers_print_the_ratio_through_shown_text():
    shown = [c for c in _calls("leverage_limits", "shown_text")]
    texts = " ".join(_u(c) for c in shown)
    assert "_lev_h['ratio']" in texts          # Home caption
    assert "_lv_ratio" in texts                # Risk Analysis banner
    assert "_sm_safety['leverage_x']" in texts  # Summary tile
    assert "_acct_fig['leverage']" in texts    # Account panel
    assert "{_lev_h['ratio']:.2f}" not in _SRC
    assert "{_lv_ratio:.2f}" not in _SRC
    assert "{_lev_ratio:.2f}" not in _SRC


def test_risk_analysis_divides_the_sector_by_the_journal_book_not_the_cache_equity():
    assert "_lv_sec_wt_eq = (float(_lv_sec.iloc[0]) / _lv_eq" not in _SRC
    assigns = [n for n in ast.walk(_TREE) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_lv_sec_wt_eq" for t in n.targets)]
    assert len(assigns) == 1
    assert "_lv_book" in _u(assigns[0].value) and "_lv_eq" not in _u(assigns[0].value)


def test_registries_carry_the_new_gate_module_and_the_account_surface_key():
    from stock_analyzer import coord_freshness
    assert "_new_position_budget_cache" in coord_freshness.SURFACE_KEYS["acct"]
    assert "_leverage_cache" not in coord_freshness.SURFACE_KEYS["acct"]
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    try:
        import pre_tool_checks as p
    finally:
        sys.path.pop(0)
    assert "stock_analyzer/account_leverage.py" in p._GATE_FILES


# ---------------------------------------------------------------- fix round 1 (Opus review)
def _assign_value(name):
    hits = [n for n in ast.walk(_TREE) if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]
    return hits


def test_risk_analysis_passes_the_raw_cache_to_book_safety_and_states_a_called_day():
    raw = _assign_value("_lev_c_raw")
    assert len(raw) == 1 and _u(raw[0].value) == "_get_or_offline(st.session_state, '_leverage_cache')"
    # no normalisation of the raw read between the read and book_safety
    assert "_lev_c_raw = None" not in _SRC
    safety = [c for c in ast.walk(_TREE) if isinstance(c, ast.Call)
              and _u(c.func) == "summary_view.book_safety" and c.args
              and _u(c.args[0]) == "_lev_c_raw"]
    assert len(safety) == 1
    # the figure branch needs a dict whose `called` is False; a called dict is its own branch
    figs = _assign_value("_lev_c")
    assert len(figs) == 1 and "called" in _u(figs[0].value) and "False" in _u(figs[0].value)
    ifs = [n for n in ast.walk(_TREE) if isinstance(n, ast.If) and _u(n.test) == "_lev_c_called"]
    assert len(ifs) == 1
    errs = [c for c in ast.walk(ifs[0]) if isinstance(c, ast.Call) and _u(c.func) == "st.error"]
    assert len(errs) == 1 and "_lev_safety['headline']" in _u(errs[0])
    assert "$" in _u(errs[0]) and "replace" in _u(errs[0])      # escaped
    # the "not verified" caption sits in a LATER branch of the same chain, never the called one
    assert not any("not verified this session" in ast.unparse(n) for n in ast.walk(ifs[0].body[0]))
    nxt = ifs[0].orelse[0]
    assert isinstance(nxt, ast.If) and "'unknown'" in _u(nxt.test)


def test_account_called_line_is_called_text_only_for_the_journal_called_case():
    assert _SRC.count("tuneup_decision.CALLED_TEXT") >= 1
    called = _assign_value("_acct_called_txt")
    assert len(called) == 3            # None, CALLED_TEXT (journal-called), the gate's own why
    assert any(_u(c.value) == "tuneup_decision.CALLED_TEXT" for c in called)
    # the withheld Account Wt caption reuses it (one icon: the inner one is stripped)
    assert "_acct_called_txt if _acct_called_txt is not None" in _SRC
    assert ".replace('📐 ', '', 1)" in " ".join(_u(c) for c in ast.walk(_TREE)
                                             if isinstance(c, ast.Call)
                                             and _u(c.func).endswith(".replace")
                                             and "📐" in _u(c))

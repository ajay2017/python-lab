"""BuyWindowSplit Part 2 C4d: the code C4c-0 / C4c left with no production caller is DELETED.

What is pinned here:
  1  none of the deleted names exist as attributes of their modules;
  2  app.py, cron_runner.py and stock_analyzer/ carry no identifier, keyword argument, parameter or
     session-key string for them (comments and docstrings are not scanned);
  3  `build_card` / `build_checked` take no `soft`; `plan_downstream` / `_plan` take no `need_wl`,
     `wl_cache` or `epoch`; a plan has no `wl_counted` key;
  4  the Grow Today sector-overlap caution (caution G) is gone from `_portfolio_risk_gate`, while the
     provider-label caution next to it still fires;
  5  `_wl_budget_plan_cache` is off the coordination registry, its label, every surface, the
     DAY_SELF_CHECKED set and the antipattern key list;
  6  controls: what stayed still works (mirror / independent sizing).

No network, no DB; app.py is never imported (it is parsed).
"""
import ast
import inspect
import pathlib

import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import coord_freshness as cf
from stock_analyzer import home_currency as hc
from stock_analyzer import stale_withhold as sw
from stock_analyzer import watchlist_card
from stock_analyzer import watchlist_offline as wo
from stock_analyzer.watchlist_advisor import _portfolio_risk_gate
from tests._ast_cache import shared_tree
from tests.test_budget_downstream import INPUTS, NO_TRADES, NOW, TODAY, _ask, _gt_cache, _plan, _sh

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent

_DELETED = {
    bv: ("_wl_result", "_WL_MIRROR_STATUSES", "wl_plan_cache", "needs_watchlist", "wl_plan_known",
         "grow_sector_tickers", "ANALYSIS_WITHHOLD_WITHOUT_WATCHLIST", "WL_MISSING_NOTE",
         "WL_REQUIRED_WHY", "WL_MIRROR_NOTE"),
    sw: ("watchlist_soft", "watchlist_soft_line", "_wl_soft_out", "_wl_sector_set", "_WL_SOFT_NOUN",
         "_WL_SOFT_NONE"),
    wo: ("TITLE_BRIEF", "TITLE_CAUTIONS", "LINE_BRIEF", "LINE_SECTORS", "LINE_FOOTER", "decide"),
    watchlist_card: ("_SOFT_KEYS",),
}

# identifiers that must not appear anywhere in production code (a name, an attribute, a def, a
# keyword argument, a parameter, an import alias)
_DEAD_IDENTS = frozenset({
    "_wl_result", "_WL_MIRROR_STATUSES", "wl_plan_cache", "needs_watchlist", "wl_plan_known",
    "grow_sector_tickers", "ANALYSIS_WITHHOLD_WITHOUT_WATCHLIST", "WL_MISSING_NOTE",
    "WL_REQUIRED_WHY", "WL_MIRROR_NOTE", "watchlist_soft", "watchlist_soft_line", "_wl_soft_out",
    "_wl_sector_set", "_WL_SOFT_NOUN", "_WL_SOFT_NONE", "_SOFT_KEYS", "need_wl", "wl_counted",
})
# generic names banned only in the module that had them (an unrelated module may define its own
# `LINE_FOOTER`); elsewhere only an attribute read through that module counts (`watchlist_offline.X`)
_SCOPED_DEAD = {
    "watchlist_offline.py": frozenset({"TITLE_BRIEF", "TITLE_CAUTIONS", "LINE_BRIEF", "LINE_SECTORS",
                                       "LINE_FOOTER"}),
    "budget_view.py": frozenset({"wl_cache", "wl_known", "wl_asks_n", "per_wl"}),
}
_MODULE_OF = {"watchlist_offline.py": "watchlist_offline", "budget_view.py": "budget_view"}
# string constants that must not appear (session / dict keys)
_DEAD_STRINGS = frozenset({"_wl_budget_plan_cache", "wl_counted", "active_high_risk_alerts",
                           "grow_today_sectors", "grow_today_sector_tickers"})


def _prod_files():
    files = [_ROOT / "app.py", _ROOT / "cron_runner.py"]
    files += sorted((_ROOT / "stock_analyzer").rglob("*.py"))
    return files


def _doc_nodes(tree):
    """The docstring Constant nodes (module / class / function), so a docstring is not 'a string'."""
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            b = n.body
            if b and isinstance(b[0], ast.Expr) and isinstance(b[0].value, ast.Constant) \
                    and isinstance(b[0].value.value, str):
                out.add(id(b[0].value))
    return out


def _hits(path):
    tree = shared_tree(path)
    docs = _doc_nodes(tree)
    found = []
    scoped = _SCOPED_DEAD.get(path.name, frozenset()) if path.parent.name == "stock_analyzer" else frozenset()
    for n in ast.walk(tree):
        idents = ()
        if isinstance(n, ast.Name):
            idents = (n.id,)
        elif isinstance(n, ast.Attribute):
            idents = (n.attr,)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            idents = (n.name,)
        elif isinstance(n, ast.arg):
            idents = (n.arg,)
        elif isinstance(n, ast.keyword) and n.arg:
            idents = (n.arg,)
        elif isinstance(n, ast.alias):
            idents = ((n.asname or n.name).split(".")[-1],)
        for i in idents:
            if i in _DEAD_IDENTS or i in scoped:
                found.append((getattr(n, "lineno", 0), i))
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
            for fname, mod in _MODULE_OF.items():
                if n.value.id == mod and n.attr in _SCOPED_DEAD[fname]:
                    found.append((n.lineno, f"{mod}.{n.attr}"))
        if (isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs
                and n.value in _DEAD_STRINGS):
            found.append((n.lineno, n.value))
        # `watchlist_offline.decide`
        if (isinstance(n, ast.Attribute) and n.attr == "decide" and isinstance(n.value, ast.Name)
                and n.value.id == "watchlist_offline"):
            found.append((n.lineno, "watchlist_offline.decide"))
    return found


# ═══ 1. the deleted names are gone from their modules ═════════════════════════
@pytest.mark.parametrize("mod,name", [(m, n) for m, ns in _DELETED.items() for n in ns],
                         ids=lambda v: getattr(v, "__name__", v))
def test_the_deleted_name_is_not_an_attribute_of_its_module(mod, name):
    assert not hasattr(mod, name), f"{mod.__name__}.{name}"


# ═══ 2. nothing in production code names them ═════════════════════════════════
@pytest.mark.parametrize("path", _prod_files(), ids=lambda p: p.name)
def test_no_production_file_names_a_deleted_identifier_or_key(path):
    assert _hits(path) == []


def test_the_antipattern_script_no_longer_lists_the_deleted_cache_key():
    src = (_ROOT / "scripts" / "check_antipatterns.py").read_text(encoding="utf-8")
    assert "_wl_budget_plan_cache" not in src


# ═══ 3. signatures and result shape ═══════════════════════════════════════════
def test_build_card_and_build_checked_take_no_soft():
    assert "soft" not in inspect.signature(watchlist_card.build_card).parameters
    assert "soft" not in inspect.signature(watchlist_card.build_checked).parameters


@pytest.mark.parametrize("fn", [bv.plan_downstream, bv._plan])
def test_plan_downstream_takes_no_watchlist_cache_or_epoch(fn):
    params = inspect.signature(fn).parameters
    for gone in ("need_wl", "wl_cache", "epoch"):
        assert gone not in params, (fn.__name__, gone)


def test_plan_downstream_keeps_the_parameters_the_pages_use():
    params = inspect.signature(bv.plan_downstream).parameters
    for kept in ("mirror_gt", "independent", "port_df", "size_others", "room_links"):
        assert kept in params, kept


def test_a_plan_has_no_wl_counted_key():
    cache = _gt_cache([("GT1", 90, 16)])
    plan = _plan([_ask("W1", 80, shares=20)], cache)
    assert "wl_counted" not in plan
    assert set(plan) >= {"state", "reason", "summary", "results"}


# ═══ 4. caution G (the Grow Today sector overlap) is gone ═════════════════════
def test_a_grow_today_sector_overlap_no_longer_makes_a_caution():
    ctx = {"sector_of_ticker": "Energy", "sector_weight_pct": 5.0,
           "grow_today_sectors": {"Energy"}, "grow_today_sector_tickers": {"Energy": {"CVX"}}}
    assert _portfolio_risk_gate(1.0, ctx, "XOM") is None


def test_the_provider_label_caution_next_to_it_still_fires_control():
    ctx = {"sector_of_ticker": "Energy", "sector_weight_pct": 5.0, "sector_label_source": "provider",
           "grow_today_sectors": {"Energy"}}
    gate = _portfolio_risk_gate(1.0, ctx, "XOM")
    assert gate is not None and gate["severity"] == "soft"
    assert "provider label" in gate["reason"] and "Grow Today" not in gate["reason"]


# ═══ 5. the registry ══════════════════════════════════════════════════════════
def test_the_watchlist_plan_cache_is_off_every_registry():
    k = "_wl_budget_plan_cache"
    assert k not in cf.PORTFOLIO_DEPENDENT_KEYS
    assert k not in cf._DIMENSION_LABELS
    assert all(k not in keys for keys in cf.SURFACE_KEYS.values())
    assert k not in hc.DAY_SELF_CHECKED and k not in hc.expiry_keys() and k not in hc.DAY_INDEPENDENT


def test_the_other_watchlist_cache_stays_registered_control():
    assert "_wl_held_cache" in cf.PORTFOLIO_DEPENDENT_KEYS
    assert "_wl_held_cache" in hc.DAY_SELF_CHECKED
    assert "watchlist" in cf.PRODUCER_LABELS


def test_no_why_text_names_a_deleted_function_except_the_c4f_entry_history():
    # the `why` clauses were rewritten in C4d: neither names `watchlist_soft` as a live reader
    why = cf.PORTFOLIO_DEPENDENT_KEYS["_grow_today_sectors_cache"]["why"]
    assert "until F-393 (no reader since; producer to be" in why
    assert "withheld after a trade by" not in why
    synth = cf.PORTFOLIO_DEPENDENT_KEYS["_home_synth_cache"]["why"]
    assert "the read that goes quiet" in synth
    assert "book-checked by" in synth and "went with F-393" in synth
    assert "sector-caution skip (until" not in synth


# ═══ 6. controls: what stayed still sizes ═════════════════════════════════════
def test_mirror_and_independent_sizing_still_work_without_the_removed_parameters():
    cache = _gt_cache([("GT1", 90, 24)])
    plan = bv.plan_downstream(
        INPUTS, NO_TRADES, {}, cache, TODAY, NOW, [_ask("GT1", 90, shares=24)],
        mirror_gt=True, independent=True)
    r = plan["results"]["GT1"]
    assert r["status"] == "grow_today_mirror" and r["ps"]["shares"] == 24
    # and a name that is not a Grow Today pick is sized from what Grow Today left
    other = _plan([_ask("X", 70, shares=10)], cache)
    assert _sh(other, "X") == 10

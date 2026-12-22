"""SectorSetInApp C5 -- app.py wiring pins (docs/plans/sector-set-in-app.md section 6 "C5").

No app.py import: AST only, and app.py's tree is parsed INSIDE the test functions
through `tests._ast_cache.shared_tree` (never at module level, never mutated).

The decisions (when to read, the copy, the fingerprint, every sentence) live in
stock_analyzer/owner_sectors.py and stock_analyzer/sector_coverage.py and are tested
there. These tests pin only the wiring:

  T-A1  `_owner_sectors_sync()` is defined above its one module-level call, which sits
        after the db-load block and before the first `page ==` branch; it pins the run's
        snapshot on EVERY run and never raises.
  T-A3  no `@st.cache_data` function reads the resolver (a cached result would outlive
        the owner copy it was computed from).
  T-A4  the Log Trade prompt (and its Set button) is outside `st.form("log_trade_form")`.
  T-A5  the allowlist of direct `TICKER_SECTORS` readers: a new direct reader fails here
        and must be routed through `portfolio.resolve_sector` / `owner_sectors.mapped_sector`.
  plus  the after-write helper, who may call the two db writes, and the page wiring.
"""
from __future__ import annotations

import ast
import pathlib
from collections import Counter

import pytest
from tests._ast_cache import shared_tree

pytestmark = [pytest.mark.fast, pytest.mark.xdist_group(name="app_owner_sectors_wiring_ast")]

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP_PY = _ROOT / "app.py"


def _app():
    return shared_tree(_APP_PY)


# ── helpers ──────────────────────────────────────────────────────────────────
def _funcs(tree):
    return [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _func(tree, name):
    hits = [f for f in _funcs(tree) if f.name == name]
    assert len(hits) == 1, f"expected exactly one def {name}, found {len(hits)}"
    return hits[0]


def _is_call_to(n, owner, attr):
    return (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == attr and isinstance(n.func.value, ast.Name)
            and n.func.value.id == owner)


def _is_name_call(n, name):
    return isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == name


def _calls_in(node, owner, attr):
    return [n for n in ast.walk(node) if _is_call_to(n, owner, attr)]


def _enclosing_func_name(tree, lineno):
    """Innermost def containing `lineno`, or "<module>"."""
    best = None
    for f in _funcs(tree):
        if f.lineno <= lineno <= f.end_lineno:
            if best is None or f.lineno >= best.lineno:
                best = f
    return best.name if best is not None else "<module>"


def _page_branch(tree, label):
    """The module-level `if / elif page == "<label>":` node."""
    hits = []
    for n in ast.walk(tree):
        if (isinstance(n, ast.If) and isinstance(n.test, ast.Compare)
                and isinstance(n.test.left, ast.Name) and n.test.left.id == "page"
                and isinstance(n.test.ops[0], ast.Eq)
                and isinstance(n.test.comparators[0], ast.Constant)
                and n.test.comparators[0].value == label):
            hits.append(n)
    assert len(hits) == 1, f"page branch {label!r}: {len(hits)} found"
    return hits[0]


def _branch_body_range(branch):
    # the branch's own statements (not its elif chain, which lives in `orelse`)
    return branch.body[0].lineno, branch.body[-1].end_lineno


def _form_with(tree, form_key):
    hits = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.With):
            continue
        for it in n.items:
            c = it.context_expr
            if (isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr == "form"
                    and c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value == form_key):
                hits.append(n)
    return hits


# ── T-A1: the sync ───────────────────────────────────────────────────────────
def test_sync_is_defined_above_its_single_module_level_call():
    tree = _app()
    d = _func(tree, "_owner_sectors_sync")
    calls = [n for n in tree.body if isinstance(n, ast.Expr) and _is_name_call(n.value, "_owner_sectors_sync")]
    assert len(calls) == 1
    # no other call anywhere (a second call would double-read or double-bump)
    every = [n for n in ast.walk(tree) if _is_name_call(n, "_owner_sectors_sync")]
    assert len(every) == 1
    assert d.end_lineno < calls[0].lineno


def test_sync_call_sits_after_the_db_load_block_and_before_the_first_page_branch():
    tree = _app()
    call = next(n for n in tree.body if isinstance(n, ast.Expr) and _is_name_call(n.value, "_owner_sectors_sync"))
    db_load = [n for n in tree.body if isinstance(n, ast.If)
               and ast.unparse(n.test).replace('"', "'") == "not st.session_state.get('db_loaded')"]
    assert len(db_load) == 1
    assert db_load[0].end_lineno < call.lineno
    page_cmps = [n.lineno for n in ast.walk(tree)
                 if isinstance(n, ast.Compare) and isinstance(n.left, ast.Name) and n.left.id == "page"
                 and isinstance(n.ops[0], ast.Eq)]
    assert page_cmps, "expected `page ==` comparisons in app.py"
    assert call.lineno < min(page_cmps)


def test_sync_reads_only_through_should_read_and_pins_on_every_run():
    tree = _app()
    d = _func(tree, "_owner_sectors_sync")
    assert len(_calls_in(d, "owner_sectors", "should_read")) == 1
    # the read, the transition and the install happen inside the should_read branch
    gate = [n for n in ast.walk(d) if isinstance(n, ast.If)
            and any(_is_call_to(c, "owner_sectors", "should_read") for c in ast.walk(n.test))]
    assert len(gate) == 1
    inside = gate[0]
    assert len(_calls_in(inside, "db", "load_owner_sectors_or_none")) == 1
    assert len(_calls_in(inside, "owner_sectors", "next_snapshot")) == 1
    assert len(_calls_in(inside, "owner_sectors", "install")) == 1
    # no read anywhere else
    assert len(_calls_in(d, "db", "load_owner_sectors_or_none")) == 1
    # the pin is applied on EVERY run: it is not inside the should_read branch
    pins = _calls_in(d, "owner_sectors", "pin_for_run")
    assert len(pins) == 1
    assert not (inside.lineno <= pins[0].lineno <= inside.end_lineno)
    # the pinned snapshot is the process copy, read after the (maybe) install
    assert ast.unparse(pins[0].args[0]) == "_osy_snap"


def test_sync_bumps_the_epoch_only_on_a_changed_fingerprint_and_never_on_the_first_run():
    tree = _app()
    d = _func(tree, "_owner_sectors_sync")
    assert len(_calls_in(d, "owner_sectors", "fingerprint")) == 1
    bumps = [n for n in ast.walk(d) if _is_name_call(n, "_bump_coord_epoch")]
    assert len(bumps) == 1
    guards = [n for n in ast.walk(d) if isinstance(n, ast.If)
              and any(_is_name_call(c, "_bump_coord_epoch") for c in ast.walk(n))
              and bumps[0].lineno >= n.lineno]
    # the bump sits in an `if <seen> is not None and <seen> != <fingerprint>:`
    assert any("is not None" in ast.unparse(g.test) and "!=" in ast.unparse(g.test) for g in guards)
    src = ast.unparse(d)
    assert "_owner_sectors_seen_fp" in src and "_owner_sectors_last_attempt_ok" in src


def test_sync_never_raises():
    tree = _app()
    d = _func(tree, "_owner_sectors_sync")
    tries = [n for n in d.body if isinstance(n, ast.Try)]
    assert len(tries) == 1 and len(d.body) <= 2    # a docstring plus the one try
    assert any(isinstance(h.type, ast.Name) and h.type.id == "Exception" for h in tries[0].handlers)


# ── T-A3: no cached function reads the resolver ──────────────────────────────
_RESOLVER_NAMES = {"resolve_sector", "gate_sector", "sector_gate_context", "build_portfolio_df", "canonical_sector"}


def _is_cache_decorator(dec):
    node = dec.func if isinstance(dec, ast.Call) else dec
    return (isinstance(node, ast.Attribute) and node.attr in ("cache_data", "cache_resource")
            and isinstance(node.value, ast.Name) and node.value.id == "st")


def test_no_cached_function_calls_the_sector_resolver():
    tree = _app()
    cached = [f for f in _funcs(tree) if any(_is_cache_decorator(d) for d in f.decorator_list)]
    assert len(cached) > 20, "the cache decorator scan found suspiciously few functions"
    offenders = []
    for f in cached:
        for n in ast.walk(f):
            if isinstance(n, ast.Call):
                name = (n.func.id if isinstance(n.func, ast.Name)
                        else n.func.attr if isinstance(n.func, ast.Attribute) else None)
                if name in _RESOLVER_NAMES:
                    offenders.append((f.name, name, n.lineno))
    assert offenders == [], (
        "a @st.cache_data function reads the owner-set sector copy through the resolver; a cached "
        f"result would outlive it: {offenders}")


# ── T-A4: the Log Trade prompt is outside the form ───────────────────────────
def test_the_log_trade_prompt_is_called_outside_the_form_just_above_it():
    tree = _app()
    forms = _form_with(tree, "log_trade_form")
    assert len(forms) == 1
    form = forms[0]
    calls = [n for n in ast.walk(tree) if _is_name_call(n, "_owner_sector_log_trade_prompt")]
    assert len(calls) == 1
    assert not (form.lineno <= calls[0].lineno <= form.end_lineno)
    assert calls[0].lineno < form.lineno
    # same statement list as the form, a few statements above it (nothing form-related between)
    stmt_lists = [n for n in ast.walk(tree) if hasattr(n, "body") and isinstance(n.body, list) and form in n.body]
    assert len(stmt_lists) == 1
    body = stmt_lists[0].body
    call_stmts = [i for i, s in enumerate(body) if s.lineno <= calls[0].lineno <= s.end_lineno]
    assert len(call_stmts) == 1 and 0 < body.index(form) - call_stmts[0] <= 2
    # it is keyed on the out-of-form action / ticker
    assert [ast.unparse(a) for a in calls[0].args] == ["_live_action", "_live_ticker"]
    # it lives on the Trade Journal page
    lo, hi = _branch_body_range(_page_branch(tree, "📒 Trade Journal"))
    assert lo <= calls[0].lineno <= hi


def test_nothing_of_the_prompt_is_inside_the_form():
    tree = _app()
    form = _form_with(tree, "log_trade_form")[0]
    inside = ast.unparse(form)
    for token in ("_os_lt_", "_owner_sector_setter_ui", "insert_owner_sector", "_owner_sector_log_trade_prompt"):
        assert token not in inside
    # the helper defs are module level (not nested in a form or another function)
    top = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    assert {"_owner_sector_setter_ui", "_owner_sector_log_trade_prompt"} <= top
    # the prompt's keys are written only by the prompt function itself
    keyed = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.Constant, ast.JoinedStr)):
            text = n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else (
                ast.unparse(n) if isinstance(n, ast.JoinedStr) else "")
            if "_os_lt_" in text:
                keyed.append(_enclosing_func_name(tree, n.lineno))
    assert keyed and set(keyed) == {"_owner_sector_log_trade_prompt"}


def test_the_prompt_asks_the_pure_module_and_sets_via_log_trade_with_held_or_buying():
    tree = _app()
    d = _func(tree, "_owner_sector_log_trade_prompt")
    assert len(_calls_in(d, "sector_coverage", "log_trade_prompt")) == 2   # the cheap pre-check, then the real one
    setter_calls = [n for n in ast.walk(d) if _is_name_call(n, "_owner_sector_setter_ui")]
    assert len(setter_calls) == 1
    kw = {k.arg: ast.unparse(k.value) for k in setter_calls[0].keywords}
    assert kw["set_via"] == "'log_trade'"
    assert kw["pick_key"].startswith("f'_os_lt_pick_") and kw["set_key"].startswith("f'_os_lt_set_")
    # the weight preview only for a name already held
    assert "_lt_is_held" in kw["port_df"]
    # fund detection through the pure helper
    assert len(_calls_in(d, "owner_sectors", "is_fund")) == 1


# ── the setter + the two db writes ───────────────────────────────────────────
def test_the_db_writes_are_called_from_one_place_each():
    tree = _app()
    ins = [(n.lineno, _enclosing_func_name(tree, n.lineno)) for n in ast.walk(tree)
           if _is_call_to(n, "db", "insert_owner_sector")]
    dele = [(n.lineno, _enclosing_func_name(tree, n.lineno)) for n in ast.walk(tree)
            if _is_call_to(n, "db", "delete_owner_sector")]
    assert [f for _, f in ins] == ["_owner_sector_setter_ui"]
    assert [f for _, f in dele] == ["_render_owner_sectors_block"]


def test_the_setter_is_reached_only_from_the_system_trust_block_and_the_log_trade_prompt():
    tree = _app()
    callers = sorted(_enclosing_func_name(tree, n.lineno) for n in ast.walk(tree)
                     if _is_name_call(n, "_owner_sector_setter_ui"))
    assert callers == ["_owner_sector_log_trade_prompt", "_render_owner_sectors_block"]
    # the System Trust block is rendered from the System Trust page, once
    blocks = [n for n in ast.walk(tree) if _is_name_call(n, "_render_owner_sectors_block")]
    assert len(blocks) == 1
    lo, hi = _branch_body_range(_page_branch(tree, "🩺 System Trust"))
    assert lo <= blocks[0].lineno <= hi


def test_the_set_call_passes_the_curated_map_fund_flag_and_held_or_buying():
    tree = _app()
    d = _func(tree, "_owner_sector_setter_ui")
    ins = _calls_in(d, "db", "insert_owner_sector")
    assert len(ins) == 1
    kw = {k.arg: ast.unparse(k.value) for k in ins[0].keywords}
    assert kw["curated"] == "TICKER_SECTORS"
    assert kw["is_fund"] == "is_fund"
    assert kw["held_or_buying"] == "True"
    assert kw["suggested_sector"] == "suggestion"
    assert {"set_via", "provider_sector", "provider_industry"} <= set(kw)
    # a refused write is shown through the pure error text, a good one goes through the shared helper
    assert len(_calls_in(d, "sector_coverage", "write_error_text")) == 1
    assert len([n for n in ast.walk(d) if _is_name_call(n, "_owner_sector_after_write")]) == 1


def test_remove_is_two_steps_and_compare_and_delete_names_the_expected_sector():
    tree = _app()
    d = _func(tree, "_render_owner_sectors_block")
    src = ast.unparse(d)
    # step 1 only records the pending name; step 2 renders the confirm text and then deletes
    assert "st.session_state['_os_remove_pending'] = _t" in src
    assert len(_calls_in(d, "sector_coverage", "remove_confirm_text")) == 1
    dele = _calls_in(d, "db", "delete_owner_sector")
    assert len(dele) == 1
    assert [ast.unparse(a) for a in dele[0].args] == ["_osb_pend", "_pe['owner_sector']"]
    confirm = _calls_in(d, "sector_coverage", "remove_confirm_text")[0]
    assert confirm.lineno < dele[0].lineno
    # "Keep it" clears the pending name
    assert "'Keep it'" in src


def test_setters_and_remove_are_hidden_without_a_copy_or_in_read_only_mode():
    tree = _app()
    d = _func(tree, "_render_owner_sectors_block")
    src = ast.unparse(d)
    assert "'no_copy'" in src and "db.is_readonly()" in src
    assert "if _osb_can_edit:" in src


def test_the_block_uses_the_pure_texts_never_inline_policy_wording():
    tree = _app()
    d = _func(tree, "_render_owner_sectors_block")
    for fn in ("failed_read_notice", "suggest_note", "loosening_caption", "set_when_label",
               "remove_confirm_text", "disagree_text", "fund_info_text", "classify_held",
               "write_error_text"):
        assert fn in ast.unparse(d), fn
    # the table is built from the snapshot, never from the 5-minute health cache
    assert "_health" not in ast.unparse(d) and "_system_health_cache" not in ast.unparse(d)


# ── the write helper ─────────────────────────────────────────────────────────
def test_after_write_helper_installs_pins_marks_the_fingerprint_refreshes_and_reruns():
    tree = _app()
    d = _func(tree, "_owner_sector_after_write")
    src = ast.unparse(d)
    assert len(_calls_in(d, "owner_sectors", "apply_write")) == 1
    assert len(_calls_in(d, "owner_sectors", "install")) == 1
    assert len(_calls_in(d, "owner_sectors", "pin_for_run")) == 1
    assert "st.session_state['_owner_sectors_seen_fp'] = owner_sectors.fingerprint(" in src
    assert any(_is_name_call(n, "_refresh_portfolio_cache_after_trade") for n in ast.walk(d))
    assert any(_is_name_call(n, "_bump_coord_epoch") for n in ast.walk(d))
    assert "st.session_state.pop('_system_health_cache', None)" in src
    reruns = _calls_in(d, "st", "rerun")
    assert len(reruns) == 1
    # the rerun is the LAST statement: everything above it has run
    assert reruns[0].lineno == d.body[-1].lineno
    # the first thing is the install (a write never skips the local copy)
    order = [n.lineno for n in (_calls_in(d, "owner_sectors", "install")
                                + [c for c in ast.walk(d) if _is_name_call(c, "_refresh_portfolio_cache_after_trade")])]
    assert order == sorted(order)


def test_the_health_cache_key_is_the_real_one():
    tree = _app()
    src = (_ROOT / "stock_analyzer" / "system_health.py").read_text(encoding="utf-8-sig")
    assert '"_system_health_cache"' in src
    d = _func(tree, "_owner_sector_after_write")
    assert "'_system_health_cache'" in ast.unparse(d)


# ── notices, the map reader, the guide ───────────────────────────────────────
def test_failed_read_notice_is_at_the_head_of_grow_today_and_on_the_watchlist_page():
    tree = _app()
    gt = _func(tree, "_render_grow_today")
    notices = [n for n in ast.walk(gt) if _is_name_call(n, "_owner_sector_failed_notice")]
    assert len(notices) == 1
    # before the first st.markdown card header of the function
    first_markdown = min(n.lineno for n in _calls_in(gt, "st", "markdown"))
    assert notices[0].lineno < first_markdown
    lo, hi = _branch_body_range(_page_branch(tree, "📋 Watchlist"))
    wl = [n for n in ast.walk(tree) if _is_name_call(n, "_owner_sector_failed_notice") and lo <= n.lineno <= hi]
    assert len(wl) == 1
    # the pure text, via the helper, and it is shown as a warning
    helper = _func(tree, "_owner_sector_failed_notice")
    assert len(_calls_in(helper, "sector_coverage", "failed_read_notice")) == 1


def test_catalyst_watch_sector_map_reads_the_owner_aware_lookup():
    src = _APP_PY.read_text(encoding="utf-8-sig")
    assert '_cw_secmap.setdefault(_t, owner_sectors.mapped_sector(_t, TICKER_SECTORS) or "")' in src
    assert "_cw_secmap.setdefault(_t, TICKER_SECTORS.get(_t" not in src


def test_user_guide_says_a_held_stock_can_be_given_a_sector():
    src = _APP_PY.read_text(encoding="utf-8-sig")
    line = ("A held stock with no sector on the app's map can be given one of the app's 18 sectors here "
            "(or when you log the buy); the app's own map always wins, and Remove says what loosens.")
    assert src.count(line) == 1
    sys_trust = src.index("- **🩺 System Trust** — owner-only")
    assert 0 < src.index(line) - sys_trust < 6000


# ── T-A5: the allowlist of direct TICKER_SECTORS readers ─────────────────────
# (file, function-or-<module>) -> number of references. A direct reader reads the
# CURATED map only, so it bypasses the owner-set sector. Anything new must go through
# `portfolio.resolve_sector` / `owner_sectors.mapped_sector`, or be added here on purpose,
# with its reason, in review.
_TICKER_SECTORS_SITES = {
    # the map itself + the imports of it
    ("stock_analyzer/portfolio.py", "<module>"),                       # the definition
    ("stock_analyzer/sector_fit.py", "<module>"),                      # import for label_source
    ("app.py", "<module>"),                                            # see _APP_MODULE_LEVEL_REFS below
    # the resolver chain: curated first, then the owner step, then the provider label
    ("stock_analyzer/portfolio.py", "resolve_sector"),
    ("stock_analyzer/sector_fit.py", "sector_gate_context"),           # label_source "curated" vs "owner"
    ("stock_analyzer/sector_labels.py", "canonical_sector"),           # curated -> owner -> alias -> placeholder
    ("stock_analyzer/investigator.py", "_adapt_ticker_sectors"),       # owner map merged UNDER the curated one
    # curated-only on purpose (plan section 1B)
    ("stock_analyzer/portfolio.py", "diversifying_candidate_pool"),    # diversification candidate filter
    ("stock_analyzer/reference_data.py", "validate_payload"),          # roster validation
    # coverage / health: they pass the map to the pure classifier next to the owner snapshot
    ("stock_analyzer/data_maintenance.py", "check_unmapped_sectors"),
    ("stock_analyzer/system_health.py", "check_data_quality"),
    ("cron_runner.py", "_run_maintenance"),
    ("cron_runner.py", "_owner_sectors_email_line"),
    # app.py helpers that hand the map to sector_coverage (never decide a sector themselves)
    ("app.py", "_os_provider_labels"),
    ("app.py", "_owner_sector_failed_notice"),
    ("app.py", "_owner_sector_log_trade_prompt"),
    ("app.py", "_owner_sector_setter_ui"),
    ("app.py", "_render_owner_sectors_block"),
}
# app.py module level: the import and the Catalyst Watch map
# (`owner_sectors.mapped_sector(_t, TICKER_SECTORS)`). Was 3 until A4 C2 (2026-12-22) deleted
# the 📊 Rank Defensive-Beta Candidates expander and its rate-sensitivity caption's read.
_APP_MODULE_LEVEL_REFS = 2


def _ticker_sectors_refs(tree, rel):
    refs = []

    def walk(node, fn):
        for ch in ast.iter_child_nodes(node):
            nf = ch.name if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn
            if ((isinstance(ch, ast.Name) and ch.id == "TICKER_SECTORS")
                    or (isinstance(ch, ast.Attribute) and ch.attr == "TICKER_SECTORS")
                    or (isinstance(ch, ast.alias) and ch.name == "TICKER_SECTORS")):
                refs.append((rel, fn))
            walk(ch, nf)

    walk(tree, "<module>")
    return refs


def test_direct_ticker_sectors_readers_are_the_allowlist():
    refs: list = []
    for f in sorted((_ROOT / "stock_analyzer").rglob("*.py")):
        rel = f.relative_to(_ROOT).as_posix()
        refs += _ticker_sectors_refs(ast.parse(f.read_text(encoding="utf-8-sig"), filename=str(f)), rel)
    cron = _ROOT / "cron_runner.py"
    refs += _ticker_sectors_refs(ast.parse(cron.read_text(encoding="utf-8-sig"), filename=str(cron)), "cron_runner.py")
    refs += _ticker_sectors_refs(_app(), "app.py")
    sites = set(refs)
    new = sorted(sites - _TICKER_SECTORS_SITES)
    gone = sorted(_TICKER_SECTORS_SITES - sites)
    assert new == [], (
        f"a new direct TICKER_SECTORS reader {new} reads the curated map only and bypasses the "
        "owner-set sector: use portfolio.resolve_sector / owner_sectors.mapped_sector, or add it to the "
        "allowlist with its reason (docs/plans/sector-set-in-app.md section 1)")
    assert gone == [], f"allowlisted reader(s) no longer exist, tidy the allowlist: {gone}"
    assert Counter(refs)[("app.py", "<module>")] == _APP_MODULE_LEVEL_REFS

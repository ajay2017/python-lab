"""A7 C2e (MoversPartial C2 + ScanDropUnnamed, Grow leg): Grow Today states what the scan read.
AST pins on app.py (no test imports it); they describe app.py AFTER the build.

After: (a) `_render_grow_scan_coverage(grow, *, picks)` draws the reach, movers-coverage and
sector-not-ranked lines from `scan_coverage`, called on the buying path (picks=len(new_picks),
result `_fr` feeds the Sankey) and on the trend-hold path (picks=None, no Sankey); (b) a movers
read under `scan_coverage.MOVERS_CACHE_LONG_MIN_READ_PCT` coverage raises `PartialMoversRead` out of
the 30-minute cache and `_cached_scan_movers` returns its frame (5 minutes); (c) Home's synthesis
publishes `_movers_coverage` / `_movers_found_n` beside `_movers_checked`; (d) the System Trust
caption and the User Guide no longer say the Saturday sweep never emails except on a dead ticker.
"""
import ast
import pickle
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import scan_coverage
from tests._ast_cache import shared_tree, source_segment

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")
_TREE = shared_tree(ROOT / "app.py")

_HELPER = "_render_grow_scan_coverage"
_MC_KEY = "_movers_coverage"
_MN_KEY = "_movers_found_n"


# ── AST helpers ──────────────────────────────────────────────────────────────
def _fns(name, scope=None):
    return [n for n in ast.walk(scope or _TREE)
            if isinstance(n, ast.FunctionDef) and n.name == name]


def _one_fn(name):
    fns = _fns(name)
    assert len(fns) == 1, (
        f"app.py must define `{name}` exactly once (found {len(fns)}): the C2e build adds/keeps it")
    return fns[0]


def _grow_today():
    return _one_fn("_render_grow_today")


def _entry_hold_if():
    ifs = [n for n in ast.walk(_grow_today()) if isinstance(n, ast.If)
           and ast.unparse(n.test) == "isinstance(_entry_hold_ui, dict)"]
    assert len(ifs) == 1
    return ifs[0]


def _calls_named(scope, name):
    return [c for c in ast.walk(scope) if isinstance(c, ast.Call)
            and isinstance(c.func, ast.Name) and c.func.id == name]


def _sc_calls(scope, attr):
    """Calls of `scan_coverage.<attr>(...)`: Attribute on Name `scan_coverage`."""
    return [c for c in ast.walk(scope) if isinstance(c, ast.Call)
            and isinstance(c.func, ast.Attribute) and c.func.attr == attr
            and isinstance(c.func.value, ast.Name) and c.func.value.id == "scan_coverage"]


def _kw(call, name):
    for k in call.keywords:
        if k.arg == name:
            return k.value
    return None


def _inside(node, outer):
    return outer.lineno <= node.lineno <= outer.end_lineno


def _q(node):
    """unparse with quotes normalised, so `_fr["sankey"]` and `_fr['sankey']` compare equal."""
    return ast.unparse(node).replace('"', "'")


def _str_text(scope):
    """Every string constant under `scope`, joined (adjacent literals are already merged by the
    parser; f-string literal parts are separate constants)."""
    return "\n".join(n.value for n in ast.walk(scope)
                     if isinstance(n, ast.Constant) and isinstance(n.value, str))


# 1 ── one definition, two calls, in the right places ────────────────────────
def test_scan_coverage_helper_defined_once_before_grow_today():
    helper = _one_fn(_HELPER)
    assert helper.lineno < _grow_today().lineno, (
        f"the build must define `{_HELPER}(grow, *, picks)` beside `_render_grow_held_lists` / "
        "`_render_grow_comp_unavail`, before `_render_grow_today`")


def test_scan_coverage_helper_called_exactly_twice_and_only_inside_grow_today():
    calls = _calls_named(_grow_today(), _HELPER)
    assert len(calls) == 2, (
        f"the build must call `{_HELPER}(...)` exactly twice inside `_render_grow_today` "
        f"(trend-hold branch once, buying path once); found {len(calls)}")
    assert len(_calls_named(_TREE, _HELPER)) == 2, (
        f"`{_HELPER}` must have no caller outside `_render_grow_today`")


def test_scan_coverage_trend_call_is_inside_the_branch_before_pacing_with_picks_none():
    entry_if = _entry_hold_if()
    inside = [c for c in _calls_named(_grow_today(), _HELPER) if _inside(c, entry_if)]
    assert len(inside) == 1, (
        f"the build must call `{_HELPER}(_disp, picks=None)` once inside the "
        "`isinstance(_entry_hold_ui, dict)` branch (the trend-hold path)")
    call = inside[0]
    picks = _kw(call, "picks")
    assert picks is not None and isinstance(picks, ast.Constant) and picks.value is None, (
        "the trend-path call must pass `picks=None` (every would-be pick is trend-held, so the "
        "funnel has no pick count)")
    pacing = _calls_named(entry_if, "_render_grow_pacing_disclosures")
    assert len(pacing) == 1, "the trend branch must keep its one `_render_grow_pacing_disclosures` call"
    assert call.lineno < pacing[0].lineno, (
        f"on the trend path the build must call `{_HELPER}(_disp, picks=None)` right BEFORE "
        "`_render_grow_pacing_disclosures(_disp, tone)`")


def test_scan_coverage_buying_path_call_passes_len_new_picks_and_assigns_fr():
    entry_if = _entry_hold_if()
    outside = [c for c in _calls_named(_grow_today(), _HELPER) if not _inside(c, entry_if)]
    assert len(outside) == 1, (
        f"the build must call `{_HELPER}(grow, picks=len(new_picks))` once outside the "
        "`isinstance(_entry_hold_ui, dict)` branch (the buying-day path)")
    call = outside[0]
    picks = _kw(call, "picks")
    assert picks is not None and ast.unparse(picks) == "len(new_picks)", (
        "the buying-path call must pass `picks=len(new_picks)`")
    assigns = [a for a in ast.walk(_grow_today()) if isinstance(a, ast.Assign)
               and a.value is call
               and len(a.targets) == 1 and isinstance(a.targets[0], ast.Name)
               and a.targets[0].id == "_fr"]
    assert len(assigns) == 1, (
        f"the buying-path call must be assigned: `_fr = {_HELPER}(grow, picks=len(new_picks))`; "
        "the Sankey gate reads `_fr`")


# 2 ── what the helper calls ─────────────────────────────────────────────────
def test_helper_calls_grow_paths_show_with_scan_hold_and_returns_early_when_not_shown():
    helper = _one_fn(_HELPER)
    gps = _sc_calls(helper, "grow_paths_show")
    assert len(gps) == 1, (
        f"`{_HELPER}` must call `scan_coverage.grow_paths_show(...)` exactly once "
        f"(it decides which days show the lines); found {len(gps)}")
    assert _kw(gps[0], "scan_hold") is not None, (
        "`scan_coverage.grow_paths_show(...)` must be called with a `scan_hold=` keyword "
        '(`isinstance(grow.get("scan_hold"), dict)`)')
    fr = _sc_calls(helper, "funnel_reach")
    assert fr, f"`{_HELPER}` must call `scan_coverage.funnel_reach` (see the next test)"
    early = [r for r in ast.walk(helper) if isinstance(r, ast.Return)
             and (r.value is None or (isinstance(r.value, ast.Constant) and r.value.value is None))
             and r.lineno < min(c.lineno for c in fr)]
    assert early, (
        f"`{_HELPER}` must `return None` early (before `funnel_reach`) when `grow_paths_show` "
        "says the lines don't show: the caller reads None as 'no funnel, no Sankey'")


def test_helper_calls_funnel_reach_with_finalists_and_picks():
    helper = _one_fn(_HELPER)
    calls = _sc_calls(helper, "funnel_reach")
    assert len(calls) == 1, (
        f"`{_HELPER}` must call `scan_coverage.funnel_reach(...)` exactly once; found {len(calls)}")
    assert _kw(calls[0], "finalists") is not None and _kw(calls[0], "picks") is not None, (
        "`scan_coverage.funnel_reach(...)` must be called with `finalists=` (from "
        '`_grow_composites_coverage["intended"]`) and `picks=` keywords')


def test_helper_calls_movers_view_with_n_movers_and_when():
    helper = _one_fn(_HELPER)
    calls = _sc_calls(helper, "movers_view")
    assert len(calls) == 1, (
        f"`{_HELPER}` must call `scan_coverage.movers_view(...)` exactly once; found {len(calls)}")
    assert _kw(calls[0], "n_movers") is not None and _kw(calls[0], "when") is not None, (
        "`scan_coverage.movers_view(...)` must be called with `n_movers=` (the full movers frame "
        "count) and `when=` (`_move_when_phrase(_now_et())`) keywords")


def test_helper_calls_sector_view_for_the_grow_surface_with_held():
    helper = _one_fn(_HELPER)
    calls = _sc_calls(helper, "sector_view")
    assert len(calls) == 1, (
        f"`{_HELPER}` must call `scan_coverage.sector_view(...)` exactly once; found {len(calls)}")
    surface = _kw(calls[0], "surface")
    assert surface is not None and ast.unparse(surface) == "scan_coverage.SURFACE_GROW", (
        "`scan_coverage.sector_view(...)` must be called with `surface=scan_coverage.SURFACE_GROW`")
    assert _kw(calls[0], "held") is not None, (
        "`scan_coverage.sector_view(...)` must be called with `held=` (the Home-scope "
        "`held_tickers`: Grow leaves held names out of the not-ranked line)")


def test_helper_draws_plain_text_only():
    helper = _one_fn(_HELPER)
    seg = source_segment(_APP, helper)
    assert "unsafe_allow_html" not in seg, (
        f"`{_HELPER}` must draw its three lines with plain `st.caption` (scan_coverage already "
        "`$`-escapes them): no `unsafe_allow_html`")


# 3 ── the old reach plumbing and caption are gone ───────────────────────────
def _guide_branches():
    """The `page == "📖 User Guide"` branch(es): the guide may QUOTE on-screen text."""
    return [n for n in ast.walk(_TREE) if isinstance(n, ast.If)
            and "📖 User Guide" in ast.unparse(n.test) and "page ==" in ast.unparse(n.test)]


def _code_text_outside_guide():
    """app.py's string constants outside the User Guide branch (review NB-4: the guide keeps
    its quote of the on-screen *Breakout movers not checked*; only code must not carry it)."""
    # the branch BODY only: an elif chain nests the later pages in the If's orelse
    guide_ids = {id(x) for g in _guide_branches() for s in g.body for x in ast.walk(s)}
    return "\n".join(n.value for n in ast.walk(_TREE)
                     if isinstance(n, ast.Constant) and isinstance(n.value, str)
                     and id(n) not in guide_ids)


def test_guide_branch_is_found():
    assert len(_guide_branches()) >= 1, "the 📖 User Guide branch must exist (NB-4 scoping)"


@pytest.mark.parametrize("gone", ["_disc_extra_n", "_wl_extra_n", "_reach_parts"])
def test_old_reach_plumbing_is_gone(gone):
    haystack = _APP + "\n" + _str_text(_TREE)
    assert gone not in haystack, (
        f"the build must delete `{gone}` from app.py: the reach line and the discovery count "
        "now come from `scan_coverage.funnel_reach`")


def test_old_movers_caption_literal_is_gone_from_code():
    gone = "Breakout movers not checked"
    assert gone not in _code_text_outside_guide(), (
        f"the build must delete `{gone}` from app.py: the reach line, the discovery count and the "
        "movers 'not checked' caption now come from `scan_coverage.funnel_reach` / `movers_view` "
        "(the same text lives in `scan_coverage._NOT_CHECKED_TEXT`)")


# 4 ── the Sankey reads the funnel the helper returned ───────────────────────
def test_sankey_gate_reads_fr_sankey_and_universe_comes_from_fr_screened():
    gt = _grow_today()
    gates = [n for n in ast.walk(gt) if isinstance(n, ast.If) and "_fr['sankey']" in _q(n.test)]
    assert len(gates) == 1, (
        'the build must gate the reach-funnel Sankey on `if _fr is not None and _fr["sankey"]:` '
        f"(found {len(gates)} `If` tests reading `_fr['sankey']`)")
    assert "_fr is not None" in _q(gates[0].test), (
        'the Sankey gate must be `_fr is not None and _fr["sankey"]` (the helper returns None '
        "when the lines don't show)")
    assigns = {}
    for a in ast.walk(gt):
        if isinstance(a, ast.Assign) and len(a.targets) == 1 and isinstance(a.targets[0], ast.Name):
            assigns.setdefault(a.targets[0].id, []).append(_q(a.value))
    assert any("_fr['screened']" in v for v in assigns.get("_fn_universe", [])), (
        '`_fn_universe` must be assigned from `_fr["screened"]` (the names the screen actually read)')
    assert any("_fr['finalists']" in v for v in assigns.get("_fn_scored", [])), (
        '`_fn_scored` must be assigned from `_fr["finalists"]`')
    assert any(v == "len(new_picks)" for v in assigns.get("_fn_picks", [])), (
        "`_fn_picks` must stay `len(new_picks)`")


# 5 ── cache plumbing: a partial read caches 5 minutes, a full read 30 ───────
def _module_fn(name):
    fns = [n for n in _TREE.body if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(fns) == 1, f"app.py must define module-level `{name}` exactly once (found {len(fns)})"
    return fns[0]


def test_partial_movers_read_class_is_module_level_and_defined_before_scan_movers_ok():
    classes = [n for n in _TREE.body if isinstance(n, ast.ClassDef) and n.name == "PartialMoversRead"]
    assert len(classes) == 1, (
        "the build must add a module-level `class PartialMoversRead(Exception)` just before "
        "`_scan_movers_ok`, carrying the partial frame as `.frame`")
    cls = classes[0]
    ok = _module_fn("_scan_movers_ok")
    first_line = min([ok.lineno] + [d.lineno for d in ok.decorator_list])
    assert cls.end_lineno < first_line, (
        "`PartialMoversRead` must be defined before the `@st.cache_data` decorator of `_scan_movers_ok`")
    assert any(ast.unparse(b) == "Exception" for b in cls.bases), (
        "`PartialMoversRead` must subclass `Exception`")


def test_scan_movers_ok_raises_partial_read_under_movers_cache_long():
    ok = _module_fn("_scan_movers_ok")
    gates = [n for n in ast.walk(ok) if isinstance(n, ast.If)
             and "scan_coverage.movers_cache_long" in ast.unparse(n.test)]
    assert gates, (
        "`_scan_movers_ok` must test `scan_coverage.movers_cache_long(df.attrs)` and, when it is "
        "False, `raise PartialMoversRead(df)` so a partial read is not stored in the 30-minute cache")
    raises = [r for g in gates for r in ast.walk(g) if isinstance(r, ast.Raise)
              and isinstance(r.exc, ast.Call) and ast.unparse(r.exc.func) == "PartialMoversRead"]
    assert raises, (
        "the `movers_cache_long` branch of `_scan_movers_ok` must `raise PartialMoversRead(df)`")


def test_cached_scan_movers_catches_partial_read_before_the_generic_handler():
    fn = _module_fn("_cached_scan_movers")
    tries = [n for n in ast.walk(fn) if isinstance(n, ast.Try)]
    assert tries, "`_cached_scan_movers` must keep its try/except"
    handlers = tries[0].handlers
    types = [ast.unparse(h.type) if h.type is not None else None for h in handlers]
    assert types and types[0] == "PartialMoversRead", (
        "the FIRST handler of `_cached_scan_movers` must be `except PartialMoversRead as _p:` "
        f"(before the generic handler); handler types now: {types}")
    assert "Exception" in types[1:], (
        "`_cached_scan_movers` must keep a later `except Exception` handler (None on a failed read)")
    rets = [r for r in ast.walk(handlers[0]) if isinstance(r, ast.Return)
            and isinstance(r.value, ast.Attribute) and r.value.attr == "frame"]
    assert rets, (
        "the `PartialMoversRead` handler must `return _p.frame` (the partial frame, cached 5 minutes)")


# 6 ── producer: Home synthesis publishes the read record ─────────────────────
def _session_key_assigns(key):
    target = f"st.session_state['{key}']"
    return [a for a in ast.walk(_TREE) if isinstance(a, ast.Assign) and len(a.targets) == 1
            and _q(a.targets[0]) == target]


def _pops(key):
    return [c for c in ast.walk(_TREE) if isinstance(c, ast.Call)
            and ast.unparse(c.func) == "st.session_state.pop"
            and c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value == key]


def test_producer_publishes_movers_coverage_from_read_record():
    rec = [a for a in _session_key_assigns(_MC_KEY)
           if any(ast.unparse(c.args[0]) == "_movers_df" for c in _sc_calls(a.value, "read_record")
                  if c.args)]
    assert len(rec) == 1, (
        f"the build must assign `st.session_state[\"{_MC_KEY}\"] = scan_coverage.read_record(_movers_df)` "
        f"once, right after `_movers_df = _cached_scan_movers(...)` (found {len(rec)})")


def test_producer_publishes_full_movers_count_from_len_movers_df():
    cnt = [a for a in _session_key_assigns(_MN_KEY) if "len(_movers_df)" in ast.unparse(a.value)]
    assert len(cnt) == 1, (
        f"the build must assign `st.session_state[\"{_MN_KEY}\"]` from `len(_movers_df)` (None when "
        f"the frame is None; the FULL movers frame, never the `MOVER_SHORTLIST_SIZE` head); "
        f"found {len(cnt)}")
    assert "head" not in ast.unparse(cnt[0].value), (
        f"`{_MN_KEY}` must count the full movers frame, not `_movers_df.head(...)`")


@pytest.mark.parametrize("key", [_MC_KEY, _MN_KEY])
def test_producer_sets_none_in_the_except_and_pops_in_the_no_scanner_else(key):
    nones = [a for a in _session_key_assigns(key)
             if isinstance(a.value, ast.Constant) and a.value.value is None]
    in_except = [a for a in nones if any(
        isinstance(h, ast.ExceptHandler) and _inside(a, h)
        for t in ast.walk(_TREE) if isinstance(t, ast.Try) and _inside(a, t) for h in t.handlers)]
    assert in_except, (
        f"the build must set `st.session_state[\"{key}\"] = None` in the `except Exception:` beside "
        '`st.session_state["_movers_checked"] = False` (a failed movers block reads "offline", '
        "not clean)")
    # the no-scanner else: an If whose orelse pops `_movers_checked` as one of its OWN
    # statements (a direct `Expr`, not nested: the outer `if _synth_hit:` has the whole MISS
    # path as its orelse, which contains this pop further down)
    elses = [n for n in ast.walk(_TREE) if isinstance(n, ast.If) and n.orelse
             and ast.unparse(n.test) != "_movers_checked is None"
             and any(isinstance(s, ast.Expr) and isinstance(s.value, ast.Call)
                     and ast.unparse(s.value.func) == "st.session_state.pop"
                     and s.value.args and isinstance(s.value.args[0], ast.Constant)
                     and s.value.args[0].value == "_movers_checked"
                     for s in n.orelse)]
    assert len(elses) == 1, (
        "expected exactly one no-scanner `else:` that pops `_movers_checked` "
        f"(found {len(elses)}); the build keeps it")
    popped = [c for s in elses[0].orelse for c in ast.walk(s) if isinstance(c, ast.Call)
              and ast.unparse(c.func) == "st.session_state.pop"
              and c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value == key]
    assert popped, (
        f'the build must pop `"{key}"` in the `else:` that pops `_movers_checked` (no scanner '
        "results: an earlier run's record must not describe this build)")


@pytest.mark.parametrize("key", [_MC_KEY, _MN_KEY])
def test_memo_dict_saves_the_key(key):
    saved = [d for d in ast.walk(_TREE) if isinstance(d, ast.Dict)
             for k, v in zip(d.keys, d.values)
             if isinstance(k, ast.Constant) and k.value == key
             and _q(v) == f"st.session_state.get('{key}')"]
    assert len(saved) == 1, (
        f"the build must add `\"{key}\": st.session_state.get(\"{key}\")` to the Home memo save dict "
        f"beside `\"_movers_checked\"` (found {len(saved)})")


@pytest.mark.parametrize("key", [_MC_KEY, _MN_KEY])
def test_memo_hit_restore_reads_the_key_with_b_get_and_handles_none(key):
    reads = [c for c in ast.walk(_TREE) if isinstance(c, ast.Call)
             and ast.unparse(c.func) == "_b.get"
             and c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value == key]
    assert len(reads) == 1, (
        f"the memo HIT restore must read `_b.get(\"{key}\")` (a memo built before this commit lacks "
        f"it: None = unrecorded); found {len(reads)}")
    branches = [n for n in ast.walk(_TREE) if isinstance(n, ast.If)
                and ast.unparse(n.test) == "_movers_checked is None"]
    assert len(branches) == 1, "the restore keeps its one `if _movers_checked is None:` branch"
    br = branches[0]
    pops = [c for s in br.body for c in ast.walk(s) if isinstance(c, ast.Call)
            and ast.unparse(c.func) == "st.session_state.pop"
            and c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value == key]
    assigns = [a for s in br.orelse for a in ast.walk(s) if isinstance(a, ast.Assign)
               and len(a.targets) == 1 and _q(a.targets[0]) == f"st.session_state['{key}']"]
    assert pops, (
        f'the `if _movers_checked is None:` branch must pop `"{key}"` too (the movers block did not '
        "run for this memo)")
    assert assigns, (
        f'the `else:` of `if _movers_checked is None:` must assign `st.session_state["{key}"]` '
        "from the restored memo value")


# 7 ── unit: st.cache_data pickles the frame; the read record must survive ───
def test_movers_frame_attrs_survive_pickle_with_read_record_unchanged():
    df = pd.DataFrame({"Ticker": ["AAA", "BBB"], "Day Change %": [7.5, 6.1]})
    # as scanner.scan_movers_checked sets them: requested = read + unread + stale + gapped
    df.attrs.update({
        "requested": 10, "read": 6,
        "unread": ["UUU", "VVV"], "stale": ["SSS"],
        "gapped": ["GGG"], "gap_missing": ["2026-12-22"],
        "download_failed": False,
    })
    before = scan_coverage.read_record(df)
    assert before is not None and before["requested"] == 10 and before["read"] == 6
    back = pickle.loads(pickle.dumps(df, protocol=pickle.HIGHEST_PROTOCOL))
    assert back.attrs == df.attrs, "DataFrame.attrs must round-trip through pickle (st.cache_data)"
    assert scan_coverage.read_record(back) == before, (
        "`scan_coverage.read_record` of an unpickled movers frame must equal the original's record")
    assert scan_coverage.movers_cache_long(back.attrs) is False  # 6 of 10 read: the short cache


# 8 ── copy: the Saturday sweep does email on a finding ──────────────────────
def _system_trust_caption():
    calls = [c for c in ast.walk(_TREE) if isinstance(c, ast.Call)
             and ast.unparse(c.func) == "st.caption"
             and "Age is only half the check" in _str_text(c)]
    assert len(calls) == 1, (
        'app.py must keep exactly one System Trust `st.caption` containing "Age is only half the '
        f"check\" (found {len(calls)})")
    return calls[0]


def test_system_trust_caption_no_longer_says_emails_only_for_a_dead_ticker():
    text = _str_text(_system_trust_caption())
    assert "emails you only if it finds a dead ticker" not in text, (
        "the build must reword the System Trust caption: the Saturday liveness sweep also emails "
        "when it keeps a name it couldn't date or check (replace the sentence from 'The Saturday "
        "maintenance job...' to the end, see the C2e spec section D)")


def test_system_trust_caption_names_roster_stale_max_sessions():
    call = _system_trust_caption()
    names = {n.id for n in ast.walk(call) if isinstance(n, ast.Name)}
    assert "ROSTER_STALE_MAX_SESSIONS" in names, (
        "the System Trust caption must be an f-string that interpolates `{ROSTER_STALE_MAX_SESSIONS}` "
        "(imported from stock_analyzer.constants), never a hard-coded number of sessions")


def test_user_guide_weekend_runs_line_no_longer_says_no_email():
    haystack = _APP + "\n" + _str_text(_TREE)
    assert "no email, so they're easy to miss" not in haystack, (
        "the build must reword the User Guide line \"Two more weekend runs — no email, so they're "
        "easy to miss\": the Saturday sweep emails when the liveness check finds a dead ticker, "
        "keeps a name it couldn't date, or can't give a verdict")


# review NB-2 ── an empty discovery list is "not checked", never a read ─────────
def test_scan_movers_ok_raises_on_an_empty_discovery_list():
    fn = [n for n in _TREE.body if isinstance(n, ast.FunctionDef) and n.name == "_scan_movers_ok"]
    assert len(fn) == 1
    ifs = [n for n in ast.walk(fn[0]) if isinstance(n, ast.If)
           and ast.unparse(n.test) == "not tickers"
           and any(isinstance(s, ast.Raise) for s in n.body)]
    assert len(ifs) == 1, (
        "`_scan_movers_ok` must raise when `discovery_tickers` comes back empty (a failed "
        "roster resolve): `_cached_scan_movers` turns it into None -> `_movers_checked` False -> "
        "the standard 'not checked' line, not 'didn't record how many were read'")
    calls = [n for n in ast.walk(fn[0]) if isinstance(n, ast.Call)
             and ast.unparse(n.func) == "scan_movers_checked"]
    assert calls and ifs[0].lineno < calls[0].lineno, "the empty check comes before the scan"

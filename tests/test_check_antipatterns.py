"""Tests for scripts/check_antipatterns.py — the recurring-defect CI gate added
2026-08-04. Locks in the AST detection semantics (a false negative would let a
new bug-class instance ship; a false positive would erode trust in the gate)
and the baseline round-trip. The gate script lives in scripts/, not the package,
so it's loaded by path.
"""
import ast
import importlib.util
import json
from collections import Counter
from pathlib import Path

import pytest
from tests._ast_cache import parse_file_cached

pytestmark = pytest.mark.fast

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_antipatterns.py"
_spec = importlib.util.spec_from_file_location("check_antipatterns", _SCRIPT)
ca = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ca)

# `ca.scan()` walks and AST-parses the entire real repo (app.py + stock_analyzer/)
# -- genuinely expensive, and this file has (had) FOUR independent call sites
# that each paid that cost fresh: this module-level cache + the `xdist_group`
# marks below make it one real scan, shared. Found 2026-09-28 via
# `pytest --durations`: these were the 5 slowest individual tests in the whole
# suite (~266s combined), and pytest-xdist parallelism made it worse, not
# better -- each worker is a separate process, so a per-class cache (see
# TestPolicyConstCollectorAgainstTheRealRepo's old `_CACHE`, which only ever
# helped when all its tests happened to land in the same process) silently
# stopped paying off for whichever of its own three tests landed on a
# different worker. `xdist_group` pins every consumer to one worker so this
# cache is actually shared, not just theoretically shared.
_REAL_SCAN_CACHE: dict = {}


def _cached_parse_ast_module():
    """A private copy of the ``ast`` module whose ``parse`` serves the 234 real
    repo files from tests._ast_cache (unpickle ~1 s) instead of re-compiling them
    (``compile`` was ~half of ca.scan()'s 50-65 s). Only used for the scan below.

    Exactness: a cached tree is used only when the file's decoded bytes, with
    newlines folded the way ``read_text`` folds them, equal the source ``scan()``
    read (a file that changed in between falls through to the real parse). A copy, not a proxy object: the visitor does
    millions of ``ast.X`` lookups and a Python ``__getattr__`` would eat the gain.
    The real ``ast`` module and its ``parse`` are never touched."""
    import types
    real_parse = getattr(ast.parse, "__wrapped__", ast.parse)

    def parse(source, filename="<unknown>", *args, **kwargs):
        if not args and not kwargs and isinstance(source, str):
            try:
                path = Path(filename)
                text = path.read_bytes().decode("utf-8-sig")
                # read_text() folds CRLF / CR to LF; the parser does the same
                # on its input, so the tree (line numbers, columns, string
                # values) is identical either way.
                if text.replace("\r\n", "\n").replace("\r", "\n") == source:
                    return parse_file_cached(path)
            except Exception:
                pass
        return real_parse(source, filename, *args, **kwargs)

    shim = types.ModuleType("ast")
    shim.__dict__.update(ast.__dict__)
    shim.parse = parse
    return shim


def _real_scan():
    if "scan" not in _REAL_SCAN_CACHE:
        real_ast = ca.ast
        ca.ast = _cached_parse_ast_module()
        try:
            _REAL_SCAN_CACHE["scan"] = ca.scan()
        finally:
            ca.ast = real_ast
    return _REAL_SCAN_CACHE["scan"]


# Same idea for app.py's parsed AST specifically -- two more call sites parsed
# the same 44k-line file independently rather than via ca.scan() (they need
# the raw tree, not scan()'s aggregated counters).
_APP_PY_TREE_CACHE: dict = {}


def _app_py_tree():
    if "tree" not in _APP_PY_TREE_CACHE:
        _APP_PY_TREE_CACHE["tree"] = parse_file_cached(Path(__file__).resolve().parent.parent / "app.py")
    return _APP_PY_TREE_CACHE["tree"]


# All real-repo-scanning tests share one xdist worker so the two caches above
# are actually effective under `pytest -n auto` (a per-process cache can't be
# shared across worker processes otherwise). Purely a scheduling hint -- it
# changes nothing about what any test asserts.
_REAL_REPO_GROUP = pytest.mark.xdist_group(name="antipattern_real_repo_scan")


def _rules(code: str) -> set:
    v = ca._Visitor(code)
    v.visit(ast.parse(code))
    return {rule for rule, _ in v.hits}


class TestOfflineSentinel:
    @pytest.mark.parametrize("code", [
        'x = st.session_state.get("k") or []',
        'x = d.get("k") or {}',
        'x = obj.get(key) or ()',
        'x = (held_data.get(t) or {}).get("m") or {}',  # nested — both flagged
    ])
    def test_flags_get_or_empty(self, code):
        assert "OFFLINE_SENTINEL_COLLAPSE" in _rules(code)

    @pytest.mark.parametrize("code", [
        'x = st.session_state.get("k")',        # explicit read — the safe path
        'x = st.session_state.get("k", [])',     # default arg is fine
        'x = some_list or []',                    # not a .get() — not the class
        'x = d.get("k") or compute()',            # non-empty fallback — not it
    ])
    def test_ignores_safe_reads(self, code):
        assert "OFFLINE_SENTINEL_COLLAPSE" not in _rules(code)

    # ── 2026-08-24 audit: the ternary (IfExp) form is the same collapse as
    # `or []`, just spelled differently — a live instance (app.py's F-252
    # broker-drift cross-reference) went undetected until this was added. ──

    @pytest.mark.parametrize("code", [
        'x = d.get("k", []) if isinstance(d, dict) else []',   # get-then-empty
        'x = [] if not isinstance(d, dict) else d.get("k", [])',  # empty-then-get
        'x = d.get("k") if cond else {}',                       # bare .get(), dict default
        'x = () if cond else obj.get(key)',                     # tuple default, reversed
    ])
    def test_flags_ternary_get_or_empty(self, code):
        assert "OFFLINE_SENTINEL_COLLAPSE" in _rules(code)

    @pytest.mark.parametrize("code", [
        'x = d.get("k") if cond else compute()',   # non-empty fallback — not it
        'x = other if cond else d.get("k")',        # neither side is empty
        'x = a if cond else b',                     # no .get() at all
    ])
    def test_ignores_safe_ternaries(self, code):
        assert "OFFLINE_SENTINEL_COLLAPSE" not in _rules(code)


class TestUnsafeHtml:
    @pytest.mark.parametrize("code", [
        'st.markdown(f"<b>{x}</b>", unsafe_allow_html=True)',        # f-string
        'st.markdown("<b>" + x + "</b>", unsafe_allow_html=True)',    # concat
        'st.markdown(html_str, unsafe_allow_html=True)',             # bare name
        'st.markdown("<b>{}</b>".format(x), unsafe_allow_html=True)',  # .format
    ])
    def test_flags_dynamic_html(self, code):
        assert "UNSAFE_HTML_DYNAMIC" in _rules(code)

    @pytest.mark.parametrize("code", [
        'st.markdown("<b>static</b>", unsafe_allow_html=True)',   # literal — safe
        'st.markdown(f"<b>{x}</b>")',                              # no unsafe flag
        'st.markdown(f"<b>{x}</b>", unsafe_allow_html=False)',     # flag False
    ])
    def test_ignores_safe_html(self, code):
        assert "UNSAFE_HTML_DYNAMIC" not in _rules(code)


class TestDateMath:
    def test_flags_utcnow(self):
        assert "NAIVE_UTCNOW" in _rules("t = datetime.utcnow()")

    @pytest.mark.parametrize("code", ["t = date.today()", "t = datetime.today()"])
    def test_flags_naive_today(self, code):
        assert "NAIVE_DATE_TODAY" in _rules(code)

    @pytest.mark.parametrize("code", [
        "t = datetime.now(_ET)",       # tz-aware — the safe path
        "t = now_et()",                # the shared helper
        "t = today_et()",
        "t = some.today(x)",            # .today(arg) — not the bare-call class
    ])
    def test_ignores_tz_aware(self, code):
        r = _rules(code)
        assert "NAIVE_UTCNOW" not in r and "NAIVE_DATE_TODAY" not in r


class TestPctChangeFillDefault:
    """CiRiskWindowStack: pandas 2.x pads a NaN close into a fake 0.0 return,
    pandas 3 does not; an implicit pct_change() default differs prod vs laptop."""

    @pytest.mark.parametrize("code", [
        "r = df['Close'].pct_change()",
        "r = df['Close'].pct_change().dropna()",
        "m = hist['Close'].pct_change(5).iloc[-1]",
        "r = prices.pct_change(periods=20)",
        # 'pad' pads on pandas 2.x like the default and raises on pandas 3.
        "r = prices.pct_change(fill_method='pad')",
        "r = prices.pct_change(fill_method=method)",
    ])
    def test_flags_implicit_fill(self, code):
        assert "PCT_CHANGE_FILL_DEFAULT" in _rules(code)

    @pytest.mark.parametrize("code", [
        "r = df['Close'].pct_change(fill_method=None)",
        "m = hist['Close'].dropna().pct_change(5, fill_method=None).iloc[-1]",
        "r = df.diff()",
    ])
    def test_ignores_explicit_fill(self, code):
        assert "PCT_CHANGE_FILL_DEFAULT" not in _rules(code)

    @_REAL_REPO_GROUP
    def test_real_repo_has_zero_instances(self):
        # Baselines at ZERO: any hit in the scanned paths is a real finding.
        hits = [
            (rel, seg) for rel, ctr in _real_scan().items()
            for (rule, seg) in ctr if rule == "PCT_CHANGE_FILL_DEFAULT"
        ]
        assert hits == []


class TestBaselineRoundTrip:
    def test_serialize_load_round_trip(self, tmp_path, monkeypatch):
        scanned = {"a.py": Counter({("NAIVE_UTCNOW", "datetime.utcnow()"): 2})}
        baseline_file = tmp_path / "baseline.json"
        monkeypatch.setattr(ca, "BASELINE", baseline_file)
        baseline_file.write_text(
            json.dumps({"instances": ca._serialize(scanned)}), encoding="utf-8"
        )
        loaded = ca._load_baseline()
        assert loaded["a.py"][("NAIVE_UTCNOW", "datetime.utcnow()")] == 2

    @_REAL_REPO_GROUP
    def test_real_repo_is_green_against_committed_baseline(self):
        # The committed baseline must cover the current tree — a red default
        # would make the gate meaningless. Same invariant CI runs.
        scanned = _real_scan()
        baseline = ca._load_baseline()
        new = []
        for rel, ctr in scanned.items():
            base = baseline.get(rel, Counter())
            for key, n in ctr.items():
                if n > base.get(key, 0):
                    new.append((rel, key))
        assert not new, f"baseline out of date — regenerate: {new[:5]}"


class TestSentinelBareTruthiness:
    """The D9 form (2026-08-26 app review): the read is clean, and the None is
    destroyed one line later by truthiness. Structurally invisible to
    TestOfflineSentinel's rule, which is why it needed its own."""

    def test_flags_bare_if_on_a_sentinel_read(self):
        code = (
            '_sg = st.session_state.get("_div_recs_cache")\n'
            'if _sg:\n'
            '    pass\n'
        )
        assert "SENTINEL_BARE_TRUTHINESS" in _rules(code)

    def test_flags_negated_form(self):
        code = (
            '_sg = st.session_state.get("_reduce_calls")\n'
            'if not _sg:\n'
            '    pass\n'
        )
        assert "SENTINEL_BARE_TRUTHINESS" in _rules(code)

    @pytest.mark.parametrize("code", [
        # Not a documented coordination key — no None-on-failure contract.
        '_v = st.session_state.get("some_other_key")\nif _v:\n    pass\n',
        # A supplied default is the sibling rule's business, not this one.
        '_v = st.session_state.get("_div_recs_cache", [])\nif _v:\n    pass\n',
        # An explicit `is None` check is the correct idiom.
        '_v = st.session_state.get("_div_recs_cache")\nif _v is None:\n    pass\n',
        # Not a session_state read at all.
        '_v = d.get("_div_recs_cache")\nif _v:\n    pass\n',
    ])
    def test_ignores_non_instances(self, code):
        assert "SENTINEL_BARE_TRUTHINESS" not in _rules(code)

    def test_a_coord_cache_state_guard_clears_the_hit(self):
        """The guard is what silences the rule — NOT a baseline entry. Baselining
        is keyed on the source segment, so deleting the guard would leave the
        segment identical and the gate silently green; this way the hit returns."""
        guarded = (
            '_sg = st.session_state.get("_div_recs_cache")\n'
            'if _coord_cache_state("_div_recs_cache") != "ready":\n'
            '    pass\n'
            'elif _sg:\n'
            '    pass\n'
        )
        assert "SENTINEL_BARE_TRUTHINESS" not in _rules(guarded)

    def test_removing_that_guard_brings_the_hit_back(self):
        unguarded = (
            '_sg = st.session_state.get("_div_recs_cache")\n'
            'if False:\n'
            '    pass\n'
            'elif _sg:\n'
            '    pass\n'
        )
        assert "SENTINEL_BARE_TRUTHINESS" in _rules(unguarded)

    def test_a_guard_on_a_DIFFERENT_key_does_not_clear_the_hit(self):
        """Guard-awareness must be key-specific, or one guard would launder every
        bare test in the same if/elif chain."""
        code = (
            '_sg = st.session_state.get("_div_recs_cache")\n'
            'if _coord_cache_state("_reduce_calls") != "ready":\n'
            '    pass\n'
            'elif _sg:\n'
            '    pass\n'
        )
        assert "SENTINEL_BARE_TRUTHINESS" in _rules(code)

    def test_guard_scope_does_not_leak_past_the_chain(self):
        """A guarded chain must not silence a later, unrelated bare test."""
        code = (
            '_sg = st.session_state.get("_div_recs_cache")\n'
            'if _coord_cache_state("_div_recs_cache") != "ready":\n'
            '    pass\n'
            'elif _sg:\n'
            '    pass\n'
            'if _sg:\n'
            '    pass\n'
        )
        assert "SENTINEL_BARE_TRUTHINESS" in _rules(code)

    def test_guard_does_not_launder_a_bare_test_inside_its_own_branch(self):
        """Reviewer finding (2026-08-26): the guard clears bare tests in the SAME
        chain, but generic_visit also descends into the guard branch's own body —
        which is the degraded branch, precisely where a bare test IS the defect.
        Documented as a known limit; this test pins the behaviour so it cannot
        change silently."""
        code = (
            '_sg = st.session_state.get("_div_recs_cache")\n'
            'if _coord_cache_state("_div_recs_cache") != "ready":\n'
            '    if _sg:\n'
            '        pass\n'
        )
        # KNOWN LIMIT, not an assertion that this is correct: the nested test is
        # cleared. If a future change makes the guard body-aware, flip this to
        # `in` — do not delete the case.
        assert "SENTINEL_BARE_TRUTHINESS" not in _rules(code)

    def test_a_bare_test_in_a_sibling_function_is_not_cleared(self):
        """_sentinel_vars is file-scoped, not per-function. Pins that a read in one
        function and a bare test in another still flags (the conservative
        direction) rather than silently crossing over into a miss."""
        code = (
            'def a():\n'
            '    _sg = st.session_state.get("_div_recs_cache")\n'
            'def b():\n'
            '    if _sg:\n'
            '        pass\n'
        )
        assert "SENTINEL_BARE_TRUTHINESS" in _rules(code)


def _rules_in(code: str, rel: str, consts=("COMPOSITE_BUY",)) -> set:
    """_rules() but for a file-scoped rule — POLICY_DECISION_IN_RENDER depends
    on WHICH file the code is in, which the plain helper cannot express."""
    v = ca._Visitor(code, rel, frozenset(consts))
    v.visit(ast.parse(code))
    return {r for r, _ in v.hits}


class TestPolicyDecisionInRender:
    """A RATCHET, not a bug detector (2026-08-28). Every one of the 95
    baselined instances (90 distinct segments) may be correct today. The point is that app.py is
    38,197 lines that NO test imports, so a policy threshold evaluated there
    gets no verification beyond a screenshot — which is precisely why
    rendering/decision-adjacent defects are the ones that reach production
    while the pure-logic package catches its own. Baselined so nothing must be
    fixed now; a NEW one fails, making extraction the path of least resistance
    instead of a good intention that competes with shipping.
    """

    _DECISION = "x = score >= COMPOSITE_BUY"

    def test_fires_in_the_untested_entrypoints(self):
        assert "POLICY_DECISION_IN_RENDER" in _rules_in(self._DECISION, "app.py")
        assert "POLICY_DECISION_IN_RENDER" in _rules_in(self._DECISION, "cron_runner.py")

    def test_does_not_fire_in_the_pure_logic_package(self):
        """The load-bearing half. Thresholds SHOULD be compared in
        stock_analyzer/ — that is where decisions belong and where they are
        tested. A rule that flagged those would push logic the wrong way."""
        for rel in ("stock_analyzer/daily_briefing.py", "stock_analyzer/risk.py"):
            assert "POLICY_DECISION_IN_RENDER" not in _rules_in(self._DECISION, rel)

    def test_only_policy_constants_count_not_arbitrary_names(self):
        """A comparison against a local or a literal is not a policy decision."""
        assert "POLICY_DECISION_IN_RENDER" not in _rules_in("x = score >= 65", "app.py")
        assert "POLICY_DECISION_IN_RENDER" not in _rules_in("x = a >= b", "app.py")

    def test_detects_the_constant_on_either_side_and_in_compound_tests(self):
        for code in ("x = COMPOSITE_BUY <= score",
                     "x = lo < COMPOSITE_BUY < hi",
                     "x = (score >= COMPOSITE_BUY * 0.9)"):
            assert "POLICY_DECISION_IN_RENDER" in _rules_in(code, "app.py"), code

    def test_an_empty_constant_set_cannot_fire(self):
        """A file that imports no policy constants has no policy decision to
        make — guards against flagging every comparison in the entrypoint."""
        assert "POLICY_DECISION_IN_RENDER" not in _rules_in(
            self._DECISION, "app.py", consts=()
        )

    def test_the_real_render_layer_scope_is_exactly_the_two_entrypoints(self):
        """Pinned by name: silently widening this to stock_analyzer/ would
        invert the rule's intent, and silently narrowing it would disable it."""
        assert ca._RENDER_LAYER == {"app.py", "cron_runner.py"}


class TestPolicyConstCollectorAgainstTheRealRepo:
    """BLOCKING review finding, 2026-08-28 — the tests above cover the VISITOR
    and hand it a hardcoded constant set, so they said nothing about the
    COLLECTOR in scan(). Four separate mutations to that collector passed all
    six of them while taking the rule to ZERO live hits:

        (a.asname or a.name) -> a.name          loses 37 aliased names
        endswith("constants") -> == "constants" 0 hits
        policy_consts not passed to _Visitor    0 hits
        ast.ImportFrom -> ast.Import            0 hits

    And the failure is SILENTLY GREEN: main() only fails on `n > allowed`, so a
    rule that stops finding anything passes. That is the same shape as the
    .venv fail-open in feedback_hook_enforcement — a gate whose broken state is
    indistinguishable from a clean one.

    These tests assert against real scan() output, which is the only thing that
    can catch a collector that has quietly stopped collecting.
    """

    # scan() walks the whole package; shared with every other real-repo test
    # in this module via _real_scan() (module-level cache + xdist_group --
    # see the comment above _REAL_SCAN_CACHE for why the class-local version
    # of this that used to live here stopped paying off under `-n auto`).
    def _scan(self):
        return _real_scan()

    @_REAL_REPO_GROUP
    def test_the_rule_still_finds_real_instances_in_app_py(self):
        """The general fix for silent-fail-open on this rule: if app.py ever
        reports ZERO policy decisions, the collector broke — the file has ~92
        and they are not going to vanish in one commit."""
        hits = sum(n for (rule, _), n in self._scan().get("app.py", {}).items()
                   if rule == "POLICY_DECISION_IN_RENDER")
        assert hits > 50, (
            f"app.py reports {hits} POLICY_DECISION_IN_RENDER hits. A collapse to "
            "near-zero means scan()'s policy-constant collector stopped working, "
            "not that the debt was paid off."
        )

    @_REAL_REPO_GROUP
    def test_the_collector_resolves_aliased_imports(self):
        """`from ... import X as _Y` — dropping `asname` silently loses most of
        the rule's reach in app.py with no other test failing.

        Calls the REAL ca.policy_constants(). An earlier version of this test
        re-implemented the collection logic inline, so it tested a COPY and
        passed happily while the real collector was mutated — the vacuous-test
        trap, inside the test written to prevent it. That is also why the
        collector had to be extracted from scan() to be callable at all."""
        consts = ca.policy_constants(_app_py_tree())
        assert "COMPOSITE_BUY" in consts, "plain import not collected"
        aliased = {c for c in consts if c.startswith("_")}
        assert len(aliased) > 20, (
            f"only {len(aliased)} aliased policy constants collected — `asname` "
            "dropped? app.py aliases dozens (_C_SOFT, _CW, _RO_VIX, ...), and "
            "losing them silently removes most of the rule's reach."
        )

    @_REAL_REPO_GROUP
    def test_the_pure_logic_package_stays_unflagged_in_a_real_scan(self):
        """Scope, against the real tree rather than a synthetic snippet: a rule
        that crept into stock_analyzer/ would push decisions the wrong way."""
        offenders = [
            rel for rel, counter in self._scan().items()
            if rel not in ca._RENDER_LAYER
            and any(rule == "POLICY_DECISION_IN_RENDER" for rule, _ in counter)
        ]
        assert not offenders, f"rule fired outside the render layer: {offenders}"


def _rules_wired(code: str) -> set:
    """`_rules` but wired the way `scan()` wires it — collectors run first.

    Needed because the escaping exemption is only reachable when `escapers` is
    populated from the imports. `_rules` deliberately passes nothing, which is
    the fail-flagged default; using it here would make every exemption test
    pass for the wrong reason (nothing exempted, nothing asserted)."""
    tree = ast.parse(code)
    v = ca._Visitor(code, "app.py", ca.policy_constants(tree), ca.escaping_names(tree))
    v.visit(tree)
    return {rule for rule, _ in v.hits}


_IMPORTS = (
    "from stock_analyzer.util import safe_html as _safe_html\n"
    "from stock_analyzer.util import md_bold_to_html as _md_bold\n"
)


class TestUnsafeHtmlEscapingExemption:
    """2026-08-28. Before this, wrapping a value in `safe_html()` earned ZERO
    credit: the site stayed flagged and merely RE-KEYED the baseline on the new
    source text — twice in one day. The gate charged you for improving escaping
    and paid nothing back, so the rule could never burn down.

    Every test here is written against the direction that matters: an exemption
    granted wrongly is a missed XSS, so the flagged cases are the load-bearing
    ones."""

    def test_fully_wrapped_fstring_is_exempt(self):
        code = _IMPORTS + 'st.markdown(f"<div>{_safe_html(x)}</div>", unsafe_allow_html=True)'
        assert "UNSAFE_HTML_DYNAMIC" not in _rules_wired(code)

    def test_md_bold_to_html_also_counts(self):
        """It escapes FIRST and only then converts **x** to <b>, so its output
        carries no attacker-controlled markup either."""
        code = _IMPORTS + 'st.markdown(f"<div>{_md_bold(x)}</div>", unsafe_allow_html=True)'
        assert "UNSAFE_HTML_DYNAMIC" not in _rules_wired(code)

    def test_fstring_with_no_interpolation_is_exempt(self):
        """A pure literal that happens to use f-quoting. The rule flagged 6 of
        these; there is nothing dynamic about them."""
        code = 'st.markdown(f"<div>static</div>", unsafe_allow_html=True)'
        assert "UNSAFE_HTML_DYNAMIC" not in _rules_wired(code)

    # ── The load-bearing half: these MUST stay flagged ──────────────────────

    def test_partially_wrapped_stays_flagged(self):
        """8 real sites are this shape. Exempting them would be the actual
        security regression — one escaped value does not launder its neighbour."""
        code = _IMPORTS + 'st.markdown(f"<div>{_safe_html(a)}{b}</div>", unsafe_allow_html=True)'
        assert "UNSAFE_HTML_DYNAMIC" in _rules_wired(code)

    def test_unwrapped_stays_flagged(self):
        code = _IMPORTS + 'st.markdown(f"<div>{x}</div>", unsafe_allow_html=True)'
        assert "UNSAFE_HTML_DYNAMIC" in _rules_wired(code)

    def test_an_escaper_nested_inside_another_call_earns_nothing(self):
        """Only the OUTERMOST expression is inspected. `outer()` could undo the
        escaping, and the rule cannot know that it doesn't."""
        code = _IMPORTS + 'st.markdown(f"<div>{outer(_safe_html(x))}</div>", unsafe_allow_html=True)'
        assert "UNSAFE_HTML_DYNAMIC" in _rules_wired(code)

    def test_escaper_in_a_binop_earns_nothing(self):
        code = _IMPORTS + 'st.markdown(f"<div>{_safe_html(a) + b}</div>", unsafe_allow_html=True)'
        assert "UNSAFE_HTML_DYNAMIC" in _rules_wired(code)

    def test_a_locally_defined_lookalike_earns_nothing(self):
        """THE reason `escaping_names` resolves from the import instead of a
        hardcoded name list. A local `def safe_html` that escapes nothing must
        not be able to buy an exemption by picking the right name."""
        code = (
            "def safe_html(v):\n    return v\n"
            'st.markdown(f"<div>{safe_html(x)}</div>", unsafe_allow_html=True)'
        )
        assert "UNSAFE_HTML_DYNAMIC" in _rules_wired(code)

    def test_no_escapers_collected_means_no_exemptions(self):
        """Fail toward flagging. If the collector silently stops collecting —
        the failure mode that took POLICY_DECISION_IN_RENDER to zero hits — the
        result must be MORE flags, never fewer."""
        code = 'st.markdown(f"<div>{_safe_html(x)}</div>", unsafe_allow_html=True)'
        assert "UNSAFE_HTML_DYNAMIC" in _rules_wired(code), (
            "no util import present, so nothing may be exempted"
        )

    # ── safe_link (2026-10-19): credited exactly like safe_html ─────────────

    _LINK_IMPORT = "from stock_analyzer.util import safe_link as _safe_link\n"

    def test_fully_wrapped_safe_text_is_exempt_and_partial_is_not(self):
        imp = "from stock_analyzer.util import safe_text as _safe_text\n"
        ok = imp + 'st.markdown(f"<div>{_safe_text(x)}</div>", unsafe_allow_html=True)'
        part = imp + 'st.markdown(f"<div>{_safe_text(x)}{b}</div>", unsafe_allow_html=True)'
        assert "UNSAFE_HTML_DYNAMIC" not in _rules_wired(ok)
        assert "UNSAFE_HTML_DYNAMIC" in _rules_wired(part)

    def test_fully_wrapped_safe_link_is_exempt(self):
        """safe_link escapes title, url AND style internally, so a site whose
        every interpolation is a direct safe_link call is fully escaped."""
        code = self._LINK_IMPORT + 'st.markdown(f"<div>{_safe_link(u, t)}</div>", unsafe_allow_html=True)'
        assert "UNSAFE_HTML_DYNAMIC" not in _rules_wired(code)

    def test_partially_wrapped_safe_link_stays_flagged(self):
        code = self._LINK_IMPORT + 'st.markdown(f"<div>{_safe_link(u, t)}{b}</div>", unsafe_allow_html=True)'
        assert "UNSAFE_HTML_DYNAMIC" in _rules_wired(code)

    def test_safe_link_nested_in_another_call_earns_nothing(self):
        code = self._LINK_IMPORT + 'st.markdown(f"<div>{outer(_safe_link(u, t))}</div>", unsafe_allow_html=True)'
        assert "UNSAFE_HTML_DYNAMIC" in _rules_wired(code)

    def test_a_locally_defined_safe_link_lookalike_earns_nothing(self):
        code = (
            "def safe_link(u, t):\n    return t\n"
            'st.markdown(f"<div>{safe_link(u, t)}</div>", unsafe_allow_html=True)'
        )
        assert "UNSAFE_HTML_DYNAMIC" in _rules_wired(code)

    def test_safe_link_without_an_import_earns_nothing(self):
        """Credit is resolved from the IMPORT, never from the bare name."""
        code = 'st.markdown(f"<div>{safe_link(u, t)}</div>", unsafe_allow_html=True)'
        assert "UNSAFE_HTML_DYNAMIC" in _rules_wired(code)

    def test_safe_link_from_another_util_module_earns_nothing(self):
        """`providers._util` also ends in "util"; only `stock_analyzer.util`
        may grant credit."""
        code = (
            "from stock_analyzer.providers._util import safe_link\n"
            'st.markdown(f"<div>{safe_link(u, t)}</div>", unsafe_allow_html=True)'
        )
        assert "UNSAFE_HTML_DYNAMIC" in _rules_wired(code)

    def test_a_shadowed_safe_link_alias_earns_nothing(self):
        """The alias is imported, then rebound elsewhere — the binding no longer
        provably is the escaper, so credit is revoked."""
        code = (
            "from stock_analyzer.util import safe_link as _sl\n"
            "_sl = something\n"
            'st.markdown(f"<div>{_sl(u, t)}</div>", unsafe_allow_html=True)'
        )
        assert "UNSAFE_HTML_DYNAMIC" in _rules_wired(code)

    # ── The collector itself ────────────────────────────────────────────────

    def test_collector_resolves_aliases(self):
        names = ca.escaping_names(ast.parse(_IMPORTS))
        assert names == {"_safe_html", "_md_bold"}

    def test_collector_ignores_non_escaping_imports_from_util(self):
        """util also exports get_or_offline, stop_recovery_state, etc. None of
        them escape anything, so none may grant an exemption."""
        code = "from stock_analyzer.util import get_or_offline, stop_recovery_state\n"
        assert ca.escaping_names(ast.parse(code)) == frozenset()

    @_REAL_REPO_GROUP
    def test_collector_finds_the_real_aliases_in_app_py(self):
        """Against the REAL file, not a snippet — the scar from the vacuous
        alias test that re-implemented the collector and so could never fail.
        This is also how the third alias `_sh` was discovered."""
        names = ca.escaping_names(_app_py_tree())
        assert names, "collector went dark against the real app.py"
        assert "_md_bold" in names and "_safe_html" in names

    @_REAL_REPO_GROUP
    def test_live_count_equals_the_committed_baseline_exactly(self):
        """A gate whose broken state is GREEN is worse than no gate: the check
        only fails on `n > allowed`, so it is structurally blind to a SHRINK —
        an over-broad exemption reads as success.

        This asserts EQUALITY, which catches over-broadening at one-instance
        granularity. A `> 250` floor was tried first and measured too loose to
        be worth having: of the three unsafe mutations, `all`→`any` leaves 282
        and "credit any Call" leaves 269 — both sail past it — and only
        "exempt any f-string" (68) trips it. It covered 1 of 3 while looking
        like it covered the class.

        It is also the symmetric half of the existing green-vs-baseline test,
        which only looks upward."""
        live = sum(
            n for counter in _real_scan().values()
            for (rule, _), n in counter.items()
            if rule == "UNSAFE_HTML_DYNAMIC"
        )
        baseline = json.loads(
            (Path(__file__).resolve().parent.parent
             / "scripts" / "antipattern_baseline.json").read_text(encoding="utf-8")
        )
        expected = sum(
            n for rules in baseline["instances"].values()
            for key, n in rules.items()
            if key.split("\x1f")[0] == "UNSAFE_HTML_DYNAMIC"
        )
        assert live == expected, (
            f"live UNSAFE_HTML_DYNAMIC is {live}, baseline says {expected}. "
            "A DROP means an exemption widened — re-derive it before "
            "regenerating; a RISE means a new instance."
        )

    # ── The exemption attaches to a BINDING, not a spelling ──────────────────
    # BLOCKING review finding 2026-08-28: the collected set is module-wide and
    # scope-blind, so four ways of reusing an escaper's NAME earned its credit.
    # `_sh` was live in this shape — a function-local import in app.py, with the
    # same name separately assigned six unrelated values elsewhere in the file.

    @pytest.mark.parametrize("shadow", [
        "def _safe_html(v):\n    return v\n",              # redefined
        "_safe_html = lambda v: v\n",                        # rebound
        "def render(_safe_html):\n    pass\n",               # parameter
        "for _safe_html in items:\n    pass\n",              # loop target
        "with open(p) as _safe_html:\n    pass\n",           # with-as
        "_safe_html, other = f()\n",                         # tuple unpack
    ])
    def test_a_shadowed_alias_loses_its_exemption(self, shadow):
        code = (
            "from stock_analyzer.util import safe_html as _safe_html\n"
            + shadow
            + 'st.markdown(f"<div>{_safe_html(x)}</div>", unsafe_allow_html=True)'
        )
        assert ca.escaping_names(ast.parse(code)) == frozenset(), (
            "a name bound elsewhere in the module must not grant an exemption"
        )
        assert "UNSAFE_HTML_DYNAMIC" in _rules_wired(code)

    def test_an_unshadowed_alias_keeps_its_exemption(self):
        """The control. Without this, the test above would pass just as well if
        the collector had stopped collecting entirely."""
        code = _IMPORTS + 'st.markdown(f"<div>{_safe_html(x)}</div>", unsafe_allow_html=True)'
        assert ca.escaping_names(ast.parse(code)) == {"_safe_html", "_md_bold"}
        assert "UNSAFE_HTML_DYNAMIC" not in _rules_wired(code)

    def test_a_similarly_named_module_does_not_grant_credit(self):
        """`endswith("util")` also matched `providers._util`, which IS imported
        here. Breadth is safe for the withholding rules and unsafe for this
        one."""
        code = (
            "from stock_analyzer.providers._util import safe_html as _safe_html\n"
            'st.markdown(f"<div>{_safe_html(x)}</div>", unsafe_allow_html=True)'
        )
        assert ca.escaping_names(ast.parse(code)) == frozenset()
        assert "UNSAFE_HTML_DYNAMIC" in _rules_wired(code)

    def test_a_nested_format_spec_revokes_the_exemption(self):
        """A spec's FILL character is arbitrary — `:<<40` pads with `<` — and a
        nested spec makes it runtime-controlled, in a second interpolation the
        rule never inspects. Zero live sites; refused rather than argued."""
        code = _IMPORTS + 'st.markdown(f"<div>{_safe_html(x):{spec}}</div>", unsafe_allow_html=True)'
        assert "UNSAFE_HTML_DYNAMIC" in _rules_wired(code)

    def test_a_static_format_spec_is_still_fine(self):
        code = _IMPORTS + 'st.markdown(f"<div>{_safe_html(x):>20}</div>", unsafe_allow_html=True)'
        assert "UNSAFE_HTML_DYNAMIC" not in _rules_wired(code)


class TestSourceSegmentMatchesStdlib:
    """_Visitor._source_segment replaced ast.get_source_segment for speed (the
    stdlib re-splits the whole file on every call -- ~half the scan's runtime
    on app.py, 2026-10-13). Segments are the BASELINE KEYS, so any drift would
    either hide real instances or flag baselined ones. Compared node-by-node
    against the stdlib on inputs chosen to break a naive reimplementation."""

    _SOURCES = [
        # multi-byte chars before and inside a node (col offsets are BYTES)
        's = "héllo — ☃"; t = st.session_state.get("ключ") or {}\n',
        'x = f"{a!r} 🚀 {b:>{w}}"\n',
        # multi-line nodes, CRLF, lone CR, form feed, tabs, blank lines
        "def f(a,\r\n      b):\r\n    return (a +\r\n            b)\r\n",
        "y = (1,\r 2)\r",
        "\x0cz = [\n\t1,\n\n\t2,\n]\n",
        'if (st.session_state.get("_k")\n        or []):\n    pass\n',
    ]

    @staticmethod
    def _visitor(src):
        v = ca._Visitor.__new__(ca._Visitor)
        v.src, v._lines = src, None
        return v

    @pytest.mark.parametrize("src", _SOURCES)
    def test_every_node_matches_the_stdlib(self, src):
        tree = ast.parse(src)
        v = self._visitor(src)
        nodes = [n for n in ast.walk(tree) if hasattr(n, "end_col_offset")]
        assert nodes
        for n in nodes:
            assert v._source_segment(n) == ast.get_source_segment(src, n), ast.dump(n)

    def test_node_without_location_returns_none(self):
        assert self._visitor("x = 1\n")._source_segment(ast.Load()) is None

    def test_matches_on_a_real_target_file(self):
        path = ca.ROOT / "cron_runner.py"
        src = path.read_text(encoding="utf-8-sig")
        tree = ast.parse(src)
        v = self._visitor(src)
        # Sparse sample: each stdlib call re-splits the file (the very cost
        # being avoided), so a dense sample makes this test slow under load.
        nodes = [n for n in ast.walk(tree) if hasattr(n, "end_col_offset")][::60]
        assert len(nodes) > 100
        for n in nodes:
            assert v._source_segment(n) == ast.get_source_segment(src, n)


class TestMarkdownDollarPair:
    """MARKDOWN_DOLLAR_PAIR (2026-10-23): 2+ unescaped `$` in one string handed to
    a markdown-rendering Streamlit call is parsed as inline LaTeX."""

    @staticmethod
    def _hits(code, rel="app.py", rule="MARKDOWN_DOLLAR_PAIR"):
        v = ca._Visitor(code, rel)
        v.visit(ast.parse(code))
        return [seg for r, seg in v.hits if r == rule]

    @pytest.mark.parametrize("code", [
        'st.caption(f"a ${x:.2f} b ${y:.2f}")',
        'st.info("a $1 b $2")',
        'st.markdown(body=f"${a} ${b}")',
        'st.checkbox("x", help="costs $5 or $10")',
        'st.caption(f"{_m(f\'${a}\')} then {_m(f\'${b}\')}")',   # nested in one f-string
        'st.caption("a $1 " + "b $2")',
        'st.caption("a $%s b $%s" % (1, 2))',
        'st.caption("a ${} b ${}".format(1, 2))',
        'st.caption(("$1 " if c else "x") + ("$2" if d else "y"))',
    ])
    def test_flags_two_unescaped_dollars(self, code):
        assert len(self._hits(code)) == 1

    @pytest.mark.parametrize("code", [
        'st.caption(f"a \\\\${x} b \\\\${y}")',                 # doubled-backslash escapes
        'st.caption(f"a ${x} b")',                              # one dollar
        'st.metric("x", f"${a} ${b}")',                         # metric does not render markdown
        'st.markdown(f"${a} ${b}", unsafe_allow_html=True)',    # raw HTML: out of scope
        'st.caption("a $1" if c else "b $2")',                  # one branch renders
        'logger.error("$1 $2")',
        'logging.warning("$1 $2")',
        '_log.info("$1 $2")',
        'st.caption(s.replace("$", chr(92) + "$"))',            # the runtime escape idiom
        'st.caption(f"{a}")',                                   # nothing static
    ])
    def test_ignores_safe_shapes(self, code):
        assert self._hits(code) == []

    def test_outside_render_layer_is_ignored(self):
        assert self._hits('st.caption("$1 $2")', rel="stock_analyzer/x.py") == []

    def test_name_traced_one_level_in_function(self):
        code = 'def f():\n    t = f"${a} and ${b}"\n    st.caption(t)\n'
        assert len(self._hits(code)) == 1

    def test_name_traced_via_augassign(self):
        code = 'def f():\n    t = "x"\n    t += " $1 and $2"\n    st.caption(t)\n'
        assert len(self._hits(code)) == 1

    def test_name_not_traced_past_one_level(self):
        code = 'def f():\n    a = "$1 $2"\n    b = a\n    st.caption(b)\n'
        assert self._hits(code) == []

    def test_name_is_scoped_to_enclosing_function(self):
        code = 'def f():\n    t = "$1 $2"\ndef g():\n    st.caption(t)\n'
        assert self._hits(code) == []

    def test_module_level_name_traced(self):
        code = 't = "$1 $2"\nst.caption(t)\n'
        assert len(self._hits(code)) == 1

    def test_pieces_with_one_dollar_each_are_a_documented_miss(self):
        code = 'def f():\n    t = "a $1"\n    t += " b $2"\n    st.caption(t)\n'
        assert self._hits(code) == []

    def test_join_counts_one_row(self):
        assert self._hits('st.caption(", ".join(f"${a} ${b}" for a in r))') != []
        assert self._hits('st.caption(", ".join(f"${a}" for a in r))') == []

    def test_body_and_help_on_one_call_is_one_hit(self):
        code = 'st.markdown("$1 $2", help="$3 $4")'
        assert len(self._hits(code)) == 1

    def test_dollar_helper_directly(self):
        n = lambda s: ca._static_dollar_count(ast.parse(s, mode="eval").body)
        assert n('"$a $b"') == 2
        assert n('"\\\\$a $b"') == 1
        assert n('1') == 0


class TestHtmlLiteralBold:
    """HTML_LITERAL_BOLD (2026-10-23): markdown is not processed inside raw HTML."""

    @staticmethod
    def _hits(code, rel="app.py"):
        v = ca._Visitor(code, rel)
        v.visit(ast.parse(code))
        return [seg for r, seg in v.hits if r == "HTML_LITERAL_BOLD"]

    @pytest.mark.parametrize("code", [
        'st.markdown("<div>**x**</div>", unsafe_allow_html=True)',
        'st.markdown("<DIV class=a>**x**</DIV>", unsafe_allow_html=True)',
        'st.markdown("  <p>**x**</p>", unsafe_allow_html=True)',
        'st.markdown("y" if c else "<div>**x**</div>", unsafe_allow_html=True)',
        'st.markdown(f"<div>**{t}**</div>", unsafe_allow_html=True)',
        'st.markdown(body="<p>**x**</p>", unsafe_allow_html=True)',
        'st.markdown("<p>" + "**x**", unsafe_allow_html=True)',
        'st.markdown("<p>**x**</p>" if c else "y", unsafe_allow_html=True)',
        'st.markdown("<p>**{}**</p>".format(t), unsafe_allow_html=True)',
        'st.markdown(f"<p>{_md_bold(a)}</p>**x**", unsafe_allow_html=True)',
    ])
    def test_flags_literal_bold_in_raw_html(self, code):
        assert len(self._hits(code)) == 1

    @pytest.mark.parametrize("code", [
        'st.markdown(_md_bold("<div>**x**</div>"), unsafe_allow_html=True)',
        'st.markdown(f"<div>{_md_bold(\'**x**\')}</div>", unsafe_allow_html=True)',
        'st.markdown(md_bold_to_html("**x**"), unsafe_allow_html=True)',
        'st.markdown("**x**")',                                  # real markdown, no raw HTML
        'st.markdown("**x**", unsafe_allow_html=False)',
        'st.markdown("<div>x</div>", unsafe_allow_html=True)',
        'st.markdown("<span>**x**</span>", unsafe_allow_html=True)',
        'st.markdown("**x** <span>y</span>", unsafe_allow_html=True)',
        'st.markdown("<small>• **x**</small>", unsafe_allow_html=True)',
        'st.markdown("<divider>**x**</divider>", unsafe_allow_html=True)',
        'st.markdown(f"{a}<div>**x**</div>", unsafe_allow_html=True)',
    ])
    def test_ignores_safe_shapes(self, code):
        assert self._hits(code) == []

    def test_outside_render_layer_is_ignored(self):
        code = 'st.markdown("<b>**x**</b>", unsafe_allow_html=True)'
        assert self._hits(code, rel="stock_analyzer/x.py") == []

    def test_name_traced_one_level(self):
        code = 'def f():\n    h = "<p>**x**</p>"\n    st.markdown(h, unsafe_allow_html=True)\n'
        assert len(self._hits(code)) == 1

    def test_runtime_value_is_a_documented_miss(self):
        code = 'st.markdown(f"<div>{advisor_text()}</div>", unsafe_allow_html=True)'
        assert self._hits(code) == []


class TestDollarPairWriteReceiver:
    def test_write_requires_bare_st_receiver(self):
        def hits(code):
            v = ca._Visitor(code, "app.py")
            v.visit(ast.parse(code))
            return [1 for r, _ in v.hits if r == "MARKDOWN_DOLLAR_PAIR"]
        assert len(hits('st.write("$1 $2")')) == 1
        assert hits('f.write("$1 $2")') == []
        assert hits('sys.stdout.write("$1 $2")') == []
        assert len(hits('f.caption("$1 $2")')) == 1   # other attrs keep any receiver


class TestDisclaimerText:
    """Batch 1d (AwarenessOnlyText): a string literal that disclaims instead of deciding
    ("awareness only", "informational only", "context only", "not a gate", "never changes a
    recommendation", "your call"). Baseline-gated: existing sites stay until their batches;
    docstrings are excluded and comments are never seen by the AST."""

    @staticmethod
    def _hits(code: str):
        v = ca._Visitor(code)
        v.visit(ast.parse(code))
        return [seg for rule, seg in v.hits if rule == "DISCLAIMER_TEXT"]

    @pytest.mark.parametrize("code", [
        'st.caption("Awareness only; this never changes a recommendation.")',
        'x = "informational only"',
        'x = "For CONTEXT ONLY, not advice"',
        'x = "this is not a gate"',
        'x = "which never changes a recommendation"',
        'x = "that is your call"',
        'x = f"{n} names. Awareness only: {why}"',                   # f-string constant part
        'x = ("awareness "\n     "only")',                            # implicit concatenation
        'x = f"{\'awareness only\' if a else \'\'}"',                 # inside an interpolation
    ])
    def test_flags_a_disclaimer_literal(self, code):
        assert self._hits(code), code

    @pytest.mark.parametrize("code", [
        '"""This module is awareness only."""\nx = 1',                   # module docstring
        'def f():\n    """Awareness only: a docstring."""\n    return 1',
        'class C:\n    """Not a gate: a docstring."""\n    x = 1',
        'async def f():\n    """Your call."""\n    return 1',
        '# awareness only (a comment)\nx = 1',                          # comments are never seen
        'x = "No group decision: the app has no cap on correlated groups yet."',
        'x = "Trim 25% of ANT."',
    ])
    def test_ignores_docstrings_comments_and_deciding_text(self, code):
        assert self._hits(code) == [], code

    @pytest.mark.parametrize("text", [
        "Check the S&P 500 before acting on one.",
        "Check it at your broker before relying on today's calls.",
        "Review them yourself alongside the de-risk cards.",
        "Refresh the page; if this stays, check your own exit levels.",
    ])
    def test_engine_hand_back_phrases_are_flagged_only_in_stock_analyzer(self, text):
        # B-W1 (2026-12-31): the engine-only phrases. app.py / cron_runner.py are out of scope
        # (the User Guide and other lanes' batches), so the same literal there is not a hit.
        code = f'x = "{text}"'
        v = ca._Visitor(code, rel="stock_analyzer/risk_off_check.py")
        v.visit(ast.parse(code))
        assert [s for r, s in v.hits if r == "DISCLAIMER_TEXT"], text
        v = ca._Visitor(code, rel="app.py")
        v.visit(ast.parse(code))
        assert [s for r, s in v.hits if r == "DISCLAIMER_TEXT"] == [], text

    def test_the_b_w1_decision_lines_are_not_flagged(self):
        from stock_analyzer import macro_release, risk_off_check
        for text in (risk_off_check._DECISION, macro_release._TRIGGER_AFTER_RELEASE):
            code = f"x = {text!r}"
            v = ca._Visitor(code, rel="stock_analyzer/x.py")
            v.visit(ast.parse(code))
            assert [s for r, s in v.hits if r == "DISCLAIMER_TEXT"] == [], text

    def test_a_string_in_the_body_after_a_docstring_is_still_flagged(self):
        code = 'def f():\n    """Doc."""\n    return "awareness only"'
        assert len(self._hits(code)) == 1

    def test_the_key_is_stable_and_counts_each_occurrence(self):
        one = self._hits('x = "a. Awareness only. b"')
        two = self._hits('x = "a. Awareness only. b"\ny = "a. Awareness only. b"')
        assert one and two == one + one                 # same key twice -> count 2 in the Counter
        # a different surrounding text is a different key
        assert self._hits('x = "c. Awareness only. d"') != one

    @_REAL_REPO_GROUP
    def test_a_new_instance_fails_against_the_committed_baseline(self):
        scanned = _real_scan()
        baseline = ca._load_baseline()
        # the committed baseline covers every current instance ...
        for rel, ctr in scanned.items():
            base = baseline.get(rel, Counter())
            for key, n in ctr.items():
                if key[0] == "DISCLAIMER_TEXT":
                    assert n <= base.get(key, 0), (rel, key)
        # ... and one more of an already-baselined key would be flagged.
        some = next(((rel, key, n) for rel, ctr in scanned.items()
                     for key, n in ctr.items() if key[0] == "DISCLAIMER_TEXT"), None)
        assert some is not None
        rel, key, n = some
        assert n + 1 > baseline[rel][key]

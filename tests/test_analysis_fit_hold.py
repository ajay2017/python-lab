"""Batch 4b (AnalysisSizesHeld): 📈 Analysis withholds the size on a hard portfolio-fit
hold (docs/plans/analysis-sizes-held-4b-spec.md).

The decision is `stock_analyzer.analysis_fit_hold` (pure, tested at every branch and
boundary, every boundary read from `constants.py`); app.py is render-only wiring that no
test imports, so its wiring is pinned structurally. Every "withheld" test has a firing
control (a sized twin).
"""
import ast
import pathlib
import re
import subprocess

import pytest

from stock_analyzer import analysis_fit_hold as afh
from stock_analyzer import beta_fit_gate as bfg
from stock_analyzer import buy_check_state as bcs
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import watchlist_advisor as wa
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.buy_check_state import UNPRICED_ALL
from stock_analyzer.constants import (
    PORTFOLIO_BETA_CEILING, SECTOR_CEILING, SECTOR_ELEVATED, TICKER_BETA_CRITICAL,
    TICKER_BETA_HIGH,
)

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
APP = (_ROOT / "app.py").read_text(encoding="utf-8")

_EPS = 0.01
READY = {"state": "ready", "unpriced_sectors": set(), "unpriced": {}}
FLAT = {"state": "flat", "unpriced_sectors": None, "unpriced": None}
UNKNOWN = {"state": "unknown", "unpriced_sectors": None, "unpriced": None}
_EMPTY_ENTRY = {"holds": [], "unchecked": [], "passed": [], "binding": None}


def _sized():
    """A not-held Buy the entry check let through."""
    return ee.analysis_entry_hold(basis="equity", label="Buy", held=False,
                                  entry=dict(_EMPTY_ENTRY))


def _held_by(check="news", reason="its news is negative"):
    h = {"check": check, "reason": reason, "clears_when": "tomorrow"}
    return ee.analysis_entry_hold(
        basis="equity", label="Buy", held=False,
        entry={"holds": [h], "unchecked": [], "passed": [], "binding": h})


def _sctx(weight=0.0, sector="Technology", classified=True):
    return {"sector": sector, "classified": classified, "label_source": "curated",
            "provider_label": None, "weight_pct": weight}


def _bf(pb=1.0, fit=READY):
    return {"portfolio_beta": pb, "fit_state": fit}


def _bundle(beta):
    return {"risk_metrics": {"beta": beta}}


def _apply(decision=None, *, weight=0.0, pb=1.0, tb=1.0, fit=READY, classified=True,
           holdings_state="ready", sctx="default", beta_fit="default", bundle="default"):
    return afh.apply(
        _sized() if decision is None else decision, ticker="NEWT",
        bundle=_bundle(tb) if bundle == "default" else bundle,
        sctx=_sctx(weight, classified=classified) if sctx == "default" else sctx,
        beta_fit=_bf(pb, fit) if beta_fit == "default" else beta_fit,
        holdings_state=holdings_state)


def _etf_bundle(beta):
    """A fund bundle: no provider sector, asset_type etf."""
    return {"asset_type": ASSET_TYPE_ETF, "sector": "", "risk_metrics": {"beta": beta}}


def _no_markup(text):
    assert "**" not in text and "$" not in text, text


# ═════════════════ 1. every hard kind withholds; the controls are sized ═══════
def test_control_clean_book_is_sized():
    out = _apply()
    assert out["offer_size"] is True
    assert out["hold"] is None and out["holds"] == []


def test_sector_at_ceiling_withholds_with_plain_reason():
    out = _apply(weight=SECTOR_CEILING)
    assert out["offer_size"] is False
    h = out["hold"]
    assert h["check"] == "fit_sector"
    assert h["reason"] == (f"Technology is already {SECTOR_CEILING:.0f}% of your book, "
                           f"at or above the {SECTOR_CEILING:.0f}% sector cap")
    assert h["clears_when"] == f"Technology is back under {SECTOR_CEILING:.0f}% of your book"
    assert out["holds"] == [h]
    assert out["reason_if_no_size"] == h["reason"]
    assert h["gate_value"] == SECTOR_CEILING


def test_sector_unknown_withholds():
    out = _apply(classified=False)
    h = out["hold"]
    assert out["offer_size"] is False and h["check"] == "fit_sector_unknown"
    assert h["reason"] == "its sector couldn't be classified, so the sector cap couldn't be checked"
    assert h["clears_when"] == "its sector can be identified"


def test_beta_breach_withholds_with_both_betas():
    out = _apply(pb=PORTFOLIO_BETA_CEILING + _EPS, tb=TICKER_BETA_CRITICAL + _EPS)
    h = out["hold"]
    assert out["offer_size"] is False and h["check"] == "fit_beta"
    assert h["reason"] == (
        f"your book's beta is {PORTFOLIO_BETA_CEILING + _EPS:.2f} "
        f"(over {PORTFOLIO_BETA_CEILING:.1f}) and this name's beta is "
        f"{TICKER_BETA_CRITICAL + _EPS:.2f} (over {TICKER_BETA_CRITICAL:.1f})")
    assert h["clears_when"] == (f"your book's beta is back at or under "
                                f"{PORTFOLIO_BETA_CEILING:.1f}")
    assert h["gate_value"] == pytest.approx(TICKER_BETA_CRITICAL + _EPS)


def test_fit_unknown_withholds():
    out = _apply(fit=UNKNOWN)
    h = out["hold"]
    assert out["offer_size"] is False and h["check"] == "fit_unknown"
    assert h["reason"] == ("your holdings couldn't be loaded or priced, so how it fits "
                           "your book couldn't be checked")
    assert h["clears_when"] == "at the next 🏠 Home build that can read them"


def test_unreadable_beta_fit_reads_as_fit_unknown():
    out = _apply(beta_fit=None)
    assert out["offer_size"] is False and out["hold"]["check"] == "fit_unknown"


@pytest.mark.parametrize("unpriced", [
    {"AAA": "Technology"},
    {"AAA": UNPRICED_ALL},
])
def test_fit_unpriced_withholds_with_the_modules_own_text(unpriced):
    from stock_analyzer import sector_unpriced as su
    fit = {"state": "ready", "unpriced_sectors": set(unpriced.values()), "unpriced": unpriced}
    out = _apply(fit=fit)
    h = out["hold"]
    want = su.decide("Technology", unpriced, lane="watchlist")
    assert out["offer_size"] is False and h["check"] == "fit_unpriced"
    assert h["reason"] == want["reason"]
    assert h["clears_when"] == want["clears_when"]


def test_unpriced_in_another_sector_keeps_the_size():
    fit = {"state": "ready", "unpriced_sectors": {"Energy"}, "unpriced": {"AAA": "Energy"}}
    assert _apply(fit=fit)["offer_size"] is True


def test_beta_unknown_withholds_with_the_watchlists_why():
    # Book beta unread and the ticker's beta already past its line: the unread leg
    # could have blocked the entry.
    out = _apply(pb=None, tb=TICKER_BETA_CRITICAL + _EPS)
    h = out["hold"]
    assert out["offer_size"] is False and h["check"] == "fit_beta_unknown"
    assert h["reason"] == ("the portfolio-beta check couldn't run: "
                           + wa.beta_unknown_why(None, TICKER_BETA_CRITICAL + _EPS).rstrip("."))
    assert h["clears_when"] == "at the next 🏠 Home build that can read it"


def test_beta_unknown_both_unread_says_it_once():
    # Neither beta read: the shared clause already says the check couldn't run;
    # the reason must not say it twice.
    out = _apply(pb=None, tb=None)
    h = out["hold"]
    assert out["offer_size"] is False and h["check"] == "fit_beta_unknown"
    assert h["reason"].count("portfolio-beta check couldn't run") == 1
    assert h["reason"] == wa.beta_unknown_why(None, None).rstrip(".")


def test_beta_unread_but_cannot_bind_keeps_the_size():
    # Ticker beta at its line: the book beta can't tip the gate whatever it is.
    assert _apply(pb=None, tb=TICKER_BETA_CRITICAL)["offer_size"] is True


def test_empty_book_is_sized_and_has_no_fit_unknown():
    out = _apply(fit=FLAT, holdings_state="flat", weight=0.0, pb=None, tb=1.0)
    assert out["offer_size"] is True


# ═════════════════ 2. soft concerns change nothing ═══════════════════════════
def test_soft_only_keeps_the_size():
    out = _apply(weight=SECTOR_ELEVATED, pb=PORTFOLIO_BETA_CEILING, tb=TICKER_BETA_CRITICAL)
    assert out["offer_size"] is True and out["hold"] is None
    # the control: the Watchlist's own gate reads these as no hard gate (A6 C9a-1 deleted the soft
    # half-size / conservative-sizing lines that used to ride here, so it returns no gate at all)
    gate = wa._portfolio_risk_gate(
        TICKER_BETA_CRITICAL, afh.portfolio_ctx(_sctx(SECTOR_ELEVATED), _bf(PORTFOLIO_BETA_CEILING)))
    assert gate is None


# ═════════════════ 3. boundaries (every value from constants.py) ═════════════
def test_sector_boundary():
    assert _apply(weight=SECTOR_CEILING - _EPS)["offer_size"] is True
    assert _apply(weight=SECTOR_CEILING)["offer_size"] is False


@pytest.mark.parametrize("pb, tb, withheld", [
    (PORTFOLIO_BETA_CEILING, TICKER_BETA_CRITICAL + 0.7, False),   # book exactly at the line
    (PORTFOLIO_BETA_CEILING + _EPS, TICKER_BETA_CRITICAL + _EPS, True),
    (PORTFOLIO_BETA_CEILING + _EPS, TICKER_BETA_CRITICAL, False),  # ticker exactly at the line
    (PORTFOLIO_BETA_CEILING + _EPS, TICKER_BETA_HIGH, False),
])
def test_beta_boundaries(pb, tb, withheld):
    assert (_apply(pb=pb, tb=tb)["offer_size"] is False) is withheld


# ═════════════════ 4. a decision that is already held ════════════════════════
def test_held_decision_gets_the_fit_hold_in_holds_binding_unchanged():
    base = _held_by()
    out = _apply(base, weight=SECTOR_CEILING)
    assert out["offer_size"] is False
    assert out["hold"] is base["hold"]                      # binding unchanged
    assert [h["check"] for h in out["holds"]] == ["news", "fit_sector"]
    # The banner lists the fit hold under "Also:".
    banner = ee.analysis_hold_banner(out)
    assert "held: its news is negative" in banner["title"]
    assert "Also: " in banner["body"] and "sector cap" in banner["body"]


def test_held_decision_without_a_fit_hold_is_equal():
    base = _held_by()
    out = _apply(base)
    assert out == base and out is not base


def test_banner_for_a_fit_hold_reads_plainly():
    banner = ee.analysis_hold_banner(_apply(weight=SECTOR_CEILING))
    assert banner["title"].startswith("Not an entry today — held: Technology is already")
    assert "📋 Watchlist applies the same check." in banner["body"]
    assert "Clears when: Technology is back under" in banner["body"]
    assert "Clears when: when" not in banner["body"]
    assert ee.analysis_shares_label(_apply(weight=SECTOR_CEILING)) == "— (on hold: portfolio fit)"


# ═════════════════ 5. what apply leaves alone ═════════════════════════════════
def test_held_name_add_is_untouched():
    add = ee.analysis_entry_hold(basis="equity", label="Buy", held=True)
    assert add["offer_size"] is True and add["entry_checked"] is False
    out = _apply(add, weight=SECTOR_CEILING)
    assert out == add


def test_non_buy_untouched():
    sell = ee.analysis_entry_hold(basis="equity", label="Sell", held=False)
    assert _apply(sell, weight=SECTOR_CEILING) == sell


@pytest.mark.parametrize("state", ["unknown", None, "", "bogus"])
def test_holdings_unknown_untouched(state):
    out = _apply(weight=SECTOR_CEILING, holdings_state=state)
    assert out["offer_size"] is True and out["hold"] is None


def test_inputs_not_mutated():
    d = _sized()
    snap = {k: (list(v) if isinstance(v, list) else v) for k, v in d.items()}
    out = _apply(d, weight=SECTOR_CEILING)
    assert d == snap and out is not d


def test_non_dict_decision_comes_back_as_given():
    assert afh.apply(None, ticker="X", bundle={}, sctx={}, beta_fit={},
                     holdings_state="ready") is None


# ═════════════════ 6. fails closed ═══════════════════════════════════════════
def test_exception_withholds(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(wa, "portfolio_fit_hold", boom)
    out = _apply()
    assert out["offer_size"] is False
    assert out["hold"] == {"check": "fit_check_failed",
                           "reason": "the portfolio-fit check couldn't run",
                           "clears_when": "the page reloads", "gate_value": None}
    assert out["reason_if_no_size"] == "the portfolio-fit check couldn't run"


def test_exception_on_a_held_decision_joins_holds(monkeypatch):
    monkeypatch.setattr(wa, "portfolio_fit_hold",
                        lambda *a, **k: (_ for _ in ()).throw(ValueError("x")))
    base = _held_by()
    out = _apply(base)
    assert out["hold"] is base["hold"]
    assert [h["check"] for h in out["holds"]] == ["news", "fit_check_failed"]


def test_garbage_inputs_never_raise_and_never_size():
    out = afh.apply(_sized(), ticker=None, bundle="x", sctx=7, beta_fit=[1],
                    holdings_state="ready")
    assert out["offer_size"] is False


def test_hold_with_a_soft_or_empty_gate_is_none():
    assert afh.hold(None, sector="S", portfolio_beta=1, ticker_beta=1, unpriced={}) is None
    assert afh.hold({"severity": "soft", "kind": "sector"}, sector="S", portfolio_beta=1,
                    ticker_beta=1, unpriced={}) is None


def test_unknown_hard_kind_still_holds():
    h = afh.hold({"severity": "hard", "kind": "novel", "reason": "a new gate fired."},
                 sector="S", portfolio_beta=1, ticker_beta=1, unpriced={})
    assert h["check"] == "fit_novel" and h["reason"] == "a new gate fired"


# ═════════════════ 7. plain text everywhere ══════════════════════════════════
def test_no_bold_or_dollar_in_any_text():
    cases = [
        _apply(weight=SECTOR_CEILING),
        _apply(classified=False),
        _apply(pb=PORTFOLIO_BETA_CEILING + _EPS, tb=TICKER_BETA_CRITICAL + _EPS),
        _apply(fit=UNKNOWN),
        _apply(fit={"state": "ready", "unpriced_sectors": {"Technology"},
                    "unpriced": {"AAA": "Technology"}}),
        _apply(fit={"state": "ready", "unpriced_sectors": {UNPRICED_ALL},
                    "unpriced": {"ZZZ": UNPRICED_ALL}}),
        _apply(pb=None, tb=TICKER_BETA_CRITICAL + _EPS),
        _apply(pb=None, tb=None),
    ]
    for out in cases:
        assert out["offer_size"] is False
        for key in ("reason", "clears_when"):
            _no_markup(out["hold"][key])
        _no_markup(out["reason_if_no_size"])
        b = ee.analysis_hold_banner(out)
        _no_markup(b["title"])
        _no_markup(b["body"])


# ═════════════════ 8. parity with the Watchlist's own gate ═══════════════════
_PARITY = [
    dict(weight=SECTOR_CEILING),
    dict(weight=SECTOR_CEILING - _EPS),
    dict(weight=SECTOR_ELEVATED),
    dict(classified=False),
    dict(pb=PORTFOLIO_BETA_CEILING + _EPS, tb=TICKER_BETA_CRITICAL + _EPS),
    dict(pb=PORTFOLIO_BETA_CEILING + _EPS, tb=TICKER_BETA_CRITICAL),
    dict(pb=None, tb=TICKER_BETA_CRITICAL + _EPS),
    dict(pb=PORTFOLIO_BETA_CEILING + _EPS, tb=None),
    dict(pb=None, tb=None),
    dict(pb=None, tb=1.0),
    dict(fit=UNKNOWN),
    dict(fit={"state": "ready", "unpriced_sectors": {"Technology"},
              "unpriced": {"AAA": "Technology"}}),
    dict(fit={"state": "ready", "unpriced_sectors": {"Energy"}, "unpriced": {"AAA": "Energy"}}),
    dict(fit=FLAT, pb=None),
]


@pytest.mark.parametrize("kw", _PARITY)
def test_parity_with_the_watchlist_gate(kw):
    ctx = afh.portfolio_ctx(
        _sctx(kw.get("weight", 0.0), classified=kw.get("classified", True)),
        _bf(kw.get("pb", 1.0), kw.get("fit", READY)))
    tb = kw.get("tb", 1.0)
    watchlist_holds = (wa._portfolio_risk_gate(tb, ctx, "NEWT") or {}).get("severity") == "hard"
    analysis_withholds = _apply(**kw)["offer_size"] is False
    assert analysis_withholds is watchlist_holds


@pytest.mark.parametrize("kw", _PARITY)
def test_portfolio_fit_hold_is_the_hard_gate_or_none(kw):
    ctx = afh.portfolio_ctx(
        _sctx(kw.get("weight", 0.0), classified=kw.get("classified", True)),
        _bf(kw.get("pb", 1.0), kw.get("fit", READY)))
    tb = kw.get("tb", 1.0)
    gate = wa._portfolio_risk_gate(tb, ctx, "NEWT")
    got = wa.portfolio_fit_hold(tb, ctx, "NEWT")
    if isinstance(gate, dict) and gate.get("severity") == "hard":
        assert got is gate or got == gate
    else:
        assert got is None


def test_portfolio_ctx_shape():
    ctx = afh.portfolio_ctx(_sctx(12.5), _bf(1.1))
    assert ctx["sector_of_ticker"] == "Technology"
    assert ctx["sector_weight_pct"] == 12.5 and ctx["sector_classified"] is True
    assert ctx["portfolio_beta"] == 1.1 and ctx["fit_state"] == READY
    assert "active_high_risk_alerts" not in ctx and "grow_today_sectors" not in ctx
    unclassified = afh.portfolio_ctx(_sctx(0.0, sector="Other", classified=False), _bf())
    assert unclassified["sector_of_ticker"] == "" and unclassified["sector_classified"] is False


# ═════════════════ 9. wiring pins (app.py is never imported by a test) ═══════
def _analysis_block():
    start = APP.index('elif page == "📈 Analysis":')
    m = re.search(r'\nelif page == "', APP[start + 10:])
    return APP[start: start + 10 + m.start()] if m else APP[start:]


BD = (_ROOT / "stock_analyzer" / "buy_decision.py").read_text(encoding="utf-8")


def _app_fn_src(name):
    """The source of one module-level function in app.py (Option B C1a moved the book
    reads out of the Analysis page into `_buy_book_inputs` / `_buy_check_run_ctx`)."""
    from tests._ast_cache import shared_tree, source_segment
    tree = shared_tree(_ROOT / "app.py")
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return source_segment(APP, fn)


def test_analysis_calls_apply_for_not_held_names_only():
    # Option B C1a: the call moved into `buy_decision.decide`; app.py calls only that.
    block = _analysis_block()
    assert "analysis_fit_hold.apply(" not in block
    assert "buy_decision.decide(" in block
    assert "analysis_fit_hold.apply(" in BD
    i = BD.index("analysis_fit_hold.apply(")
    window = BD[max(0, i - 400): i + 300]
    # not-held, not-unpriced; the unknown-book branch is the sibling `if`, not this call
    assert "if not held and not unpriced:" in window
    assert "holdings_state=holdings_state" in window
    assert "sctx=sctx" in window
    # it runs after the sold-today pass
    assert BD.index("journal_read.analysis_sold_today(") < i
    # the unknown-book branch (`analysis_holdings_unknown`) is the earlier sibling of the
    # `else` that holds this call
    assert BD.index('if holdings_state == "unknown":') < BD.index("else:", BD.index(
        'if holdings_state == "unknown":')) < i
    # decide runs before the budget asks read offer_size
    assert block.index("buy_decision.decide(") < block.index("_an_asks = []")
    # a single call site: every downstream reader keys on offer_size
    assert BD.count("analysis_fit_hold.apply(") == 1
    assert APP.count("analysis_fit_hold.apply(") == 0


def test_analysis_builds_beta_fit_from_a_fresh_port_risk_cache_via_get_or_offline():
    block = _app_fn_src("_buy_book_inputs")
    m = re.search(r"_an_beta_fit\s*=\s*redeploy_buy_check\.beta_fit_inputs\((.*?)\)\n",
                  block, re.S)
    assert m, "the Analysis page must build _an_beta_fit with beta_fit_inputs"
    args = m.group(1)
    assert "_an_risk_cache" in args and "_an_last_held" in args and "_an_pdf" in args
    # R7 C3: the held rows here are bare ticker strings with no cost, so the journal's rows
    # supply the shares and cost the unpriced-share estimate needs (else every high-beta Buy
    # would be held on Analysis while Home passes)
    assert 'cost_rows=st.session_state.get("holdings_df")' in args
    # the cache is passed only when stamped at the CURRENT epoch (one freshness per
    # number); read through get_or_offline, never the sentinel-collapsing form
    j = block.index("_an_risk_cache = (")
    assign = block[j: block.index("_an_beta_fit = ", j)]
    assert '_get_or_offline(st.session_state, "_port_risk_cache")' in assign
    assert "coord_freshness.classify(" in assign and "_coord_epoch()" in assign
    assert '"_coord_stamps"' in assign and "== coord_freshness.FRESH" in assign
    assert "else None" in assign
    assert '_port_risk_cache") or' not in assign + args
    # the page reads the book through the helper, and the helper's beta_fit reaches decide
    assert "_buy_book_inputs()" in _analysis_block()
    assert '"beta_fit": _an_beta_fit' in block
    assert 'beta_fit=book["beta_fit"]' in BD


def test_analysis_keeps_the_sector_context_per_ticker():
    block = _analysis_block()
    assert "buy_decision.ticker_inputs(_t, _r, _an_pdf)" in block
    assert 'sctx=_an_in["sctx"]' in block
    assert "sctx=sctx" in BD


def test_no_comparison_against_a_constant_added_to_the_wiring():
    block = _analysis_block()
    i = block.index("buy_decision.decide(")
    wiring = block[i - 900: i + 400]
    assert "SECTOR_CEILING" not in wiring and "BETA_CEILING" not in wiring
    j = BD.index("analysis_fit_hold.apply(")
    assert "SECTOR_CEILING" not in BD[j - 900: j + 400] and "BETA_CEILING" not in BD


def test_caption_wording_says_a_buy_check():
    assert "while a buy check" in APP
    assert "while the entry check" not in APP


def test_portfolio_fit_hold_is_the_only_route_to_the_private_gate():
    """An AST Call walk (a docstring / comment mention is never a call): no module but
    watchlist_advisor.py calls `_portfolio_risk_gate`, bare or as an attribute."""
    from tests._ast_cache import parse_file_cached
    paths = (list((_ROOT / "stock_analyzer").glob("*.py"))
             + [_ROOT / "app.py", _ROOT / "cron_runner.py"])
    assert any(p.name == "watchlist_advisor.py" for p in paths)
    callers = set()
    for path in paths:
        for node in ast.walk(parse_file_cached(path)):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            name = f.id if isinstance(f, ast.Name) else (
                f.attr if isinstance(f, ast.Attribute) else None)
            if name == "_portfolio_risk_gate":
                callers.add(path.name)
    assert callers == {"watchlist_advisor.py"}, callers


def test_module_is_a_tracked_gate_file():
    from importlib import util
    hook_path = _ROOT / ".claude" / "hooks" / "pre_tool_checks.py"
    spec = util.spec_from_file_location("_ptc_afh", hook_path)
    mod = util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert "stock_analyzer/analysis_fit_hold.py" in mod._GATE_FILES
    tracked = subprocess.run(["git", "ls-files", "stock_analyzer/analysis_fit_hold.py"],
                             cwd=_ROOT, capture_output=True, text=True, encoding="utf-8",
                             check=True).stdout.split()
    assert tracked == ["stock_analyzer/analysis_fit_hold.py"]


# ═════════════════ 10. funds: the beta leg only (what Grow Today's ETF lane applies) ═
_SAME_ETF = "🏠 Grow Today applies the same check to fund picks."


def _etf_apply(*, pb=1.0, tb=1.0, fit=READY, holdings_state="ready", classified=False):
    # A fund has no provider sector: the sector context reads unclassified, as in app.py.
    return afh.apply(_sized(), ticker="VOOX", bundle=_etf_bundle(tb),
                     sctx=_sctx(0.0, sector="", classified=classified),
                     beta_fit=_bf(pb, fit), holdings_state=holdings_state)


def test_etf_with_no_provider_sector_keeps_its_size():
    out = _etf_apply()
    assert out["offer_size"] is True and out["hold"] is None
    # the control: the SAME context for a stock holds on the sector leg
    stock = _apply(classified=False)
    assert stock["offer_size"] is False and stock["hold"]["check"] == "fit_sector_unknown"


def test_etf_in_a_full_sector_is_not_held_on_a_sector_leg():
    out = afh.apply(_sized(), ticker="VOOX", bundle=_etf_bundle(1.0),
                    sctx=_sctx(SECTOR_CEILING), beta_fit=_bf(1.0), holdings_state="ready")
    assert out["offer_size"] is True


def test_etf_on_a_g06_breach_is_withheld_and_banner_names_grow_today():
    out = _etf_apply(pb=PORTFOLIO_BETA_CEILING + _EPS, tb=TICKER_BETA_CRITICAL + _EPS)
    h = out["hold"]
    assert out["offer_size"] is False and h["check"] == "fit_beta"
    assert h["reason"] == (
        f"your book's beta is {PORTFOLIO_BETA_CEILING + _EPS:.2f} "
        f"(over {PORTFOLIO_BETA_CEILING:.1f}) and this name's beta is "
        f"{TICKER_BETA_CRITICAL + _EPS:.2f} (over {TICKER_BETA_CRITICAL:.1f})")
    assert h["same_check"] == _SAME_ETF
    banner = ee.analysis_hold_banner(out)
    assert _SAME_ETF in banner["body"]
    assert "📋 Watchlist applies the same check." not in banner["body"]


def test_etf_with_book_beta_unread_and_ticker_over_critical_is_withheld():
    out = _etf_apply(pb=None, tb=TICKER_BETA_CRITICAL + _EPS)
    h = out["hold"]
    assert out["offer_size"] is False and h["check"] == "fit_beta_unknown"
    assert h["reason"] == ("the portfolio-beta check couldn't run: "
                           + wa.beta_unknown_why(None, TICKER_BETA_CRITICAL + _EPS).rstrip("."))
    assert h["same_check"] == _SAME_ETF
    # the control: the unread book beta can't tip a ticker at its line
    assert _etf_apply(pb=None, tb=TICKER_BETA_CRITICAL)["offer_size"] is True


def test_etf_with_an_unreadable_fit_is_withheld_as_fit_unknown():
    out = _etf_apply(fit=UNKNOWN)
    assert out["offer_size"] is False and out["hold"]["check"] == "fit_unknown"
    assert out["hold"]["same_check"] == _SAME_ETF


def test_etf_on_a_flat_book_is_sized():
    assert _etf_apply(fit=FLAT, holdings_state="flat", pb=None)["offer_size"] is True


def test_etf_failure_withholds_and_still_names_grow_today(monkeypatch):
    monkeypatch.setattr(bfg, "decide", lambda **k: (_ for _ in ()).throw(RuntimeError("x")))
    out = _etf_apply()
    assert out["offer_size"] is False and out["hold"]["check"] == "fit_check_failed"
    assert out["hold"]["same_check"] == _SAME_ETF


def test_a_stock_hold_has_no_same_check_override():
    out = _apply(weight=SECTOR_CEILING)
    assert "same_check" not in out["hold"]


_ETF_PARITY = [
    (1.0, 1.0, READY), (PORTFOLIO_BETA_CEILING, TICKER_BETA_CRITICAL + 0.7, READY),
    (PORTFOLIO_BETA_CEILING + _EPS, TICKER_BETA_CRITICAL + _EPS, READY),
    (PORTFOLIO_BETA_CEILING + _EPS, TICKER_BETA_CRITICAL, READY),
    (PORTFOLIO_BETA_CEILING + _EPS, None, READY),
    (None, TICKER_BETA_CRITICAL + _EPS, READY), (None, TICKER_BETA_CRITICAL, READY),
    (None, None, READY), (None, 1.0, READY),
    (1.0, 1.0, UNKNOWN), (PORTFOLIO_BETA_CEILING + _EPS, TICKER_BETA_CRITICAL + _EPS, UNKNOWN),
    (None, None, FLAT), (1.0, 1.0, None),
]


@pytest.mark.parametrize("pb, tb, fit", _ETF_PARITY)
def test_etf_parity_with_grow_todays_beta_decision(pb, tb, fit):
    want = bfg.decide(port_beta=pb, ticker_beta=tb, fit_state=fit)["state"] != bfg.STATE_PASS
    state = "flat" if fit == FLAT else "ready"
    out = afh.apply(_sized(), ticker="VOOX", bundle=_etf_bundle(tb), sctx=_sctx(0.0, sector=""),
                    beta_fit={"portfolio_beta": pb, "fit_state": fit}, holdings_state=state)
    assert (out["offer_size"] is False) is want


# ═════════════════ 11. the banner's "Clears when" never doubles the word ══════
def _every_hold_kind():
    return {
        "fit_sector": _apply(weight=SECTOR_CEILING),
        "fit_sector_unknown": _apply(classified=False),
        "fit_beta": _apply(pb=PORTFOLIO_BETA_CEILING + _EPS, tb=TICKER_BETA_CRITICAL + _EPS),
        "fit_unknown": _apply(fit=UNKNOWN),
        "fit_unpriced": _apply(fit={"state": "ready", "unpriced_sectors": {"Technology"},
                                    "unpriced": {"AAA": "Technology"}}),
        "fit_beta_unknown": _apply(pb=None, tb=TICKER_BETA_CRITICAL + _EPS),
        "etf_fit_beta": _etf_apply(pb=PORTFOLIO_BETA_CEILING + _EPS,
                                   tb=TICKER_BETA_CRITICAL + _EPS),
        "etf_fit_beta_unknown": _etf_apply(pb=None, tb=TICKER_BETA_CRITICAL + _EPS),
        "etf_fit_unknown": _etf_apply(fit=UNKNOWN),
    }


def test_clears_when_never_doubles_the_word_for_every_hold_kind(monkeypatch):
    cases = _every_hold_kind()
    assert {c["hold"]["check"] for c in cases.values()} >= {
        "fit_sector", "fit_sector_unknown", "fit_beta", "fit_unknown", "fit_unpriced",
        "fit_beta_unknown"}
    # a failed check (stock and fund) is the last kind
    monkeypatch.setattr(wa, "portfolio_fit_hold",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    cases["fit_check_failed"] = _apply()
    monkeypatch.setattr(bfg, "decide", lambda **k: (_ for _ in ()).throw(RuntimeError("x")))
    cases["etf_fit_check_failed"] = _etf_apply()
    assert cases["fit_check_failed"]["hold"]["check"] == "fit_check_failed"
    assert cases["etf_fit_check_failed"]["hold"]["check"] == "fit_check_failed"
    assert not afh._FIT_FAILED["clears_when"].startswith("when ")
    for name, out in cases.items():
        assert out["offer_size"] is False, name
        body = ee.analysis_hold_banner(out)["body"]
        assert "Clears when: when" not in body, (name, body)
        assert "Clears when: " in body, (name, body)
        _no_markup(body)


# ═════════════════ 12. the fit context equals the Watchlist's gate input ═════════
def test_portfolio_ctx_keys_equal_the_watchlists_gate_context_minus_soft_keys():
    # C4c-0: the page's `_wl_pctx` literal is gone; the one portfolio context every Watchlist card
    # (page, Home's lane, the cron) is judged on is `watchlist_card.build_card`'s `pctx`
    from tests._ast_cache import shared_tree
    tree = shared_tree(_ROOT / "stock_analyzer" / "watchlist_card.py")
    found = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict)
                and any(isinstance(t, ast.Name) and t.id == "pctx" for t in node.targets)):
            found.append({k.value for k in node.value.keys
                          if isinstance(k, ast.Constant) and isinstance(k.value, str)})
    assert len(found) == 1, "expected exactly one `pctx = {...}` literal in watchlist_card.py"
    # the soft keys the builder neutralises (the cron's values: an empty list and an empty set)
    soft_only = {"active_high_risk_alerts", "grow_today_sectors"}
    assert soft_only <= found[0]
    ours = set(afh.portfolio_ctx(_sctx(1.0), _bf(1.0)))
    assert ours == found[0] - soft_only

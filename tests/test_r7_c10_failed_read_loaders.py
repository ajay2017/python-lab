"""R7 C10 (failed-read loaders). app.py is never imported (no test does), so the
wiring is pinned by AST; the pure pieces are tested directly.

  * ScannerHydrateFailSilent: the hydrate / rehydrate set and clear
    `_scanner_cache_read_failed`, and every `scan_freshness.decide(...)` call in
    app.py passes `read_failed=`.
  * RecsNone: the five claiming / hiding sites read `load_recommendations_or_none`.
  * ExitSignalsCachedFail: both `_exit_signals_cache` sites go through
    `day_cached_or_none` with the strict loader.
  * The VIX / price cross-check / factor-ETF readers are `_ok` raisers (no handler
    that returns) with a 300 s None wrapper; no `close.iloc[:, 0]` fallback remains
    in the sector-returns or factor-ETF fetch.
  * SectorRetsPartial: the missing-funds sector names and the caption.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from stock_analyzer.sector_fund_coverage import (
    attribution_partial_note, missing_fund_sectors,
)
from tests._ast_cache import shared_tree

_APP = Path(__file__).parent.parent / "app.py"
_TREE = shared_tree(_APP)
_SRC = _APP.read_text(encoding="utf-8")


def _fn(name):
    for n in ast.walk(_TREE):
        if isinstance(n, ast.FunctionDef) and n.name == name:
            return n
    raise AssertionError(f"{name} not in app.py")


def _ttl(fn):
    for d in fn.decorator_list:
        if isinstance(d, ast.Call) and getattr(d.func, "attr", None) == "cache_data":
            for kw in d.keywords:
                if kw.arg == "ttl" and isinstance(kw.value, ast.Constant):
                    return kw.value.value
    return None


def _calls(tree, attr):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and getattr(n.func, "attr", getattr(n.func, "id", None)) == attr]


# -- pure: missing funds -> sectors, caption --------------------------------------

_MAP = {"Technology": "XLK", "AI & Data": "XLK", "Energy": "XLE", "Financials": "XLF"}


def test_missing_fund_sectors_names_every_alias_of_a_missing_fund():
    assert missing_fund_sectors(["XLK"], _MAP) == ["Technology", "AI & Data"]


def test_missing_fund_sectors_keeps_map_order_and_skips_covered():
    assert missing_fund_sectors(["xlf", "XLE"], _MAP) == ["Energy", "Financials"]


@pytest.mark.parametrize("missing", [None, [], ["XLU"]])
def test_missing_fund_sectors_empty_cases(missing):
    assert missing_fund_sectors(missing, _MAP) == []
    assert missing_fund_sectors(["XLK"], None) == []


def test_partial_note_none_when_nothing_missing():
    assert attribution_partial_note([]) is None
    assert attribution_partial_note(None) is None


def test_partial_note_names_sectors_and_has_no_dollar_sign():
    t = attribution_partial_note(["Energy", "Financials"])
    assert t.startswith("Sector fund prices for Energy, Financials couldn't be read")
    assert "Alpha vs Sector is blank" in t
    assert "one that would be is shown as Sector Not Compared this time" in t
    assert "$" not in t


# -- ScannerHydrateFailSilent ----------------------------------------------------

def test_every_scan_freshness_decide_call_passes_read_failed():
    calls = [c for c in _calls(_TREE, "decide")
             if getattr(getattr(c.func, "value", None), "id", None) == "scan_freshness"]
    assert len(calls) == 4
    for c in calls:
        assert any(k.arg == "read_failed" for k in c.keywords), ast.unparse(c)[:90]
        assert "_scanner_cache_read_failed" in ast.unparse(c)


def test_hydrate_and_rehydrate_set_the_flag_from_the_result_status():
    assert _SRC.count('st.session_state["_scanner_cache_read_failed"] = (') == 2
    assert 'db.load_scanner_cache_result()' in _SRC
    assert "db.load_scanner_cache()" not in _SRC
    # the cached rehydrate returns the (status, payload) pair
    assert "load_scanner_cache_result" in ast.unparse(_fn("_load_scan_cache_rehydrate"))


# -- RecsNone ---------------------------------------------------------------------

@pytest.mark.parametrize("var", ["_etr_recs_df", "_oc_recs_df", "_etb_recs_df", "_rh_recs_df"])
def test_claiming_sites_read_the_strict_loader(var):
    assigns = [n for n in ast.walk(_TREE) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == var for t in n.targets)
               and isinstance(n.value, ast.Call)
               and getattr(n.value.func, "attr", "").startswith("load_recommendations")]
    assert assigns and all(
        getattr(a.value.func, "attr", None) == "load_recommendations_or_none" for a in assigns)


def test_ask_tab_reads_strict_and_caches_through_the_helper():
    assert "_qa_all_recs_cache_" not in _SRC.replace('"_qa_all_recs_cache"', "")
    seg = _SRC[_SRC.index("_qa_recs_unread = False"):_SRC.index("if _qa_recs_unread:")]
    lenient = [c for c in _calls(_TREE, "load_recommendations")
               if "start_date=_qa_rec_date" in ast.unparse(c) or "start_date=None" in ast.unparse(c)
               and "_qa_" in ast.unparse(c)]
    assert not [c for c in lenient if "_qa_rec_date" in ast.unparse(c)]
    assert "_day_cached_or_none(" in seg and "load_recommendations_or_none" in seg


def _strings():
    return {n.value for n in ast.walk(_TREE) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def test_unread_caption_text():
    assert ("Recommendation history couldn't be read, so this section is empty for now; "
            "that doesn't mean there were none.") in _strings()


# -- ExitSignalsCachedFail --------------------------------------------------------

def test_both_exit_signal_caches_use_the_day_helper_and_strict_loader():
    assert 'if "_exit_signals_cache" not in st.session_state' not in _SRC
    hits = [c for c in _calls(_TREE, "_day_cached_or_none")
            if "_exit_signals_cache" in ast.unparse(c)]
    # 2 (R7 C10) + Home's risk-off pace read (RiskOffCompoundsAcrossSessions C2, 2026-12-22)
    assert len(hits) == 3
    for c in hits:
        assert "db.load_exit_signals_or_none" in ast.unparse(c)
        assert "_today_et()" in ast.unparse(c)


def test_exit_signal_unread_caption_text():
    assert ("Exit-signal history couldn't be read, so this can't say whether a signal "
            "was active.") in _strings()


# -- the _ok raisers + None wrappers ---------------------------------------------

def _raises_and_never_returns_from_a_handler(fn):
    assert not any(isinstance(n, ast.Try) and n.handlers
                   and any(isinstance(s, ast.Return) for h in n.handlers for s in ast.walk(h))
                   for n in ast.walk(fn)), f"{fn.name}: a handler that returns would cache a failure"


def _first_column_fallback(fn):
    return [n for n in ast.walk(fn) if isinstance(n, ast.Subscript)
            and getattr(n.value, "attr", None) == "iloc" and isinstance(n.slice, ast.Tuple)]


def test_vix_reader_pair():
    ok = _fn("_cached_vix_read_ok")
    assert _ttl(ok) == 1800
    assert any(isinstance(n, ast.Raise) for n in ast.walk(ok))
    _raises_and_never_returns_from_a_handler(ok)
    w = _fn("_cached_vix_read")
    assert _ttl(w) == 300
    assert "_cached_vix_read_ok" in ast.unparse(w) and "None, None" in ast.unparse(w)


def test_price_xcheck_pair_returns_none_not_empty_set_on_failure():
    # XcheckGrowTodaySize C3b: the held batch is read STAMPED (rows + measured_at); the pair is the
    # stamped read, and `_cached_price_xcheck` is an uncached derivation of its rows.
    ok = _fn("_cached_price_xcheck_stamped_ok")
    assert _ttl(ok) == 300
    _raises_and_never_returns_from_a_handler(ok)
    w = _fn("_cached_price_xcheck_stamped")
    # XcheckRateLimitCachedClean (2026-12-30): the wrapper is no longer cached (a failure is
    # re-measured on the next rerun, bounded by the provider cooldown), and its one non-None
    # handler return is the rate-limited read carried by `xcheck_read.UncachedRead` (used for
    # this render, never cached). Every other handler still returns None, never {}.
    handlers = [h for t in ast.walk(w) if isinstance(t, ast.Try) for h in t.handlers]
    carrier = [h for h in handlers if "UncachedRead" in ast.unparse(h.type)]
    assert len(carrier) == 1
    assert [ast.unparse(r.value) for r in ast.walk(carrier[0]) if isinstance(r, ast.Return)] == [
        f"{carrier[0].name}.result"]
    other_returns = [r.value for h in handlers if h is not carrier[0]
                     for r in ast.walk(h) if isinstance(r, ast.Return)]
    assert other_returns and all(
        isinstance(v, ast.Constant) and v.value is None for v in other_returns)
    assert not w.decorator_list, "the wrapper is uncached: a None is never pinned for 5 minutes"
    d = _fn("_cached_price_xcheck")
    assert not d.decorator_list, "the derivation is not cached itself: rows and stamp stay one measurement"
    assert "_cached_price_xcheck_stamped" in ast.unparse(d) and "None" in ast.unparse(d)


def test_factor_etf_pair_and_no_iloc_fallback():
    ok = _fn("_fetch_factor_etf_returns_ok")
    assert _ttl(ok) == 3600
    assert any(isinstance(n, ast.Raise) for n in ast.walk(ok))
    _raises_and_never_returns_from_a_handler(ok)
    assert not _first_column_fallback(ok)
    w = _fn("_fetch_factor_etf_returns")
    assert _ttl(w) == 300
    assert "_fetch_factor_etf_returns_ok" in ast.unparse(w)


def test_factor_cache_is_stored_only_on_a_read():
    seg = _SRC[_SRC.index("_pi_factor_returns = _fetch_factor_etf_returns()"):]
    seg = seg[:seg.index("if _pi_factor_cache is None:")]
    assert "if _pi_factor_returns is None:" in seg
    assert seg.index("if _pi_factor_returns is None:") < seg.index('["_pi_factor_tilt_cache"] =')


def test_sector_returns_has_no_first_column_fallback():
    assert not _first_column_fallback(_fn("_sector_returns_ok"))
    assert "sector_fund_coverage(" in ast.unparse(_fn("_sector_returns_ok"))


def test_trade_review_price_fetch_drops_non_positive_prices():
    ok = _fn("_tr_fetch_prices_ok")
    src = ast.unparse(ok)
    assert "isfinite" in src and "> 0" in src
    _raises_and_never_returns_from_a_handler(ok)
    w = _fn("_tr_fetch_prices")
    assert any(isinstance(r.value, ast.Constant) and r.value.value is None
               for r in ast.walk(w) if isinstance(r, ast.Return))

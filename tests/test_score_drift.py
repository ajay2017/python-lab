"""LLM-1 Part B item 3: the read-only score drift readout.

Pure logic (`stock_analyzer/score_drift.py`) plus AST pins on BOTH ends of the app wiring
(producer: `db.load_sentiment_cache_sample`; consumer: the cached `_score_drift_readout`
and the System Trust section of app.py). Real VADER (pinned version) is used through
`llm_role_eval.vader_headlines`; expected VADER scores are computed here, never hardcoded.
The AST trees come from `tests._ast_cache.shared_tree` inside the test functions only.
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from stock_analyzer import constants as C
from stock_analyzer import llm_role_eval, score_drift, sentiment_cache
from tests._ast_cache import shared_tree

pytestmark = [pytest.mark.fast, pytest.mark.xdist_group(name="score_drift")]

_ROOT = pathlib.Path(__file__).resolve().parent.parent

POS = "Company posts record profit and strong growth, beats every forecast"
NEG = "Company faces lawsuit, heavy losses and a feared bankruptcy"
NEU = "Company holds its annual shareholder meeting on Tuesday"


def _vader(texts):
    items = llm_role_eval.vader_headlines([{"headline": t} for t in texts])
    return {i["headline"]: (i["score"], i["label"]) for i in items}


def _stored(pairs):
    """[(text, llm_score)] -> stored headline dicts (label by the same +/-0.05 rule)."""
    out = []
    for t, s in pairs:
        lab = "Positive" if s >= 0.05 else "Negative" if s <= -0.05 else "Neutral"
        out.append({"headline": t, "score": s, "label": lab, "url": ""})
    return out


def _row(headlines, *, ticker="AAA", date="2026-12-10", model="m-a", effort="low"):
    return {"ticker": ticker, "score_date": date, "headlines": headlines,
            "avg_sent": 0.0, "model": model, "effort": effort}


def _p(llm, vader, llm_label="Positive", vader_label="Positive"):
    return {"llm": llm, "vader": vader, "llm_label": llm_label, "vader_label": vader_label}


@pytest.fixture
def injected(monkeypatch):
    """summarize() with exact pairs: a row carries its pairs under "_pairs"."""
    monkeypatch.setattr(score_drift, "pairs_for_row", lambda r: list(r.get("_pairs") or []))


def _prow(pairs, **kw):
    r = _row([], **kw)
    r["_pairs"] = pairs
    return r


# ── pairs_for_row ────────────────────────────────────────────────────────────

def test_pairs_by_text_when_stored_order_differs_from_vader_order():
    v = _vader([POS, NEG, NEU])
    # stored in a different order than any positional pairing would assume
    rows = _row(_stored([(NEU, 0.0), (POS, 0.4), (NEG, -0.4)]))
    pairs = score_drift.pairs_for_row(rows)
    assert [(p["llm"], p["vader"]) for p in pairs] == [
        (0.0, v[NEU][0]), (0.4, v[POS][0]), (-0.4, v[NEG][0])]
    assert pairs[1]["vader_label"] == v[POS][1] and pairs[1]["llm_label"] == "Positive"


def test_stored_headline_without_a_vader_twin_is_dropped():
    # an 11th stored headline is beyond VADER's 10-item cap, so it has no twin
    texts = [f"Distinct headline number {i} about growth" for i in range(11)]
    pairs = score_drift.pairs_for_row(_row(_stored([(t, 0.1) for t in texts])))
    assert len(pairs) == 10


def test_bad_scores_are_dropped():
    hs = _stored([(POS, 0.3), (NEG, -0.3), (NEU, 0.0)])
    hs[0]["score"] = float("nan")
    hs[1]["score"] = True
    hs.append({"headline": "Another headline with no score at all"})
    hs.append({"headline": "Yet another headline with inf score", "score": float("inf")})
    pairs = score_drift.pairs_for_row(_row(hs))
    assert [p["llm"] for p in pairs] == [0.0]


def test_duplicate_text_pairs_with_the_first_vader_twin():
    v = _vader([POS])
    pairs = score_drift.pairs_for_row(_row(_stored([(POS, 0.4), (POS, 0.2)])))
    assert [(p["llm"], p["vader"]) for p in pairs] == [(0.4, v[POS][0]), (0.2, v[POS][0])]


@pytest.mark.parametrize("bad", [None, "x", 5, {}, {"a": 1}])
def test_non_list_headlines_give_no_pairs(bad):
    assert score_drift.pairs_for_row(_row(bad)) == []


@pytest.mark.parametrize("bad", [None, "row", 3, []])
def test_bad_row_gives_no_pairs(bad):
    assert score_drift.pairs_for_row(bad) == []


def test_non_mapping_and_textless_items_are_skipped():
    hs = ["junk", None, {"headline": ""}, {"headline": 5, "score": 0.1},
          {"headline": POS, "score": 0.3, "label": "Positive"}]
    assert len(score_drift.pairs_for_row(_row(hs))) == 1


def test_missing_llm_label_is_none():
    hs = [{"headline": POS, "score": 0.3}]
    assert score_drift.pairs_for_row(_row(hs))[0]["llm_label"] is None


# ── summarize ────────────────────────────────────────────────────────────────

def test_summarize_none_and_empty():
    assert score_drift.summarize(None) is None
    assert score_drift.summarize([]) == []


def test_grouping_by_date_model_effort(injected):
    rows = [
        _prow([_p(0.2, 0.1)], date="2026-12-10", model="m-a", effort="low"),
        _prow([_p(0.2, 0.1)], date="2026-12-10", model="m-a", effort="low", ticker="BBB"),
        _prow([_p(0.2, 0.1)], date="2026-12-10", model="m-a", effort="high"),
        _prow([_p(0.2, 0.1)], date="2026-12-10", model="m-b", effort="low"),
        _prow([_p(0.2, 0.1)], date="2026-12-09", model="m-a", effort="low"),
        _prow([_p(0.2, 0.1)], date="2026-12-09", model="m-a", effort=None),
    ]
    out = score_drift.summarize(rows)
    keys = [(g["score_date"], g["model"], g["effort"]) for g in out]
    assert keys == [
        ("2026-12-10", "m-a", "high"), ("2026-12-10", "m-a", "low"),
        ("2026-12-10", "m-b", "low"),
        ("2026-12-09", "m-a", None), ("2026-12-09", "m-a", "low")]
    both = next(g for g in out if (g["score_date"], g["model"], g["effort"])
                == ("2026-12-10", "m-a", "low"))
    assert both["tickers"] == 2 and both["headlines"] == 2


def test_null_model_reads_as_the_legacy_model(injected):
    rows = [_prow([_p(0.2, 0.1)], model=None, effort=None),
            _prow([_p(0.2, 0.1)], model="", effort=None, ticker="BBB")]
    out = score_drift.summarize(rows)
    assert len(out) == 1
    assert out[0]["model"] == f"{sentiment_cache.LEGACY_CACHE_MODEL} (legacy row)"
    assert out[0]["effort"] is None and out[0]["tickers"] == 2


def test_capped_detection_after_three_dp_rounding(injected):
    v = 0.1
    pairs = [_p(round(v + C.SENTIMENT_LLM_MAX_SWING, 3), v),     # exactly at the cap
             _p(round(v - C.SENTIMENT_LLM_MAX_SWING, 3), v),     # at the cap, below
             _p(round(v + 0.498, 3), v),                          # just short of it
             _p(v, v)]
    g = score_drift.summarize([_prow(pairs)])[0]
    assert g["capped_pct"] == pytest.approx(50.0)
    assert g["unchanged_pct"] == pytest.approx(25.0)


def test_cap_tolerance_is_the_three_dp_rounding_only(injected):
    # A capped score is round(vader +/- swing, 3) with a 4-dp VADER, so |d| >= swing - 0.0005;
    # an uncapped move of 0.499 must not count as capped.
    sw = C.SENTIMENT_LLM_MAX_SWING
    g = score_drift.summarize([_prow([_p(0.1 + sw - 0.0005, 0.1)])])[0]
    assert g["capped_pct"] == 100.0
    g = score_drift.summarize([_prow([_p(0.1 + sw - 0.001, 0.1)])])[0]
    assert g["capped_pct"] == 0.0
    # float noise: VADER -0.2175 capped up to 0.282 computes |d| = 0.49949999999999994
    g = score_drift.summarize([_prow([_p(0.282, -0.2175)])])[0]
    assert g["capped_pct"] == 100.0


def test_explainer_names_the_unchanged_and_fund_caveats():
    e = score_drift.EXPLAINER
    assert "'Unchanged' = left at VADER's score (including headlines the model returned no" in e
    assert "funds have no sentiment pillar" in e
    assert "refusal fallback model" in e


def test_capped_uses_the_passed_swing(injected):
    g = score_drift.summarize([_prow([_p(0.3, 0.1)])], max_swing=0.2)[0]
    assert g["capped_pct"] == 100.0
    g = score_drift.summarize([_prow([_p(0.3, 0.1)])], max_swing=0.5)[0]
    assert g["capped_pct"] == 0.0


def test_unchanged_when_the_scores_match(injected):
    g = score_drift.summarize([_prow([_p(0.123, 0.123), _p(0.1231, 0.123), _p(0.2, 0.123)])])[0]
    assert g["unchanged_pct"] == pytest.approx(200.0 / 3)


def test_label_agreement(injected):
    pairs = [_p(0.3, 0.3), _p(-0.3, 0.3, "Negative", "Positive"),
             _p(0.0, 0.0, "Neutral", "Neutral"), _p(0.0, 0.2, "Neutral", "Positive")]
    g = score_drift.summarize([_prow(pairs)])[0]
    assert g["label_agree_pct"] == pytest.approx(50.0)


def test_means_and_diff(injected):
    g = score_drift.summarize([_prow([_p(0.4, 0.1), _p(0.0, 0.2)])])[0]
    assert g["mean_vader"] == pytest.approx(0.15) and g["mean_llm"] == pytest.approx(0.2)
    assert g["mean_diff"] == pytest.approx(0.05)


def test_composite_effect_matches_delta_composite_and_sign(injected):
    r1 = _prow([_p(0.5, 0.1), _p(0.3, 0.1)], ticker="AAA")
    r2 = _prow([_p(-0.1, 0.1)], ticker="BBB")
    g = score_drift.summarize([r1, r2])[0]
    e1 = llm_role_eval.delta_composite(0.4, 0.1)
    e2 = llm_role_eval.delta_composite(-0.1, 0.1)
    assert e1 > 0 > e2                                   # LLM above VADER -> positive
    assert g["mean_composite_pts"] == pytest.approx((e1 + e2) / 2)
    assert g["tickers"] == 2 and g["headlines"] == 3


def test_rows_without_pairs_are_counted_not_averaged(injected):
    rows = [_prow([_p(0.2, 0.1)]), _prow([], ticker="BBB"), _prow([], ticker="CCC")]
    g = score_drift.summarize(rows)[0]
    assert g["tickers"] == 1 and g["rows_without_pairs"] == 2 and g["headlines"] == 1


def test_a_group_with_no_pairs_at_all_is_dropped(injected):
    assert score_drift.summarize([_prow([])]) == []


def test_non_mapping_rows_are_skipped(injected):
    assert score_drift.summarize(["x", None, _prow([_p(0.2, 0.1)])])[0]["tickers"] == 1


def test_sort_order_is_date_descending_then_model_then_effort(injected):
    rows = [_prow([_p(0.2, 0.1)], date=d, model=m)
            for d, m in [("2026-12-01", "b"), ("2026-12-03", "b"),
                         ("2026-12-03", "a"), ("2026-12-02", "a")]]
    assert [(g["score_date"], g["model"]) for g in score_drift.summarize(rows)] == [
        ("2026-12-03", "a"), ("2026-12-03", "b"), ("2026-12-02", "a"), ("2026-12-01", "b")]


def test_end_to_end_with_real_vader():
    v = _vader([POS, NEG])
    llm_pos = round(v[POS][0] + 0.1, 3)
    llm_neg = round(v[NEG][0] - C.SENTIMENT_LLM_MAX_SWING, 3)   # at the cap
    g = score_drift.summarize([_row(_stored([(NEG, llm_neg), (POS, llm_pos)]))])[0]
    assert g["headlines"] == 2 and g["tickers"] == 1
    assert g["mean_vader"] == pytest.approx((v[POS][0] + v[NEG][0]) / 2)
    assert g["mean_llm"] == pytest.approx((llm_pos + llm_neg) / 2)
    assert g["capped_pct"] == pytest.approx(50.0)
    assert g["mean_composite_pts"] == pytest.approx(llm_role_eval.delta_composite(
        (llm_pos + llm_neg) / 2, (v[POS][0] + v[NEG][0]) / 2))


# ── overall ──────────────────────────────────────────────────────────────────

def test_overall_none(injected):
    assert score_drift.overall(None) is None
    assert score_drift.overall([]) == []


def test_overall_is_headline_weighted_with_days_and_dates(injected):
    rows = [
        _prow([_p(0.4, 0.2)], date="2026-12-01"),                       # 1 headline, diff +0.2
        _prow([_p(0.0, 0.2), _p(0.0, 0.2), _p(0.0, 0.2)], date="2026-12-05"),  # 3, diff -0.2
        _prow([_p(0.4, 0.2)], date="2026-12-05", model="m-b"),
    ]
    out = score_drift.overall(score_drift.summarize(rows))
    a = next(g for g in out if g["model"] == "m-a")
    assert a["days"] == 2
    assert (a["first_score_date"], a["last_score_date"]) == ("2026-12-01", "2026-12-05")
    assert a["headlines"] == 4 and a["tickers"] == 2
    assert a["mean_diff"] == pytest.approx((0.2 * 1 + -0.2 * 3) / 4)      # not (0.2 - 0.2) / 2
    assert a["mean_llm"] == pytest.approx((0.4 + 0.0 * 3) / 4)
    assert len(out) == 2


def test_overall_composite_is_weighted_by_tickers(injected):
    # day 1: 2 tickers, +effect; day 2: 1 ticker, 0 effect. Headline counts differ.
    rows = [_prow([_p(0.5, 0.1)] * 3, date="2026-12-01", ticker="A"),
            _prow([_p(0.5, 0.1)] * 3, date="2026-12-01", ticker="B"),
            _prow([_p(0.1, 0.1)] * 9, date="2026-12-02", ticker="C")]
    e = llm_role_eval.delta_composite(0.5, 0.1)
    out = score_drift.overall(score_drift.summarize(rows))[0]
    assert out["mean_composite_pts"] == pytest.approx(e * 2 / 3)


def test_overall_splits_by_effort_and_sorts_newest_first(injected):
    rows = [_prow([_p(0.2, 0.1)], date="2026-12-01", effort="low"),
            _prow([_p(0.2, 0.1)], date="2026-12-08", effort="high")]
    out = score_drift.overall(score_drift.summarize(rows))
    assert [(g["model"], g["effort"]) for g in out] == [("m-a", "high"), ("m-a", "low")]


# ── window, status, rows, wording ────────────────────────────────────────────

def test_window_bounds_across_a_month_boundary():
    assert score_drift.window_bounds("2026-12-19") == ("2026-11-20", "2026-12-19")
    assert score_drift.window_bounds("2027-01-10") == ("2026-12-12", "2027-01-10")
    assert score_drift.window_bounds("2026-12-19", 1) == ("2026-12-19", "2026-12-19")
    # inclusive: exactly the configured number of dates
    f, l = score_drift.window_bounds("2026-03-01")
    from datetime import date
    assert (date.fromisoformat(l) - date.fromisoformat(f)).days + 1 == C.LLM_SCORE_DRIFT_WINDOW_DAYS


def test_heading_uses_the_window():
    assert score_drift.heading() == (
        f"Score drift vs VADER, last {C.LLM_SCORE_DRIFT_WINDOW_DAYS} UTC score dates")
    assert score_drift.heading(7) == "Score drift vs VADER, last 7 UTC score dates"


def test_status_line_branches(injected):
    lvl, txt = score_drift.status_line(None)
    assert lvl == "unknown" and "Couldn't read sentiment_llm_cache" in txt
    lvl, txt = score_drift.status_line([])
    assert lvl == "info" and f"last {C.LLM_SCORE_DRIFT_WINDOW_DAYS} UTC score dates" in txt
    assert "last 7 UTC score dates (no rows, or none whose headlines pair with VADER)." in (
        score_drift.status_line([], 7)[1])
    rows = [_prow([_p(0.2, 0.1)] * 2, date="2026-12-01"),
            _prow([_p(0.2, 0.1)] * 3, date="2026-12-01", ticker="B"),
            _prow([_p(0.2, 0.1)], date="2026-12-02")]
    lvl, txt = score_drift.status_line(score_drift.summarize(rows))
    assert (lvl, txt) == ("ok", "3 ticker-days, 6 headlines over 2 score dates (UTC).")


def test_table_and_overall_row_shapes_and_formats(injected):
    rows = [_prow([_p(0.4, 0.1), _p(-0.4, -0.1, "Negative", "Negative")],
                  date="2026-12-01", effort=None)]
    s = score_drift.summarize(rows)
    t = score_drift.table_rows(s)[0]
    assert list(t) == ["Score date (UTC)", "Model", "Effort", "Tickers", "Headlines",
                       "Mean VADER", "Mean LLM", "LLM − VADER", "Label agrees",
                       "At the cap", "Unchanged", "Composite effect (pts)"]
    assert t["Effort"] == "—" and t["Score date (UTC)"] == "2026-12-01"
    assert t["Mean VADER"] == "+0.000" and t["Mean LLM"] == "+0.000"
    assert t["Label agrees"] == "100.0%" and t["At the cap"] == "0.0%"
    assert t["Unchanged"] == "0.0%"
    assert t["Composite effect (pts)"] == "+0.00"
    o = score_drift.overall_rows(score_drift.overall(s))[0]
    assert list(o) == ["Model", "Effort", "Days", "Ticker-days", "Headlines", "Mean VADER",
                       "Mean LLM", "LLM − VADER", "Label agrees", "At the cap",
                       "Unchanged", "Composite effect (pts)"]
    assert o["Days"] == 1
    assert score_drift.table_rows(None) == [] and score_drift.overall_rows(None) == []


def test_signed_formats(injected):
    g = score_drift.summarize([_prow([_p(0.35, -0.12)], effort="low")])[0]
    t = score_drift.table_rows([g])[0]
    assert t["Mean VADER"] == "-0.120" and t["Mean LLM"] == "+0.350"
    assert t["LLM − VADER"] == "+0.470" and t["Effort"] == "low"
    assert t["Composite effect (pts)"].startswith("+")


def test_explainer_carries_the_swing_from_the_constant():
    assert f"±{C.SENTIMENT_LLM_MAX_SWING:g}" in score_drift.EXPLAINER
    assert "{" not in score_drift.EXPLAINER
    assert "$" not in score_drift.EXPLAINER


# ── app wiring: both ends pinned ─────────────────────────────────────────────

def _calls_named(node, name):
    out = []
    for c in ast.walk(node):
        if isinstance(c, ast.Call):
            f = c.func
            fn = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else None)
            if fn == name:
                out.append(c)
    return out


def _readout_fn(tree):
    return next(n for n in tree.body
                if isinstance(n, ast.FunctionDef) and n.name == "_score_drift_readout")


def test_readout_is_cached_and_fed_by_the_loader():
    tree = shared_tree(_ROOT / "app.py")
    fn = _readout_fn(tree)
    # cached (st.cache_data(...))
    assert any(isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
               and d.func.attr == "cache_data" for d in fn.decorator_list)
    # consumer end: summarize is called on _score_drift with the loader's result as its input
    sums = [c for c in _calls_named(fn, "summarize")
            if isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name)
            and c.func.value.id == "_score_drift"]
    assert sums
    assert any(isinstance(a, ast.Call) and _calls_named(a, "load_sentiment_cache_sample")
               for c in sums for a in c.args)
    assert _calls_named(fn, "overall")


def test_loader_end_is_the_read_only_db_reader():
    tree = shared_tree(_ROOT / "stock_analyzer" / "db.py")
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "load_sentiment_cache_sample")
    attrs = {c.func.attr for c in ast.walk(fn)
             if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)}
    assert not attrs & {"insert", "upsert", "update", "delete"}
    assert "select" in attrs


def test_the_section_calls_the_cached_readout_on_a_button():
    tree = shared_tree(_ROOT / "app.py")
    assert _calls_named(tree, "_score_drift_readout")
    for name in ("heading", "window_bounds", "status_line", "overall_rows", "table_rows"):
        assert any(isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name)
                   and c.func.value.id == "_score_drift"
                   for c in _calls_named(tree, name)), name
    keys = [kw.value.value for c in _calls_named(tree, "button") for kw in c.keywords
            if kw.arg == "key" and isinstance(kw.value, ast.Constant)]
    assert "_score_drift_load" in keys


def test_user_guide_numbers_match_the_constant():
    # The User Guide line is a plain literal: pin its window to the constant.
    n = C.LLM_SCORE_DRIFT_WINDOW_DAYS
    app_src = (_ROOT / "app.py").read_text(encoding="utf-8")
    assert f"over the last {n} score dates (a change on the same model is the signal" in app_src


def test_app_py_has_no_constants_alias_for_the_drift_window():
    app_src = (_ROOT / "app.py").read_text(encoding="utf-8")
    assert "LLM_SCORE_DRIFT_WINDOW_DAYS" not in app_src

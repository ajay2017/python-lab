"""Score drift readout: how far the LLM's headline scores sit from plain VADER (LLM-1 item 3).

Pure: no Streamlit, no DB import. ``db.load_sentiment_cache_sample`` reads the stored
``sentiment_llm_cache`` rows (the headline scores AFTER the LLM rescore; VADER was
overwritten). VADER is pinned, so ``llm_role_eval.vader_headlines`` rebuilds the exact
VADER items from the stored headline texts and each stored headline is paired with its
VADER twin BY TEXT. ``summarize`` groups the pairs by (score date, model, effort);
``overall`` rolls the window up per (model, effort). Display only (owner Q11 2026-12-19):
there is no threshold and no marker. Plan: docs/plans/llm-model-routing.md §18.2 item 3.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import date, timedelta

from stock_analyzer import constants as C
from stock_analyzer import llm_role_eval, sentiment_cache

# Internal plumbing (not a decision value): VADER's compound is 4 dp and a capped LLM
# score is round(vader +/- swing, 3), so a headline "at the cap" sits at |d| >= swing
# - 0.0005; "unchanged" means a score that matches VADER to within the 3-dp rounding.
_CAP_ROUNDING_SLACK = 0.0005
_UNCHANGED_EPS = 0.0005
# Float noise on the cap test: 0.282 - (-0.2175) computes to 0.49949999999999994.
_FLOAT_EPS = 1e-9

_LEGACY_SUFFIX = " (legacy row)"
_DASH = "—"

_PCT_FIELDS = ("label_agree_pct", "capped_pct", "unchanged_pct")
_MEAN_FIELDS = ("mean_vader", "mean_llm", "mean_diff") + _PCT_FIELDS

EXPLAINER = (
    "How far the LLM's headline scores sit from plain VADER on the same headlines, per "
    "score date and model. Agreement with VADER is not a quality score: the LLM is there "
    "to correct headlines VADER misreads. The signal is a change over time on the same "
    "model and effort (a jump with no model change points to a model or prompt change "
    "upstream, or a refusal fallback model serving the replies, which this readout "
    "can't see). 'At the cap' = moved the full ±{swing:g} a headline is allowed to move; "
    "'Unchanged' = left at VADER's score (including headlines the model returned no "
    "score for); 'Composite effect' = stock-composite points the LLM moved a name's "
    "score vs VADER, averaged per ticker-day (funds have no sentiment pillar, so for "
    "them it overstates what the decision used)."
).format(swing=C.SENTIMENT_LLM_MAX_SWING)


def _finite(v) -> bool:
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(float(v)))


def heading(window_days=C.LLM_SCORE_DRIFT_WINDOW_DAYS) -> str:
    """The System Trust heading for the readout."""
    return f"Score drift vs VADER, last {window_days} UTC score dates"


def window_bounds(today_utc: str, window_days=C.LLM_SCORE_DRIFT_WINDOW_DAYS) -> tuple[str, str]:
    """(first, last) UTC score dates of the window ending ``today_utc`` (inclusive), ISO."""
    last = date.fromisoformat(today_utc)
    return ((last - timedelta(days=window_days - 1)).isoformat(), last.isoformat())


def pairs_for_row(row) -> list[dict]:
    """One {llm, vader, llm_label, vader_label} per stored headline that has a VADER twin.

    Paired BY TEXT (the first VADER item with that text wins), never by position: the
    VADER rebuild drops headlines with no text and caps at 10, so the two lists can
    differ in order and length. A stored headline with no text, no twin or a score that
    isn't a finite number is dropped. Never raises; a bad row gives []."""
    try:
        if not isinstance(row, Mapping):
            return []
        stored = row.get("headlines")
        if not isinstance(stored, list):
            return []
        usable = [h for h in stored
                  if isinstance(h, Mapping) and isinstance(h.get("headline"), str)]
        twin: dict = {}
        for v in llm_role_eval.vader_headlines(usable):
            text = v.get("headline")
            if text and text not in twin and _finite(v.get("score")):
                twin[text] = (float(v["score"]), str(v.get("label")))
        out = []
        for h in usable:
            text = h["headline"]
            if not text or text not in twin or not _finite(h.get("score")):
                continue
            label = h.get("label")
            out.append({"llm": float(h["score"]), "vader": twin[text][0],
                        "llm_label": label if isinstance(label, str) else None,
                        "vader_label": twin[text][1]})
        return out
    except Exception:  # noqa: BLE001 - a bad row must never break the readout
        return []


def _mean(xs) -> float:
    return sum(xs) / len(xs)


def _model_label(row) -> str:
    model = row.get("model")
    if isinstance(model, str) and model.strip():
        return model
    return f"{sentiment_cache.LEGACY_CACHE_MODEL}{_LEGACY_SUFFIX}"


def summarize(rows, *, max_swing=C.SENTIMENT_LLM_MAX_SWING):
    """Group stored rows by (score_date, model, effort). ``rows=None`` (unreadable) -> None.

    Rows with no usable headline pair are skipped and counted in the group's
    ``rows_without_pairs`` (a group with no pairs at all is dropped). A NULL / empty model
    reads as the legacy cache model, labelled as a legacy row. Sorted by score date
    descending, then model, effort."""
    if rows is None:
        return None
    try:
        groups: dict = {}
        for r in rows:
            if not isinstance(r, Mapping):
                continue
            key = (str(r.get("score_date"))[:10], _model_label(r), r.get("effort") or None)
            g = groups.setdefault(key, {"pairs": [], "composites": [], "without": 0})
            pairs = pairs_for_row(r)
            if not pairs:
                g["without"] += 1
                continue
            g["pairs"].extend(pairs)
            g["composites"].append(llm_role_eval.delta_composite(
                _mean([p["llm"] for p in pairs]), _mean([p["vader"] for p in pairs])))
        out = []
        for (score_date, model, effort), g in groups.items():
            pairs = g["pairs"]
            if not pairs:
                continue
            diffs = [p["llm"] - p["vader"] for p in pairs]
            n = len(pairs)
            out.append({
                "score_date": score_date, "model": model, "effort": effort,
                "tickers": len(g["composites"]), "headlines": n,
                "rows_without_pairs": g["without"],
                "mean_vader": _mean([p["vader"] for p in pairs]),
                "mean_llm": _mean([p["llm"] for p in pairs]),
                "mean_diff": _mean(diffs),
                "label_agree_pct": 100.0 * sum(
                    1 for p in pairs if p["llm_label"] == p["vader_label"]) / n,
                "capped_pct": 100.0 * sum(
                    1 for d in diffs
                    if abs(d) >= max_swing - _CAP_ROUNDING_SLACK - _FLOAT_EPS) / n,
                "unchanged_pct": 100.0 * sum(
                    1 for d in diffs if abs(d) < _UNCHANGED_EPS) / n,
                "mean_composite_pts": _mean(g["composites"]),
            })
        out.sort(key=lambda g: (g["model"], g["effort"] or ""))
        out.sort(key=lambda g: g["score_date"], reverse=True)
        return out
    except Exception:  # noqa: BLE001
        return None


def overall(summary):
    """Per (model, effort) across the window: headline-weighted means of the same fields
    (the composite effect weighted by tickers), the distinct score dates (``days``) and
    the first / last of them. ``summary=None`` -> None. Newest last date first."""
    if summary is None:
        return None
    try:
        by_key: dict = {}
        for g in summary:
            by_key.setdefault((g["model"], g["effort"]), []).append(g)
        out = []
        for (model, effort), gs in by_key.items():
            heads = sum(g["headlines"] for g in gs)
            tickers = sum(g["tickers"] for g in gs)
            dates = sorted({g["score_date"] for g in gs})
            row = {"model": model, "effort": effort, "days": len(dates),
                   "first_score_date": dates[0], "last_score_date": dates[-1],
                   "tickers": tickers, "headlines": heads,
                   "rows_without_pairs": sum(g["rows_without_pairs"] for g in gs)}
            for f in _MEAN_FIELDS:
                row[f] = sum(g[f] * g["headlines"] for g in gs) / heads
            row["mean_composite_pts"] = sum(
                g["mean_composite_pts"] * g["tickers"] for g in gs) / tickers
            out.append(row)
        out.sort(key=lambda g: (g["model"], g["effort"] or ""))
        out.sort(key=lambda g: g["last_score_date"], reverse=True)
        return out
    except Exception:  # noqa: BLE001
        return None


def status_line(summary, window_days=C.LLM_SCORE_DRIFT_WINDOW_DAYS) -> tuple[str, str]:
    """(level, text): unknown / info / ok. All wording lives here."""
    if summary is None:
        return ("unknown", "Couldn't read sentiment_llm_cache, so the score drift readout "
                           "is unavailable.")
    if not summary:
        return ("info", f"No LLM-scored headlines to compare in the last {window_days} UTC "
                        "score dates (no rows, or none whose headlines pair with VADER).")
    n_rows = sum(g["tickers"] for g in summary)
    n_heads = sum(g["headlines"] for g in summary)
    n_days = len({g["score_date"] for g in summary})
    return ("ok", f"{n_rows} ticker-days, {n_heads} headlines over {n_days} score dates (UTC).")


def _common_cells(g, count_label="Tickers") -> dict:
    return {
        count_label: g["tickers"],
        "Headlines": g["headlines"],
        "Mean VADER": f"{g['mean_vader']:+.3f}",
        "Mean LLM": f"{g['mean_llm']:+.3f}",
        "LLM − VADER": f"{g['mean_diff']:+.3f}",
        "Label agrees": f"{g['label_agree_pct']:.1f}%",
        "At the cap": f"{g['capped_pct']:.1f}%",
        "Unchanged": f"{g['unchanged_pct']:.1f}%",
        "Composite effect (pts)": f"{g['mean_composite_pts']:+.2f}",
    }


def table_rows(summary) -> list[dict]:
    """Daily display dicts for ``st.dataframe``."""
    return [{"Score date (UTC)": g["score_date"], "Model": g["model"],
             "Effort": g["effort"] or _DASH, **_common_cells(g)} for g in summary or []]


def overall_rows(overall_summary) -> list[dict]:
    """Whole-window display dicts for ``st.dataframe``, one per (model, effort)."""
    return [{"Model": g["model"], "Effort": g["effort"] or _DASH, "Days": g["days"],
             **_common_cells(g, "Ticker-days")} for g in overall_summary or []]

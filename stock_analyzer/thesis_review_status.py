"""Latest thesis-review status per ticker, three-state.

``None`` = the reviews couldn't be loaded (DB down / no DB); an empty result
= checked and there are no rows. Callers pass ``db.load_thesis_reviews_or_none``
output so a failed read is never mistaken for "no reviews".
"""
from __future__ import annotations

from datetime import date, datetime

import pandas as pd

from stock_analyzer.report_labels import generated_et_date

UNCHECKED_ACT_NOTE = (
    "🩺 Thesis reviews couldn't be loaded this run, so a 🔴 Thesis broken link "
    "can't show on today's Brief cards. Check 🧠 AI Insights."
)
UNCHECKED_SUMMARY_NOTE = (
    "Thesis reviews couldn't be loaded. Reload the page, or open 🧠 AI Insights."
)


def latest_per_ticker(df: pd.DataFrame) -> pd.DataFrame:
    """Most-recent review per ticker (ticker compared upper-cased)."""
    out = df.sort_values("reviewed_at", ascending=False, kind="stable").copy()
    out["ticker"] = out["ticker"].astype(str).str.upper()
    return out.drop_duplicates(subset="ticker")


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def review_day_label(reviewed_at) -> str | None:
    """The ET day a review was saved, as "Nov 22" (no zero padding); None when
    the timestamp can't be read. A naive value is UTC, as the DB stores it, so
    a late-evening review reads as its ET day, not the next UTC day."""
    return _label_from_iso(generated_et_date(reviewed_at))


def _label_from_iso(iso: str) -> str | None:
    """"2026-11-22" -> "Nov 22"; None for anything that isn't an ISO date."""
    try:
        return f"{_MONTHS[int(iso[5:7]) - 1]} {int(iso[8:10])}"
    except (ValueError, IndexError):
        return None


def _literal_review_date(v) -> date | None:
    """A review's `trade_date` (the BUY lot it reviewed) as a plain calendar date,
    read LITERALLY: a date as is, a datetime / Timestamp by its own date with no
    timezone conversion, a string by its first ten characters; None when unreadable.
    Never routed through `trade_time.et_trade_date` / `generated_et_date`: those
    read "2026-12-03" as UTC midnight (= 12-02 ET), one day early."""
    try:
        if v is None or (not isinstance(v, str) and pd.isna(v)):
            return None
    except (TypeError, ValueError):
        return None
    try:
        if isinstance(v, datetime):      # includes pd.Timestamp
            return v.date()
        if isinstance(v, date):
            return v
        if isinstance(v, str):
            return date.fromisoformat(v.strip()[:10])
    except ValueError:
        return None
    return None


def _review_date(row_trade_date, row_reviewed_at) -> date | None:
    """The date a review is placed by: its `trade_date` read literally, else the ET
    day it was saved; None when neither reads."""
    d = _literal_review_date(row_trade_date)
    if d is not None:
        return d
    iso = generated_et_date(row_reviewed_at)
    try:
        return date.fromisoformat(iso) if iso else None
    except ValueError:
        return None


def scope_to_holding(df: pd.DataFrame | None, scope: dict | None) -> pd.DataFrame | None:
    """Drop saved reviews written for an EARLIER position of a held name (N1 C2b,
    rule C), so an old position's BROKEN verdict never shows as the current one.

    `scope` = `thesis_episode.review_scope`'s result. Per held ticker, with X = the
    ET date of the last full exit before the current episode and S = the episode
    start:
      * X None (no earlier full exit) -> keep every row;
      * X set and the current episode has no thesis (has_thesis False) -> drop every
        row of that ticker;
      * else keep rows dated after X (same-day exit and re-buy, X == S: dated on or
        after S). A review's date = its `trade_date` read literally (the lot it
        reviewed), else the ET day it was saved; both unreadable -> KEEP.
    has_thesis None (status unknown) applies the date rule; start None, a ticker
    not in the scope, or scope None leave the rows alone. None in -> None out; the
    same object when nothing is dropped; order and columns preserved.
    """
    if df is None:
        return None
    if scope is None or df.empty or "ticker" not in df.columns:
        return df
    try:
        tick = df["ticker"].astype(str).str.upper().str.strip()
        td = df["trade_date"] if "trade_date" in df.columns else None
        ra = df["reviewed_at"] if "reviewed_at" in df.columns else None
        n = len(df)
        tds = list(td) if td is not None else [None] * n
        ras = list(ra) if ra is not None else [None] * n
        keep = [_keep_review(scope.get(t), d, r)
                for t, d, r in zip(tick, tds, ras)]
        if all(keep):
            return df
        return df[keep]
    except Exception:  # noqa: BLE001 - a scoping fault must never hide a review
        return df


def _keep_review(sc: dict | None, trade_date, reviewed_at) -> bool:
    if not sc:
        return True
    start, x = sc.get("start"), sc.get("last_exit")
    if start is None or x is None:
        return True
    if sc.get("has_thesis") is False:
        return False
    d = _review_date(trade_date, reviewed_at)
    if d is None:
        return True
    return d >= start if x == start else d > x


def broken_tickers(df: pd.DataFrame | None) -> set[str] | None:
    """Tickers whose latest review is BROKEN; None when reviews unavailable."""
    if df is None:
        return None
    if df.empty:
        return set()
    latest = latest_per_ticker(df)
    return set(latest.loc[latest["status"] == "BROKEN", "ticker"])


def broken_review_days(df: pd.DataFrame | None) -> dict | None:
    """{ticker: review_day_label} for tickers whose latest review is BROKEN.
    Three-state like ``broken_tickers``: None = reviews unavailable, {} = none
    broken. A label is None when that review's timestamp can't be read."""
    if df is None:
        return None
    if df.empty:
        return {}
    latest = latest_per_ticker(df)
    latest = latest[latest["status"] == "BROKEN"]
    return {t: review_day_label(r)
            for t, r in zip(latest["ticker"], latest["reviewed_at"])}


def debrief_broken(df: pd.DataFrame | None, held_tickers) -> list[str] | None:
    """Sorted tickers for the Weekly Debrief's "BROKEN thesis" line.

    Three-state: None when reviews are unavailable, [] when there are none (or
    none qualify). Uses each ticker's LATEST review only (a thesis that went
    BROKEN then back to INTACT is not broken), and, when ``held_tickers`` is
    not None, only names currently held. ``held_tickers=None`` = no holdings
    filter (holdings couldn't be read).
    """
    if df is None:
        return None
    if df.empty:
        return []
    if not {"status", "ticker", "reviewed_at"} <= set(df.columns):
        return None  # unreadable shape = couldn't check, never "none broken"
    latest = latest_per_ticker(df)
    latest = latest[latest["status"] == "BROKEN"]
    if held_tickers is not None:
        held = {str(t).upper() for t in held_tickers}
        latest = latest[latest["ticker"].isin(held)]
    return sorted(latest["ticker"].tolist())


def held_summary(df: pd.DataFrame | None, held_tickers,
                 raw_df: pd.DataFrame | None = None) -> dict | None:
    """Counts + worst-first names for held tickers; None when unavailable.

    `no_review_this_holding` (N1 C2b): sorted held tickers that have a saved review
    in `raw_df` (the frame BEFORE `scope_to_holding`) but none left in `df`, i.e.
    every saved review was for an earlier position. [] when `raw_df` is None."""
    if df is None:
        return None
    earlier_only = _only_earlier(df, raw_df, held_tickers)
    if df.empty:
        return {"n_reviewed": 0, "n_weakening": 0, "n_broken": 0, "bad_names": [],
                "bad_labels": [], "oldest_reviewed": None,
                "no_review_this_holding": earlier_only}
    held = {str(t).upper() for t in held_tickers}
    latest = latest_per_ticker(df)
    latest = latest[latest["ticker"].isin(held)]
    bad = latest[latest["status"].isin(["BROKEN", "WEAKENING"])]
    # "BROKEN" sorts before "WEAKENING"; stable keeps most-recent-first within.
    bad = bad.sort_values("status", kind="stable")
    # The weekly lane can drop part of a week's reviews on an LLM failure and stay
    # green, so a name's verdict may be an older review: carry each review's day.
    bad_labels = []
    for t, r in zip(bad["ticker"], bad["reviewed_at"]):
        day = review_day_label(r)
        bad_labels.append(f"{t} (reviewed {day})" if day else str(t))
    # Oldest by ET calendar day (ISO strings sort by date); an unreadable stamp
    # is skipped rather than guessed.
    days = [d for d in (generated_et_date(r) for r in latest["reviewed_at"]) if d]
    oldest = _label_from_iso(min(days)) if days else None
    return {
        "n_reviewed": len(latest),
        "n_weakening": int((latest["status"] == "WEAKENING").sum()),
        "n_broken": int((latest["status"] == "BROKEN").sum()),
        "bad_names": bad["ticker"].tolist(),
        "bad_labels": bad_labels,
        "oldest_reviewed": oldest,
        "no_review_this_holding": earlier_only,
    }


def _only_earlier(df, raw_df, held_tickers) -> list[str]:
    """Held tickers present in `raw_df` and absent from `df` (see held_summary)."""
    if raw_df is None:
        return []
    try:
        if raw_df.empty or "ticker" not in raw_df.columns:
            return []
        held = {str(t).strip().upper() for t in held_tickers}
        raw_t = set(raw_df["ticker"].astype(str).str.upper().str.strip())
        kept_t = (set() if df.empty or "ticker" not in df.columns
                  else set(df["ticker"].astype(str).str.upper().str.strip()))
        return sorted((raw_t & held) - kept_t)
    except Exception:  # noqa: BLE001 - a caption helper never raises
        return []


def act_today_note(broken: set | None, n_act_cards: int) -> str | None:
    """Caption under the Act Today cards when the broken-thesis set is offline."""
    if broken is None and n_act_cards > 0:
        return UNCHECKED_ACT_NOTE
    return None


def awareness_note(broken: set | None, n_act_cards: int, n_aware_cards: int) -> str | None:
    """Same note under Awareness, only when Act Today showed no cards (so it
    appears exactly once on the page)."""
    if broken is None and n_act_cards == 0 and n_aware_cards > 0:
        return UNCHECKED_ACT_NOTE
    return None


_NO_REASON = "dropped (no reason recorded)"


def _norm_tickers(values) -> set[str]:
    try:
        return {str(t).strip().upper() for t in values if str(t).strip()}
    except Exception:  # noqa: BLE001 - never raises
        return set()


def lane_coverage(held, reviewable, thesis_tickers, ctx_errors) -> dict:
    """Which held names the weekly thesis lane could not review, and why.

    ``held`` = every held ticker; ``reviewable`` = those whose price bundle
    loaded; ``thesis_tickers`` = tickers with a BUY that carries a thesis;
    ``ctx_errors`` = the context build's error strings. Inputs are upper-cased
    and stripped. Returns:

    * ``no_thesis``      sorted held tickers with no thesis on any BUY;
    * ``bundle_failed``  sorted ``(ticker, reason)`` for held names WITH a thesis
      whose bundle did not load (reason = the matching ``"{t}: bundle load
      failed (...)"`` entry, else "dropped (no reason recorded)");
    * ``other_errors``   every context error not shown under ``bundle_failed``.

    Never raises: None / garbage input reads as an empty result.
    """
    empty = {"no_thesis": [], "bundle_failed": [], "other_errors": []}
    try:
        held_s = _norm_tickers(held or [])
        rev_s = _norm_tickers(reviewable or [])
        thesis_s = _norm_tickers(thesis_tickers or [])
        errs = [str(e) for e in (ctx_errors or [])]
        tied: set[int] = set()
        reasons: dict[str, str] = {}
        for i, e in enumerate(errs):
            head, sep, rest = e.partition(": ")
            if not sep:
                continue
            t = head.strip().upper()
            # Only the bundle-load error of a name that is listed under
            # bundle_failed is "tied"; every other error stays in other_errors
            # so nothing the context reported is hidden.
            if (t in held_s and t in thesis_s and t not in rev_s
                    and rest.startswith("bundle load failed") and t not in reasons):
                reasons[t] = rest
                tied.add(i)
        failed = sorted((held_s - rev_s) & thesis_s)
        return {
            "no_thesis": sorted(held_s - thesis_s),
            "bundle_failed": [(t, reasons.get(t, _NO_REASON)) for t in failed],
            "other_errors": [e for i, e in enumerate(errs) if i not in tied],
        }
    except Exception:  # noqa: BLE001 - never raises
        return empty

"""
Stock split detector.

Checks yfinance split history for each portfolio holding and identifies
positions where avg_cost and shares are out of sync due to an unaccounted
forward or reverse split.

Detection logic:
  1. If |current_price - avg_cost| / avg_cost < 35% → no split needed, skip.
  2. Fetch yfinance splits for the past 2 years.
  3. Calculate cumulative split ratio (product of all ratios in window).
  4. After applying ratio: adj_cost = avg_cost / ratio, adj_shares = shares * ratio.
  5. Validate: adj_cost must be within 60% of current_price (confirms it's a split,
     not a genuine price move).
  6. Return adjustment dict if validated, else None.

Journal-aware (R5 C4, SplitDetectorTwoPaths): when the caller passes
`recorded_through` (the ET date of the latest journal SPLIT row for the ticker),
only Yahoo splits dated strictly AFTER it count in step 3, because "Apply
Adjustment" applies the whole window's cumulative ratio and records one SPLIT row,
so everything up to that row's date is already in the holding. Without it the
detector re-flagged an applied split after any later 35-69% fall from the new cost.
An unreadable journal passes None and keeps the journal-blind rule (it withholds
more, never less).

Ratio basis (B3 C1, SplitBrokerAdjusted + SplitRowRedated): a SPLIT row is stamped with
the Apply moment, not the ex-date, so the date rule alone re-flagged an applied split once
the row was redated, the Yahoo ex-date moved, or the journal was rebaselined. With
`basis_known=True` the in-scope splits come from `split_basis.pending` (does the journal's
replay already hold the Yahoo splits' ratio since the position began?), which falls back to
the date rule whenever the journal is inconsistent. `split_basis` is imported inside the
functions that use it (it imports this module).
"""

import math as _math
from fractions import Fraction as _Fraction

import pandas as _pd
import yfinance as _yf
from datetime import datetime as _datetime, timedelta as _timedelta
import pytz as _pytz

from stock_analyzer import trade_time as _trade_time
from stock_analyzer.constants import (
    SPLIT_DETECT_LOOKBACK_DAYS as _LOOKBACK_DAYS,
    SPLIT_DETECT_MIN_DISTORTION as _MIN_DISTORTION,
    SPLIT_DETECT_MAX_ADJ_DISTANCE as _MAX_ADJ_DISTANCE,
)


def _today_et():
    return _datetime.now(_pytz.timezone("America/New_York")).date()


def fetch_splits(ticker: str, lookback_days: int = _LOOKBACK_DAYS) -> _pd.Series:
    """Return yfinance split history within the lookback window.

    Routed through the shared yfinance timeout/retry wrapper (bounded to
    DATA_YF_REQUEST_TIMEOUT_SEC, with rate-limit backoff) instead of a bare
    `yf.Ticker(ticker).splits` call — that used to have no timeout at all and
    could hang on a TCP-level stall for the OS socket timeout. A fetch
    failure is now recorded to api_health (visible on Data Health) via the
    shared wrapper, rather than silently swallowed by a bare `except
    Exception: return empty` (2026-08-04 audit finding). Still returns an
    empty Series either way (genuinely-no-splits and fetch-failed remain
    indistinguishable to the caller — a further contract change, not done
    here to avoid a breaking change to detect_portfolio_splits' return
    shape; the fetch failure is at least now observable in Data Health).
    """
    from stock_analyzer.providers.yfinance_provider import _retry
    try:
        splits = _retry(lambda: _yf.Ticker(ticker).splits)
    except Exception:
        return _pd.Series(dtype=float)
    if splits is None or splits.empty:
        return _pd.Series(dtype=float)
    cutoff = _pd.Timestamp.now(tz="UTC") - _pd.Timedelta(days=lookback_days)
    return splits[splits.index >= cutoff]


def fetch_splits_or_none(ticker: str, since=None) -> "_pd.Series | None":
    """Yahoo's split history for `ticker` (R5 C9a, ManualStopSplit), three-state:
    None = the read failed (the fetch raised, or came back as something that is not a
    Series), an EMPTY Series = read, no splits, else the splits dated strictly after
    `since` (a date; None = the whole history). Unlike `fetch_splits` it has no lookback
    window and a failed read is never an empty Series, so a caller can tell "no split"
    from "couldn't check". Same timeout / retry wrapper as `fetch_splits`. Never raises."""
    try:
        from stock_analyzer.providers.yfinance_provider import _retry
        splits = _retry(lambda: _yf.Ticker(ticker).splits)
        if not isinstance(splits, _pd.Series):
            return None
        if splits.empty:
            return _pd.Series(dtype=float)
        return splits_after(splits, since)
    except Exception:
        return None


def cumulative_ratio(splits: _pd.Series) -> float:
    """Product of all split ratios (>1 = forward split, <1 = reverse split)."""
    if splits.empty:
        return 1.0
    r = 1.0
    for v in splits:
        r *= float(v)
    return round(r, 6)


def _index_date(ix):
    """The calendar date of one split-index entry (its own wall date, not shifted
    across a timezone); None when it can't be read."""
    try:
        ts = _pd.Timestamp(ix)
        if ts is _pd.NaT or _pd.isna(ts):
            return None     # NaT is not a date: `NaT > date` raises (R5 C9)
        return ts.tz_localize(None).date() if ts.tzinfo else ts.date()
    except Exception:
        return None


def splits_after(splits: _pd.Series, recorded_through) -> _pd.Series:
    """The splits dated strictly after `recorded_through` (a date).

    `recorded_through=None` returns `splits` unchanged (the journal-blind rule). A
    split whose date can't be read is KEPT: it can only make the detector flag more.
    """
    if recorded_through is None or splits is None or splits.empty:
        return splits
    keep = []
    for ix in splits.index:
        d = _index_date(ix)
        keep.append(d is None or d > recorded_through)
    return splits[keep]


def recorded_through_by_ticker(trades_df) -> dict | None:
    """{TICKER: ET date of its latest journal SPLIT row}, or None when the journal
    can't be read (None, not a frame, or a non-empty frame without the columns).

    {} = readable, no SPLIT rows (every Yahoo split in the window counts, the same as
    the blind rule). `traded_at` is stored in UTC; it is converted to its ET date
    (`trade_time.et_trade_date`), so a row stamped 01:00 UTC the next day is still the
    ex-date's evening. A SPLIT row whose time can't be read gives that ticker no entry
    (it keeps the blind rule, which withholds more).
    """
    if not isinstance(trades_df, _pd.DataFrame):
        return None
    if trades_df.empty:
        return {}
    if not {"ticker", "action", "traded_at"} <= set(trades_df.columns):
        return None
    out: dict = {}
    for t, a, ts in zip(trades_df["ticker"], trades_df["action"], trades_df["traded_at"]):
        if "SPLIT" not in str(a if a is not None else "").upper():
            continue
        tk = str(t if t is not None else "").strip().upper()
        d = _trade_time.et_trade_date(ts)
        if not tk or d is None:
            continue
        if tk not in out or d > out[tk]:
            out[tk] = d
    return out


def ratio_label(ratio) -> str:
    """The split ratio as "new:old" shares, exact for a non-integer ratio: 5.0 -> "5:1",
    0.1 -> "1:10", 1.5 -> "3:2", 0.4 -> "2:5" (the old label rounded to a whole number, so
    3:2 read as "2:1"). A ratio that is not a positive finite number reads as its plain text."""
    try:
        r = float(ratio)
        if not _math.isfinite(r) or r <= 0:
            return str(ratio)
        f = _Fraction(r).limit_denominator(100)
        return f"{f.numerator}:{f.denominator}"
    except Exception:
        return str(ratio)


def detect_split_adjustment(
    ticker: str,
    stored_shares: float,
    stored_avg_cost: float,
    current_price: float,
    lookback_days: int = _LOOKBACK_DAYS,
    *,
    splits: _pd.Series | None = None,
    recorded_through=None,
    basis=None,
    basis_known: bool = False,
    broker_snapshot=None,
    unchecked: list | None = None,
    pending_imports=None,
) -> dict | None:
    """
    Returns a split adjustment dict if an unaccounted split is detected, else None.

    `splits` (injectable, tests / callers that already hold the history) replaces the
    Yahoo fetch; `recorded_through` is the ET date of the latest journal SPLIT row for
    this ticker (see the module docstring): only splits dated after it count. With
    `basis_known=True` the splits that count are `split_basis.pending(basis, splits)`
    instead (`basis` = this ticker's `split_basis.by_ticker` entry, None = none; the
    `recorded_through` date is then only the fallback for a name with no basis).

    M3a (SplitPreBuyDatedAfterEx): when `split_basis.pending` finds nothing and the holdings
    match the journal, `split_pre_start.pending_pre_start` looks for a Yahoo split just BEFORE
    the position's first BUY (a pre-split buy logged with a post-ex-date date) and flags it
    only when `broker_snapshot` (`db.load_broker_position_snapshot()`'s dict) shows the
    journal's shares x the ratio. The flag then carries `basis_reason="pre_start"` plus
    `pre_start_broker_shares`, `pre_start_journal_shares` and `position_start`. When that
    `pending_imports` (`db.load_snaptrade_pending_imports_or_none()`'s rows) is passed straight
    through: its default None reads as "couldn't read", so a caller that wants the check to be
    able to flag must pass it. When that
    check can't run (no complete snapshot from after the ex-date) the name is appended,
    upper-cased, to `unchecked` (when given) and None is returned, so the caller can say so.

    Keys in returned dict
    ---------------------
    ticker, split_ratio, split_date, split_type (Forward/Reverse),
    orig_shares, orig_avg_cost,
    adj_shares, adj_avg_cost,
    current_price, adj_pnl_pct, orig_pnl_pct
    """
    if current_price <= 0 or stored_avg_cost <= 0 or stored_shares <= 0:
        return None

    orig_pnl_pct = (current_price - stored_avg_cost) / stored_avg_cost * 100

    # Only investigate if cost vs price gap is large enough to suggest a split
    if abs(orig_pnl_pct) / 100 < _MIN_DISTORTION:
        return None

    if splits is None:
        splits = fetch_splits(ticker, lookback_days)
    pre_start_info = None
    if basis_known:
        from stock_analyzer import split_basis as _split_basis
        if _split_basis.holdings_match_journal(stored_shares, basis):
            # `fetch_splits` keeps only the last `lookback_days` of Yahoo history; a position
            # that began at or before that window's start may hold applied splits Yahoo no
            # longer shows, so `pending` falls back to the date rule for it (injected splits
            # are held to the same window). Today's date, not the fetch moment, so the
            # boundary errs toward the fallback.
            raw_splits = splits
            splits = _split_basis.pending(
                basis, raw_splits, fallback_through=recorded_through,
                window_start=_today_et() - _timedelta(days=lookback_days))
            if splits.empty and isinstance(basis, dict):
                from stock_analyzer import split_pre_start as _split_pre_start
                pre = _split_pre_start.pending_pre_start(
                    ticker, basis, raw_splits, broker_snapshot, pending_imports=pending_imports)
                if pre["state"] == "flag":
                    splits = pre["splits"]
                    pre_start_info = pre
                elif pre["state"] == "unchecked" and unchecked is not None:
                    unchecked.append(str(ticker or "").strip().upper())
        else:
            # the holdings disagree with the journal's replay (e.g. a SPLIT row redated
            # before the ex-date while the holdings were never adjusted): the replay is not
            # a basis for this name, so today's date rule decides
            splits = splits_after(splits, recorded_through)
    else:
        splits = splits_after(splits, recorded_through)
    if splits.empty:
        return None

    ratio = cumulative_ratio(splits)
    if abs(ratio - 1.0) < 0.01:   # no meaningful split
        return None

    adj_cost   = round(stored_avg_cost / ratio, 4)
    adj_shares = round(stored_shares * ratio, 2)

    # Validate: adjusted cost should be close to current price
    adj_dist = abs(current_price - adj_cost) / current_price
    if adj_dist > _MAX_ADJ_DISTANCE:
        return None

    adj_pnl_pct  = round((current_price - adj_cost) / adj_cost * 100, 1)
    split_type   = "Forward" if ratio > 1.0 else "Reverse"

    # Most recent split date for display
    try:
        last_dt      = splits.index[-1]
        split_date   = last_dt.tz_localize(None).date() if last_dt.tzinfo else last_dt.date()
    except Exception:
        split_date   = _today_et()

    # Human-readable ratio string  e.g. "5:1", "1:10", "3:2"
    ratio_str = ratio_label(ratio)

    out = {
        "ticker":        ticker,
        "split_ratio":   ratio,
        "ratio_str":     ratio_str,
        "split_date":    split_date,
        "split_type":    split_type,
        # Before adjustment
        "orig_shares":   stored_shares,
        "orig_avg_cost": stored_avg_cost,
        "orig_pnl_pct":  round(orig_pnl_pct, 1),
        # After adjustment
        "adj_shares":    adj_shares,
        "adj_avg_cost":  adj_cost,
        "adj_pnl_pct":   adj_pnl_pct,
        # Context
        "current_price": current_price,
    }
    if pre_start_info is not None:
        # M3a: raised by the position-start rule on broker evidence, not by the ratio basis
        out["basis_reason"] = "pre_start"
        out["pre_start_broker_shares"] = pre_start_info["broker_shares"]
        out["pre_start_journal_shares"] = pre_start_info["journal_shares"]
        out["position_start"] = pre_start_info["start"]
    return out


def detect_portfolio_splits(
    holdings_df: _pd.DataFrame,
    live_prices: dict,
    dismissed: set | None = None,
    lookback_days: int = _LOOKBACK_DAYS,
    *,
    trades_df=None,
    broker_snapshot=None,
    unchecked: list | None = None,
    pending_imports=None,
) -> list[dict]:
    """
    Scan all holdings for unaccounted splits.

    Parameters
    ----------
    holdings_df  : DataFrame with columns Ticker, Shares, Avg Cost ($)
    live_prices  : {ticker: {"price": float}}
    dismissed    : set of keys (f"{ticker}_{split_date}") to skip
    lookback_days: how far back to check yfinance splits
    trades_df    : the STRICT trade journal (None = unreadable). Its SPLIT rows say which
                   splits the owner already applied: `split_basis.by_ticker` reads them by
                   RATIO (B3 C1), with `recorded_through_by_ticker` as the fallback date
                   rule; None keeps the journal-blind rule.
    broker_snapshot : `db.load_broker_position_snapshot()`'s dict (None = unknown); passed to
                   `detect_split_adjustment` for the pre-start flag (M3a). Every surface
                   passes the SAME snapshot.
    pending_imports : `db.load_snaptrade_pending_imports_or_none()`'s rows (None = couldn't
                   read); passed to `detect_split_adjustment`, so every surface passes the same.
    unchecked    : when a list, the upper-cased tickers whose pre-start check couldn't run
                   (no complete snapshot from after the split) are appended to it.

    Returns list of adjustment dicts, excluding already dismissed splits.
    """
    if holdings_df is None or holdings_df.empty:
        return []

    dismissed = dismissed or set()
    results   = []
    through   = recorded_through_by_ticker(trades_df)
    from stock_analyzer import split_basis as _split_basis
    bases     = _split_basis.by_ticker(trades_df)

    for _, row in holdings_df.iterrows():
        ticker     = str(row.get("Ticker", ""))
        shares     = float(row.get("Shares", 0) or 0)
        avg_cost   = float(row.get("Avg Cost ($)", 0) or 0)
        curr_price = float((live_prices.get(ticker) or {}).get("price", 0) or 0)

        if not ticker or shares <= 0 or avg_cost <= 0 or curr_price <= 0:
            continue

        tk_up = ticker.strip().upper()
        adj = detect_split_adjustment(
            ticker, shares, avg_cost, curr_price, lookback_days,
            recorded_through=(through.get(tk_up) if through is not None else None),
            basis=(bases.get(tk_up) if bases is not None else None),
            basis_known=bases is not None,
            broker_snapshot=broker_snapshot, unchecked=unchecked,
            pending_imports=pending_imports)
        if adj is None:
            continue

        key = f"{ticker}_{adj['split_date']}"
        if key in dismissed:
            continue

        results.append(adj)

    return results


def _flag_key(adj) -> str:
    return f"{adj.get('ticker')}_{adj.get('split_date')}"


def pending_flags(flags, dismissed) -> list[dict]:
    """`flags` (adjustment dicts) minus those the owner dismissed this session
    (`dismissed` = keys `{ticker}_{split_date}`)."""
    gone = dismissed if dismissed is not None else set()
    return [f for f in (flags or []) if isinstance(f, dict) and _flag_key(f) not in gone]


def dismissed_flags(flags, dismissed) -> list[dict]:
    """The complement of `pending_flags`: flags the owner dismissed on 🏠 Home."""
    gone = dismissed if dismissed is not None else set()
    return [f for f in (flags or []) if isinstance(f, dict) and _flag_key(f) in gone]


def flagged_tickers(flags) -> set[str]:
    """Upper-case tickers of the adjustment dicts in `flags` (blank / malformed skipped)."""
    return {
        str(f.get("ticker") or "").strip().upper()
        for f in (flags or [])
        if isinstance(f, dict) and str(f.get("ticker") or "").strip()
    }


def dismissed_notice(dismissed) -> str:
    """The visible line on 🏠 Home after the owner dismisses a split flag (owner Q1,
    2026-12-09). Dismiss is session-only and hides the banner on Home; the 08:00 email
    has no Dismiss and keeps withholding the name until the split is applied, so Home
    says so rather than letting the two surfaces disagree silently. `dismissed` is the
    list of dismissed (still unapplied) flags; "" when there are none. Plain text."""
    ts = sorted(flagged_tickers(dismissed))
    if not ts:
        return ""
    if len(ts) == 1:
        return (f"Dismissed here for this session only; the 08:00 email still withholds "
                f"{ts[0]}'s Watch / Trim / Exit calls until the split is applied "
                "(a stop breach is still emailed).")
    return ("Dismissed here for this session only; the 08:00 email still withholds the "
            f"Watch / Trim / Exit calls for {', '.join(ts)} until the split is applied "
            "(a stop breach is still emailed).")


def split_withheld_message(tickers: list[str]) -> str:
    """User-facing disclosure for finding D1: a ticker whose cost basis is
    unreliable (an unaccounted split, detected by `detect_split_adjustment`)
    had ALL its deterioration directives withheld this run — WATCH/TRIM/EXIT
    alike, not only the escalation a split could distort. Every dollar figure
    a directive would render for that ticker (P&L, dollar-risk) is built on
    the same uncorrected `avg_cost`, so a "safe" WATCH/TRIM would still print
    wrong numbers; withholding the whole ticker rather than only the risky
    tier is the deliberate, owner-confirmed choice (2026-09-13).

    This is genuinely rare and self-healing, not a standing gate: once the
    split is corrected via 🏠 Home's "Apply Adjustment" (which persists the
    fix), the ticker's real directives resume on the very next run. Pure —
    no I/O — so callers own actually surfacing this (an email section, a log
    line); it must never be dropped silently (CLAUDE.md's "never silently
    filter" rule) — if the withheld ticker was the only thing to report,
    silence here would BE that violation.

    Returns "" for an empty/None list so a caller can `if text: ...` cleanly.
    """
    ts = [str(t) for t in (tickers or []) if t]
    if not ts:
        return ""
    n = len(ts)
    return (
        f"⚠️ Deterioration signal{'s' if n != 1 else ''} withheld for "
        f"{', '.join(ts)} — an unaccounted stock split makes "
        f"{'their' if n != 1 else 'its'} cost basis unreliable. Apply the "
        "split adjustment on 🏠 Home to restore normal signals."
    )

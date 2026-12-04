"""The book's daily return series, with young holdings left out and disclosed.

Why this exists (RiskListwiseYoung, docs/plans/risk-young-holding.md): the old
builders (risk.compute_portfolio_risk_metrics, portfolio.portfolio_return_series)
cut the price frame listwise, so ONE holding with a few closes shrank every
metric of the book to that name's few days. This module is the one decision:

  * A holding is COUNTED when it has >= min_returns real daily returns (the same
    day its own beta turns measurable, risk.beta_vs_market). A younger holding
    ("short_history") and a held name with no usable prices ("no_prices") are
    LEFT OUT of the series; their weight is spread over the others.
  * Book return on day t = sum(w_i * r_i,t) / sum(w_i) over the counted holdings
    that have a return on t. Interior gaps are forward-filled (a halted name),
    as today; nothing is filled before a holding's first close.
  * A day is KEPT when its unmeasured weight (left out + counted but not trading
    yet) is <= max_unmeasured_pct (inclusive), or when the counted weight already
    trading on it is at least the counted weight not trading yet (the window opens
    there, so a frame that starts a session or two early on a minority of the book
    does not open it). The book is measured only when the unmeasured share
    AVERAGED over the kept days (the left-out share on every day, plus each late
    starter's weight x its missing days / kept days) is <= max_unmeasured_pct
    (inclusive). Fewer than min_days kept days, an average above the cap, or
    nothing counted -> None (the existing offline contract; never an empty dict
    or an all-None dict). Residual: a late block of more than half the counted weight
    still cuts the window to its own age (docs/bug-register.md,
    YoungWindowShrink "Case C").

Pure: pandas / numpy / constants only. No clock (it counts rows in the frames it
is given), no streamlit, no db. Never raises on bad input: it returns
(None, an "unmeasured" coverage that lists whatever it could).
"""
from __future__ import annotations

import math

import pandas as pd

from stock_analyzer.constants import (
    BETA_MIN_RETURNS,
    PORTFOLIO_RISK_MIN_DAYS,
    PORTFOLIO_RISK_UNMEASURED_MAX_PCT,
)

# Float tolerance only (a share of exactly the cap must count as at the cap even
# after a float sum such as 6.1 + 3.9); not a decision value.
_SHARE_EPS = 1e-9


# ── helpers ──────────────────────────────────────────────────────────────────
def _session_dates(index: pd.Index) -> pd.DatetimeIndex:
    """Index -> tz-naive midnight timestamps of each bar's own session date.
    A tz-aware index drops its zone WITHOUT converting (the date the provider
    stamped is the session date in the exchange's own zone), then is normalised,
    so an intraday-stamped bar merges into its session. Converting to ET first
    (held_stop._et_dates does that for US bars) would move every bar of a
    non-US listing (Asia/Seoul, Europe/*, a UTC-midnight index) onto the
    previous calendar day. A tz-naive index is taken as exchange-local dates."""
    idx = pd.DatetimeIndex(index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    return idx.normalize()


def _closes_by_session(data) -> pd.Series | None:
    """One row per session date (a duplicate date keeps the last row), sorted,
    NaN closes dropped; None when the holding has no usable Close history.
    Reads the frame the way risk.compute_portfolio_risk_metrics does:
    data["df"] when present, else data["history"]."""
    if not isinstance(data, dict):
        return None
    hist = data.get("df") if data.get("df") is not None else data.get("history")
    if hist is None or not isinstance(hist, pd.DataFrame):
        return None
    if hist.empty or "Close" not in hist.columns:
        return None
    closes = pd.to_numeric(hist["Close"], errors="coerce").dropna()
    if closes.empty:
        return None
    closes = pd.Series(closes.to_numpy(dtype=float), index=_session_dates(closes.index))
    closes = closes.sort_index(kind="stable")
    closes = closes[~closes.index.duplicated(keep="last")]
    return closes if len(closes) else None


def session_closes(frame) -> pd.Series | None:
    """One row per session date, sorted, NaN closes dropped (a duplicate date
    keeps the last), or None when the frame has no usable Close. For a benchmark
    frame (SPY) that must join the book series on the same session-date index."""
    return _closes_by_session({"df": frame})


def classify_holdings(
    held_data,
    tickers,
    *,
    min_returns: int = BETA_MIN_RETURNS,
) -> tuple[dict[str, pd.Series], list[dict]]:
    """The ONE definition of a young / unpriced holding, shared by the book
    return series (this module) and the correlation matrix (corr_window).

    For each ticker (de-duplicated, given order) read its session-dated closes
    (`_closes_by_session`). Returns (counted, left_out):
      counted  -- {ticker: session-dated closes Series} for every holding with
                  >= min_returns real daily returns (a gap is not a return);
      left_out -- [{"ticker", "reason": "short_history" | "no_prices",
                    "n_returns"}] for the rest ("no_prices" = no usable Close,
                    n_returns 0). No weight here: callers add their own.
    A non-dict held_data reads as "no_prices" for everything. A frame that
    `_closes_by_session` itself cannot read (e.g. a non-date index) still raises,
    exactly as before the extraction: book_returns turns that into its
    "unmeasured" offline contract and corr_window into an empty reading."""
    counted: dict[str, pd.Series] = {}
    left_out: list[dict] = []
    held = held_data if isinstance(held_data, dict) else {}
    try:
        names = list(tickers) if tickers is not None else []
    except Exception:
        names = []
    seen: set = set()
    for t in names:
        try:
            if t in seen:
                continue
            seen.add(t)
        except TypeError:   # unhashable ticker: not a ticker
            continue
        closes = _closes_by_session(held.get(t))
        if closes is None:
            left_out.append({"ticker": t, "reason": "no_prices", "n_returns": 0})
            continue
        n_ret = max(len(closes) - 1, 0)   # real closes only; gaps are not returns
        if n_ret < min_returns:
            left_out.append({"ticker": t, "reason": "short_history", "n_returns": n_ret})
        else:
            counted[t] = closes
    return counted, left_out


def weight_pct(value) -> float | None:
    """A Weight (%) cell as a finite float, else None (unknown size). Public:
    corr_window reads weights the same way."""
    try:
        w = float(value)
    except (TypeError, ValueError):
        return None
    return w if math.isfinite(w) else None


_weight_pct = weight_pct   # the old private name, kept as an alias


def _book_weights(port_df) -> dict[str, float | None]:
    """Ticker -> Weight (%) in port_df row order; a repeated ticker keeps the last
    value at its first position (the old dict-assignment behaviour). A NaN or
    unreadable weight is None."""
    out: dict[str, float | None] = {}
    for _, row in port_df.iterrows():
        out[row["Ticker"]] = _weight_pct(row["Weight (%)"])
    return out


def _coverage(
    state: str,
    left_out: list[dict],
    window_returns: int,
    *,
    min_returns: int,
    max_unmeasured_pct: float,
    unmeasured_pct: float | None,
    late_start: list[str] | None = None,
    late_detail: list[dict] | None = None,
    averaged_over: int = 0,
) -> dict:
    return {
        "state": state,
        "left_out": left_out,
        "left_out_weight_pct": round(
            sum(x["weight_pct"] for x in left_out if x.get("weight_pct") is not None), 4
        ),
        "window_returns": window_returns,
        # Extra context for the note and for wiring (all additive):
        "min_returns": min_returns,
        "max_unmeasured_pct": max_unmeasured_pct,
        "unmeasured_pct": unmeasured_pct,
        "late_start": late_start or [],
        # Per late starter, in late_start order: {"ticker", "weight_pct",
        # "n_returns", "missing_returns"}; averaged_over = the kept returns the
        # share was averaged over (0 = none were judged).
        "late_detail": late_detail or [],
        "averaged_over": averaged_over,
    }


def _fallback_left_out(port_df, held_data, min_returns) -> list[dict]:
    """Best-effort listing for the 'never raises' path. Never raises itself."""
    try:
        out = []
        for t, w in _book_weights(port_df).items():
            closes = _closes_by_session((held_data or {}).get(t))
            n = 0 if closes is None else max(len(closes) - 1, 0)
            if closes is None:
                out.append({"ticker": t, "reason": "no_prices", "n_returns": 0, "weight_pct": w})
            elif n < min_returns:
                out.append({"ticker": t, "reason": "short_history", "n_returns": n, "weight_pct": w})
        return out
    except Exception:
        return []


# ── the decision ─────────────────────────────────────────────────────────────
def book_returns(
    port_df,
    held_data,
    *,
    min_returns: int = BETA_MIN_RETURNS,
    max_unmeasured_pct: float = PORTFOLIO_RISK_UNMEASURED_MAX_PCT,
    min_days: int = PORTFOLIO_RISK_MIN_DAYS,
) -> tuple[pd.Series | None, dict]:
    """The book's daily return series and what it left out.

    Returns (series | None, coverage). The series is indexed by session date (tz-naive).
    coverage = {"state": "full" | "partial" | "unmeasured",
                "left_out": [{"ticker", "reason": "short_history" | "no_prices",
                              "n_returns", "weight_pct"}],
                "left_out_weight_pct", "window_returns", ...extra keys}.
    Extra keys: "unmeasured_pct" (the share the cap was judged against: the
    left-out weight plus each late starter's weight x its missing kept days /
    kept days), "late_start", "late_detail" and "averaged_over" (see _coverage).
    "unmeasured" whenever the series is None. "partial" when something is left
    out or a counted holding was not trading yet on some kept day; "full" when
    every holding is counted and spans every kept day (then the series equals the
    old listwise result)."""
    try:
        return _book_returns(
            port_df, held_data, min_returns, max_unmeasured_pct, min_days
        )
    except Exception:
        # Bad input of any shape: the offline contract, with what we can list.
        return None, _coverage(
            "unmeasured",
            _fallback_left_out(port_df, held_data, min_returns),
            0,
            min_returns=min_returns,
            max_unmeasured_pct=max_unmeasured_pct,
            unmeasured_pct=None,
        )


def _book_returns(port_df, held_data, min_returns, max_unmeasured_pct, min_days):
    def _none(left_out, unmeasured_pct=None, late=None, late_detail=None, averaged_over=0):
        return None, _coverage(
            "unmeasured", left_out, 0,
            min_returns=min_returns, max_unmeasured_pct=max_unmeasured_pct,
            unmeasured_pct=unmeasured_pct, late_start=late,
            late_detail=late_detail, averaged_over=averaged_over,
        )

    if (
        port_df is None
        or not isinstance(port_df, pd.DataFrame)
        or port_df.empty
        or "Ticker" not in port_df.columns
        or "Weight (%)" not in port_df.columns
    ):
        return _none([])
    held = held_data if isinstance(held_data, dict) else {}

    weights = _book_weights(port_df)

    # The ONE definition of "young" / "no prices" is classify_holdings; the
    # weight decision (no_weight) stays here. left_out keeps the book's row order.
    classified, dropped = classify_holdings(held, list(weights), min_returns=min_returns)
    dropped_by_ticker = {x["ticker"]: x for x in dropped}
    counted: dict[str, pd.Series] = {}   # ticker -> closes (session-dated)
    left_out: list[dict] = []
    for t, w in weights.items():
        if t in dropped_by_ticker:
            d = dropped_by_ticker[t]
            left_out.append(
                {"ticker": t, "reason": d["reason"], "n_returns": d["n_returns"], "weight_pct": w}
            )
        elif w is None:
            # Priced, long enough, but its size is unknown: it cannot be weighted
            # into the series. Listed (size unknown), left out of the share.
            n_ret = max(len(classified[t]) - 1, 0)   # real closes only; gaps are not returns
            left_out.append({"ticker": t, "reason": "no_weight", "n_returns": n_ret, "weight_pct": None})
        else:
            counted[t] = classified[t]

    static_pct = sum(x["weight_pct"] for x in left_out if x["weight_pct"] is not None)

    if not counted:
        return _none(left_out, unmeasured_pct=static_pct if left_out else None)

    wp = pd.Series({t: weights[t] for t in counted}, dtype=float)   # % of book, row order
    total_counted = float(wp.sum())
    if total_counted == 0:
        return _none(left_out, unmeasured_pct=static_pct)

    # Union of the counted holdings' sessions; interior (and trailing) gaps are
    # forward-filled exactly as the old listwise builder did; nothing before a
    # holding's first close.
    prices = pd.DataFrame(counted).sort_index().ffill()
    # Same expression as DataFrame.pct_change() on a NaN-free frame.
    rets = (prices / prices.shift(1) - 1).iloc[1:]
    if rets.empty:
        return _none(left_out, unmeasured_pct=static_pct)

    avail = rets.notna()
    avail_w = avail.mul(wp, axis=1).sum(axis=1)
    unmeasured_day = static_pct + (total_counted - avail_w)
    # Availability only grows (ffill after a first close, nothing before it), so both
    # tests hold on a trailing run and the window is one unbroken span.
    within_cap = unmeasured_day <= max_unmeasured_pct + _SHARE_EPS        # the per-day keep
    # The window-opening test is a structural rule (owner-approved 2026-12-04), not a
    # tunable; if it ever becomes one it belongs in constants.py.
    most_trading = avail_w + _SHARE_EPS >= total_counted - avail_w         # the window opens
    kept = (within_cap | most_trading) & (avail_w > 0)
    n_kept = int(kept.sum())
    avail_k = avail[kept]
    missing = {t: int((~avail_k[t]).sum()) for t in counted}               # row order
    late = [t for t in counted if missing[t] > 0]
    late_detail = [
        {"ticker": t, "weight_pct": float(wp[t]),
         "n_returns": max(len(counted[t]) - 1, 0),
         "missing_returns": missing[t]}
        for t in late
    ]
    share = float(static_pct) + (
        sum(float(wp[t]) * missing[t] for t in late) / n_kept if n_kept else 0.0
    )
    if n_kept < min_days or share > max_unmeasured_pct + _SHARE_EPS:
        return _none(left_out, unmeasured_pct=share, late=late,
                     late_detail=late_detail, averaged_over=n_kept)

    rets = rets[kept]
    avail = avail_k
    avail_w = avail_w[kept]

    # Normalised weights over the counted set, summed in port_df order: the same
    # arithmetic as the old builder, so a book with no young holding is
    # bit-for-bit the old series on days every holding trades.
    frac = {t: float(w) / 100.0 for t, w in wp.items()}
    frac_total = sum(frac.values())
    wn = {t: w / frac_total for t, w in frac.items()}
    full = pd.Series(0.0, index=rets.index)
    for t, w in wn.items():
        full += rets[t] * w
    partial = rets.fillna(0.0).mul(wp, axis=1).sum(axis=1) / avail_w
    all_avail = avail.all(axis=1)
    series = full.where(all_avail, partial)
    series.name = None

    state = "partial" if (left_out or late) else "full"
    return series, _coverage(
        state, left_out, int(len(series)),
        min_returns=min_returns, max_unmeasured_pct=max_unmeasured_pct,
        unmeasured_pct=share, late_start=late,
        late_detail=late_detail, averaged_over=n_kept,
    )


# ── disclosure text ──────────────────────────────────────────────────────────
def _days(n: int) -> str:
    return f"{n} trading day{'' if n == 1 else 's'}"


def _join(parts: list[str]) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def _over_cap_1dp(share, cap):
    """A share already known to be above the cap, ready to print with :.1f. A value
    just above the cap would round to the cap itself ("10.0% ... more than the 10%
    limit"), so it is rounded UP to the next tenth instead (same idea as
    risk_off_check._floor_1dp: a number never prints as the threshold it exceeds)."""
    if round(share, 1) <= cap:
        return math.ceil(share * 10) / 10
    return share


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _late_items(coverage: dict, late) -> tuple[list[dict], int] | None:
    """(validated late_detail items, averaged_over) when late_detail is well formed
    and names exactly the late_start tickers in order; None otherwise, and then
    callers keep the older wording. Never raises."""
    try:
        if not isinstance(late, list) or not late:
            return None
        detail = coverage.get("late_detail")
        if not isinstance(detail, list) or not detail:
            return None
        if not all(isinstance(d, dict) for d in detail):
            return None
        if [d.get("ticker") for d in detail] != list(late):
            return None
        averaged = coverage.get("averaged_over")
        if not _is_int(averaged) or averaged <= 0:
            return None
        for d in detail:
            w = d.get("weight_pct")
            if isinstance(w, bool) or not isinstance(w, (int, float)) or not math.isfinite(w):
                return None
            if not _is_int(d.get("n_returns")) or d["n_returns"] < 0:
                return None
            if not _is_int(d.get("missing_returns")) or d["missing_returns"] < 0:
                return None
        return detail, averaged
    except Exception:
        return None


def holdings_phrase(items: list[dict], *, need, with_size: bool = True) -> str:
    """Plain-text names of left-out holdings, one phrase shared by every screen
    that discloses them (this module's risk note and corr_window's correlation
    note), so the names and the day counts always agree. `items` are left_out
    dicts ({"ticker", "reason", "n_returns", "weight_pct"?}); `need` is the
    per-holding floor quoted for a young name. A missing or None weight reads
    "size unknown"; with_size=False leaves the share part out entirely."""
    parts = []
    for x in items:
        reason = x.get("reason")
        if reason == "short_history":
            n = int(x["n_returns"])
            detail = f"{n} trading day{'' if n == 1 else 's'} since its first close, {need} needed"
        elif reason == "no_weight":
            detail = None
        else:
            detail = "no price history"
        share = None
        if with_size:
            w = x.get("weight_pct")
            share = f"{w:.1f}% of the book" if w is not None else "size unknown"
        inner = ": ".join(t for t in (share, detail) if t is not None)
        parts.append(f"{x.get('ticker')} ({inner})" if inner else f"{x.get('ticker')}")
    return _join(parts)


def _join_tickers(items: list[dict]) -> str:
    """Tickers only ("AAA", "AAA and BBB", "AAA, BBB and CCC")."""
    names = [str(x.get("ticker")) for x in items]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _late_log_token(coverage: dict) -> str:
    """The late= token: TICKER:weight_pct:missing/averaged_over per late starter,
    "none" when there is none, the bare tickers when late_detail is unusable, "?"
    when even late_start cannot be read. Never raises."""
    try:
        late = coverage.get("late_start")
        items = _late_items(coverage, late)
        if items is not None:
            detail, averaged = items
            return ",".join(
                f"{d['ticker']}:{d['weight_pct']:.1f}:{d['missing_returns']}/{averaged}"
                for d in detail
            )
        if not late:
            return "none"
        return ",".join(str(t) for t in late)
    except Exception:
        return "?"


def coverage_log_text(coverage) -> str:
    """One cron log line for a coverage dict (premarket and EOD print the same
    text): state, who was left out (TICKER:reason:n_returns:weight_pct), the late
    starters (TICKER:weight_pct:missing/window days), the unmeasured share
    averaged over the window and the window length. Never raises; a missing or
    malformed coverage reads 'not built'."""
    if not isinstance(coverage, dict) or not coverage:
        return "portfolio risk coverage: not built"
    try:
        items = []
        raw_left = coverage.get("left_out")
        for x in (raw_left if raw_left is not None else []):
            w = x.get("weight_pct")
            wtxt = "?" if w is None else f"{w:.1f}"
            items.append(f"{x.get('ticker')}:{x.get('reason')}:{x.get('n_returns')}:{wtxt}")
        left = ",".join(items) if items else "none"
        share = coverage.get("unmeasured_pct")
        stxt = "n/a" if share is None else f"{share:.1f}"
        return (
            f"portfolio risk coverage: state={coverage.get('state')} left_out={left} "
            f"late={_late_log_token(coverage)} "
            f"unmeasured_pct={stxt} window={coverage.get('window_returns')}"
        )
    except Exception:
        return "portfolio risk coverage: not built"


_GENERIC_NOTE = "Portfolio risk was measured without some holdings."


def coverage_note(coverage) -> str | None:
    """Plain-text disclosure for a coverage dict (no dollar signs, no markdown);
    None when the book was measured in full (or there is nothing to say). A
    malformed or older coverage dict that is not "full" reads the generic line
    instead of raising."""
    if not isinstance(coverage, dict):
        return None
    try:
        return _coverage_note(coverage)
    except Exception:
        return _GENERIC_NOTE


def display_note(coverage) -> str | None:
    """The note a screen shows for a coverage dict: coverage_note() when the
    state is "partial" or "unmeasured"; None for "full", a non-dict, or a dict
    with no state (a memoised pre-C2 bundle)."""
    if not isinstance(coverage, dict):
        return None
    if coverage.get("state") not in ("partial", "unmeasured"):
        return None
    return coverage_note(coverage)


def _number(value):
    """A real number (not bool) or ValueError, so a present-but-None setting
    cannot print as 'None needed'."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("not a number")
    return value


def _coverage_note(coverage: dict) -> str | None:
    state = coverage.get("state")
    if state == "full" or state is None:
        return None
    need = _number(coverage.get("min_returns", BETA_MIN_RETURNS))
    cap = _number(coverage.get("max_unmeasured_pct", PORTFOLIO_RISK_UNMEASURED_MAX_PCT))
    raw_left = coverage.get("left_out")
    left_out = list(raw_left if raw_left is not None else [])
    raw_late = coverage.get("late_start")
    late = raw_late if raw_late is not None else []

    late_items = _late_items(coverage, late)
    if late_items is not None:
        late_detail, window = late_items
        # (ticker, weight, n) -> phrases; "unmeasured" quotes the size, "partial" does not.
        unmeasured_phrases = [
            f"{d['ticker']} ({d['weight_pct']:.1f}% of the book: {_days(d['n_returns'])} "
            f"since its first close, of the window's {window})"
            for d in late_detail
        ]
        partial_phrases = [
            f"{d['ticker']} (not trading yet: {_days(d['n_returns'])} "
            f"since its first close, of the window's {window})"
            for d in late_detail
        ]
    else:
        unmeasured_phrases = partial_phrases = []

    if state == "partial":
        if left_out:
            text = (
                f"Portfolio risk measured without {holdings_phrase(left_out, need=need)}; "
                "its weight is spread over the other holdings."
                if len(left_out) == 1 else
                f"Portfolio risk measured without {holdings_phrase(left_out, need=need)}; "
                "their weight is spread over the other holdings."
            )
            if late and late_items is not None:
                text += f" Early days are also measured without {_join(partial_phrases)}."
            elif late:
                text += (
                    f" Early days are also measured without {', '.join(late)} "
                    "(not trading yet)."
                )
            return text
        if late and late_items is not None:
            return (
                f"Early days of the portfolio risk window are measured without "
                f"{_join(partial_phrases)}; "
                + ("its" if len(partial_phrases) == 1 else "their")
                + " weight is spread over the other holdings."
            )
        if late:
            return (
                f"Early days of the portfolio risk window are measured without "
                f"{', '.join(late)} (not trading yet); its weight is spread over the "
                "other holdings."
                if len(late) == 1 else
                f"Early days of the portfolio risk window are measured without "
                f"{', '.join(late)} (not trading yet); their weight is spread over the "
                "other holdings."
            )
        return None

    # unmeasured
    # watchlist_offline appends these notes only when they start with "Portfolio risk can't be measured"; keep that opener.
    share = coverage.get("unmeasured_pct")
    static = coverage.get("left_out_weight_pct")
    static_over = (
        not isinstance(static, bool)
        and isinstance(static, (int, float))
        and math.isfinite(static)
        and static > cap
    )
    if late and share is not None and share > cap and late_items is not None and not static_over:
        # A zero-weight late starter adds nothing to the share; don't name it.
        late_parts = [
            phrase for phrase, d in zip(unmeasured_phrases, late_items[0])
            if d["weight_pct"] != 0
        ]
        if late_parts:
            parts = [holdings_phrase([x], need=need) for x in left_out] + late_parts
            verb = "leaves" if len(parts) == 1 else "leave"
            return (
                f"Portfolio risk can't be measured: {_join(parts)} {verb} out "
                f"{_over_cap_1dp(share, cap):.1f}% of the book on average across the window, more than the "
                f"{cap:g}% limit."
            )
    if left_out and all(x.get("reason") == "no_prices" for x in left_out):
        # A price outage, not young holdings: don't blame a "limit".
        return (
            f"Portfolio risk can't be measured: no price history could be loaded for "
            f"{_join_tickers(left_out)} (market data offline?)."
        )
    if left_out and share is not None and share > cap:
        shown = _over_cap_1dp(static if static_over else share, cap)   # the left-out share alone, as before
        return (
            f"Portfolio risk can't be measured: {holdings_phrase(left_out, need=need)} "
            f"leave out {shown:.1f}% of the book, more than the {cap:g}% limit."
            if len(left_out) > 1 else
            f"Portfolio risk can't be measured: {holdings_phrase(left_out, need=need)} "
            f"leaves out {shown:.1f}% of the book, more than the {cap:g}% limit."
        )
    if left_out:
        return (
            f"Portfolio risk can't be measured yet: not enough price history "
            f"across the book (left out: {holdings_phrase(left_out, need=need)})."
        )
    return "Portfolio risk can't be measured yet: not enough price history across the book."

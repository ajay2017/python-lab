import math

import yfinance as yf
import pandas as pd
from stock_analyzer import index_bar, yf_watch
from stock_analyzer.indicators import sma, rsi as calc_rsi
from stock_analyzer.constants import (
    MOVER_MIN_DAY_GAIN_PCT, ROSTER_STALE_MAX_SESSIONS,
    SCANNER_MOMENTUM_NEUTRAL_MIN, SCANNER_MOMENTUM_STRONG_MIN,
    SCANNER_MOMENTUM_UP_MIN, SCANNER_MOMENTUM_WEAK_MIN,
)

# ── Momentum bands (batch 1b C3c) ────────────────────────────────────────────
# The Scanner's "Signal" column names how strong the move is, in words that
# are not buy words. The app's call is the Scanner's "Today's call" column.
MOMENTUM_STRONG, MOMENTUM_UP, MOMENTUM_NEUTRAL = "Strong momentum", "Momentum", "Neutral"
MOMENTUM_WEAK, MOMENTUM_VERY_WEAK = "Weak", "Very weak"
MOMENTUM_LABELS = (MOMENTUM_STRONG, MOMENTUM_UP, MOMENTUM_NEUTRAL, MOMENTUM_WEAK, MOMENTUM_VERY_WEAK)
UNREAD_MOMENTUM_LABEL = "—"
_MOMENTUM_TONES = {MOMENTUM_STRONG: "strong", MOMENTUM_UP: "up", MOMENTUM_NEUTRAL: "neutral",
                   MOMENTUM_WEAK: "weak", MOMENTUM_VERY_WEAK: "very_weak"}


def momentum_label(score) -> "str | None":
    """Momentum band for a 0-100 scanner score; None for a bool, a non-number
    or a non-finite value (never a guessed band)."""
    if isinstance(score, bool):
        return None
    try:
        s = float(score)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(s):
        return None
    if s >= SCANNER_MOMENTUM_STRONG_MIN:
        return MOMENTUM_STRONG
    if s >= SCANNER_MOMENTUM_UP_MIN:
        return MOMENTUM_UP
    if s >= SCANNER_MOMENTUM_NEUTRAL_MIN:
        return MOMENTUM_NEUTRAL
    if s >= SCANNER_MOMENTUM_WEAK_MIN:
        return MOMENTUM_WEAK
    return MOMENTUM_VERY_WEAK


def momentum_tone(label) -> "str | None":
    """Exact-match tone key for a momentum band label; None for anything else."""
    if not isinstance(label, str):
        return None
    return _MOMENTUM_TONES.get(label)


def relabel(df):
    """Re-label a scanner frame's "Signal" column from its "Score" column.

    A saved or cached frame from before batch 1b C3c still carries the old
    buy-word labels; this recomputes every one from the Score. Never mutates
    its input (returns a copy with the scan-coverage `attrs` kept); a frame
    that isn't a DataFrame or has no Score column is returned as given. A
    Score that can't be read gets "—", never a guessed band."""
    try:
        if not isinstance(df, pd.DataFrame) or "Score" not in df.columns:
            return df
        out = df.copy()
        out["Signal"] = [momentum_label(s) or UNREAD_MOMENTUM_LABEL for s in out["Score"]]
        out.attrs = dict(df.attrs)
        return out
    except Exception:
        return df

# App Settings (docs/plans/app-settings.md) Commit 3, 2026-09-01 — the
# module-level SECTOR_UNIVERSE dict that used to live here was deleted; the
# scan universe is now DB-backed (Supabase `reference_tables`, key
# 'sector_universe') and reached exclusively via
# `stock_analyzer.reference_data.resolve_universe` / `resolve_universe_or_none`.
# Every caller of `scan_sectors` below now passes the resolved payload in via
# its required `universe` parameter — see that function's docstring for the
# BUCKET-LABELS-ARE-LOAD-BEARING invariant (macro-gate coverage), which still
# applies to whatever payload is threaded in.


# ── Score-component point buckets ────────────────────────────────────────────
# Extracted 2026-07-29 (audit Medium finding) so app.py's Market Scanner
# "Signal Evidence" transparency panel can call these directly instead of
# hand-copying the thresholds — a prior copy had already silently duplicated
# them with no shared source to keep the two in sync.

def _rsi_points(rsi: float) -> int:
    """RSI component (30 pts) — reward the sweet spot 40-65, slightly oversold is also good."""
    if 40 <= rsi <= 65:
        return 30
    elif rsi < 40:
        return 22
    elif rsi < 75:
        return 12
    return 2


def _trend_points(trend_label: str) -> int:
    """Trend-alignment component (35 pts), keyed off the trend label _quick_score()
    itself produces from the identical price/SMA brackets — the label is a
    lossless encoding of which bracket fired, so this never needs the raw
    price/SMA values to stay in sync with the scoring."""
    if "Strong Uptrend" in trend_label:
        return 35
    elif "Uptrend" in trend_label:
        return 20
    elif "Mixed" in trend_label:
        return 10
    return 0


def _momentum_1m_points(mom_1m: float) -> int:
    """1-month momentum component (20 pts)."""
    if mom_1m > 8:
        return 20
    elif mom_1m > 3:
        return 14
    elif mom_1m > 0:
        return 7
    elif mom_1m > -5:
        return 2
    return 0


def _momentum_3m_points(mom_3m: float) -> int:
    """3-month momentum component (15 pts)."""
    if mom_3m > 15:
        return 15
    elif mom_3m > 5:
        return 10
    elif mom_3m > 0:
        return 5
    return 0


def _quick_score(ticker: str, df: pd.DataFrame) -> dict | None:
    try:
        close = df["Close"].dropna()
        volume = df["Volume"].dropna()
        if len(close) < 30:
            return None

        rsi_s   = calc_rsi(close, 14)
        sma20_s = sma(close, 20)
        sma50_s = sma(close, 50)

        price = float(close.iloc[-1])
        rsi   = float(rsi_s.dropna().iloc[-1])   if not rsi_s.dropna().empty   else 50.0
        sma20 = float(sma20_s.dropna().iloc[-1]) if not sma20_s.dropna().empty else price
        sma50 = float(sma50_s.dropna().iloc[-1]) if not sma50_s.dropna().empty else price

        mom_1m = (price / float(close.iloc[-21]) - 1) * 100 if len(close) > 21 else 0.0
        mom_3m = (price / float(close.iloc[-63]) - 1) * 100 if len(close) > 63 else 0.0

        # Trend label (computed first — trend_pts is derived from this label,
        # a lossless encoding of the same price/SMA brackets, so there is only
        # one place these brackets are evaluated).
        if price > sma20 > sma50:
            trend = "⬆⬆ Strong Uptrend"
        elif price > sma20:
            trend = "⬆ Uptrend"
        elif price > sma50:
            trend = "↔ Mixed"
        else:
            trend = "⬇ Downtrend"

        score = (
            _rsi_points(rsi)
            + _trend_points(trend)
            + _momentum_1m_points(mom_1m)
            + _momentum_3m_points(mom_3m)
        )

        # Volume ratio (recent vs 20-day avg)
        vol_ratio = (
            float(volume.iloc[-5:].mean() / volume.iloc[-20:].mean())
            if len(volume) >= 20 and volume.iloc[-20:].mean() > 0 else 1.0
        )

        # The label is a momentum band (batch 1b C3c), not a buy word; the app's
        # call is the Scanner's "Today's call" column. A non-finite score reads "—" the way
        # `relabel` reads it, never a band.
        signal = momentum_label(score) or UNREAD_MOMENTUM_LABEL

        return {
            "Ticker": ticker,
            "Price": round(price, 2),
            "Score": min(score, 100),
            "Signal": signal,
            "RSI": round(rsi, 1),
            "1M Momentum": round(mom_1m, 1),
            "3M Momentum": round(mom_3m, 1),
            "Trend": trend,
            "Vol Ratio": round(vol_ratio, 1),
        }
    except Exception:
        return None


def _with_read_attrs(df: pd.DataFrame, **attrs) -> pd.DataFrame:
    """Attach the "what was read" record to a scan frame (`DataFrame.attrs`).

    Set on the FINAL frame, after any `insert` / `reset_index`, because those
    return or mutate frames whose attrs would not carry over reliably. attrs
    pickle with the frame, so `st.cache_data` keeps them."""
    df.attrs.update(attrs)
    return df


def scan_sectors(
    selected_sectors: list[str],
    universe: "dict[str, list[str]]",
    period: str = "6mo",
    extra_tickers: list[str] | None = None,
    *,
    now_et=None,
) -> pd.DataFrame:
    """
    Scan the requested sectors plus any extra tickers (e.g. user's watchlist).

    extra_tickers are tagged with sector="Watchlist" so they appear in scan
    results with a recognisable label. Tickers already present in a selected
    sector keep their real sector classification — dedup is by ticker symbol,
    not by sector. This lets the user widen the scan universe beyond the
    curated `universe` payload without needing a code change for each name.

    `universe` (App Settings, docs/plans/app-settings.md): the resolved
    `sector_universe` payload — bucket -> [tickers] — threaded in by the
    caller (via `stock_analyzer.reference_data.resolve_universe`) so this
    function stays pure/testable rather than reaching into the DB itself.
    REQUIRED, no default — Commit 3 deleted the module-level `SECTOR_UNIVERSE`
    dict this used to fall back to. Every real caller (app.py, cron_runner.py)
    must pass a resolved payload on success, or an explicit `{}` — never a
    bare `None` — when `resolve_universe` raised `ReferenceDataUnavailable`,
    so the scan legitimately returns nothing rather than fabricating a result.

    BUCKET LABELS ARE LOAD-BEARING, not just display. daily_briefing.py's
    macro gate resolves a candidate's sector via
    portfolio.resolve_sector(ticker, <this bucket label>), which translates a
    provider-style label through sector_vocab.to_curated ("Healthcare &
    Biotech" -> "Healthcare"), then tests the curated result against the macro
    block set (macro_calendar._SECTOR_IMPACT, curated keys only). A label that
    does not translate ("AI & Data Platforms", "EV & Clean Energy") is HELD by
    the entry gate (macro_sector_gate.decide, state "unknown"), never passed;
    tests/test_sector_resolution_c3.py pins every bucket label as translating
    or on an explicit unmapped allowlist. Bucket/label structure is locked in
    the ⚙️ App Settings editor (only ticker membership is UI-editable)
    specifically so this stays true; a genuinely new bucket is still a
    reviewed code + DB change.

    NAMES WHAT IT DID NOT READ (ScanDropUnnamed, batch 2 C1). Yahoo can drop a
    requested ticker from a batch download; the ranking alone cannot say so.
    Every returned frame (the ranked frame, the "no results" empty frame, and
    the early empties) carries `DataFrame.attrs`:
      * `requested`       - how many tickers were asked for;
      * `unread`          - requested tickers whose price slice was missing or
                            empty (or whose slice raised), in request order. A
                            ticker that was read but not scored (too little
                            history) counts as read, not unread;
      * `download_failed` - True only when `yf.download` itself raised (then
                            `unread` is every ticker).
    The `if not all_tickers` empty carries requested 0 / unread []. Ranking,
    columns and Rank numbering are unchanged; attrs are set on the final frame
    after `insert`, and survive a pickle round-trip (st.cache_data).

    Batch 2 C2a adds two more attrs, on EVERY return path:
      * `requested_tickers` - the de-duplicated request list, in request order
                              (`requested` is its length);
      * `unscored`          - tickers whose frame was read but `_quick_score`
                              returned None (too little history, or unusable data). [] on the
                              download-failed and empty paths.
    Batch 2 C2b adds `stale` (every path; [] when none): the sector-scan
    STALE-BAR RULE. Reference date = `_batch_reference_date` (newest Close-valid
    last bar across the names read, capped at the current price session, the
    same as `scan_movers_checked`). A name whose last bar is earlier than the
    reference by MORE than `constants.ROSTER_STALE_MAX_SESSIONS` NYSE sessions
    is stale: it is NOT scored into the ranking (a delisted or long-halted name
    has no momentum call) and is listed as `{"ticker", "last_bar": ISO date}`
    in request order. A name 1..N sessions behind keeps its ranking (Yahoo lag
    at the open must not drop a buy). Stale names count as read, so
    requested = ranked + unread + unscored + stale. `now_et` defaults to
    `market_time.now_et()`; tests pass it.
    """
    from stock_analyzer import market_time
    if now_et is None:
        now_et = market_time.now_et()
    all_tickers, ticker_sector = [], {}
    for sector in selected_sectors:
        for t in universe.get(sector, []):
            if t not in ticker_sector:
                all_tickers.append(t)
                ticker_sector[t] = sector

    # Append watchlist / extra tickers AFTER the curated universe so a ticker
    # that happens to be in both keeps its real-sector classification.
    for t in (extra_tickers or []):
        t = str(t).upper().strip()
        if t and t not in ticker_sector:
            all_tickers.append(t)
            ticker_sector[t] = "Watchlist"

    if not all_tickers:
        return _with_read_attrs(
            pd.DataFrame(), requested=0, requested_tickers=[], unread=[],
            unscored=[], stale=[])

    try:
        raw = yf_watch.watched("scanner_sectors", yf.download)(
            all_tickers, period=period,
            auto_adjust=True, progress=False, threads=True,
        )
    except Exception:
        return _with_read_attrs(
            pd.DataFrame(), requested=len(all_tickers),
            requested_tickers=list(all_tickers), unread=list(all_tickers),
            unscored=[], stale=[], download_failed=True,
        )

    # Pass 1: slice every ticker's frame; name the ones that could not be read.
    frames: dict[str, pd.DataFrame] = {}
    last_dates: dict = {}
    unread_set: set[str] = set()
    for ticker in all_tickers:
        try:
            # MultiIndex first: yfinance 1.x keeps (Price, Ticker) columns for a
            # one-element list too (same parse as scan_movers_checked).
            if isinstance(raw.columns, pd.MultiIndex):
                sliced = raw.xs(ticker, axis=1, level=1)
                df = sliced.dropna()
            elif len(all_tickers) == 1:
                sliced = df = raw
            else:
                unread_set.add(ticker)
                continue
            if df.empty:
                unread_set.add(ticker)
                continue
            frames[ticker] = df
            # Last-bar date from the Close column's valid rows (not the
            # all-column dropna the scorer uses), as the movers rule does, so a
            # NaN Volume on the last row cannot make a current name look behind.
            try:
                last_dates[ticker] = _last_bar_date(sliced[sliced["Close"].notna()])
            except Exception:
                last_dates[ticker] = None
        except Exception:
            unread_set.add(ticker)
            continue

    # Stale = more than ROSTER_STALE_MAX_SESSIONS sessions behind the batch
    # reference (newest bar, capped at the current price session).
    ref = _batch_reference_date(last_dates.values(), now_et)
    stale = [{"ticker": t, "last_bar": last_dates[t].isoformat()}
             for t in all_tickers
             if t in frames
             and _sessions_behind_exceeds_roster_limit(last_dates.get(t), ref)]
    stale_set = {row["ticker"] for row in stale}

    # Pass 2: score the names that have a current-enough bar.
    results = []
    unscored: list[str] = []
    for ticker in all_tickers:
        if ticker not in frames or ticker in stale_set:
            continue
        try:
            result = _quick_score(ticker, frames[ticker])
            if result:
                result["Sector"] = ticker_sector[ticker]
                results.append(result)
            else:
                unscored.append(ticker)
        except Exception:
            unread_set.add(ticker)
            continue

    unread = [t for t in all_tickers if t in unread_set]
    attrs = dict(requested=len(all_tickers), requested_tickers=list(all_tickers),
                 unread=unread, unscored=unscored, stale=stale)

    if not results:
        return _with_read_attrs(pd.DataFrame(), **attrs)

    out = (
        pd.DataFrame(results)
        .sort_values("Score", ascending=False)
        .reset_index(drop=True)
    )
    out.insert(0, "Rank", range(1, len(out) + 1))
    return _with_read_attrs(out, **attrs)


class MoversSessionGap(RuntimeError):
    """The movers scan could not read a one-session day move because Yahoo's history has a
    session missing (IndexDayChangeSiblings): every name measured, or most of them, has two last
    closes that are not adjacent NYSE sessions. A `RuntimeError`, so the app's cache layer
    treats it exactly like a failed download (the lane reads "not checked", never "no movers",
    and the short cache retries it). `str(e)` names the missing day(s) and the count."""


def _last_bar_date(df: pd.DataFrame):
    """ET session date of a frame's last bar; None when it cannot be read.

    Dates only (the index may be tz-aware or naive, and different tickers may
    carry different times of day), so the stale check compares sessions, not
    instants. A tz-aware label is read in ET (`index_bar.bar_session`), so a
    UTC-labelled bar never lands on the wrong calendar day."""
    try:
        return index_bar.bar_session(df.index[-1])
    except Exception:
        return None


def _batch_reference_date(last_dates, now_et):
    """The session a batch's last bars are compared with: the newest last-bar
    date across the names that returned a frame, CAPPED at the current price
    session (`session_label.price_move_session(now_et)[1]`: today once the
    session has opened, else the last trading day before today). The cap stops
    one later-dated name (a KRX next-day bar, a pre-open phantom row) from
    making every other name look behind. None when no date is known. Shared by
    `scan_sectors` and `scan_movers_checked` so the two stale rules agree."""
    from stock_analyzer import session_label
    known = [d for d in last_dates if d is not None]
    if not known:
        return None
    cap = session_label.price_move_session(now_et)[1]
    if cap is None:
        return max(known)
    return min(max(known), cap)


def _sessions_behind_exceeds_roster_limit(last_bar, ref) -> bool:
    """True when `last_bar` is earlier than `ref` by MORE than
    `ROSTER_STALE_MAX_SESSIONS` NYSE sessions. `data.trading_sessions_between`
    counts the half-open span (last_bar, ref], so exactly N sessions behind
    gives N and is kept; N + 1 is stale. A later-or-equal or unknown date is
    never stale."""
    from stock_analyzer import data
    if last_bar is None or ref is None or last_bar >= ref:
        return False
    return data.trading_sessions_between(last_bar, ref) > ROSTER_STALE_MAX_SESSIONS


def scan_movers_checked(tickers: list[str], min_day_gain_pct: float = MOVER_MIN_DAY_GAIN_PCT,
                        period: str = "3mo", *, now_et=None) -> pd.DataFrame:
    """
    Scan a broad ticker list for today's biggest 1-day GAINERS, and RAISE when
    the scan could not read prices (ScanMoversEmptyCached, 2026-11-22).

    Distinct from scan_sectors (which ranks by composite momentum score across
    the curated universe). This is the discovery net: it ranks by today's
    single-day % change so a fresh breakout in an untracked name surfaces.

    Returns a DataFrame ranked by "Day Change %" descending, filtered to
    gainers >= min_day_gain_pct. Columns mirror scan_sectors output (so the
    composite-gate + sizing code can treat the rows uniformly) PLUS a
    "Day Change %" column. Sector is tagged "Mover" since these come from the
    discovery universe, not a sector bucket.

    Two different empties, kept apart on purpose:
      * an empty DataFrame (no raise) = prices were read and no ticker cleared
        the gain bar (a quiet day), or the ticker list was empty;
      * RuntimeError = `yf.download` raised, returned nothing, or no requested
        ticker has a current bar (nothing could be checked); `MoversSessionGap`
        (a RuntimeError) = the day moves were not one session (SESSION-GAP RULE).
    A cache wrapper that lets the RuntimeError propagate never stores a
    failure; `scan_movers` below is the best-effort wrapper that swallows it.

    NAMES WHAT IT DID NOT READ (MoversPartial / ScanDropUnnamed /
    LivenessMissesDelisted leg 2, batch 2 C1). The ranked frame AND the
    quiet-day empty frame carry `DataFrame.attrs` (the `if not tickers` empty
    and the raises do not):
      * `requested` - how many tickers were asked for;
      * `read`      - tickers with a current bar (non-empty and not stale) whose
                      last two closes are not a session gap;
      * `unread`    - requested tickers whose price slice was missing, empty or
                      raised, in request order;
      * `stale`     - tickers whose last bar is from an earlier session than the
                      reference session, in request order;
      * `gapped`    - tickers whose last two valid closes are not adjacent NYSE
                      sessions, in request order (SESSION-GAP RULE);
      * `gap_missing` - the sorted ISO dates of the sessions those names lack.
    requested = read + len(unread) + len(stale) + len(gapped).

    SESSION-GAP RULE (IndexDayChangeSiblings, owner 2026-12-23). A day move is
    ONE NYSE session (`index_move.ticker_day_move`). When Yahoo drops a session
    (12-22 was missing market-wide on 2026-12-23), a name's last two closes are
    days apart and their change is a multi-day move, not today's: a two-session
    +6% would read as a "breakout today" and a real one-day gainer after a down
    day would be missed. A plain US symbol whose last two valid bars are not
    adjacent sessions is never a mover candidate and is counted `gapped`, not
    `read`. A foreign symbol keeps the two-bar read (its own calendar). When
    `scan_coverage.movers_gap_outage` says the gaps are an outage (nothing was
    measured, or more than `SCAN_UNREAD_OUTAGE_FRAC` of the names checked are
    gapped) the scan RAISES `MoversSessionGap` naming the day(s), so the lane reads
    "not checked" and never "checked, quiet day" while most of the list was not
    measured. `scan_coverage.movers_gap_outage` owns the decision.

    STALE-BAR RULE (owner-approved): a name whose last bar is not from the
    latest session is never a mover candidate, so a delisted or halted name's
    final-day move cannot read as today's mover. The reference session is
    relative to the batch (the newest last-bar date across every ticker that
    returned a frame), NOT a bare clock: a calendar rule would make every name
    stale for the minutes after the open, before Yahoo creates today's bar, and
    the lane would then read as "no movers", a failed read reading as clean. If
    every name's last bar is yesterday's (Yahoo lag) nothing is stale.

    The batch-newest date is CAPPED at the current session
    (`session_label.price_move_session(now_et)[1]`: today once the session has
    opened, else the last trading day before today). One name with a later bar
    (a KRX name whose next-day bar exists from ~19:00 ET, or a Yahoo
    pre-open/phantom row) must not make every other name stale, which would
    read as a clean "no movers". A name dated after the cap is not stale and its
    move still counts. `now_et` defaults to `market_time.now_et()`; tests pass
    it. Last-bar dates come from the Close column's valid rows, so a NaN Volume
    on the last row does not make a current mover read as stale.
    """
    from stock_analyzer import index_move, market_time, scan_coverage
    if now_et is None:
        now_et = market_time.now_et()
    # Order-preserving de-dup: a repeated ticker must not repeat in stale /
    # unread, so requested = read + unread + stale + gapped holds.
    tickers = list(dict.fromkeys(
        str(t).upper().strip() for t in (tickers or []) if str(t).strip()))
    if not tickers:
        return pd.DataFrame()

    try:
        raw = yf_watch.watched("scanner_movers", yf.download)(
            tickers, period=period,
            auto_adjust=True, progress=False, threads=True,
        )
    except Exception as e:
        raise RuntimeError(f"movers price download failed: {type(e).__name__}: {e}") from e

    if raw is None or raw.empty:
        raise RuntimeError("movers price download returned no data")

    # Pass 1: slice every ticker's frame; name the ones that could not be read.
    frames: dict[str, pd.DataFrame] = {}
    unread: list[str] = []
    for ticker in tickers:
        try:
            # yfinance 1.x returns (Price, Ticker) MultiIndex columns even for a
            # one-element list, so read the ticker's slice whenever the columns
            # are a MultiIndex; flat columns only for a single ticker.
            if isinstance(raw.columns, pd.MultiIndex):
                df = raw.xs(ticker, axis=1, level=1)
            elif len(tickers) == 1:
                df = raw
            else:
                unread.append(ticker)
                continue
            # Keep rows where Close is valid (not an all-column dropna): a NaN
            # Volume on the last row must not move the last-bar date back.
            # `ticker_day_move` and `_quick_score` already drop NaN closes.
            df = df[df["Close"].notna()]
            if df.empty:
                unread.append(ticker)
                continue
            frames[ticker] = df
        except Exception:
            unread.append(ticker)
            continue

    # Stale = last bar earlier than the batch-newest last bar, capped at the
    # current session so one later-dated name cannot make the rest stale.
    last_dates = {t: _last_bar_date(df) for t, df in frames.items()}
    latest = _batch_reference_date(last_dates.values(), now_et)
    stale = [t for t in tickers
             if t in frames and latest is not None
             and last_dates[t] is not None and last_dates[t] < latest]
    stale_set = set(stale)
    checked = len(frames) - len(stale)      # names that reach the day-move check
    today = now_et.date()

    # Pass 2: movers among the tickers with a current bar. The day move must be ONE
    # session (SESSION-GAP RULE): a gapped name is no candidate and is not "read".
    results = []
    errored: set[str] = set()
    gapped: list[str] = []
    gap_days: set = set()
    measured = 0
    for ticker in tickers:
        if ticker not in frames or ticker in stale_set:
            continue
        df = frames[ticker]
        try:
            mv = index_move.ticker_day_move(ticker, df.index, df["Close"].values, today=today)
        except Exception:
            errored.add(ticker)             # an error counts unread, never read
            continue
        if mv["state"] == "gap":
            gapped.append(ticker)
            gap_days.update(mv["missing"])
            continue
        if mv["state"] != "ok":
            continue
        measured += 1
        try:
            day_chg = mv["pct"]
            if day_chg < min_day_gain_pct:
                continue
            scored = _quick_score(ticker, df)
            if not scored:
                continue
            scored["Sector"]       = "Mover"
            scored["Day Change %"] = round(day_chg, 1)
            results.append(scored)
        except Exception:
            continue

    unread_set = set(unread) | errored
    unread = [t for t in tickers if t in unread_set]
    read = checked - len(gapped) - len(errored)

    if gapped and scan_coverage.movers_gap_outage(checked, measured, len(gapped)):
        days = sorted(gap_days)
        what = (f"Yahoo has no close for {index_move.fmt_days(days)}" if days
                else "the last two closes are not consecutive sessions")
        raise MoversSessionGap(f"{what} on {len(gapped)} of {checked} discovery names")

    if read == 0:
        raise RuntimeError("movers scan read no price frame for any ticker")

    attrs = dict(requested=len(tickers), read=read, unread=unread, stale=stale,
                 gapped=gapped, gap_missing=[d.isoformat() for d in sorted(gap_days)])

    if not results:
        return _with_read_attrs(pd.DataFrame(), **attrs)

    out = (
        pd.DataFrame(results)
        .sort_values("Day Change %", ascending=False)
        .reset_index(drop=True)
    )
    out.insert(0, "Rank", range(1, len(out) + 1))
    return _with_read_attrs(out, **attrs)


def scan_movers(tickers: list[str], min_day_gain_pct: float = MOVER_MIN_DAY_GAIN_PCT,
                period: str = "3mo") -> pd.DataFrame:
    """
    Scan a broad ticker list for today's biggest 1-day GAINERS.

    Best-effort wrapper over `scan_movers_checked` (see it for the ranking and
    column contract).

    Empty DataFrame on any failure — discovery is best-effort, never blocks
    the rest of the brief. A caller that must tell "failed" from "no movers
    today" (the app's cache layer) uses `scan_movers_checked` instead.
    """
    try:
        return scan_movers_checked(tickers, min_day_gain_pct=min_day_gain_pct, period=period)
    except Exception:
        return pd.DataFrame()

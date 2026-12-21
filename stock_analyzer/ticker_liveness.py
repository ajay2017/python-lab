"""
Weekly ticker-liveness sweep for hand-maintained reference rosters.

AWARENESS / CHORE ONLY.  Never gates a recommendation, never suppresses a
pick, never changes a score.  Answers exactly one question: which tickers in
the curated rosters (DB-backed via Supabase `reference_tables`, keys
'sector_universe', 'discovery_universe', 'sector_candidates' — App Settings,
docs/plans/app-settings.md; the module-level dicts these used to be are
deleted as of Commit 3) have stopped trading since the last human curation
pass?

Runs from the Saturday maintenance cron lane (cron_runner._run_maintenance).
Requires no database access — intentionally placed before the DB sub-jobs so
a Supabase outage cannot starve the roster-rot check.

Offline contract (enforced by check_antipatterns.py):
  None         — the batch download raised; sweep could not run at all.
  "inconclusive" result — batch ran but health below threshold; provider
                 degraded.  This is a RESULT, not an absence; callers must
                 branch on ``is None`` separately from
                 ``result.get("status") == "inconclusive"``.
  "ok" result  — batch healthy; suspects escalated through multi-source layer.

Escalation is ONE ``fetch_dated(suspects)`` call (not N sequential calls from
sweep), bounded by _SWEEP_ESCALATION_CAP_SEC. It returns each suspect's last
price AND the date that price describes (batch 2 C2d, LivenessMissesDelisted):
a name whose last price is dated more than ROSTER_STALE_MAX_SESSIONS trading
sessions before the current price session is dead, because a delisted name can
keep a stale quote (ROKU 2026-11). Verdicts:
  alive        — dated within N sessions (or newer).
  dead         — no price from any source, or dated more than N sessions back
                 (the entry carries ``last_price_date``).
  unconfirmed  — a price with no date, or the check itself could not run (the
                 layer returned None / raised / hit the cap / a per-name read
                 failed). Kept in the roster with NO dead call, and the email
                 says so. A `None` result is uncertain, never a clean read; an
                 empty-dict `{}` result means no provider returned anything for
                 any suspect (all dead). These two must never be confused.

Never uses ``.get(...) or []`` / ``or {}`` patterns — the offline signal must
not be collapsed at any read site here.
"""
from __future__ import annotations

import math
from datetime import date, datetime

import pandas as pd

from stock_analyzer import market_time, yf_watch
from stock_analyzer.constants import (
    ROSTER_STALE_MAX_SESSIONS,
    TICKER_LIVENESS_MIN_BATCH_HEALTH_PCT,
)

# Wall-clock cap (seconds) on the whole batch screen. OPERATIONAL knob, kept
# module-local rather than in constants.py on the same precedent as
# system_health.py's recency windows — it is not investment policy.
#
# Why it matters here specifically: this sweep is sub-job ⓪, so it runs BEFORE
# the analyst/vol backfills. yfinance exposes no request-level timeout, so a
# TCP-level hang would block until Railway's ~15-min job kill — which kills the
# PROCESS, meaning no heartbeat row and no _notify_failure email either. The
# lane would die silently and starve ① and ② with it. Bounding here is the fix;
# reordering is not, because ⓪ must precede ①'s DB-outage early return.
#
# 180s is deliberately generous against a ~230-ticker batched download (observed
# ~20s) — this is a hang guard, not a latency budget. Distinct from
# DATA_YF_REQUEST_TIMEOUT_SEC (20), which caps ONE bundle request; this caps a
# whole threaded batch.
_SWEEP_WALL_CLOCK_CAP_SEC = 180

# Wall-clock cap (seconds) on the SEPARATE suspect-escalation phase below.
# OPERATIONAL knob, module-local on the same precedent as
# _SWEEP_WALL_CLOCK_CAP_SEC and system_health.py's recency windows — not
# investment policy, kept out of constants.py by deliberate user decision
# (a separate constant, not shared with the batch-download cap above).
#
# The escalation call is a per-ticker chain: _default_fetch_dated() asks Finnhub
# for each suspect (keeping the quote's timestamp `t`), then Yahoo's
# `yf.Ticker(t).history(period="1mo")` for the suspects Finnhub did not price
# (deliberately NOT a new yf.download site: the YfBatchDropsTicker measurement
# population is pre-registered). Each request is capped at its client's own
# timeout, but nothing bounds the LOOP as a whole, so a batch of ~23 suspects
# (the realistic worst case at the health floor) could still run for minutes.
# This cap wraps the single fetch_dated(suspects) call so that worst case
# degrades to "every suspect unconfirmed this week" (emailed, no dead call)
# instead of a Railway job-kill (which would also lose the heartbeat row and
# failure email — see the module docstring).
_SWEEP_ESCALATION_CAP_SEC = 180

# The per-name Yahoo history window and its approximate length in trading
# sessions. OPERATIONAL plumbing, not policy. The window must stay well above
# ROSTER_STALE_MAX_SESSIONS (pinned in tests/test_liveness_dated.py): a name
# halted within N sessions needs a non-empty history to be dated.
_HISTORY_PERIOD = "1mo"
_HISTORY_WINDOW_SESSIONS = 21


def _finnhub_as_of(t) -> "date | None":
    """The America/New_York calendar date of a Finnhub quote timestamp `t`
    (UTC epoch seconds). None when `t` is missing, 0 or unreadable. The ET date,
    not the UTC one: a Friday 20:00 ET print is Saturday 01:00 UTC and must read
    Friday."""
    try:
        sec = float(t)
        if not math.isfinite(sec) or sec <= 0:
            return None
        return datetime.fromtimestamp(sec, tz=market_time.ET).date()
    except Exception:
        return None


def _history_last_valid(df) -> "tuple[float | None, date | None]":
    """(close, ET date) of the last row of a yfinance history frame that has a
    valid Close; (None, None) when the frame is empty or has no valid Close."""
    if df is None or "Close" not in df.columns:
        return None, None
    close = df["Close"].dropna()
    if close.shape[0] == 0:
        return None, None
    price = float(close.iloc[-1])
    idx = pd.Timestamp(close.index[-1])
    if idx.tzinfo is not None:
        idx = idx.tz_convert(market_time.ET)
    return price, idx.date()


def _default_fetch_dated(tickers: "list[str]", quote_fn=None, history_fn=None):
    """Default escalation read: ``{ticker: {"price", "as_of", "source"}}``, or
    None when every leg raised for every suspect (nothing could be checked).

    Leg 1 — Finnhub per suspect (`data.fetch_finnhub_quote_or_none`): price =
    `c` (> 0), as_of = the ET date of `t`. When `t` is missing or 0, Yahoo's
    history dates it: a valid last bar supplies price AND date (source
    "yahoo"); an empty or raised read leaves Finnhub's `c` with as_of None
    (unconfirmed, never dead).
    Leg 2 — for suspects Finnhub did not price, Yahoo
    ``yf.Ticker(t).history(period="1mo")``: price = the last valid Close,
    as_of = that bar's date. An empty frame is "no price" (price None); a RAISED
    read is recorded as ``"error": True`` so the sweep keeps that name
    unconfirmed instead of calling it dead.

    `quote_fn` / `history_fn` are DI seams for tests."""
    if quote_fn is None:
        from stock_analyzer.data import fetch_finnhub_quote_or_none as quote_fn
    if history_fn is None:
        import yfinance as yf

        def history_fn(t: str):
            # Window coupling: this history (~_HISTORY_WINDOW_SESSIONS sessions)
            # must stay well above ROSTER_STALE_MAX_SESSIONS. If N is ever
            # raised near 20, widen this window, or a name halted within N
            # sessions gets an EMPTY history and reads dead.
            return yf.Ticker(t).history(period=_HISTORY_PERIOD)

    out: dict[str, dict] = {}
    for t in tickers:
        try:
            q = quote_fn(t)
        except Exception:
            q = None
        c = q.get("c") if isinstance(q, dict) else None
        try:
            c = float(c) if c is not None else None
        except (TypeError, ValueError):
            c = None
        if c is not None and math.isfinite(c) and c > 0:
            fh_as_of = _finnhub_as_of(q.get("t"))
            if fh_as_of is not None:
                out[t] = {"price": c, "as_of": fh_as_of, "source": "finnhub"}
                continue
            # Finnhub priced it but gave no date: ask Yahoo for the DATE only.
            # A valid last bar supplies price AND date together (one consistent
            # bar, source "yahoo"). An empty or raised read leaves Finnhub's
            # price undated (-> unconfirmed): Finnhub HAD a price, so Yahoo's
            # silence must never turn it dead.
            try:
                y_price, y_as_of = _history_last_valid(history_fn(t))
            except Exception:
                y_price, y_as_of = None, None
            if y_price is not None and y_price > 0 and y_as_of is not None:
                out[t] = {"price": y_price, "as_of": y_as_of, "source": "yahoo"}
            else:
                out[t] = {"price": c, "as_of": None, "source": "finnhub"}
            continue
        try:
            price, as_of = _history_last_valid(history_fn(t))
            out[t] = {"price": price, "as_of": as_of, "source": "yahoo"}
        except Exception:
            out[t] = {"price": None, "as_of": None, "source": "yahoo",
                      "error": True}
    if out and all(e.get("error") for e in out.values()):
        return None
    return out


def classify_suspect(entry, ref: "date | None",
                     max_sessions: int = ROSTER_STALE_MAX_SESSIONS) -> dict:
    """Verdict for ONE suspect. Pure: no I/O.

    Returns ``{"verdict": "alive" | "dead" | "unconfirmed",
    "last_price_date": ISO str | None, "reason": str | None}``.

    `entry` is the suspect's ``fetch_dated`` value (None when the layer had no
    entry for it at all), `ref` the current price session
    (`session_label.price_move_session(now)[1]`).
    alive: dated on/after `ref`, or within `max_sessions` trading sessions of it
    (exactly N behind is alive; N+1 is dead).
    dead: no price, or dated more than `max_sessions` back.
    unconfirmed: a price with no usable date, a failed per-name read, a
    malformed payload, or no `ref` to compare against."""
    from stock_analyzer.data import trading_sessions_between

    if entry is None:
        return {"verdict": "dead", "last_price_date": None, "reason": None}
    if not isinstance(entry, dict) or entry.get("error"):
        return {"verdict": "unconfirmed", "last_price_date": None,
                "reason": "couldn't check"}
    price = entry.get("price")
    if price is None:
        return {"verdict": "dead", "last_price_date": None, "reason": None}
    try:
        _p = float(price)
        has_price = math.isfinite(_p) and _p > 0
    except (TypeError, ValueError):
        return {"verdict": "unconfirmed", "last_price_date": None,
                "reason": "couldn't check"}
    if not has_price:
        return {"verdict": "dead", "last_price_date": None, "reason": None}
    as_of = entry.get("as_of")
    if isinstance(as_of, datetime):
        as_of = as_of.date()
    if not isinstance(as_of, date):
        return {"verdict": "unconfirmed", "last_price_date": None,
                "reason": "couldn't date its last price"}
    if ref is None:
        return {"verdict": "unconfirmed", "last_price_date": as_of.isoformat(),
                "reason": "couldn't date the current price session"}
    if as_of >= ref or trading_sessions_between(as_of, ref) <= max_sessions:
        return {"verdict": "alive", "last_price_date": as_of.isoformat(),
                "reason": None}
    return {"verdict": "dead", "last_price_date": as_of.isoformat(),
            "reason": None}


def sweep(
    sector_universe: "dict",
    discovery_universe: "dict",
    sector_candidates: "dict",
    fetch_batch=None, fetch_dated=None, now_et=None,
) -> dict | None:
    """Check all curated reference rosters for delisted / unknown tickers.

    Parameters
    ----------
    sector_universe / discovery_universe / sector_candidates : dict
        App Settings (docs/plans/app-settings.md) — the resolved
        `sector_universe` / `discovery_universe` / `sector_candidates`
        payloads, threaded in by the caller (via
        `stock_analyzer.reference_data.resolve_universe`) so this function
        stays pure/testable. REQUIRED, no default — Commit 3 deleted the
        module-level `scanner.SECTOR_UNIVERSE` /
        `discovery_universe.DISCOVERY_UNIVERSE` / `portfolio._SECTOR_CANDIDATES`
        dicts these used to fall back to. The real caller
        (`cron_runner._run_maintenance`) must pass an explicit `{}` for any
        roster whose resolution failed — this sweep then honestly treats
        that roster as contributing zero names for this run. This is a
        CHORE/awareness check, not a decision path, so a partially-
        unavailable roster degrades the sweep's coverage for this run rather
        than aborting it outright (unlike scan_sectors/
        diversifying_candidate_pool, which are on a real decision path and
        must not run partially blind).
    fetch_batch : callable | None
        DI seam for tests.  Signature: ``(tickers: list[str]) -> pd.DataFrame``.
        Default: ``yf.download(tickers, period="5d", auto_adjust=True,
        progress=False, threads=True)``.
    fetch_dated : callable | None
        DI seam for tests.  Signature:
        ``(tickers: list[str]) -> dict[str, dict] | None`` where each value is
        ``{"price": float | None, "as_of": date | None,
        "source": "finnhub" | "yahoo"}`` (plus an optional ``"error": True``
        for a failed per-name read), and None means every leg raised.
        Default: ``_default_fetch_dated`` (Finnhub per suspect, then Yahoo
        ``Ticker.history`` for the rest).
    now_et : datetime | None
        DI seam for tests: the clock the current price session is taken from.
        Default: ``market_time.now_et()``.

    Returns
    -------
    dict | None
        ``None``
            The batch download raised — sweep could not run at all.
            Offline sentinel; callers branch on ``is None``.
        ``{"status": "inconclusive", "health_pct": float, "dead": [],
           "unconfirmed": [], "suspects_n": int, "roster_n": int}``
            Batch health STRICTLY below ``TICKER_LIVENESS_MIN_BATCH_HEALTH_PCT``.
            The threshold itself is CONCLUSIVE (``health_pct == threshold`` →
            "ok"); only ``<`` is inconclusive.
            Provider likely rate-limited; every verdict would be noise.
        ``{"status": "ok", "health_pct": float, "dead": list,
           "unconfirmed": list, "suspects_n": int, "roster_n": int}``
            Batch healthy; suspects escalated via ONE ``fetch_dated(suspects)``
            call, bounded by ``_SWEEP_ESCALATION_CAP_SEC``.
            ``dead``: ``{"ticker", "rosters", "last_price_date"}`` — no price
            from any source (``last_price_date`` None), or a last price dated
            more than ``ROSTER_STALE_MAX_SESSIONS`` sessions behind the current
            price session (ISO date).
            ``unconfirmed``: ``{"ticker", "rosters", "reason"}`` — kept in the
            roster with no dead call: a price with no date, or the check could
            not run (layer None / raised / over the cap — every suspect).
            An empty-dict ``{}`` result means no provider returned anything for
            any suspect (all dead); a ``None`` is uncertain (all
            unconfirmed) — these two are never confused.
    """
    # ── Defaults ──────────────────────────────────────────────────────────────
    if fetch_batch is None:
        import yfinance as yf

        def fetch_batch(tickers: list[str]) -> pd.DataFrame:
            return yf_watch.watched("ticker_liveness", yf.download)(
                tickers,
                period="5d",
                auto_adjust=True,
                progress=False,
                threads=True,
            )

    if fetch_dated is None:
        fetch_dated = _default_fetch_dated

    # ── Build roster with per-ticker membership ───────────────────────────────
    membership: dict[str, set[str]] = {}
    for tk in (
        t.upper().strip()
        for bucket in sector_universe.values()
        for t in bucket
    ):
        membership.setdefault(tk, set()).add("scanner.py SECTOR_UNIVERSE")
    for tk in (
        t.upper().strip()
        for bucket in discovery_universe.values()
        for t in bucket
    ):
        membership.setdefault(tk, set()).add("discovery_universe.py DISCOVERY_UNIVERSE")
    for tk in (
        t.upper().strip()
        for bucket in sector_candidates.values()
        for t in bucket
    ):
        membership.setdefault(tk, set()).add("portfolio.py _SECTOR_CANDIDATES")

    roster = sorted(membership)
    roster_n = len(roster)

    # ── Batch download ─────────────────────────────────────────────────────────
    # A raised exception here is the ONLY path that returns None (offline
    # sentinel).  "inconclusive" is a result, not an absence.
    # Bounded by a wall-clock cap so a TCP-level hang degrades to the offline
    # sentinel (a chore email) instead of killing the whole lane. Reuses the
    # provider layer's helper, which ABANDONS the worker on breach
    # (shutdown(wait=False)) — a plain `with ThreadPoolExecutor(...)` would
    # block on the hung thread at __exit__ and defeat the timeout entirely.
    try:
        from stock_analyzer.providers.yfinance_provider import _call_with_timeout
        df = _call_with_timeout(fetch_batch, (roster,), {},
                                _SWEEP_WALL_CLOCK_CAP_SEC)
    except Exception:
        return None

    # ── Extract Close column ──────────────────────────────────────────────────
    # yf.download(list_of_tickers, ...) → MultiIndex(field, ticker) columns.
    # df["Close"] yields a DataFrame with tickers as columns.
    # Defensive fallback for the single-ticker edge case (should never happen
    # with ~230 tickers, but keeps the function honest).
    try:
        if isinstance(df.columns, pd.MultiIndex):
            close_df = df["Close"]
        elif "Close" in df.columns:
            # Single-ticker fallback
            close_df = (
                df[["Close"]].rename(columns={"Close": roster[0]})
                if roster
                else pd.DataFrame()
            )
        else:
            close_df = pd.DataFrame()
    except (KeyError, TypeError):
        close_df = pd.DataFrame()

    suspects = [
        t
        for t in roster
        if t not in close_df.columns or close_df[t].dropna().shape[0] == 0
    ]
    suspects_n = len(suspects)
    health_pct = (
        (roster_n - suspects_n) / roster_n * 100.0 if roster_n else 0.0
    )

    # ── Batch-health gate ──────────────────────────────────────────────────────
    # health_pct == TICKER_LIVENESS_MIN_BATCH_HEALTH_PCT is CONCLUSIVE; only
    # strictly below is inconclusive.  Asserted exactly in tests — the
    # 2026-08-04 Critical was an off-by-one of this exact shape, so state the
    # comparison rather than the ambiguous words "inclusive"/"exclusive".
    if health_pct < TICKER_LIVENESS_MIN_BATCH_HEALTH_PCT:
        return {
            "status":     "inconclusive",
            "health_pct": health_pct,
            "dead":       [],
            "unconfirmed": [],
            "suspects_n": suspects_n,
            "roster_n":   roster_n,
        }

    # ── Escalate suspects: last price AND its date ────────────────────────────
    # Expect 0-3 suspects in a healthy run, though the health floor can admit
    # ~10% of the roster (~23 names). ONE fetch_dated(suspects) call, bounded by
    # _SWEEP_ESCALATION_CAP_SEC so the per-ticker loops can't hang the lane
    # (see the constant's comment above).
    #
    # A miss across all providers IS the semantic "unknown symbol" — we do NOT
    # parse Yahoo's 404 (yfinance swallows it; hitting quoteSummary directly
    # depends on an unofficial crumb-gated endpoint, explicitly rejected). A
    # price alone is NOT proof of life, though: a delisted name can keep a
    # stale quote, so the price must be recent (classify_suspect).
    #
    # `prices is None` (whole layer offline / every leg raised, OR this call
    # breached the wall-clock cap) means NO dead call for the WHOLE batch, and —
    # since 2026-12-20 — is reported: every suspect lands in `unconfirmed`, the
    # email says "kept, no dead call", and the run no longer reads
    # clean. A false "dead" costs a live name deleted from the roster; a missed
    # dead costs one week. `prices == {}` is DIFFERENT: no provider returned
    # anything for any suspect, i.e. every suspect IS dead.
    # These two must never be collapsed — hence the `is not None` check below,
    # not a truthiness check.
    dead: list[dict] = []
    unconfirmed: list[dict] = []
    if suspects:
        try:
            from stock_analyzer.providers.yfinance_provider import _call_with_timeout
            prices = _call_with_timeout(
                fetch_dated, (suspects,), {}, _SWEEP_ESCALATION_CAP_SEC
            )
        except Exception:
            # Layer offline, or the wall-clock cap breached (TimeoutError) —
            # uncertain for every suspect this run.
            prices = None
        if prices is not None and not isinstance(prices, dict):
            prices = None   # a malformed whole payload is "couldn't check"

        # The current price session: the date a live quote describes right now
        # (today once the session has begun, else the last trading day).
        from stock_analyzer.session_label import price_move_session
        ref = price_move_session(
            now_et if now_et is not None else market_time.now_et()
        )[1]

        for t in suspects:
            rosters = sorted(membership.get(t, set()))
            if prices is None:
                unconfirmed.append({"ticker": t, "rosters": rosters,
                                    "reason": "couldn't check"})
                continue
            # A malformed payload for ONE suspect (e.g. a non-dict value) is
            # classified on its own ("couldn't check"); it never aborts the
            # OTHERS.
            try:
                v = classify_suspect(prices.get(t), ref)
            except Exception:
                v = {"verdict": "unconfirmed", "last_price_date": None,
                     "reason": "couldn't check"}
            if v["verdict"] == "dead":
                dead.append({"ticker": t, "rosters": rosters,
                             "last_price_date": v["last_price_date"]})
            elif v["verdict"] == "unconfirmed":
                unconfirmed.append({"ticker": t, "rosters": rosters,
                                    "reason": v["reason"]})

    return {
        "status":      "ok",
        "health_pct":  health_pct,
        "dead":        dead,
        "unconfirmed": unconfirmed,
        "suspects_n":  suspects_n,
        "roster_n":    roster_n,
    }

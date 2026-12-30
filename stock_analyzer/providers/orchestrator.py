"""
Failover orchestrator + price cross-check across the configured provider chain.

`data.py` delegates here ONLY when `constants.DATA_MULTISOURCE_ENABLED` is True;
when it's False, data.py calls the single yfinance provider directly so
behaviour is byte-for-byte the pre-provider code. See memory
`project_second_data_source` for the converged design.

Two mechanisms:
  • FAILOVER — try providers in `DATA_PROVIDER_ORDER` (the first being primary),
    skipping any that aren't configured or don't advertise the capability, until
    one returns a usable result. live_prices is GAP-FILL failover (primary fills
    most tickers; later providers fill only the ones still missing).
  • CROSS-CHECK — `crosscheck_price()` validates the live-price primary against
    the next INDEPENDENT source: prev_close strict (DATA_XCHECK_PREVCLOSE_TOL_PCT)
    + live price loose (DATA_XCHECK_LIVE_TOL_PCT). Invoked deliberately by callers
    (not auto-run on the 60s strip), so it doesn't burn keyed free-tier quota or
    add latency to every refresh.

NOTE: this module must NOT be imported by providers/__init__.py — it imports the
registry FROM __init__, so importing it there would create a cycle.
"""

import math

import pandas as pd

from stock_analyzer import constants as C
from stock_analyzer import api_health as _ah
from stock_analyzer import earnings_date as _earnings_date
from stock_analyzer.providers import PROVIDER_REGISTRY
from stock_analyzer.providers.base import (
    ProviderUnavailable,
    CAP_LIVE_PRICE, CAP_HISTORY, CAP_BUNDLE, CAP_INDICES, CAP_RISK_FREE,
)

_chain_cache: dict[tuple, list] = {}


def _chain_for(order: list) -> list:
    """Configured providers for a given order list (key present), cached per
    order. Construction reads keys from secrets/env, so the cache is rebuilt only
    on reset() (or a process restart, e.g. a Streamlit reboot after a secrets
    change)."""
    key = tuple(order)
    if key not in _chain_cache:
        out = []
        for name in order:
            cls = PROVIDER_REGISTRY.get(name)
            if cls is None:
                continue
            try:
                prov = cls()
            except Exception:
                continue
            if prov.is_configured():
                out.append(prov)
        _chain_cache[key] = out
    return _chain_cache[key]


def chain() -> list:
    """General failover chain (history / bundle / indices / risk-free)."""
    return _chain_for(C.DATA_PROVIDER_ORDER)


def reset() -> None:
    """Drop all cached chains (call after a secrets/config change)."""
    _chain_cache.clear()


def _providers_for(capability: str) -> list:
    capable = [p for p in chain() if p.supports(capability)]
    # Circuit-breaker (rate-limit-resilience Phase 2): skip providers actively
    # tripped on 429s so we don't re-hammer them ticker-after-ticker (the FMP
    # quota-exhaustion amplifier). If that would leave NO provider (all cooled),
    # fall through to the full capable list — degrade to a live attempt + the
    # caller's cache fallback rather than ever hard-blocking. Auto-recovers when
    # PROVIDER_RL_COOLDOWN_SEC elapses.
    # NB: p.name must equal the api_health source key the provider records under
    # (yahoo_finance / finnhub / fmp) for the cooldown lookup to match.
    live = [p for p in capable
            if not _ah.in_cooldown(p.name, C.PROVIDER_RL_COOLDOWN_SEC)]
    live = _apply_fmp_soft_cap(live)
    return live if live else capable


def _apply_fmp_soft_cap(live: list) -> list:
    """Soft-cap: suppress FMP for the rest of the day when the daily quota is at
    or above the threshold. Count is cached in api_health (5-min TTL) — not a
    per-call DB hit. Only checks when FMP is in `live`. Shared by
    _providers_for and the profile-only .info backfill in get_bundle. (Since
    2026-10-27 FMP is not in DATA_PROVIDER_ORDER, so _providers_for reaches this
    only if that order is reverted.)"""
    if any(p.name == "fmp" for p in live):
        _daily = _ah.get_fmp_daily_quota()
        if _daily is not None and _daily >= C.FMP_DAILY_SOFT_CAP:
            live = [p for p in live if p.name != "fmp"]
            _ah.record("fmp", "quota",
                       f"daily soft-cap reached: {_daily}/{C.FMP_DAILY_CALL_CAP}")
    return live


# ── Single-result failover (history / bundle / indices / risk-free) ──────────
def _failover_single(capability: str, method: str, *args, **kwargs):
    """Try each capable provider in order; return the first non-empty result.
    Re-raises the last error if every provider fails (preserves the old
    single-source contract where the caller handles the exception)."""
    last_exc: Exception | None = None
    for prov in _providers_for(capability):
        try:
            result = getattr(prov, method)(*args, **kwargs)
        except ProviderUnavailable as exc:
            last_exc = exc
            continue
        except NotImplementedError:
            # base.py's own contract: a capable provider never has an
            # unimplemented method called on it, so this is a real
            # programming-error regression, not a data hiccup — must not be
            # masked as "try the next provider."
            raise
        except Exception as exc:
            last_exc = exc
            continue
        # Treat None / empty frame / empty container as "no data → try next".
        if result is None:
            continue
        if isinstance(result, pd.DataFrame) and result.empty:
            continue
        if isinstance(result, (list, dict)) and len(result) == 0:
            continue
        # Reject a price frame whose Close is entirely non-positive / NaN — that's
        # unusable garbage (not real prices), and accepting it would let failover
        # STOP on a structurally-valid-but-signal-empty payload instead of trying
        # the next provider (H5). NaN > 0 is False, so all-NaN is caught too
        # (belt-and-suspenders with the provider-boundary NaN-Close strip, M6).
        # Only applies to price frames — float results (risk-free) have no Close.
        if (isinstance(result, pd.DataFrame) and "Close" in result.columns
                and not (result["Close"] > 0).any()):
            continue
        return result
    if last_exc is not None:
        raise last_exc
    raise ProviderUnavailable(f"no configured provider served {method}")


def get_history(ticker: str, period: str = "6mo") -> pd.DataFrame:
    return _failover_single(CAP_HISTORY, "price_history", ticker, period)


def get_historical_close(ticker: str, start, end) -> float | None:
    """First close on/after `start` within [start, end] via the CAP_HISTORY
    failover chain (yfinance only since FMP left DATA_PROVIDER_ORDER on
    2026-10-27; Finnhub has no historical candles on its free tier, so it
    never advertises CAP_HISTORY). Unlike get_history()'s
    period-relative-to-today window, this takes an arbitrary historical
    window — used to anchor a Research Scorecard analyst-coverage row to its
    article_date (analyst_intel.fetch_anchor_price()). Inherits the same
    soft-cap / circuit-breaker provider filtering as every other failover
    call here, so a manual per-row fetch can't bypass the shared FMP quota
    guard. Returns None (not an exception) when every provider has no data —
    that is the normal "genuinely no data available" outcome, not a bug."""
    try:
        return _failover_single(CAP_HISTORY, "historical_close", ticker, start, end)
    except ProviderUnavailable:
        return None


def _info_missing(v) -> bool:
    """True for a value readers treat as absent: None, blank string, NaN.
    0 / 0.0 / False are real values and stay present."""
    if v is None:
        return True
    if isinstance(v, str):
        return not v.strip()
    if isinstance(v, float):
        return math.isnan(v)
    return False


def _info_sparse(info: dict | None) -> bool:
    """True when an `.info` dict can't support fundamental scoring — yfinance's
    `.info` intermittently returns empty/sparse, which would collapse the
    fundamental score to a neutral 50 and flip a Buy to a Hold on a data hiccup
    rather than a real change."""
    if not info:
        return True
    anchors = ("marketCap", "trailingPE", "profitMargins", "revenueGrowth", "returnOnEquity")
    return not any(info.get(k) is not None for k in anchors)


def get_bundle(ticker: str, period: str = "6mo") -> dict:
    """Bundle with failover AND fundamental backfill. The primary (yfinance)
    bundle is used for history + news (sentiment); if its `.info` is sparse (a
    yfinance hiccup), `.info` is refilled from a provider in
    DATA_INFO_BACKFILL_ORDER (FMP, profile only: sector / market cap) so the
    composite keeps sector norms and stays stable across surfaces instead of
    flipping Buy↔Hold on missing `.info`. A non-sparse refill is MERGED in:
    the primary's own non-empty values (not None / blank / NaN) win and the
    refill supplies only keys that are absent or empty, so core metrics a sparse `.info` still carried
    (earningsGrowth, debtToEquity, forwardPE: not `_info_sparse` anchors) are
    kept. Since 2026-10-27 the refill is FMP's profile only (sector / market
    cap), so any other core metrics come from the primary or
    fundamentals_cache."""
    providers = _providers_for(CAP_BUNDLE)
    primary = None
    last_exc: Exception | None = None
    for prov in providers:
        try:
            b = prov.bundle(ticker, period)
        except Exception as exc:
            last_exc = exc
            continue
        if not b:
            continue
        hist = b.get("history")
        if isinstance(hist, pd.DataFrame) and hist.empty:
            continue
        if (isinstance(hist, pd.DataFrame) and "Close" in hist.columns
                and not (hist["Close"] > 0).any()):
            continue   # all-zero/negative/NaN Close → unusable price history (H5)
        primary = b
        primary.setdefault("_source", prov.name)
        break
    if primary is None:
        if last_exc is not None:
            raise last_exc
        raise ProviderUnavailable(f"no configured provider served bundle for {ticker}")

    # Backfill fundamentals if the primary's .info is sparse.
    # Providers come from DATA_INFO_BACKFILL_ORDER (FMP: profile-only refill,
    # 2026-10-27), NOT the bundle chain, which FMP left. Skip a provider in
    # rate-limit cooldown and apply the same FMP daily soft-cap as _providers_for
    # (no fall-through to a cooled provider: a missed refill just leaves .info
    # sparse and the fundamentals_cache fallback applies).
    if _info_sparse(primary.get("info")):
        _backfill = [p for p in _chain_for(C.DATA_INFO_BACKFILL_ORDER)
                     if not _ah.in_cooldown(p.name, C.PROVIDER_RL_COOLDOWN_SEC)]
        for prov in _apply_fmp_soft_cap(_backfill):
            if prov.name == primary.get("_source") or not hasattr(prov, "info"):
                continue
            try:
                other_info = prov.info(ticker)
            except Exception:
                continue
            if not _info_sparse(other_info):
                _prim_info = primary.get("info")
                merged = dict(other_info)
                _kept = {}
                if isinstance(_prim_info, dict):
                    _kept = {k: v for k, v in _prim_info.items()
                             if not _info_missing(v)}
                    merged.update(_kept)
                primary["info"] = merged
                # Keys the refill actually supplied (provenance: a partly
                # refilled .info is not wholly this provider's).
                primary["_info_filled_keys"] = sorted(
                    k for k in merged if k not in _kept)
                primary["_info_source"] = prov.name
                break

    # Backfill the earnings DATE and revisions INDEPENDENTLY of .info. yfinance
    # routinely returns usable `.info` (so the composite scores fine) yet NO
    # earnings date — they come from different yfinance endpoints. Coupling the
    # date backfill to info-sparse (as before) therefore left held names with a
    # blank earnings date whenever `.info` happened to be present — surfacing as
    # Catalyst Watch "No date found" AND silently disarming the earnings-proximity
    # gates (which read this same field). Fill from the first OTHER bundle-capable
    # provider's LIGHT per-field accessor (1 call each, not a full second bundle)
    # only when the field is missing — so it can never regress; an FMP miss leaves
    # the field exactly as it was. The circuit-breaker (_providers_for) still skips
    # any provider currently cooled-down, so this won't hammer an exhausted source.
    if not primary.get("earnings") or not primary.get("revisions"):
        for prov in providers:
            if prov.name == primary.get("_source"):
                continue
            if not primary.get("earnings") and hasattr(prov, "earnings"):
                try:
                    primary["earnings"] = prov.earnings(ticker)
                    # entry-fail-closed C1: a fallback that returned a date WITHOUT
                    # raising makes the read "date". Only an existing status is
                    # updated (a primary without earnings_status support keeps the
                    # key absent, never an invented one); a fallback that raised or
                    # returned nothing leaves the primary's own status.
                    # Buy-check C3a: only a value that PARSES as a date makes the read
                    # "date" (an unparseable fallback value keeps the primary's status).
                    if (primary["earnings"] and "earnings_status" in primary
                            and _earnings_date.yahoo_dates(primary["earnings"])):
                        primary["earnings_status"] = "date"
                except Exception:
                    pass
            if not primary.get("revisions") and hasattr(prov, "revisions"):
                try:
                    primary["revisions"] = prov.revisions(ticker)
                except Exception:
                    pass
            if primary.get("earnings") and primary.get("revisions"):
                break
    return primary


def get_earnings_calendar(from_date: str, to_date: str) -> list[dict]:
    """Market-wide upcoming earnings for a date range, from
    DATA_EARNINGS_CALENDAR_ORDER (FMP; it left the general chain on 2026-10-27). Only FMP serves this, so
    it's a best-effort single-source lookup: return [] (not an error) when no
    provider in the chain offers it, so Catalyst Watch degrades to held-only
    earnings rather than failing the page."""
    for prov in _chain_for(C.DATA_EARNINGS_CALENDAR_ORDER):
        if hasattr(prov, "earnings_calendar"):
            try:
                # 2026-09-24 app review, Q2 (antipattern-baseline decision):
                # this function's own docstring already commits to "return
                # [] (not an error)" as its designed no-data contract -- the
                # `or []` is that contract, not a fabricated-all-clear risk.
                # Same silently-degrades-to-empty design as
                # macro_calendar.build_macro_calendar (see
                # headless_alert_engine.py's comment) and
                # data.fetch_earnings_calendar (see app.py's
                # _cached_held_earnings_dates comment for the full G-07/G-10
                # hard-gate independence trace).
                return prov.earnings_calendar(from_date, to_date) or []
            except Exception:
                return []
    return []


def get_earnings_calendar_rows_or_raise(from_date: str, to_date: str) -> list:
    """The market-wide earnings calendar for a date range, with the REAL failure
    (FmpXcheckRailway): the first provider in DATA_EARNINGS_CALENDAR_ORDER that offers
    `earnings_calendar` answers and its exception propagates unchanged (so the caller can
    read the HTTP status off it). A non-list answer raises RuntimeError; no configured
    provider offering it (`_chain_for` drops one with no key) raises RuntimeError. Like
    `get_earnings_calendar` it ignores the FMP soft cap. The caller that only needs
    "rows or nothing" uses `get_earnings_calendar_rows_or_none`."""
    for prov in _chain_for(C.DATA_EARNINGS_CALENDAR_ORDER):
        if hasattr(prov, "earnings_calendar"):
            rows = prov.earnings_calendar(from_date, to_date)
            if not isinstance(rows, list):
                raise RuntimeError(
                    f"the earnings calendar answered with a {type(rows).__name__}, not a list")
            return rows
    raise RuntimeError(
        "no configured provider in DATA_EARNINGS_CALENDAR_ORDER offers earnings_calendar "
        "(is FMP_API_KEY set?)")


def get_earnings_calendar_rows_or_none(from_date: str, to_date: str) -> "list | None":
    """Like `get_earnings_calendar_rows_or_raise` but any failure is None, never `[]`
    (buy-check C3a): a caller must be able to tell "couldn't read" from "read, nothing
    listed", and doesn't need the reason."""
    try:
        return get_earnings_calendar_rows_or_raise(from_date, to_date)
    except Exception:
        return None


def get_market_indices() -> list:
    return _failover_single(CAP_INDICES, "market_indices")


def get_risk_free_rate() -> float:
    return _failover_single(CAP_RISK_FREE, "risk_free_rate")


# ── Gap-fill failover for live prices (own real-time-first order) ────────────
def _live_price_providers() -> list:
    return [p for p in _chain_for(C.DATA_LIVE_PRICE_ORDER) if p.supports(CAP_LIVE_PRICE)]


def live_provider(name: str):
    """The configured live-price provider called `name` (e.g. "finnhub"), or None when it
    is not in DATA_LIVE_PRICE_ORDER, has no key, or doesn't serve live prices. A lookup
    only: no failover, no cooldown test, no call. Never raises."""
    try:
        return next((p for p in _live_price_providers() if p.name == name), None)
    except Exception:
        return None


def _failing_now(name: str) -> bool:
    """True when source `name` is failing NOW: in its rate-limit cooldown, or
    "red" with a live error streak (consec_err > 0). api_health "red" alone is a
    cumulative session-lifetime read (rate_limits >= 3 never decays, see
    system_health's `recovered` re-grade), so gating on it would pause the
    cross-check until a restart. Any success resets consec_err, so a source that
    has recovered is used again. The single detector for the cross-check gates
    and the "cross-check paused" note (live_price_validator_degraded)."""
    if _ah.in_cooldown(name, C.PROVIDER_RL_COOLDOWN_SEC):
        return True
    return _is_red(name) and (_ah.get_health(name).get("consec_err") or 0) > 0


def _not_cooling(p) -> bool:
    """True when provider `p` is NOT in its rate-limit cooldown (the same
    circuit-breaker predicate `_providers_for` uses)."""
    return not _ah.in_cooldown(p.name, C.PROVIDER_RL_COOLDOWN_SEC)


def get_live_prices(tickers: list[str], realtime: bool = True) -> dict[str, dict]:
    """Live-price primary (Finnhub, real-time) fills as many tickers as it can;
    subsequent providers in DATA_LIVE_PRICE_ORDER gap-fill only the ones still
    missing. A provider failing is skipped, not fatal — so a Finnhub outage
    silently degrades to yfinance (delayed), never worse than today.

    A provider in its rate-limit cooldown is skipped (it is not re-hammered ticker
    after ticker). `realtime=False` (bulk historical lookups, where a delayed
    quote is fine) also skips providers flagged `realtime` so the keyed
    real-time source's per-ticker budget is left for the live surfaces."""
    if not tickers:
        return {}
    results: dict[str, dict] = {}
    _cands = [p for p in _live_price_providers()
              if realtime or not getattr(p, "realtime", False)]
    # Skip cooling providers, but if EVERY candidate is cooling fall back to the
    # full candidate list: the same "never a permanent hard-block" rule as
    # _providers_for (docs/architecture.md, PROVIDER_RL_COOLDOWN_SEC).
    _active = [p for p in _cands if _not_cooling(p)] or _cands
    for prov in _active:
        remaining = [t for t in tickers if t not in results]
        if not remaining:
            break
        try:
            got = prov.live_prices(remaining)
        except Exception:
            continue
        for t, v in (got or {}).items():
            results.setdefault(t, v)
    return results


# ── Price cross-check (deliberate, not auto-run) ─────────────────────────────
def crosscheck_price(ticker: str, primary_price: float,
                     primary_prev_close: float | None = None) -> dict | None:
    """Validate the live-price primary's reading for `ticker` against the next
    INDEPENDENT price source. Returns None when disabled / no validator / no
    comparable data, else a dict:

        {ok, source, prev_gap_pct, prev_ok, live_gap_pct, live_ok, other_price,
         validator_bar_stale}

    (`validator_bar_stale` is present, True, only when the validator's daily bar predates
    today's session: the live leg then did not run.)

    prev_close is checked strictly (DATA_XCHECK_PREVCLOSE_TOL_PCT) — a settled
    value that must match across sources, so a breach is a real integrity fault.
    live price is checked loosely (DATA_XCHECK_LIVE_TOL_PCT) because a delayed
    validator legitimately differs from a real-time primary intraday. `ok` is
    the AND of whichever checks could run; the caller surfaces `not ok` loudly."""
    if "price" not in C.DATA_XCHECK_FIELDS or not primary_price:
        return None
    _provs = _live_price_providers()
    if not _provs:
        return None
    primary_name = _provs[0].name  # mirrors crosscheck_batch: actual capable primary, not config list
    for prov in _provs:
        if prov.name == primary_name:
            continue  # need an INDEPENDENT source to validate
        if _failing_now(prov.name):
            # Validator degraded (rate-limited / hard-erroring) → its prices can't
            # be trusted, so a "disagreement" would be its own degradation, not a
            # real fault. Skip rather than raise a false "sources disagree" (mirrors
            # the crosscheck_batch validator-health gate). If no healthy independent
            # validator remains, the loop exhausts → returns None (no opinion).
            continue
        # 2026-09-24 app review, Q2 (antipattern-baseline decision): this
        # `or {}` collapses ONE provider's own None/empty into "no rec from
        # THIS provider" -- it does NOT defeat the function's overall
        # None-propagation contract, since a genuine total failure (every
        # provider tried and failed) still correctly falls through to the
        # loop exhausting and the function returning None ("no opinion",
        # per the comment above), which the caller already treats as
        # "couldn't validate," not a false all-clear. Same reasoning
        # applies to the sibling site below in this file (named-source
        # cross-check).
        try:
            rec = (prov.live_prices([ticker]) or {}).get(ticker)
        except Exception:
            continue
        if not rec:
            continue
        # One compare for all three cross-check functions (was an inline copy here): the
        # stale-bar rule (XcheckBuyHold C0 R2) lives in _compare only.
        result = _compare(primary_price, primary_prev_close, rec.get("price"),
                          rec.get("prev_close"), other_bar_stale=rec.get("bar_stale") is True)
        if result is None:
            continue
        result["source"] = prov.name
        return result
    return None


def crosscheck_against(source: str, ticker: str, primary_price: float,
                        primary_prev_close: float | None = None) -> dict | None:
    """Like crosscheck_price(), but the caller names the independent source
    explicitly instead of "whichever provider isn't index 0 of the configured
    live-price chain." crosscheck_price() assumes the caller's own primary
    reading IS the chain's configured primary (index 0) and skips that name
    looking for a validator — correct for the 60s live-price strip, but wrong
    for a caller like premarket.py whose primary read (yfinance fast_info,
    for its real pre/post-market ticks) is NOT the chain's primary (Finnhub).
    Using crosscheck_price() there silently validated Yahoo fast_info against
    Yahoo's own yf.download() daily-bar path — a same-vendor near-no-op that
    also compares mismatched prior sessions pre-market (yfinance's daily bars
    have no "today" row before the open, so its prev_close is two sessions
    back, not yesterday's). Naming the source skips that trap. Returns None
    when disabled / source unconfigured or degraded / no comparable data."""
    if "price" not in C.DATA_XCHECK_FIELDS or not primary_price:
        return None
    prov = next((p for p in _live_price_providers() if p.name == source), None)
    if prov is None or _failing_now(prov.name):
        return None
    # 2026-09-24 app review, Q2 (antipattern-baseline decision): same
    # reasoning as crosscheck_price()'s identical `or {}` above in this
    # file -- a total failure here still falls through to `not rec` ->
    # None ("no opinion"), never a false all-clear.
    try:
        rec = (prov.live_prices([ticker]) or {}).get(ticker)
    except Exception:
        return None
    if not rec:
        return None
    result = _compare(primary_price, primary_prev_close, rec.get("price"), rec.get("prev_close"),
                      other_bar_stale=rec.get("bar_stale") is True)
    if result is None:
        return None
    result["source"] = prov.name
    return result


def _cent(v) -> "float | None":
    """`v` rounded to the cent when it is a finite number above 0, else None. Never raises."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return round(x, 2) if math.isfinite(x) and x > 0 else None


def _compare(primary_price, primary_pc, other_price, other_pc, *,
             other_bar_stale: bool = False) -> dict | None:
    """Build a cross-check result comparing one ticker's primary vs validator
    readings. prev_close strict, live loose. None if nothing comparable.

    `other_bar_stale` (the validator's last daily bar predates a trading day's session, so its
    "price" is yesterday's close, not a live read) skips the live leg: a real gap-up right after
    the open would otherwise read as the two sources disagreeing. The row is stamped
    `validator_bar_stale`. The flags are decided on the UNROUNDED gaps; the stored
    `*_gap_pct` are rounded to 3 dp for display only (XcheckBuyHold C0 R2 / R7)."""
    result: dict = {"other_price": round(float(other_price), 2) if other_price else None}
    # XcheckStraddleStop (S2b): each source's own price and prior close, to the cent like
    # other_price, so a held stop can be judged against both readings of one measurement.
    # Inputs only: the flags below are still decided on the unrounded values, unchanged.
    result["primary_price"] = _cent(primary_price)
    result["primary_pc"] = _cent(primary_pc)
    result["other_pc"] = _cent(other_pc)
    ok, ran = True, False
    if primary_pc and other_pc:
        pg = abs(float(primary_pc) - float(other_pc)) / float(primary_pc) * 100
        result["prev_gap_pct"] = round(pg, 3)
        result["prev_ok"] = pg <= float(C.DATA_XCHECK_PREVCLOSE_TOL_PCT)
        ok &= result["prev_ok"]; ran = True
    if primary_price and other_price and not other_bar_stale:
        lg = abs(float(primary_price) - float(other_price)) / float(primary_price) * 100
        result["live_gap_pct"] = round(lg, 3)
        result["live_ok"] = lg <= float(C.DATA_XCHECK_LIVE_TOL_PCT)
        ok &= result["live_ok"]; ran = True
    if not ran:
        return None
    if other_bar_stale:
        result["validator_bar_stale"] = True
    result["ok"] = ok
    return result


def crosscheck_batch(tickers: list[str]) -> dict[str, dict]:
    """Batch cross-check for many tickers in just TWO calls: the live-price
    primary (Finnhub) and the first INDEPENDENT validator (yfinance, one batched
    download). Returns {ticker: result} only for tickers checkable against an
    independent source. Used by the portfolio-page guardrail; cached upstream so
    it runs periodically, not on every rerun."""
    if "price" not in C.DATA_XCHECK_FIELDS or not tickers:
        return {}
    provs = _live_price_providers()
    if len(provs) < 2:
        return {}
    primary = provs[0]
    validator = provs[1]
    # Validator-health gate: when the validator source is RED in api_health
    # (rate-limited / hard-erroring — e.g. Yahoo 401 Invalid Crumb or 429 from a
    # datacenter IP), its returned prices can't be trusted, so any "disagreement"
    # is the validator's own degradation, not a real integrity fault. Surfacing a
    # red "sources disagree" banner then is a false alarm. Skip the cross-check
    # this cycle; it auto-resumes when the validator recovers (api_health clears).
    if _failing_now(validator.name):
        return {}
    # Primary-health gate: a red / cooling-down primary (Finnhub 429-ing) is not
    # called again, and the validator is never promoted to primary in its place.
    if _failing_now(primary.name):
        return {}
    try:
        prim = primary.live_prices(list(tickers))
    except Exception:
        prim = {}
    if not prim:
        return {}
    try:
        val = validator.live_prices(list(tickers))
    except Exception:
        return {}

    out: dict[str, dict] = {}
    for t, pr in prim.items():
        # Skip tickers the primary itself gap-filled from the validator source —
        # comparing a source against itself proves nothing.
        if pr.get("source") == validator.name:
            continue
        vr = val.get(t)
        if not vr:
            continue
        res = _compare(pr.get("price"), pr.get("prev_close"),
                       vr.get("price"), vr.get("prev_close"),
                       other_bar_stale=(vr.get("bar_stale") is True))
        if res is None:
            continue
        res["primary_source"] = primary.name
        res["validator"] = validator.name
        out[t] = res
    return out


def _is_red(source: str) -> bool:
    """True when an api_health source is at its 'red' level (rate-limited /
    erroring hard). Single predicate so the validator-health gate and the UI
    'paused' note share one threshold definition (api_health.get_health)."""
    return _ah.get_health(source).get("level") == "red"


def live_price_validator_degraded() -> str | None:
    """Name of the degraded source blocking the live-price cross-check, else None:
    the PRIMARY when `_failing_now` (checked first), otherwise the validator when
    `_failing_now` (cooling, or red with a live error streak). The held-position cross-check (crosscheck_batch) skips
    when this is set — a 'disagreement' against a degraded validator is a false
    alarm, not an integrity fault. Lets the UI show a transparent 'cross-check
    paused' note instead of either a red banner or silent nothing."""
    if "price" not in C.DATA_XCHECK_FIELDS:
        return None
    provs = _live_price_providers()
    if len(provs) < 2:
        return None
    primary, validator = provs[0], provs[1]
    if _failing_now(primary.name):
        return primary.name
    return validator.name if _failing_now(validator.name) else None

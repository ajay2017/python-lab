"""
Headless protective-alert engine — exit-discipline Phase 3.

Recomputes ONLY the protective ("reduce today") signals — stop breaches,
deterioration EXIT, and risk-off de-risk — with no Streamlit runtime, so a
GitHub Actions cron can email the user without the app being open. Reuses the
same pure logic the Daily Brief uses (one code path, no drift): the bundle
loader, build_portfolio_df, the fragility engine, exit_advisor, and the same
single-surface dedup rule.

Deliberately NARROW: it does not compute grow/buy/review/news/macro — those are
not "reach me now" decisions. Inputs come from Supabase (holdings/trades/stops)
+ the live providers; credentials are read from os.environ (see db._supabase_creds
/ providers._util.get_secret).
"""

from __future__ import annotations

import logging
import math
from datetime import date, datetime, timedelta

import pandas as pd
import pytz

from stock_analyzer import db
from stock_analyzer import broker_connection
from stock_analyzer import broker_held   # WatchlistHeldSetIgnoresBroker: the one held-for-buys rule + drift verdict
from stock_analyzer import broker_qty_check
from stock_analyzer import broker_sync
from stock_analyzer import cap_room   # ClusterWeightUncapped C5b: the post-trade sector / group rooms
from stock_analyzer import sell_card_owner
from stock_analyzer import sell_signal_trim   # SellSignalEitherOr: a Strong Sell before earnings is a full exit
from stock_analyzer import act_window as _act_window
from stock_analyzer import conditional_exit   # B1: a watch-the-close stop is a conditional exit, not a sale
from stock_analyzer import exit_advisor
from stock_analyzer import exit_signal_capture
from stock_analyzer import risk_off_check as _risk_off_check
from stock_analyzer import risk_off_pool as _risk_off_pool
from stock_analyzer import risk_off_pace as _risk_off_pace
from stock_analyzer import risk_off_session as _risk_off_session
from stock_analyzer import sold_today as _sold_today_mod
from stock_analyzer import protective_coverage
from stock_analyzer import index_move   # IndexDayChangeSiblings: the EOD pullback is a ONE-session move
from stock_analyzer import behind_close_guard as _behind_close_guard   # PremarketBehindPrevCloseGuard
from stock_analyzer import protective_resend as _protective_resend
from stock_analyzer import regime_read
from stock_analyzer import young_coverage
from stock_analyzer import benchmark_age
from stock_analyzer import split_detector
from stock_analyzer import split_pre_start   # M3a: a pre-split buy logged after the ex-date
from stock_analyzer import split_basis   # B3 C1: an applied split is read by ratio, not by SPLIT-row date
from stock_analyzer import trim_sizing as _trim_sizing
from stock_analyzer import stop_breach_text as _stop_breach_text
from stock_analyzer import stop_breach_timing as _stop_breach_timing
from stock_analyzer import market_time as _market_time
from stock_analyzer import price_check_run as _price_check_run   # XcheckGrowTodaySize C2: one per-run price cross-check reader
from stock_analyzer import price_dispute_hold as _price_dispute_hold
from stock_analyzer import held_stop as _held_stop
from stock_analyzer import held_stop_carry as _held_stop_carry
from stock_analyzer import held_stop_wiring as _held_stop_wiring
from stock_analyzer import young_holding_stop as _young_holding_stop
from stock_analyzer import behind_stop_line as _behind_stop_line   # YahooCloseLagNoFallback C2
from stock_analyzer import manual_stop_split as _manual_stop_split
from stock_analyzer import news_feed
from stock_analyzer import macro_read
from stock_analyzer import market_trend
from stock_analyzer import market_trend_fetch
from stock_analyzer import watchlist_lane   # WatchlistLaneCall: the Grow Today gate the capture tags from
from stock_analyzer import watchlist_card_call   # D1 C5: `is_held_card`, the held 📋 names the email lists
from stock_analyzer import watchlist_lane_call as _wlc   # the lane-call vocabulary + the D-B reader
from stock_analyzer import trend_hold
from stock_analyzer import group_cap   # ClusterWeightUncapped C3: the correlated-group cap on the cron
from stock_analyzer import group_cap_surfaces
from stock_analyzer import buy_check_state as _buy_check_state
from stock_analyzer import unpriced_share as _unpriced_share
from stock_analyzer import beta_read_cause as _beta_read_cause
from stock_analyzer import margin as _margin_mod
from stock_analyzer import account_cash_state as _account_cash_state
from stock_analyzer.bundle_loader import load_bundle
from stock_analyzer.text_fmt import share_word
from stock_analyzer.data import (
    fetch_spy, fetch_vix, fetch_risk_free_rate, is_trading_day, fetch_session_range,
    fetch_finnhub_quote_or_none, finnhub_quote_ready, fetch_price_history,
)
from stock_analyzer.portfolio import build_portfolio_df
from stock_analyzer.risk import compute_portfolio_risk_metrics
from stock_analyzer.stress_test import SCENARIOS, run_scenario, assess_fragility
from stock_analyzer.tax_advisor import _build_open_lots
from stock_analyzer.daily_briefing import deterioration_signals, build_daily_briefing, _position_size_for_render
from stock_analyzer import watchlist_card
from stock_analyzer.sector_fit import sector_gate_context
from stock_analyzer.recommendations_history import build_enter_now_rows
from stock_analyzer.trade_economics import trade_economics
from stock_analyzer.sold_today import tickers_sold_on
from stock_analyzer.util import bq_score_or_none, val_score_or_none, sentiment_value_or_none, t_score_or_none
from stock_analyzer.constants import (
    PORTFOLIO_BETA_ELEVATED,
    PORTFOLIO_BETA_CEILING,
    FRAGILITY_PULLBACK_PCT,
    PULLBACK_ALERT_INDEX_PCT,
    GROW_CANDIDATE_POOL,
    COMPOSITE_BUY,
    COMPOSITE_BUY_FLAT_DAY,
    SNAPTRADE_BALANCE_STALE_HOURS,
    ACCOUNT_CASH_STALE_DAYS,
    DAILY_NEW_POSITION_BUDGET_PCT,
)
from stock_analyzer import budget_room as _budget_room
from stock_analyzer import daily_budget as _daily_budget
from stock_analyzer import effective_capital as _effective_capital
from stock_analyzer import equity_drawdown as _equity_drawdown   # LeverageLimits C4: the drawdown tier's read
from stock_analyzer import cash_as_of as _cash_as_of   # LeverageLimits C5-2b: the cash row's own stamp feeds the budget
from stock_analyzer.entry_eligibility import (
    classify_tone, resolve_tone_state, watchlist_run_ctx,
)

_ET = pytz.timezone("America/New_York")


def _f(v, default=None):
    """Parse to float, or `default` on anything unparseable — including NaN.

    A source field that's legitimately None (e.g. "Stop Unavailable" ->
    gap_to_stop=None in portfolio.py) gets silently pandas-coerced to NaN once
    it shares a DataFrame column with any row that has a real float value.
    float(nan) doesn't raise, so without this check a caller doing
    `if _f(x) is None: skip` would miss it -- NaN passed straight through as
    a "real" float. Confirmed reachable: found while testing the stop-breach
    loop below, which would otherwise fire a bogus SELL alert on a ticker
    whose stop is actually unknown.
    """
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return default if math.isnan(f) else f


def _log_beta_unpriced(beta_fit_result, lane: str) -> None:
    """Log (info, not an error) when `unpriced_share.beta_fit` blanked the book beta because
    holdings that couldn't be priced are more of the book than the unmeasured cap allows
    (R7 C3). Never raises."""
    try:
        info = beta_fit_result.get("beta_unpriced") if isinstance(beta_fit_result, dict) else None
        if info:
            logging.getLogger(__name__).info(
                "beta_unpriced lane=%s names=%s unknown=%s pct=%s combined_pct=%s: book beta "
                "treated as unmeasured for the G-06 buy gate",
                lane, ",".join(info.get("names", [])), ",".join(info.get("unknown", [])),
                info.get("pct"), info.get("combined_pct"))
    except Exception:
        pass


def _price_reader():
    """XcheckGrowTodaySize C2: the ONE price cross-check reader of a cron run (shared by Grow
    Today and the Watchlist lane). Wraps the same batch cross-check the app's Home reads
    (`data.crosscheck_prices`) and the same degraded-validator flag (`crosscheck_validator_degraded`),
    on the ET clock; a DISPUTED name logs one `[xcheck-hold]` line. A reader that can't be built
    (the data layer won't import, the degraded flag raises) is a PAUSED reader: every name reads
    "couldn't be checked" with zero calls, sized with the note, never a silent pass. Never raises."""
    try:
        from stock_analyzer import data as _data
        paused = bool(_data.crosscheck_validator_degraded())
        return _price_check_run.make_reader(
            crosscheck=lambda tickers: _data.crosscheck_prices(tickers),
            now=_market_time.now_et, paused=paused, log=print)
    except Exception:
        return _price_check_run.make_reader(
            crosscheck=lambda tickers: {}, now=_market_time.now_et, paused=True, log=print)


def _vix_read() -> tuple:
    """(latest VIX close, ET session date of that bar | None). (None, None) on any failure.

    The date is the last NON-NaN close's session (`protective_coverage.last_bar_session`);
    None for a frame without dates. Sell-check 3C C8 (BenchmarkBarAge): the regime reads the
    bar's age, not only its value."""
    try:
        v = fetch_vix("1mo")
        if v is None or getattr(v, "empty", True) or "Close" not in v.columns:
            return None, None
        c = v["Close"].dropna()
        if c.empty:
            return None, None
        return float(c.iloc[-1]), protective_coverage.last_bar_session(v)
    except Exception:
        return None, None


def _vix_level() -> float | None:
    """The latest VIX close only (`_vix_read()[0]`)."""
    return _vix_read()[0]


def _compute_split_flagged(rows, trades_strict, errors: list, broker_snapshot=None,
                           pending_imports=None) -> set:
    """The tickers whose stored cost basis is unreliable (an unaccounted split).

    R5 C4 (SplitDetectorTwoPaths): ONE decision for the 08:00 protective email AND the
    picks Brief, made once in `_build_context` (the Home banner makes the same call
    through `split_detector.detect_portfolio_splits`). `rows` = (ticker, shares,
    avg_cost, price); `trades_strict` is the STRICT journal (None = unreadable, which
    keeps the journal-blind rule). B3 C1: an applied split is read by RATIO
    (`split_basis.by_ticker`), the same rule Home uses, with the C4 date rule as fallback. Each name is checked on its own: a failure appends
    `split check failed for T: ...` to `errors` and never raises.

    M3a: `broker_snapshot` (`db.load_broker_position_snapshot()`, None = unknown) is the SAME
    snapshot Home and Risk Analysis pass, so the pre-start rule (a pre-split buy logged with a
    post-ex-date date, flagged on a Robinhood count of journal shares x the ratio) reaches the
    08:00 email too. A name whose pre-start check couldn't run (no complete snapshot from after
    the split, or a still-pending Robinhood fill dated on or after the position's start, or a
    snapshot older than the journal's latest trade of the name) is not flagged here; the lines
    in `errors` say so. `pending_imports` = `db.load_snaptrade_pending_imports_or_none()`.

    Accepted fail-direction, not an oversight: `detect_split_adjustment`'s own
    `fetch_splits()` swallows a yfinance failure into an empty Series, which reads as
    "no split" here. A real split coinciding with a Yahoo outage is not flagged that
    day (observable via api_health / Data Health).
    """
    through = split_detector.recorded_through_by_ticker(trades_strict)
    bases = split_basis.by_ticker(trades_strict)
    flagged: set[str] = set()
    unchecked: list = []
    for t, shares, avg, price in rows:
        if not t or shares <= 0 or avg <= 0 or price <= 0:
            continue
        try:
            adj = split_detector.detect_split_adjustment(
                t, shares, avg, price,
                recorded_through=(through.get(t) if through is not None else None),
                basis=(bases.get(t) if bases is not None else None),
                basis_known=bases is not None,
                broker_snapshot=broker_snapshot, unchecked=unchecked,
                pending_imports=pending_imports)
            if adj is not None:
                flagged.add(t)
        except Exception as e:
            errors.append(f"split check failed for {t}: {e}")
    _unchecked_text = split_pre_start.unchecked_caption(unchecked)
    if _unchecked_text:
        errors.append(_unchecked_text)
    return flagged


def _split_rows_raw(holdings_df, port_df) -> list:
    """(ticker, shares, avg_cost, price) per holding from the RAW holdings frame
    (fractional shares intact: port_df's `int()`-truncated Shares skipped any holding
    under one share) with the price from port_df. A holding with no priced row is
    skipped by the caller (price 0)."""
    prices = {}
    for _, r in port_df.iterrows():
        prices[str(r.get("Ticker", "")).strip().upper()] = _f(r.get("Price"), 0) or 0
    rows = []
    for _, h in holdings_df.iterrows():
        t = str(h.get("Ticker", "")).strip().upper()
        rows.append((t, _f(h.get("Shares"), 0) or 0, _f(h.get("Avg Cost ($)"), 0) or 0,
                     prices.get(t, 0)))
    return rows


def _split_rows_port(port_df) -> list:
    """The same rows from port_df's own columns (Ticker / Shares / Avg Cost / Price): only
    for a ctx that carries no `split_flagged` (a test double or an older caller)."""
    rows = []
    for _, r in port_df.iterrows():
        rows.append((str(r.get("Ticker", "")).strip().upper(), _f(r.get("Shares"), 0) or 0,
                     _f(r.get("Avg Cost"), 0) or 0, _f(r.get("Price"), 0) or 0))
    return rows


def _build_context(today: date) -> dict:
    """Shared headless data-prep: db inputs → market data → per-ticker bundles →
    port_df → fragility. Returns {ok, errors, port_df, held_data, fragility,
    spy_6mo, spy_1y, vix, holdings_df, trades_df}. `ok=False` (reason in `errors`) when there's no DB / no
    holdings / the frame is empty — callers short-circuit to an empty result.
    Never raises. One prep path feeds BOTH the pre-market protective run and the
    EOD snapshot/pullback run, so they can never disagree about the book."""
    errors: list[str] = []
    # `reason` is what lets a caller tell "the DB is unreachable" apart from
    # "the user owns nothing" — the two used to be indistinguishable here,
    # because db.load_holdings() collapsed a failed read into an empty frame.
    # A protective lane MUST distinguish them: one means email the owner that
    # the scan did not run, the other means quietly do nothing.
    if not db.has_db():
        return {"ok": False, "reason": "db_unavailable",
                "errors": ["no Supabase credentials (SUPABASE_URL/SUPABASE_KEY)"]}
    try:
        holdings_df = db.load_holdings_or_none()
    except Exception as e:   # defensive — the strict reader already swallows
        return {"ok": False, "reason": "db_unavailable",
                "errors": [f"load_holdings failed: {e}"]}
    if holdings_df is None:
        return {"ok": False, "reason": "db_unavailable",
                "errors": ["holdings could not be read from Supabase"]}
    if holdings_df.empty:
        return {"ok": False, "reason": "no_holdings", "errors": ["no holdings"]}

    # STRICT read for the held stops (finding #26 C3): None = journal unreadable,
    # which `build_held_stops` turns into a flagged prior-close stop per name and
    # the lane then fails on. The OLD consumers below keep their lenient shape (an
    # empty frame when unreadable), as `db.load_trades()` always gave them.
    try:
        trades_strict = db.load_trades_or_none()
    except Exception:
        trades_strict = None
    trades_df = (trades_strict if trades_strict is not None
                 else pd.DataFrame(columns=db._TRADE_COLS))
    # Strict read (2026-10-30): the lenient `load_manual_stops()` returned {} on a
    # failed read, silently dropping every manual stop from the stop-breach scan.
    # None = couldn't read: carry on with {} (auto stops still evaluate) but make
    # it loud via `errors` + the `manual_stops_unreadable` flag the lanes fail on.
    try:
        manual_stops = db.load_manual_stops_or_none()
    except Exception:
        manual_stops = None
    manual_stops_unreadable = manual_stops is None
    # R5 C9b: one plain line per adjusted / unchecked manual stop (the email footer's).
    manual_stop_split_lines: list[str] = []
    if manual_stops_unreadable:
        manual_stops = {}
        errors.append("manual stops could not be read — stop breaches on "
                      "manually-stopped names may be missing")
    else:
        # R5 C9b (ManualStopSplit): a manual stop set before a split is read in today's
        # share prices (stop / the ratio), here, before the held-stop notes and the frame,
        # so the breach scan, the email and the exit signals all see the same stop. One line
        # per adjusted or unchecked stop rides in `manual_stop_split_lines` (the pre-market
        # email footer, never a resend-fingerprint item; not repeated in `errors`, so the
        # lane's red / green is unaffected). Never raises.
        try:
            _ms_screen = _manual_stop_split.screen_with_fetcher(
                manual_stops, split_detector.fetch_splits_or_none, today)
            if isinstance(_ms_screen.get("stops"), dict):
                manual_stops = _ms_screen["stops"]
            manual_stop_split_lines = (
                [_manual_stop_split.plain_line(_r) for _r in _ms_screen["adjusted"]]
                + [_manual_stop_split.unchecked_line(_r) for _r in _ms_screen["unchecked"]])
        except Exception as _ms_e:
            errors.append(f"manual stop split check failed: {_ms_e}")

    try:
        rfr = fetch_risk_free_rate()
    except Exception:
        rfr = 0.045
    try:
        spy_6mo = fetch_spy("6mo")
    except Exception:
        spy_6mo = None
        errors.append("SPY 6mo fetch failed")
    # (1b) SellInputsNotice C4 (U3, DetSpy6moBarAge): how old the S&P 500 6-month history's last bar
    # is, for the deterioration (lagging-the-market) exits. Disclosure only: no exit changes. Only
    # when the check ran on the full basis (depth-only never reads the frame's relative strength,
    # so the age is moot there); None = fresh / undated / missing / depth-only. Never raises.
    try:
        spy_6mo_age = (benchmark_age.frame_age(spy_6mo, today=today)
                       if protective_coverage.deterioration_basis(spy_6mo) == "full" else None)
    except Exception:
        spy_6mo_age = None
    try:
        spy_1y = fetch_spy("1y")
    except Exception:
        spy_1y = None
        errors.append("SPY 1y fetch failed")
    vix, vix_last_bar = _vix_read()
    # Sell-check 3C C8 (BenchmarkBarAge, U6): a leg whose last bar is older than the previous
    # trading session and reads CLEAR is dropped (None = unread); a stale TRIPPED leg is kept.
    # `spy_1y` / `vix` below are used ONLY for the risk-off regime (assess_risk_off_derisk,
    # derisk_unchecked, young_coverage.derisk_armed, read_regime, the picks Brief), so every
    # consumer gets the same effective inputs. Never raises; arming never changes.
    _eff = benchmark_age.regime_inputs(spy_1y, vix, vix_last_bar, today=today)
    spy_1y, vix, benchmark_stale = _eff["spy"], _eff["vix"], _eff["stale"]

    held_tickers = [
        str(t).strip().upper() for t in holdings_df["Ticker"].tolist() if str(t).strip()
    ]
    held_data: dict = {}
    for t in held_tickers:
        try:
            bundle = load_bundle(t, "6mo", spy_df=spy_6mo, rfr=rfr)
        except Exception as e:
            errors.append(f"{t}: bundle load failed ({e})")
            continue
        try:
            lots = _build_open_lots(t, trades_df, today) if trades_df is not None else []
            ages = [l["days_held"] for l in lots]
            bundle["position_age_days"] = max(ages) if ages else None
            bundle["material_add_age_days"] = exit_advisor.material_add_window_days(lots)
            bundle["peak_since"] = exit_advisor.peak_since_date(lots)
            # LadderPeakJournal: where the deterioration peak comes from. The STRICT read
            # (`trades_strict`), never the lenient empty stand-in, tells a journal that
            # couldn't be read from a readable one with no open buy for the name.
            bundle["peak_basis"] = sell_card_owner.peak_basis(trades_strict is not None, lots)
        except Exception:
            bundle["position_age_days"] = None
            bundle["material_add_age_days"] = None
            bundle["peak_since"] = None
            bundle["peak_basis"] = sell_card_owner.peak_basis(
                trades_strict is not None, [], failed=True)
        held_data[t] = bundle

    if not held_data:
        # Provider fault, NOT a DB fault — the book was read fine, the price
        # bundles failed. Must not trigger a "database unreachable" email.
        return {"ok": False, "reason": "no_bundles",
                "errors": errors + ["no holdings could be loaded"]}

    # NB: no intraday live-price merge (unlike the live app). The pre-market run
    # uses last close (stop rule = "CLOSED below stop"); the one exception is the behind-close
    # guard in `compute_protective_alerts` (PremarketBehindPrevCloseGuard), which judges a
    # held name exactly one session behind on Finnhub's price for the missing session,
    # for the stop-breach decision only. The EOD run is post-close,
    # but "last close" is only today's final close when the last clean bar IS dated
    # today: a name whose last bar is before the expected session is withheld by
    # `compute_eod` (`eod_withheld`: saved copy, or a price history that ends before
    # the session, U-D promoted 2026-12-15) and never recorded as today's close.
    holdings = holdings_df.to_dict("records")
    # Saved full-history floors (#26 C3c), read ONCE for every holding: a REAL ticker
    # list (None would mean "nothing was asked"). None back = couldn't read: the floor
    # stays off, degraded notes say so, and the premarket lane may go red; {} = read,
    # none saved. Never collapsed.
    try:
        held_stop_floors = db.load_held_stop_floors_or_none(held_tickers)
    except Exception:
        held_stop_floors = None
    held_stop_floors_readable = held_stop_floors is not None
    # Saved carried stops (SlidingStop C3), read ONCE the same way: None = couldn't
    # read (the carry stays off, a degraded note says so, the premarket lane may go
    # red, the EOD writes nothing); {} = read, none saved. Never collapsed.
    try:
        held_stop_carry = db.load_held_stop_carry_or_none(held_tickers)
    except Exception:
        held_stop_carry = None
    held_stop_carry_readable = held_stop_carry is not None
    held_stops = _held_stop_wiring.build_held_stops(
        holdings, held_data, trades_strict, today,
        fetch_history=_held_stop_wiring.fetch_or_raise,
        floors=held_stop_floors,
        carry=held_stop_carry,
        fetch_range=fetch_session_range)
    # What the EOD carry writer needs besides `held_stops` (SlidingStop C3): the
    # strict journal's BUY / SPLIT fingerprint per name (None when unreadable), and
    # each name's Close for the session dated `today` (the seed guard). Only a bar
    # whose ET date IS `today` counts, never the last bar blindly: a frame that
    # ends yesterday, a NaN or a non-positive Close gives no entry.
    held_stop_journal_readable = trades_strict is not None
    held_stop_journal_sigs = {t: _held_stop_carry.journal_buy_sig(trades_strict, t)
                              for t in held_stops}
    held_stop_session_closes: dict = {}
    for _t in held_stops:
        try:
            _r = held_data.get(_t)
            _df = _r.get("df") if isinstance(_r, dict) else None
            if _df is None or len(_df) == 0:
                continue
            _bars = _df[_held_stop._et_dates(_df.index) == pd.Timestamp(today)]
            _c = _bars["Close"].dropna()
            if len(_c) and float(_c.iloc[-1]) > 0 and math.isfinite(float(_c.iloc[-1])):
                held_stop_session_closes[_t] = float(_c.iloc[-1])
        except Exception:
            continue
    # One line per holding with no automatic stop yet (a new listing), or a stop on a
    # limited basis. A manual-stops read that failed (None) keeps today's lines: the
    # footer never claims "your manual stop is in force" from an unread table.
    held_stop_notes = _young_holding_stop.plain_notes(
        held_stops, None if manual_stops_unreadable else manual_stops)
    for _line in held_stop_notes:
        errors.append(f"held stop on a limited basis: {_line}")
    # YahooCloseLagNoFallback C2: the email footer's own lines (a holding built without
    # Yahoo's last bar, or at a missing day, gets one per-name statement). Additive: the
    # fingerprint and subject still read `held_stop_notes`, so they never change.
    held_stop_footer_lines = _behind_stop_line.email_footer_lines(
        held_stops, None if manual_stops_unreadable else manual_stops, today)
    # Every name on a prior-close / unavailable stop = the held-stop engine is not
    # working (journal unreadable, or no long history for anyone): the lane fails.
    # A buy-day name (bought today) is built by design from a prior-close value
    # and is neither degraded nor counted here. Names that fell back to the 6-month
    # bundle frame count as fallen back too (the long history failed for them all).
    held_stops_failed = None
    _judged = [h for h in held_stops.values() if not h.get("buy_day")]
    if _judged and all(h.get("fell_back") or h.get("basis") in ("prior_session", "unavailable")
                       for h in _judged):
        if trades_strict is None:
            held_stops_failed = "trade journal could not be read"
        elif all(h.get("basis") in ("prior_session", "unavailable") for h in _judged):
            held_stops_failed = "no holding has a usable held stop"
        else:
            held_stops_failed = ("the longer price history could not be loaded for any holding "
                                 "(every stop was built from the 6-month data)")
    port_df = build_portfolio_df(holdings, held_data, manual_stops=manual_stops,
                                 held_stops=held_stops)
    if port_df is None or port_df.empty:
        return {"ok": False, "reason": "empty_port_df",
                "errors": errors + ["portfolio frame empty after load"]}

    # R5 C4 (SplitDetectorTwoPaths): the split decision, ONCE. The protective email
    # (deterioration withheld) and the picks Brief both read this set. Raw holdings
    # Shares, and the journal's SPLIT rows say which splits are already applied.
    try:
        try:
            _split_snap = db.load_broker_position_snapshot()
        except Exception:
            _split_snap = None       # unknown: the pre-start check reads "couldn't check"
        try:
            _split_pending = db.load_snaptrade_pending_imports_or_none()
        except Exception:
            _split_pending = None    # unknown: an unconfirmed fill can't be ruled out
        split_flagged = _compute_split_flagged(
            _split_rows_raw(holdings_df, port_df), trades_strict, errors,
            broker_snapshot=_split_snap, pending_imports=_split_pending)
    except Exception as _sp_e:
        # None, not set(): "the check couldn't run" must not read as "checked, none
        # flagged". compute_protective_alerts treats None like a missing key (the
        # journal-blind recompute from port_df); the picks Brief gets None (not wired).
        split_flagged = None
        errors.append(f"split check failed: {_sp_e}")

    _risk_cov: dict = {}
    try:
        port_risk = compute_portfolio_risk_metrics(port_df, held_data, spy_6mo, rfr,
                                                   coverage_out=_risk_cov)
    except Exception:
        port_risk = None
        _risk_cov = {}   # "not built", never full / partial beside a None port_risk
    fragility = None
    try:
        beta = _f(port_risk.get("beta")) if port_risk else None
        if beta is not None:
            mild = next((s for s in SCENARIOS if s["id"] == "mild_correction"), None)
            mild_res = (run_scenario(mild, port_df, held_data, beta,
                                     custom_spy_move=FRAGILITY_PULLBACK_PCT)
                        if mild else {})
            fragility = assess_fragility(mild_res, beta, PORTFOLIO_BETA_ELEVATED,
                                         PORTFOLIO_BETA_CEILING, FRAGILITY_PULLBACK_PCT)
    except Exception:
        fragility = None

    # RiskOffCompoundsAcrossSessions C2: the exit_signals RISK_OFF rows `risk_off_pace` anchors a
    # name's earlier trim on. None = couldn't read (the paced cards then keep a rider, the Brief
    # builds in "unread" mode); a frame, empty or not, = read. Read once per context.
    try:
        risk_off_signals = db.load_exit_signals_or_none(
            days_back=_risk_off_pace.signals_lookback_days(today))
    except Exception:
        risk_off_signals = None

    return {"ok": True, "errors": errors, "port_df": port_df, "held_data": held_data,
            "fragility": fragility, "spy_6mo": spy_6mo, "spy_1y": spy_1y, "vix": vix,
            "benchmark_stale": benchmark_stale,
            "risk_off_signals": risk_off_signals,
            "risk_off_signals_read": risk_off_signals is not None,
            # Additive (R5 C4): tickers with an unaccounted split, decided once here and
            # read by compute_protective_alerts AND compute_morning_picks.
            "split_flagged": split_flagged,
            "spy_6mo_age": spy_6mo_age,
            # Raw (not int()-truncated) frames, already loaded above at zero extra
            # cost — added 2026-08-24 so compute_morning_picks can compute a
            # broker-drift verdict via broker_sync.decide_drift_banner, which
            # must diff the RAW holdings_df (fractional shares intact), not
            # port_df (build_portfolio_df truncates to int(shares), and diffing
            # a truncated frame fabricates a permanent phantom drift on any
            # fractional broker lot).
            "holdings_df": holdings_df, "trades_df": trades_df,
            # Additive (buy-check C5 chunk B, SoldTodayLeak): False = the STRICT trade
            # journal read failed, so `trades_df` above is only the lenient empty
            # stand-in and "nothing sold today" can't be inferred from it. Read by
            # compute_morning_picks (it holds Grow Today's whole day); compute_eod
            # ignores it.
            "trades_read": trades_strict is not None,
            # Additive (2026-09-10) — the already-computed risk-metrics dict
            # (beta, etc.), previously discarded after `fragility` was derived
            # from it. compute_watchlist_entries needs `beta` for its portfolio-
            # fit gate and would otherwise have to recompute compute_all_risk a
            # second time. `None` when the risk computation itself failed above
            # (caller must treat a missing/None beta as "couldn't be built",
            # never as "beta is zero").
            "port_risk": port_risk,
            # Additive (RiskListwiseYoung C2): the young-holding coverage of the
            # book risk series (risk_window.book_returns), filled even when
            # `port_risk` is None. `None` = no coverage could be built at all.
            "risk_coverage": _risk_cov or None,
            # Additive (2026-10-09, portfolio-risk-snapshot correlation-
            # verification follow-on) — the RAW held-ticker list this run
            # expected, built above BEFORE the per-ticker bundle-load loop
            # could drop any of them. Deliberately NOT derived from `held_data`
            # or `port_df` by any caller downstream: both of those have
            # ALREADY lost a ticker whose bundle failed to load, so deriving
            # the expected set from either would be circular and always
            # report "nothing missing". This is the one correct source for
            # `portfolio.correlation_unchecked()`'s `held_tickers` argument.
            "held_tickers": held_tickers,
            # Additive (2026-10-30) — True when the manual_stops read failed
            # (distinct from "no manual stops"). Lanes turn it into a failure.
            "manual_stops_unreadable": manual_stops_unreadable,
            # Additive (2026-10-30, #26 C3): one line per holding whose stop is not
            # on a full basis, and a reason string when EVERY holding is on a
            # prior-close / unavailable stop (None = fine). The premarket lane
            # turns the latter into a failure and the former into an email footer.
            "held_stop_notes": held_stop_notes,
            "held_stop_footer_lines": held_stop_footer_lines,
            "manual_stop_split_lines": manual_stop_split_lines,
            "held_stops_failed": held_stops_failed,
            # Additive (#26 C3c): the EFFECTIVE (already floored) AUTO result per
            # ticker (never port_df["Stop"], which a manual stop can override): the
            # EOD floor writer reads it. `held_stop_floors_readable` is False when the
            # saved floors couldn't be read (distinct from "none saved").
            "held_stops": held_stops,
            "held_stop_floors_readable": held_stop_floors_readable,
            # Additive (SlidingStop C3): what the EOD carry writer reads.
            # `held_stop_carry` = the saved rows as read (the writer's `prior_rows`;
            # None = couldn't read, {} = none saved); `*_readable` flags distinguish
            # "couldn't read" from "none"; `held_stop_journal_sigs` = {T: (count,
            # max id) of BUY + SPLIT rows | None}; `held_stop_session_closes` = {T:
            # Close of the bar dated `today`} (absent when there is none).
            "held_stop_carry": held_stop_carry,
            "held_stop_carry_readable": held_stop_carry_readable,
            "held_stop_journal_readable": held_stop_journal_readable,
            "held_stop_journal_sigs": held_stop_journal_sigs,
            "held_stop_session_closes": held_stop_session_closes}


def compute_protective_alerts(today: date | None = None, ctx: dict | None = None,
                              now_et=None, *, fetch_quote=None, fetch_range=None) -> dict:
    """Return {"alerts": [...], "built_at": <ET iso>, "errors": [...]}.

    Each alert is a normalised dict: {kind, ticker, action, directive, why,
    trigger, weight, pnl_pct, shares}. `kind` ∈ {stop_breach, deterioration_exit,
    sell_signal_exit, risk_off_derisk}. `shares` (additive, protective-email Batch 1) is the
    count the alert tells the owner to sell, None when the alert prints none (an unsized
    breach, a deterioration EXIT whose count couldn't be read); a stop breach also carries `gap_pct`. An empty
    `alerts` list means "nothing to act on" — the caller sends no email. Never raises;
    faults are collected in `errors`. Sell-cards Batch 3 (additive): each alert carries
    `broker_line` (Robinhood's dated share count when it differs from the journal's, else
    None); the result carries `broker_only` (Robinhood-only positions, [] = checked, none;
    None = the check couldn't run) and `broker_unchecked_line`.

    `ctx` (optional, mirrors `compute_morning_picks`): a `_build_context` result the
    caller already built for the same `today` (the 09:45 scan lane passes its own, so
    the exit box re-reads the book without a second load). Omitted = built here, as
    before. This function writes nothing.

    `now_et` (optional aware datetime; None -> `market_time.now_et()`): the clock a stop
    breach's sell timing is decided at (`stop_breach_timing`, StopBreachNextOpenInSession):
    the 08:00 email says "today's open", a breach seen in session says "now" or "watch the
    close". A breach alert carries the decision as `breach_timing`.

    `fetch_quote` / `fetch_range` (optional, keyword-only; None -> Finnhub's quote /
    Yahoo's one-session High-Low from `data`): the behind-close guard's two reads
    (PremarketBehindPrevCloseGuard). On a morning a held name's price history ends exactly
    one session before the expected one, a Finnhub price for the missing session, bounded
    by Yahoo's range, may judge that name's STOP; the payload's `behind_close_checks` says
    what it did (None = couldn't run, `{}` = no behind names). A breach found this way is
    a normal stop_breach alert carrying `price_basis` / `judged_session`. It writes nothing.
    """
    today = today or datetime.now(_ET).date()
    _now = now_et if now_et is not None else _market_time.now_et()
    if ctx is None:
        ctx = _build_context(today)
    built_at = datetime.now(_ET).isoformat()
    if not ctx.get("ok"):
        # `reason` rides along so the cron can tell a DB outage (email the
        # owner: the scan did NOT run) from an empty book (stay quiet).
        return {"alerts": [], "built_at": built_at, "errors": ctx.get("errors", []),
                "reason": ctx.get("reason")}

    errors = list(ctx["errors"])
    port_df, held_data = ctx["port_df"], ctx["held_data"]
    spy_6mo, spy_1y, vix, fragility = ctx["spy_6mo"], ctx["spy_1y"], ctx["vix"], ctx["fragility"]

    # Sell-check-unread C4: which held names / checks this scan did NOT really run.
    # Decision-only modules; each is wrapped so it can never raise the engine. A
    # failure reads LOUD, never clean: coverage None = unverified, the deterioration
    # basis falls to "depth_only", the regime to an all-unread read.
    try:
        coverage = protective_coverage.price_coverage(
            ctx.get("held_tickers"), held_data, port_df,
            expected_session=protective_coverage.expected_session(today, lane="premarket"))
    except Exception:
        coverage = None
    # PremarketBehindPrevCloseGuard: a held name exactly one session behind gets its STOP
    # judged on a second source's price for the missing session (stop-breach decision and its
    # wording only; port_df, the frames and every stored row are never touched). None =
    # couldn't run (a guard fault reads as no guard, never as a clean check).
    try:
        behind_close_checks = _behind_close_guard.check_behind(
            coverage, port_df, now_et=_now,
            fetch_quote=fetch_quote or fetch_finnhub_quote_or_none,
            fetch_range=fetch_range or fetch_session_range,
            quote_ready=finnhub_quote_ready())
    except Exception:
        behind_close_checks = None
    try:
        det_basis = protective_coverage.deterioration_basis(spy_6mo)
    except Exception:
        det_basis = "depth_only"
    try:
        regime = regime_read.read_regime(spy_1y, vix)
    except Exception:
        regime = regime_read.read_regime(None, None)
    deterioration_error = None
    risk_off_error = None

    # ── Protective signals (same rules as the Brief, single-surface) ──────────
    alerts: list[dict] = []
    reduced: set[str] = set()

    # 1. Stop breaches (highest priority).
    for _, row in port_df.iterrows():
        gap = _f(row.get("Gap to Stop (%)"))
        if gap is None:
            continue
        t = str(row.get("Ticker", "")).upper()
        _bv = None
        if gap > 0:
            # Above its stop on the history's last close. A name one session behind may still
            # have closed below it on the missing session: the guard's price decides (a USED
            # check whose price breaches); anything else keeps today's "no breach".
            _bv = _behind_close_guard.breach_view(behind_close_checks, t, row)
            if _bv is None:
                continue
            row, gap = _bv["row"], _bv["gap"]   # the LOCAL copy; port_df is untouched
        shares = _trim_sizing.exact_shares(row)
        _bt = _stop_breach_timing.decide_for_row(row, _now)
        _stop_alert = {
            "kind": "stop_breach", "ticker": t, "action": _stop_breach_timing.action(_bt),
            # EmailStopNoRecheck: states the live re-check (🏠 Home resolves a breach above
            # stop + STOP_RECOVERY_MARGIN_PCT); an unsized / unknown-stop alert keeps the old text.
            "directive": _protective_resend.stop_breach_directive(
                t, _trim_sizing.fmt_shares(shares), _f(row.get("Stop")), timing=_bt),
            "why": _stop_breach_text.breach_why(
                (_bv["price"] if _bv is not None else _f(row.get("Price"), 0)),
                _f(row.get("Stop"), 0),
                row.get("Stop Type", row.get("Stop Source", "")), gap),
            "trigger": _stop_breach_timing.trigger(_bt),
            "weight": _f(row.get("Weight (%)")), "pnl_pct": _f(row.get("P&L (%)")),
            "breach_timing": _bt,
            # Additive (protective-email Batch 1): the re-send decision's size, and the
            # gap the 09:45 exit box re-checks against `util.stop_recovery_state`.
            "shares": shares if shares and shares > 0 else None, "gap_pct": gap,
        }
        if _bv is not None:
            # Judged on the guard's price: the basis and the session it describes.
            _stop_alert["price_basis"] = ("finnhub_official_close"
                                          if _bv["basis"] == _behind_close_guard.OFFICIAL_CLOSE
                                          else "finnhub_last_trade")
            _stop_alert["judged_session"] = _bv["session"].isoformat()
        alerts.append(_stop_alert)
        # B1: a conditional ("watch the close") stop sells nothing today, so it does not
        # claim the name: a deterioration EXIT on it is still built below and `fold` carries
        # the stop's sentence on that card.
        if not conditional_exit.is_conditional(_stop_alert):
            reduced.add(t)

    # 1b. Split-safety gate (D1): a ticker whose stored avg_cost is currently
    # unreliable (an unaccounted split) can have classify_deterioration_tier's
    # `escalate` leg (price < avg_cost) fire on an otherwise-legitimate TRIM,
    # turning it into an unwarranted EXIT with no real deterioration behind
    # it. R5 C4: the set is decided ONCE in `_build_context` (journal-aware, raw
    # holdings Shares) and shared with the picks Brief; only a ctx without the key
    # (a test double, an older caller) recomputes it here from port_df's own columns.
    _sf = ctx.get("split_flagged")
    if isinstance(_sf, set):
        split_flagged: set[str] = set(_sf)
    else:
        split_flagged = _compute_split_flagged(_split_rows_port(port_df), None, errors)
    split_withheld_msg = split_detector.split_withheld_message(sorted(split_flagged))
    if split_withheld_msg:
        errors.append(split_withheld_msg)

    # 2. Deterioration EXIT only (TRIM/WATCH excluded by the protective scope).
    try:
        det = deterioration_signals(port_df, held_data, spy_6mo, split_flagged=split_flagged)
    except Exception as e:
        det = []
        deterioration_error = str(e)
        errors.append(f"deterioration_signals failed: {e}")

    # composite_score enrichment for exit_signals capture (all tiers, not just
    # the EXIT-only protective-email scope below) — mirrors app.py:4143-4149.
    # Values pass through _f() (NaN-safe) rather than the raw Series value: a
    # withheld holding's Score is an honest NaN (portfolio.py:589-634), and a
    # raw NaN reaching save_exit_signals_batch's upsert raises inside
    # httpx's JSON encoder (allow_nan=False), silently dropping the ENTIRE
    # batch for every held ticker that day — see 2026-10-02 review C1.
    composite_map = (
        {k: _f(v) for k, v in port_df.set_index("Ticker")["Score"].to_dict().items()}
        if "Ticker" in port_df.columns and "Score" in port_df.columns
        else {}
    )
    for d in det:
        d["composite_score"] = composite_map.get(str(d.get("ticker", "")).upper())

    # Daily analyst-target consensus snapshot (log-only, Phase 1 — no alert
    # reads this yet). Reuses the already-loaded bundles; zero extra API cost.
    # Skips stale-cache-served bundles so persisted history never mixes in a
    # bundle_cache fallback value (would contaminate a future day-over-day
    # comparison — see the INTC staleness incident precedent).
    analyst_target_snapshots: list[dict] = []
    for t, bundle in held_data.items():
        if bundle.get("stale_as_of") is not None:
            continue
        fin = bundle.get("financials") or {}
        target_mean = _f(fin.get("analyst_target"))
        if target_mean is None:
            continue
        analyst_target_snapshots.append({
            "ticker": t,
            "snapshot_date": today.isoformat(),
            "target_mean": target_mean,
            "num_analysts": fin.get("num_analyst_opinions"),
            "info_source": bundle.get("info_source"),
        })

    # Score history capture — roadmap B1, docs/plans/score-history-capture.md
    # §1a. Log-only: nothing reads this yet, never influences `alerts` above.
    # Reuses composite_map/held_data already built for this run — zero extra
    # API calls, zero extra bundle loads. Skips stale-cache-served bundles for
    # the same reason the analyst_target_snapshots loop above does (a
    # bundle_cache-served value would contaminate the decay history this
    # feature exists to build). A split-flagged ticker is captured NORMALLY,
    # NOT skipped alongside split-withheld deterioration signals: the split
    # guard exists because an unaccounted split corrupts the stored avg_cost,
    # which classify_deterioration_tier's escalate leg reads directly — but
    # avg_cost feeds none of the four pillars, which all derive from the
    # provider's already split-adjusted price series, fundamentals, valuation,
    # and news. Skipping capture here would punch false gaps into this table
    # for an avg_cost reason unrelated to the score.
    price_map = (
        port_df.set_index("Ticker")["Price"].to_dict()
        if "Ticker" in port_df.columns and "Price" in port_df.columns else {}
    )
    score_history_rows: list[dict] = []
    for t, bundle in held_data.items():
        if bundle.get("stale_as_of") is not None:
            continue
        comp = _f(composite_map.get(t))
        if comp is None:
            continue
        score_history_rows.append({
            "ticker": t,
            "score_date": today.isoformat(),
            "composite": comp,
            "t_score":  t_score_or_none(_f(bundle.get("t_score")), bundle),
            "bq_score":  bq_score_or_none(_f(bundle.get("bq_score")), bundle),
            "val_score": val_score_or_none(_f(bundle.get("val_score")), bundle),
            "s_score":   sentiment_value_or_none(_f(bundle.get("s_score")), bundle),
            "bq_available":  bool(bundle.get("bq_available", bundle.get("fundamentals_available", True))),
            "val_available": bool(bundle.get("val_available", True)),
            "price": _f(price_map.get(t)),
            "source": "cron",
        })

    # Owner ruling 7 (sell-cards Batch 3): the Sell signal that rides on an EXIT card is
    # built by the same function the Brief uses, from the same port_df columns.
    _sell_riders: dict = {}
    try:
        for _, _sr_row in port_df.iterrows():
            _rider = sell_card_owner.sell_rider(_sr_row.get("Signal"), _f(_sr_row.get("Score")))
            if _rider is not None:
                _sell_riders[str(_sr_row.get("Ticker", "")).upper()] = _rider
    except Exception:
        _sell_riders = {}
    _exit_shares: dict = {}
    try:
        for _, _es_row in port_df.iterrows():
            _es_n = _trim_sizing.exact_shares(_es_row)
            if _es_n > 0:
                _exit_shares[str(_es_row.get("Ticker", "")).upper()] = _es_n
    except Exception:
        _exit_shares = {}
    for d in det:
        if d.get("tier") != "EXIT":
            continue
        t = str(d.get("ticker", "")).upper()
        if t in reduced:
            continue
        _exit_why = (f"Drawdown-from-peak {d.get('dd_from_peak_pct')}% past the EXIT floor "
                     f"({d.get('exit_floor')}%); P&L {d.get('pnl_pct')}%, "
                     f"weight {d.get('weight_pct')}%.")
        if t in _sell_riders:
            _exit_why += " " + sell_card_owner.rider_text(_sell_riders[t])
        # LadderPeakJournal: a peak on a fallback basis is disclosed, never hidden (U8).
        _peak_note = sell_card_owner.peak_caveat(d.get("peak_basis"), t)
        if _peak_note:
            _exit_why += " " + _peak_note
        # D2 / A4 (SellSignalEitherOr): the same words the Brief card says, with the exact count
        # (the book's, else the payload's; None = unreadable: "Sell all of T", no count)
        _det_sh = _exit_shares.get(t)
        if _det_sh is None:
            _p_sh = _trim_sizing.exact_shares({"Shares": d.get("shares")})
            _det_sh = _p_sh if _p_sh > 0 else None
        _det_lead = (f"Sell all {_trim_sizing.fmt_shares(_det_sh)} {share_word(_det_sh)} of {t}"
                     if _det_sh is not None else f"Sell all of {t}")
        alerts.append({
            "kind": "deterioration_exit", "ticker": t, "action": "SELL — Deterioration Exit",
            "directive": (f"{_det_lead}: down {d.get('dd_from_peak_pct')}% from its peak and "
                          f"below its {d.get('trend_ma')}-day trend."),
            "why": _exit_why,
            "trigger": f"Deterioration exit: sell {_act_window.act_by_phrase(_now)}.",
            "weight": d.get("weight_pct"), "pnl_pct": d.get("pnl_pct"),
            "shares": _det_sh,
        })
        reduced.add(t)

    # SellSignalEitherOr C5: a held Strong Sell whose confirmed report is inside the earnings window
    # is sold in full, the same call the Brief's Act Today card makes (`sell_signal_trim.decide`,
    # no journal here, so the count is all of the shares held). A name already sold by a stop
    # breach or a deterioration EXIT (`reduced`) gets no second alert. The Sell TRIM is never
    # emailed (EmailNoSellTrim, logged): this engine has no partial-size alert kinds.
    try:
        _ss_view = sell_signal_trim.read_view(held_data, today, _now)
        if _ss_view is None:
            # every name then reads an unconfirmed date (never an exit): say the check didn't run
            errors.append("sell-signal earnings read failed: a Strong Sell's pre-report exit "
                          "couldn't be checked")
        for _, _ss_row in port_df.iterrows():
            _ss_t = str(_ss_row.get("Ticker", "")).upper()
            if not _ss_t or _ss_t in reduced or not sell_card_owner.is_sell_signal(
                    _ss_row.get("Signal")):
                continue
            _ss_dec = sell_signal_trim.decide(
                _ss_t, _ss_row, (_ss_view or {}).get(_ss_t), None, _now)
            if _ss_dec.get("mode") != sell_signal_trim.MODE_EXIT:
                continue
            _ss_card = sell_signal_trim.build_card(
                _ss_t, _ss_row, _ss_dec, cond_stop=False, stop_usable=False, now_et=_now)
            if _ss_card is None:
                continue
            alerts.append({
                "kind": sell_signal_trim.KIND_EXIT, "ticker": _ss_t,
                "action": _ss_card["action"], "directive": _ss_card["directive"],
                "why": _ss_card["why"], "trigger": _ss_card["trigger"],
                "weight": _ss_card.get("weight"), "pnl_pct": _ss_card.get("pnl_pct"),
                "shares": _ss_card.get("shares"),
            })
            reduced.add(_ss_t)
    except Exception as _ss_e:   # noqa: BLE001 - a fault here must not take the email down
        errors.append(f"sell-signal exit check failed: {type(_ss_e).__name__}")

    # B1 fold (the Brief's `_act_today` runs the same function at the same point): a conditional
    # stop whose name has a deterioration EXIT alert is dropped and its sentence rides on the
    # EXIT alert (`stop_watch`, appended to `trigger`). It runs before the risk-off step, so the
    # email and Home name the same top-beta names. This engine has no Sell / TRIM alert kinds, so a
    # conditional stop on a Sell-only or TRIM-only name stays its own stop alert here (named
    # residual, docs/plans/b1-conditional-exit.md).
    alerts = conditional_exit.fold(alerts)

    # 3. Risk-off de-risk (lowest priority). Brief consolidation C2: the exclusion is
    # the ONE shared rule Home uses (`risk_off_pool.full_exit_names`: a stop breach or
    # a deterioration EXIT; = `reduced` above plus any EXIT-tier name), so the email
    # and 🏠 Home name the same top-beta names.
    try:
        risk_off = exit_advisor.assess_risk_off_derisk(
            port_df, held_data, fragility=fragility, spy_trend_df=spy_1y,
            vix_level=vix, exclude_tickers=_risk_off_pool.full_exit_names(alerts, det),
        )
    except Exception as e:
        risk_off = []
        risk_off_error = str(e)
        errors.append(f"assess_risk_off_derisk failed: {e}")
    # RiskOffCompoundsAcrossSessions C2: the same pace Home makes, BEFORE C1's netting: a name whose
    # risk-off trim was sold on an earlier session gets no card until SPY is 5% below that
    # session's close (or 40 sessions pass). Runs only when the ctx carries the exit_signals read
    # (`_build_context` sets it; a ctx built by hand without it keeps the old behaviour). A held
    # name writes no RISK_OFF row (it is not in `risk_off`). Failure keeps every card.
    _ro_held: list = []
    _ro_held_tickers = None   # None = not wired, or an input couldn't be read
    if "risk_off_signals" in ctx:
        try:
            _ro_sig = ctx.get("risk_off_signals")
            risk_off, _ro_held, _ro_checked = _risk_off_pace.pace(
                risk_off, trades_df=ctx.get("trades_df"),
                journal_unread=(ctx.get("trades_read") is False),
                signals_df=_ro_sig,
                signals_unread=(ctx.get("risk_off_signals_read") is False or _ro_sig is None),
                spy_df=spy_1y, today=today)
            if _ro_checked:
                _ro_held_tickers = sorted(h["ticker"] for h in _ro_held)
        except Exception as _ro_pace_e:   # noqa: BLE001 - fail-safe: keep every card
            _ro_held = []
            _ro_held_tickers = None
            errors.append(f"risk-off pace failed: {type(_ro_pace_e).__name__}")
    # RiskOffRepeatsAfterLog C1: the same netting Home makes, before the sub-share drop: a trim
    # already followed (a logged SELL in today's sale window) is not proposed again. A ctx with no
    # journal key and no `trades_read` flag keeps the old behaviour. Failure keeps every card.
    _ro_done: list = []
    try:
        _ro_first, _ro_last = _risk_off_session.sale_window(today)
        _ro_sold = _sold_today_mod.net_shares_sold_between(ctx.get("trades_df"), _ro_first, _ro_last)
        # A journal that was passed but can't be parsed (`_ro_sold` None) is unread too.
        _ro_unread = (ctx.get("trades_read") is False
                      or (ctx.get("trades_df") is not None and _ro_sold is None))
        _ro_settled, _ro_done = _risk_off_session.settle(
            risk_off, _ro_sold, unread=_ro_unread, when=_risk_off_session.when_word(today))
        if _ro_settled != risk_off:   # nothing to net: keep the caller's own list and dicts
            risk_off = _ro_settled
        # C2: re-append a pace rider that settle's remainder clause replaced (see keep_riders)
        _ro_kept = _risk_off_pace.keep_riders(risk_off)
        if _ro_kept != risk_off:      # a rider was re-appended: otherwise keep the caller's list
            risk_off = _ro_kept
    except Exception as _ro_sess_e:   # noqa: BLE001 - fail-safe: keep every card
        _ro_done = []
        errors.append(f"risk-off session settle failed: {type(_ro_sess_e).__name__}")
    # Batch 1d (RiskOffEitherOr): the same drop Home makes: a name whose 25% is under one whole
    # share gets no card; the payload carries the disclosure line (`risk_off_subshare`).
    risk_off, _ro_subshare = exit_advisor.split_subshare(risk_off)
    for c in risk_off:
        c["composite_score"] = composite_map.get(str(c.get("ticker", "")).upper())
        alerts.append({
            "kind": "risk_off_derisk", "ticker": c.get("ticker"),
            "action": c.get("action", "TRIM — Risk-Off"),
            "directive": c.get("directive", ""), "why": c.get("why", ""),
            "trigger": c.get("trigger", ""), "weight": c.get("weight"),
            "pnl_pct": c.get("pnl_pct"),
            # the int the directive prints (None when it printed no count)
            "shares": (c.get("trim_shares") if (c.get("trim_shares") or 0) > 0 else None),
        })

    # A protective alert is never hidden because its price was weak (U-H): a name
    # priced from a saved copy, or from a history that ends before the expected
    # session, keeps its alert and gains the "check the live price" sentence.
    for _a in alerts:
        if _a.get("price_basis"):
            # Judged on the behind-close guard's price: its own note (the history's end and
            # the price used) replaces the generic "ends before the close" one.
            _lb = next((b.get("last_bar") for b in (coverage or {}).get("behind", [])
                        if b.get("ticker") == str(_a.get("ticker") or "").upper()), None)
            _note = _behind_close_guard.alert_note(
                (behind_close_checks or {}).get(str(_a.get("ticker") or "").upper()), _lb)
        else:
            _note = protective_coverage.alert_note(coverage, _a.get("ticker"))
        if _note is not None:
            _why = _a.get("why") or ""
            _a["why"] = f"{_why} {_note}" if _why else _note

    # RiskOffUnchecked: fragility None on a risk-off day made the call above
    # return [] silently; same inputs, disclosure only (never raises).
    risk_off_unchecked = _risk_off_check.derisk_unchecked(
        fragility, spy_1y, vix, coverage=ctx.get("risk_coverage"))

    # Sell-check 3C C5 (YoungUnprotected): held names the deterioration exit / de-risk trim
    # skipped for too little history. Disclosure only: never an alert, a failure or a
    # fingerprint item. None = couldn't be assessed (the log says "not checked").
    _young_failed = False   # R6 C2: the sightings capture must not read this fallback as "not armed"
    try:
        young = young_coverage.assess(held_data, port_df)
        young_armed = young_coverage.derisk_armed(fragility, spy_1y, vix)
    except Exception:
        young, young_armed = None, False
        _young_failed = True

    # Sell-cards Batch 3 (SellSizeJournalShares, BrokerOnlyUnprotected): the Robinhood
    # count beside each card and the Robinhood-only positions, from the SAME verdict 🏠 Home
    # shows (`decide_drift_banner`'s filtered diff; never a re-diff). Isolated: a snapshot /
    # DB fault leaves `broker_map` None (not checked) and can never abort the alerts.
    broker_map = None
    try:
        _bsnap = db.load_broker_position_snapshot()
        if _bsnap is not None:
            _bk_trades = ctx.get("trades_df") if ctx.get("trades_read") is not False else None
            # WatchlistHeldSetIgnoresBroker B-d: the ONE verdict builder, the same one the buy-side
            # held set reads (`broker_held.drift_verdict`), so F-323's "Not protected" lines and the
            # held names can't disagree. One strict cash read and one connection read; no `price_map`
            # (the protective email prints no dollar impact). Not flagged, it is HEAD's verdict.
            try:
                _bk_cash = db.load_account_cash_or_none()
            except Exception:
                _bk_cash = None
            _bk_verdict = broker_held.drift_verdict(
                _bsnap, ctx.get("holdings_df"), _bk_trades,
                _broker_connection_verdict(_bsnap), _bk_cash, datetime.now(_ET),
                SNAPTRADE_BALANCE_STALE_HOURS)
            broker_map = broker_qty_check.ticker_map(_bk_verdict)
    except Exception as _bk_e:   # noqa: BLE001 - fail-safe: not checked, alerts unaffected
        broker_map = None
        errors.append(f"broker share-count check failed: {type(_bk_e).__name__}")
    for _a in alerts:
        _line = None
        try:
            if broker_map:
                _tk = str(_a.get("ticker") or "").strip().upper()
                _line = broker_qty_check.card_line(
                    broker_map.get(_tk), _tk, conditional_exit.sale_kind(_a),
                    has_size=_protective_resend.alert_shares(_a) is not None)
        except Exception:   # noqa: BLE001 - a raising line must not drop the card
            _line = None
        _a["broker_line"] = _line
    broker_only = None
    if broker_map is not None:
        try:
            _bo = broker_qty_check.unprotected(broker_map)
            _bo_lines = broker_qty_check.unprotected_lines(broker_map)
            broker_only = [{"ticker": u["ticker"], "line": ln} for u, ln in zip(_bo, _bo_lines)]
        except Exception:   # noqa: BLE001 - never raises into the engine
            broker_only = None

    # R6 C2 (ExitSignalFlicker): what this run saw of every held name, for the
    # `exit_tier_sightings` capture. None when the deterioration check raised (`det` is []
    # then, which would read as "assessed, no tier" for every name: never recorded as
    # cleared) or when the inputs could not be built. Never raises into the engine.
    exit_sighting_inputs = None
    if deterioration_error is None:
        # A raised young-coverage read is unknown, never "not armed": None makes every
        # name's risk_off NULL below (the email footer still reads young_armed=False).
        _ro_unranked_names = (None if _young_failed
                              else exit_signal_capture.unranked_tickers(young, young_armed))
        try:
            exit_sighting_inputs = exit_signal_capture.sighting_inputs(
                port_df, held_data, det, split_flagged=split_flagged,
                risk_off_tickers={str(a.get("ticker") or "") for a in alerts
                                  if a.get("kind") == "risk_off_derisk"},
                # the de-risk check ran: it did not raise and its own disclosure is not a dict;
                # a name not ranked for today's trim (armed day, beta unmeasured: the names
                # behind `young_coverage.risk_off_unranked_text`) records NULL, not "not named"
                risk_off_checked=(risk_off_error is None
                                  and not isinstance(risk_off_unchecked, dict)
                                  and _ro_unranked_names is not None),
                risk_off_unranked=(_ro_unranked_names if _ro_unranked_names is not None else ()),
                basis=det_basis, built_at=_now)
        except Exception as _es_e:   # noqa: BLE001 - capture input, never an engine fault
            exit_sighting_inputs = None
            errors.append(f"exit sighting inputs failed: {type(_es_e).__name__}")

    # One voice per name (see `risk_off_pace.settle_lines`): a done / held name with another sale
    # among this email's alerts says that sale stands, not "Hold the rest".
    _ro_done_text, _ = _risk_off_pace.settle_lines(
        _ro_done, _ro_held,
        _risk_off_pace.names_with_other_sale(
            alerts, [], [d["ticker"] for d in _ro_done] + [h["ticker"] for h in _ro_held]),
        when=_risk_off_session.when_word(today))

    return {
        "alerts": alerts, "built_at": built_at, "errors": errors,
        "risk_off_unchecked": risk_off_unchecked,
        # Additive (batch 1d, RiskOffEitherOr): why a top-beta name got no risk-off alert (25%
        # of it is under one whole share), or None. The premarket footer prints it; disclosure
        # only: never an alert, a failure or a fingerprint item.
        "risk_off_subshare": exit_advisor.risk_off_subshare_text(_ro_subshare),
        # Additive (RiskOffRepeatsAfterLog C1): the "no further trim today" line for names
        # today's logged sales already cover, or None. Always present; the premarket footer
        # prints it, disclosure only.
        "risk_off_done": _ro_done_text,
        # Additive (RiskOffCompoundsAcrossSessions C2): the names whose next risk-off trim is held
        # across sessions (sorted; [] = checked, none; None = not wired / couldn't be read). The
        # held line rides `risk_off_done` above; a held name writes no RISK_OFF row.
        "risk_off_held_tickers": _ro_held_tickers,
        # Additive (R6 C2): see `exit_sighting_inputs` above; None = not captured this run.
        "exit_sighting_inputs": exit_sighting_inputs,
        # Additive (sell-cards Batch 3): Robinhood-only positions ([] = checked, none;
        # None = the check couldn't run) and the email footer line for a check that
        # couldn't run while the email carries a share-sized alert (U6).
        "broker_only": broker_only,
        "broker_unchecked_line": broker_qty_check.unchecked_line(broker_map, alerts),
        "manual_stops_unreadable": bool(ctx.get("manual_stops_unreadable")),
        "held_stop_notes": list(ctx.get("held_stop_notes", [])),
        # Additive (YahooCloseLagNoFallback C2): the email footer's own lines; copied only when
        # the ctx has them, so a hand-built ctx falls back to `held_stop_notes` in the lane.
        **({"held_stop_footer_lines": list(ctx["held_stop_footer_lines"])}
           if isinstance(ctx.get("held_stop_footer_lines"), list) else {}),
        # Additive (R5 C9b): the split-screen lines for the email footer; a ctx built by hand
        # without the key reads as [].
        "manual_stop_split_lines": list(ctx.get("manual_stop_split_lines", [])),
        "held_stops_failed": ctx.get("held_stops_failed"),
        # Additive (#26 C3c): the premarket lane's saved-floor heartbeat inputs
        "held_stops": ctx.get("held_stops"),
        "held_stop_floors_readable": ctx.get("held_stop_floors_readable"),
        # Additive (SlidingStop C3): the premarket lane's saved-carry heartbeat input
        "held_stop_carry": ctx.get("held_stop_carry"),
        "held_stop_carry_readable": ctx.get("held_stop_carry_readable"),
        "held_stop_journal_readable": ctx.get("held_stop_journal_readable"),
        "held_stop_journal_sigs": ctx.get("held_stop_journal_sigs"),
        "held_stop_session_closes": ctx.get("held_stop_session_closes"),
        # Additive — full WATCH/TRIM/EXIT + RISK_OFF signal lists (composite_score
        # attached above) for exit_signals capture. Never used to build `alerts`
        # above; the EXIT-only/risk_off email scope is unchanged.
        "all_deterioration_signals": det,
        "risk_off_signals": risk_off,
        # Additive — daily analyst-target consensus snapshot per held ticker,
        # log-only (Phase 1). Never used to build `alerts` above.
        "analyst_target_snapshots": analyst_target_snapshots,
        # Additive — daily composite/pillar snapshot per held ticker, log-only
        # (roadmap B1). Never used to build `alerts` above.
        "score_history": score_history_rows,
        # D1 — tickers whose deterioration signals were withheld this run
        # because their cost basis is currently unreliable (an unaccounted
        # split). The caller MUST treat a non-empty list as reportable on its
        # own — render_alert_email requires alerts/velocity_alerts to be
        # non-empty to be called at all, so a split-withheld-only run would
        # otherwise send NO email and disclose nothing (the exact silent-
        # filter this finding exists to close).
        "split_withheld": sorted(split_flagged),
        # Additive -- news_feed.feed_state over the held bundles this run loaded
        # (None = no bundles). The cron reddens the heartbeat on an outage.
        "news_feed": news_feed.feed_state(held_data),
        # Additive (RiskListwiseYoung C2): the book risk series' young-holding
        # coverage (None = not built); the premarket lane logs it and footers it.
        "risk_coverage": ctx.get("risk_coverage"),
        # Additive (sell-check-unread C4): `coverage` None = couldn't verify (never
        # "clean"); `deterioration_basis` "full" | "depth_only"; the two *_error
        # fields hold the raised engine's message (None = it ran); `regime_read` is
        # the per-leg risk-off read; `fragility_severity` is for the cron log line.
        "coverage": coverage,
        # Additive (PremarketBehindPrevCloseGuard): None = the guard couldn't run, `{}` = no
        # behind names, else {TICKER: check}; the premarket lane words it in the failure line,
        # the footer and the log.
        "behind_close_checks": behind_close_checks,
        "deterioration_basis": det_basis,
        "deterioration_error": deterioration_error,
        "risk_off_error": risk_off_error,
        "regime_read": regime,
        "fragility_severity": (fragility.get("severity")
                               if isinstance(fragility, dict) else None),
        # Additive (sell-check 3C C5, YoungUnprotected): `young_coverage.assess` result
        # (None = couldn't be assessed) and whether the de-risk check is armed. The
        # premarket lane prints the footer lines and a log line; never a failure.
        "young_coverage": young,
        "young_coverage_armed": young_armed,
        # Additive (sell-check 3C C8, BenchmarkBarAge): the regime legs whose last bar was
        # too old to count (`[]` = fresh), already applied to the inputs above. The
        # premarket lane logs it and footers `benchmark_age.note`.
        "benchmark_stale": ctx.get("benchmark_stale"),
        # Additive ((1b) SellInputsNotice C4, DetSpy6moBarAge): `benchmark_age.frame_age` of the
        # S&P 500 6-month history the deterioration exits read (None = fresh / undated / depth-only).
        # The premarket lane logs it and footers `benchmark_age.exit_note`; never a failure.
        "spy_6mo_age": ctx.get("spy_6mo_age"),
    }


def _read_market_context() -> dict:
    """The index read behind the headless market context. RAISES on a failed
    fetch (the caller keeps its tone_available=False flat fallback).

    ``tone_read_at`` is the ET datetime of THIS read -- the Watchlist email's
    footer prints it, so the time shown is the time the tone was really read
    (shared-entry-check chunk 5)."""
    from stock_analyzer.data import fetch_market_indices
    _idx = fetch_market_indices()
    _sp = next((i for i in _idx if i.get("short") == "S&P 500"), None)
    _nq = next((i for i in _idx if i.get("short") == "NASDAQ"), None)
    _sp_pct = float(_sp["change_pct"]) if _sp else 0.0
    return {
        "tone": classify_tone(_sp_pct),
        "sp500_pct": _sp_pct,
        "nasdaq_pct": float(_nq["change_pct"]) if _nq else 0.0,
        # YfBatchDropsTicker C2: the NASDAQ row actually read (a missing row left 0.0 above).
        "nasdaq_available": _nq is not None,
        "leading_sectors": [],
        "tone_available": _sp is not None,
        "tone_read_at": datetime.now(_ET),
    }


def _read_trend_state() -> dict:
    """ONE S&P 500 trend read for a run (entry-holds Batch A1): the shared network fetch
    (`market_trend_fetch.fetch_read`, which never raises) for the last completed session before
    now, run through `trend_hold.state_from`. Its own try: a fetch that raises or returns None is
    the `unknown` state (a `trend_unread` hold and a red lane), never a crash and never
    a clear. When the S&P 500 has no close ON the as-of session the state also carries the
    display-only `cause_text` (IndexReadMissingSession C4; the failure line names it). The
    state's values are strings / None, so it rides in `diag` and the entry context as is.
    Never raises."""
    now = datetime.now(_ET)
    try:
        read = market_trend_fetch.fetch_read(market_trend.as_of_session(now))
        result, cause = read["result"], read["cause"]
    except Exception:
        result, cause = None, None
    return trend_hold.state_from(result, now, cause=cause)


def _broker_connection_verdict(snapshot):
    """The SnapTrade connection verdict the held set and F-323 anchor on
    (`broker_connection.decide` over the latest status row; an unreadable row is the "unknown"
    verdict, never flagged). One read per call; never raises."""
    try:
        cap = snapshot.get("captured_at") if isinstance(snapshot, dict) else None
        return broker_connection.decide(
            db.load_latest_broker_connection_status(), now=datetime.now(_ET),
            snapshot_captured_at=cap)
    except Exception:
        return None


def _build_held_for_buys(snapshot, holdings_df, trades_df, cash_rec, today, trades_read, *,
                         price_map=None, bought_today="__read__"):
    """WatchlistHeldSetIgnoresBroker: `{"verdict", "tmap", "held", "conn"}` for one run, from the run's
    ONE snapshot, strict cash row and RAW holdings frame. `held` is `broker_held.held_for_buys`'s dict
    (held None = an unread input: no new buy is offered). `bought_today` defaults to today's journal BUYs
    (`daily_budget.buys_on_et_day` over `trades_df`; None when `trades_read` is False, never the lenient
    empty stand-in). With no snapshot the Robinhood leg is unread and nothing else is read. Never raises."""
    try:
        try:
            tickers = holdings_df["Ticker"].tolist()
        except Exception:
            tickers = None
        rows_unreadable = False
        if bought_today == "__read__":
            bought_today = (_daily_budget.buys_on_et_day(trades_df, today)
                            if trades_read and trades_df is not None else None)
            # the journal WAS read but a row in it can't be totalled (no readable date, share count
            # or price): its own cause, never "the journal couldn't be read"
            rows_unreadable = bool(bought_today is None and trades_read and trades_df is not None)
        if snapshot is None:
            return {"verdict": None, "tmap": None, "conn": None,
                    "held": broker_held.held_for_buys(tickers, bought_today, None, rows_unreadable)}
        conn = _broker_connection_verdict(snapshot)
        st = broker_held.held_state(
            snapshot, holdings_df, trades_df, conn, cash_rec, datetime.now(_ET),
            SNAPTRADE_BALANCE_STALE_HOURS, holding_tickers=tickers, bought_today=bought_today,
            price_map=price_map, rows_unreadable=rows_unreadable)
        return {**st, "conn": conn}
    except Exception:
        return {"verdict": None, "tmap": None, "conn": None,
                "held": broker_held.held_for_buys(None, None, None)}


def _held_unread_error(holdings_df, why) -> str:
    """The engine note for an unreadable held set; for a bad holdings ticker it names the row
    (its position in the holdings frame, never a value)."""
    try:
        if why == broker_held.WHY_BAD_TICKER:
            rows = [i + 1 for i, t in enumerate(holdings_df["Ticker"].tolist())
                    if not isinstance(t, str)]
            if rows:
                return ("held set unreadable: holdings row " + ", ".join(str(r) for r in rows[:5])
                        + " has no readable ticker; every new buy is held until it is fixed")
        return f"held set unreadable ({why}); every new buy is held"
    except Exception:
        return "held set unreadable; every new buy is held"


def _held_check(bh, candidates, journal_held) -> dict:
    """The run's held-set record for the cron: `{"names", "lines", "log", "why"}`. `names` are the
    candidates (the pool the run would have offered with the journal-only held set) the Robinhood leg
    alone removed; `lines` their footer sentences (`broker_held.email_lines`, in the email only when it
    is already being sent); `log` the one log line. Never raises."""
    try:
        held = bh["held"]
        names = broker_held.email_names(candidates, held, journal_held)
        lines = broker_held.email_lines(
            names, bh.get("tmap"), positions_as_of=broker_held.footer_as_of(bh.get("verdict")))
        return {"names": names, "lines": lines,
                "log": broker_held.log_line(held, bh.get("verdict"), bh.get("conn")),
                "why": held.get("why")}
    except Exception:
        return {"names": [], "lines": [], "log": "held for buys: unread (check_failed)", "why": None}


def compute_morning_picks(today: date | None = None, scanner_results=None,
                           ctx: dict | None = None) -> dict:
    """Return {"picks": [...new_picks...], "built_at": <ET iso>, "errors": [...]}.

    The OFFENSE counterpart to compute_protective_alerts: the headless equivalent
    of the Home brief's Grow Today "New Positions to Initiate". Reuses _build_context
    and assembles the SAME inputs build_daily_briefing uses in the app — market
    tone, per-pick composites, and news (derived from the already-loaded bundles) —
    then calls the SAME build_daily_briefing so the gating (tone / composite /
    sector-cap / conflict exclusion) is identical, no logic drift. The caller
    filters to the high-conviction "Go" set and emails it. Empty `picks` → caller
    sends no email. Never raises; faults collected in `errors`.

    Mirrors the app's full input assembly (tone + composites + news + macro
    calendar) so the gating — including the imminent-macro sector suppression —
    matches Grow Today and the email never surfaces a pick the app would suppress.

    `ctx`: pass an already-built `_build_context(today)` result to skip
    rebuilding it here. The `scan` cron lane calls this and
    `compute_watchlist_entries` back-to-back for the SAME `today` — without
    this, each call independently re-fetched the entire held-ticker book
    (bundles + SPY/VIX/risk-free-rate), serially, twice, in one process
    invocation. `None` (default) preserves the old behaviour for every other
    caller (e.g. the `intraday` lane, a separate process on its own `today`).
    """
    today = today or datetime.now(_ET).date()
    built_at = datetime.now(_ET).isoformat()
    if scanner_results is None or getattr(scanner_results, "empty", True):
        out = {"picks": [], "built_at": built_at, "errors": ["no scanner results"]}
        if isinstance(ctx, dict) and ctx.get("ok") and ctx.get("port_df") is not None:
            out["cap_room_frame"] = cap_room.frame_of(ctx["port_df"])   # a Watchlist-only budget still has rooms
        return out

    if ctx is None:
        ctx = _build_context(today)
    if not ctx.get("ok"):
        return {"picks": [], "built_at": built_at, "errors": ctx.get("errors", []),
                "reason": ctx.get("reason")}
    errors = list(ctx["errors"])
    port_df, held_data = ctx["port_df"], ctx["held_data"]
    holdings_df = ctx["holdings_df"]
    spy_6mo, spy_1y, vix, fragility = ctx["spy_6mo"], ctx["spy_1y"], ctx["vix"], ctx["fragility"]
    try:
        portfolio_value = float(port_df["Market Value"].sum()) if not port_df.empty else 0.0
    except Exception:
        portfolio_value = 0.0

    # Market tone (drives the bull-only new-pick gate) — mirrors the app's
    # _market_context assembly (S&P daily move → bull/bear/flat). leading_sectors
    # is left empty headlessly, and it is NOT only thesis flavour: it ranks candidates
    # (daily_briefing._sector_bonus), so the cron picks are ranked without the lift
    # Grow Today adds (CronLeadingSectorsEmpty; disclose-only until ~2027-01-15).
    market_context = {"tone": "flat", "sp500_pct": 0.0, "nasdaq_pct": 0.0, "nasdaq_available": False,
                      "leading_sectors": [], "tone_available": False}
    try:
        market_context = _read_market_context()
    except Exception as e:
        errors.append(f"market tone fetch failed: {e}")

    # Per-pick composites for the top scanner names — mirrors the app's
    # grow-composites loop (load_bundle is what app.load_all wraps). Without these
    # picks fall to "unverified" and never reach the Go set.
    #
    # Built from the RAW holdings list (holdings_df), not held_data.keys() —
    # held_data only contains tickers whose price bundle load SUCCEEDED (see
    # _build_context above: a bundle-load failure is silently dropped, logged
    # to errors, and the ticker never enters held_data). A held ticker whose
    # bundle fails to load would otherwise vanish from "held" here, letting
    # the [D-G] same-index-duplicate ETF screen-out (resolve_etf_candidates
    # below) miss it entirely and email a sibling fund as a new buy while the
    # original is still genuinely held. app.py's own held_tickers (~line 4608)
    # is built the same way, from the raw holdings frame, for the same reason.
    # WatchlistHeldSetIgnoresBroker B-a: the held set is the JOURNAL's holdings + today's logged buys
    # + the names Robinhood holds that the journal doesn't (an unlogged buy), from the ONE drift
    # verdict F-323's "Not protected" line reads (`broker_held`). Every read it needs (the snapshot,
    # the price map, the strict cash row, the connection verdict) is made ONCE here and reused below
    # (net capital, the drift banner). A Robinhood leg that can't be read leaves the journal set
    # (Q3 a, an accepted failed read: the cron log line says so); an unreadable holdings frame or
    # journal HOLDS every new buy (`held_unread`, no pick offered).
    _bsnap = None
    try:
        _bsnap = db.load_broker_position_snapshot()
    except Exception:
        _bsnap = None
    try:
        _price_map = (
            dict(zip(port_df["Ticker"], port_df["Price"]))
            if not port_df.empty and "Ticker" in port_df.columns and "Price" in port_df.columns
            else {}
        )
    except Exception:
        _price_map = {}
    _f255_raw = None
    try:
        # AccountCashTwoState: the strict read, once per run (None = couldn't read). The net-capital
        # block below reuses it; the connection anchor reads its `broker_as_of` stamp.
        _f255_raw = db.load_account_cash_or_none()
    except Exception:
        _f255_raw = None
    _bh_trades_read = ctx.get("trades_read") is not False
    _bh = _build_held_for_buys(
        _bsnap, holdings_df, ctx.get("trades_df") if _bh_trades_read else None,
        _f255_raw, today, _bh_trades_read, price_map=_price_map)
    _raw_held = {
        str(t).strip().upper() for t in holdings_df["Ticker"].tolist() if str(t).strip()
    }
    if _bh["held"]["held"] is None:
        errors.append(_held_unread_error(holdings_df, _bh["held"]["why"]))
    # a None held (unread inputs) holds the whole day: the candidate pool and the ETF screen then
    # read the raw holdings (what they always read); `held_unread` below holds every entry
    held_set = set(_bh["held"]["held"]) if _bh["held"]["held"] is not None else _raw_held
    try:
        rfr = fetch_risk_free_rate()
    except Exception:
        rfr = 0.045
    try:
        _journal_pool = (scanner_results[~scanner_results["Ticker"].str.upper().isin(_raw_held)]
                         .head(GROW_CANDIDATE_POOL)["Ticker"].tolist())
    except Exception:
        _journal_pool = []
    try:
        _top = (scanner_results[~scanner_results["Ticker"].str.upper().isin(held_set)]
                .head(GROW_CANDIDATE_POOL)["Ticker"].tolist())
    except Exception:
        _top = []
    grow_composites: dict = {}
    for _tc in _top:
        _t = str(_tc).strip().upper()
        if not _t:
            continue
        try:
            grow_composites[_t] = load_bundle(_t, "6mo", spy_df=spy_6mo, rfr=rfr)
        except Exception:
            continue

    # News from the already-loaded bundles (held + composites) so _cross_reference
    # still suppresses negative-news conflicts — no extra network calls. Via
    # the SAME helper as the app's Brief (B-M7). It also keeps held news under
    # its own cap: merging both into one top-20 let fresh candidate headlines
    # push a held stock's negative news out of Act Today's critical-news check.
    try:
        from stock_analyzer.data import curate_brief_news
        news_items = curate_brief_news(held_data, grow_composites)
    except Exception:
        news_items = []

    # Macro calendar — MUST pass it, else the imminent-HIGH-impact-event sector
    # gate is disabled headlessly and the buy email could surface a pick the app
    # would suppress on a binary-catalyst day (FOMC/CPI/jobs). The static
    # backbone gives the event dates even without a FRED key. (Streamlit-free.)
    # Buy-check C4m: None = the calendar could not be built (never `[]`, which
    # means "checked, no event"): Grow Today holds the whole day
    # (`macro_unread`) and the Watchlist lane holds every name. The SAME name
    # feeds build_daily_briefing and entry_context below, so the two emails of a
    # run can never disagree about one read.
    macro_events = None
    try:
        import os as _os
        from stock_analyzer.macro_calendar import build_macro_calendar
        macro_events = macro_read.events_or_none(build_macro_calendar(
            port_df, fred_key=(_os.environ.get("FRED_API_KEY") or None), today=today,
        ))
    except Exception as e:
        errors.append(f"macro calendar failed: {e}")

    # Entry-holds Batch A1: the S&P 500 trend, read ONCE per run. The SAME state feeds
    # build_daily_briefing, `entry_context` (so the Watchlist email of a scan run reads
    # it too) and `diag["trend_hold"]` (the cron's failure line and log line).
    trend_state = _read_trend_state()

    # ClusterWeightUncapped C3: the correlated-group read, built ONCE per run from the SAME
    # holdings the app reads (raw `ctx["held_tickers"]`, strict weights, ET today). The SAME
    # read feeds build_daily_briefing, `entry_context` (so the Watchlist email of a scan run
    # decides from it too) and `diag["group_cap"]` (the cron's log and failure line). An unread
    # read holds every buy (never a pass); an empty book is not_applicable.
    try:
        group_read = group_cap_surfaces.read_for_ctx(ctx, today)
    except Exception:
        group_read = group_cap_surfaces._unread_read()

    # U7 C4: Robinhood's own positions snapshot and the price map the book was valued at are read
    # ONCE per run, so the held set, the net-capital check and the drift verdict see the same
    # snapshot. WatchlistHeldSetIgnoresBroker B-a hoisted those reads (and the strict cash read)
    # above the held set, where they are made with their own try each: a failure is None / {}
    # (= not checked), never a crash.

    # F-255: resolve the SEPARATE net-capital sizing cap the same way the app
    # does, so the emailed buy-list respects it too, not just the interactive
    # surfaces. `db.load_account_cash()` is a pure DB read that works headlessly
    # (no Streamlit dependency). None/inert when unlevered, no cash record, or
    # the record is stale — identical no-op posture to every other caller.
    # U7 C3/C4: the net capital is the LOWER of the journal figure and Robinhood's
    # positions (`effective_capital.resolve`, the same helper the app calls, so
    # the email and the page size from one number). The daily new-position
    # budget (docs/plans/daily-new-position-budget.md) is fed the RAW journal
    # pair + the frame through `_f255_eff["budget_inputs"]`; "unknown" (not
    # "unlevered") on a failed resolution so the budget withholds instead of
    # assuming a basis.
    _f255_acct = None
    _j_net, _j_state = None, "unknown"
    try:
        # AccountCashTwoState: the strict read. None = couldn't read: the basis stays
        # "unknown" (the budget withholds) instead of resolving as "unlevered" and sizing on an
        # unlevered basis. {} = read fine, no cash set: no record, unlevered, as before.
        if _account_cash_state.state(_f255_raw) != _account_cash_state.UNREAD:
            _f255_acct = _f255_raw if _f255_raw else None
            _j_net, _j_state = _margin_mod.resolve_net_capital(
                portfolio_value, _f255_acct, ACCOUNT_CASH_STALE_DAYS, datetime.now(_ET)
            )
    except Exception:
        _j_net, _j_state = None, "unknown"
    _f255_eff = _effective_capital.resolve(
        portfolio_value, _f255_acct, _j_net, _j_state, _bsnap,
        ctx.get("holdings_df"), _price_map, datetime.now(_ET),
        trades_df=ctx.get("trades_df"),
        cash_check=_cash_as_of.decide(_f255_acct),
        leverage_ctx=_leverage_tier_ctx(ctx, datetime.now(_ET)),
    )
    _f255_net_cap, _f255_basis = _f255_eff["net"], _f255_eff["state"]

    # ETF new-pick candidate pool (ETF-support Phase 2b) — resolves the
    # owner-curated etf_registry table + the currently-held book into the
    # day's not-held ETF candidates, then attaches each one's bundle (the
    # same load_bundle call every other candidate here already uses — no new
    # fetch mechanism). A registry resolution failure (table unseeded/DB
    # offline) resolves to None, which _grow_today treats as a clean no-op —
    # this lane must never fail the whole morning-picks computation.
    etf_candidates_for_grow: "list | None" = None
    _etf_journal_names: list = []   # B-a: the funds the journal-only held set would have offered
    try:
        from stock_analyzer.reference_data import resolve_universe_or_none
        from stock_analyzer import etf_candidates as _etf_candidates_mod
        _etf_registry_payload, _, _etf_registry_err = resolve_universe_or_none("etf_registry")
        _etf_resolved = _etf_candidates_mod.resolve_etf_candidates(_etf_registry_payload, held_set)
        try:
            _etf_jc = _etf_candidates_mod.resolve_etf_candidates(_etf_registry_payload, _raw_held)
            _etf_journal_names = [
                str(_jc.get("ticker", "")).strip().upper()
                for _jc in (_etf_jc if isinstance(_etf_jc, list) else [])
                if _jc.get("kind") != "held_group"]
        except Exception:
            _etf_journal_names = []
        if _etf_resolved:
            etf_candidates_for_grow = []
            for _ec in _etf_resolved:
                if _ec.get("kind") == "held_group":
                    etf_candidates_for_grow.append(_ec)
                    continue
                _et = str(_ec.get("ticker", "")).strip().upper()
                if not _et:
                    continue
                try:
                    _eb = load_bundle(_et, "6mo", spy_df=spy_6mo, rfr=rfr)
                except Exception:
                    # Append with bundle=None rather than dropping the
                    # candidate silently -- etf_newpick_eligible(None, tone)
                    # already correctly returns (False, "ETF data
                    # unavailable"), so a failed load still surfaces honestly
                    # in etf_screened_out instead of vanishing with no trace.
                    _eb = None
                etf_candidates_for_grow.append({**_ec, "bundle": _eb})
        elif _etf_registry_err:
            errors.append(f"etf registry unavailable: {_etf_registry_err}")
    except Exception as e:
        errors.append(f"etf candidate resolution failed: {e}")
        etf_candidates_for_grow = None

    # Beta-gate C2 (G-06 on Grow Today): the portfolio beta and fit state the
    # Watchlist lane reads (compute_watchlist_entries), so both emails hold the
    # same name for the same reason. ctx is ok here, so the book was non-empty.
    # R7 C3 (RiskNoPriceShare): the pair comes from `unpriced_share.beta_fit`, the one G-06
    # producer, so a book whose unpriced holdings (alone or with the young ones) are more than
    # the unmeasured cap reads its beta as unmeasured here exactly as on Home and the Watchlist.
    _beta_fit = _unpriced_share.beta_fit(
        ctx.get("port_risk"), holdings_df.to_dict("records") or [{}], port_df)
    _log_beta_unpriced(_beta_fit, "picks")
    # CronBetaUnreadAppReads step 1: why the book beta is unread, for the scan log only.
    _beta_unread_why = _beta_read_cause.why(
        ctx_ok=True, ctx_reason=None, port_risk=ctx.get("port_risk"),
        risk_coverage=ctx.get("risk_coverage"),
        spy_present=_beta_read_cause.spy_read(ctx.get("spy_6mo")), beta_fit_result=_beta_fit)
    # XcheckGrowTodaySize C2: ONE price cross-check reader for the run, shared with the Watchlist
    # lane (returned as `price_reader`). `build_daily_briefing` reads it only while the S&P 500
    # trend reads clear and only on a full evaluation (a held, weekend, holiday, pre-open or
    # after-close day makes no call); a disputed pick is held there (`price_held_picks`), an
    # unchecked one keeps its size with the "couldn't be checked" note.
    _price_rdr = _price_reader()
    try:
        brief = build_daily_briefing(
            port_df=port_df, alert_list=[], risk_recs=[], news_items=news_items,
            macro_events=macro_events, held_data=held_data, scanner_results=scanner_results,
            portfolio_value=portfolio_value, today=today, market_context=market_context,
            grow_composites=grow_composites, movers=[], spy_df=spy_6mo,
            fragility=fragility, spy_trend_df=spy_1y, vix_level=vix,
            # Sell-check 3C C8: the picks email never reads the key; passed so the kwarg
            # stays in parity with the app's Brief build.
            benchmark_stale=ctx.get("benchmark_stale"),
            # RiskOffUnchecked (C4): the same coverage the protective lane words its
            # note from; this brief's disclosure key is never read by the picks email.
            risk_coverage=ctx.get("risk_coverage"),
            net_capital=_f255_net_cap,
            etf_candidates=etf_candidates_for_grow,
            # 2026-10-11 audit B-H1: the app has always passed trades_df here,
            # which is what builds build_daily_briefing's sold-today set and
            # unions it into _act_blocked. This call never did, so on the cron
            # path a name SOLD THIS MORNING (now not held, therefore eligible)
            # could be emailed as "#1 ENTRY TODAY: buy X" and persisted as a
            # new_pick row. Both the scan and intraday lanes reach this one call
            # via compute_morning_picks, so this single kwarg fixes both emails
            # and this window's ETF same-day-sibling screen-out.
            # Buy-check C5 chunk B (SoldTodayLeak): `ctx["trades_df"]` is the LENIENT
            # frame (an empty stand-in when the strict read failed), which used to
            # read as "nothing sold today". `trades_unread` carries the strict
            # read's outcome (`_build_context`'s `trades_read`): False holds Grow
            # Today's whole day, so the emailed buy-list never lists a name sold
            # this morning on a day the journal couldn't be read. A ctx without the
            # key (tests, older callers) is not flagged.
            trades_df=ctx.get("trades_df"),
            trades_unread=(ctx.get("trades_read") is False),
            # RiskOffCompoundsAcrossSessions C2: the same pace the protective email and Home
            # make, so a name held across sessions is not emailed as a new pick or an add. A ctx
            # without the keys (tests, older callers) is not wired.
            risk_off_signals=ctx.get("risk_off_signals"),
            risk_off_signals_unread=(ctx.get("risk_off_signals_read") is False),
            beta_fit=_beta_fit,
            trend_state=trend_state,
            # ClusterWeightUncapped C3: the run's group read (the app passes Home's).
            group_read=group_read,
            # R5 C4 (HeadlessBriefSplit): the same split set the protective email
            # withholds on, so this Brief's deterioration read can't block an add on a
            # name whose cost basis is unreliable. A ctx without the set passes None.
            split_flagged=(ctx.get("split_flagged")
                           if isinstance(ctx.get("split_flagged"), set) else None),
            price_check_for=_price_rdr,
            # WatchlistHeldSetIgnoresBroker B-b: the full held set (the journal's RAW holdings, priced
            # or not, today's logged buys, Robinhood-only names). None = unread: Grow Today holds every
            # entry (`held_unread`, after `trades_unread`).
            held_extra=_bh["held"]["held"],
            held_unread=(_bh["held"]["why"] if _bh["held"]["held"] is None else None),
        )
    except Exception as e:
        return {"picks": [], "built_at": built_at,
                "errors": errors + [f"build_daily_briefing failed: {e}"],
                "price_reader": _price_rdr,
                # C5b: the holdings frame the post-trade rooms read (same `port_df` the Brief used)
                "cap_room_frame": cap_room.frame_of(port_df),
                # The tone/macro reads were already made: the Watchlist email
                # still shares them (one tone read per run).
                "entry_context": {"market_context": market_context,
                                  "macro_events": macro_events,
                                  "trend_state": trend_state,
                                  "group_read": group_read}}

    # build_daily_briefing's tone/new_picks/etc. live nested under "grow_today"
    # (app.py always reads it that way) -- NOT at the top level of `brief`.
    grow = brief.get("grow_today") or {}

    # Book-vs-broker drift verdict — F-252 follow-up (2026-08-24). The suggested
    # share sizes above are computed from `portfolio_value` (this book's own
    # sum), which can silently disagree with what the broker actually shows —
    # and unlike the interactive app, the emailed picks below carry no drift
    # banner at all today. Isolated in its own try/except AFTER
    # build_daily_briefing has already succeeded, so a SnapTrade/DB fault here
    # can never abort pick computation or block the email. `None` flows
    # through as "unknown" — the fail-safe direction for a PUSH surface (see
    # notify._book_drift_banner: only state=="drift" ever renders anything).
    book_drift = None
    try:
        if _bsnap is not None:
            # WatchlistHeldSetIgnoresBroker B-a: the SAME verdict the held set read above
            # (`broker_held.drift_verdict` over the RAW holdings frame, `price_map` passed through, one
            # snapshot read per run). RecTime C4 excusals (certain-after tickers outright, no-fill-time
            # rows on an exact-shares match) are its own; a flagged SnapTrade connection anchors on the
            # primary account's stamp instead of `captured_at`.
            book_drift = _bh["verdict"]
    except Exception:
        book_drift = None

    # Diagnostic so a 0-pick run is self-explaining in the cron log (a flat tape
    # raises the new-pick bar to 78 and caps at 1, a bull tape lets 65+ through —
    # so "0 picks" next to a Home page showing morning picks is usually the tone
    # gate, not a fault). bar=None on bear (new entries suppressed outright).
    _tone = grow.get("tone", "flat")
    # Buy-check C4b: a held day (market move unread / not today's session) has no
    # pick bar and its tone is not a reading; the cron log names the hold.
    _hold = grow.get("entry_hold")
    _bar = (None if _tone == "bear" or isinstance(_hold, dict)
            else (COMPOSITE_BUY if _tone == "bull" else COMPOSITE_BUY_FLAT_DAY))
    diag = {
        "tone":             _tone,
        # _grow_today's bear-day early return carries "sp500_pct" since
        # 2026-10-30 (#20); the market_context fallback is belt-and-braces so a
        # real risk-off move never logs as "S&P n/a".
        "sp500_pct":        grow.get("sp500_pct", market_context.get("sp500_pct")),
        "bar":              _bar,
        # Buy-check C4b / C4m: the hold's check name ("tone_unread" /
        # "tone_not_today" / "macro_unread" / "trades_unread") when Grow Today
        # held every entry, else None.
        "entry_hold":       _hold.get("check") if isinstance(_hold, dict) else None,
        # Entry-holds Batch A1: the run's S&P 500 trend state (hold / clear / unknown, the
        # `trend_hold.state_from` dict). Read by `trend_hold.failure_line` and the cron's
        # "entry trend:" log line; an unknown state reddens the lane.
        "trend_hold":       trend_state,
        # SoldTodayLeak (C5-B): the run's strict journal read (False = unread). A bear
        # day returns before Grow Today's journal hold (entry_hold None), so the cron's
        # failure line reads this too.
        "trades_read":      ctx.get("trades_read"),
        "sector_blocked":   len(grow.get("sector_blocked_picks", []) or []),
        "sector_unknown":   len(grow.get("sector_unknown_picks", [])),
        "macro_blocked":    len(grow.get("macro_blocked_picks", []) or []),
        "composite_short":  len(grow.get("composite_skipped", []) or []),
        "composite_unavail": len(grow.get("composite_unavailable", []) or []),
        # F-302: cleared the gates but the signal check said skip -- held out.
        "news_skipped":     len(grow.get("news_skipped", [])),
        # F-303: earnings within days -- waits for the post-print setup.
        "earnings_waiting": len(grow.get("earnings_waiting", [])),
        # Beta-gate C2: G-06 holds on Grow Today (blocked = ledgered hold,
        # unknown = the beta check couldn't run and the unread leg could bind).
        "beta_blocked":     len(grow.get("beta_blocked_picks", [])),
        "beta_unknown":     len(grow.get("beta_unknown_picks", [])),
        # Buy-check C5 (chunk A): picks held because a holding in their sector
        # couldn't be priced (no gate id, no ledger row).
        "fit_unpriced":     len(grow.get("fit_unpriced_picks", [])),
        # Buy-check C3b: picks held because the next earnings date couldn't be
        # confirmed (no gate id, no ledger row).
        "earnings_unknown": len(grow.get("earnings_unknown_picks", [])),
        # ClusterWeightUncapped C3: the run's group read ({"state", "reason", "as_of"}; an
        # unread state reddens the lane via `group_cap_surfaces.failure_line`) and how many
        # names the cap held (firm) or could not decide, for the zero-pick explainer.
        "group_cap": {"state": group_read.get("state"), "reason": group_read.get("reason"),
                      "as_of": group_read.get("as_of")},
        "group_held": group_cap_surfaces.held_counts(grow)["held"],
        "group_nodecision": group_cap_surfaces.held_counts(grow)["nodecision"],
        # XcheckGrowTodaySize C2: new picks / movers / ETF picks held because their two price
        # sources disagree (`price_held_picks`; a held ADD goes to `entry_held_adds` and is not
        # counted here: its `[xcheck-hold]` log line is the record). Log only.
        "price_held": (len(grow["price_held_picks"])
                       if isinstance(grow.get("price_held_picks"), list) else None),
        # D1 C3 (G-42g): new picks / movers / ETF picks held because their own chart reads EXIT
        # (`deterioration_held_picks`), and those whose chart couldn't be read
        # (`deterioration_unread_picks`, an abstention). None when the key isn't a list. Log only.
        "chart_held": (len(grow["deterioration_held_picks"])
                       if isinstance(grow.get("deterioration_held_picks"), list) else None),
        "chart_unread": (len(grow["deterioration_unread_picks"])
                         if isinstance(grow.get("deterioration_unread_picks"), list) else None),
    }
    # Macro calendar coverage — passes through from _grow_today's LATE-built
    # "macro_coverage_expired" key so the email renderers can show the
    # blind-spot banner when a backbone series has expired.  None means
    # "could not verify"; [] means "verified, nothing expired".  Isolated so
    # a reference_shelf failure here can never abort pick computation.
    macro_coverage = grow.get("macro_coverage_expired")   # may be None or []

    # Built inside `effective_capital.resolve` from the RAW journal net / state
    # (never F-255's reconciled net: a post-sync logged BUY would be subtracted
    # twice) plus the Robinhood frame.
    budget_inputs = _f255_eff["budget_inputs"]
    # FixedPctTrimRepeatsAfterLog C2 (the 09:45 email box): what this Brief's fixed-percent trims
    # settled, so the box drops a TRIM row for a name whose trim is covered or held, says how many
    # shares are left on a part-followed one, and prints the done / held line. None = couldn't read
    # (the box stays as saved: never drops a row on a failed read).
    fixed_trim = None
    try:
        _ft_rows = brief.get("fixed_trim_tier_rows")
        _ft_rest = brief.get("fixed_trim_rest")
        _ft_text = brief.get("fixed_trim_done")
        if isinstance(_ft_rows, list):
            fixed_trim = {
                "settled": sorted({str(r.get("ticker")).upper() for r in _ft_rows
                                   if isinstance(r, dict) and r.get("ticker")}),
                "rest": dict(_ft_rest) if isinstance(_ft_rest, dict) else None,
                "text": _ft_text if isinstance(_ft_text, str) and _ft_text else None,
            }
    except Exception:
        fixed_trim = None
    return {"picks": grow.get("new_picks", []) or [], "built_at": built_at,
            "errors": errors, "diag": diag, "book_drift": book_drift,
            # WatchlistHeldSetIgnoresBroker B-f: the held-set log line and the email footer lines
            # (only the Robinhood-only names this run's candidate pool would have offered).
            "held_check": _held_check(
                _bh, _journal_pool + _etf_journal_names, _raw_held),
            "macro_coverage": macro_coverage,
            "fixed_trim": fixed_trim,
            # Daily new-position budget basis inputs (see run_daily_budget).
            "budget_inputs": budget_inputs,
            # C5b: the holdings frame the post-trade sector / group rooms read, built from the SAME
            # `port_df` the Brief above used (run_daily_budget's `room_frame`).
            "cap_room_frame": cap_room.frame_of(port_df),
            # One log line for the net-capital check (the cron logs it).
            "net_capital_check": _effective_capital.log_line(_f255_eff),
            # grow_today dict — gate_ledger.build_suppression_rows reads the
            # suppression buckets from here (W5 capture half). Additive; existing
            # callers that ignore this key are unaffected.
            "grow": grow,
            # ONE tone read per run (shared-entry-check chunk 5): the market
            # context (incl. `tone_read_at`) and the macro events loaded above,
            # so `compute_watchlist_entries` -- and so both emails in a scan
            # run -- use the SAME reads. `macro_events` None = couldn't be
            # built (unread: a HOLD), [] = checked, none. Additive.
            "entry_context": {"market_context": market_context,
                              "macro_events": macro_events,
                              "trend_state": trend_state,
                              "group_read": group_read},
            # Buy-check C5 (chunk A), additive: the fit state this run's Grow Today
            # was built with ({"state", "unpriced_sectors", "unpriced"}), so the pick
            # email can say a partly priced book held names in the unpriced sector.
            "fit_state": _beta_fit["fit_state"],
            # XcheckGrowTodaySize C2, additive: this run's price cross-check reader, handed to
            # `compute_watchlist_entries` so a name Grow Today already read costs no second call.
            "price_reader": _price_rdr,
            # CronBetaUnreadAppReads step 1, additive and log only: why the book beta was
            # unread this run (`beta_read_cause.why`; None = read). No decision reads it.
            "beta_unread_why": _beta_unread_why,
            # Additive -- news_feed.feed_state over the held + Grow-candidate
            # bundles this run loaded; the cron reddens the heartbeat on an outage.
            "news_feed": news_feed.feed_state({**grow_composites, **held_data}),
            # C3b-8b, additive: the exact candidate bundles `attach_room_links` measured Grow's own
            # pairs with (the budget pass's room-link pass measures the Watchlist / allocation pairs
            # on them, so a name already loaded costs no second fetch). Not on the early returns.
            "room_bundles": group_cap_surfaces.candidate_bundles(grow_composites,
                                                                  etf_candidates_for_grow)}


def _prior_trading_day(d: date) -> date:
    """Most recent NYSE trading day strictly before `d` — NYSE-calendar aware
    (via data.is_trading_day), not naive weekday-1 math. Used only for the
    enter_now day-over-day transition diff in compute_watchlist_entries (D-B).
    Bounded to 10 calendar days back; NYSE has never closed that long."""
    cur = d - timedelta(days=1)
    for _ in range(10):
        if is_trading_day(cur):
            return cur
        cur -= timedelta(days=1)
    return cur


def _leverage_tier_ctx(ctx, now) -> dict:
    """LeverageLimits C4: the drawdown-tier input from STRICT reads (None = couldn't read ->
    the lower tier). Memoised on ctx["leverage_ctx"], so the scan lane's morning picks and
    Watchlist block share one read; masked against the strict journal only when
    ctx["trades_read"] (else every provenance row is unchecked -> the lower tier)."""
    if isinstance(ctx, dict) and isinstance(ctx.get("leverage_ctx"), dict):
        return ctx["leverage_ctx"]
    try:
        snaps = db.load_account_daily_snapshots()
    except Exception:
        snaps = None
    try:
        flows = db.load_account_flows_for_dedup_check()
    except Exception:
        flows = None
    trades = ctx.get("trades_df") if isinstance(ctx, dict) and ctx.get("trades_read") else None
    out = _equity_drawdown.tier_ctx(snaps, flows, trades, now_et=now)
    if isinstance(ctx, dict):
        ctx["leverage_ctx"] = out
    return out


def _live_entry_context(today: date, port_df) -> dict:
    """A live `entry_context` for a caller that did not get one from
    compute_morning_picks (shape: {"market_context", "macro_events", "trend_state"}).

    Same sentinel semantics as compute_morning_picks: an unreadable index ->
    tone_available False (the check reports "couldn't run", it is not skipped);
    an unbuildable calendar -> macro_events None (unread: a HOLD), [] = checked,
    none. Never raises."""
    try:
        mc = _read_market_context()
    except Exception:
        mc = {"tone_available": False}
    macro_events = None
    try:
        import os as _os
        import pandas as _pd
        from stock_analyzer.macro_calendar import build_macro_calendar
        macro_events = build_macro_calendar(
            port_df if port_df is not None else _pd.DataFrame(),
            fred_key=(_os.environ.get("FRED_API_KEY") or None), today=today,
        )
    except Exception:
        macro_events = None
    return {"market_context": mc, "macro_events": macro_events,
            "trend_state": _read_trend_state()}


def earnings_states_summary(state_map: dict, reason_map: "dict | None" = None) -> dict:
    """{"counts": {not_applicable, date, reported, reported_unconfirmed, no_date,
    failed: n}, "failed_tickers": sorted list, "failed_by_reason": {reason: sorted
    tickers}, "no_date_tickers": sorted list} over a ticker -> earnings_state map
    (entry-fail-closed C1; buy-check C3a adds the reported states, the failed split by
    reason and the no_date names; scan-log only, nothing reads it for a decision).
    `reason_map` is the matching ticker -> `earnings_state(...)["reason"]` map (a failed
    ticker with no reason is filed under "read_failed"). An unrecognised state value
    counts as failed."""
    counts = {"not_applicable": 0, "date": 0, "reported": 0, "reported_unconfirmed": 0,
              "no_date": 0, "failed": 0}
    reasons = reason_map if isinstance(reason_map, dict) else {}
    failed: list = []
    by_reason: dict = {}
    no_date: list = []
    for tk, st in state_map.items():
        key = st if st in counts else "failed"
        counts[key] += 1
        if key == "failed":
            failed.append(str(tk))
            by_reason.setdefault(str(reasons.get(tk) or "read_failed"), []).append(str(tk))
        elif key == "no_date":
            no_date.append(str(tk))
    return {"counts": counts, "failed_tickers": sorted(failed),
            "failed_by_reason": {r: sorted(v) for r, v in sorted(by_reason.items())},
            "no_date_tickers": sorted(no_date)}


def _grow_lane_cache(grow, today) -> dict:
    """Thin alias kept for existing callers and tests: the body moved to
    `watchlist_card.lane_read` (BuyWindowSplit Part 2 C1a), so the cron and the page read one
    Grow Today lane from one function."""
    return watchlist_card.lane_read(grow, today)


def compute_watchlist_entries(
    today: date | None = None,
    watchlist: "list[str] | None" = None,
    scanner_go_tickers=None,
    ctx: dict | None = None,
    entry_context: dict | None = None,
    grow_lane: dict | None = None,
    price_reader=None,
) -> dict:
    """Return {"entries": [...] | None, "built_at": <ET iso>, "errors": [...],
    "reason": str | None, "gate_degraded": bool,
    "still_ready": [{"ticker", "score"}, ...] | None,
    "trend_held": [{"ticker", "score", "asset_type"}, ...] | None,
    "scanner_go_ready": [ticker, ...] | None, "asset_types": {ticker: str | None} | None,
    "fit_read": bool,
    "beta_read": bool, "fit_state": {"state", "unpriced_sectors", "unpriced"},
    "checks_held": {"fit_unknown": [...], "beta_unknown": [...], "fit_unpriced": [...],
    "tone_unread": [...], "macro_unread": [...], "trades_unread": [...],
    "earnings_unknown": [...], "trend_unread": [...], "stretch_unread": [...],
    "deterioration_unread": [...], "group_unread": [...], "group_unmeasured": [...]},
    "stretch_held": [{"ticker", "stretch"}, ...],
    "chart_held": [{"ticker", "dd", "clear_price", "behind"}, ...], "chart_young": [ticker, ...],
    "price_held": [...], "price_unchecked": [...],
    "group_cap": {"state", "reason", "source"}, "group_held": [...],
    "entry_run": {"tone_state", "macro_available", "trades_available", "trend_state"},
    "gate_ledger_rows": [...], "entries_unchecked": [...] | None, "n_ready_new": int,
    "enter_now_capture_error": str | None, "beta_unread_why": str | None,
    "portfolio_beta": float | None, "held_ready": [card, ...] | None,
    "unbuilt": [ticker, ...] | None}.

    `held_ready` / `unbuilt` (D1 C5, Q2 b, display only: the morning email lists them, the run record
    stores their tickers; nothing here sends, sizes, captures or holds): `held_ready` = the HELD Ready
    cards (`watchlist_card_call.is_held_card`: ENTRY_HELD, or a NEAR_ENTRY fit / R:R / group downgrade)
    of the email-eligible population (not owned, not under a protective call, not sold today, not a
    scanner-Go pick), once per ticker, the card dicts themselves; `unbuilt` = the sorted tickers of the
    same population whose bundle load or card build failed, or whose card is DATA_UNAVAILABLE. Both are
    None -- never [] -- under the same unknown conditions as `trend_held` (prior list unread / protective
    check failed / sold-today unread), when the listing itself raised (reported in `errors`), and on
    `db_unavailable`; `[]` = checked, none (also an empty watchlist).

    `trend_held` / `scanner_go_ready` / `asset_types` (BuyWindowSplit Part 2 C2, the scan's
    Watchlist run record; a shadow write, no email, size or call reads them): `trend_held` = the
    not-held names whose card is held ONLY by the S&P 500 trend hold (every hold on the card is
    the "trend" check; sorted by ticker), `scanner_go_ready` = the Ready names left out of
    `entries` only because they are today's scanner-Go picks (sorted). Both cover the
    email-eligible population (not held, not under a protective call, not sold today; and
    `trend_held` also not a scanner-Go pick) and are None -- never [] -- under the same unknown
    conditions (prior list unread / protective check failed / sold-today unread) or when the
    build raised (reported in `errors`); `[]` on a flat book / empty watchlist, None when the
    watchlist or holdings were unreadable. `asset_types` maps each loaded bundle's ticker to its
    asset type (carried here, not as a key on `entries` / `still_ready` items, so no email or
    budget reads change).

    `beta_unread_why` (CronBetaUnreadAppReads step 1): one plain-text clause naming why this
    run's book beta was unread (`beta_read_cause.why`), None when it was read or the book is
    flat. Log only (the cron logs it); no hold, size or email reads it.

    `entries_unchecked` (R1-A): the reads that failed and held the whole email-eligible set
    out this run, in the fixed order "prior_ready_list", "sell_calls", "trades" ([] = all
    read; None = the checks never ran, an early return). `n_ready_new` = the Ready names that
    would have been emailed had every check read (not held, not a scanner-Go pick, not under a
    protective call or sold today where those reads worked); `enter_now_capture_error` = why today's Enter Now baseline did not save.
    The cron fails the lane on them (`watchlist_lane_checks.lane_failures`).

    `group_cap` / `group_held` (ClusterWeightUncapped C3): the correlated-group read this run
    decided from ("source" "shared" = `entry_context["group_read"]`, "own" = built here from
    `ctx`) and the not-held names the cap held as a firm "group" hold (G-39). An unread read
    holds every name (`checks_held["group_unread"]`) and the cron fails the lane.

    `grow_lane` (B3 / entry timing C1): ``{"grow": <the scan's grow_today dict or None>,
    "allocs": <today's budget allocations dict or None>}`` -- the two reads `entry_rr_hold.in_lane`
    needs to tell whether a name is 🏠 Grow Today's own call today (then the price-stretch check
    passes; a name outside the lane, or a lane that can't be read, applies it). None (any other
    caller) = the lane is unknown for every name: the check applies. `stretch_held` lists the
    not-held names the stretch check firmly held (log only); `checks_held["stretch_unread"]`
    the not-held names whose BINDING hold was a stretch that couldn't be measured (the lane fails).

    `price_reader` (XcheckGrowTodaySize C2): the run's `price_check_run` reader (compute_morning_picks'
    `price_reader`, so a name Grow Today already read costs no second call); None builds this run's
    own. Only a card that reached ENTER_NOW, is not held and is not Grow Today's own call is
    rebuilt with the price check (the page's two-pass): a disputed one becomes ENTRY_HELD and is
    never captured, emailed or allocated, an unchecked one keeps its size and the card's own
    "Not checked" note. `price_held` / `price_unchecked`: those tickers (sorted; log only).

    `entry_context` (shared-entry-check chunk 5): compute_morning_picks'
    `entry_context` -- {"market_context", "macro_events", "trend_state", "group_read"} -- so both
    emails of a scan run use ONE tone read and ONE trend read (entry-holds Batch A1; a
    supplied context without a "trend_state" key is not wired: no trend hold). None (any other caller) does NOT skip the
    check: `_live_entry_context` makes its own live read with the same sentinel
    semantics (tone unreadable -> unchecked, macro unreadable -> None).
    The shared entry check HOLDS a would-be ENTER_NOW (ENTRY_HELD): a held card
    is never in `qualifying`, so it is never captured as enter_now, emailed
    or allocated. `entry_run` carries what the email footer states;
    `gate_ledger_rows` are the Watchlist ledger rows the cron saves (G-05/06/13
    and G-28/G-29, source "cron", G-28/G-29 never for a held ticker).

    `ctx`: pass an already-built `_build_context(today)` result (from a
    same-`today` `compute_morning_picks` call, e.g. the `scan` cron lane) to
    skip rebuilding it here — see compute_morning_picks' own `ctx` doc for why.
    `None` (default) builds it locally, as before.

    The PROACTIVE counterpart to opening 📋 Watchlist: recomputes each
    watchlist ticker's verdict via the SAME `build_watchlist_recommendation`
    the interactive page calls (unchanged, no logic drift). CAPTURE and
    ANNOUNCE are deliberately different scopes (coordinator decision,
    2026-09-10) — same distinction the interactive page already draws (it
    captures a held ENTER_NOW for grading with already_held=True, but only
    turns it into a render-time caution, never a capture-time exclusion):

      capture — EVERY ENTER_NOW ticker, held or not, is written as today's
             `enter_now` baseline via the same `build_enter_now_rows` +
             `db.save_recommendations` the interactive page uses. Matches the
             interactive page's own D1 capture scope exactly, so grading
             coverage doesn't silently undercount held tickers on a cron-only
             day versus a day someone opens Watchlist.
      D-C  — held tickers are excluded from the EMAIL-ELIGIBLE set only (a
             held ENTER_NOW is already suppressed into a caution on the
             interactive page; this mirrors that outcome for what gets
             emailed, never for what gets captured above).
      dedup — `scanner_go_tickers` (today's high-conviction scan picks) and
             today's EXIT/TRIM/RISK_OFF `exit_signals` tickers are excluded
             from the email-eligible set so the same name never gets two
             independent buy announcements, or a buy announcement while under
             an active protective call.
      sold-today — a ticker with a SELL in today's trade log (read strictly
             via `load_trades_or_none`) is excluded from the email-eligible
             set; it is no longer held, so D-C alone can't catch it. Still
             captured. Because it IS captured, tomorrow's D-B diff sees it as
             persisting, so that episode is not announced the next day either.
      D-B  — of the email-eligible set, only tickers newly CALLED versus the
             prior trading day's capture are emailed: a name the email left
             out that day (Grow Today held it, or a check couldn't run) is not
             counted as seen, and a name the email sized is always counted.
             A ticker persisting from yesterday is silent (but was still
             captured above, so tomorrow's diff has today's baseline
             regardless of what's emailed today).

    Offline contract: `entries` is `None` ONLY when the watchlist or holdings
    read itself fails (`reason="db_unavailable"`) — a genuine producer
    failure. `entries == []` means checked and genuinely nothing new
    transitioned, OR a suppressing check could not be verified this run --
    the prior-day lookup (D-B), the protective-call lookup, or the trade log
    (sold-today) -- each of which appends a "suppressing all entries" note to
    `errors` rather than risk announcing wrongly.

    D-D: the portfolio-fit gate (sector weight from port_df + portfolio beta)
    FAILS CLOSED (entry-fail-closed C2a). `fit_state` ("ready" / "flat" /
    "unknown", `buy_check_state.fit_state`) travels into every ticker's portfolio
    context: when the holdings frame wasn't built ("unknown": any not-ok ctx but
    an empty book, or an ok ctx with no usable frame) the advisor HOLDS a
    would-be ENTER_NOW as NEAR_ENTRY `fit_unknown`, and when a beta leg is
    unread AND could bind G-06 it holds `beta_unknown` (a G-05 / G-06 breach that
    CAN be evaluated still binds first). An empty book ("flat", ctx reason
    "no_holdings") is a true zero: entries flow. So `entries == []` can now also
    mean "every name was held because a check couldn't run" (`checks_held` lists
    them; the lane sends no email and logs it). `fit_read` / `beta_read` /
    `gate_degraded` are still returned, derived from `fit_state` and beta, for one
    release; the email box words them (`gate_degraded` True when either leg is
    missing).

    `still_ready` (1c, one morning email): the names that cleared today's email-eligible
    set AND were also CALLED yesterday (`entries` is the other half: newly called, i.e. newly
    Ready or Ready yesterday but left out of the email; see D-B above). Sorted
    by score descending (a missing score last), then ticker. `[]` = checked, none; `None`
    = could not be known (watchlist / holdings unreadable, or the prior-day lookup, the
    protective-call lookup or the trade log failed -- the same checks that force `entries`
    empty). Never `[]` where `None` is true. Display only: it never sends, sizes or captures.

    Never raises; faults are collected in `errors`.
    """
    today = today or datetime.now(_ET).date()
    built_at = datetime.now(_ET).isoformat()
    errors: list[str] = []
    scanner_go = {str(t).strip().upper() for t in (scanner_go_tickers or []) if str(t).strip()}

    if watchlist is None:
        try:
            watchlist = db.load_watchlist_or_none()
        except Exception as e:
            watchlist = None
            errors.append(f"load_watchlist failed: {e}")
    if watchlist is None:
        return {"entries": None, "built_at": built_at,
                "errors": errors or ["watchlist could not be read from Supabase"],
                "reason": "db_unavailable", "gate_degraded": False,
                "still_ready": None, "entries_unchecked": None, "n_ready_new": 0,
                "trend_held": None, "scanner_go_ready": None, "asset_types": None,
                "enter_now_capture_error": None, "beta_unread_why": None,
                "held_ready": None, "unbuilt": None,   # D1 C5
                "portfolio_beta": None}
    watchlist = [str(t).strip().upper() for t in watchlist if str(t).strip()]
    if not watchlist:
        return {"entries": [], "built_at": built_at, "errors": [], "reason": None,
                "gate_degraded": False, "still_ready": [],
                "earnings_states": earnings_states_summary({}),
                "entries_unchecked": None, "n_ready_new": 0,
                "trend_held": [], "scanner_go_ready": [], "asset_types": {},
                "enter_now_capture_error": None, "beta_unread_why": None,
                "held_ready": [], "unbuilt": [],   # D1 C5
                "portfolio_beta": None}

    # Held-ticker set — read directly, decoupled from the heavier bundle/
    # port_df build below. D-C's held-exclusion is a hard invariant (a wrong
    # inclusion here would announce "buy" on a name already owned), not a
    # degradable gate like beta — so THIS read fails CLOSED (entries=None,
    # same "db_unavailable" reason as the watchlist read above) rather than
    # proceeding on a guess.
    try:
        holdings_df = db.load_holdings_or_none()
    except Exception as e:
        holdings_df = None
        errors.append(f"load_holdings failed: {e}")
    if holdings_df is None:
        return {"entries": None, "built_at": built_at, "errors": errors,
                "reason": "db_unavailable", "gate_degraded": False,
                "still_ready": None, "entries_unchecked": None, "n_ready_new": 0,
                "trend_held": None, "scanner_go_ready": None, "asset_types": None,
                "enter_now_capture_error": None, "beta_unread_why": None,
                "held_ready": None, "unbuilt": None,   # D1 C5
                "portfolio_beta": None}
    _wl_tickers = (
        holdings_df["Ticker"].tolist()
        if not holdings_df.empty and "Ticker" in holdings_df.columns else []
    )
    _wl_raw_held = {str(t).strip().upper() for t in _wl_tickers if str(t).strip()}
    # WatchlistHeldSetIgnoresBroker B-c / v3.1 D6: a holdings row with no readable ticker means the
    # app can't tell which names it already holds, so EVERY Watchlist name is held until the row is
    # fixed. A distinct reason (never `db_unavailable`: the database is fine), the same None-valued
    # keys as the holdings-failure return so every consumer reads "couldn't build".
    if broker_held.held_for_buys(_wl_tickers, {}, None)["why"] == broker_held.WHY_BAD_TICKER:
        errors.append(broker_held.watchlist_error(broker_held.WHY_BAD_TICKER))
        return {"entries": None, "built_at": built_at, "errors": errors,
                "reason": "held_unreadable", "gate_degraded": False,
                "still_ready": None, "entries_unchecked": None, "n_ready_new": 0,
                "trend_held": None, "scanner_go_ready": None, "asset_types": None,
                "enter_now_capture_error": None, "beta_unread_why": None,
                "held_ready": None, "unbuilt": None,
                "portfolio_beta": None,
                "held_check": {"names": [], "lines": [],
                               "log": "held for buys: unread (bad_ticker)",
                               "why": broker_held.WHY_BAD_TICKER}}

    # Portfolio-fit context (sector weight + beta) for the gate — best-effort.
    # Reuses the SAME _build_context prep every other headless computation
    # uses, so sector weights/beta tie out with the protective/offense lanes.
    if ctx is None:
        ctx = _build_context(today)
    # entry-fail-closed C2a: `fit_state` (ready / flat / unknown) says whether the
    # holdings frame the sector-weight leg needs was really built; `fit_read` and
    # `gate_degraded` below are DERIVED from it (kept in the payload for one release).
    #   ctx ok                  -> ready (a non-empty frame) + `unpriced_sectors`;
    #                              ok with no usable frame -> unknown
    #   ctx reason "no_holdings"-> flat (the book was READ and is empty: a sector
    #                              weight of 0.0 and no portfolio beta are true)
    #   any other not-ok reason -> unknown
    # `beta_read` = portfolio beta was computed, or there is nothing to compute (an
    # empty book).
    beta_read = False
    port_df = None
    portfolio_beta = None
    spy_for_bundles = None
    if ctx.get("ok"):
        port_df = ctx["port_df"]
        spy_for_bundles = ctx.get("spy_6mo")
        port_risk = ctx.get("port_risk")
        # ctx ok proves the book was non-empty when the frame was built; the strict
        # holdings read above is the same rows. If that read came back empty while
        # ctx says ok, don't let the mismatch read as "flat": stay on the frame.
        _fit_rows = holdings_df.to_dict("records") or [{}]
        # R7 C3 (RiskNoPriceShare): the one G-06 producer; an unpriced share over the
        # unmeasured cap blanks the beta (so `beta_read` is False and the email says the
        # portfolio-beta fit check was unavailable), never the fit state.
        _wl_bf = _unpriced_share.beta_fit(port_risk, _fit_rows, port_df)
        _log_beta_unpriced(_wl_bf, "watchlist")
        portfolio_beta = _f(_wl_bf["portfolio_beta"])
        beta_read = portfolio_beta is not None
        _fit_state = _wl_bf["fit_state"]
        _beta_unread_why = _beta_read_cause.why(
            ctx_ok=True, ctx_reason=None, port_risk=port_risk,
            risk_coverage=ctx.get("risk_coverage"),
            spy_present=_beta_read_cause.spy_read(ctx.get("spy_6mo")), beta_fit_result=_wl_bf)
    else:
        # _build_context always sets "errors" to a list on both its ok and
        # not-ok branches (never omits or nulls it) — direct index, not
        # `.get(...) or []`, matching compute_protective_alerts/
        # compute_morning_picks's own convention for this same ctx dict.
        _ctx_errors = ctx["errors"] if "errors" in ctx else []
        errors.extend(_ctx_errors)
        if ctx.get("reason") == "no_holdings":
            _fit_state = _buy_check_state.fit_state([], None)
            beta_read = True
        else:
            _fit_state = {"state": _buy_check_state.FIT_UNKNOWN, "unpriced_sectors": None,
                          "unpriced": None}
        _beta_unread_why = _beta_read_cause.why(
            ctx_ok=False, ctx_reason=ctx.get("reason"), port_risk=None, risk_coverage=None,
            spy_present=False, beta_fit_result=None)
        try:
            spy_for_bundles = fetch_spy("6mo")
        except Exception:
            spy_for_bundles = None
    fit_read = _fit_state["state"] in (_buy_check_state.FIT_READY, _buy_check_state.FIT_FLAT)
    gate_degraded = (not fit_read) or (not beta_read)

    # ClusterWeightUncapped C3: the correlated-group read, resolved ONCE for the run: the scan
    # lane's shared read (`entry_context["group_read"]`, the one Grow Today decided from) when
    # it is a dict, else this run's own (`read_for_ctx` over the same ctx). An `entry_context`
    # that has no group read NEVER means "not wired" (unlike the trend state): the Watchlist
    # builds its own, so an unread / absent read holds the name instead of passing it.
    _shared_gr = entry_context.get("group_read") if isinstance(entry_context, dict) else None
    if isinstance(_shared_gr, dict):
        _group_read, _group_source = _shared_gr, "shared"
    else:
        _group_read, _group_source = group_cap_surfaces.read_for_ctx(ctx, today), "own"

    try:
        rfr = fetch_risk_free_rate()
    except Exception:
        rfr = 0.045

    # Sold-today read (2026-10-11 audit follow-up to B-H1; hoisted above the run
    # context by buy-check C5 chunk B, SoldTodayLeak). A name the owner SOLD this
    # morning is no longer held, so D-C's held check lets it through, and nothing
    # else here remembers the exit -- it could be emailed as "Ready to Enter" hours
    # after being sold. Same HARD-invariant posture as the protective check below:
    # read the trade log STRICTLY (`load_trades_or_none`, not `ctx["trades_df"]`,
    # which comes from the lenient `load_trades()` and collapses a failed read into
    # an empty frame). Two consequences of a failed read (None): the whole
    # email-eligible set is suppressed (owner decision 2026-10-12, below), AND the
    # shared entry check HOLDS every name (`trades_unread`, via the run context's
    # `trades_read`) so the card, the Watchlist page and the email footer say why,
    # and the name is not captured as an enter_now call (QB1).
    sold_today: "set | None"
    _wl_trades = None   # the STRICT frame (None = unread), kept for the held set below
    try:
        _wl_trades = db.load_trades_or_none()
        sold_today = tickers_sold_on(_wl_trades, today)
    except Exception as e:
        sold_today = None
        errors.append(f"trades lookup failed: {e}")
    if sold_today is None:
        errors.append("trades unavailable — cannot verify sold-today status, "
                      "suppressing all entries")
    _trades_read = sold_today is not None

    # WatchlistHeldSetIgnoresBroker B-c: the held set = the journal's RAW holdings + today's logged
    # buys + the names Robinhood holds that the journal doesn't (the ONE drift verdict F-323 reads,
    # `broker_held`). The snapshot and the strict cash row are read ONCE here and reused by the
    # net-capital block below. An unread Robinhood leg leaves the journal set (accepted failed read;
    # the cron log line says so); unread trades hold every name already (`_trades_read`), and the
    # capture tags then use holdings + Robinhood (`held_known`), tags only.
    _wl_bsnap = None
    try:
        _wl_bsnap = db.load_broker_position_snapshot()
    except Exception:
        _wl_bsnap = None
    _wl_raw = None
    try:
        _wl_raw = db.load_account_cash_or_none()
    except Exception:
        _wl_raw = None
    _wlb = _build_held_for_buys(_wl_bsnap, holdings_df, _wl_trades if _trades_read else None,
                                _wl_raw, today, _trades_read)
    if _trades_read and _wlb["held"]["held"] is None:
        # the journal read but today's logged buys couldn't be totalled (a BUY row with no valid
        # price or time): the set of names bought today is unknown, so it is the unread-journal
        # case (every name held `trades_unread`, the lane red), never "nothing bought today"
        _trades_read = False
        sold_today = None
        errors.append(broker_held.watchlist_error(_wlb["held"]["why"]))
    if _wlb["held"]["held"] is not None:
        held_set = set(_wlb["held"]["held"])
    else:
        held_set = set(broker_held.held_known(
            _wl_tickers, broker_held.robinhood_only(_wlb["tmap"])) or _wl_raw_held)

    # ── Shared new-entry check: ONE per-run context (tone + macro map) ──────
    # Same pure helpers the 📋 Watchlist page calls (resolve_tone_state /
    # watchlist_run_ctx / watchlist_ticker_ctx), so the card is identical for
    # identical inputs. Headless has no Home bundle -> tone source "live".
    # Tone and macro are resolved in SEPARATE try blocks, like the app page: a
    # macro failure must never discard a correctly-read tone (a bear day must
    # not fail open because the macro build raised).
    _ec_unavailable = {"tone": None, "sp500_pct": None, "available": False,
                       "source": None, "as_of": None, "why": "live_failed",
                       "home_read_at": None}
    try:
        if not isinstance(entry_context, dict):
            entry_context = _live_entry_context(today, port_df)
        _ec_mc = entry_context.get("market_context")
        _ec_mc = _ec_mc if isinstance(_ec_mc, dict) else {}
        _ec_tone = resolve_tone_state(
            None, False, None, _ec_mc.get("sp500_pct"),
            _ec_mc.get("tone_available") is True)
        if _ec_tone["available"]:
            # When the index was read -- the email footer prints it.
            _ec_tone["as_of"] = _ec_mc.get("tone_read_at")
    except Exception as e:
        # Never silently skip the check: the tone reads as unavailable, which
        # HOLDS every name as tone_unread (buy-check C4a, owner D1 reversed).
        errors.append(f"entry check tone failed: {e}")
        _ec_tone = dict(_ec_unavailable)
        entry_context = entry_context if isinstance(entry_context, dict) else {}
    try:
        _entry_run_ctx = watchlist_run_ctx(
            _ec_tone, entry_context.get("macro_events"), today, datetime.now(_ET),
            trades_read=_trades_read, trend_state=entry_context.get("trend_state"))
    except Exception as e:
        # Unreadable macro events -> "couldn't run" on every card, tone kept (and the
        # journal read, which is independent of the macro build, kept too).
        errors.append(f"entry check macro failed: {e}")
        _entry_run_ctx = {"tone_state": _ec_tone, "macro_map": None,
                          "trades_read": _trades_read,
                          "trend_state": entry_context.get("trend_state")}
    _entry_run = {"tone_state": _ec_tone,
                  "macro_available": not macro_read.map_unread(_entry_run_ctx.get("macro_map")),
                  "trades_available": _trades_read,
                  "trend_state": _entry_run_ctx.get("trend_state")}

    # B3: Grow Today's lane, read ONCE for the run (the same `in_lane` the app's Watchlist uses).
    # Absent / unreadable = unknown for every name: the stretch check applies.
    _lane_cache = _lane_allocs = None
    _entry_rr_hold = None
    if isinstance(grow_lane, dict):
        try:
            from stock_analyzer import entry_rr_hold as _entry_rr_hold
            _lane_cache = _grow_lane_cache(grow_lane.get("grow"), today)
            _lane_allocs = grow_lane.get("allocs")
        except Exception as e:
            errors.append(f"entry stretch lane read failed: {e}")
            _lane_cache = None

    # XcheckGrowTodaySize C2: the price check's reader, shared with Grow Today's when the caller
    # hands it over (one call per ticker per run at most: the reader memoises).
    _price_rdr = (price_reader if callable(getattr(price_reader, "state", None))
                  else _price_reader())
    _price_held_wl: list = []
    _price_unchecked_wl: list = []

    # ── Per-ticker: bundle load → portfolio_ctx → build_watchlist_recommendation ──
    qualifying: list[dict] = []
    all_cards: list[dict] = []   # every card, for the Watchlist ledger rows
    sector_map: dict = {}
    # Pillar scores per ticker for the enter_now rec-log capture below (D8).
    # Zero extra fetches — load_bundle already returns these. Deliberately the
    # SIX KEYS the consumer reads, not the whole bundle: retaining every
    # bundle would hold each ticker's 6-month DataFrame and news_raw alive for
    # the rest of the function, where `data` was previously rebound each
    # iteration. Cheap to avoid, and this repo has a Railway memory-staircase
    # history (memory project_perf_cache_bounding).
    _PILLAR_KEYS = ("t_score", "bq_score", "f_score",
                    "val_score", "s_score", "avg_sent")
    bundle_map: dict = {}
    # C3b-8b: ticker -> {"df": frame} for the cards whose FINAL action is ENTER_NOW (after the price
    # pass), so the budget pass can measure their group links. The frame only (the note above);
    # a price-held card is ENTRY_HELD and never lands here.
    _room_bundles: dict = {}
    _news_status_map: dict = {}   # ticker -> {"news_status"} only (never the bundle)
    # entry-fail-closed C1: ticker -> earnings_state of each LOADED bundle, for the
    # scan-log count only (nothing here reads it for a decision).
    _earnings_state_map: dict = {}
    _earnings_reason_map: dict = {}   # buy-check C3a: why a failed read failed (log only)
    # D1 C5: the names whose bundle load or card build failed, or whose card is DATA_UNAVAILABLE (the
    # email lists them as "no decision"; nothing else reads this list)
    _unbuilt: list = []
    for t in watchlist:
        try:
            data = load_bundle(t, "6mo", spy_df=spy_for_bundles, rfr=rfr)
        except Exception as e:
            errors.append(f"{t}: bundle load failed ({e})")
            _news_status_map[str(t)] = None
            _unbuilt.append(str(t).strip().upper())
            continue
        _news_status_map[str(t)] = {
            "news_status": data.get("news_status") if isinstance(data, dict) else None}
        try:
            _es = _buy_check_state.earnings_state(data)
            _earnings_state_map[str(t).upper()] = _es["state"]
            _earnings_reason_map[str(t).upper()] = _es.get("reason")
        except Exception as e:
            errors.append(f"{t}: earnings state failed ({e})")
        _provider_sector = data.get("sector") if isinstance(data, dict) else None
        # Both maps keyed UPPER, per build_enter_now_rows' documented contract.
        # Provably a no-op for sector_map today (db.add_to_watchlist upper-cases
        # every ticker at write), but the raw key contradicted both
        # the contract and the app-side sibling at app.py:23882 — aligning them
        # stops a latent cron-only divergence.
        _t_key = str(t).upper()
        # sector_gate_context (2026-09-30, sector_gate_spec.md Hole 1 fix):
        # port_df["Sector"] is curated via portfolio.resolve_sector, but this
        # loop used to sum the RAW provider label (e.g. "Technology") against
        # it — a curated-mapped ticker (e.g. a "Semiconductors" name) then had
        # its weight summed into the wrong bucket, so the hard
        # `>= SECTOR_CEILING` downgrade below could never fire. Same helper as
        # the interactive app path, so cron and app can never classify a
        # ticker differently.
        _sctx = sector_gate_context(t, _provider_sector, port_df)
        sector = _sctx["sector"]
        sector_map[_t_key] = sector
        # `if k in data`, NOT `data.get(k)`: materialising an ABSENT key as None
        # would break the consumer's `get("bq_score", get("f_score"))` fallback,
        # because dict.get returns None for a present-but-None key instead of
        # falling through to the default. Narrowing must preserve absence.
        if isinstance(data, dict):
            _entry = {k: data[k] for k in _PILLAR_KEYS if k in data}
            # D24: carry the four availability SIGNALS, not the fields they
            # would otherwise require (bq_available/val_available/t_available
            # are already cheap booleans; sentiment_available is computed here instead of
            # retaining the full `headlines` list, which this narrowing exists
            # to avoid). bq_score_or_none/val_score_or_none/
            # t_score_or_none/sentiment_value_or_none (stock_analyzer.util) read these to null
            # a fabricated neutral rather than persist it as a measurement.
            _entry["bq_available"] = data.get("bq_available", data.get("fundamentals_available", True))
            _entry["val_available"] = data.get("val_available", True)
            _entry["t_available"] = data.get("t_available", True)
            _entry["sentiment_available"] = bool(data.get("headlines"))
            # R6 C9 (EtfWeightsVersion): carry the asset-type tag, a bare string
            # (no memory cost), so the cron's enter_now row is tagged "etf" /
            # "stock". This lane usually writes first and ON CONFLICT DO NOTHING
            # keeps its row. `.get`, not `if k in data`: the consumer reads it
            # with `.get` and None means "not tagged" (reads as stock downstream).
            _entry["asset_type"] = data.get("asset_type")
        else:
            _entry = {}
        bundle_map[_t_key] = _entry
        try:
            # Per-ticker headlines: the same curate_news_items derivation the
            # page uses (raw VADER over the bundle's news_raw); a failure (None)
            # reads as "headlines couldn't be read -- the news check didn't run".
            try:
                from stock_analyzer.data import curate_news_items
                _news_items = curate_news_items({t: data})
            except Exception:
                _news_items = None
            _lane = (_entry_rr_hold.in_lane(t, _lane_cache, _lane_allocs, today)
                     if _lane_cache is not None else None)
            # BuyWindowSplit Part 2 C1a: the one shared card builder (the sector context is
            # computed above, outside this try, and handed in; since C4d no caller passes
            # soft-caution keys, so the cron's card and the page's are built the same way).
            def _card_for(_pc, _t=t, _data=data, _gl=_lane, _ni=_news_items, _sc=_sctx):
                # the ONE call site of the shared card builder (pass 0 and the price pass differ
                # only in `price_check`)
                return watchlist_card.build_card(
                    _t, _data, port_df=port_df, portfolio_beta=portfolio_beta,
                    fit_state=_fit_state, run_ctx=_entry_run_ctx, news_items=_ni,
                    grow_lane=_gl, group_read=_group_read, sector_ctx=_sc, price_check=_pc)

            card = _card_for(None)
            # XcheckGrowTodaySize C2, the page's two-pass price check (app.py Home's lane): pass 0
            # builds with no price read; ONLY a card that reached ENTER_NOW, for a name not held
            # and not Grow Today's own call today (`_lane` True), pays one cross-check read and is
            # rebuilt with it (a dispute holds the name: ENTRY_HELD). ENTRY_HELD cards are never
            # rebuilt (never emailed), so a trend-held day makes no call. Deliberately narrower than
            # the app's ENTER_NOW-or-ENTRY_HELD rebuild (app.py Home lane / 📋 Watchlist page): the
            # emails, the enter_now capture and the allocations read ENTER_NOW only, and a dispute
            # on an ENTRY_HELD card changes no ledger row (watchlist_advisor._hold_suppression_kind).
            if (isinstance(card, dict) and card.get("action") == "ENTER_NOW"
                    and _t_key not in held_set and _lane is not True):
                _pst = _price_rdr.state(t)
                card = _card_for(_pst)
                if isinstance(_pst, dict):
                    if _pst.get("state") == _price_dispute_hold.DISPUTED:
                        _price_held_wl.append(_t_key)
                    elif _pst.get("state") == _price_dispute_hold.UNCHECKED:
                        _price_unchecked_wl.append(_t_key)
        except Exception as e:
            errors.append(f"{t}: recommendation build failed ({e})")
            _unbuilt.append(_t_key)
            continue
        all_cards.append(card)
        if card.get("action") == "DATA_UNAVAILABLE":
            _unbuilt.append(_t_key)
        # ENTRY_HELD (held by the shared entry check) is deliberately NOT here:
        # it is never captured as enter_now, emailed or allocated.
        if card.get("action") == "ENTER_NOW":
            qualifying.append(card)
            if isinstance(data, dict) and data.get("df") is not None:
                _room_bundles[_t_key] = {"df": data["df"]}

    # ── Capture scope vs. announce scope — deliberately DIFFERENT (coordinator
    # decision, 2026-09-10) ──────────────────────────────────────────────────
    # `qualifying` above is the RAW ENTER_NOW set — every ticker, held or not,
    # before any exclusion — and stays that way through the rec-log capture
    # below. This matches the interactive page's own D1 capture scope exactly
    # (build_enter_now_rows/app.py ~23886: held tickers are INCLUDED, marked
    # already_held=True, not capture-time excluded — the interactive page only
    # turns a held ENTER_NOW into a caution at RENDER time, app.py ~24042).
    # Capture (grading coverage) and announce (what gets emailed) are
    # different concerns: if cron-only days captured zero enter_now rows for
    # held tickers while interactive-visit days captured them, held tickers
    # would be systematically undercounted in the enter_now dataset specifically
    # on days nobody opens Watchlist — undermining the exact "grading coverage
    # doesn't depend on a Watchlist visit" goal this function exists for.
    # A SEPARATE, narrower `eligible` set (below) is derived only for the D-B
    # transition diff and the final `entries` — never for the capture above.

    # Today's EXIT/TRIM/RISK_OFF protective-call tickers — never announce a BUY
    # on a name simultaneously under an active protective call. This is a HARD
    # invariant like held_set above, not a degradable gate like beta (D-D): a
    # wrong inclusion here would announce "buy" on a name the app itself is
    # telling the owner to exit or trim. 2026-09-24 app review, J1: previously
    # used the unsafe `load_exit_signals()`, whose own docstring says its
    # except branch "returns the same empty DataFrame either way" on a failed
    # read or a genuine zero-row day — an outage would silently empty
    # `protective_tickers` and let a flagged name through unexcluded. Now uses
    # `load_exit_signals_or_none()` so a genuine failure is distinguishable,
    # and — mirroring the prior_tickers/D-B pattern a few lines below, the
    # established precedent in THIS SAME function for "can't verify, so
    # suppress rather than risk announcing wrongly" — a failed check
    # suppresses the entire email-eligible set for today. Never affects
    # `qualifying`/the capture above, which doesn't depend on this check.
    protective_tickers: set = set()
    protective_check_failed = False
    try:
        sig_df = db.load_exit_signals_or_none(days_back=1)
        if sig_df is None:
            protective_check_failed = True
            errors.append("exit_signals lookup unavailable — cannot verify protective-call "
                          "status, suppressing all entries")
        elif not sig_df.empty and "signal_date" in sig_df.columns:
            today_str = today.isoformat()
            _rows = sig_df[
                (sig_df["signal_date"].astype(str) == today_str)
                & (sig_df["signal_type"].isin(["EXIT", "TRIM", "RISK_OFF"]))
            ]
            protective_tickers = {
                str(t).strip().upper() for t in _rows["ticker"].tolist() if str(t).strip()
            }
    except Exception as e:
        protective_check_failed = True
        errors.append(f"exit_signals lookup failed: {e} — cannot verify protective-call "
                      "status, suppressing all entries")

    # Sold-today exclusion: `sold_today` was read STRICTLY above (before the run
    # context, so a failed read also holds every name as `trades_unread`). A failed
    # read still suppresses the whole email-eligible set here (owner decision
    # 2026-10-12) as a second layer; the held cards are never captured above.

    # D-C (held) + scanner-Go dedup + protective-call + sold-today exclusion —
    # applied ONLY to derive the email-eligible set, never to the capture above.
    eligible = (
        [] if protective_check_failed or sold_today is None else
        [
            c for c in qualifying
            if str(c.get("ticker", "")).upper() not in held_set
            and str(c.get("ticker", "")).upper() not in scanner_go
            and str(c.get("ticker", "")).upper() not in protective_tickers
            and str(c.get("ticker", "")).upper() not in sold_today
        ]
    )

    # D-B READ (moved above the capture, 2026-12-28 GrowHeldNotNewNextDay): the capture tags each row
    # `unchecked` when the prior-day read failed, so the read comes first. The two are independent: the
    # capture writes `today`, this reads `prior_date` (the same NYSE-aware prior trading day for both
    # reads, never calendar D-1), and the capture still runs when the read fails.
    #
    # D-B: transition-only — diff the EMAIL-ELIGIBLE set (not the raw capture set) against the prior
    # trading day's recorded enter_now set, counting a name only when the email CALLED it that day
    # (`watchlist_lane_call.prior_called`): a name the email left out (Grow Today held it, or a check
    # couldn't run) is not "seen", and a name the email SIZED (a `scan:watchlist` allocation) always is.
    # A failed prior-day recs lookup means the transition can't be verified this run: suppress rather
    # than risk re-announcing an already-seen name (CLAUDE.md operating posture — recommend nothing
    # rather than recommend wrongly). `None` (not `set()`) distinguishes "couldn't check" from "checked,
    # nothing recorded yesterday". A failed ALLOCATIONS read does not suppress: it degrades to the old
    # rule (every prior enter_now name is seen) and is reported (`prior_allocs_unread`, a lane failure).
    prior_tickers: "set | None" = set()
    prior_not_called: "list | None" = []
    prior_unknown: list = []
    prior_allocs_unread = False
    try:
        prior_date = _prior_trading_day(today)
        prior_df = db.load_recommendations_or_none(start_date=prior_date, end_date=prior_date)
        if prior_df is None:
            prior_tickers = None
            prior_not_called = None
            errors.append("prior-day enter_now lookup unavailable — cannot verify transitions "
                          "this run, suppressing all entries")
        else:
            try:
                prior_allocs = db.load_budget_allocations_or_none(prior_date)
            except Exception:
                prior_allocs = None
            _called = _wlc.prior_called(prior_df, prior_allocs)
            if _called is None:
                # an unusable frame (non-empty, no rec_type / ticker): the read failed, same as a None
                prior_tickers = None
                prior_not_called = None
                errors.append("prior-day enter_now rows unreadable — cannot verify transitions "
                              "this run, suppressing all entries")
            else:
                prior_tickers = _called["tickers"]
                prior_not_called = _called["not_called"]
                prior_unknown = _called["unknown"]
                prior_allocs_unread = bool(_called["degraded"])
    except Exception as e:
        prior_tickers = None
        prior_not_called = None
        errors.append(f"prior enter_now lookup failed: {e}")

    # enter_now recommendation-log capture — the FULL RAW qualifying set
    # (every ENTER_NOW ticker, held or not — see the capture-vs-announce note
    # above), so grading coverage doesn't depend on a Watchlist visit on
    # cron-only days, and tomorrow's transition diff always has today's
    # baseline regardless of what's emailed today.
    #
    # Each row also records what the lane CALLED (`lane_call` / `email_call`, the same value: the cron
    # writes both): `watchlist_lane_call.capture_lane_call` over the engine's own eligibility reads and
    # the SAME `email_gate` on the SAME Grow dict the cron's C5a filter uses, so the tag and the email
    # can't disagree. A clear name already Ready yesterday (`prior_tickers`, read ABOVE) is tagged
    # `still_ready`, not `buy`: only new entries are sized, so tomorrow's no-size rule must not read it as
    # unsized (CaptureBuyUnsizedSeen). Scope is unchanged (same rows, same count). A row the 📋 Watchlist page wrote
    # first keeps its other columns (first writer wins) and gets the cron's email_call from a
    # column-scoped, upgrade-only UPDATE after the save (it also runs at the EDT 10:45 slot).
    _capture_error: "str | None" = None
    _lane_call_stripped = False
    _lane_call_untagged = False
    _email_call_update_error: "str | None" = None
    try:
        # bundle_map is load-bearing here, not a nicety: save_recommendations
        # upserts ON CONFLICT DO NOTHING with no UPDATE path anywhere, so the
        # FIRST writer of a (ticker, rec_date, 'enter_now') key wins for good.
        # This lane fires unattended ~09:45 ET daily while the app path needs a
        # 📋 Watchlist visit — so on most days this is the writer that lands,
        # and omitting the pillars here would leave the app-side fix a no-op.
        try:
            _grow_for_tag = grow_lane.get("grow") if isinstance(grow_lane, dict) else None
            _gate_for_tag = watchlist_lane.email_gate(_grow_for_tag)
            _lane_calls = {}
            for _c in qualifying:
                _ltk = str(_c.get("ticker", "")).strip().upper()
                _lane_calls[_ltk] = _wlc.capture_lane_call(
                    _ltk, held=held_set, scanner_go=scanner_go,
                    protective_ok=not protective_check_failed, protective=protective_tickers,
                    sold_ok=sold_today is not None, sold=sold_today or set(),
                    prior_ok=prior_tickers is not None, gate=_gate_for_tag, grow=_grow_for_tag,
                    prior_seen=prior_tickers)
        except Exception:
            _lane_calls = {}        # every row reads grow_unread: a post-ship row is never NULL
            _lane_call_untagged = True     # ...but say so: tomorrow's diff reads them as not called
        _rows = build_enter_now_rows(qualifying, held_set, today, sector_map, bundle_map,
                                     lane_calls=_lane_calls)
        if _rows:
            _save_result = db.save_recommendations(_rows)
            if _save_result.get("error"):
                errors.append(f"enter_now rec-log save error: {_save_result['error']}")
                _capture_error = str(_save_result["error"])
            _stripped_list = _save_result.get("stripped")
            _lane_call_stripped = isinstance(_stripped_list, (list, tuple, set)) and any(
                c in ("lane_call", "email_call") for c in _stripped_list)
            try:
                _upd = db.update_enter_now_email_call(
                    today, {k: _wlc.email_call_for(v) for k, v in _lane_calls.items()})
                if isinstance(_upd, dict) and _upd.get("error"):
                    _email_call_update_error = str(_upd["error"])
            except Exception as e:
                _email_call_update_error = str(e) or type(e).__name__
    except Exception as e:
        errors.append(f"enter_now rec-log capture failed: {e}")
        _capture_error = str(e) or type(e).__name__

    new_entries = (
        [] if prior_tickers is None else
        [c for c in eligible if str(c.get("ticker", "")).upper() not in prior_tickers]
    )

    # ── Sizing/economics parity with the interactive page (2026-09-22) ──────
    # The email showed ticker/score/entry-zone/R:R/stop/advisor-prose only —
    # no sizing, no dollar risk, no capital-basis impact — while the
    # interactive 📋 Watchlist page has carried all three since F-249/F-272.
    # Attached ONLY to the final EMAIL-ELIGIBLE, NEWLY-transitioning list
    # (`new_entries`), never to `qualifying`/`eligible` — those two feed the
    # enter_now rec-log capture ABOVE this block, which must stay exactly the
    # shape it was (capture scope and announce scope are deliberately
    # different; see the docstring). Mutating `new_entries`' own dicts after
    # capture has already run is safe precisely because capture already read
    # what it needed from `qualifying` before this point.
    #
    # Wholly best-effort: a failure here must never cost the entry its other,
    # already-working fields — this is display arithmetic, not part of the
    # ENTER_NOW decision itself. An absent field is the honest "not computed"
    # signal (per trade_economics' own explicit-state contract); a caller
    # must never fabricate a 0 in its place.
    if new_entries:
        try:
            _wl_pv = (
                float(port_df["Market Value"].sum())
                if port_df is not None and not port_df.empty else 0.0
            )
        except Exception:
            _wl_pv = 0.0
        # Same F-255 net-capital resolution every other headless lane uses
        # (compute_morning_picks, mirrored here). On any failure, fall back
        # to a basis value that is neither "unlevered" nor "levered" so
        # risk.capital_equivalent_risk reads it as "unknown" (never a false
        # "you're unlevered, nothing to disclose" claim) rather than
        # asserting a specific state we did not actually verify.
        # U7 C4: tightened to Robinhood's positions exactly as compute_morning_picks
        # does (`effective_capital.resolve`); its own snapshot read, the raw
        # holdings read above, this run's trades and the book's own prices.
        _wl_net_cap, _wl_basis = None, "unknown"
        _wl_acct = None
        _wl_j_net, _wl_j_state = None, "unknown"
        try:
            # AccountCashTwoState: strict read (made once above, for the held set), as in
            # compute_morning_picks. None = couldn't read -> basis "unknown" (never "unlevered");
            # {} = no cash set -> unlevered.
            if _account_cash_state.state(_wl_raw) != _account_cash_state.UNREAD:
                _wl_acct = _wl_raw if _wl_raw else None
                _wl_j_net, _wl_j_state = _margin_mod.resolve_net_capital(
                    _wl_pv, _wl_acct, ACCOUNT_CASH_STALE_DAYS, datetime.now(_ET),
                )
        except Exception:
            _wl_j_net, _wl_j_state = None, "unknown"
        try:
            _wl_prices = (
                dict(zip(port_df["Ticker"], port_df["Price"]))
                if port_df is not None and not port_df.empty
                and "Ticker" in port_df.columns and "Price" in port_df.columns
                else {}
            )
        except Exception:
            _wl_prices = {}
        _wl_eff = _effective_capital.resolve(
            _wl_pv, _wl_acct, _wl_j_net, _wl_j_state, _wl_bsnap, holdings_df,
            _wl_prices, datetime.now(_ET), trades_df=ctx.get("trades_df"),
            cash_check=_cash_as_of.decide(_wl_acct),   # inert: only net / state are read here
            leverage_ctx=_leverage_tier_ctx(ctx, datetime.now(_ET)),   # memoised: no extra read
        )
        _wl_net_cap, _wl_basis = _wl_eff["net"], _wl_eff["state"]
        for _e in new_entries:
            try:
                _e["sizing"] = _position_size_for_render(
                    _wl_pv, _e.get("price"), _e.get("stop"),
                    _e.get("entry_lo"), _e.get("entry_hi"),
                    net_capital=_wl_net_cap,
                )
                _e["net_capital"] = _wl_net_cap
                _e["capital_basis"] = _wl_basis
                _e["economics"] = trade_economics(
                    _e.get("price"), _e.get("stop"), _e.get("rr"),
                )
            except Exception as _ex:
                errors.append(f"{_e.get('ticker', '?')}: sizing/economics failed ({_ex})")

    # D5: a name the Watchlist held YESTERDAY (a G-28 macro / G-29 bear-day row)
    # was never captured as enter_now, so the day-over-day diff re-announces it
    # on the first ready day. Annotate it. Only tone/macro holds write ledger
    # rows, so a name held yesterday for news / stale data gets no note -- an
    # accepted gap. A failed read -> no annotation, never a claim it wasn't held.
    if new_entries:
        try:
            from stock_analyzer.gate_ledger import WATCHLIST_HOLD_LABELS
            _held_y = db.load_gate_holds_on_day_or_none(
                _prior_trading_day(today), list(WATCHLIST_HOLD_LABELS))
            if _held_y:
                for _e in new_entries:
                    _gid = _held_y.get(str(_e.get("ticker", "")).strip().upper())
                    if _gid in WATCHLIST_HOLD_LABELS:
                        _e["held_yesterday"] = WATCHLIST_HOLD_LABELS[_gid]
        except Exception as e:
            errors.append(f"held-yesterday lookup failed: {e}")

    # Watchlist ledger rows (D4): the cron grades deferral costs on days nobody
    # opens the page. Built here (pure), SAVED by cron_runner so a failed write
    # reds the heartbeat like every other cron write. G-28/G-29 skip held names.
    gate_ledger_rows: list = []
    try:
        from stock_analyzer.gate_ledger import build_watchlist_suppression_rows
        gate_ledger_rows = build_watchlist_suppression_rows(
            all_cards, rec_date=today, source="cron",
            sector_by_ticker=sector_map, held_tickers=held_set)
    except Exception as e:
        errors.append(f"watchlist gate-ledger rows failed: {e}")

    # entry-fail-closed C1: additive scan-log count of the earnings read over the
    # watchlist bundles loaded. None = the count itself failed (logged, never fatal).
    try:
        _earnings_states = earnings_states_summary(_earnings_state_map, _earnings_reason_map)
    except Exception as e:
        _earnings_states = None
        errors.append(f"earnings state count failed ({e})")

    # entry-fail-closed C2a: additive scan-log input -- the NOT-held-in-portfolio
    # names the advisor held because a fit / beta check couldn't run. Never fatal.
    # buy-check C4a: plus the names held because the S&P 500 read failed
    # (ENTRY_HELD cards with hold_kind "tone_unread").
    # buy-check C4m: plus the names held because the macro calendar couldn't be read.
    # buy-check C5 (chunk A): plus the names held because a holding in their sector
    # couldn't be priced (`fit_unpriced`, NEAR_ENTRY cards like fit_unknown).
    # buy-check C5 chunk B: plus the names held because the trade journal couldn't be
    # read (`trades_unread`).
    # buy-check C3b: plus the names held because their next earnings date couldn't be
    # confirmed (`earnings_unknown`, ENTRY_HELD like the unread checks). Log only (Q8).
    # ClusterWeightUncapped C3: plus the names the correlated-group check held as "no group
    # decision" (NEAR_ENTRY cards, suppression_kind group_unread / group_unmeasured, like
    # fit_unknown); the firm holds (kind "group", G-39) are listed in `_group_held` instead.
    _checks_held = {"fit_unknown": [], "beta_unknown": [], "fit_unpriced": [],
                    "tone_unread": [], "macro_unread": [], "trades_unread": [],
                    "earnings_unknown": [], "trend_unread": [], "stretch_unread": [],
                    "deterioration_unread": [],
                    group_cap.CHECK_GROUP_UNREAD: [], group_cap.CHECK_GROUP_UNMEASURED: []}
    _group_held: list = []
    _stretch_held: list = []
    # D1 C2 (G-42), log only: the not-held names whose card carries an own-chart EXIT hold (firm,
    # binding or stacked behind another hold: `behind` lists the other holds' gate ids), and the
    # not-held names that PASSED the own-chart check as a young listing (under 50 completed
    # sessions). A Buy verdict on under 50 bars is itself suspicious (the technical pillar needs 50
    # closes to count as measured), so the young count surfaces a truncated feed or a NaN-Close gap
    # that the pass would otherwise hide (R10 L1).
    _chart_held: list = []
    _chart_young: list = []
    try:
        for _c in all_cards:
            _k = _c.get("suppression_kind")
            _tk = str(_c.get("ticker", "")).strip().upper()
            if (_k in ("fit_unknown", "beta_unknown", "fit_unpriced",
                       group_cap.CHECK_GROUP_UNREAD, group_cap.CHECK_GROUP_UNMEASURED)
                    and _c.get("action") == "NEAR_ENTRY"
                    and _tk and _tk not in held_set):
                _checks_held[_k].append(_tk)
            elif (_k == group_cap.CHECK_GROUP and _c.get("action") == "NEAR_ENTRY"
                    and _tk and _tk not in held_set and _tk not in _group_held):
                _group_held.append(_tk)
            elif (_c.get("action") == "ENTRY_HELD" and _c.get("hold_kind") == "tone_unread"
                    and _tk and _tk not in held_set):
                _checks_held["tone_unread"].append(_tk)
            elif (_c.get("action") == "ENTRY_HELD" and _c.get("hold_kind") == "macro_unread"
                    and _tk and _tk not in held_set):
                _checks_held["macro_unread"].append(_tk)
            elif (_c.get("action") == "ENTRY_HELD" and _c.get("hold_kind") == "trades_unread"
                    and _tk and _tk not in held_set):
                _checks_held["trades_unread"].append(_tk)
            elif (_c.get("action") == "ENTRY_HELD" and _c.get("hold_kind") == "earnings_unknown"
                    and _tk and _tk not in held_set):
                _checks_held["earnings_unknown"].append(_tk)
            elif (_c.get("action") == "ENTRY_HELD" and _c.get("hold_kind") == "trend_unread"
                    and _tk and _tk not in held_set):
                _checks_held["trend_unread"].append(_tk)
            elif (_c.get("action") == "ENTRY_HELD" and _c.get("hold_kind") == "stretch_unread"
                    and _tk and _tk not in held_set):
                # counts only when it BINDS (a trend / news hold binds first): the OQ1 lane failure
                _checks_held["stretch_unread"].append(_tk)
            elif (_c.get("action") == "ENTRY_HELD" and _c.get("hold_kind") == "stretch"
                    and _tk and _tk not in held_set):
                _stretch_held.append({"ticker": _tk, "stretch": _c.get("gate_value")})
            elif (_c.get("action") == "ENTRY_HELD" and _c.get("hold_kind") == "deterioration_unread"
                    and _tk and _tk not in held_set):
                # counts only when it BINDS (a policy hold or an earlier abstention binds first):
                # the lane failure `watchlist_deterioration_unread`
                _checks_held["deterioration_unread"].append(_tk)
            # the own-chart log lists (independent of which hold binds): not-held names only
            if _tk and _tk not in held_set and _c.get("action") == "ENTRY_HELD" \
                    and isinstance(_c.get("chart_hold"), dict):
                _hl = _c.get("holds")
                _hl = _hl if isinstance(_hl, (list, tuple)) else ()   # a log list: absent reads as none
                _dh = next((h for h in _hl if isinstance(h, dict)
                            and h.get("check") == "deterioration"), {})
                _chart_held.append({
                    "ticker": _tk, "dd": _dh.get("gate_value"),
                    "clear_price": _c["chart_hold"].get("clear_price"),
                    "behind": sorted({str(h.get("gate_id")) for h in _hl
                                      if isinstance(h, dict) and h.get("check") != "deterioration"
                                      and h.get("gate_id")})})
            _pl = _c.get("entry_passed")
            _pl = _pl if isinstance(_pl, (list, tuple)) else ()   # a log list: absent reads as none
            if _tk and _tk not in held_set and any(
                    isinstance(p, dict) and p.get("check") == "deterioration"
                    and p.get("young") is True for p in _pl):
                _chart_young.append(_tk)
    except Exception as e:
        errors.append(f"held-checks summary failed ({e})")

    # 1c (one morning email): the email-eligible names that were ALSO Ready yesterday,
    # for the "Still Ready since yesterday" line. None -- never [] -- whenever a
    # suppressing check could not be read (`eligible` / `new_entries` are then forced
    # empty), because "none are still Ready" cannot be known. Display only: it feeds no
    # send decision, no allocation and no capture.
    # A display list must never fail the compute: a build / sort error (a non-numeric score)
    # leaves it None ("could not be built") and is reported in `errors`.
    if prior_tickers is None or protective_check_failed or sold_today is None:
        _still_ready = None
    else:
        try:
            _still_ready = sorted(
                ({"ticker": str(c.get("ticker", "")).upper(), "score": c.get("score")}
                 for c in eligible if str(c.get("ticker", "")).upper() in prior_tickers),
                key=lambda r: (r["score"] is None,
                               -(float(r["score"]) if r["score"] is not None else 0.0),
                               r["ticker"]))
        except Exception as e:
            _still_ready = None
            errors.append(f"still-ready list failed ({e})")

    # BuyWindowSplit Part 2 C2 (the Watchlist run record, a shadow write): two more lists over the
    # SAME population as `still_ready` (not held, not a scanner-Go pick, not under a protective
    # call, not sold today), None under the same unknown conditions, never [] where None is true.
    #   scanner_go_ready: Ready (ENTER_NOW) names left out of `entries` ONLY because they are
    #     today's scanner-Go picks (each is also in Grow Today's own list).
    #   trend_held: names whose card is held ONLY by the S&P 500 trend hold (G-37): ENTRY_HELD,
    #     at least one hold, every hold's check "trend" (a policy hold, a stretch hold or an
    #     abstention such as stretch_unread would show as another check; a fit / beta / group
    #     hold is a NEAR_ENTRY card, never ENTRY_HELD). Read from the card's own `holds`.
    #     None when any such card carries a `trend_unread` hold: the trend read failed, so
    #     "none held only by the trend" cannot be known.
    #   asset_types: ticker -> the bundle's asset type, so the record can tag ETFs without adding
    #     a key to the emailed entries (the budget reads `asset_type` off an entry).
    # Display / record only: nothing here sends, sizes, captures or holds.
    _scanner_go_ready = None
    _trend_held = None
    _held_ready = None      # D1 C5: the held Ready cards the email lists (None = couldn't be known)
    _unbuilt_ok = None      # D1 C5: the names that couldn't be built (None = couldn't be known)
    _asset_types = {k: v.get("asset_type") for k, v in bundle_map.items()}

    def _tk_of(c):
        return str(c.get("ticker", "")).strip().upper()

    def _pop_ok(c):   # the shared population filters: not held / protective / sold today
        k = _tk_of(c)
        return bool(k) and k not in held_set and k not in protective_tickers \
            and k not in sold_today
    if not (prior_tickers is None or protective_check_failed or sold_today is None):
        try:
            _scanner_go_ready = sorted({_tk_of(c) for c in qualifying
                                        if _pop_ok(c) and _tk_of(c) in scanner_go})
            _trend_held = sorted(
                ({"ticker": _tk_of(c), "score": c.get("score"),
                  "asset_type": _asset_types.get(_tk_of(c))}
                 for c in all_cards
                 if c.get("action") == "ENTRY_HELD" and _pop_ok(c) and _tk_of(c) not in scanner_go
                 and isinstance(c.get("holds"), list) and c["holds"]
                 and all(isinstance(h, dict) and h.get("check") == "trend"
                         for h in c["holds"])),
                key=lambda r: r["ticker"])
            # A failed S&P 500 trend read holds every otherwise-Ready name as the abstention
            # `trend_unread` (no "trend" hold), so the list above would read [] ("none held only
            # by the trend") when the trend could not be read at all: unknown, so None.
            if any(c.get("action") == "ENTRY_HELD" and _pop_ok(c) and _tk_of(c) not in scanner_go
                   and isinstance(c.get("holds"), list)
                   and any(isinstance(h, dict) and h.get("check") == "trend_unread"
                           for h in c["holds"])
                   for c in all_cards):
                _trend_held = None
        except Exception as e:
            _scanner_go_ready = None
            _trend_held = None
            errors.append(f"trend-held / scanner-Go list failed ({e})")
        # D1 C5 (Q2 b): the HELD Ready cards of the same population (each once, the card itself) and the
        # names that couldn't be built. Its own try: a failure here is None for both, never a crash and
        # never a change to the lists above. Display only.
        try:
            _seen_held: set = set()
            _hr: list = []
            for c in all_cards:
                k = _tk_of(c)
                if (watchlist_card_call.is_held_card(c) and _pop_ok(c) and k not in scanner_go
                        and k not in _seen_held):
                    _seen_held.add(k)
                    _hr.append(c)
            _unbuilt_ok = sorted({t for t in _unbuilt if t and t not in held_set
                                  and t not in protective_tickers and t not in sold_today
                                  and t not in scanner_go})
            _held_ready = _hr
        except Exception as e:
            _held_ready = None
            _unbuilt_ok = None
            errors.append(f"held-ready list failed ({e})")

    # WatchlistQuietFailures: typed so the cron fails the lane without parsing `errors`.
    # `entries_unchecked` = the reads that failed and held the WHOLE email-eligible set out
    # (fixed order); `n_ready_new` = the Ready names that would have been emailed had every
    # check read (see the docstring), i.e. what a failed check can have held out. Additive; changes no send or capture decision.
    # NOTE the "trades" code cannot fire in production: an unreadable journal makes
    # `sold_today` None AND `trades_read` False, so the shared entry check holds every name
    # (ENTRY_HELD / trades_unread), `qualifying` is empty and `_n_ready_new` is 0; the lane is
    # already reddened by `journal_read.failure_line`. Kept as a backstop, not live coverage.
    _entries_unchecked = [code for code, failed in (
        ("prior_ready_list", prior_tickers is None),
        ("sell_calls", protective_check_failed),
        ("trades", sold_today is None),
    ) if failed]
    # `n_ready_new` = the Ready names that WOULD have been emailed had every check read:
    # not held, not a scanner-Go pick, not under a protective call (when that read worked),
    # not sold today (when that read worked). A name another rule already kept out is not
    # something a failed check held out.
    _n_ready_new = sum(
        1 for c in qualifying
        if (_tk := str(c.get("ticker", "")).upper()) not in held_set
        and _tk not in scanner_go
        and (protective_check_failed or _tk not in protective_tickers)
        and (sold_today is None or _tk not in sold_today))

    return {
        "entries": new_entries, "built_at": built_at, "errors": errors,
        "reason": None, "gate_degraded": gate_degraded,
        "entries_unchecked": _entries_unchecked, "n_ready_new": _n_ready_new,
        "enter_now_capture_error": _capture_error,
        # WatchlistLaneCall, additive: the capture's lane_call / email_call columns were stripped (the DDL
        # is missing or PostgREST's schema cache is stale); the cron's email_call UPDATE failed; the names
        # that are new today because yesterday's email did not call them ([] none, None unknown) and any
        # unknown call values read as seen; the prior-day allocations read failed (every prior enter_now
        # name was read as seen); today's tagging itself failed (`lane_call_untagged`: every captured row reads
        # grow_unread). The flags feed `watchlist_lane_checks.lane_failures` / the log only.
        "lane_call_stripped": _lane_call_stripped,
        "lane_call_untagged": _lane_call_untagged,
        "email_call_update_error": _email_call_update_error,
        "prior_not_called": prior_not_called, "prior_unknown_calls": prior_unknown,
        "prior_allocs_unread": prior_allocs_unread,
        "still_ready": _still_ready,
        # BuyWindowSplit Part 2 C2, additive (see above): the names the S&P 500 trend hold alone
        # holds, the Ready names only Grow Today's Go dedup kept out of `entries`, and the
        # ticker -> asset type map the run record reads. None = could not be known.
        "trend_held": _trend_held, "scanner_go_ready": _scanner_go_ready,
        "asset_types": _asset_types,
        # D1 C5 (Q2 b), additive, display only: the held Ready cards the morning email lists and the
        # names whose bundle / card couldn't be built. None = could not be known; [] = none.
        "held_ready": _held_ready, "unbuilt": _unbuilt_ok,
        # WatchlistHeldSetIgnoresBroker B-c / B-f: the held-set log line and the email footer lines
        # for the ENTER_NOW names this run's Robinhood leg alone kept out (`qualifying` minus the
        # journal's own holdings and today's buys). Display only: no send gate, size or capture.
        "held_check": _held_check(_wlb, [str(c.get("ticker", "")) for c in qualifying], _wl_raw_held),
        "fit_read": fit_read, "beta_read": beta_read,
        "fit_state": _fit_state, "checks_held": _checks_held,
        # ClusterWeightUncapped C3, additive: the run's group read ({"state", "reason",
        # "source": "shared" | "own"}; unread reddens the lane via
        # `group_cap_surfaces.failure_line`) and the not-held names the cap held (firm, G-39).
        "group_cap": {"state": _group_read.get("state"), "reason": _group_read.get("reason"),
                      "source": _group_source},
        "group_held": _group_held,
        # B3: the not-held names the price-stretch check firmly held (G-40 is written only when
        # stretch is the sole hold); log only, no email or lane effect.
        "stretch_held": _stretch_held,
        # D1 C2 (G-42), log only: the not-held names with an own-chart EXIT hold (`behind` = the
        # gate ids of any other hold on the card) and the not-held young listings the own-chart check
        # passed on a Buy verdict.
        "chart_held": _chart_held, "chart_young": _chart_young,
        # XcheckGrowTodaySize C2, log only: the not-held names the price cross-check held (their
        # two price sources disagree) and the ones it couldn't check (sized, with the note).
        "price_held": sorted(set(_price_held_wl)),
        "price_unchecked": sorted(set(_price_unchecked_wl)),
        "entry_run": _entry_run, "gate_ledger_rows": gate_ledger_rows,
        # CronBetaUnreadAppReads step 1, additive and log only: why this run's book beta was
        # unread (`beta_read_cause.why`; None = read, or a flat book). No decision reads it.
        "beta_unread_why": _beta_unread_why,
        # Additive, log only: the book beta this run's checks read (None = unread, or a flat
        # book). The cron's positive "beta read, a name's own beta unread" line reads it.
        "portfolio_beta": portfolio_beta,
        # Additive -- news_feed.feed_state over the watchlist bundles loaded.
        "news_feed": news_feed.feed_state(_news_status_map),
        # Additive -- {"counts": {state: n}, "failed_tickers": [...]} (or None).
        "earnings_states": _earnings_states,
        # C3b-8b, additive: {TICKER: {"df": frame}} for the final ENTER_NOW cards (the budget
        # pass's room-link pass reads it; a price-held card is absent). Not on the early returns.
        "room_bundles": _room_bundles,
    }


# ── Daily new-position budget (docs/plans/daily-new-position-budget.md) ──────
# Push surfaces (emails) WRITE allocations; this module only orchestrates the
# strict reads + the pure daily_budget decision. kind -> allocation `source`.
_BUDGET_SOURCE = {"pick": "scan:morning", "entry": "scan:watchlist",
                  "intraday": "intraday"}


def _budget_candidate(item: dict, kind: str) -> dict:
    """daily_budget candidate dict from a pick / watchlist entry / intraday
    entry. A watchlist entry's `score` IS its composite (the email labels it
    so); a pick carries `composite_score` and its momentum in `score`."""
    if kind == "entry":
        comp, mom = item.get("score"), None
    else:
        comp, mom = item.get("composite_score"), item.get("score")
    cand = {
        "ticker":    str(item.get("ticker") or "").strip().upper(),
        "composite": comp,
        "momentum":  mom,
        "is_etf":    item.get("asset_type") == "etf",
        "price":     item.get("price"),
        "sizing":    item.get("sizing"),
    }
    # ClusterWeightUncapped C5b: the stamps the post-trade rooms read, copied only when the item
    # carries them (an unstamped item is the candidate it always was).
    for stamp_key in ("sector", "sector_exempt", "group_room"):
        if stamp_key in item:
            cand[stamp_key] = item.get(stamp_key)
    return cand


def _room_history_bundle(ticker):
    """{"df": frame} from one 6-month history fetch, or None (a failure or an empty frame). Never
    raises. The link pass's one attempt per missing name."""
    try:
        df = fetch_price_history(ticker, "6mo")
        if isinstance(df, pd.DataFrame) and not df.empty:
            return {"df": df}
    except Exception:
        pass
    return None


def _worst_room_links(tickers) -> dict:
    """Every ticker linked to every other, all worst: the last-resort `room_links`."""
    every = sorted({n for n in (str(t).strip().upper() for t in tickers if t is not None) if n})
    many = len(every) >= 2
    return {"neighbours": {n: [x for x in every if x != n] for n in every} if many else {},
            "components": [every] if many else [], "worst": every if many else []}


def _room_links_for_run(link_spec, allocs, room_frame, items, today):
    """C3b-8b: (room_links | None, {"line": str, "failed": str | None}) for one run. Names that
    join = Grow's picks (`link_spec["grow"]`, {} when none), the emailed Watchlist tickers
    (`["also"]`) and every unreleased row of `allocs`, less the holdings frame's held names; pairs are
    measured on `link_spec["bundles"]` (a name with no usable bundle gets ONE history fetch, then reads
    unmeasured = linked). room_links None = nothing to add (the passed links stand: Grow's own). A
    failure never leaves a name Grow-only: it ends in `extend` over every pair read linked, and if that
    fails too, `cap_room.link_candidates` over every ticker with no bundles (all unmeasured), and
    last a hand-built all-linked dict; `failed` then says why. A missing price history is not a failure
    (its pairs read linked and the email's room note states the cut). Never raises."""
    from stock_analyzer import lane_room_links as _lrl
    names, states, fetched, fetch_failed, err = None, {}, 0, 0, None
    spec = link_spec if isinstance(link_spec, dict) else {}
    _g = spec.get("grow")
    grow = _g if isinstance(_g, dict) else {}
    try:
        names = _lrl.link_names(grow, allocs, _lrl.held_from_frame(room_frame),
                                also=spec.get("also"))
        if names is None:
            return None, {"line": _lrl.links_log_line(None, {}), "failed": None}
        if names.get("failed") is True:
            err = "the link names couldn't be decided"
            states = {}
        else:
            bmap = _lrl._bundle_map(spec.get("bundles"))
            for n in sorted({x for pair in names["pairs"] for x in pair}):
                if _lrl.bundle_ok(bmap.get(n)):
                    continue
                b = _room_history_bundle(n)      # one attempt per name per run
                if b is None:
                    fetch_failed += 1
                else:
                    fetched += 1
                    bmap[n] = b
            states = _lrl.measure(names["pairs"], bmap, today)
        links = _lrl.extend(grow, names, states).get("room_links")
        if not isinstance(links, dict):
            raise ValueError("no room_links were built")
        return links, {"line": _lrl.links_log_line(names, states, fetched, fetch_failed, err),
                       "failed": err}
    except Exception as exc:
        err = f"{type(exc).__name__}: {str(exc)[:80]}"
    try:
        if names is None:
            raise ValueError("no names")
        links = _lrl.extend(grow, names, {}).get("room_links")
        if not isinstance(links, dict):
            raise ValueError("no room_links were built")
    except Exception:
        tickers: list = []
        try:
            tickers = [it.get("ticker") for it in (items if isinstance(items, (list, tuple)) else ())
                       if isinstance(it, dict)]
            if isinstance(allocs, dict):
                tickers += list(allocs)
            tickers += list(_lrl._also_names(spec.get("also")))
            links = cap_room.link_candidates(tickers, {}, today)
        except Exception:
            links = _worst_room_links(tickers)
    return links, {"line": _lrl.links_log_line(names, {}, fetched, fetch_failed, err),
                   "failed": err}


def run_daily_budget(today, now, budget_inputs, emailed, others=(), *,
                     room_frame=cap_room.NOT_WIRED, known_items=(), room_links=None,
                     link_spec=None) -> dict:
    """Never-raises wrapper around `_run_daily_budget`. If the budget pass
    itself crashes, every size it was meant to bound is WITHHELD (status
    budget_unknown) rather than left at its un-budgeted F-255 size -- an
    unchecked budget must never read as an unlimited one -- and the result
    carries `crashed` so the lane can fail its heartbeat.

    ClusterWeightUncapped C5b (keyword-only): `room_frame` = `compute_morning_picks`'s
    `cap_room_frame` (the post-trade sector / group rooms); `cap_room.NOT_WIRED` (the default) =
    no rooms, the pre-C5 sizes; None or a frame that isn't ok withholds every size and says so in
    `budget["room_unknown"]` (["frame"]). `known_items` = every other item this run decided (the
    rest of the picks, overflow picks, go-picks) so an emailed size whose name isn't sized here
    still resolves its buckets; `room_links` = Grow Today's `grow["room_links"]` (OQ3). The result
    gains `budget["room_unknown"]` (None = not wired / nothing unbounded, else the names, or
    ["frame"]), `budget["rooms"]` (the room ledger's summary, None when not wired) and, only when a
    stamp column was missing in the database, a top-level `stamps_dropped` True.

    C3b-8b (keyword-only): `link_spec` = {"grow": the run's grow dict, "also": the emailed Watchlist
    tickers, "bundles": {ticker: held_data-shaped bundle}} turns on the room-link pass: the names
    that join (`lane_room_links.link_names`) are measured and merged into `room_links` before the
    rooms are built, so an emailed Watchlist entry and every unreleased allocation share the group
    room with the run's Grow picks. None (the default) = no pass, identical to before. With a
    spec the result also gains `links_line` (the log line) and `links_failed` (None or why every
    pair read linked)."""
    try:
        return _run_daily_budget(today, now, budget_inputs, emailed, others,
                                 room_frame, known_items, room_links, link_spec)
    except Exception as exc:
        why = "the budget check failed"
        for _k, it in list(emailed) + list(others):
            sz = it.get("sizing") if isinstance(it, dict) else None
            if isinstance(sz, dict) and "shares" in sz:
                it["sizing"] = _daily_budget.apply_to_sizing(
                    sz, {"status": _daily_budget.BUDGET_UNKNOWN, "reason": why})
        return {"budget": {"state": "unknown", "reason": why, "pct_used": None,
                           "used_logged": None, "used_allocated": None,
                           "used_list": None, "left": None, "leverage_left": None,
                           "left_after_others": None, "leverage_left_after_others": None,
                           "over_line_pct": None,
                           "save_failed": False,
                           "room_unknown": None, "rooms": None,
                           "basis_source": None, "broker_gap": None,
                           "broker_rec": None},
                "per_ticker": {}, "save_failed": False, "save_error": None,
                "written": 0, "crashed": f"{type(exc).__name__}: {str(exc)[:120]}"}


def _run_daily_budget(today, now, budget_inputs, emailed, others=(),
                      room_frame=cap_room.NOT_WIRED, known_items=(), room_links=None,
                      link_spec=None) -> dict:
    """Size a lane's candidates against today's new-position budget and (for
    the EMAILED set) write the allocations. Never raises.

    today: plain ET `date` (never a datetime). now: tz-aware datetime.
    budget_inputs: compute_morning_picks' `budget_inputs` (None/{} -> unknown).
    emailed / others: lists of (kind, item) with kind in "pick" | "entry" |
    "intraday" and item the pick / entry dict. EMAILED items are sized in ONE
    joint composite-first pass against what is left after logged buys and
    existing allocations, and their new sizes are written (source by kind,
    first writer wins). OTHERS (e.g. non-emailed picks, rec-log only) are
    sized afterwards from what is left; they are never written. Every item's
    `sizing` is REPLACED with the budget-adjusted dict (so the email and the
    rec-log row show the same size); a candidate whose budget status is
    unknown/exhausted loses its size keys but the call itself is untouched.

    Reads are STRICT: trades via `load_trades_or_none` (a failed read must
    never collapse to "nothing bought today"), allocations via
    `load_budget_allocations_or_none`. Any None -> every budget-consuming
    size is withheld (status budget_unknown) with a visible reason.

    Returns {"budget": <flat dict the email renderers read: state, reason,
    pct_used, used_logged, used_allocated, used_list, left, over_line_pct,
    left_after_others / leverage_left_after_others (the day budget's and the leverage room's
    figures after the OTHERS' pass; None unless that pass is "ok"), save_failed, basis_source,
    broker_gap, broker_rec (the Robinhood check;
    primitives only), holders (BuyWindowSplit 1a-ii: the emailed-but-not-logged
    allocations holding room, from this run's read BEFORE it wrote anything --
    None = couldn't read, [] = none), limited (an EMAILED item was cut or withheld
    by the room)>, "per_ticker": {...}, "save_failed": bool,
    "save_error": str | None, "written": int}.
    """
    bi = budget_inputs if isinstance(budget_inputs, dict) else {}
    try:
        trades_df = db.load_trades_or_none()
    except Exception:
        trades_df = None
    try:
        allocs = db.load_budget_allocations_or_none(today)
    except Exception:
        allocs = None
    try:
        logged = _daily_budget.buys_on_et_day(trades_df, today)
    except Exception:
        logged = None
    try:
        # U7 C3: the basis is fed the RAW journal pair, then tightened to
        # Robinhood's positions when they say less (`effective_capital`).
        basis = _effective_capital.reconciled_basis(bi, trades_df, today, now)
    except Exception:
        basis = {"state": "unknown", "basis": None,
                 "reason": "net capital couldn't be determined",
                 "lag_adjustment": 0.0}

    emailed = [(k, it) for k, it in emailed if isinstance(it, dict)]
    others = [(k, it) for k, it in others if isinstance(it, dict)]
    # C5b: the post-trade sector / group rooms. `meta` comes from EVERY item this run decided (the
    # emailed set first, then the others, then `known_items`), with the OQ3 links applied, so an
    # emailed size for a name this pass doesn't size still resolves its buckets; a missing frame or
    # stamp is `room_unknown` (the lane goes red) and withholds that size.
    wired = room_frame is not cap_room.NOT_WIRED
    rooms1 = rooms2 = cap_room.NOT_WIRED
    room_unknown = None
    links_line = links_failed = None
    if wired and link_spec is not None:
        # C3b-8b: the link pass sits on THIS run's strict allocations read (`allocs`, the same map the
        # Ledger charges), after it and before the rooms are built, so every name that holds dollars
        # here is linked and every stamp below carries the links. Never raises.
        _ext, _li = _room_links_for_run(
            link_spec, allocs, room_frame,
            [it for _k, it in emailed + others] + [it for it in (known_items or ())
                                                   if isinstance(it, dict)], today)
        if _ext is not None:
            room_links = _ext
        links_line, links_failed = _li.get("line"), _li.get("failed")
    if wired:
        rooms1 = cap_room.build_rooms(
            room_frame,
            [it for _k, it in emailed + others] + [it for it in (known_items or ())
                                                   if isinstance(it, dict)],
            room_links)
        rooms2 = rooms1
        # named BEFORE the sizes are rewritten below: a withheld size has no `shares` to read.
        # A missing frame is NOT named here: "frame" is reported below only when the frame is what
        # withheld the sizes (the budget stopped earlier for another reason = no false red).
        if cap_room.usable(rooms1):
            room_unknown = cap_room.unknown_names(rooms1, [it for _k, it in emailed + others])
    res1 = _daily_budget.allocate(
        basis, logged, allocs,
        [_budget_candidate(it, k) for k, it in emailed], rooms=rooms1)

    # Pass 2 sees pass 1's NEW consumption as if already allocated (or, for a
    # ticker the owner already bought today, as logged $ -- allocate() never
    # counts an allocation for a logged ticker, so carry it on the other side).
    # The day budget is a FLOW and sees `logged2`; the leverage room is a STOCK, and a
    # logged ticker's pass-1 size is not in gross yet, so it is passed as `committed`
    # (an alloc2 entry is already counted by both rooms, so it is never also committed).
    alloc2 = None if allocs is None else dict(allocs)
    logged2 = None if logged is None else dict(logged)
    committed2 = 0.0
    if res1["state"] == "ok" and alloc2 is not None and logged2 is not None:
        for tk, ent in res1["per_ticker"].items():
            if ent["status"] in (_daily_budget.SIZED, _daily_budget.BUDGET_PARTIAL):
                if tk in logged2:
                    logged2[tk] = logged2[tk] + ent["dollars"]
                    committed2 += ent["dollars"]
                else:
                    alloc2[tk] = {"shares": ent["shares"], "dollars": ent["dollars"]}
    if wired:
        # pass 1's sizes for names already LOGGED today are in neither the holdings nor the
        # allocations: carry them to pass 2's rooms (an alloc2 entry is already charged)
        rooms2 = {**rooms1, "extra_committed": cap_room.carry(res1, logged) or None}
    res2 = _daily_budget.allocate(
        basis, logged2, alloc2,
        [_budget_candidate(it, k) for k, it in others], committed=committed2, rooms=rooms2)

    per = dict(res2["per_ticker"])
    per.update(res1["per_ticker"])  # emailed wins on any (never expected) overlap
    for _kind, it in emailed + others:
        tk = str(it.get("ticker") or "").strip().upper()
        if isinstance(it.get("sizing"), dict):
            it["sizing"] = _daily_budget.apply_to_sizing(it["sizing"], per.get(tk))

    rows = []
    if res1["state"] == "ok":
        for kind, it in emailed:
            tk = str(it.get("ticker") or "").strip().upper()
            ent = res1["per_ticker"].get(tk)
            if not ent or ent["status"] not in (_daily_budget.SIZED,
                                                _daily_budget.BUDGET_PARTIAL):
                continue
            rows.append({
                "budget_date":     today,
                "ticker":          tk,
                "dollars":         ent["dollars"],
                "shares":          ent["shares"],
                "price":           it.get("price"),
                "composite_score": _budget_candidate(it, kind)["composite"],
                "source":          _BUDGET_SOURCE.get(kind, "scan:morning"),
                "basis_dollars":   basis.get("basis"),
                "budget_pct":      DAILY_NEW_POSITION_BUDGET_PCT,
                # C5b (OQ1): the buckets this size was decided under, so a later run charges it
                # to the right sector and group; legacy rows (no stamp) are charged worst case
                **(({**cap_room.row_stamp(rooms1["meta"].get(tk)),
                     "sizing_version": _daily_budget.BUDGET_SIZING_VERSION}) if wired else {}),
            })
    save_failed, save_error, stamps_dropped = False, None, False
    if rows:
        try:
            out = db.save_budget_allocations(rows)
        except Exception as exc:
            out = {"error": f"raised: {str(exc)[:120]}"}
        stamps_dropped = bool(out.get("stamps_dropped"))   # C5b: the DDL isn't applied yet
        # Contract (plan, chunk-3): error alone misses the no-DB path (error
        # None, saved 0) and dropped rows (an emailed size never recorded).
        # A forced run (ALERT_FORCE) on a weekend/holiday has every row dropped
        # by write_guards (error None, saved 0, skipped_non_trading == n): that
        # is a deliberate no-op, not a lost size -- never a red lane.
        _all_non_trading = (out.get("error") is None
                            and out.get("skipped_non_trading") == len(rows))
        if not _all_non_trading and not (
                out.get("error") is None and out.get("saved") == len(rows)
                and not out.get("dropped_invalid")):
            save_failed = True
            save_error = str(out.get("error") or
                             f"saved {out.get('saved')}/{len(rows)}, "
                             f"dropped {out.get('dropped_invalid')}")[:160]

    reason = None
    if res1["state"] == "unknown":
        # allocate()'s own top-level reason survives even when every emailed
        # item is a no-size marker (no per-ticker budget_unknown entry).
        reason = (res1.get("reason")
                  or next((e.get("reason") for e in res1["per_ticker"].values()
                           if e["status"] == _daily_budget.BUDGET_UNKNOWN and e.get("reason")),
                          None)
                  or basis.get("reason"))
    elif res1["state"] == "called":
        reason = basis.get("reason")
    # C5b: a size the rooms couldn't bound (no frame, or no sector / group stamp) is withheld; the
    # lane reads this and goes red. None = the rooms weren't wired.
    if wired:
        if (not room_unknown and res1["state"] == "unknown"
                and res1.get("reason") == cap_room.UNMEASURED_REASON):
            room_unknown = ["frame"]     # the ledger couldn't be built from a usable-looking input
    over_pct = None
    b_amt = _f(basis.get("basis"))
    if (res1["state"] == "ok" and b_amt and b_amt > 0
            and res1["used_logged"] > res1["budget"] + 1e-9):
        over_pct = res1["used_logged"] / b_amt * 100.0
    budget = {
        "state": res1["state"], "reason": reason,
        "pct_used": res1.get("pct_used"),
        "used_logged": res1.get("used_logged"),
        "used_allocated": res1.get("used_allocated"),
        "used_list": res1.get("used_list"),
        "left": res1.get("left"),
        "leverage_left": res1.get("leverage_left"),
        # HeldDayEmailBuyWords (Q2 = a'): the room left AFTER pass 2 sizes every OTHER pick, which is
        # what a Still Ready name (never sized in the cron) can still count on; None unless pass 2
        # is "ok" (a pass that couldn't run says nothing, and is never read as pass 1's room).
        # Read-only: no size, allocation row or write above depends on them.
        "left_after_others": res2.get("left") if res2.get("state") == "ok" else None,
        "leverage_left_after_others": (res2.get("leverage_left") if res2.get("state") == "ok"
                                       else None),
        "over_line_pct": over_pct,
        "save_failed": save_failed,
        "room_unknown": room_unknown,
        "rooms": res1.get("rooms") if wired else None,
        # BuyWindowSplit 1a-ii: `allocs` / `logged` are this run's reads from BEFORE
        # save_budget_allocations, so a name this run just wrote is not a holder.
        # `limited` looks at the EMAILED set only (the others are rec-log only).
        "holders": _budget_room.holders(allocs, logged),
        "limited": any(_budget_room.limited_status(e.get("status"), e.get("exhausted_by"),
                                                   e.get("cut_by"))
                       for e in res1["per_ticker"].values()),
        **_effective_capital.broker_fields(basis),
    }
    out_res = {"budget": budget, "per_ticker": per, "save_failed": save_failed,
               "save_error": save_error, "written": 0 if save_failed else len(rows),
               "stamps_dropped": stamps_dropped}
    if link_spec is not None:
        out_res["links_line"] = links_line
        out_res["links_failed"] = links_failed
    return out_res


def pullback_read(spy_6mo, fragility, threshold: float, today: date | None = None) -> dict:
    """Reactive drawdown read with an honest "couldn't read" state (IndexDayChangeSiblings).

    Did the broad market ACTUALLY fall ≥ `threshold` (a negative %) over the latest ONE
    session? Returns {"state": "fired" | "clear" | "unread", "pullback": <exposure framing>
    | None, "cause": <why unread> | None}.

    A day move is ONE NYSE session, so the pair must be adjacent sessions
    (`index_move.ticker_day_move`): when Yahoo drops a session, a two-session fall can't
    fire the "closed X% today" email and a real -3% day can't hide behind an up day. And,
    when `today` is given, the last bar must be the session this EOD run expects
    (`protective_coverage.expected_session(today, lane="eod")`, the same detector as the
    price coverage), so a lagging or missing tonight's bar can't re-label yesterday's move as
    today's and re-send it. `today=None` skips that second leg. Unread = SPY unreadable, the
    pair isn't one session, or tonight's bar isn't there yet: never "clear", never fired.

    This observes reality (the index IS down), the most reliable leg of the
    pullback-awareness frame, distinct from the pre-market REGIME risk-off. The
    book-implied move reuses the fragility ×-market multiplier so the displayed
    numbers tie out with the Home fragility gauge. Never raises."""
    def _unread(cause: str) -> dict:
        return {"state": "unread", "pullback": None, "cause": cause}

    try:
        if spy_6mo is None or getattr(spy_6mo, "empty", True) or "Close" not in spy_6mo.columns:
            return _unread("SPY's 6-month history couldn't be read")
        mv = index_move.ticker_day_move("SPY", spy_6mo.index, spy_6mo["Close"].values, today=today)
        if mv["state"] == "short":
            return _unread("SPY's 6-month history couldn't be read")
        if mv["state"] == "gap":
            cause = mv["cause"]
            if mv["missing"]:
                cause += ", so tonight's move isn't one session"
            return _unread(cause)
        if today is not None:
            expected = protective_coverage.expected_session(today, lane="eod")
            bar = mv["bar_session"]
            if expected is not None and bar is not None and bar < expected:
                return _unread(f"Yahoo has no SPY close for {index_move.fmt_days([expected])} yet")
            if expected is not None and bar is not None and bar > expected:
                return _unread(f"SPY's last close is dated {index_move.fmt_days([bar])}, "
                               f"not the {index_move.fmt_days([expected])} session this run reads")
        idx_pct = float(mv["pct"])
    except Exception:
        return _unread("SPY's 6-month history couldn't be read")
    if idx_pct > threshold:        # threshold is negative; fire only on a deep-enough drop
        return {"state": "clear", "pullback": None, "cause": None}
    frag = fragility or {}
    mult = frag.get("mult")
    book_implied = round(mult * idx_pct, 1) if mult else None   # mult>0, idx_pct<0 → negative
    return {"state": "fired", "cause": None, "pullback": {
        "index_pct": round(idx_pct, 1),
        "book_implied_pct": book_implied,
        "severity": frag.get("severity"),
        "mult": mult,
        "exposed": frag.get("exposed") or [],
    }}


def _assess_pullback(spy_6mo, fragility, threshold: float) -> dict | None:
    """The fired exposure framing or None (a clear day AND an unread check are both None
    here; `pullback_read` tells them apart). Kept as the one-session-adjacency-only wrapper
    (no expected-session leg: no `today`)."""
    return pullback_read(spy_6mo, fragility, threshold)["pullback"]


def compute_eod(today: date | None = None, pullback_threshold: float = PULLBACK_ALERT_INDEX_PCT) -> dict:
    """End-of-day job inputs: today's snapshot rows (for the Today's-P&L baseline)
    + a reactive pullback read. Returns {"snapshot_rows": [...], "pullback": {...}|None,
    "pullback_check": {"state": "fired"|"clear"|"unread", "cause": str|None}|None (None = no
    book was read, so no check ran), "gross_book": float|None, "built_at": <ET iso>, "errors": [...], plus held_data /
    port_df / port_risk / held_tickers}. Never raises. `gross_book` is the book's true
    market value (raw shares x close, summed over `book_positions`; falls back to
    port_df Market Value only when the book can't be built); `snapshot_rows` keeps
    the truncated int(shares) Today's-P&L baseline on purpose (see the body).

    N1 provenance (docs/plans/account-snapshot-repair.md C4), also returned:
    `journal_max_trade_id` (highest trades.id read BEFORE holdings; None =
    unreadable) and `book_positions` ({TICKER: {"shares", "close"}} behind
    `gross_book`; {} for a real all-cash account, None = couldn't be built).

    Sell-check-unread C5, also returned: `coverage` (protective_coverage.price_coverage
    at the EOD, None = couldn't verify) and `eod_withheld` (held names priced from a saved
    copy OR whose price history ends before today's session, kept out of snapshot_rows /
    book_positions / gross_book; the cron counts them unpriced).

    snapshot_rows shape matches db.save_daily_snapshot: {ticker, shares, close_price}.
    Reuses the SAME _build_context as the protective run (post-close → last close
    is final)."""
    today = today or datetime.now(_ET).date()
    # N1: read the journal's max trade id BEFORE _build_context reads holdings.
    # A trade inserted between the two reads is then either already in the
    # holdings ("already reflected" for plan_repairs) or late (id > max) and
    # repairable. Residual: the app inserts a trade and saves holdings as two
    # calls, so a trade inserted just before this read whose holdings write lands
    # after the holdings read (or fails) has id <= max yet is absent from the
    # book, and can't be detected (~1 s window; plan "Contracts and residuals").
    # The reverse order is strictly worse.
    try:
        journal_max_trade_id = db.load_max_trade_id_or_none()
    except Exception:
        journal_max_trade_id = None
    ctx = _build_context(today)
    built_at = datetime.now(_ET).isoformat()
    if not ctx.get("ok"):
        return {"snapshot_rows": [], "pullback": None, "pullback_check": None,
                "built_at": built_at,
                "errors": ctx.get("errors", []), "reason": ctx.get("reason"),
                "journal_max_trade_id": journal_max_trade_id,
                # an all-cash account is a real, empty book (gross 0); any
                # other failure means no book was read.
                "book_positions": {} if ctx.get("reason") == "no_holdings" else None}

    port_df = ctx["port_df"]
    # Sell-check-unread C5 (U-E): a held name served from the Supabase last-known-
    # good copy is NOT today's close (nor is a US name whose last clean bar is before
    # today's session, U-D promoted 2026-12-15). It counts as unpriced at the EOD: it is kept
    # out of snapshot_rows / book_positions / gross_book (so no cached price is
    # recorded as today's) and the cron turns it into the partial_price_outage
    # failure. Never raises: coverage None = unverified (nothing withheld here; the
    # cron's own held_tickers check still covers an unlisted name).
    try:
        coverage = protective_coverage.price_coverage(
            ctx.get("held_tickers"), ctx.get("held_data"), port_df,
            expected_session=protective_coverage.expected_session(today, lane="eod"))
    except Exception:
        coverage = None
    withheld = set(protective_coverage.eod_withheld(coverage))

    snapshot_rows = []
    for _, row in port_df.iterrows():
        px = _f(row.get("Price"))
        sh = _f(row.get("Shares"))
        t = str(row.get("Ticker", "")).upper()
        if t in withheld:
            continue
        if t and px and px > 0 and sh and sh > 0:
            snapshot_rows.append({"ticker": t, "shares": sh, "close_price": px})

    # The book's TRUE market value (price x raw shares) -- the same total the
    # live app uses (`port_df["Market Value"].sum()`). snapshot_rows keeps
    # build_portfolio_df's int(shares) on purpose: it is the Today's-P&L
    # baseline, and daily_pnl's drift check relies on both sides of that
    # comparison being truncated the same way. The account history must not
    # inherit that truncation, so it gets this total instead (2026-10-12).
    #
    # N1 (2026-11-02): the book is recorded as `book_positions` (exact shares x
    # close) and gross_book is the SAME sum over it, so
    # account_snapshot_repair.plan_repairs (which re-sums shares x close)
    # reproduces the stored gross exactly (its caller contract (c)). Market Value
    # is only the fallback when the book can't be built.
    book_positions = None
    try:
        if "Ticker" in port_df.columns and "Price" in port_df.columns:
            _book: dict = {}
            for _, row in port_df.iterrows():
                t = str(row.get("Ticker") or "").strip().upper()
                px = _f(row.get("Price"))
                sh = _trim_sizing.exact_shares(row)
                if not t or px is None or not math.isfinite(px) or px <= 0 or sh <= 0:
                    continue
                if t in withheld:
                    continue          # saved-copy price: never recorded (U-E)
                if t in _book:
                    _book[t]["shares"] = round(_book[t]["shares"] + sh, 6)
                else:
                    _book[t] = {"shares": sh, "close": float(px)}
            # Rows present but none priced / sized is "couldn't build the
            # book", never a real empty book (that would record gross 0.0).
            book_positions = _book if (_book or port_df.empty) else None
    except Exception:
        book_positions = None

    gross_book = None
    if book_positions is not None:
        gross_book = round(sum(v["shares"] * v["close"] for v in book_positions.values()), 2)
    elif "Market Value" in port_df.columns and not withheld:
        # Skipped (gross_book stays None) whenever a name is withheld: the column
        # sums every port_df row, so it would record the saved-copy price (U-E).
        try:
            import pandas as _pd_gb   # this module has no top-level pandas import
            _mv = _pd_gb.to_numeric(port_df["Market Value"], errors="coerce")
            if _mv.notna().any():
                gross_book = round(float(_mv.sum(skipna=True)), 2)
        except Exception:
            gross_book = None

    pb_read = pullback_read(ctx["spy_6mo"], ctx["fragility"], pullback_threshold, today=today)
    pullback = pb_read["pullback"]
    return {"snapshot_rows": snapshot_rows, "pullback": pullback,
            # IndexDayChangeSiblings: tells "clear" from "couldn't read" (the cron logs the
            # latter; None here = this run read no book, so no check ran)
            "pullback_check": {"state": pb_read["state"], "cause": pb_read["cause"]},
            "gross_book": gross_book,
            "journal_max_trade_id": journal_max_trade_id,
            "book_positions": book_positions,
            # Additive (sell-check-unread C5): the EOD price coverage (None = couldn't
            # verify) and the saved-copy names kept out of every book figure above.
            "coverage": coverage, "eod_withheld": sorted(withheld),
            "built_at": built_at, "errors": list(ctx["errors"]),
            "held_data": ctx.get("held_data", {}),
            # Additive (2026-09-15, portfolio_risk_snapshots capture) — both
            # already computed by this same _build_context call, at zero extra
            # fetch cost. `port_df` gives the EOD cron step sector/single-name
            # gate-weight columns; `port_risk` gives it the already-computed
            # beta (None when the risk computation itself failed above —
            # callers must treat that as "couldn't be built", never as beta=0,
            # same contract _build_context's own docstring already states).
            "port_df": ctx.get("port_df"), "port_risk": ctx.get("port_risk"),
            # Additive (RiskListwiseYoung C2): the same coverage, logged beside the
            # portfolio_risk_snapshot write (None = not built).
            "risk_coverage": ctx.get("risk_coverage"),
            # Additive (2026-10-09) — the same raw held-ticker list
            # `_build_context` returns (see its own comment above); feeds
            # `risk_metric_history.build_portfolio_risk_snapshot`'s
            # `held_tickers` kwarg so the EOD cron's correlation write can
            # detect a ticker missing from `held_data` entirely (circularity
            # guard — see that function's docstring).
            "held_tickers": ctx.get("held_tickers"),
            "manual_stops_unreadable": bool(ctx.get("manual_stops_unreadable")),
            # Additive (#26 C3c): what the EOD floor writer saves (see _build_context)
            "held_stops": ctx.get("held_stops"),
            "held_stop_floors_readable": ctx.get("held_stop_floors_readable"),
            # Additive (SlidingStop C3): what the EOD carry writer saves (see _build_context)
            "held_stop_carry": ctx.get("held_stop_carry"),
            "held_stop_carry_readable": ctx.get("held_stop_carry_readable"),
            "held_stop_journal_readable": ctx.get("held_stop_journal_readable"),
            "held_stop_journal_sigs": ctx.get("held_stop_journal_sigs"),
            "held_stop_session_closes": ctx.get("held_stop_session_closes")}

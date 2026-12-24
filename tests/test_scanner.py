"""Tests for stock_analyzer/scanner.py — the sector/momentum scanner
(`_quick_score` composite scoring) and the day-gainer discovery net
(`index_move.ticker_day_move`, which replaced `_day_change_pct`, and `scan_movers`).
Previously zero test coverage despite
`_quick_score` being real, user-facing decision logic (Score/Signal/Trend
feed the 🔍 Scanner page). `_quick_score` and `ticker_day_move` are pure and
directly testable with a synthetic `pd.DataFrame({"Close": [...], "Volume":
[...]})` + `DatetimeIndex` — no mocking needed. `scan_sectors`/`scan_movers`
cross a real I/O boundary (`yf.download`), mocked below by replacing the
module's `yf` reference entirely.

Boundary-value note: RSI is EWM-smoothed over the whole series, so hitting
an exact literal RSI (e.g. bit-precise 40.0) via constructed OHLC data isn't
solvable in closed form. The RSI boundary fixtures below were derived via a
one-time numeric binary search (against the real `stock_analyzer.indicators
.rsi`) to find an alternating gain/loss % that lands within ~0.1 of each
threshold — the resulting close-price recipes are hardcoded as tuned
constants with the search target noted in each test's docstring/comment.
The 1M/3M momentum boundary fixtures use a simpler closed-form: a long flat
baseline with a single-day "blip" at the exact lookback index the formula
reads (`close.iloc[-21]` / `close.iloc[-63]`), which lands on an exact
percentage by construction.
"""
from datetime import datetime

import numpy as np
import pandas as pd
import pytest
import pytz

from stock_analyzer import index_move, scanner

# Fixed clock for scan_movers_checked (MoversTestsRealClock, batch 2 C2a): Fri
# 2026-12-18 16:30 ET. The fixtures' bars are all from 2024, so every name shares
# one last-bar date and none is stale at any clock; the injected clock just keeps
# these tests off the wall clock. (IndexDayChangeSiblings: the fixtures' bars are NYSE-ish
# weekdays ending Fri 2026-12-18, so a movers day move is an adjacent-session pair; a
# calendar-day freq ends on a Sunday and would read as a gap.)
_FIXED_NOW_ET = pytz.timezone("America/New_York").localize(
    datetime(2026, 12, 18, 16, 30))

pytestmark = pytest.mark.fast


# ─── builders ───────────────────────────────────────────────────────────────

def _mkdf(closes, volumes=None):
    idx = pd.bdate_range(end="2026-12-18", periods=len(closes))
    if volumes is None:
        volumes = [1_000_000.0] * len(closes)
    return pd.DataFrame({"Close": closes, "Volume": volumes}, index=idx)


def _flat_with_blip(n, blip_index_from_end, blip_value, base=100.0):
    """A flat `base`-price series of length n with a single day's Close
    overridden at `blip_index_from_end` days before the end. Because
    sma20 only looks at the last 20 rows and mom_1m/mom_3m only look at
    exactly `close.iloc[-21]`/`close.iloc[-63]`, a blip placed exactly at
    -21 or -63 moves ONLY the momentum reading (and, via the wider sma50
    window, sma50 by a small fraction), letting us hit a momentum
    percentage exactly while sma20 (hence "price>sma20") stays untouched."""
    closes = [base] * n
    closes[-blip_index_from_end] = blip_value
    return closes


def _alt_close(g_pct, l_pct=1.0, cycles=60, start=100.0):
    """Alternating +g_pct/-l_pct close series (2*cycles+1 rows). Used to
    reach a specific real (EWM-smoothed) RSI value found via numeric search
    against stock_analyzer.indicators.rsi -- see module docstring."""
    vals = [start]
    for _ in range(cycles):
        vals.append(vals[-1] * (1 + g_pct / 100.0))
        vals.append(vals[-1] * (1 - l_pct / 100.0))
    return vals


# ─── _quick_score — <30 rows guard ───────────────────────────────────────────

def test_quick_score_29_rows_returns_none():
    closes = [100.0 + i * 0.1 for i in range(29)]
    assert scanner._quick_score("TST", _mkdf(closes)) is None


def test_quick_score_30_rows_does_not_guard_out():
    closes = [100.0 + i * 0.1 for i in range(30)]
    assert scanner._quick_score("TST", _mkdf(closes)) is not None


# ─── _quick_score — RSI bucket boundaries (source: 40 / 65 / 75) ────────────
# Point values per source: sweet spot (40<=rsi<=65) +30, rsi<40 +22,
# rsi<75 +12, else +2. Fixtures below hold trend flat at the same baseline
# in each pair (verified via the printed Trend field) so the Score delta
# between paired cases isolates exactly the RSI-bucket point difference.

def test_quick_score_rsi_at_lower_bound_40_is_sweet_spot():
    # g_pct tuned so RSI == 40.0 (searched against the real rsi()).
    df = _mkdf(_alt_close(g_pct=0.7228991312215327))
    result = scanner._quick_score("TST", df)
    assert result["RSI"] == 40.0
    assert result["Score"] == 32  # 30 (sweet spot) + 0 (trend) + 2 (mom1) + 0 (mom3)


def test_quick_score_rsi_just_below_40_is_not_sweet_spot():
    df = _mkdf(_alt_close(g_pct=0.7198700357904708))  # RSI == 39.9
    result = scanner._quick_score("TST", df)
    assert result["RSI"] == 39.9
    assert result["Score"] == 24  # 22 (rsi<40) + 0 + 2 + 0 -- 8 pts below the sweet-spot case


def test_quick_score_rsi_near_upper_bound_65_is_still_sweet_spot():
    df = _mkdf(_alt_close(g_pct=2.031342438094142))  # RSI == 64.9
    result = scanner._quick_score("TST", df)
    assert result["RSI"] == 64.9
    assert result["Score"] == 100  # 30 + 35 (strong uptrend) + 20 (mom1) + 15 (mom3) -- exact max


def test_quick_score_rsi_just_above_65_drops_out_of_sweet_spot():
    df = _mkdf(_alt_close(g_pct=2.0496501223406076))  # RSI == 65.1
    result = scanner._quick_score("TST", df)
    assert result["RSI"] == 65.1
    assert result["Score"] == 82  # 12 (rsi<75) + 35 + 20 + 15 -- 18 pts below the sweet-spot case


def test_quick_score_rsi_just_below_75_is_still_middle_bucket():
    df = _mkdf(_alt_close(g_pct=3.3200149425782426))  # RSI == 74.9
    result = scanner._quick_score("TST", df)
    assert result["RSI"] == 74.9
    assert result["Score"] == 82  # 12 (rsi<75) + 35 + 20 + 15


def test_quick_score_rsi_at_75_is_not_middle_bucket():
    df = _mkdf(_alt_close(g_pct=3.3383400270840307))  # RSI == 75.0
    result = scanner._quick_score("TST", df)
    assert result["RSI"] == 75.0
    assert result["Score"] == 72  # 2 (else) + 35 + 20 + 15 -- 10 pts below the just-below-75 case


# ─── _quick_score — trend buckets ────────────────────────────────────────────
# Point values per source: price>sma20>sma50 +35, price>sma20 (only) +20,
# price>sma50 (only) +10, else +0.

def test_quick_score_trend_strong_uptrend_bucket():
    closes = [100 * (1.01 ** i) for i in range(80)]
    result = scanner._quick_score("TST", _mkdf(closes))
    assert result["Trend"] == "⬆⬆ Strong Uptrend"
    assert result["Score"] == 72  # 2 (RSI==100, else bucket) + 35 + 20 (mom1) + 15 (mom3)


def test_quick_score_trend_downtrend_bucket():
    closes = [150 * (0.99 ** i) for i in range(80)]
    result = scanner._quick_score("TST", _mkdf(closes))
    assert result["Trend"] == "⬇ Downtrend"
    assert result["Score"] == 22  # 22 (RSI==0.0, rsi<40) + 0 (trend) + 0 (mom1) + 0 (mom3)


def test_quick_score_trend_uptrend_only_bucket():
    # A long decline followed by a sharp recent rally: price and sma20 both
    # recover above sma50 (still weighed down by the older decline), but
    # sma20 hasn't yet climbed back above sma50 -- price>sma20 only.
    closes = [150 * (0.99 ** i) for i in range(65)]
    last = closes[-1]
    for i in range(1, 16):
        closes.append(last * (1.02 ** i))
    result = scanner._quick_score("TST", _mkdf(closes))
    assert result["Trend"] == "⬆ Uptrend"
    assert result["Score"] == 42  # 2 (RSI) + 20 (trend) + 20 (mom1) + 0 (mom3)


def test_quick_score_trend_mixed_bucket():
    # A long uptrend followed by a mild recent pullback: price still above
    # sma50 (the long-run average) but has slipped under its own recent
    # sma20 -- price>sma50 only.
    closes = [80 * (1.015 ** i) for i in range(65)]
    last = closes[-1]
    for i in range(1, 16):
        closes.append(last * (0.995 ** i))
    result = scanner._quick_score("TST", _mkdf(closes))
    assert result["Trend"] == "↔ Mixed"
    assert result["Score"] == 57  # 30 (RSI) + 10 (trend) + 2 (mom1) + 15 (mom3)


# ─── _quick_score — 1-month momentum buckets (source: >8 / >3 / >0 / >-5) ──

def test_quick_score_mom1_just_below_8_is_not_top_bucket():
    df = _mkdf(_flat_with_blip(70, 21, 93.0232558139535))  # mom_1m == 7.5
    result = scanner._quick_score("TST", df)
    assert result["1M Momentum"] == 7.5
    assert result["Score"] == 54  # 30 (RSI) + 10 (trend=Mixed) + 14 (mom1) + 0 (mom3)


def test_quick_score_mom1_just_above_8_is_top_bucket():
    df = _mkdf(_flat_with_blip(70, 21, 92.16589861751153))  # mom_1m == 8.5
    result = scanner._quick_score("TST", df)
    assert result["1M Momentum"] == 8.5
    assert result["Score"] == 60  # same RSI/trend as the below-8 case, mom1 jumps 14->20 (+6)


def test_quick_score_mom1_just_below_3_is_not_second_bucket():
    df = _mkdf(_flat_with_blip(70, 21, 97.5609756097561))  # mom_1m == 2.5
    result = scanner._quick_score("TST", df)
    assert result["1M Momentum"] == 2.5
    assert result["Score"] == 47  # 30 + 10 + 7 (mom1) + 0


def test_quick_score_mom1_just_above_3_is_second_bucket():
    df = _mkdf(_flat_with_blip(70, 21, 96.61835748792271))  # mom_1m == 3.5
    result = scanner._quick_score("TST", df)
    assert result["1M Momentum"] == 3.5
    assert result["Score"] == 54  # mom1 jumps 7->14 (+7) vs the below-3 case


def test_quick_score_mom1_just_below_0_is_not_third_bucket():
    df = _mkdf(_flat_with_blip(70, 21, 100.50251256281408))  # mom_1m == -0.5
    result = scanner._quick_score("TST", df)
    assert result["1M Momentum"] == -0.5
    assert result["Score"] == 32  # 30 (RSI still sweet spot) + 0 (trend flips to Downtrend) + 2 + 0


def test_quick_score_mom1_just_above_0_is_third_bucket():
    df = _mkdf(_flat_with_blip(70, 21, 99.50248756218906))  # mom_1m == 0.5
    result = scanner._quick_score("TST", df)
    assert result["1M Momentum"] == 0.5
    assert result["Score"] == 47  # 30 + 10 (trend=Mixed here) + 7 (mom1) + 0


def test_quick_score_mom1_just_below_neg5_is_not_fourth_bucket():
    df = _mkdf(_flat_with_blip(70, 21, 105.82010582010582))  # mom_1m == -5.5
    result = scanner._quick_score("TST", df)
    assert result["1M Momentum"] == -5.5
    assert result["Score"] == 30  # 30 (RSI) + 0 (trend=Downtrend) + 0 (mom1, no bucket applies) + 0


def test_quick_score_mom1_just_above_neg5_is_fourth_bucket():
    df = _mkdf(_flat_with_blip(70, 21, 104.71204188481676))  # mom_1m == -4.5
    result = scanner._quick_score("TST", df)
    assert result["1M Momentum"] == -4.5
    assert result["Score"] == 32  # same RSI/trend as the below-(-5) case, mom1 0->2 (+2)


# ─── _quick_score — 3-month momentum buckets (source: >15 / >5 / >0) ────────

def test_quick_score_mom3_just_below_15_is_not_top_bucket():
    df = _mkdf(_flat_with_blip(70, 63, 87.33624454148472))  # mom_3m == 14.5
    result = scanner._quick_score("TST", df)
    assert result["3M Momentum"] == 14.5
    assert result["Score"] == 42  # 30 (RSI) + 0 (trend) + 2 (mom1) + 10 (mom3)


def test_quick_score_mom3_just_above_15_is_top_bucket():
    df = _mkdf(_flat_with_blip(70, 63, 86.58008658008657))  # mom_3m == 15.5
    result = scanner._quick_score("TST", df)
    assert result["3M Momentum"] == 15.5
    assert result["Score"] == 47  # mom3 jumps 10->15 (+5) vs the below-15 case


def test_quick_score_mom3_just_below_5_is_not_second_bucket():
    df = _mkdf(_flat_with_blip(70, 63, 95.69377990430623))  # mom_3m == 4.5
    result = scanner._quick_score("TST", df)
    assert result["3M Momentum"] == 4.5
    assert result["Score"] == 37  # 30 + 0 + 2 + 5 (mom3)


def test_quick_score_mom3_just_above_5_is_second_bucket():
    df = _mkdf(_flat_with_blip(70, 63, 94.7867298578199))  # mom_3m == 5.5
    result = scanner._quick_score("TST", df)
    assert result["3M Momentum"] == 5.5
    assert result["Score"] == 42  # mom3 jumps 5->10 (+5) vs the below-5 case


def test_quick_score_mom3_just_below_0_is_not_third_bucket():
    df = _mkdf(_flat_with_blip(70, 63, 100.50251256281408))  # mom_3m == -0.5
    result = scanner._quick_score("TST", df)
    assert result["3M Momentum"] == -0.5
    assert result["Score"] == 32  # 30 (RSI, still sweet-spot side) + 0 + 2 + 0


def test_quick_score_mom3_just_above_0_is_third_bucket():
    df = _mkdf(_flat_with_blip(70, 63, 99.50248756218906))  # mom_3m == 0.5
    result = scanner._quick_score("TST", df)
    assert result["3M Momentum"] == 0.5
    assert result["Score"] == 37  # mom3 0->5 (+5) vs the below-0 case


# ─── _quick_score — max score is exactly 100 ─────────────────────────────────

def test_quick_score_buckets_sum_to_exactly_100():
    # RSI sweet spot (30) + strong uptrend (35) + mom1 top bucket (20) +
    # mom3 top bucket (15) = 100 exactly -- the same fixture used for the
    # RSI-65-boundary "near upper bound" case above.
    df = _mkdf(_alt_close(g_pct=2.031342438094142))  # RSI == 64.9
    result = scanner._quick_score("TST", df)
    assert result["Score"] == 100


# ─── _quick_score — SMA-all-NaN fallback ─────────────────────────────────────

def test_quick_score_sma50_all_nan_falls_back_to_price():
    # 35 rows clears the >=30-row guard but is short of the 50-day SMA
    # window, so sma50 is NaN for every row -- the fallback (sma50=price)
    # kicks in naturally, with no mocking needed.
    result = scanner._quick_score("TST", _mkdf([100.0] * 35))
    assert result is not None
    assert result["Trend"] == "⬇ Downtrend"   # price==sma20==sma50(fallback) -> no strict >
    assert result["Score"] == 32              # 30 (RSI, flat price -> 50.0) + 0 + 2 + 0


# Note: the RSI-all-NaN and sma20-all-NaN fallback branches in the source
# (`rsi = 50.0 if rsi_s.dropna().empty`, `sma20 = price if sma20_s.dropna()
# .empty`) appear to be dead code once the >=30-row guard has passed: sma20
# always has >= 11 valid values at 30 rows (rolling(20) on 30 rows), and
# indicators.rsi()'s own `.where(avg_loss > 0, ...)` clause fills every NaN
# it would otherwise produce (confirmed by inspection + experimentation
# during test-writing) -- so `rsi_s.dropna()` is never empty for any real
# Close series of length >= 2. Flagging this rather than forcing an
# artificial (mocked) trigger, per the "no mocking" instruction for this
# function.


# ─── _quick_score — volume ratio ─────────────────────────────────────────────

def test_quick_score_volume_ratio_default_when_fewer_than_20_valid_rows():
    closes = [100.0 + (i % 3) for i in range(30)]
    volumes = [np.nan] * 15 + [2_000_000.0] * 15   # only 15 valid volume rows
    result = scanner._quick_score("TST", _mkdf(closes, volumes))
    assert result["Vol Ratio"] == 1.0


def test_quick_score_volume_ratio_computed_when_20_or_more_valid_rows():
    closes = [100.0] * 30
    volumes = [1_000_000.0] * 25 + [2_000_000.0] * 5   # last 5 days double volume
    result = scanner._quick_score("TST", _mkdf(closes, volumes))
    assert result["Vol Ratio"] != 1.0


# ─── index_move.ticker_day_move (replaced _day_change_pct) ───────────────────

_ADJ = pd.DatetimeIndex(["2026-12-17", "2026-12-18"])        # Thu -> Fri: adjacent sessions


def test_ticker_day_move_zero_rows_is_short_with_no_pct():
    mv = index_move.ticker_day_move("AAA", pd.DatetimeIndex([]), [])
    assert mv["state"] == "short" and mv["pct"] is None


def test_ticker_day_move_one_row_is_short():
    mv = index_move.ticker_day_move("AAA", pd.DatetimeIndex(["2026-12-18"]), [100.0])
    assert mv["state"] == "short" and mv["pct"] is None


def test_ticker_day_move_non_positive_prior_close_is_not_a_bar():
    # a non-positive close is no bar, so one usable close is left: no move is claimed
    for closes in ([-5.0, 10.0], [0.0, 10.0]):
        mv = index_move.ticker_day_move("AAA", _ADJ, closes)
        assert mv["state"] == "short" and mv["pct"] is None


def test_ticker_day_move_normal_calculation():
    mv = index_move.ticker_day_move("AAA", _ADJ, [100.0, 110.0])
    assert mv["state"] == "ok" and mv["pct"] == pytest.approx(10.0)


def test_ticker_day_move_negative_change():
    mv = index_move.ticker_day_move("AAA", _ADJ, [100.0, 90.0])
    assert mv["state"] == "ok" and mv["pct"] == pytest.approx(-10.0)


# ─── scan_sectors — ticker dedup/tagging (mocked yf.download) ──────────────

def _fake_multi_download(tickers, n=35, base=100.0):
    idx = pd.bdate_range(end="2026-12-18", periods=n)
    data = {}
    for t in tickers:
        data[("Close", t)] = [base + i * 0.1 for i in range(n)]
        data[("Volume", t)] = [1_000_000.0] * n
    return pd.DataFrame(data, index=idx)


class _FakeYF:
    def __init__(self, df):
        self._df = df
        self.calls = 0

    def download(self, tickers, **kwargs):
        self.calls += 1
        return self._df


# Minimal fixture universe for the dedup/tagging tests below — App Settings
# (docs/plans/app-settings.md) Commit 3 deleted the module-level
# SECTOR_UNIVERSE dict these tests used to read directly for fixture tickers;
# these tests are about scan_sectors's OWN dedup/tagging logic, not real
# roster content, so a small local fixture is the right (and now required)
# shape rather than a loss of coverage.
_FIXTURE_SECTOR_UNIVERSE = {"Defense & Aerospace": ["LMT", "RTX", "NOC", "GD", "BA"]}


def test_scan_sectors_extra_ticker_not_in_selected_sector_tagged_watchlist(monkeypatch):
    sector_tickers = _FIXTURE_SECTOR_UNIVERSE["Defense & Aerospace"]
    all_tickers = sector_tickers + ["NVDA"]
    fake = _FakeYF(_fake_multi_download(all_tickers))
    monkeypatch.setattr(scanner, "yf", fake)

    result = scanner.scan_sectors(
        ["Defense & Aerospace"], universe=_FIXTURE_SECTOR_UNIVERSE, extra_tickers=["NVDA"],
    )
    assert not result.empty
    by_ticker = dict(zip(result["Ticker"], result["Sector"]))
    assert by_ticker["NVDA"] == "Watchlist"
    assert by_ticker[sector_tickers[0]] == "Defense & Aerospace"


def test_scan_sectors_extra_ticker_already_in_sector_keeps_real_sector(monkeypatch):
    # Dedup is by ticker symbol: an extra_ticker that's already part of a
    # selected sector must NOT be re-tagged "Watchlist".
    sector_tickers = _FIXTURE_SECTOR_UNIVERSE["Defense & Aerospace"]
    fake = _FakeYF(_fake_multi_download(sector_tickers))
    monkeypatch.setattr(scanner, "yf", fake)

    result = scanner.scan_sectors(
        ["Defense & Aerospace"], universe=_FIXTURE_SECTOR_UNIVERSE,
        extra_tickers=[sector_tickers[0]],
    )
    by_ticker = dict(zip(result["Ticker"], result["Sector"]))
    assert by_ticker[sector_tickers[0]] == "Defense & Aerospace"


# ─── scan_sectors — `universe` is REQUIRED, no fallback (App Settings) ─────

def test_scan_sectors_uses_explicit_universe_param(monkeypatch):
    """A fake sector/ticker pair proves scan_sectors reads whatever `universe`
    payload it's handed — this is what every real caller (app.py,
    cron_runner.py) relies on after being rewired onto
    stock_analyzer.reference_data.resolve_universe."""
    # Two fake tickers (not one) so the MultiIndex yf.download shape below
    # matches the multi-ticker code path scan_sectors actually takes for a
    # >1-ticker request (a single ticker hits a different raw-shape branch,
    # unrelated to what this test is proving).
    fake_universe = {"FakeSector": ["ZZZFAKE1", "ZZZFAKE2"]}
    fake = _FakeYF(_fake_multi_download(["ZZZFAKE1", "ZZZFAKE2"]))
    monkeypatch.setattr(scanner, "yf", fake)

    result = scanner.scan_sectors(["FakeSector"], universe=fake_universe)
    assert not result.empty
    assert set(result["Ticker"]) == {"ZZZFAKE1", "ZZZFAKE2"}


def test_scan_sectors_empty_universe_param_scans_nothing_no_fallback(monkeypatch):
    """An explicit {} (the real caller's contract on a resolve_universe
    failure — see reference_data's docstrings) must scan literally nothing.
    There is no module-level dict left to fall back to — the exact
    silent-stale-universe fallback the design doc rejects (the 2026-07-14
    INTC failure mode) is designed out, not merely guarded against."""
    fake = _FakeYF(_fake_multi_download(_FIXTURE_SECTOR_UNIVERSE["Defense & Aerospace"]))
    monkeypatch.setattr(scanner, "yf", fake)

    result = scanner.scan_sectors(["Defense & Aerospace"], universe={})
    assert result.empty
    assert fake.calls == 0, "yf.download must never be called with an empty resolved universe"


# ─── scan_movers — empty ticker list skips the network call ─────────────────

def test_scan_movers_default_threshold_matches_governed_constant():
    # 2026-08-04 audit finding: the default was a bare 4.0, dormant/wrong
    # relative to the governed MOVER_MIN_DAY_GAIN_PCT (5.0) since the one
    # call site always passed the constant explicitly.
    import inspect
    from stock_analyzer.constants import MOVER_MIN_DAY_GAIN_PCT
    default = inspect.signature(scanner.scan_movers).parameters["min_day_gain_pct"].default
    assert default == MOVER_MIN_DAY_GAIN_PCT


def test_scan_movers_empty_ticker_list_skips_network_call(monkeypatch):
    fake = _FakeYF(pd.DataFrame())
    monkeypatch.setattr(scanner, "yf", fake)

    result = scanner.scan_movers([])
    assert result.empty
    assert fake.calls == 0


# ─── scan_movers_checked — a failed read raises, a quiet day does not ──────
# ScanMoversEmptyCached (2026-11-22): scan_movers returned an empty frame for a
# failed download AND for a quiet day, and the app cached either for 30 min.

class _RaisingYF:
    def __init__(self):
        self.calls = 0

    def download(self, tickers, **kwargs):
        self.calls += 1
        raise ConnectionError("yahoo down")


def test_scan_movers_checked_download_raises_runtime_error(monkeypatch):
    fake = _RaisingYF()
    monkeypatch.setattr(scanner, "yf", fake)
    with pytest.raises(RuntimeError, match="download failed"):
        scanner.scan_movers_checked(["AAA", "BBB"], now_et=_FIXED_NOW_ET)
    assert fake.calls == 1


def test_scan_movers_checked_empty_download_raises(monkeypatch):
    monkeypatch.setattr(scanner, "yf", _FakeYF(pd.DataFrame()))
    with pytest.raises(RuntimeError, match="no data"):
        scanner.scan_movers_checked(["AAA", "BBB"], now_et=_FIXED_NOW_ET)


def test_scan_movers_checked_none_download_raises(monkeypatch):
    monkeypatch.setattr(scanner, "yf", _FakeYF(None))
    with pytest.raises(RuntimeError):
        scanner.scan_movers_checked(["AAA", "BBB"], now_et=_FIXED_NOW_ET)


def test_scan_movers_checked_every_requested_ticker_missing_raises(monkeypatch):
    # Data came back, but for other tickers only: nothing requested was read.
    monkeypatch.setattr(scanner, "yf", _FakeYF(_fake_multi_download(["ZZZ1", "ZZZ2"])))
    with pytest.raises(RuntimeError, match="no price frame"):
        scanner.scan_movers_checked(["AAA", "BBB"], now_et=_FIXED_NOW_ET)


def test_scan_movers_checked_every_ticker_frame_empty_raises(monkeypatch):
    # Every requested column present but all-NaN: dropna leaves empty frames.
    df = _fake_multi_download(["AAA", "BBB"])
    df[:] = float("nan")
    monkeypatch.setattr(scanner, "yf", _FakeYF(df))
    with pytest.raises(RuntimeError, match="no price frame"):
        scanner.scan_movers_checked(["AAA", "BBB"], now_et=_FIXED_NOW_ET)


def test_scan_movers_checked_quiet_day_returns_empty_without_raising(monkeypatch):
    # Prices read, no ticker clears the gain bar: checked, none found.
    monkeypatch.setattr(scanner, "yf", _FakeYF(_fake_multi_download(["AAA", "BBB"])))
    result = scanner.scan_movers_checked(["AAA", "BBB"], now_et=_FIXED_NOW_ET)
    assert isinstance(result, pd.DataFrame)
    assert result.empty
    assert result.attrs["gapped"] == [] and result.attrs["read"] == 2   # read, not gapped


def test_scan_movers_checked_returns_the_gainer(monkeypatch):
    df = _fake_multi_download(["AAA", "BBB"], n=70)
    df.loc[df.index[-1], ("Close", "AAA")] = df[("Close", "AAA")].iloc[-2] * 1.10
    monkeypatch.setattr(scanner, "yf", _FakeYF(df))
    result = scanner.scan_movers_checked(["AAA", "BBB"], now_et=_FIXED_NOW_ET)
    assert list(result["Ticker"]) == ["AAA"]
    assert result.loc[0, "Day Change %"] == pytest.approx(10.0)
    assert result.attrs["gapped"] == []                                 # hollow-pass guard


def test_scan_movers_checked_empty_ticker_list_is_empty_no_network_call(monkeypatch):
    fake = _FakeYF(pd.DataFrame())
    monkeypatch.setattr(scanner, "yf", fake)
    result = scanner.scan_movers_checked([], now_et=_FIXED_NOW_ET)
    assert result.empty
    assert fake.calls == 0


def test_scan_movers_wrapper_swallows_a_failed_download(monkeypatch):
    monkeypatch.setattr(scanner, "yf", _RaisingYF())
    result = scanner.scan_movers(["AAA", "BBB"])
    assert isinstance(result, pd.DataFrame)
    assert result.empty


# ─── Macro-gate coverage invariant ──────────────────────────────────────────
# The bug this guards (found 2026-08-16): daily_briefing's macro gate resolves a
# candidate's sector via portfolio.resolve_sector(ticker, <sector-universe bucket
# label>) and then tests `sector in _macro_blocked_sectors`. A resolved sector
# absent from macro_calendar._SECTOR_IMPACT can NEVER be suppressed — it fails
# OPEN, silently, with no banner. 13 of 73 scan-universe names were in that hole
# (all of Enterprise Tech and Consumer Staples & Retail, plus BA, RIVN, PYPL),
# and the held name SPCX besides. This is the test that would have caught it.

def _macro_known_sectors() -> set:
    from stock_analyzer.macro_calendar import _SECTOR_IMPACT
    known = set()
    for _cat, mapping in _SECTOR_IMPACT.items():
        known |= {k for k in mapping if k != "__ALL__"}
    return known


# App Settings (docs/plans/app-settings.md) Commit 3 deleted the module-level
# SECTOR_UNIVERSE dict this test walks ticker-by-ticker. Frozen VERBATIM
# snapshot of its last real content (as of the Commit-3 deletion) — NOT just
# the bucket label set: a per-ticker walk is load-bearing here, because most
# tickers resolve through a curated `TICKER_SECTORS` override rather than
# their raw bucket label (`resolve_sector` is `TICKER_SECTORS.get(ticker) or
# bucket`), so checking labels alone is a STRICTER, DIFFERENT invariant that
# fails on labels no live ticker ever actually resolves through (proven when
# first tried here). Ticker MEMBERSHIP is UI-editable via ⚙️ App Settings
# going forward, so this snapshot no longer tracks live roster edits — it
# preserves the regression-guard value of the 2026-08-16 fix for the roster
# as it stood at cutover, which is what this test has always been able to
# prove from inside a unit test.
_SECTOR_UNIVERSE_SNAPSHOT = {
    "AI & Cloud": ["MSFT", "GOOGL", "META", "AMZN", "CRM", "NOW", "DDOG", "WDAY"],
    "Cybersecurity": ["PANW", "CRWD", "ZS", "NET", "FTNT", "OKTA", "S"],
    "Semiconductors": ["NVDA", "AMD", "AVGO", "MU", "QCOM", "AMAT", "ASML", "INTC"],
    "Consumer Tech": ["AAPL", "NFLX", "SHOP", "UBER", "ABNB"],
    "AI & Data Platforms": ["PLTR", "AI", "MDB", "SNOW", "PATH", "IONQ"],
    "EV & Clean Energy": ["TSLA", "ENPH", "FSLR", "NEE", "RIVN"],
    "Healthcare & Biotech": ["LLY", "NVO", "ABBV", "ISRG", "MRNA", "REGN", "AMGN",
                             "JNJ", "UNH", "MRK", "TMO"],
    "Financials & Fintech": ["JPM", "V", "MA", "GS", "XYZ", "COIN", "PYPL",
                             "BAC", "WFC", "MS", "SCHW"],
    "Enterprise Tech": ["DELL", "ORCL", "IBM", "HPE", "SAP"],
    "Defense & Aerospace": ["LMT", "RTX", "NOC", "GD", "BA"],
    "Industrials": ["CAT", "GE", "GEV"],
    "Communications": ["T", "VZ", "TMUS"],
    "Energy": ["XOM", "CVX", "OXY", "COP", "SLB"],
    "Consumer Staples & Retail": ["COST", "NKE", "TJX", "WMT", "TGT", "HD"],
}


def test_every_scan_universe_ticker_resolves_to_a_macro_known_sector():
    # Allowlist is deliberately EMPTY: the hole was fully closed, and an empty
    # allowlist is what makes this fail the moment a new one is opened. If a
    # future change must add an entry here, that entry is a documented gate hole
    # — not a formality.
    from stock_analyzer.portfolio import resolve_sector
    known = _macro_known_sectors()
    allowed_holes: set = set()

    unblockable = {
        t: resolve_sector(t, bucket)
        for bucket, tickers in _SECTOR_UNIVERSE_SNAPSHOT.items()
        for t in tickers
        if resolve_sector(t, bucket) not in known and t not in allowed_holes
    }
    assert not unblockable, (
        "these tickers can never be macro-suppressed (sector unknown to "
        f"_SECTOR_IMPACT): {unblockable}"
    )


def test_every_curated_ticker_sector_value_is_macro_known():
    # The held path resolves sector from TICKER_SECTORS, so its VALUES must be
    # covered too — SPCX ("Communications") was unblockable this way.
    from stock_analyzer.portfolio import TICKER_SECTORS
    known = _macro_known_sectors()
    unknown = {t: s for t, s in TICKER_SECTORS.items() if s not in known}
    assert not unknown, f"TICKER_SECTORS values unknown to _SECTOR_IMPACT: {unknown}"


def test_new_bucket_tickers_agree_between_pick_path_and_held_path():
    # VZ is the trap: the provider's GICS string is "Communication Services",
    # the bucket label is "Communications". Only the explicit TICKER_SECTORS
    # entry makes the two paths agree — without it a held VZ and a candidate VZ
    # would be gated differently.
    from stock_analyzer.portfolio import resolve_sector
    for ticker, bucket, gics in [
        ("VZ",  "Communications", "Communication Services"),
        ("T",   "Communications", "Communication Services"),
        ("CAT", "Industrials",    "Industrials"),
        ("GE",  "Industrials",    "Industrials"),
        ("WMT", "Consumer Staples & Retail", "Consumer Defensive"),
        ("HD",  "Consumer Staples & Retail", "Consumer Cyclical"),
    ]:
        assert resolve_sector(ticker, bucket) == resolve_sector(ticker, gics), ticker


def test_every_keyed_macro_category_covers_the_same_sector_set():
    # _macro_known_sectors() unions ACROSS categories, so a label present in
    # only one category still passes the two tests above. That hides a ragged
    # map: before 2026-08-16, "Consumer" was missing Cybersecurity/AI & Cloud
    # and "Activity" was missing those plus Consumer Tech/Healthcare.
    #
    # Was inert while the gap existed — both categories were MEDIUM-only in
    # _STATIC / had no _STATIC rows at all, and both gate sites filter to
    # HIGH — but promoting one Retail Sales or ISM row to HIGH would have
    # silently reopened exactly the fail-open already found once elsewhere in
    # this table (Employment/Cybersecurity, fixed 2026-08-16, see below).
    # Per-category coverage is the invariant that actually holds the gate
    # closed, so this test pins it directly rather than trusting each
    # category to stay inert forever.
    #
    #   Inflation   CPI HIGH ×24   → gates. Complete, no gaps.
    #   Employment  NFP HIGH ×24   → gates. Was missing Cybersecurity, which
    #                                left all 7 cyber names unsuppressible ahead
    #                                of every payrolls print. FIXED 2026-08-16,
    #                                NOT allowlisted.
    #   Consumer    Retail MEDIUM  → gate sites still filter to HIGH, so still
    #                                inert today — but the AI & Cloud (2) /
    #                                Cybersecurity (1) severities were set
    #                                with the user 2026-09-09 ahead of the
    #                                trigger, not after it fires.
    #   Activity    no _STATIC rows at all → still inert today — AI & Cloud
    #                                (2) / Consumer Tech (1) / Cybersecurity
    #                                (2) / Healthcare (1) set with the user
    #                                2026-09-09, same reasoning.
    #
    # No allowlist needed anymore — both categories now cover every known
    # sector, same as Inflation/Employment. If a NEW sector is ever added to
    # the map, it must land in every category (this test enforces that), and
    # any future gap should get its severities set with the user rather than
    # allowlisted, per the Employment/Cybersecurity lesson above.
    known_gaps: dict[str, set[str]] = {}
    from stock_analyzer.macro_calendar import _SECTOR_IMPACT
    keyed = {cat: set(m) for cat, m in _SECTOR_IMPACT.items()
             if "__ALL__" not in m}
    universe = set().union(*keyed.values())
    missing = {
        cat: sorted((universe - keys) - known_gaps.get(cat, set()))
        for cat, keys in keyed.items()
        if (universe - keys) - known_gaps.get(cat, set())
    }
    assert not missing, (
        "these macro categories don't score every known sector, so those "
        f"sectors fail open if the category ever carries a HIGH event: {missing}"
    )
    # And the debt must not silently GROW under cover of the allowlist.
    stale = {cat: sorted(gaps - (universe - keyed.get(cat, universe)))
             for cat, gaps in known_gaps.items()
             if gaps - (universe - keyed.get(cat, universe))}
    assert not stale, (
        f"allowlist lists gaps that no longer exist — tighten it: {stale}")


def test_scan_sectors_dedups_by_symbol_not_issuer(monkeypatch):
    # Regression guard: scan_sectors dedups by SYMBOL, not issuer. A roster
    # carrying both Alphabet share classes (GOOG/GOOGL) would spend two
    # finalist slots on one company and double-count it in any future
    # sector-weight math — this exercises the actual scan_sectors code path
    # with a fixture universe rather than checking real roster curation
    # discipline (which used to live in scanner.SECTOR_UNIVERSE, deleted by
    # App Settings Commit 3; that curation call now belongs to whoever edits
    # the ⚙️ App Settings roster, not to a unit test).
    fake_universe = {"FakeSector": ["GOOG", "GOOGL"]}
    fake = _FakeYF(_fake_multi_download(["GOOG", "GOOGL"]))
    monkeypatch.setattr(scanner, "yf", fake)

    result = scanner.scan_sectors(["FakeSector"], universe=fake_universe)
    assert set(result["Ticker"]) == {"GOOG", "GOOGL"}, (
        "scan_sectors must treat GOOG and GOOGL as two distinct symbols, "
        "neither silently dropped nor merged"
    )


def test_scan_movers_checked_single_ticker_multiindex_is_parsed(monkeypatch):
    # yfinance 1.x returns (Price, Ticker) MultiIndex columns for a one-element
    # list too; the ticker's slice must be read, not the whole frame (review
    # of ScanMoversEmptyCached, 2026-11-22).
    df = _fake_multi_download(["AAA"], n=70)
    df.loc[df.index[-1], ("Close", "AAA")] = df[("Close", "AAA")].iloc[-2] * 1.10
    monkeypatch.setattr(scanner, "yf", _FakeYF(df))
    result = scanner.scan_movers_checked(["AAA"], now_et=_FIXED_NOW_ET)
    assert list(result["Ticker"]) == ["AAA"]
    assert result.loc[0, "Day Change %"] == pytest.approx(10.0)
    assert result.attrs["gapped"] == []                                 # hollow-pass guard


def test_scan_movers_checked_single_ticker_flat_columns_still_parsed(monkeypatch):
    df = _fake_multi_download(["AAA"], n=70)
    df.loc[df.index[-1], ("Close", "AAA")] = df[("Close", "AAA")].iloc[-2] * 1.10
    flat = df.xs("AAA", axis=1, level=1)
    monkeypatch.setattr(scanner, "yf", _FakeYF(flat))
    result = scanner.scan_movers_checked(["AAA"], now_et=_FIXED_NOW_ET)
    assert list(result["Ticker"]) == ["AAA"]
    assert result.attrs["gapped"] == []                                 # hollow-pass guard


# ─── IndexDayChangeSiblings: the movers scan holds a day move to ONE session ───
# Yahoo dropped Tue 2026-12-22 market-wide; on Wed 12-23 every daily frame read
# ... 12-18, 12-21, 12-23. Time-context matrix: the hole day, the day before it, the two
# mornings after it (before and after the open), a flap, a weekend and a holiday visit,
# ET-midnight bars across a DST change, and UTC-midnight labels.

from zoneinfo import ZoneInfo as _ZI  # noqa: E402

_ET = _ZI("America/New_York")
_HOLE = pd.Timestamp("2026-12-22")


def _at(y, m, d, hh=11, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=_ET)


def _bd(end, n=70, drop=(), tz=None):
    idx = pd.bdate_range(end=end, periods=n)
    idx = idx[~idx.isin([pd.Timestamp(x) for x in drop])]
    return idx.tz_localize(tz) if tz else idx


def _multi(tickers, idx, gain=None, nan_on=None):
    """A (Price, Ticker) download on `idx`; `gain` {t: pct} sets the last close vs the previous
    VALID close; `nan_on` {t: [labels]} blanks those rows for that name (a per-name hole)."""
    data = {}
    for t in tickers:
        data[("Close", t)] = [100.0 + i * 0.05 for i in range(len(idx))]
        data[("Volume", t)] = [1_000_000.0] * len(idx)
    df = pd.DataFrame(data, index=idx)
    for t, rows in (nan_on or {}).items():
        for r in rows:
            df.loc[r, ("Close", t)] = float("nan")
    for t, pct in (gain or {}).items():
        col = df[("Close", t)].dropna()
        df.loc[col.index[-1], ("Close", t)] = col.iloc[-2] * (1 + pct / 100)
    return df


def _scan(monkeypatch, tickers, df, now):
    monkeypatch.setattr(scanner, "yf", _FakeYF(df))
    return scanner.scan_movers_checked(tickers, now_et=now)


def _identity(a):
    return a["requested"] == a["read"] + len(a["unread"]) + len(a["stale"]) + len(a["gapped"])


def test_movers_the_day_of_the_hole_reads_normally(monkeypatch):
    # H: Tue 12-22 11:00, the 12-22 bar is present -> adjacent pairs, nothing gapped
    names = ["AAA", "BBB"]
    out = _scan(monkeypatch, names, _multi(names, _bd("2026-12-22"), gain={"AAA": 7.0}),
                _at(2026, 12, 22))
    assert list(out["Ticker"]) == ["AAA"] and out.attrs["gapped"] == []
    assert _identity(out.attrs)


def test_movers_the_morning_after_before_the_open_is_still_not_checked(monkeypatch):
    # H+2 Thu 12-24 08:00: no 12-24 bar yet, the last pair is 12-21 -> 12-23 (hole 12-22)
    names = ["AAA", "BBB", "CCC"]
    monkeypatch.setattr(scanner, "yf", _FakeYF(_multi(names, _bd("2026-12-23", drop=[_HOLE]))))
    with pytest.raises(scanner.MoversSessionGap) as ei:
        scanner.scan_movers_checked(names, now_et=_at(2026, 12, 24, 8, 0))
    assert "Tue Dec 22" in str(ei.value) and "3 of 3" in str(ei.value)


def test_movers_after_the_open_a_new_bar_makes_the_pair_adjacent_again(monkeypatch):
    # H+2 10:00: the 12-24 bar exists; the pair is 12-23 -> 12-24 (adjacent)
    names = ["AAA", "BBB"]
    out = _scan(monkeypatch, names,
                _multi(names, _bd("2026-12-24", drop=[_HOLE]), gain={"AAA": 6.0}),
                _at(2026, 12, 24, 10, 0))
    assert list(out["Ticker"]) == ["AAA"] and out.attrs["gapped"] == []


def test_movers_a_flap_reads_then_gaps_then_reads_again(monkeypatch):
    names = ["AAA", "BBB"]
    clean = _multi(names, _bd("2026-12-23"), gain={"AAA": 7.0})
    holed = _multi(names, _bd("2026-12-23", drop=[_HOLE]), gain={"AAA": 7.0})
    now = _at(2026, 12, 23)
    assert list(_scan(monkeypatch, names, clean, now)["Ticker"]) == ["AAA"]
    monkeypatch.setattr(scanner, "yf", _FakeYF(holed))
    with pytest.raises(scanner.MoversSessionGap):
        scanner.scan_movers_checked(names, now_et=now)
    assert list(_scan(monkeypatch, names, clean, now)["Ticker"]) == ["AAA"]


def test_movers_partial_gap_a_two_session_jump_is_no_mover_but_an_adjacent_one_is(monkeypatch):
    names = ["AAA", "BBB", "CCC", "DDD", "EEE"]
    idx = _bd("2026-12-23")
    df = _multi(names, idx, gain={"AAA": 8.0, "BBB": 6.0, "CCC": 5.0}, nan_on={"AAA": [_HOLE]})
    out = _scan(monkeypatch, names, df, _at(2026, 12, 23))
    assert sorted(out["Ticker"]) == ["BBB", "CCC"]             # exactly +5.0% qualifies
    assert out.attrs["gapped"] == ["AAA"] and out.attrs["gap_missing"] == ["2026-12-22"]
    assert out.attrs["read"] == 4 and _identity(out.attrs)


def test_movers_stale_beats_gapped(monkeypatch):
    names = ["AAA", "BBB", "CCC", "DDD"]
    idx = _bd("2026-12-23")
    df = _multi(names, idx)
    for r in idx[-3:]:
        df.loc[r, ("Close", "AAA")] = float("nan")             # AAA stopped trading: stale
    df.loc[_HOLE, ("Close", "BBB")] = float("nan")             # BBB lost 12-22: gapped
    out = _scan(monkeypatch, names, df, _at(2026, 12, 23))
    assert out.attrs["stale"] == ["AAA"] and out.attrs["gapped"] == ["BBB"]
    assert _identity(out.attrs)


def test_movers_a_weekend_and_a_holiday_visit_read_the_last_session_pair(monkeypatch):
    names = ["AAA", "BBB"]
    # Sun 12-20: bars end Fri 12-18 (Thu -> Fri adjacent)
    out = _scan(monkeypatch, names, _multi(names, _bd("2026-12-18"), gain={"AAA": 7.0}),
                _at(2026, 12, 20, 10, 0))
    assert list(out["Ticker"]) == ["AAA"] and out.attrs["gapped"] == []
    # Fri 12-25 (holiday): bars end Thu 12-24 (a half day; Wed -> Thu adjacent)
    out = _scan(monkeypatch, names, _multi(names, _bd("2026-12-24"), gain={"AAA": 7.0}),
                _at(2026, 12, 25, 10, 0))
    assert list(out["Ticker"]) == ["AAA"] and out.attrs["gapped"] == []


def test_movers_a_pair_across_a_real_holiday_is_adjacent(monkeypatch):
    # Fri 2027-01-15 -> Tue 2027-01-19 (Mon 01-18 is MLK day, no bar): one session apart
    names = ["AAA", "BBB"]
    idx = _bd("2027-01-19", drop=["2027-01-18"])
    out = _scan(monkeypatch, names, _multi(names, idx, gain={"AAA": 7.0}), _at(2027, 1, 19))
    assert list(out["Ticker"]) == ["AAA"] and out.attrs["gapped"] == []


@pytest.mark.parametrize("end", ["2027-03-15", "2027-11-08"])     # Fri -> Mon across a DST change
def test_movers_et_midnight_bars_across_a_dst_change_are_adjacent(monkeypatch, end):
    names = ["AAA", "BBB"]
    idx = _bd(end, tz="America/New_York")
    for label_idx in (idx, idx.tz_convert("UTC")):              # ET midnight, and 04:00Z / 05:00Z
        out = _scan(monkeypatch, names, _multi(names, label_idx, gain={"AAA": 7.0}),
                    datetime.fromisoformat(end).replace(hour=11, tzinfo=_ET))
        assert list(out["Ticker"]) == ["AAA"] and out.attrs["gapped"] == []


def test_movers_utc_midnight_labels_fail_closed(monkeypatch):
    # a Monday labelled 00:00Z is Sunday in ET: no pair reads as one session
    names = ["AAA", "BBB"]
    idx = _bd("2026-12-21", tz="UTC")
    monkeypatch.setattr(scanner, "yf", _FakeYF(_multi(names, idx, gain={"AAA": 9.0})))
    with pytest.raises(scanner.MoversSessionGap):
        scanner.scan_movers_checked(names, now_et=_at(2026, 12, 21))


def test_movers_an_error_in_the_day_move_counts_unread_never_read(monkeypatch):
    names = ["AAA", "BBB", "CCC"]
    real = index_move.ticker_day_move

    def _boom(ticker, *a, **k):
        if ticker == "BBB":
            raise ValueError("boom")
        return real(ticker, *a, **k)

    monkeypatch.setattr(index_move, "ticker_day_move", _boom)
    out = _scan(monkeypatch, names, _multi(names, _bd("2026-12-18"), gain={"AAA": 7.0}),
                _at(2026, 12, 18, 16, 30))
    assert list(out["Ticker"]) == ["AAA"] and out.attrs["unread"] == ["BBB"]
    assert out.attrs["read"] == 2 and out.attrs["gapped"] == [] and _identity(out.attrs)

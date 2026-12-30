"""XcheckBuyHold C0: remove the two false-dispute sources from the price cross-check.

R1 (ex-dividend basis): `YFinanceProvider.live_prices` downloads with auto_adjust=False so
`prev_close` / `change_pct` sit on the raw (dividend-unadjusted, split-adjusted) basis like
Finnhub's `pc` / `dp`, instead of a dividend-adjusted close that differs by the dividend on
an ex-date session.

R2 (open lag): each Yahoo record carries `bar_date` and `bar_stale`; `orchestrator._compare`
skips the live leg when the validator's bar is stale and stamps `validator_bar_stale`, so a
name that gapped >3% right after 09:30 is unchecked, not disputed.
"""
from datetime import datetime

import pandas as pd
import pytest
import pytz

from stock_analyzer import api_health as ah
from stock_analyzer import constants as C
from stock_analyzer.providers import orchestrator as orch
from stock_analyzer.providers import yfinance_provider as yfp
from stock_analyzer.providers.base import CAP_LIVE_PRICE, DataProvider

pytestmark = pytest.mark.fast

_ET = pytz.timezone("America/New_York")


@pytest.fixture(autouse=True)
def _fresh_health():
    ah.reset()
    yield
    ah.reset()


def _freeze_now(monkeypatch, fixed: datetime):
    """Freeze yfinance_provider's clock at `fixed`, an ET wall-clock time (a true ET-aware now)."""
    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return _ET.localize(fixed)
    monkeypatch.setattr(yfp, "datetime", _FixedDatetime)


def _frame(dates, closes, adj=None):
    """yf.download-shaped frame (auto_adjust=False): MultiIndex (Price, Ticker) columns.
    `closes` / `adj` are {ticker: [values]}; `adj` adds the extra Adj Close column."""
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in dates])
    cols = {("Close", t): v for t, v in closes.items()}
    for t, v in (adj or {}).items():
        cols[("Adj Close", t)] = v
    df = pd.DataFrame(cols, index=idx)
    df.columns = pd.MultiIndex.from_tuples(list(cols.keys()))
    # Real yfinance returns the columns sorted by the Price level, so `Adj Close` comes BEFORE
    # `Close` (the first-column trap the ticker-membership guard exists for).
    return df.sort_index(level=0, axis=1)


def _adjusting_download(dates, closes, adj):
    """A yf.download fake that models yfinance 1.3.0's real `auto_adjust` behaviour.
    auto_adjust=True: `Close` IS the dividend-adjusted close and there is no `Adj Close` column.
    auto_adjust=False: `Close` is the raw close and a separate `Adj Close` is added.
    `closes` / `adj` are {ticker: [values]} (raw and adjusted)."""
    def _dl(*a, **k):
        if k.get("auto_adjust") is False:
            return _frame(dates, closes, adj=adj)
        return _frame(dates, adj)               # auto_adjust=True (or unset): adjusted Close only
    return _dl


def _yahoo(monkeypatch, df, seen=None):
    def _dl(*a, **k):
        if seen is not None:
            seen.update(k)
            seen["args"] = a
        return df
    monkeypatch.setattr(yfp.yf, "download", _dl)


class _Fake(DataProvider):
    capabilities = frozenset({CAP_LIVE_PRICE})

    def __init__(self, name, records, realtime=False):
        self.name = name
        self.realtime = realtime
        self._records = records

    def live_prices(self, tickers):
        return {t: dict(self._records[t]) for t in tickers if t in self._records}


class _RealYahoo(DataProvider):
    """The real yfinance_provider record path behind the provider interface."""
    name = "yahoo_finance"
    capabilities = frozenset({CAP_LIVE_PRICE})
    realtime = False

    def live_prices(self, tickers):
        return yfp.YFinanceProvider().live_prices(tickers)


def _chain(monkeypatch, *provs):
    monkeypatch.setattr(orch, "_live_price_providers", lambda: list(provs))


def _fh(price, prev):
    return _Fake("finnhub", {"T": {"price": price, "prev_close": prev, "change_pct": None,
                                   "fetched_at": "x", "source": "finnhub"}}, realtime=True)


# ── 1. auto_adjust=False ──────────────────────────────────────────────────────
def test_live_prices_downloads_with_auto_adjust_false(monkeypatch):
    _freeze_now(monkeypatch, datetime(2026, 12, 24, 11, 0))
    seen = {}
    _yahoo(monkeypatch, _frame(["2026-12-23", "2026-12-24"], {"T": [100.0, 98.5]}), seen)
    yfp.YFinanceProvider().live_prices(["T"])
    assert seen["auto_adjust"] is False
    assert seen["period"] == "2d"


# ── 2. ex-dividend row: raw Close is selected, Adj Close is ignored ───────────
_EX_DATES = ["2026-12-23", "2026-12-24"]


def test_ex_dividend_row_uses_raw_close_and_agrees_with_finnhub(monkeypatch):
    _freeze_now(monkeypatch, datetime(2026, 12, 24, 11, 0))
    monkeypatch.setattr(yfp.yf, "download", _adjusting_download(
        _EX_DATES, {"T": [100.00, 98.50]}, {"T": [99.00, 98.50]}))
    rec = yfp.YFinanceProvider().live_prices(["T"])["T"]
    assert rec["price"] == 98.5
    assert rec["prev_close"] == 100.0                 # raw, not the adjusted 99.0
    assert rec["change_pct"] == -1.5
    # Through the real cross-check path against Finnhub's raw pc 100.0: no prev-close dispute.
    _chain(monkeypatch, _fh(98.5, 100.0), _RealYahoo())
    row = orch.crosscheck_batch(["T"])["T"]
    assert row["prev_ok"] is True and row["ok"] is True
    assert orch._compare(98.5, 100.0, rec["price"], rec["prev_close"])["prev_ok"] is True
    # Documents the bug class: the dividend-adjusted 99.0 against Finnhub's 100.0 breaks the
    # strict prev-close tolerance.
    assert orch._compare(98.5, 100.0, 98.5, 99.0)["prev_ok"] is False


def test_multi_ticker_ex_dividend_frame_selects_raw_close(monkeypatch):
    _freeze_now(monkeypatch, datetime(2026, 12, 24, 11, 0))
    monkeypatch.setattr(yfp.yf, "download", _adjusting_download(
        _EX_DATES,
        {"AAA": [100.0, 98.5], "BBB": [50.0, 51.0]},
        {"AAA": [99.0, 98.5], "BBB": [49.5, 51.0]}))
    out = yfp.YFinanceProvider().live_prices(["AAA", "BBB"])
    assert out["AAA"]["prev_close"] == 100.0
    assert out["BBB"]["prev_close"] == 50.0
    assert out["BBB"]["price"] == 51.0
    # Each name agrees with a Finnhub raw pc on the prev leg.
    assert orch._compare(98.5, 100.0, out["AAA"]["price"], out["AAA"]["prev_close"])["prev_ok"] is True
    assert orch._compare(51.0, 50.0, out["BBB"]["price"], out["BBB"]["prev_close"])["prev_ok"] is True


def test_adjusting_fake_models_both_auto_adjust_shapes():
    dl = _adjusting_download(_EX_DATES, {"T": [100.0, 98.5]}, {"T": [99.0, 98.5]})
    on, off = dl(["T"], auto_adjust=True), dl(["T"], auto_adjust=False)
    assert list(on["Close"]["T"]) == [99.0, 98.5] and "Adj Close" not in on.columns.get_level_values(0)
    assert list(off["Close"]["T"]) == [100.0, 98.5] and list(off["Adj Close"]["T"]) == [99.0, 98.5]


# ── 3. yesterday-dated bar in session is not a dispute ────────────────────────
def test_yesterday_bar_in_session_is_stale_and_not_disputed(monkeypatch):
    # Mon 2026-12-28 09:35 ET; 12-25 is a holiday so the last Yahoo bar is 12-24.
    _freeze_now(monkeypatch, datetime(2026, 12, 28, 9, 35))
    _yahoo(monkeypatch, _frame(["2026-12-23", "2026-12-24"], {"T": [101.0, 100.0]}))
    rec = yfp.YFinanceProvider().live_prices(["T"])["T"]
    assert rec["bar_stale"] is True
    assert rec["bar_date"] == "2026-12-24"
    assert rec["prev_close"] is None
    # Finnhub has already moved to 104 (a >3% gap-up) against yesterday's 100 close.
    _chain(monkeypatch, _fh(104.0, 100.0), _RealYahoo())
    assert "T" not in orch.crosscheck_batch(["T"])


# ── 4. time-context matrix for bar_stale ──────────────────────────────────────
@pytest.mark.parametrize("now, prior_bar, last_bar, expected", [
    (datetime(2026, 12, 26, 11, 0), "2026-12-23", "2026-12-24", False),    # Saturday
    (datetime(2026, 12, 25, 11, 0), "2026-12-23", "2026-12-24", False),    # Fri, NYSE holiday
    (datetime(2026, 12, 28, 8, 30), "2026-12-23", "2026-12-24", True),     # Mon pre-open
    (datetime(2026, 12, 28, 16, 30), "2026-12-24", "2026-12-28", False),   # Mon after the close, today's bar
    (datetime(2026, 12, 24, 13, 30), "2026-12-23", "2026-12-24", False),   # early close day, today's bar
    (datetime(2026, 11, 2, 9, 31), "2026-10-29", "2026-10-30", True),      # first Monday after the DST fall-back
    (datetime(2026, 11, 2, 9, 31), "2026-10-30", "2026-11-02", False),
    (datetime(2027, 3, 15, 9, 31), "2027-03-11", "2027-03-12", True),      # Monday after the DST spring-forward
])
def test_bar_stale_time_context_matrix(monkeypatch, now, prior_bar, last_bar, expected):
    _freeze_now(monkeypatch, now)
    # prior_bar is the real previous session, so the prev blank below is driven by staleness alone.
    _yahoo(monkeypatch, _frame([prior_bar, last_bar], {"T": [100.0, 101.0]}))
    rec = yfp.YFinanceProvider().live_prices(["T"])["T"]
    assert rec["bar_stale"] is expected
    assert rec["bar_date"] == last_bar
    # The one condition drives both: prev is blanked exactly when the bar is stale.
    assert (rec["prev_close"] is None) is expected


# ── 5. _compare <= pins (flags on unrounded gaps) ─────────────────────────────
def test_compare_prev_gap_pins_at_tolerance():
    tol = C.DATA_XCHECK_PREVCLOSE_TOL_PCT
    assert orch._compare(100.0, 100.0, 100.0, 100.0 - tol)["prev_ok"] is True        # exactly tol
    assert orch._compare(100.0, 100.0, 100.0, 100.0 - (tol + 1e-9))["prev_ok"] is False


def test_compare_live_gap_pins_at_tolerance():
    tol = C.DATA_XCHECK_LIVE_TOL_PCT
    assert orch._compare(100.0, None, 100.0 + tol, None)["live_ok"] is True           # exactly tol
    assert orch._compare(100.0, None, 100.0 + tol + 1e-9, None)["live_ok"] is False


def test_compare_flags_use_unrounded_gap_not_the_stored_rounded_one():
    # A prev gap just past tol that rounds (3 dp) back to tol is stored as tol, yet the flag is
    # False: flags, not rounded gaps.
    tol = C.DATA_XCHECK_PREVCLOSE_TOL_PCT
    over = tol + 4e-4                                  # 0.5004 at tol 0.5: rounds to tol
    res = orch._compare(100.0, 100.0, 100.0, 100.0 - over)
    assert res["prev_gap_pct"] == round(tol, 3)
    assert res["prev_ok"] is False
    assert res["ok"] is False


# ── 6. other_bar_stale skips the live leg only ────────────────────────────────
def test_compare_other_bar_stale_skips_live_leg_keeps_prev_leg():
    res = orch._compare(104.0, 100.0, 100.0, 100.1, other_bar_stale=True)
    assert "live_gap_pct" not in res and "live_ok" not in res
    assert res["prev_ok"] is True
    assert res["validator_bar_stale"] is True
    assert res["ok"] is True


def test_compare_other_bar_stale_with_no_prev_leg_is_none():
    assert orch._compare(104.0, 100.0, 100.0, None, other_bar_stale=True) is None


def test_compare_default_runs_live_leg_and_has_no_stale_key():
    res = orch._compare(104.0, None, 100.0, None)
    assert res["live_ok"] is False
    assert "validator_bar_stale" not in res


def _stale_yahoo():
    # A validator record with a stale bar but a (hypothetical) prev_close, to prove the prev leg
    # still runs while the live leg does not.
    return _Fake("yahoo_finance", {"T": {"price": 100.0, "prev_close": 100.1, "change_pct": 0.1,
                                         "fetched_at": "x", "source": "yahoo_finance",
                                         "bar_date": "2026-12-24", "bar_stale": True}})


def test_crosscheck_batch_honours_bar_stale(monkeypatch):
    _chain(monkeypatch, _fh(104.0, 100.0), _stale_yahoo())
    row = orch.crosscheck_batch(["T"])["T"]
    assert "live_ok" not in row and row["prev_ok"] is True
    assert row["validator_bar_stale"] is True
    assert row["ok"] is True


def test_crosscheck_against_honours_bar_stale(monkeypatch):
    _chain(monkeypatch, _fh(104.0, 100.0), _stale_yahoo())
    row = orch.crosscheck_against("yahoo_finance", "T", 104.0, 100.0)
    assert "live_ok" not in row and row["prev_ok"] is True
    assert row["validator_bar_stale"] is True
    assert row["source"] == "yahoo_finance"


def test_crosscheck_price_honours_bar_stale_and_keeps_its_keys(monkeypatch):
    _chain(monkeypatch, _fh(104.0, 100.0), _stale_yahoo())
    row = orch.crosscheck_price("T", 104.0, 100.0)
    assert "live_ok" not in row and row["prev_ok"] is True
    assert row["validator_bar_stale"] is True
    assert row["source"] == "yahoo_finance"
    assert row["other_price"] == 100.0
    assert row["ok"] is True


def test_crosscheck_price_stale_bar_without_prev_leg_has_no_opinion(monkeypatch):
    stale = _Fake("yahoo_finance", {"T": {"price": 100.0, "prev_close": None, "change_pct": None,
                                          "fetched_at": "x", "source": "yahoo_finance",
                                          "bar_date": "2026-12-24", "bar_stale": True}})
    _chain(monkeypatch, _fh(104.0, 100.0), stale)
    assert orch.crosscheck_price("T", 104.0, 100.0) is None
    assert orch.crosscheck_against("yahoo_finance", "T", 104.0, 100.0) is None
    assert orch.crosscheck_batch(["T"]) == {}


def test_crosscheck_price_fresh_bar_still_runs_both_legs(monkeypatch):
    fresh = _Fake("yahoo_finance", {"T": {"price": 100.0, "prev_close": 100.1, "change_pct": 0.1,
                                          "fetched_at": "x", "source": "yahoo_finance",
                                          "bar_date": "2026-12-28", "bar_stale": False}})
    _chain(monkeypatch, _fh(104.0, 100.0), fresh)
    row = orch.crosscheck_price("T", 104.0, 100.0)
    assert row["live_ok"] is False and row["prev_ok"] is True and row["ok"] is False
    assert "validator_bar_stale" not in row


# ── 7. gap-fill regression on a non-ex-date frame ─────────────────────────────
def test_non_ex_date_record_is_unchanged_and_gap_fill_passes_new_keys(monkeypatch):
    _freeze_now(monkeypatch, datetime(2026, 8, 31, 10, 0))
    df = _frame(["2026-08-28", "2026-08-31"], {"NVDA": [217.55, 220.00]},
                adj={"NVDA": [217.55, 220.00]})
    _yahoo(monkeypatch, df)
    rec = yfp.YFinanceProvider().live_prices(["NVDA"])["NVDA"]
    assert rec["price"] == 220.0
    assert rec["prev_close"] == 217.55
    assert rec["change_pct"] == round((220.00 - 217.55) / 217.55 * 100, 2) == 1.13
    assert rec["bar_stale"] is False and rec["bar_date"] == "2026-08-31"
    # get_live_prices: Finnhub has nothing, Yahoo gap-fills; the record passes through unchanged.
    _chain(monkeypatch, _Fake("finnhub", {}, realtime=True), _RealYahoo())
    filled = orch.get_live_prices(["NVDA"])["NVDA"]
    assert (filled["price"], filled["prev_close"], filled["change_pct"]) == (220.0, 217.55, 1.13)
    assert filled["bar_stale"] is False and filled["bar_date"] == "2026-08-31"


# ── 8. a hole in Yahoo's bars: prev is only the immediately preceding session ─
@pytest.mark.parametrize("now, dates", [
    (datetime(2026, 12, 24, 11, 0), ["2026-12-23", "2026-12-24"]),   # Wed -> Thu
    (datetime(2026, 12, 21, 11, 0), ["2026-12-18", "2026-12-21"]),   # Fri -> Mon, over a weekend
    (datetime(2026, 12, 28, 11, 0), ["2026-12-24", "2026-12-28"]),   # Thu -> Mon, over the 12-25 holiday
])
def test_adjacent_sessions_keep_prev(monkeypatch, now, dates):
    _freeze_now(monkeypatch, now)
    _yahoo(monkeypatch, _frame(dates, {"T": [100.0, 101.0]}))
    rec = yfp.YFinanceProvider().live_prices(["T"])["T"]
    assert rec["prev_close"] == 100.0
    assert rec["change_pct"] == 1.0


def test_hole_two_sessions_back_blanks_prev_and_is_unchecked_not_disputed(monkeypatch):
    # Tue 2026-12-22, bars Fri 12-18 and Tue 12-22: Mon 12-21 (a trading day) is missing, so
    # iloc[-2] is two sessions back and would be compared with Finnhub's one-session-back pc.
    _freeze_now(monkeypatch, datetime(2026, 12, 22, 11, 0))
    _yahoo(monkeypatch, _frame(["2026-12-18", "2026-12-22"], {"T": [100.0, 103.0]}))
    rec = yfp.YFinanceProvider().live_prices(["T"])["T"]
    assert rec["price"] == 103.0
    assert rec["prev_close"] is None and rec["change_pct"] is None
    assert rec["bar_stale"] is False and rec["bar_date"] == "2026-12-22"   # independent of the hole
    # Finnhub's pc is Monday's close, 102: a 2% gap to the two-sessions-back 100.0 that the old
    # code compared. Now no prev leg runs, so the row cannot be a prev dispute. The bar is fresh,
    # so the live leg still runs (and agrees): the row exists but is not disputed.
    _chain(monkeypatch, _fh(103.0, 102.0), _RealYahoo())
    row = orch.crosscheck_batch(["T"])["T"]
    assert "prev_ok" not in row and "prev_gap_pct" not in row
    assert row["live_ok"] is True and row["ok"] is True
    assert "prev_ok" not in orch._compare(103.0, 102.0, rec["price"], rec["prev_close"])
    # With nothing else to compare (a stale bar as well) the ticker is absent: unchecked.
    assert orch._compare(103.0, 102.0, rec["price"], rec["prev_close"], other_bar_stale=True) is None


def test_hole_only_blanks_the_affected_ticker(monkeypatch):
    _freeze_now(monkeypatch, datetime(2026, 12, 22, 11, 0))
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in ["2026-12-18", "2026-12-21", "2026-12-22"]])
    df = pd.DataFrame({("Close", "OK"): [100.0, 101.0, 102.0],
                       ("Close", "HOLE"): [50.0, float("nan"), 52.0]}, index=idx)
    df.columns = pd.MultiIndex.from_tuples(list(df.columns))
    _yahoo(monkeypatch, df)
    out = yfp.YFinanceProvider().live_prices(["OK", "HOLE"])
    assert out["OK"]["prev_close"] == 101.0
    assert out["HOLE"]["prev_close"] is None


# ── 9. off-day visit where Yahoo dropped the last session's row ───────────────
def test_weekend_visit_with_last_session_row_dropped_is_stale_and_unchecked(monkeypatch):
    # Sat 2026-12-26; the last session is Thu 12-24 but Yahoo's bars end Wed 12-23 (12-24 dropped).
    # The two bars are adjacent, yet the bar is a session behind: Finnhub's pc is 12-24's close.
    _freeze_now(monkeypatch, datetime(2026, 12, 26, 11, 0))
    _yahoo(monkeypatch, _frame(["2026-12-22", "2026-12-23"], {"T": [100.0, 101.0]}))
    rec = yfp.YFinanceProvider().live_prices(["T"])["T"]
    assert rec["bar_stale"] is True
    assert rec["bar_date"] == "2026-12-23"
    assert rec["prev_close"] is None and rec["change_pct"] is None
    _chain(monkeypatch, _fh(104.0, 103.0), _RealYahoo())
    assert "T" not in orch.crosscheck_batch(["T"])


def test_weekend_visit_with_last_session_present_keeps_prev(monkeypatch):
    _freeze_now(monkeypatch, datetime(2026, 12, 26, 11, 0))
    _yahoo(monkeypatch, _frame(["2026-12-23", "2026-12-24"], {"T": [100.0, 101.0]}))
    rec = yfp.YFinanceProvider().live_prices(["T"])["T"]
    assert rec["bar_stale"] is False
    assert rec["prev_close"] == 100.0


def test_after_close_trading_day_with_todays_bar_is_unchanged(monkeypatch):
    _freeze_now(monkeypatch, datetime(2026, 12, 28, 16, 30))
    _yahoo(monkeypatch, _frame(["2026-12-24", "2026-12-28"], {"T": [100.0, 101.0]}))
    rec = yfp.YFinanceProvider().live_prices(["T"])["T"]
    assert rec["bar_stale"] is False
    assert rec["prev_close"] == 100.0


def test_holiday_visit_with_last_session_row_dropped_is_stale(monkeypatch):
    # Fri 2026-12-25 (NYSE holiday): the last session is Thu 12-24, bars end Wed 12-23.
    _freeze_now(monkeypatch, datetime(2026, 12, 25, 11, 0))
    _yahoo(monkeypatch, _frame(["2026-12-22", "2026-12-23"], {"T": [100.0, 101.0]}))
    rec = yfp.YFinanceProvider().live_prices(["T"])["T"]
    assert rec["bar_stale"] is True
    assert rec["prev_close"] is None


# ── 8. XcheckStraddleStop (S2b): the row carries both sources' prices ─────────
def test_compare_carries_both_prices_and_both_prior_closes():
    res = orch._compare(98.5, 100.0, 98.0, 99.0)
    assert res["primary_price"] == 98.5
    assert res["primary_pc"] == 100.0
    assert res["other_pc"] == 99.0
    assert res["other_price"] == 98.0


@pytest.mark.parametrize("bad", [None, 0, float("nan"), float("inf")])
def test_compare_new_fields_are_none_for_an_unreadable_input(bad):
    res = orch._compare(bad, 100.0, 98.0, 99.0)          # the prior-close leg still runs
    assert res["primary_price"] is None
    assert (res["primary_pc"], res["other_pc"]) == (100.0, 99.0)
    res2 = orch._compare(104.0, 100.0, 98.0, bad)        # the live leg still runs
    assert res2["other_pc"] is None and res2["primary_pc"] == 100.0
    assert res2["primary_price"] == 104.0
    assert orch._cent("x") is None


def test_compare_new_fields_never_change_the_flags():
    with_fields = orch._compare(104.0, 100.0, 100.0, 100.1)
    assert (with_fields["prev_ok"], with_fields["live_ok"], with_fields["ok"]) == (
        True, False, False)
    assert round(with_fields["live_gap_pct"], 3) == with_fields["live_gap_pct"]


def test_compare_other_bar_stale_still_carries_the_three_keys():
    res = orch._compare(104.0, 100.0, 100.0, 100.1, other_bar_stale=True)
    assert (res["primary_price"], res["primary_pc"], res["other_pc"]) == (104.0, 100.0, 100.1)
    assert "live_ok" not in res and res["validator_bar_stale"] is True and res["ok"] is True


def test_crosscheck_batch_row_carries_the_new_keys(monkeypatch):
    fresh = _Fake("yahoo_finance", {"T": {"price": 98.0, "prev_close": 99.0, "change_pct": 0.1,
                                          "fetched_at": "x", "source": "yahoo_finance",
                                          "bar_date": "2026-12-28", "bar_stale": False}})
    _chain(monkeypatch, _fh(104.0, 100.0), fresh)
    row = orch.crosscheck_batch(["T"])["T"]
    assert (row["primary_price"], row["primary_pc"], row["other_pc"]) == (104.0, 100.0, 99.0)
    assert row["other_price"] == 98.0

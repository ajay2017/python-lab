"""R7 C9 (SectorRetsPartial): `sector_fund_coverage` names the requested funds a
price frame doesn't cover, and never matches a fund to another fund's column."""
import numpy as np
import pandas as pd

from stock_analyzer.sector_fund_coverage import sector_fund_coverage as cov


def _flat(**cols):
    return pd.DataFrame(cols, index=pd.date_range("2026-12-01", periods=3))


def test_flat_all_present():
    f = _flat(XLK=[1.0, 2.0, 3.0], XLF=[1.0, 1.0, 1.0])
    assert cov(["XLK", "XLF"], f) == []


def test_flat_missing_column():
    f = _flat(XLK=[1.0, 2.0, 3.0])
    assert cov(["XLK", "XLF", "XLE"], f) == ["XLF", "XLE"]


def test_all_nan_column_is_missing():
    f = _flat(XLK=[1.0, 2.0, 3.0], XLF=[np.nan] * 3)
    assert cov(["XLK", "XLF"], f) == ["XLF"]


def test_partly_nan_column_is_covered():
    f = _flat(XLK=[np.nan, np.nan, 3.0])
    assert cov(["XLK"], f) == []


def test_empty_frame_and_zero_row_column():
    assert cov(["XLK"], pd.DataFrame()) == ["XLK"]
    assert cov(["XLK"], pd.DataFrame({"XLK": []})) == ["XLK"]


def test_multiindex_columns():
    idx = pd.date_range("2026-12-01", periods=3)
    cols = pd.MultiIndex.from_tuples([("Close", "XLK"), ("Close", "XLF"),
                                      ("Volume", "XLK")])
    f = pd.DataFrame([[1.0, np.nan, 5.0]] * 3, index=idx, columns=cols)
    assert cov(["XLK", "XLF", "XLE"], f) == ["XLF", "XLE"]


def test_multiindex_after_close_selection_is_flat_shape_app_gets():
    idx = pd.date_range("2026-12-01", periods=3)
    cols = pd.MultiIndex.from_tuples([("Close", "XLK"), ("Close", "XLF")])
    raw = pd.DataFrame([[1.0, 2.0]] * 3, index=idx, columns=cols)
    assert cov(["XLK", "XLF"], raw["Close"]) == []


def test_single_fund_download_has_no_ticker_column():
    # yfinance with one ticker can give just "Close": no fund is matched to it
    f = pd.DataFrame({"Close": [1.0, 2.0]})
    assert cov(["XLK"], f) == ["XLK"]


def test_none_and_non_frame_means_every_fund_missing():
    assert cov(["XLK", "XLF"], None) == ["XLK", "XLF"]
    assert cov(["XLK", "XLF"], {"XLK": [1]}) == ["XLK", "XLF"]
    assert cov(["XLK"], "junk") == ["XLK"]


def test_requested_none_or_empty():
    f = _flat(XLK=[1.0, 2.0, 3.0])
    assert cov(None, f) == []
    assert cov([], f) == []
    assert cov(None, None) == []
    assert cov(["", "  ", None], None) == []


def test_duplicates_deduped_order_kept():
    f = _flat(XLK=[1.0, 2.0, 3.0])
    assert cov(["XLF", "XLE", "XLF", "xlf", "XLK", "XLE"], f) == ["XLF", "XLE"]


def test_case_and_whitespace_normalised():
    f = _flat(XLK=[1.0, 2.0, 3.0], xlf=[1.0, 2.0, 3.0])
    assert cov([" xlk ", "XLF", "xle"], f) == ["XLE"]


def test_duplicated_column_counts_if_any_copy_has_data():
    f = pd.DataFrame([[np.nan, 1.0]] * 3, columns=["XLK", "XLK"])
    assert cov(["XLK"], f) == []
    g = pd.DataFrame([[np.nan, np.nan]] * 3, columns=["XLK", "XLK"])
    assert cov(["XLK"], g) == ["XLK"]


def test_never_raises_on_odd_inputs():
    assert cov(5, _flat(XLK=[1.0, 2.0, 3.0])) == []
    assert cov("XLK", _flat(XLK=[1.0, 2.0, 3.0])) == []
    assert cov("XLF", _flat(XLK=[1.0, 2.0, 3.0])) == ["XLF"]
    assert cov(iter(["XLK"]), None) == ["XLK"]

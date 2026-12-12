"""R6 C9 (read-path / tag fixes).

LedgerPricelessSell: a SELL whose price is None has unknown proceeds, never a $0
sale (which the ledger used to book as a full loss). A real 0.0 price stays a
$0 sale. EtfWeightsVersion: an enter_now row carries the bundle's `asset_type`.
"""
from datetime import date

import pandas as pd
import pytest

from stock_analyzer import recommendations_history as rh
from stock_analyzer import tax_report as tr
from stock_analyzer.constants import TAX_STCG_THRESHOLD_DAYS

pytestmark = pytest.mark.fast

_COLS = ["id", "ticker", "action", "shares", "price", "cost_basis",
         "realized_pnl", "trigger_type", "traded_at"]
_TODAY = date(2025, 6, 1)


def _row(id_, ticker, action, shares, price, when: date, cost_basis=None,
         realized_pnl=None):
    return {
        "id": id_, "ticker": ticker, "action": action, "shares": shares,
        "price": price, "cost_basis": cost_basis, "realized_pnl": realized_pnl,
        "trigger_type": None, "traded_at": f"{when.isoformat()}T15:00:00Z",
    }


def _ledger(rows, year=2024):
    return tr.build_realized_lot_ledger(pd.DataFrame(rows, columns=_COLS), year, today=_TODAY)


# ── LedgerPricelessSell: matched lots ───────────────────────────────────────

def test_none_price_sell_has_unknown_proceeds_and_gain_but_keeps_the_term():
    led = _ledger([
        _row(1, "ABC", "BUY", 10, 100.0, date(2023, 1, 2)),
        _row(2, "ABC", "SELL", 10, None, date(2024, 6, 3)),
    ])
    (r,) = led["rows"]
    assert r["proceeds"] is None
    assert r["gain"] is None
    assert r["proceeds_known"] is False
    assert r["term"] == "LT"                       # still read from the dates
    assert r["cost"] == pytest.approx(1000.0)      # the buy side is still known
    assert r["days_held"] >= TAX_STCG_THRESHOLD_DAYS


def test_none_price_short_term_lot_keeps_st_term():
    led = _ledger([
        _row(1, "ABC", "BUY", 10, 100.0, date(2024, 5, 1)),
        _row(2, "ABC", "SELL", 10, None, date(2024, 6, 3)),
    ])
    assert led["rows"][0]["term"] == "ST"
    assert led["rows"][0]["gain"] is None


def test_none_price_lot_is_excluded_from_every_money_total_and_counted():
    led = _ledger([
        _row(1, "ABC", "BUY", 10, 100.0, date(2024, 1, 2)),
        _row(2, "ABC", "SELL", 10, None, date(2024, 2, 5), realized_pnl=None),
        _row(3, "XYZ", "BUY", 10, 50.0, date(2024, 1, 2)),
        _row(4, "XYZ", "SELL", 10, 60.0, date(2024, 2, 5), realized_pnl=100.0),
    ])
    assert led["n_unknown_proceeds"] == 1
    assert led["total_proceeds"] == pytest.approx(600.0)    # XYZ only
    assert led["total_cost"] == pytest.approx(500.0)        # ABC's 1000 left out too
    assert led["st_gain"] == pytest.approx(100.0)
    assert led["lt_gain"] == 0.0
    assert led["unknown_gain"] == 0.0


def test_none_price_lot_gets_no_wash_sale_status():
    led = _ledger([
        _row(1, "ABC", "BUY", 10, 100.0, date(2024, 1, 2)),
        _row(2, "ABC", "SELL", 10, None, date(2024, 2, 5)),
    ])
    assert led["rows"][0]["wash_sale_status"] is None


def test_nan_price_is_treated_like_none():
    led = _ledger([
        _row(1, "ABC", "BUY", 10, 100.0, date(2024, 1, 2)),
        _row(2, "ABC", "SELL", 10, float("nan"), date(2024, 2, 5)),
    ])
    assert led["rows"][0]["proceeds_known"] is False
    assert led["n_unknown_proceeds"] == 1


def test_zero_price_sell_is_still_a_zero_dollar_sale_with_a_full_loss():
    led = _ledger([
        _row(1, "ABC", "BUY", 10, 100.0, date(2024, 1, 2)),
        _row(2, "ABC", "SELL", 10, 0.0, date(2024, 2, 5)),
    ])
    (r,) = led["rows"]
    assert r["proceeds"] == 0.0
    assert r["proceeds_known"] is True
    assert r["gain"] == pytest.approx(-1000.0)
    assert led["n_unknown_proceeds"] == 0
    assert led["total_proceeds"] == 0.0
    assert led["st_gain"] == pytest.approx(-1000.0)


def test_normal_price_sell_is_unchanged():
    led = _ledger([
        _row(1, "ABC", "BUY", 10, 100.0, date(2024, 1, 2)),
        _row(2, "ABC", "SELL", 10, 120.0, date(2024, 2, 5), cost_basis=100.0,
             realized_pnl=200.0),
    ])
    (r,) = led["rows"]
    assert r["proceeds"] == pytest.approx(1200.0)
    assert r["proceeds_known"] is True
    assert r["gain"] == pytest.approx(200.0)
    assert r["term"] == "ST"
    assert led["n_unknown_proceeds"] == 0
    assert led["total_proceeds"] == pytest.approx(1200.0)
    assert led["total_cost"] == pytest.approx(1000.0)
    assert led["reconciles"] is True


def test_empty_ledger_carries_the_zero_count():
    assert tr.build_realized_lot_ledger(pd.DataFrame(columns=_COLS), 2024)["n_unknown_proceeds"] == 0


# ── LedgerPricelessSell: unmatched-remainder branch ─────────────────────────

def test_unmatched_remainder_with_no_price_has_unknown_proceeds_and_gain():
    led = _ledger([
        _row(1, "ABC", "BUY", 5, 10.0, date(2024, 1, 1)),
        _row(2, "ABC", "SELL", 8, None, date(2024, 6, 1), cost_basis=10.5),
    ])
    matched = [r for r in led["rows"] if r["term"] != "Unknown"]
    rem = [r for r in led["rows"] if r["term"] == "Unknown"]
    assert len(matched) == 1 and len(rem) == 1
    assert rem[0]["shares"] == pytest.approx(3.0)
    assert rem[0]["proceeds"] is None
    assert rem[0]["gain"] is None
    assert rem[0]["proceeds_known"] is False
    assert rem[0]["cost"] == pytest.approx(3 * 10.5)    # the stored basis is still real
    assert matched[0]["proceeds_known"] is False
    assert led["n_unknown_proceeds"] == 2
    assert led["total_proceeds"] == 0.0
    assert led["unknown_gain"] == 0.0


def test_unmatched_remainder_with_no_price_and_no_cost_basis_does_not_use_realized_pnl():
    led = _ledger([
        _row(1, "ABC", "SELL", 4, None, date(2024, 6, 1), realized_pnl=-400.0),
    ])
    (r,) = led["rows"]
    assert r["gain"] is None and r["proceeds"] is None and r["cost"] is None
    assert led["n_unknown_proceeds"] == 1


def test_unmatched_remainder_with_a_price_is_unchanged():
    led = _ledger([
        _row(1, "ABC", "BUY", 5, 10.0, date(2024, 1, 1)),
        _row(2, "ABC", "SELL", 8, 30.0, date(2024, 6, 1), cost_basis=10.5),
    ])
    rem = [r for r in led["rows"] if r["term"] == "Unknown"][0]
    assert rem["proceeds"] == pytest.approx(90.0)
    assert rem["cost"] == pytest.approx(31.5)
    assert rem["gain"] == pytest.approx(58.5)
    assert rem["proceeds_known"] is True
    assert led["n_unknown_proceeds"] == 0


def test_unmatched_remainder_with_a_zero_price_is_a_zero_dollar_sale():
    led = _ledger([
        _row(1, "ABC", "SELL", 4, 0.0, date(2024, 6, 1), cost_basis=10.0),
    ])
    (r,) = led["rows"]
    assert r["proceeds"] == 0.0 and r["proceeds_known"] is True
    assert r["gain"] == pytest.approx(-40.0)


# ── consumers inside tax_report.py ──────────────────────────────────────────

def _priceless_ledger():
    return _ledger([
        _row(1, "ABC", "BUY", 10, 100.0, date(2024, 1, 2)),
        _row(2, "ABC", "SELL", 10, None, date(2024, 2, 5)),
    ])


def test_markdown_export_does_not_crash_on_unknown_proceeds_and_says_so():
    md = tr.format_ledger_markdown(_priceless_ledger())
    assert "no recorded sale price" in md
    row = [ln for ln in md.splitlines() if ln.startswith("| ABC")][0]
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert cells[4] == "—"       # proceeds
    assert cells[6] == "—"       # gain


def test_markdown_export_omits_the_unknown_line_when_there_are_none():
    led = _ledger([
        _row(1, "ABC", "BUY", 10, 100.0, date(2024, 1, 2)),
        _row(2, "ABC", "SELL", 10, 110.0, date(2024, 2, 5)),
    ])
    assert "no recorded sale price" not in tr.format_ledger_markdown(led)


def test_csv_export_keeps_none_proceeds_blank():
    df = tr.format_ledger_csv(_priceless_ledger())
    assert pd.isna(df.loc[0, "proceeds"]) and pd.isna(df.loc[0, "gain"])
    assert "," in df.to_csv(index=False)     # serialises without raising


def test_wash_sale_label_for_an_unknown_gain_lot_is_a_dash():
    assert tr.wash_sale_label(_priceless_ledger()["rows"][0]) == "—"


def test_unknown_proceeds_note_text():
    note = tr.unknown_proceeds_note(_priceless_ledger())
    assert note is not None and "1 closed lot " in note and "no recorded price" in note
    assert "2 closed lots" in tr.unknown_proceeds_note({"n_unknown_proceeds": 2})


def test_unknown_proceeds_note_is_none_when_there_are_none_or_no_ledger():
    assert tr.unknown_proceeds_note({"n_unknown_proceeds": 0}) is None
    assert tr.unknown_proceeds_note({}) is None
    assert tr.unknown_proceeds_note(None) is None


# ── EtfWeightsVersion ───────────────────────────────────────────────────────

def _card(ticker="AAA"):
    return {"ticker": ticker, "action": "ENTER_NOW", "score": 70.0, "price": 50.0}


def _enter_now(bundles):
    return rh.build_enter_now_rows([_card()], set(), date(2026, 1, 15), {}, bundles)[0]


def test_enter_now_row_carries_etf_asset_type_from_the_bundle():
    assert _enter_now({"AAA": {"asset_type": "etf"}})["asset_type"] == "etf"


def test_enter_now_row_carries_stock_asset_type_from_the_bundle():
    assert _enter_now({"AAA": {"asset_type": "stock"}})["asset_type"] == "stock"


def test_enter_now_row_asset_type_is_none_when_the_bundle_lacks_it():
    assert _enter_now({"AAA": {"t_score": 80.0}})["asset_type"] is None


def test_enter_now_row_asset_type_is_none_without_a_bundle():
    assert rh.build_enter_now_rows([_card()], set(), date(2026, 1, 15), {})[0]["asset_type"] is None
    assert _enter_now({"AAA": "not a dict"})["asset_type"] is None


def test_enter_now_row_does_not_overload_weights_version():
    # the writer stamps weights_version at the DB boundary; the row builder never does
    assert "weights_version" not in _enter_now({"AAA": {"asset_type": "etf"}})

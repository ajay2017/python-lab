"""R7 C8 (RebuildStaleTradesFrame): after the realized-P&L corrections are written, the
frame the app reloads re-checks clean: replaying it reports 0 corrections. (The reload
itself needs Streamlit and the DB; this pins the pure convergence it relies on.)"""
import pandas as pd

from stock_analyzer import db


def _frame(sell_pnl, sell_basis):
    return pd.DataFrame([
        {"id": 1, "ticker": "AAA", "action": "BUY", "shares": 10, "price": 10.0,
         "traded_at": "2026-01-05T15:00:00+00:00", "realized_pnl": None, "cost_basis": None},
        {"id": 2, "ticker": "AAA", "action": "SELL", "shares": 4, "price": 15.0,
         "traded_at": "2026-02-05T15:00:00+00:00",
         "realized_pnl": sell_pnl, "cost_basis": sell_basis},
    ])


def test_stale_frame_reports_a_correction_and_the_corrected_frame_reports_none():
    stale = _frame(999.0, 3.0)
    res = db.recalculate_from_trades(stale)
    assert set(res["realized_pnl_corrections"]) == {2}
    fixed = stale.copy()
    for tid, c in res["realized_pnl_corrections"].items():
        i = fixed.index[fixed["id"] == tid][0]
        fixed.loc[i, "realized_pnl"] = c["realized_pnl"]
        fixed.loc[i, "cost_basis"] = c["cost_basis"]
    again = db.recalculate_from_trades(fixed)
    assert again["realized_pnl_corrections"] == {}
    # the stale pre-loop frame (what the old code kept in session) still says "drift"
    assert db.recalculate_from_trades(stale)["realized_pnl_corrections"] != {}

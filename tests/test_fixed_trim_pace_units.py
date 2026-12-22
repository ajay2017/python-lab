"""Unit tests for the C2 pieces that sit beside `fixed_trim_pace` (row
FixedPctTrimRepeatsAfterLog): the portfolio "Stop HW Session" column, the box's `trim_settled`
filter, the email's `exit_note`, the `peak_session` payload key and the journal-flow parity of
`fixed_trim_pace.read` with `risk_off_pace.trade_flows`."""
from __future__ import annotations

from datetime import date

import pandas as pd

from stock_analyzer import exit_advisor
from stock_analyzer import fixed_trim_pace as ftp
from stock_analyzer import notify
from stock_analyzer import portfolio as pf
from stock_analyzer import protective_resend as pr
from stock_analyzer import risk_off_pace as rop

_TUE = date(2026, 12, 22)


# -- portfolio: "Stop HW Session" ----------------------------------------------------------------

def _row():
    return {"current_price": 100.0, "stop": 90.0, "atr": 3.0, "sector": "Technology",
            "rec": {"icon": "🟢", "label": "Buy"}, "total": 70}


def _hs(**kw):
    base = {"stop": 95.5, "label": "Trailing Stop", "basis": "full", "binding": "trailing",
            "note": "", "since": date(2026, 9, 1), "atr_last": 2.5, "hw_close": 110.0,
            "hw_session": date(2026, 12, 14),
            "components": {"entry": 80.0, "trailing": 95.5, "ratchet": None}}
    base.update(kw)
    return base


_H = [{"Ticker": "AAA", "Shares": 10, "Avg Cost ($)": 80.0}]


def test_portfolio_stop_hw_session_is_the_iso_date():
    df = pf.build_portfolio_df(_H, {"AAA": _row()}, held_stops={"AAA": _hs()})
    assert df.iloc[0]["Stop HW Session"] == "2026-12-14"
    assert df.iloc[0]["Stop HW Close"] == 110.0


def test_portfolio_stop_hw_session_is_none_when_unavailable():
    for hs in (None, {}, {"AAA": {"stop": None, "label": "Stop Unavailable"}},
               {"AAA": _hs(hw_session=None)}):
        df = pf.build_portfolio_df(_H, {"AAA": _row()}, held_stops=hs)
        assert "Stop HW Session" in df.columns
        assert df.iloc[0]["Stop HW Session"] is None


# -- the 09:45 box: trim_settled ------------------------------------------------------------------

def _payload(alerts=()):
    return {"alerts": list(alerts), "errors": [], "coverage": {"state": "full"}}


_ROWS = [{"ticker": "aaa", "signal_type": "TRIM", "pnl_pct": 4.0, "dd_from_peak_pct": 18.0},
         {"ticker": "BBB", "signal_type": "TRIM", "pnl_pct": 1.0, "dd_from_peak_pct": 17.0},
         {"ticker": "AAA", "signal_type": "EXIT", "pnl_pct": -9.0, "dd_from_peak_pct": 30.0},
         ]


_RISK_OFF = {"kind": "risk_off_derisk", "ticker": "CCC", "pnl_pct": 2.0}


def _box(**kw):
    items, _ = pr.exit_box_items(_payload([_RISK_OFF]), _ROWS, False, **kw)
    return [(i["ticker"], i["signal_type"]) for i in items]


def test_trim_settled_drops_only_the_named_trim():
    got = _box(trim_settled={"AAA"})
    assert ("AAA", "TRIM") not in got and ("AAA", "EXIT") in got
    assert ("BBB", "TRIM") in got


def test_trim_settled_never_drops_a_risk_off_trim_or_a_stop_breach():
    got = _box(trim_settled=["CCC", "ZZZ"])
    assert ("CCC", "RISK-OFF TRIM") in got
    a = {"kind": "stop_breach", "ticker": "AAA", "gap_pct": -1.0, "pnl_pct": 3.0}
    items, _ = pr.exit_box_items(_payload([a]), [], False, trim_settled=frozenset({"AAA"}))
    assert [i["ticker"] for i in items] == ["AAA"]


def test_trim_settled_none_or_junk_leaves_the_box_unchanged():
    base = _box()
    assert _box(trim_settled=None) == base
    assert _box(trim_settled="AAA") == base
    assert _box(trim_settled=set()) == base


# -- the email: exit_note -------------------------------------------------------------------------

def _email(**kw):
    top = {"ticker": "AAA", "composite_score": 75.0, "score": 80.0, "sector": "Tech",
           "thesis": "t", "sizing": {"entry_lo": 100.0, "entry_hi": 105.0, "shares": 10,
                                     "total_cost": 1020.0, "stop": 95.0, "port_pct": 2.0}}
    exits = [{"ticker": "ZZZ", "signal_type": "EXIT", "pnl_pct": 1.0, "dd_from_peak_pct": 2.0}]
    return notify.render_daily_action_email(top, exits, [], "2026-01-15 08:00:00", **kw)


def test_exit_note_is_printed_once_and_escaped():
    base = _email()
    subject, html = _email(exit_note="no further trim on <b>AAA</b> & BBB")
    assert subject == base[0]
    assert html.count("no further trim on &lt;b&gt;AAA&lt;/b&gt; &amp; BBB") == 1
    assert "<b>AAA</b>" not in html


def test_exit_note_with_no_exit_items_is_one_neutral_line_not_the_red_box():
    def _no_exits(**kw):
        top = {"ticker": "AAA", "composite_score": 75.0, "score": 80.0, "sector": "Tech",
               "thesis": "t"}
        return notify.render_daily_action_email(top, [], [], "2026-01-15 08:00:00", **kw)

    base = _no_exits()
    note = "no further trim on <b>AAA</b> & BBB"
    subject, html = _no_exits(exit_note=note)
    assert subject == base[0]
    assert html.count("no further trim on &lt;b&gt;AAA&lt;/b&gt; &amp; BBB") == 1
    assert "HANDLE EXITS BEFORE ENTERING" not in html
    assert "HANDLE EXITS BEFORE ENTERING" not in base[1]
    assert _no_exits(exit_note=None) == base and _no_exits(exit_note="  ") == base


def test_exit_note_none_or_blank_is_byte_identical():
    base = _email()
    assert _email(exit_note=None) == base
    assert _email(exit_note="   ") == base


# -- assess_holding: peak_session -----------------------------------------------------------------

def _frame():
    idx = pd.date_range(end=pd.Timestamp("2026-10-30"), periods=63, freq="B",
                        tz="America/New_York")
    closes = [240.0] * 60 + [251.65, 218.34, 196.40]
    return pd.DataFrame({"Close": pd.Series(closes, index=idx), "SMA_50": 300.0}, index=idx)


def test_assess_holding_payload_carries_peak_session():
    out = exit_advisor.assess_holding("MRVL", _frame(), None, price=196.40, atr=2.0,
                                      avg_cost=196.99, shares=8, age_days=1, peak_since=None)
    assert out is not None and out["peak"] == 251.65
    assert out["peak_session"] == "2026-10-28"


# -- the journal read: parity with trade_flows ----------------------------------------------------

def _trades(*rows):
    return pd.DataFrame([{"ticker": t, "action": a, "shares": sh, "price": 100.0,
                          "traded_at": ts} for t, a, sh, ts in rows])


def test_read_is_none_for_a_missing_column_or_a_non_frame():
    assert ftp.read(pd.DataFrame({"ticker": ["A"], "action": ["SELL"]}), _TUE) is None
    assert ftp.read("x", _TUE) is None
    assert ftp.read(None, _TUE) is None


def test_read_flows_match_trade_flows_over_its_window():
    df = _trades(("AAA", "SELL", 3, "2026-12-16T15:00:00+00:00"),
                 ("AAA", "BUY", 2, "2026-12-16T16:00:00+00:00"),
                 ("AAA", "SELL", float("nan"), "2026-12-17T15:00:00+00:00"),
                 ("BBB", "SELL", 1, "2026-12-26T15:00:00+00:00"),     # Saturday: Thu 12-24
                 ("BBB", "BUY", 5, "2026-12-30T15:00:00+00:00"),      # after today: ignored
                 ("CCC", "SELL", 4, "2026-12-21T15:00:00+00:00"))
    today = date(2026, 12, 26)
    pace = ftp.read(df, today)
    flows, bad = rop.trade_flows(df, today)
    assert pace.flows == flows and pace.bad == bad == set()
    assert pace.today_session == date(2026, 12, 24)


def test_read_has_no_lower_bound_and_collects_splits():
    df = _trades(("AAA", "SELL", 1, "2024-01-09T15:00:00+00:00"),
                 ("AAA", "SPLIT", 20, "2025-06-10T15:00:00+00:00"))
    pace = ftp.read(df, _TUE)
    assert date(2024, 1, 9) in pace.flows["AAA"]
    assert pace.splits == {"AAA": [date(2025, 6, 10)]}
    assert pace.flows["AAA"][date(2024, 1, 9)] == {"sold": 1.0, "bought": 0.0}

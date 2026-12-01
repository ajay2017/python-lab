"""EmailBodyBgStripped: the dark-themed emails put the dark background on <body>,
which Yahoo / Gmail strip, leaving near-white text on a white page. The fix wraps
each in `_dark_shell` (a full-width table cell with `bgcolor`, which survives).
Pure string builders; no I/O.
"""
import pytest

from stock_analyzer import notify

pytestmark = pytest.mark.fast

_SIZING = {"entry_lo": 99.0, "entry_hi": 101.0, "shares": 10, "total_cost": 1000.0,
           "stop": 94.0, "stop_pct": 6.0, "port_pct": 2.0}
_PICK = {"ticker": "AAA", "composite_score": 75.0, "score": 80.0, "price": 100.0,
         "sector": "Tech", "conviction": "High", "day_change": 1.0, "thesis": "t",
         "composite_label": "Buy", "asset_type": "stock", "sizing": _SIZING,
         "xref": {"verdict": "go", "verdict_reconciled": {"verdict": "go"}}}
_ENTRY = {"ticker": "WLB", "score": 70.0, "price": 100.0, "rr": 2.5, "stop": 94.0,
          "entry_lo": 99.0, "entry_hi": 101.0, "summary": "s", "sizing": _SIZING,
          "economics": {}, "net_capital": 10000.0, "capital_basis": "levered"}
_T = "2026-01-15 08:00:00"


def _renders():
    return {
        "alert": notify.render_alert_email(
            [{"ticker": "AAPL", "kind": "stop_breach", "directive": "Sell now"}], _T)[1],
        "test": notify.render_test_email(0, _T)[1],
        "pullback": notify.render_pullback_email({"index_pct": -2.5}, _T)[1],
        "buy_picks": notify.render_buy_picks_email([_PICK], _T)[1],
        "daily_action": notify.render_daily_action_email(_PICK, [], [], _T)[1],
        "intraday": notify.render_intraday_entry_email(
            [dict(_PICK, intraday_drop_pct=-2.0)], -0.5, _T)[1],
        "watchlist": notify.render_watchlist_entries_email([_ENTRY], _T)[1],
    }


@pytest.mark.parametrize("name", ["alert", "test", "pullback", "buy_picks",
                                  "daily_action", "intraday", "watchlist"])
def test_dark_renderers_carry_the_table_cell_background(name):
    html = _renders()[name]
    assert 'bgcolor="#0c0a09"' in html
    assert "<td" in html
    # the stripped-by-clients old form must be gone from <body>
    assert '<body style="background:#0c0a09;padding:20px' not in html
    assert html.count("<html>") == 1 and html.count("</html>") == 1


def test_dark_shell_wraps_inner_unchanged():
    inner = '<div class="x">héllo &amp; 12 · $5</div>'
    out = notify._dark_shell(inner)
    assert inner in out
    assert out.startswith("<!DOCTYPE html><html><body")
    assert out.endswith("</body></html>")
    assert 'bgcolor="#0c0a09"' in out
    assert out.index("<td") < out.index(inner) < out.index("</td>")

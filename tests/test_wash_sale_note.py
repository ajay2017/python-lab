"""A2-3 (docs/plans/entry-holds-batch-a.md, "A2b build spec"): the wash-sale re-buy
note. `stock_analyzer/wash_sale_note.py` is pure awareness (no gate): it names the
same-ticker loss lots sold in the TAX_WASH_SALE_DAYS before a prospective buy date.

Covers the pure module (FIFO lots, the day-30 boundary, tax years, ET dates, the
effective buy date, unknown cost, splits, masking, plain-text safety), the email
sinks in `notify` (byte-identical when `wash_notes` is None; escaped when given)
and the cron-side helper (None trades -> no notes, never a failure).
"""
import ast
import re
from datetime import date, datetime, timedelta

import pandas as pd
import pytest
import pytz

from stock_analyzer import notify
from tests._ast_cache import parse_file_cached, shared_tree, source_segment
from stock_analyzer import wash_sale_note as wsn
from stock_analyzer.constants import TAX_WASH_SALE_DAYS

pytestmark = pytest.mark.fast

_ET = pytz.timezone("America/New_York")
_COLS = ["id", "ticker", "action", "shares", "price", "cost_basis",
         "realized_pnl", "trigger_type", "traded_at"]
_TODAY = date(2026, 12, 2)


def _row(id_, ticker, action, shares, price, when, hhmmss_utc="15:00:00",
         cost_basis=None, realized_pnl=None):
    """One trade row; 15:00 UTC sits mid-day ET in every season."""
    return {
        "id": id_, "ticker": ticker, "action": action, "shares": shares,
        "price": price, "cost_basis": cost_basis, "realized_pnl": realized_pnl,
        "trigger_type": None, "traded_at": f"{when.isoformat()}T{hhmmss_utc}Z",
    }


def _df(rows):
    return pd.DataFrame(rows, columns=_COLS)


def _loss_journal(sale_day, shares=10, buy=100.0, sell=80.0, ticker="AAA"):
    """BUY then a SELL at a loss on `sale_day`."""
    return _df([
        _row(1, ticker, "BUY", shares, buy, date(2026, 1, 5)),
        _row(2, ticker, "SELL", shares, sell, sale_day),
    ])


# ── offline / empty contract ────────────────────────────────────────────────

def test_none_trades_returns_none():
    assert wsn.loss_sales(None, "AAA", date(2026, 6, 10), today=_TODAY) is None


def test_empty_trades_returns_empty_list():
    assert wsn.loss_sales(pd.DataFrame(columns=_COLS), "AAA", date(2026, 6, 10),
                          today=_TODAY) == []
    assert wsn.loss_sales(pd.DataFrame(), "AAA", date(2026, 6, 10), today=_TODAY) == []


def test_note_none_for_none_or_empty_sales():
    assert wsn.note("AAA", None) is None
    assert wsn.note("AAA", []) is None


# ── loss lots: FIFO, gains dropped ──────────────────────────────────────────

def test_fifo_mixed_lot_counts_only_the_losing_lot():
    # lot 1 bought at 100 (loses at 70), lot 2 at 50 (gains at 70); a 15-share sale
    # closes lot 1 whole and 5 shares of lot 2.
    df = _df([
        _row(1, "AAA", "BUY", 10, 100.0, date(2026, 1, 5)),
        _row(2, "AAA", "BUY", 10, 50.0, date(2026, 2, 5)),
        _row(3, "AAA", "SELL", 15, 70.0, date(2026, 6, 1)),
    ])
    out = wsn.loss_sales(df, "AAA", date(2026, 6, 10), today=_TODAY)
    assert len(out) == 1
    assert out[0]["kind"] == "loss"
    assert out[0]["sell_date"] == date(2026, 6, 1)
    assert out[0]["shares"] == pytest.approx(10)
    assert out[0]["loss"] == pytest.approx(300.0)     # 10 x (100 - 70); the gain lot is dropped


def test_sale_with_net_gain_but_one_losing_lot_still_reports_the_loss_lot():
    df = _df([
        _row(1, "AAA", "BUY", 10, 100.0, date(2026, 1, 5)),
        _row(2, "AAA", "BUY", 10, 10.0, date(2026, 2, 5)),
        _row(3, "AAA", "SELL", 15, 80.0, date(2026, 6, 1)),   # net +150, lot 1 loses 200
    ])
    out = wsn.loss_sales(df, "AAA", date(2026, 6, 10), today=_TODAY)
    assert [(s["kind"], round(s["loss"], 2), round(s["shares"], 2)) for s in out] == [
        ("loss", 200.0, 10.0)]


def test_gain_sale_is_dropped():
    df = _loss_journal(date(2026, 6, 1), sell=130.0)
    assert wsn.loss_sales(df, "AAA", date(2026, 6, 10), today=_TODAY) == []


def test_other_tickers_are_ignored():
    df = _loss_journal(date(2026, 6, 1), ticker="BBB")
    assert wsn.loss_sales(df, "AAA", date(2026, 6, 10), today=_TODAY) == []


def test_ticker_match_is_case_insensitive():
    df = _loss_journal(date(2026, 6, 1), ticker="AAA")
    assert len(wsn.loss_sales(df, "aaa", date(2026, 6, 10), today=_TODAY)) == 1


# ── the window: day 30 in, day 31 out, no future buy side ───────────────────

def test_day_30_is_in_and_day_31_is_out():
    sale = date(2026, 6, 1)
    df = _loss_journal(sale)
    assert TAX_WASH_SALE_DAYS == 30
    assert len(wsn.loss_sales(df, "AAA", sale + timedelta(days=30), today=_TODAY)) == 1
    assert wsn.loss_sales(df, "AAA", sale + timedelta(days=31), today=_TODAY) == []


def test_same_day_buy_counts():
    sale = date(2026, 6, 1)
    assert len(wsn.loss_sales(_loss_journal(sale), "AAA", sale, today=_TODAY)) == 1


def test_a_sale_after_the_buy_date_is_not_a_prior_loss():
    # back-dated Journal buy: the trade's own date is Mar 10; a later Mar 20 sale
    # is not "before" it, while a Feb 20 sale is.
    df = _df([
        _row(1, "AAA", "BUY", 10, 100.0, date(2026, 1, 5)),
        _row(2, "AAA", "SELL", 5, 80.0, date(2026, 2, 20)),
        _row(3, "AAA", "SELL", 5, 80.0, date(2026, 3, 20)),
    ])
    out = wsn.loss_sales(df, "AAA", date(2026, 3, 10), today=_TODAY)
    assert [s["sell_date"] for s in out] == [date(2026, 2, 20)]


def test_sales_after_today_et_are_excluded():
    df = _loss_journal(date(2026, 6, 10))
    assert wsn.loss_sales(df, "AAA", date(2026, 6, 12), today=date(2026, 6, 5)) == []
    assert len(wsn.loss_sales(df, "AAA", date(2026, 6, 12), today=date(2026, 6, 10))) == 1


def test_default_today_is_today_et(monkeypatch):
    monkeypatch.setattr(wsn, "today_et", lambda: date(2026, 6, 5))
    df = _loss_journal(date(2026, 6, 10))
    assert wsn.loss_sales(df, "AAA", date(2026, 6, 12)) == []


# ── tax years and the ET date ───────────────────────────────────────────────

def test_dec_15_sale_jan_10_buy_spans_two_tax_years():
    df = _df([
        _row(1, "AAA", "BUY", 10, 100.0, date(2025, 3, 3)),
        _row(2, "AAA", "SELL", 10, 80.0, date(2025, 12, 15)),
    ])
    out = wsn.loss_sales(df, "AAA", date(2026, 1, 10), today=_TODAY)
    assert [(s["sell_date"], s["kind"]) for s in out] == [(date(2025, 12, 15), "loss")]


def test_dec_31_2100_et_sale_stored_as_jan_1_utc_counts_as_dec_31():
    df = _df([
        _row(1, "AAA", "BUY", 10, 100.0, date(2025, 3, 3)),
        # 2026-01-01 02:00 UTC = 2025-12-31 21:00 ET
        _row(2, "AAA", "SELL", 10, 80.0, date(2026, 1, 1), hhmmss_utc="02:00:00"),
    ])
    out = wsn.loss_sales(df, "AAA", date(2025, 12, 31), today=_TODAY)
    assert [s["sell_date"] for s in out] == [date(2025, 12, 31)]
    # and it is not also read as a Jan 1 sale
    assert wsn.loss_sales(df, "AAA", date(2026, 1, 20), today=_TODAY)[0]["sell_date"] == date(2025, 12, 31)


# ── unknown cost ────────────────────────────────────────────────────────────

def test_sell_with_no_history_and_no_stored_cost_is_unknown_cost():
    # a SELL with no matching BUY and no cost_basis / realized_pnl: gain is None
    df = _df([_row(1, "AAA", "SELL", 10, 80.0, date(2026, 6, 1))])
    out = wsn.loss_sales(df, "AAA", date(2026, 6, 10), today=_TODAY)
    assert [(s["kind"], s["sell_date"]) for s in out] == [("unknown_cost", date(2026, 6, 1))]


def test_a_priceless_sell_is_unknown_cost_never_a_fabricated_loss():
    # Since R6 C9 tax_report gives a SELL with no price proceeds None (proceeds_known
    # False) instead of proceeds 0; either way it must be unknown_cost, never a loss.
    # The 0.0 case pins the named residual: a genuine $0 sale also reads unknown_cost.
    for price in (None, float("nan"), 0.0):
        df = _loss_journal(date(2026, 6, 1), sell=price)
        out = wsn.loss_sales(df, "AAA", date(2026, 6, 10), today=_TODAY)
        assert [s["kind"] for s in out] == ["unknown_cost"], price


def test_a_priced_sale_beside_a_priceless_one_keeps_its_own_kind():
    df = _df([
        _row(1, "AAA", "BUY", 10, 100.0, date(2026, 1, 5)),
        _row(2, "AAA", "SELL", 5, 80.0, date(2026, 6, 1)),     # real loss
        _row(3, "AAA", "SELL", 5, None, date(2026, 6, 2)),     # priceless
    ])
    out = wsn.loss_sales(df, "AAA", date(2026, 6, 10), today=_TODAY)
    assert [(s["sell_date"], s["kind"]) for s in out] == [
        (date(2026, 6, 1), "loss"), (date(2026, 6, 2), "unknown_cost")]


def test_loss_plus_unknown_in_the_window_is_the_loss_note_with_a_plus_clause():
    df = _df([
        _row(1, "AAA", "BUY", 10, 100.0, date(2026, 1, 5)),
        _row(2, "AAA", "SELL", 5, 80.0, date(2026, 6, 1)),
        _row(3, "AAA", "SELL", 5, None, date(2026, 6, 2)),
    ])
    sales = wsn.loss_sales(df, "AAA", date(2026, 6, 10), today=_TODAY)
    text = wsn.note("AAA", sales)
    assert "at a loss on Jun 1 (5 shares, −$100.00) (plus 5 shares sold Jun 2 whose result "            "isn't recorded)." in text
    assert text.count("$") == 2                       # the $ total is losses only


# ── splits ──────────────────────────────────────────────────────────────────

def test_split_between_the_sale_and_the_rebuy_does_not_change_the_loss():
    df = _df([
        _row(1, "AAA", "BUY", 10, 100.0, date(2026, 1, 5)),
        _row(2, "AAA", "SELL", 4, 80.0, date(2026, 6, 1)),
        _row(3, "AAA", "SPLIT", 12, None, date(2026, 6, 5)),   # 6 left -> 12 (2:1)
    ])
    out = wsn.loss_sales(df, "AAA", date(2026, 6, 10), today=_TODAY)
    assert len(out) == 1 and out[0]["kind"] == "loss"
    assert out[0]["shares"] == pytest.approx(4)
    assert out[0]["loss"] == pytest.approx(80.0)               # 4 x (100 - 80)


def test_split_before_the_sale_uses_the_split_adjusted_cost():
    df = _df([
        _row(1, "AAA", "BUY", 10, 100.0, date(2026, 1, 5)),
        _row(2, "AAA", "SPLIT", 20, None, date(2026, 3, 1)),   # 2:1, cost 50 a share
        _row(3, "AAA", "SELL", 20, 40.0, date(2026, 6, 1)),
    ])
    out = wsn.loss_sales(df, "AAA", date(2026, 6, 10), today=_TODAY)
    assert out[0]["shares"] == pytest.approx(20)
    assert out[0]["loss"] == pytest.approx(200.0)              # 20 x (50 - 40)


# ── the effective buy date ──────────────────────────────────────────────────

def _et(y, m, d, h=10, mi=0):
    return _ET.localize(datetime(y, m, d, h, mi))


def test_effective_buy_date_on_a_trading_day_is_today():
    assert wsn.effective_buy_date(_et(2026, 12, 2)) == date(2026, 12, 2)     # Wednesday


def test_saturday_grow_today_visit_dates_the_buy_monday():
    assert wsn.effective_buy_date(_et(2026, 12, 5)) == date(2026, 12, 7)
    assert wsn.effective_buy_date(_et(2026, 12, 6)) == date(2026, 12, 7)     # Sunday


def test_holiday_friday_rolls_to_the_next_session():
    assert date(2026, 4, 3).weekday() == 4                                   # Good Friday
    assert wsn.effective_buy_date(_et(2026, 4, 3)) == date(2026, 4, 6)


def test_midweek_holiday_rolls_one_day():
    assert wsn.effective_buy_date(_et(2026, 11, 26)) == date(2026, 11, 27)   # Thanksgiving


def test_effective_buy_date_reads_an_aware_clock_in_et():
    # 02:30 UTC Saturday 12-05 is still Friday evening in New York
    utc = pytz.utc.localize(datetime(2026, 12, 5, 2, 30))
    assert wsn.effective_buy_date(utc) == date(2026, 12, 4)


def test_saturday_visit_counts_a_friday_loss_sale_in_the_window():
    sale = date(2026, 11, 6)    # Friday
    df = _loss_journal(sale)
    buy = wsn.effective_buy_date(_et(2026, 12, 5))                           # Monday 12-07
    assert (buy - sale).days == 31
    assert wsn.loss_sales(df, "AAA", buy, today=date(2026, 12, 5)) == []
    sale2 = date(2026, 11, 9)
    assert len(wsn.loss_sales(_loss_journal(sale2), "AAA", buy, today=date(2026, 12, 5))) == 1


# ── the note text ───────────────────────────────────────────────────────────

def _sales_one():
    return [{"sell_date": date(2026, 11, 20), "shares": 10.0, "loss": 250.0, "kind": "loss"}]


_TAIL_T = ("it moves into the new shares' cost basis and counts when you sell them, "
           "not now.")


def test_loss_note_text():
    t = wsn.note("AAA", _sales_one())
    assert t == (
        "⚠️ Wash sale: you sold AAA at a loss on Nov 20 (10 shares, −$250.00). "
        "Buying it defers up to $250.00 of that loss: " + _TAIL_T +
        " The wash-sale window runs through Dec 20.")
    assert "Buying it by" not in t


def test_loss_note_singular_share_and_cents():
    t = wsn.note("AAA", [{"sell_date": date(2026, 11, 20), "shares": 1.0,
                          "loss": 0.5, "kind": "loss"}])
    assert "(1 share, −$0.50)" in t


def _sales_two():
    return [
        {"sell_date": date(2026, 11, 20), "shares": 10.0, "loss": 250.0, "kind": "loss"},
        {"sell_date": date(2026, 11, 25), "shares": 5.0, "loss": 100.0, "kind": "loss"},
    ]


def test_loss_note_several_dates_sums_and_uses_the_latest_for_the_window():
    t = wsn.note("AAA", _sales_two())
    assert t == (
        "⚠️ Wash sale: you sold AAA at a loss on Nov 20 and Nov 25 (15 shares, −$350.00). "
        "Buying it defers up to $350.00 of that loss: " + _TAIL_T +
        " The window for the latest of these sales runs through Dec 25.")


def test_two_lots_on_one_date_is_one_sale_date_wording():
    t = wsn.note("AAA", [
        {"sell_date": date(2026, 11, 20), "shares": 10.0, "loss": 250.0, "kind": "loss"},
        {"sell_date": date(2026, 11, 20), "shares": 2.0, "loss": None, "kind": "unknown_cost"},
    ])
    assert t.endswith(" The wash-sale window runs through Dec 20.")


def test_loss_note_across_a_year_boundary_names_the_years():
    t = wsn.note("AAA", [{"sell_date": date(2025, 12, 15), "shares": 10.0,
                          "loss": 250.0, "kind": "loss"}])
    assert "Dec 15, 2025" in t and "runs through Jan 14, 2026." in t


def test_masked_note_has_no_dollars_or_share_counts():
    t = wsn.note("AAA", _sales_one(), mask=True)
    assert "$" not in t and "10 shares" not in t and not re.search(r"\d+ shares?", t)
    assert t == (
        "⚠️ Wash sale: you sold AAA at a loss on Nov 20. Buying it defers some or all of that "
        "loss: " + _TAIL_T + " The wash-sale window runs through Dec 20.")


def test_masked_several_dates():
    t = wsn.note("AAA", _sales_two(), mask=True)
    assert t == (
        "⚠️ Wash sale: you sold AAA at a loss on Nov 20 and Nov 25. Buying it defers some or all "
        "of that loss: " + _TAIL_T +
        " The window for the latest of these sales runs through Dec 25.")


def _unknown():
    return [{"sell_date": date(2026, 11, 20), "shares": 10.0, "loss": None,
             "kind": "unknown_cost"}]


def _loss_and_unknown():
    return _sales_one() + [{"sell_date": date(2026, 11, 22), "shares": 5.0, "loss": None,
                            "kind": "unknown_cost"}]


def test_loss_plus_unknown_unmasked_text():
    t = wsn.note("AAA", _loss_and_unknown())
    assert t == (
        "⚠️ Wash sale: you sold AAA at a loss on Nov 20 (10 shares, −$250.00) "
        "(plus 5 shares sold Nov 22 whose result isn't recorded). "
        "Buying it defers up to $250.00 of that loss: " + _TAIL_T +
        " The window for the latest of these sales runs through Dec 22.")


def test_loss_plus_unknown_masked_text():
    t = wsn.note("AAA", _loss_and_unknown(), mask=True)
    assert t == (
        "⚠️ Wash sale: you sold AAA at a loss on Nov 20 (plus a sale on Nov 22 whose "
        "result isn't recorded). Buying it defers some or all of that loss: " + _TAIL_T +
        " The window for the latest of these sales runs through Dec 22.")
    assert "$" not in t and not re.search(r"\d+ shares?", t)


def test_unknown_cost_variant_has_no_dollar_figures():
    t = wsn.note("AAA", _unknown())
    assert "$" not in t and "at a loss" not in t
    assert t == (
        "⚠️ Wash sale: you sold AAA on Nov 20 (10 shares), but the sale price or the cost "
        "isn't recorded, so the app can't tell if it was a loss. If it was, buying it "
        "defers that loss: " + _TAIL_T + " The wash-sale window runs through Dec 20.")


def test_unknown_cost_variant_masked_drops_share_counts():
    t = wsn.note("AAA", _unknown(), mask=True)
    assert "$" not in t and not re.search(r"\d+ shares?", t)
    assert t == (
        "⚠️ Wash sale: you sold AAA on Nov 20, but the sale price or the cost "
        "isn't recorded, so the app can't tell if it was a loss. If it was, buying it "
        "defers that loss: " + _TAIL_T + " The wash-sale window runs through Dec 20.")


@pytest.mark.parametrize("sales,mask", [
    (_sales_one(), False), (_sales_one(), True), (_unknown(), False), (_unknown(), True),
    (_loss_and_unknown(), False), (_loss_and_unknown(), True),
    (_sales_two(), False), (_sales_two(), True)])
def test_plain_text_has_no_bold_marker(sales, mask):
    assert "**" not in wsn.note("AAA", sales, mask=mask)


def test_markdown_sink_escape_leaves_no_bare_dollar_pair():
    t = wsn.note("AAA", _sales_one())
    assert t.count("$") == 2                    # two amounts: the caller must escape both
    esc = wsn.markdown_safe(t)
    assert not re.search(r"(?<!\\)\$", esc)     # every $ is backslash-escaped
    assert esc.replace("\\$", "$") == t


# ── end to end from a journal ───────────────────────────────────────────────

def test_end_to_end_note_from_a_journal():
    df = _loss_journal(date(2026, 11, 20))
    t = wsn.note("AAA", wsn.loss_sales(df, "AAA", date(2026, 12, 2), today=_TODAY))
    assert "AAA at a loss on Nov 20 (10 shares, −$200.00)" in t


def test_notes_for_tickers_none_trades_gives_none():
    assert wsn.notes_for_tickers(None, ["AAA"], date(2026, 12, 2), today=_TODAY) is None


def test_notes_for_tickers_only_names_with_a_note():
    df = _loss_journal(date(2026, 11, 20))
    out = wsn.notes_for_tickers(df, ["AAA", "BBB", "", None], date(2026, 12, 2), today=_TODAY)
    assert set(out) == {"AAA"} and "Wash sale" in out["AAA"]


def test_notes_for_tickers_clean_book_is_empty_dict_not_none():
    df = _loss_journal(date(2026, 6, 1))
    assert wsn.notes_for_tickers(df, ["AAA"], date(2026, 12, 2), today=_TODAY) == {}


# ── module hygiene ──────────────────────────────────────────────────────────

def test_module_imports_no_streamlit_db_or_network():
    import inspect
    tree = ast.parse(inspect.getsource(wsn))
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mods.add((n.module or "").split(".")[0] if n.level == 0 else "")
            if n.module == "stock_analyzer":
                mods |= {a.name for a in n.names}
            elif n.module and n.module.startswith("stock_analyzer."):
                mods.add(n.module.split(".")[1])
    assert not mods & {"streamlit", "requests", "yfinance", "db", "providers", "orchestrator"}


def test_module_uses_the_constant_not_a_literal():
    import inspect
    src = inspect.getsource(wsn)
    assert "TAX_WASH_SALE_DAYS" in src
    assert not re.search(r"days\s*=\s*30\b", src)


# ── email sinks: byte-identical on None, escaped when given ─────────────────

_SIZING = {"entry_lo": 99.0, "entry_hi": 101.0, "shares": 10, "total_cost": 1000.0,
           "stop": 94.0, "stop_pct": 6.0, "port_pct": 2.0}
_PICK = {"ticker": "AAA", "composite_score": 75.0, "score": 80.0, "price": 100.0,
         "sector": "Tech", "conviction": "High", "day_change": 1.0, "thesis": "t",
         "composite_label": "Buy", "asset_type": "stock", "sizing": _SIZING,
         "entry_rr": {"state": "ok", "rr": 2.5},      # B4 C1: clears the bar, no R:R line
         "xref": {"verdict": "go", "verdict_reconciled": {"verdict": "go"}}}
_OTHER = dict(_PICK, ticker="CCC", composite_score=70.0)
_ENTRY = {"ticker": "WLB", "score": 70.0, "price": 100.0, "rr": 2.5, "stop": 94.0,
          "entry_lo": 99.0, "entry_hi": 101.0, "summary": "s", "sizing": _SIZING,
          "economics": {}, "net_capital": 10000.0, "capital_basis": "levered"}
_T = "2026-01-15 08:00:00"
_NASTY = "⚠️ Wash sale: <script>alert(1)</script> & 'q' $5 and $6"


def test_daily_action_email_byte_identical_with_none():
    base = notify.render_daily_action_email(_PICK, [], [_OTHER], _T)
    assert notify.render_daily_action_email(_PICK, [], [_OTHER], _T, wash_notes=None) == base
    assert "Wash sale" not in base[1]


def test_intraday_email_byte_identical_with_none():
    e = [dict(_PICK, intraday_drop_pct=-2.0)]
    base = notify.render_intraday_entry_email(e, -0.5, _T)
    assert notify.render_intraday_entry_email(e, -0.5, _T, wash_notes=None) == base
    assert "Wash sale" not in base[1]


def test_watchlist_email_byte_identical_with_none():
    base = notify.render_watchlist_entries_email([_ENTRY], _T)
    assert notify.render_watchlist_entries_email([_ENTRY], _T, wash_notes=None) == base
    assert "Wash sale" not in base[1]


def test_empty_dict_is_also_byte_identical():
    base = notify.render_daily_action_email(_PICK, [], [], _T)
    assert notify.render_daily_action_email(_PICK, [], [], _T, wash_notes={}) == base


def test_daily_action_email_shows_the_note_escaped_for_top_and_other_picks():
    notes = {"AAA": _NASTY, "CCC": "⚠️ Wash sale: other"}
    _, html = notify.render_daily_action_email(_PICK, [], [_OTHER], _T, wash_notes=notes)
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; &#x27;q&#x27; $5 and $6" in html
    assert "<script>" not in html
    assert "⚠️ Wash sale: other" in html
    # a note for a name that isn't in the email is not rendered
    _, html2 = notify.render_daily_action_email(_PICK, [], [], _T, wash_notes={"ZZZ": "⚠️ Wash sale: z"})
    assert "Wash sale: z" not in html2


def test_intraday_email_shows_the_note_escaped():
    e = [dict(_PICK, intraday_drop_pct=-2.0)]
    _, html = notify.render_intraday_entry_email(e, -0.5, _T, wash_notes={"AAA": _NASTY})
    assert "&lt;script&gt;" in html and "<script>" not in html and "Wash sale" in html


def test_watchlist_email_shows_the_note_escaped():
    _, html = notify.render_watchlist_entries_email([_ENTRY], _T, wash_notes={"WLB": _NASTY})
    assert "&lt;script&gt;" in html and "<script>" not in html and "Wash sale" in html


def test_email_note_lookup_is_case_insensitive_on_ticker():
    _, html = notify.render_watchlist_entries_email(
        [_ENTRY], _T, wash_notes={"wlb": "⚠️ Wash sale: lower"})
    assert "Wash sale: lower" in html


# ── cron side ───────────────────────────────────────────────────────────────

def test_cron_helper_none_trades_gives_no_notes_and_no_failure(monkeypatch):
    import cron_runner
    monkeypatch.setattr(cron_runner.db, "load_trades_or_none", lambda: None)
    assert cron_runner._wash_notes_for_email(["AAA"], _et(2026, 12, 2)) is None


def test_cron_helper_exception_degrades_to_none_and_logs_one_line(monkeypatch):
    import cron_runner
    lines = []
    monkeypatch.setattr(cron_runner, "_log", lambda m: lines.append(m))

    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(cron_runner.db, "load_trades_or_none", boom)
    assert cron_runner._wash_notes_for_email(["AAA"], _et(2026, 12, 2)) is None
    assert len(lines) == 1 and "wash" in lines[0].lower()


def test_cron_helper_builds_notes_with_the_effective_buy_date(monkeypatch):
    import cron_runner
    df = _loss_journal(date(2026, 11, 9))       # a Monday sale
    monkeypatch.setattr(cron_runner.db, "load_trades_or_none", lambda: df)
    monkeypatch.setattr(wsn, "today_et", lambda: date(2026, 12, 5))
    # Saturday 12-05 -> buy dated Monday 12-07, exactly day 28: still in the window
    out = cron_runner._wash_notes_for_email(["AAA", "BBB"], _et(2026, 12, 5))
    assert set(out) == {"AAA"}


def test_cron_helper_empty_tickers_skips_the_read(monkeypatch):
    import cron_runner

    def boom():
        raise AssertionError("must not read trades for no tickers")

    monkeypatch.setattr(cron_runner.db, "load_trades_or_none", boom)
    assert cron_runner._wash_notes_for_email([], _et(2026, 12, 2)) is None


def test_every_cron_email_call_site_can_pass_wash_notes():
    """AST pin: the two render calls in cron_runner forward `wash_notes` (directly or
    through the optional-kwargs dict that only carries it when there is a note). Since 1c
    (one morning email) the scan lane reads them ONCE for the pick, the others and the
    Watchlist cards, so: def + the one-email call + the intraday call."""
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1].joinpath("cron_runner.py").read_text(encoding="utf-8")
    assert src.count("_wash_notes_for_email(") == 3        # def + scan (one call) + intraday
    assert src.count('"wash_notes"') >= 2


# ── Journal confirm: the trade's own ET date ────────────────────────────────

def test_trade_date_et_reads_the_trades_own_et_date():
    # aware: 2026-03-11 02:00 UTC is still Mar 10 in New York
    assert wsn.trade_date_et("2026-03-11T02:00:00+00:00") == date(2026, 3, 10)
    assert wsn.trade_date_et("2026-03-10T15:00:00-04:00") == date(2026, 3, 10)
    assert wsn.trade_date_et(date(2026, 3, 10)) == date(2026, 3, 10)


def test_trade_date_et_reads_a_naive_timestamp_as_utc():
    # like the ledger and budget_view._et_date_of: naive = UTC, then to ET
    assert wsn.trade_date_et("2026-03-10 22:00") == date(2026, 3, 10)   # 18:00 ET Mar 10
    assert wsn.trade_date_et("2026-03-11 02:30") == date(2026, 3, 10)   # 22:30 ET Mar 10
    assert wsn.trade_date_et(pd.Timestamp("2026-03-11 02:30")) == date(2026, 3, 10)
    assert wsn.trade_date_et("2026-03-11 05:00") == date(2026, 3, 11)   # 01:00 ET Mar 11


def test_trade_date_et_unreadable_is_none():
    for bad in (None, "", "not a date", float("nan")):
        assert wsn.trade_date_et(bad) is None


# ── app wiring pins (no test imports app.py) ────────────────────────────────

_APP_PATH = __import__('pathlib').Path(__file__).resolve().parents[1] / 'app.py'


def _app_source():
    import pathlib
    return pathlib.Path(__file__).resolve().parents[1].joinpath("app.py").read_text(encoding="utf-8")


def test_app_calls_the_note_on_every_buy_surface_and_not_on_signals():
    src = _app_source()
    calls = _calls_with_parents(src, "_wash_note_caption")
    firsts = sorted(source_segment(src, c.args[0]) for c in calls)
    # Grow Today picks, Grow Today adds, Watchlist ENTER_NOW, Analysis, Journal confirm
    assert firsts == sorted(['_gp.get("ticker")', '_ga.get("ticker")', "_ticker", "ticker",
                             "_pb_ticker"])
    # the Journal confirm passes the trade's OWN date, not effective_buy_date
    assert "wash_sale_note.trade_date_et(_pending_buy.get(\"traded_at\"))" in src


def test_app_helper_reads_the_strict_journal_and_the_hide_values_flag():
    src = _app_source()
    start = src.index("def _wash_note_caption(")
    body = src[start:src.index("\ndef ", start + 10)]
    assert "_budget_strict_trades()" in body          # strict read: None -> no note
    assert "wash_sale_note.effective_buy_date(_now_et())" in body
    assert '"_privacy"' in body                        # Hide values mask
    assert "wash_sale_note.markdown_safe(" in body     # $ escaped at the markdown sink


# ── lot_kind (the per-lot rule A2-4 imports) ────────────────────────────────

@pytest.mark.parametrize("row,kind", [
    ({"gain": -5.0, "proceeds": 95.0}, "loss"),
    ({"gain": 5.0, "proceeds": 105.0}, "gain"),
    ({"gain": 0.0, "proceeds": 100.0}, "gain"),
    ({"gain": None, "proceeds": 100.0}, "unknown_cost"),
    ({"gain": float("nan"), "proceeds": 100.0}, "unknown_cost"),
    ({"gain": -100.0, "proceeds": 0.0}, "unknown_cost"),      # priceless SELL read as proceeds 0
    ({"gain": -100.0, "proceeds": None}, "unknown_cost"),
    ({"gain": -100.0}, "unknown_cost"),
    ({}, "unknown_cost"),
])
def test_lot_kind(row, kind):
    assert wsn.lot_kind(row) == kind


def test_loss_sales_uses_lot_kind(monkeypatch):
    seen = []
    real = wsn.lot_kind
    monkeypatch.setattr(wsn, "lot_kind", lambda r: seen.append(r) or real(r))
    wsn.loss_sales(_loss_journal(date(2026, 6, 1)), "AAA", date(2026, 6, 10), today=_TODAY)
    assert seen


def test_loss_sales_finds_lots_whatever_the_journal_ticker_whitespace_and_case():
    # a padded / lower-case journal ticker must not hide the loss lot (same normalisation as
    # the A2-4 readout); mixed spellings of one name replay as ONE FIFO ledger.
    base = _loss_journal(date(2026, 6, 1))
    want = wsn.loss_sales(base, "AAA", date(2026, 6, 10), today=_TODAY)
    assert len(want) == 1
    for raw in (" AAA", "aaa ", " Aaa"):
        df = base.copy()
        df["ticker"] = raw
        assert wsn.loss_sales(df, "AAA", date(2026, 6, 10), today=_TODAY) == want
    mixed = base.copy()
    mixed["ticker"] = [" AAA", "AAA"]
    assert wsn.loss_sales(mixed, "aaa", date(2026, 6, 10), today=_TODAY) == want


# ── time-context matrix ─────────────────────────────────────────────────────

def test_after_the_close_on_a_trading_day_dates_the_buy_today():
    # pinned: an after-hours visit dates the buy today, so a sale exactly 30 days back
    # still warns (over-warning, by design).
    assert wsn.effective_buy_date(_et(2026, 12, 2, 17, 30)) == date(2026, 12, 2)
    sale = date(2026, 12, 2) - timedelta(days=30)
    assert len(wsn.loss_sales(_loss_journal(sale), "AAA",
                              wsn.effective_buy_date(_et(2026, 12, 2, 17, 30)),
                              today=_TODAY)) == 1


def test_dst_change_day_clocks_date_the_buy_monday():
    # US clocks fell back at 06:00 UTC on Sun 2026-11-01
    for h, mi, d in [(3, 30, 1), (4, 30, 1), (5, 30, 1), (12, 0, 1), (23, 0, 1), (14, 0, 2)]:
        aware = pytz.utc.localize(datetime(2026, 11, d, h, mi))
        want = date(2026, 11, 2)
        # 03:30Z 11-01 is Sat 23:30 EDT: the Saturday also rolls to Monday
        assert wsn.effective_buy_date(aware) == want, aware
    assert wsn.effective_buy_date(pytz.utc.localize(datetime(2026, 11, 3, 1, 0))) == date(2026, 11, 2)


@pytest.mark.parametrize("hhmmss_utc,real_day", [
    ("15:00:00", date(2026, 6, 1)),          # mid-day: back-dated to the real day
    ("03:30:00", date(2026, 5, 31)),         # 23:30 ET on May 31, stored as Jun 1 UTC
])
def test_a_sale_logged_a_day_late_counts_on_its_own_et_date(hhmmss_utc, real_day):
    # traded_at stored on the real trading day; day 30 is in, day 31 is out
    df = _df([
        _row(1, "AAA", "BUY", 10, 100.0, date(2026, 1, 5)),
        _row(2, "AAA", "SELL", 10, 80.0, date(2026, 6, 1), hhmmss_utc=hhmmss_utc),
    ])
    out = wsn.loss_sales(df, "AAA", real_day + timedelta(days=30), today=_TODAY)
    assert [s["sell_date"] for s in out] == [real_day]
    assert wsn.loss_sales(df, "AAA", real_day + timedelta(days=31), today=_TODAY) == []


# ── Analysis guard and Journal confirm wiring ───────────────────────────────

def _calls_with_parents(src, name):
    tree = parse_file_cached(_APP_PATH)
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            child._parent = parent
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == name:
            out.append(n)
    return out


def _enclosing_if_tests(src, node):
    tests = []
    cur = node
    while hasattr(cur, "_parent"):
        cur = cur._parent
        if isinstance(cur, ast.If):
            tests.append(source_segment(src, cur.test) or "")
    return tests


def test_analysis_note_sits_under_the_offer_size_guard():
    src = _app_source()
    calls = [c for c in _calls_with_parents(src, "_wash_note_caption")
             if c.args and isinstance(c.args[0], ast.Name) and c.args[0].id == "ticker"]
    assert len(calls) == 1
    tests = _enclosing_if_tests(src, calls[0])
    assert tests[0].count("offer_size") == 1 and "_da_entry" in tests[0]
    assert "_stop_breached" in tests[0] and "_under_reduce" in tests[0]
    assert "_da_held_back" not in tests[0]


def test_only_the_journal_confirm_reports_an_unavailable_check_and_falls_back_to_today():
    src = _app_source()
    calls = _calls_with_parents(src, "_wash_note_caption")
    flagged = [c for c in calls if any(k.arg == "report_unavailable" for k in c.keywords)]
    assert len(flagged) == 1
    c = flagged[0]
    assert c.args[0].id == "_pb_ticker"
    assert [k.value.value for k in c.keywords if k.arg == "report_unavailable"] == [True]
    seg = source_segment(src, c)
    assert "_today_et()" in seg and "trade_date_et(" in seg      # N3: today, not the next session


def test_unavailable_caption_text_is_in_the_helper():
    src = _app_source()
    start = src.index("def _wash_note_caption(")
    body = src[start:src.index("\ndef ", start + 10)]
    assert "Wash-sale check couldn't run (the trade journal couldn't be read)." in body
    assert "report_unavailable" in body

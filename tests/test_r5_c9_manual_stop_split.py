"""R5 C9a + C9b (ManualStopSplit, read side): a manual stop set before a stock split is
read in today's share prices on every surface, with a visible line; a failed split read
is `unchecked` (the stop is used as saved and a warning shows), never shown as clean.
Spec: docs/plans/r5-c9-manual-stop-split.md (section 2 "Read side", section 3 matrix).
"""
import copy
import inspect
import re
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import manual_stop_split as m
from stock_analyzer import split_detector as sd

_ROOT = Path(__file__).resolve().parent.parent
_APP = (_ROOT / "app.py").read_text(encoding="utf-8")
ET = "America/New_York"


def _splits(*pairs):
    """A Yahoo-shaped Series: tz-aware midnight ET index, ratio values."""
    return pd.Series([r for _d, r in pairs],
                     index=pd.DatetimeIndex([pd.Timestamp(d, tz=ET) for d, _r in pairs]))


def _row(price=100.0, set_at="2026-12-01T15:00:00+00:00", **extra):
    return {"stop_price": price, "set_at": set_at, "note": "", "source_action": "", **extra}


def _one(row, splits, today):
    r = m.screen({"AAA": row}, {"AAA": splits}, today)
    return r


# ── the time-context matrix (section 3) ─────────────────────────────────────

def test_set_friday_ex_date_monday_is_adjusted_on_monday():
    # Fri 2026-12-04 15:00 ET (20:00Z); the 2:1 ex-date is Mon 12-07
    r = _one(_row(100.0, "2026-12-04T20:00:00+00:00"), _splits(("2026-12-07", 2.0)),
             date(2026, 12, 7))
    assert r["stops"]["AAA"]["stop_price"] == 50.0
    assert [a["ticker"] for a in r["adjusted"]] == ["AAA"] and r["unchecked"] == []


def test_before_the_ex_date_nothing_is_adjusted_yet():
    r = _one(_row(100.0, "2026-12-04T20:00:00+00:00"), _splits(("2026-12-07", 2.0)),
             date(2026, 12, 4))
    assert r["stops"]["AAA"]["stop_price"] == 100.0 and r["adjusted"] == []


def test_ex_date_the_day_after_a_holiday_stop_set_on_the_holiday_is_counted():
    # Thanksgiving Thu 2026-11-26 noon ET (17:00Z); ex-date Fri 11-27
    r = _one(_row(100.0, "2026-11-26T17:00:00+00:00"), _splits(("2026-11-27", 2.0)),
             date(2026, 11, 27))
    assert r["stops"]["AAA"]["stop_price"] == 50.0


def test_stop_set_on_a_saturday_is_counted():
    r = _one(_row(100.0, "2026-12-05T15:00:00+00:00"), _splits(("2026-12-07", 2.0)),
             date(2026, 12, 8))
    assert r["stops"]["AAA"]["stop_price"] == 50.0


def test_set_the_evening_before_the_ex_date_with_the_utc_date_equal_to_it_is_counted():
    # Mon 12-07 23:30 ET = 12-08 04:30Z (UTC date is the ex-date D = 12-08)
    r = _one(_row(100.0, "2026-12-08T04:30:00+00:00"), _splits(("2026-12-08", 2.0)),
             date(2026, 12, 8))
    assert r["stops"]["AAA"]["stop_price"] == 50.0


def test_set_just_after_midnight_et_on_the_ex_date_is_not_counted():
    # 12-08 00:30 ET = 05:30Z: the stop is post-split
    r = _one(_row(100.0, "2026-12-08T05:30:00+00:00"), _splits(("2026-12-08", 2.0)),
             date(2026, 12, 8))
    assert r["stops"]["AAA"]["stop_price"] == 100.0 and r["adjusted"] == []


def test_stop_set_on_the_ex_date_itself_is_post_split():
    r = _one(_row(100.0, "2026-12-07T15:00:00+00:00"), _splits(("2026-12-07", 2.0)),
             date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 100.0


@pytest.mark.parametrize("set_at,ex,counted", [
    # DST starts Sun 2027-03-14 at 02:00 ET (07:00Z). 06:30Z is 01:30 EST (same ET day).
    ("2027-03-14T06:30:00+00:00", "2027-03-14", False),
    ("2027-03-14T06:30:00+00:00", "2027-03-15", True),
    # 03:30Z is 22:30 EST on the 13th: the 14th is after it
    ("2027-03-14T03:30:00+00:00", "2027-03-14", True),
    # DST ends Sun 2026-11-01 at 02:00 EDT. 04:30Z is 00:30 EDT on the 1st
    ("2026-11-01T04:30:00+00:00", "2026-11-01", False),
    # 03:30Z is 23:30 EDT on Oct 31: the 1st is after it
    ("2026-11-01T03:30:00+00:00", "2026-11-01", True),
    # after the fall-back hour: 06:30Z is 01:30 EST on the 1st
    ("2026-11-01T06:30:00+00:00", "2026-11-01", False),
])
def test_set_at_is_read_in_et_through_the_dst_changes(set_at, ex, counted):
    ex_d = date.fromisoformat(ex)
    r = _one(_row(100.0, set_at), _splits((ex, 2.0)), ex_d)
    assert (r["stops"]["AAA"]["stop_price"] == 50.0) is counted


def test_a_naive_set_at_reads_as_utc():
    # naive 2026-12-08 04:30 = 04:30Z = 23:30 ET on 12-07
    r = _one(_row(100.0, "2026-12-08 04:30:00"), _splits(("2026-12-08", 2.0)), date(2026, 12, 8))
    assert r["stops"]["AAA"]["stop_price"] == 50.0


def test_a_split_dated_after_today_is_ignored():
    r = _one(_row(100.0), _splits(("2026-12-10", 2.0)), date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 100.0 and r["adjusted"] == [] and r["unchecked"] == []


def test_a_split_before_the_stop_was_set_is_ignored():
    r = _one(_row(100.0, "2026-12-05T15:00:00+00:00"), _splits(("2026-11-20", 2.0)),
             date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 100.0


def test_split_adjusted_through_on_or_after_the_set_date_moves_the_base():
    row = _row(50.0, "2026-12-01T15:00:00+00:00", split_adjusted_through="2026-12-07")
    # the 12-07 split is already in the saved price; a later one still counts
    assert m.base_date(row) == date(2026, 12, 7)
    r = _one(row, _splits(("2026-12-07", 2.0)), date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 50.0 and r["adjusted"] == []
    r = _one(row, _splits(("2026-12-07", 2.0), ("2026-12-08", 2.0)), date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 25.0


def test_split_adjusted_through_before_the_set_date_is_ignored_and_malformed_is_none():
    assert m.base_date(_row(1.0, "2026-12-05T15:00:00+00:00",
                            split_adjusted_through="2026-12-01")) == date(2026, 12, 5)
    for bad in (None, "", "garbage", 12, float("nan")):
        assert m.base_date(_row(1.0, "2026-12-05T15:00:00+00:00",
                                split_adjusted_through=bad)) == date(2026, 12, 5)
    assert m.base_date(_row(1.0, "2026-12-05T15:00:00+00:00",
                            split_adjusted_through=date(2026, 12, 6))) == date(2026, 12, 6)


# ── the arithmetic ───────────────────────────────────────────────────────────

def test_two_splits_after_the_stop_divide_by_both():
    r = _one(_row(120.0, "2026-12-01T15:00:00+00:00"),
             _splits(("2026-12-03", 2.0), ("2026-12-07", 3.0)), date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 20.0
    a = r["adjusted"][0]
    assert a["n_splits"] == 2 and a["ratio"] == 6.0 and a["ex_date"] == date(2026, 12, 7)


def test_stop_set_between_two_splits_is_divided_by_the_later_only():
    r = _one(_row(120.0, "2026-12-05T15:00:00+00:00"),
             _splits(("2026-12-03", 2.0), ("2026-12-07", 3.0)), date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 40.0 and r["adjusted"][0]["n_splits"] == 1


def test_a_reverse_split_multiplies():
    r = _one(_row(5.0), _splits(("2026-12-03", 0.1)), date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 50.0
    assert r["adjusted"][0]["ratio_str"] == "1:10"


def test_a_three_for_two_split_floors_to_the_cent():
    r = _one(_row(100.0), _splits(("2026-12-03", 1.5)), date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 66.66     # 66.666... floored, not 66.67
    assert r["adjusted"][0]["ratio_str"] == "3:2"


def test_float_noise_does_not_lose_a_cent():
    # 10 / 0.1 is 100.00000000000001 or 99.99999999999999 depending on the path
    r = _one(_row(10.0), _splits(("2026-12-03", 0.1)), date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 100.0
    r = _one(_row(0.3), _splits(("2026-12-03", 3.0)), date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 0.1


@pytest.mark.parametrize("price", [0.37, 1.0, 12.34, 99.99, 250.0, 1234.56])
@pytest.mark.parametrize("ratio", [1.5, 2.0, 3.0, 4.0, 10.0, 20.0])
def test_forward_split_reads_below_saved_and_never_above_saved_over_ratio(price, ratio):
    r = _one(_row(price), _splits(("2026-12-03", ratio)), date(2026, 12, 9))
    out = r["stops"]["AAA"]["stop_price"]
    if r["unchecked"]:      # a stop that would fall under one cent is unchecked, as saved
        assert out == price
        return
    assert out < price
    assert out <= price / ratio + 1e-9
    assert out > price / ratio - 0.0100001      # floored to the cent, never more


def test_an_adjusted_row_keeps_its_other_keys_and_adds_the_audit_keys():
    r = _one(_row(100.0, note="n", source_action="s"), _splits(("2026-12-03", 2.0)),
             date(2026, 12, 9))
    row = r["stops"]["AAA"]
    assert row["note"] == "n" and row["source_action"] == "s" and row["set_at"]
    assert row["split_read_from"] == 100.0 and row["split_ratio"] == 2.0
    assert "split_adjusted_from" not in row     # the DB audit column keeps its own name
    assert row["split_ex_date"] == date(2026, 12, 3)


def test_the_input_dict_is_never_mutated():
    stops = {"AAA": _row(100.0), "BBB": _row(50.0)}
    snap = copy.deepcopy(stops)
    r = m.screen(stops, {"AAA": _splits(("2026-12-03", 2.0)), "BBB": None}, date(2026, 12, 9))
    assert stops == snap
    assert r["stops"] is not stops and r["stops"]["AAA"] is not stops["AAA"]
    assert r["stops"]["BBB"] is not stops["BBB"] and r["stops"]["BBB"] == stops["BBB"]


# ── three-state: None / {} / unchecked ───────────────────────────────────────

def test_none_in_none_out_and_empty_in_empty_out():
    r = m.screen(None, {}, date(2026, 12, 9))
    assert r["stops"] is None and r["adjusted"] == [] and r["unchecked"] == []
    r = m.screen({}, {}, date(2026, 12, 9))
    assert r["stops"] == {} and r["adjusted"] == [] and r["unchecked"] == []
    assert m.screen_with_fetcher(None, lambda *_a: 1 / 0, date(2026, 12, 9))["stops"] is None


def test_a_failed_split_read_is_unchecked_and_the_stop_is_used_as_saved():
    r = m.screen({"AAA": _row(100.0)}, {"AAA": None}, date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 100.0
    assert r["adjusted"] == [] and [u["ticker"] for u in r["unchecked"]] == ["AAA"]
    assert r["unchecked"][0]["saved"] == 100.0 and r["unchecked"][0]["reason"] == m.WHY_READ


def test_a_ticker_not_fetched_is_unchecked_too():
    r = m.screen({"AAA": _row(100.0)}, {}, date(2026, 12, 9))
    assert [u["ticker"] for u in r["unchecked"]] == ["AAA"]
    r = m.screen({"AAA": _row(100.0)}, None, date(2026, 12, 9))
    assert [u["ticker"] for u in r["unchecked"]] == ["AAA"]


def test_an_empty_series_is_read_no_splits_not_unchecked():
    r = m.screen({"AAA": _row(100.0)}, {"AAA": pd.Series(dtype=float)}, date(2026, 12, 9))
    assert r["unchecked"] == [] and r["adjusted"] == []


@pytest.mark.parametrize("set_at", [None, "", "not a date", float("nan")])
def test_an_unreadable_set_at_is_unchecked(set_at):
    r = m.screen({"AAA": _row(100.0, set_at)}, {"AAA": _splits(("2026-12-03", 2.0))},
                 date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 100.0
    assert r["unchecked"][0]["reason"] == m.WHY_SET_AT


def test_an_undatable_split_puts_the_row_in_unchecked_not_guessed():
    s = pd.Series([2.0], index=pd.Index(["not-a-date"]))
    r = m.screen({"AAA": _row(100.0)}, {"AAA": s}, date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 100.0
    assert r["unchecked"][0]["reason"] == m.WHY_DATE and r["adjusted"] == []


@pytest.mark.parametrize("bad", [0.0, -2.0, float("nan"), float("inf")])
def test_an_unreadable_split_ratio_is_unchecked(bad):
    r = m.screen({"AAA": _row(100.0)}, {"AAA": _splits(("2026-12-03", bad))}, date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 100.0
    assert r["unchecked"][0]["reason"] == m.WHY_RATIO


def test_a_stop_that_would_fall_under_a_cent_is_unchecked_as_saved():
    r = m.screen({"AAA": _row(0.05)}, {"AAA": _splits(("2026-12-03", 10.0))}, date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 0.05
    assert r["unchecked"][0]["reason"] == m.WHY_PRICE


def test_one_tickers_fetcher_raising_marks_only_that_ticker_unchecked():
    calls = []

    def fetcher(t, since):
        calls.append((t, since))
        if t == "BBB":
            raise RuntimeError("yahoo down")
        return _splits(("2026-12-03", 2.0))

    stops = {"AAA": _row(100.0), "BBB": _row(80.0), "CCC": _row(60.0, None)}
    r = m.screen_with_fetcher(stops, fetcher, date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 50.0
    assert r["stops"]["BBB"]["stop_price"] == 80.0
    assert sorted(u["ticker"] for u in r["unchecked"]) == ["BBB", "CCC"]
    assert [a["ticker"] for a in r["adjusted"]] == ["AAA"]
    # only tickers with a readable set_at are fetched, with `since` = their base date
    assert sorted(calls) == [("AAA", date(2026, 12, 1)), ("BBB", date(2026, 12, 1))]


def test_a_fetcher_returning_a_non_series_is_unchecked():
    r = m.screen_with_fetcher({"AAA": _row(100.0)}, lambda t, s: [2.0], date(2026, 12, 9))
    assert [u["ticker"] for u in r["unchecked"]] == ["AAA"]


def test_screen_never_raises_on_garbage():
    for stops in ({"AAA": "junk"}, {"AAA": None}, {"AAA": {"stop_price": "x"}}, {1: {}}, 5):
        m.screen(stops, {"AAA": _splits(("2026-12-03", 2.0))}, date(2026, 12, 9))
        m.screen_with_fetcher(stops, lambda t, s: 1 / 0, date(2026, 12, 9))
    assert m.screen({"AAA": _row(100.0)}, {"AAA": _splits(("2026-12-03", 2.0))}, None)[
        "unchecked"][0]["ticker"] == "AAA"


# ── wording ──────────────────────────────────────────────────────────────────

def test_the_adjusted_wording_markdown_and_plain():
    r = _one(_row(101.0), _splits(("2026-12-03", 2.0)), date(2026, 12, 9))
    a = r["adjusted"][0]
    assert m.home_markdown(a) == (
        "**AAA**: your manual stop of \\$101.00 was set before the 2:1 split on Dec 3; "
        "it is read as \\$50.50 in today's share prices.")
    plain = m.plain_line(a)
    assert plain == ("AAA: your manual stop of $101.00 was set before the 2:1 split on Dec 3; "
                     "it is read as $50.50 in today's share prices.")
    assert "\\" not in plain and "*" not in plain
    assert m.unchecked_line(a) == ""


def test_the_adjusted_wording_for_two_splits():
    r = _one(_row(120.0), _splits(("2026-12-03", 2.0), ("2026-12-07", 3.0)), date(2026, 12, 9))
    assert m.plain_line(r["adjusted"][0]) == (
        "AAA: your manual stop of $120.00 was set before 2 stock splits (a combined 6:1, the "
        "latest on Dec 7); it is read as $20.00 in today's share prices.")


def test_the_unchecked_wording_markdown_and_plain():
    u = m.screen({"AAA": _row(101.0)}, {"AAA": None}, date(2026, 12, 9))["unchecked"][0]
    assert m.unchecked_line(u) == (
        "AAA: your manual stop couldn't be checked for a stock split (the split data didn't "
        "load), so it is used as saved ($101.00); if this stock split after you set it, the "
        "stop may be wrong.")
    md = m.home_markdown(u)
    assert md.startswith("**AAA**:") and "\\$101.00" in md and "\\\\$" not in md
    assert "\\" not in m.unchecked_line(u) and m.plain_line(u) == ""


def test_text_builders_return_empty_for_other_rows():
    for fn in (m.home_markdown, m.plain_line, m.unchecked_line):
        assert fn(None) == "" and fn({}) == "" and fn("x") == ""
    assert m.write_values({"status": "unchecked"}) is None and m.write_values(None) is None


def test_write_values_carries_what_the_compare_and_set_needs():
    a = _one(_row(101.0), _splits(("2026-12-03", 2.0)), date(2026, 12, 9))["adjusted"][0]
    assert m.write_values(a) == {"ticker": "AAA", "expected_price": 101.0,
                                 "new_price": 50.5, "adjusted_through": date(2026, 12, 3)}


# ── split_detector additions ─────────────────────────────────────────────────

@pytest.mark.parametrize("ratio,label", [
    (5.0, "5:1"), (2.0, "2:1"), (10.0, "10:1"), (0.1, "1:10"), (0.5, "1:2"),
    (1.5, "3:2"), (0.4, "2:5"), (2.0000001, "2:1"), (4 / 3, "4:3"), (0.0666667, "1:15"),
])
def test_ratio_label_is_exact_for_non_integer_ratios(ratio, label):
    assert sd.ratio_label(ratio) == label


def test_ratio_label_survives_garbage():
    for bad in (0, -1.0, float("nan"), float("inf"), None, "x"):
        assert isinstance(sd.ratio_label(bad), str)


def test_the_detector_dict_uses_the_exact_label():
    s = _splits(("2026-12-03", 1.5))
    adj = sd.detect_split_adjustment("AAA", 10, 200.0, 120.0, splits=s)
    assert adj is not None and adj["ratio_str"] == "3:2"


def test_fetch_splits_or_none_is_three_state(monkeypatch):
    from stock_analyzer.providers import yfinance_provider as yp

    def boom(fn, *a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(yp, "_retry", boom)
    assert sd.fetch_splits_or_none("AAA") is None
    monkeypatch.setattr(yp, "_retry", lambda fn, *a, **k: None)
    assert sd.fetch_splits_or_none("AAA") is None
    monkeypatch.setattr(yp, "_retry", lambda fn, *a, **k: pd.Series(dtype=float))
    out = sd.fetch_splits_or_none("AAA")
    assert isinstance(out, pd.Series) and out.empty
    s = _splits(("2026-11-01", 2.0), ("2026-12-03", 3.0))
    monkeypatch.setattr(yp, "_retry", lambda fn, *a, **k: s)
    assert list(sd.fetch_splits_or_none("AAA", date(2026, 11, 15))) == [3.0]
    assert list(sd.fetch_splits_or_none("AAA")) == [2.0, 3.0]
    # fetch_splits keeps its old contract: an empty Series on failure
    monkeypatch.setattr(yp, "_retry", boom)
    assert sd.fetch_splits("AAA").empty


# ── headless: _build_context ─────────────────────────────────────────────────

TODAY = date(2026, 12, 9)
_BUNDLE = {"current_price": 100.0, "stop": 90.0, "sector": "Technology",
           "rec": {"icon": "G", "label": "Buy"}, "total": 70, "t_available": False,
           "t_bars": 3, "financials": {}}


def _unavail():
    from stock_analyzer import held_stop_wiring as hw
    r = hw.unavailable_result("AAA", "No stop could be built: only 3 completed bars (need 15).")
    return {**r, "bars": 3, "need": 15}


def _ctx(manual, fetcher):
    real = hae.build_portfolio_df
    holdings = pd.DataFrame({"Ticker": ["AAA"], "Shares": [10], "Avg Cost ($)": [50.0]})
    with patch.object(hae.db, "has_db", return_value=True), \
         patch.object(hae.db, "load_holdings_or_none", return_value=holdings), \
         patch.object(hae.db, "load_trades_or_none", return_value=pd.DataFrame({"ticker": ["AAA"]})), \
         patch.object(hae.db, "load_manual_stops_or_none", return_value=manual), \
         patch.object(hae.db, "load_held_stop_floors_or_none", return_value={}), \
         patch.object(hae.db, "load_held_stop_carry_or_none", return_value={}), \
         patch.object(hae, "fetch_risk_free_rate", return_value=0.045), \
         patch.object(hae, "fetch_spy", return_value=pd.DataFrame({"Close": [1.0, 2.0]})), \
         patch.object(hae, "_vix_read", return_value=(16.0, None)), \
         patch.object(hae, "load_bundle", return_value=dict(_BUNDLE)), \
         patch.object(hae, "_build_open_lots", return_value=[]), \
         patch.object(hae.exit_advisor, "material_add_window_days", return_value=None), \
         patch.object(hae._held_stop_wiring, "build_held_stops",
                      return_value={"AAA": _unavail()}), \
         patch.object(hae, "build_portfolio_df", side_effect=real) as bpd, \
         patch.object(hae, "compute_portfolio_risk_metrics", return_value={"beta": 1.1}), \
         patch.object(hae, "run_scenario", return_value={"port_impact_pct": -5.0}), \
         patch.object(hae, "assess_fragility", return_value={"severity": "elevated"}), \
         patch.object(hae.split_detector, "detect_split_adjustment", return_value=None), \
         patch.object(hae.split_detector, "fetch_splits_or_none", side_effect=fetcher) as fx:
        out = hae._build_context(TODAY)
    return out, bpd, fx


def test_headless_context_carries_the_adjusted_stop_into_the_frame_and_the_notes():
    manual = {"AAA": _row(80.0, "2026-12-01T15:00:00+00:00")}
    snap = copy.deepcopy(manual)
    ctx, bpd, fx = _ctx(manual, lambda t, since: _splits(("2026-12-03", 2.0)))
    assert ctx["ok"] is True and ctx["manual_stops_unreadable"] is False
    assert manual == snap
    assert bpd.call_args.kwargs["manual_stops"]["AAA"]["stop_price"] == 40.0
    assert float(ctx["port_df"].iloc[0]["Stop"]) == 40.0           # not 80: the false breach
    line = ("AAA: your manual stop of $80.00 was set before the 2:1 split on Dec 3; "
            "it is read as $40.00 in today's share prices.")
    assert ctx["manual_stop_split_lines"] == [line]
    assert line not in ctx["errors"]          # not printed twice (the email footer owns it)
    # the footer line that names the stop in force now reads the adjusted price too
    assert ctx["held_stop_notes"] == [
        "AAA: your manual stop $40.00 is in force (no automatic stop for 12 more sessions)."]
    fx.assert_called_once_with("AAA", date(2026, 12, 1))


def test_headless_context_a_failed_split_read_uses_the_saved_stop_and_says_so():
    ctx, bpd, _fx = _ctx({"AAA": _row(80.0, "2026-12-01T15:00:00+00:00")}, lambda t, s: None)
    assert ctx["ok"] is True
    assert float(ctx["port_df"].iloc[0]["Stop"]) == 80.0
    assert len(ctx["manual_stop_split_lines"]) == 1
    assert ("couldn't be checked for a stock split" in ctx["manual_stop_split_lines"][0]
            and "$80.00" in ctx["manual_stop_split_lines"][0])


def test_headless_context_a_raising_fetcher_never_raises_out():
    def boom(t, s):
        raise RuntimeError("yahoo down")
    ctx, _bpd, _fx = _ctx({"AAA": _row(80.0, "2026-12-01T15:00:00+00:00")}, boom)
    assert ctx["ok"] is True
    assert any("couldn't be checked for a stock split" in e
               for e in ctx["manual_stop_split_lines"])


def test_headless_context_no_manual_stops_or_unreadable_fetches_nothing():
    for manual in ({}, None):
        ctx, _bpd, fx = _ctx(manual, lambda t, s: 1 / 0)
        assert ctx["ok"] is True and ctx["manual_stops_unreadable"] is (manual is None)
        fx.assert_not_called()
        assert not any("stock split" in e for e in ctx["errors"])
        assert ctx["manual_stop_split_lines"] == []


def test_headless_the_screen_sits_between_the_load_and_the_notes_and_the_frame():
    src = inspect.getsource(hae._build_context)
    i_load = src.index("db.load_manual_stops_or_none()")
    i_screen = src.index("_manual_stop_split.screen_with_fetcher(")
    i_notes = src.index("_young_holding_stop.plain_notes(")
    i_frame = src.index("port_df = build_portfolio_df(")
    assert i_load < i_screen < i_notes < i_frame
    assert "split_detector.fetch_splits_or_none" in src


_LINES = [
    "AAA: your manual stop of $80.00 was set before the 2:1 split on Dec 3; "
    "it is read as $40.00 in today's share prices.",
    "BBB: your manual stop couldn't be checked for a stock split (the split data didn't "
    "load), so it is used as saved ($5.00); if this stock split after you set it, the "
    "stop may be wrong.",
]


def _pm(monkeypatch, alerts, **kw):
    from tests.test_protective_resend import _pm_payload, _run_pm
    return _run_pm(monkeypatch, _pm_payload(alerts, **kw))


def test_the_payload_carries_the_lines_and_a_ctx_without_the_key_reads_as_empty():
    ctx, _b, _f = _ctx({"AAA": _row(80.0, "2026-12-01T15:00:00+00:00")},
                       lambda t, since: _splits(("2026-12-03", 2.0)))
    p = hae.compute_protective_alerts(today=TODAY, ctx=ctx)
    assert p["manual_stop_split_lines"] == ctx["manual_stop_split_lines"] != []
    ctx.pop("manual_stop_split_lines")             # an older / hand-built ctx
    assert hae.compute_protective_alerts(today=TODAY, ctx=ctx)["manual_stop_split_lines"] == []


def test_the_email_footer_shows_the_adjusted_and_the_unchecked_line(monkeypatch):
    alert = {"kind": "stop_breach", "ticker": "AAPL", "shares": 10.0}
    rc, sent, _saved, renders, notified = _pm(monkeypatch, [alert],
                                              manual_stop_split_lines=list(_LINES))
    assert rc == 0 and notified == [] and len(sent) == 1
    footer = renders[0]["footer_lines"]
    assert _LINES[0] in footer and _LINES[1] in footer
    assert footer.count(_LINES[0]) == 1 and footer.count(_LINES[1]) == 1   # printed once
    assert renders[0]["footer_tickers"] is None


def test_the_lines_never_change_the_fingerprint_or_the_footer_items(monkeypatch):
    alert = {"kind": "stop_breach", "ticker": "AAPL", "shares": 10.0}
    _rc, _s0, saved0, r0, _n0 = _pm(monkeypatch, [alert])
    _rc, _s1, saved1, r1, _n1 = _pm(monkeypatch, [alert], manual_stop_split_lines=list(_LINES))
    assert saved0 == saved1                      # both alert-state rows identical
    assert r0[0]["footer_tickers"] == r1[0]["footer_tickers"]
    assert r1[0]["footer_lines"][:len(r0[0]["footer_lines"])] == r0[0]["footer_lines"]
    assert r1[0]["footer_lines"][len(r0[0]["footer_lines"]):] == _LINES


def test_the_lines_alone_never_send_an_email_or_turn_the_lane_red(monkeypatch):
    rc, sent, saved, renders, notified = _pm(monkeypatch, [],
                                             manual_stop_split_lines=list(_LINES))
    assert rc == 0 and sent == [] and renders == [] and notified == []
    _rc, _s, saved_without, _r, _n = _pm(monkeypatch, [])
    assert saved == saved_without


def test_a_payload_without_the_key_reads_as_no_lines(monkeypatch):
    alert = {"kind": "stop_breach", "ticker": "AAPL", "shares": 10.0}
    rc, sent, _saved, renders, notified = _pm(monkeypatch, [alert])
    assert rc == 0 and notified == [] and len(sent) == 1
    assert not any("stock split" in str(x) for x in renders[0]["footer_lines"])


def test_the_cron_footer_is_footer_lines_only():
    src = (_ROOT / "cron_runner.py").read_text(encoding="utf-8")
    i = src.index('payload.get("manual_stop_split_lines", [])')
    assert src[i - 80:i].count("_footer_lines.extend") == 1
    assert src.count("manual_stop_split_lines") == 1        # the one footer use
    assert "_footer_items" not in src[i - 80:i + 120]


# ── NaT is unreadable, never a date ──────────────────────────────────────────

def test_nat_in_a_split_index_is_undatable_not_a_crash():
    s = pd.Series([2.0, 3.0], index=pd.DatetimeIndex([pd.NaT, pd.Timestamp("2026-12-03", tz=ET)]))
    assert sd._index_date(pd.NaT) is None
    kept = sd.splits_after(s, date(2026, 12, 1))     # used to raise TypeError on NaT > date
    assert len(kept) == 2                            # the undatable one is kept, as documented
    r = m.screen({"AAA": _row(100.0)}, {"AAA": s}, date(2026, 12, 9))
    assert r["stops"]["AAA"]["stop_price"] == 100.0
    assert r["unchecked"][0]["reason"] == m.WHY_DATE and r["adjusted"] == []


def test_nat_set_at_through_and_today_are_unreadable():
    s = _splits(("2026-12-03", 2.0))
    assert m.base_date(_row(1.0, pd.NaT)) is None
    r = m.screen({"AAA": _row(100.0, pd.NaT)}, {"AAA": s}, date(2026, 12, 9))
    assert r["unchecked"][0]["reason"] == m.WHY_SET_AT
    assert m.base_date(_row(1.0, "2026-12-05T15:00:00+00:00",
                            split_adjusted_through=pd.NaT)) == date(2026, 12, 5)
    r = m.screen({"AAA": _row(100.0)}, {"AAA": s}, pd.NaT)
    assert r["stops"]["AAA"]["stop_price"] == 100.0 and r["unchecked"][0]["ticker"] == "AAA"


def test_a_nat_ratio_is_unchecked():
    r = m.screen({"AAA": _row(100.0)}, {"AAA": _splits(("2026-12-03", float("nan")))},
                 date(2026, 12, 9))
    assert r["unchecked"][0]["reason"] == m.WHY_RATIO


# ── app.py wiring (both load sites, both ends) ───────────────────────────────

def _load_sites():
    return [mo.start() for mo in re.finditer(r"db\.load_manual_stops_or_none\(\)", _APP)]


def test_both_app_load_sites_screen_between_the_load_and_the_frame():
    sites = _load_sites()
    assert len(sites) == 2
    for i in sites:
        j = _APP.index("build_portfolio_df(", i)
        seg = _APP[i:j]
        assert "_screen_manual_stops_for_split(" in seg, seg
        assert seg.index("_screen_manual_stops_for_split(") > 0


def test_home_site_publishes_the_screened_view_and_keeps_the_none_state():
    i = _load_sites()[1]
    j = _APP.index("build_portfolio_df(", i)
    seg = _APP[i:j]
    assert seg.index("_screen_manual_stops_for_split(") < seg.index(
        'st.session_state["_manual_stops"] = None if _manual_stops_unreadable')
    # the screen is skipped on a failed read, so the published None is never replaced
    assert re.search(r"if not _manual_stops_unreadable:\s*\n\s*_ms_split_screen = "
                     r"_screen_manual_stops_for_split\(_manual_stops\)", seg)
    # the signature reads the same (screened) local
    assert "for _t, _v in (_manual_stops or {}).items()" in _APP


def test_post_trade_site_publishes_the_screened_view_only_on_a_successful_read():
    i = _load_sites()[0]
    j = _APP.index('st.session_state["_manual_stops"]      = _published_manual_stops', i)
    seg = _APP[i:j]
    assert "_published_manual_stops = manual_stops   # None = couldn't read (3-state)" in seg
    k = seg.index("else:")
    tail = seg[k:]
    assert "_screen_manual_stops_for_split(manual_stops)[\"stops\"]" in tail
    assert "_published_manual_stops = manual_stops" in tail
    assert seg.index("st.warning(MANUAL_STOPS_UNREADABLE_BANNER)") < k


def test_helper_is_defined_above_both_uses_and_the_cache_wrapper_raises_on_none():
    d = _APP.index("def _screen_manual_stops_for_split(")
    assert all(d < s for s in _load_sites())
    w = _APP.index("def _cached_manual_stop_splits(")
    assert _APP[w - 100:w].count("@st.cache_data") == 1
    body = _APP[w:_APP.index("def _manual_stop_split_fetch(", w)]
    assert "raise RuntimeError" in body and "_fetch_splits_or_none(" in body
    fetch = _APP[_APP.index("def _manual_stop_split_fetch("):d]
    assert "_today_et().isoformat()" in fetch and "date.today" not in fetch


def test_home_renders_adjusted_as_info_and_unchecked_as_warning_after_the_stop_notices():
    notices = _APP.index("_render_held_stop_notices(_held_stops, None if _manual_stops_unreadable")
    seg = _APP[notices:notices + 2600]
    assert "for _ms_row in _ms_split_screen[\"adjusted\"]:" in seg
    assert "st.info(_manual_stop_split.home_markdown(_ms_row))" in seg
    assert "for _ms_row in _ms_split_screen[\"unchecked\"]:" in seg
    assert "st.warning(_manual_stop_split.home_markdown(_ms_row))" in seg
    assert seg.index("st.info(_manual_stop_split") < seg.index("st.warning(_manual_stop_split")


def test_the_new_module_is_a_gate_file():
    # Membership only: docs/review-policy.md is not a suite input, so a test must not
    # read it (test_git_hook_adapter's suite-input check; the pre-push skip trusts it).
    import sys
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/manual_stop_split.py" in p._GATE_FILES

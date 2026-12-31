"""WatchlistHeldSetIgnoresBroker A1 (spec c:/tmp/planner_1230/whsib_a1_build_spec.md section 6, owner
Q4): the F-323 "Not protected" line says the Robinhood-only name gets no buy or add call, naming the
ticker both times. Pure; no network, no DB."""
import pandas as pd
import pytest

from stock_analyzer import broker_qty_check as bq

pytestmark = pytest.mark.fast

ET = "America/New_York"


def _et(s):
    return pd.Timestamp(s, tz=ET).tz_convert("UTC").isoformat()


def _rh_only(rh, captured="2026-12-29 11:15", stale=False):
    return {"case": "rh_only", "rh": rh, "book": 0.0, "captured_at": _et(captured), "stale": stale}


def test_one_robinhood_only_name_gives_the_exact_sentence():
    (line,) = bq.unprotected_lines({"X": _rh_only(10.0)})
    assert line == (
        "⚠️ Not protected: Robinhood showed 10 shares of X at Tue Dec 29, 11:15 AM ET that your "
        "journal doesn't have, so no stop, deterioration or risk-off check runs on those shares, "
        "and X gets no buy or add call. Log the buy in 📒 Trade Journal.")


def test_a_single_share_keeps_the_singular_word():
    (line,) = bq.unprotected_lines({"X": _rh_only(1.0)})
    assert line.startswith("⚠️ Not protected: Robinhood showed 1 share of X at ")
    assert ", and X gets no buy or add call. Log the buy in 📒 Trade Journal." in line


def test_the_hide_values_formatter_masks_the_count_and_keeps_the_clause():
    (line,) = bq.unprotected_lines({"AAA": _rh_only(7.0)}, fmt=lambda n: "••••••")
    assert "Robinhood showed •••••• shares of AAA at " in line
    assert "7" not in line.replace("2026", "")
    assert ", and AAA gets no buy or add call. Log the buy in 📒 Trade Journal." in line
    # a masked 1 never leaks "share" vs "shares"
    (one,) = bq.unprotected_lines({"AAA": _rh_only(1.0)}, fmt=lambda n: "••••••")
    assert "•••••• shares of AAA" in one


def test_two_names_give_two_lines_each_naming_its_own_ticker_twice():
    lines = bq.unprotected_lines({"ZZZ": _rh_only(3.0), "AAA": _rh_only(1.5)})
    assert len(lines) == 2
    for line, t, other in ((lines[0], "AAA", "ZZZ"), (lines[1], "ZZZ", "AAA")):
        assert line.count(f"of {t} at ") == 1
        assert line.count(f"{t} gets no buy or add call") == 1
        assert other not in line
        assert line.endswith("Log the buy in 📒 Trade Journal.")


def test_a_stale_capture_keeps_the_stale_note_before_the_clause():
    (line,) = bq.unprotected_lines({"X": _rh_only(10.0, stale=True)})
    assert "that your journal doesn't have, so no stop" in line
    assert ", and X gets no buy or add call." in line


def test_no_robinhood_only_name_gives_no_line():
    assert bq.unprotected_lines(None) == [] and bq.unprotected_lines({}) == []

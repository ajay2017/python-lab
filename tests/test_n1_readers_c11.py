"""R7 C11 N1-Readers: the Account leverage chart and Summary's leverage-giveback read
`account_row_trust.exclude_stale_rows`'s masked copy (strict trades; None = couldn't
check, every row with provenance masked), and say what was left out through
`excluded_line_all`."""
from datetime import date

import pandas as pd
import pytest

from stock_analyzer import account_row_trust as ART
from stock_analyzer import leverage_giveback
from stock_analyzer.account import leverage_series_for_chart
from tests.test_account_snapshot_repair import ANCHOR_30, BASE, late_bbb, row, trades

pytestmark = pytest.mark.fast


def _ex(d, reason="its holdings don't match the trade journal (X changed by a trade logged after that day's record)"):
    return {"snapshot_date": d, "reason": reason}


# ── excluded_line_all ────────────────────────────────────────────────────────
def test_excluded_line_all_names_every_excluded_day_whatever_the_dates():
    line = ART.excluded_line_all([_ex("2026-10-30"), _ex("2026-03-02")])
    assert line is not None and "2026-03-02" in line and "2026-10-30" in line
    assert line.startswith("Left out of these account figures: ")
    assert "period" not in line
    assert "**" not in line and "$" not in line


def test_excluded_line_all_none_for_nothing_or_unreadable_dates():
    assert ART.excluded_line_all([]) is None
    assert ART.excluded_line_all(None) is None
    assert ART.excluded_line_all([_ex("not a date")]) is None


def test_excluded_line_all_on_a_weekend_row_still_included():
    # a Saturday snapshot_date (never written today, but the helper must not drop it)
    assert ART.excluded_line_all([_ex("2026-10-31")]) is not None


# ── the readers' inputs ──────────────────────────────────────────────────────
def _frame():
    # a good older day, and 10-30 whose stored book misses a BBB buy logged after it
    return pd.DataFrame([
        row(d="2026-10-29", max_id=4, cash_as_of="2026-10-29T21:00:00+00:00"),
        row(d="2026-10-30", max_id=4),
    ])


def test_a_stale_row_is_masked_out_of_the_leverage_chart_series():
    t = trades(BASE, late_bbb())
    masked, excluded = ART.exclude_stale_rows(_frame(), t)
    assert [e["snapshot_date"] for e in excluded] == ["2026-10-30"]
    df = masked.copy()
    df["snapshot_date"] = pd.to_datetime(df["snapshot_date"])
    df = df.set_index("snapshot_date")
    for c in ("leverage", "call_distance_pct"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    plotted = leverage_series_for_chart(df, "All data")
    assert [d.date() for d in plotted.index] == [date(2026, 10, 29)]
    # control: the raw frame would have plotted the stale row too
    raw = _frame().copy()
    raw["snapshot_date"] = pd.to_datetime(raw["snapshot_date"])
    raw = raw.set_index("snapshot_date")
    assert len(leverage_series_for_chart(raw, "All data")) == 2


def test_an_unreadable_journal_masks_every_row_with_provenance_and_says_why():
    masked, excluded = ART.exclude_stale_rows(_frame(), None)
    assert [e["snapshot_date"] for e in excluded] == ["2026-10-29", "2026-10-30"]
    assert all("trade journal couldn't be read" in e["reason"] for e in excluded)
    line = ART.excluded_line_all(excluded)
    assert line.startswith("Left out of these account figures: 2026-10-29, 2026-10-30")
    assert "trade journal couldn't be read" in line
    assert masked["net_equity"].isna().all()


def test_the_giveback_assessment_never_reads_a_masked_row_as_its_latest_equity():
    t = trades(BASE, late_bbb())
    masked, _ = ART.exclude_stale_rows(_frame(), t)
    result = leverage_giveback.assess(
        masked, [], target=3.0, drawdown_pct=10.0, lookback=30, min_history=1,
        confirm_days=1, stale_days=3, rate=0.25, today=date(2026, 11, 1))
    raw_result = leverage_giveback.assess(
        _frame(), [], target=3.0, drawdown_pct=10.0, lookback=30, min_history=1,
        confirm_days=1, stale_days=3, rate=0.25, today=date(2026, 11, 1))
    # the stale 10-30 row is the raw frame's latest; the masked frame's latest is 10-29
    assert result != raw_result


# ── giveback_snapshots: an all-unreadable window is None, not "0 settled days" ───
def test_giveback_gets_none_when_every_row_was_left_out_for_an_unreadable_journal():
    masked, excluded = ART.exclude_stale_rows(_frame(), None)
    assert ART.giveback_snapshots(masked, excluded) is None
    result = leverage_giveback.assess(
        ART.giveback_snapshots(masked, excluded), [], target=3.0, drawdown_pct=10.0,
        lookback=30, min_history=1, confirm_days=1, stale_days=3, rate=0.25,
        today=date(2026, 11, 1))
    assert result["state"] == "offline"


def test_giveback_gets_none_even_when_a_legacy_row_survives_an_unreadable_journal():
    # M2 C6 (GivebackUnreadWindow): the legacy row keeps its net_equity, but with the
    # journal unreadable it can't describe the current window; once it ages out of the
    # lookback the giveback would read "0 settled days". Every exclusion is the
    # unreadable-journal one -> None -> the "offline" line.
    legacy = row(d="2026-10-28", max_id=None, cash_as_of="2026-10-28T21:00:00+00:00")
    df = pd.DataFrame([legacy, row(d="2026-10-30")])
    masked, excluded = ART.exclude_stale_rows(df, None)
    assert [e["snapshot_date"] for e in excluded] == ["2026-10-30"]
    assert masked["net_equity"].notna().any()
    assert ART.giveback_snapshots(masked, excluded) is None


def test_giveback_offline_line_names_the_journal_check_and_keeps_the_word_rule():
    lines = leverage_giveback.disclosure_lines({"state": "offline"}, lambda v: str(v))
    assert lines == [("caption",
        "📐 Settled account history couldn't be loaded or checked against the trade "
        "journal this session, so the leverage-vs-equity read was not evaluated.")]
    low = lines[0][1].lower()
    for w in ("sell", "reduce", "trim", "should", "consider"):
        assert w not in low


def test_giveback_keeps_the_frame_for_mismatch_exclusions():
    t = trades(BASE, late_bbb())
    masked, excluded = ART.exclude_stale_rows(_frame(), t)
    assert ART.giveback_snapshots(masked, excluded) is masked


def test_giveback_passes_through_none_and_nothing_excluded():
    assert ART.giveback_snapshots(None, []) is None
    masked, excluded = ART.exclude_stale_rows(_frame(), trades(BASE))
    assert excluded == [] and ART.giveback_snapshots(masked, excluded) is masked


def test_giveback_mixed_reasons_keep_the_frame():
    masked, _ = ART.exclude_stale_rows(_frame(), None)
    mixed = [_ex("2026-10-29", ART._JOURNAL_UNREADABLE), _ex("2026-10-30")]
    assert ART.giveback_snapshots(masked, mixed) is masked


def test_giveback_gets_none_when_the_check_itself_errored():
    # M2 review: _CHECK_ERRORED ("couldn't check") reads like _JOURNAL_UNREADABLE.
    masked, _ = ART.exclude_stale_rows(_frame(), None)
    errored = [_ex("2026-10-29", ART._CHECK_ERRORED), _ex("2026-10-30", ART._CHECK_ERRORED)]
    assert ART.giveback_snapshots(masked, errored) is None


def test_giveback_gets_none_for_errored_plus_unreadable_only():
    masked, _ = ART.exclude_stale_rows(_frame(), None)
    both = [_ex("2026-10-29", ART._JOURNAL_UNREADABLE), _ex("2026-10-30", ART._CHECK_ERRORED)]
    assert ART.giveback_snapshots(masked, both) is None


def test_giveback_keeps_the_frame_for_errored_plus_a_mismatch():
    masked, _ = ART.exclude_stale_rows(_frame(), None)
    mixed = [_ex("2026-10-29", ART._CHECK_ERRORED), _ex("2026-10-30")]
    assert ART.giveback_snapshots(masked, mixed) is masked

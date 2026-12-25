"""RiskAdvisorElevatedVsRoom C1: the rec_events trigger regimes. A sector call is graded only
when its `metric_before` reached the sector trim trigger in force on its fired date (35% before
the cutover, `SECTOR_TRIM_TRIGGER` from it), so the readout grades only 🏠 Act Today sector trims."""
import ast
import inspect
from datetime import date

import pytest

from stock_analyzer import rec_events_readout as ro
from stock_analyzer.constants import SECTOR_TRIM_TRIGGER

pytestmark = pytest.mark.fast

_CUT = "2026-12-28"


def _row(fired, mb, tk="AAA", rt="sector_concentration"):
    return {"rec_type": rt, "ticker": tk, "fired_date": fired, "metric_before": mb}


def test_regime_table_shape_and_literals():
    t = ro.TRIGGER_REGIMES["sector_concentration"]
    assert t[0][0] is None and t[-1][1] == SECTOR_TRIM_TRIGGER
    dates = [d for d, _ in t[1:]]
    assert dates == sorted(dates)
    # every entry is a literal (a later constant change must append, never rewrite)
    tree = ast.parse(inspect.getsource(ro))
    for node in ast.walk(tree):
        if (isinstance(node, ast.Assign) and any(getattr(x, "id", "") == "TRIGGER_REGIMES"
                                                 for x in node.targets)):
            for sub in ast.walk(node.value):
                assert isinstance(sub, (ast.Dict, ast.Tuple, ast.Constant, ast.Load)), ast.dump(sub)
            assert not any(isinstance(s, ast.Name) for s in ast.walk(node.value))


def test_trigger_for_by_date():
    assert ro.trigger_for("sector_concentration", date(2026, 12, 24)) == 35.0
    assert ro.trigger_for("sector_concentration", date(2026, 12, 27)) == 35.0
    assert ro.trigger_for("sector_concentration", date(2026, 12, 28)) == 38.0
    assert ro.trigger_for("sector_concentration", date(2027, 6, 1)) == 38.0
    assert ro.trigger_for("sector_concentration", date(2000, 1, 1)) == 35.0
    assert ro.trigger_for("rebal_trim", date(2026, 12, 28)) is None
    assert ro.trigger_for("sector_concentration", None) is None


def test_in_trigger_regime_pre_and_post_cutover():
    # D-1 (the pre-cutover regime: 35)
    assert not ro.in_trigger_regime(_row("2026-12-27", 34.9))
    assert not ro.in_trigger_regime(_row("2026-12-27", None))
    assert ro.in_trigger_regime(_row("2026-12-27", 35.0))
    assert ro.in_trigger_regime(_row("2026-12-27", 41.0))
    # D (cutover day: 38)
    assert not ro.in_trigger_regime(_row("2026-12-28", 36.0))
    assert not ro.in_trigger_regime(_row("2026-12-28", 37.99))
    assert ro.in_trigger_regime(_row("2026-12-28", 38.0))


def test_unprovable_sector_rows_are_out():
    assert not ro.in_trigger_regime(_row("not-a-date", 40.0))
    assert not ro.in_trigger_regime(_row(None, 40.0))
    assert not ro.in_trigger_regime(_row("2026-12-28", float("nan")))
    assert not ro.in_trigger_regime(_row("2026-12-28", float("inf")))
    assert not ro.in_trigger_regime(_row("2026-12-28", "x"))
    assert ro.in_trigger_regime(_row("2026-12-28", "38.5"))        # a numeric string parses


def test_other_types_are_untouched():
    for rt in ("rebal_trim", "conc_trim", "diversify_add", "beta_trim",
               "single_name_concentration"):
        assert ro.in_trigger_regime(_row("2026-12-28", None, rt=rt))
        assert ro.in_trigger_regime({"rec_type": rt, "ticker": "X"})


def test_collapse_filters_first_and_anchors_on_the_earliest_in_regime_row():
    rows = [
        _row("2026-12-20", 30.0),       # out (below 35 on its day)
        _row("2026-12-24", 36.0),       # in (>= 35 before the cutover): the anchor
        _row("2026-12-29", 39.0),       # in
        _row("2026-12-30", 36.0),       # out (below 38 after the cutover)
        _row("2026-12-21", 33.0, tk="BBB"),   # BBB has only out-of-regime rows
        _row("2026-12-21", 5.0, tk="CCC", rt="rebal_trim"),
    ]
    out = ro.collapse_by_rec_ticker(rows)
    by = {(r["rec_type"], r["ticker"]): r for r in out}
    assert set(by) == {("sector_concentration", "AAA"), ("rebal_trim", "CCC")}
    assert by[("sector_concentration", "AAA")]["fired_date"] == "2026-12-24"


def test_left_out_count_counts_distinct_tickers_with_no_in_regime_row():
    rows = [_row("2026-12-20", 30.0, "AAA"), _row("2026-12-21", 31.0, "AAA"),
            _row("2026-12-22", 20.0, "BBB"),
            _row("2026-12-24", 36.0, "CCC"), _row("2026-12-25", 20.0, "CCC"),   # CCC has one in
            _row("2026-12-20", 1.0, "DDD", rt="rebal_trim")]                    # other type
    assert ro.regime_left_out_count(rows, "sector_concentration") == 2
    assert ro.regime_left_out_count(rows, "rebal_trim") == 0
    assert ro.regime_left_out_count([], "sector_concentration") == 0
    assert ro.regime_left_out_count(None, "sector_concentration") == 0


def test_regime_caption_text_and_none_cases():
    one = [_row("2026-12-20", 30.0, "AAA")]
    assert ro.regime_caption("sector_concentration", one) == (
        "Left out: 1 call recorded below the sector trim trigger in force on its day; this "
        "readout grades only 🏠 Act Today sector trims.")
    two = one + [_row("2026-12-21", 30.0, "BBB")]
    assert ro.regime_caption("sector_concentration", two) == (
        "Left out: 2 calls recorded below the sector trim trigger in force on their day; this "
        "readout grades only 🏠 Act Today sector trims.")
    assert ro.regime_caption("sector_concentration", [_row("2026-12-24", 36.0)]) is None
    assert ro.regime_caption("sector_concentration", []) is None
    assert ro.regime_caption("rebal_trim", one) is None
    assert ro.regime_caption(None, one) is None


def test_earliest_fired_date_is_unchanged_by_the_filter():
    assert ro.earliest_fired_date([_row("2026-12-20", 30.0), _row("2026-12-24", 36.0)]) == date(
        2026, 12, 20)


def test_performance_review_appends_the_regime_caption_to_each_type_footnotes():
    from stock_analyzer import performance_review as pr
    rows = [_row("2026-12-20", 30.0, "AAA"), _row("2026-12-24", 36.0, "BBB")]
    sec = pr._build_recs_section(
        rows, period_start=date(2026, 12, 1), period_end=date(2026, 12, 31),
        today=date(2027, 1, 20), trades_records=[], protective_call_tickers=set(),
        rec_risk_snapshot_by_date={}, spy_prices_by_date={}, historical_close_fn=lambda *a: None,
        rec_min_calls=1, rec_firm_calls=5, rec_min_tickers=1, rec_horizon_days=10,
        rec_action_window_days=3)
    assert sec["status"] == "ok"
    notes = [g["footnotes"] for g in sec["by_type"] if g["rec_type"] == "sector_concentration"]
    assert notes and all(any(n.startswith("Left out: 1 call recorded below the sector trim "
                                          "trigger") for n in f) for f in notes)
    other = [g["footnotes"] for g in sec["by_type"] if g["rec_type"] != "sector_concentration"]
    assert all(not any(n.startswith("Left out:") for n in f) for f in other)
    # only AAA was left out; BBB (36 >= 35 on 12-24) was graded
    assert {r["ticker"] for r in sec["enriched_rows"]} == {"BBB"}


def test_performance_review_period_scopes_the_left_out_count():
    from stock_analyzer import performance_review as pr
    rows = [_row("2026-11-20", 30.0, "OLD"), _row("2026-12-24", 36.0, "BBB")]
    sec = pr._build_recs_section(
        rows, period_start=date(2026, 12, 1), period_end=date(2026, 12, 31),
        today=date(2027, 1, 20), trades_records=[], protective_call_tickers=set(),
        rec_risk_snapshot_by_date={}, spy_prices_by_date={}, historical_close_fn=lambda *a: None,
        rec_min_calls=1, rec_firm_calls=5, rec_min_tickers=1, rec_horizon_days=10,
        rec_action_window_days=3)
    for g in sec["by_type"]:
        assert not any(n.startswith("Left out:") for n in g["footnotes"])


def test_debrief_unprompted_still_counts_a_pre_cutover_30pct_row_as_prompted():
    # the regime filter lives in the readout only; the unprompted classifier reads rec rows
    # as they were recorded (a 30% row from before the cutover is a prompted call)
    from tests.test_debrief_unprompted import events, run, trades
    ev = events(("sector_concentration", "AAA", "2026-12-08", ["AAA", "TSLA"]))
    for r in ev:
        r["metric_before"] = 30.0           # below both regimes' triggers
    assert not ro.in_trigger_regime(dict(ev[0]))
    sell = "2026-12-10T15:00:00+00:00"
    assert run(trades(("TSLA", "SELL", sell)), rec_events=ev)["sells"] == []

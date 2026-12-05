"""R1-B B4 (ChipBrokerOnlyGreen): Home's risk chip beside the Robinhood-only header.

A position only Robinhood holds has no stop or exit check running on it, and Home's header
turns amber for it; the chip must not stay a green "All Clear" beside that header.
"""
from pathlib import Path

import pytest

from stock_analyzer import home_risk_synthesis as hrs
from stock_analyzer.home_risk_synthesis import (
    RISK_BANNER_INCOMPLETE_COLOR as COLOR,
    RISK_BANNER_INCOMPLETE_LABEL as LABEL,
)

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_GREEN = ("All Clear", "#00C851")


def _chip(label="All Clear", color="#00C851", its=(), offline=False, **kw):
    return hrs.chip_after_sell_checks(label, color, list(its) if its is not None else None,
                                      brief_offline=offline, **kw)


@pytest.mark.parametrize("n,expected", [
    (0, _GREEN),                 # checked, none Robinhood-only
    (1, (LABEL, COLOR)),         # one unprotected position steps down
    (3, (LABEL, COLOR)),
    (None, _GREEN),              # the broker check couldn't run: no step-down from this leg
])
def test_all_clear_table(n, expected):
    assert _chip(broker_only_n=n) == expected


def test_default_keeps_every_other_caller_unchanged():
    assert _chip() == _GREEN


def test_monitor_and_other_labels_pass_through_with_a_broker_only_position():
    assert _chip("Monitor", "#ffbb33", broker_only_n=1) == ("Monitor", "#ffbb33")
    assert _chip("Act Now", "#ff4444", broker_only_n=2) == ("Act Now", "#ff4444")


def test_offline_brief_still_wins_with_or_without_the_broker_leg():
    assert _chip(offline=True, broker_only_n=0) == (LABEL, COLOR)
    assert _chip(offline=True, broker_only_n=1) == (LABEL, COLOR)
    assert _chip(its=None, broker_only_n=0) == (LABEL, COLOR)


@pytest.mark.parametrize("bad", [True, False, "1", 1.0, -1, [], {}])
def test_non_int_or_non_positive_broker_count_does_not_step_down(bad):
    # only a real int >= 1 counts (a bool is not a count)
    assert _chip(broker_only_n=bad) == _GREEN


def test_never_raises_on_a_hostile_label():
    class Boom:
        def __eq__(self, other):
            raise RuntimeError("x")
    out = hrs.chip_after_sell_checks(Boom(), "c", [], brief_offline=False, broker_only_n=1)
    assert out[1] == "c"


def test_app_chip_call_passes_the_same_source_the_header_reads():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    i = src.index("home_risk_synthesis.chip_after_sell_checks(")
    block = src[i - 700:i + 1000]
    assert "broker_only_n=" in block
    assert 'broker_qty_check.ticker_map(' in block
    assert '_get_or_offline(st.session_state, "_broker_drift_cache")' in block
    assert "broker_qty_check.unprotected(" in block
    assert "isinstance(" in block
    # the cache is published before the chip is drawn
    assert src.index('st.session_state["_broker_drift_cache"] = _drift_verdict') < i

"""R7 C11 AnalysisBetaEnvelopeSilent (leg B): the Trade Plan's beta envelope check can't
run when portfolio beta (or this stock's beta) is None; it says so instead of showing
nothing. The portfolio-context-missing case stays with `analysis_context_note`."""
import pytest

from stock_analyzer import watchlist_offline as wo

pytestmark = pytest.mark.fast

PORT_NONE = "Beta envelope not checked: portfolio beta isn't available in Home's latest build."
TICK_NONE = "Beta envelope not checked: this stock's beta isn't available."


def test_both_betas_present_says_nothing():
    assert wo.beta_envelope_unchecked_note(port_risk={"beta": 1.2}, ticker_beta=1.5) is None


def test_portfolio_beta_none_with_metrics_present_says_so():
    got = wo.beta_envelope_unchecked_note(port_risk={"beta": None, "vol": 0.2}, ticker_beta=1.5)
    assert got == PORT_NONE


def test_portfolio_beta_key_missing_reads_the_same_as_none():
    assert wo.beta_envelope_unchecked_note(port_risk={"vol": 0.2}, ticker_beta=None) == PORT_NONE


def test_ticker_beta_none_with_portfolio_beta_present():
    assert wo.beta_envelope_unchecked_note(port_risk={"beta": 1.1}, ticker_beta=None) == TICK_NONE


def test_zero_betas_are_real_values_not_missing():
    assert wo.beta_envelope_unchecked_note(port_risk={"beta": 0.0}, ticker_beta=0.0) is None


def test_no_portfolio_context_is_left_to_analysis_context_note():
    assert wo.beta_envelope_unchecked_note(port_risk={}, ticker_beta=None) is None
    assert wo.beta_envelope_unchecked_note(port_risk=None, ticker_beta=1.0) is None


def test_coverage_note_is_appended_when_present(monkeypatch):
    monkeypatch.setattr(wo.risk_window, "display_note", lambda cov: "Measured on 3 holdings.")
    got = wo.beta_envelope_unchecked_note(
        port_risk={"beta": None, "coverage": {"state": "partial"}}, ticker_beta=1.0)
    assert got == PORT_NONE + " Measured on 3 holdings."


def test_a_real_partial_coverage_dict_appends_the_real_note():
    cov = {"state": "partial", "left_out": ["NEW"], "late_start": []}
    note = wo.risk_window.display_note(cov)
    got = wo.beta_envelope_unchecked_note(port_risk={"beta": None, "coverage": cov},
                                          ticker_beta=None)
    assert got.startswith(PORT_NONE)
    assert got == PORT_NONE + (f" {note}" if note else "")


def test_no_coverage_or_full_coverage_appends_nothing():
    for cov in (None, {}, {"state": "full"}, "junk"):
        got = wo.beta_envelope_unchecked_note(port_risk={"beta": None, "coverage": cov},
                                              ticker_beta=None)
        assert got == PORT_NONE


def test_ticker_none_note_ignores_the_portfolio_coverage():
    cov = {"state": "partial", "left_out": ["NEW"], "late_start": []}
    assert wo.beta_envelope_unchecked_note(
        port_risk={"beta": 1.0, "coverage": cov}, ticker_beta=None) == TICK_NONE


def test_never_raises_on_a_non_dict_portfolio_read():
    for junk in ("x", [1], 5):
        assert wo.beta_envelope_unchecked_note(port_risk=junk, ticker_beta=None) is None

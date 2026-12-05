"""R1-B B1 (RiskBetaNoneSilent): say so when the portfolio beta couldn't be measured.

A present-but-short S&P 500 frame, or a zero market variance, makes the risk build return
a full metrics dict with `beta: None`; the beta Tune-up card and the HIGH beta alert were
then dropped with no word. `beta_unmeasured_note` is the disclosure (a Tune-up note, not a
sell-check notice kind).
"""
from pathlib import Path

import pytest

from stock_analyzer import concentration_recs as cr

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent

_NOTE = (
    "🔧 The portfolio beta check didn't run: portfolio beta couldn't be measured from the "
    "S&P 500 history in this build, so the beta card and the high-beta alert are missing. "
    "The other Tune-up checks ran."
)


def test_beta_none_with_holdings_gives_the_note():
    assert cr.beta_unmeasured_note({"beta": None, "sharpe": 1.0}, True) == _NOTE


def test_beta_none_without_holdings_gives_none():
    assert cr.beta_unmeasured_note({"beta": None}, False) is None


def test_measured_beta_gives_none():
    assert cr.beta_unmeasured_note({"beta": 1.2}, True) is None


def test_zero_beta_is_measured_not_missing():
    assert cr.beta_unmeasured_note({"beta": 0.0}, True) is None


def test_port_risk_none_gives_none_tuneup_note_covers_it():
    assert cr.beta_unmeasured_note(None, True) is None


@pytest.mark.parametrize("bad", ["x", 5, [], ()])
def test_non_dict_port_risk_gives_none(bad):
    assert cr.beta_unmeasured_note(bad, True) is None


def test_missing_beta_key_counts_as_unmeasured():
    assert cr.beta_unmeasured_note({"sharpe": 1.0}, True) == _NOTE


def test_nan_beta_counts_as_unmeasured():
    assert cr.beta_unmeasured_note({"beta": float("nan")}, True) == _NOTE


def test_never_raises_on_a_hostile_object():
    class Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("x")
    assert cr.beta_unmeasured_note(Boom(), True) is None


def test_tuneup_count_text_stays_true_with_a_note_and_cards():
    # A note no longer implies "no full advisor list": the count still reads true.
    assert cr.tuneup_count_text(2, _NOTE) == "2 Portfolio Tune-up (some checks off)"
    assert cr.tuneup_count_text(0, _NOTE) == "0 Portfolio Tune-up (some checks off)"


def test_home_falls_back_to_the_beta_note_when_the_brief_has_none():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    i = src.index('_db_tuneup_note = _daily_brief.get("tuneup_unchecked_note")')
    block = src[i:i + 1500]
    assert "if _db_tuneup_note is None" in block
    assert "concentration_recs.beta_unmeasured_note(" in block
    assert '_get_or_offline(st.session_state, "_port_risk_cache")' in block


def test_risk_action_plan_shows_the_beta_note_beside_the_full_list():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    i = src.index("# RiskBetaNoneSilent: a full advisor list built with beta None")
    block = src[i:i + 700]
    assert "concentration_recs.beta_unmeasured_note(" in block
    assert '_get_or_offline(st.session_state, "_port_risk_cache")' in block
    assert "st.caption(" in block

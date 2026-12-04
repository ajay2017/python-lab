"""(1b) SellInputsNotice chunk C4, the premarket cron leg of owner decision U3 (DetSpy6moBarAge
disclosure; spec docs/plans/sell-inputs-notice.md, kind K5).

The S&P 500 6-month history the deterioration (lagging-the-market) exits read can be old.
`headless_alert_engine._build_context` carries `spy_6mo_age` (`benchmark_age.frame_age`, None when
fresh / undated / missing / depth-only); `compute_protective_alerts` echoes it; `_run_premarket`
logs `6-month S&P age:` every run and footers `benchmark_age.exit_note` when stale. Never a lane
failure, never a `_footer_items` entry, never a reason to send an email. No network, no DB, no clock.
"""
from __future__ import annotations

import importlib
import sys
from datetime import date
from unittest.mock import MagicMock

import pandas as pd
import pytest

for _mod in ("streamlit", "vaderSentiment", "vaderSentiment.vaderSentiment"):
    if _mod not in sys.modules:
        try:
            importlib.import_module(_mod)
        except ImportError:
            sys.modules[_mod] = MagicMock()

from stock_analyzer import benchmark_age as ba
from tests import test_sell_check_3c_c8 as c8

pytestmark = pytest.mark.fast

TODAY = c8.TODAY            # Fri 2026-12-04; the anchor is Thu 2026-12-03
FRESH = c8.FRESH
STALE = c8.STALE            # Wed 2026-12-02: one session behind the anchor
_AGE = {"last_bar": date(2026, 12, 2), "sessions_old": 1}
_AGE_NOTE = ba.exit_note(_AGE)


# ═════════════════════ _build_context carries spy_6mo_age ═══════════════════════════
def test_build_context_fresh_six_month_frame_is_none():
    ctx = c8._build_ctx(c8._spy(FRESH, "clear"), c8._vix("below"), FRESH)
    assert "spy_6mo_age" in ctx and ctx["spy_6mo_age"] is None


def test_build_context_stale_six_month_frame_carries_last_bar_and_sessions():
    ctx = c8._build_ctx(c8._spy(STALE, "clear"), c8._vix("below"), FRESH)
    assert ctx["spy_6mo_age"] == {"last_bar": STALE, "sessions_old": 1}


def test_build_context_several_sessions_old():
    ctx = c8._build_ctx(c8._spy(date(2026, 11, 30), "clear"), c8._vix("below"), FRESH)
    assert ctx["spy_6mo_age"] == {"last_bar": date(2026, 11, 30), "sessions_old": 3}


def test_build_context_depth_only_frame_is_none_even_when_old():
    # a frame too short for the relative-strength window is depth-only: the age is moot
    short = c8._spy(STALE, "clear", n=10)
    ctx = c8._build_ctx(short, c8._vix("below"), FRESH)
    from stock_analyzer import protective_coverage
    assert protective_coverage.deterioration_basis(short) == "depth_only"
    assert ctx["spy_6mo_age"] is None


def test_build_context_missing_six_month_frame_is_none():
    ctx = c8._build_ctx(None, c8._vix("below"), FRESH)
    assert ctx["spy_6mo_age"] is None


def test_build_context_a_failing_age_read_never_raises(monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(c8.hae.benchmark_age, "frame_age", _boom)
    ctx = c8._build_ctx(c8._spy(STALE, "clear"), c8._vix("below"), FRESH)
    assert ctx["spy_6mo_age"] is None and ctx["ok"] is True


# ═════════════════════ cron premarket: log, footer, never a failure ═════════════════
def test_log_line_appears_every_run_fresh_and_stale(monkeypatch, capsys):
    c8._run_pm(monkeypatch, c8._payload(spy_6mo_age=None))
    assert "6-month S&P age: fresh or undated" in capsys.readouterr().out
    c8._run_pm(monkeypatch, c8._payload(spy_6mo_age=_AGE))
    assert "6-month S&P age: last bar 2026-12-02 (1 sessions old)" in capsys.readouterr().out


def test_existing_benchmark_age_line_is_unchanged_beside_the_new_line(monkeypatch, capsys):
    c8._run_pm(monkeypatch, c8._payload(benchmark_stale=[], spy_6mo_age=_AGE))
    out = capsys.readouterr().out
    assert "benchmark age: fresh" in out          # the C8 line is untouched
    assert "6-month S&P age: last bar" in out


def test_footer_line_appears_exactly_when_stale(monkeypatch):
    rc, sent, renders, notified = c8._run_pm(
        monkeypatch, c8._payload(alerts=[c8._BREACH], spy_6mo_age=_AGE))
    assert rc == 0 and len(sent) == 1
    foot = renders[0][1]["footer_lines"]
    assert [ln for ln in foot if "6-month history" in ln] == ["⚠ " + _AGE_NOTE]
    rc, sent, renders, notified = c8._run_pm(
        monkeypatch, c8._payload(alerts=[c8._BREACH], spy_6mo_age=None))
    assert not [ln for ln in renders[0][1]["footer_lines"] if "6-month history" in ln]


def test_the_footer_note_is_plain_text(monkeypatch):
    rc, sent, renders, notified = c8._run_pm(
        monkeypatch, c8._payload(alerts=[c8._BREACH], spy_6mo_age=_AGE))
    line = [ln for ln in renders[0][1]["footer_lines"] if "6-month history" in ln][0]
    assert "$" not in line and "**" not in line and "<" not in line


def test_it_is_never_a_footer_item_or_a_lane_failure(monkeypatch):
    rc, sent, renders, notified = c8._run_pm(
        monkeypatch, c8._payload(alerts=[c8._BREACH], spy_6mo_age=_AGE))
    assert rc == 0 and not notified                       # green: no failure email
    assert renders[0][1]["footer_tickers"] is None        # never a fingerprint item


def test_a_stale_only_run_sends_no_email(monkeypatch, capsys):
    rc, sent, renders, notified = c8._run_pm(monkeypatch, c8._payload(spy_6mo_age=_AGE))
    assert rc == 0 and sent == [] and renders == [] and notified == []
    assert "nothing to act on" in capsys.readouterr().out


def test_an_older_payload_without_the_key_is_silent(monkeypatch, capsys):
    rc, sent, renders, notified = c8._run_pm(monkeypatch, c8._payload(alerts=[c8._BREACH]))
    out = capsys.readouterr().out
    assert "6-month S&P age" not in out
    assert not [ln for ln in renders[0][1]["footer_lines"] if "6-month history" in ln]


def test_a_malformed_age_logs_fresh_or_undated_and_never_crashes(monkeypatch, capsys):
    for junk in ("junk", {"last_bar": "x", "sessions_old": 1}, {"last_bar": date(2026, 12, 2)},
                 {"last_bar": date(2026, 12, 2), "sessions_old": 0}, 7):
        rc, sent, renders, notified = c8._run_pm(
            monkeypatch, c8._payload(alerts=[c8._BREACH], spy_6mo_age=junk))
        assert rc == 0
        assert "6-month S&P age: fresh or undated" in capsys.readouterr().out
        assert not [ln for ln in renders[0][1]["footer_lines"] if "6-month history" in ln]


def test_compute_protective_alerts_payload_echoes_the_age():
    from unittest.mock import patch
    stale = c8._build_ctx(c8._spy(STALE, "clear"), c8._vix("below"), FRESH)
    fresh = c8._build_ctx(c8._spy(FRESH, "clear"), c8._vix("below"), FRESH)
    with patch(c8._H + "db.load_gate_holds_on_day_or_none", return_value={}),          patch(c8._H + "db.load_recommendations_or_none", return_value=pd.DataFrame()),          patch(c8._H + "db.load_broker_position_snapshot", return_value=None):
        assert c8.hae.compute_protective_alerts(TODAY, ctx=stale)["spy_6mo_age"] == _AGE
        assert c8.hae.compute_protective_alerts(TODAY, ctx=fresh)["spy_6mo_age"] is None


def test_depth_only_logs_not_applicable_rather_than_fresh(monkeypatch, capsys):
    c8._run_pm(monkeypatch, c8._payload(deterioration_basis="depth_only", spy_6mo_age=None))
    out = capsys.readouterr().out
    assert "6-month S&P age: n/a (depth-only)" in out
    assert "6-month S&P age: fresh" not in out


def test_a_failed_exit_check_logs_the_age_but_adds_no_footer(monkeypatch, capsys):
    rc, sent, renders, notified = c8._run_pm(
        monkeypatch, c8._payload(alerts=[c8._BREACH], spy_6mo_age=_AGE,
                                 deterioration_error="boom"))
    out = capsys.readouterr().out
    assert "6-month S&P age: last bar 2026-12-02 (1 sessions old); exit check failed, no footer" in out
    assert len(renders) == 1                              # the breach alert still mails
    assert not [ln for ln in renders[0][1]["footer_lines"] if "6-month history" in ln]


def test_an_empty_error_message_still_counts_as_a_failed_exit_check(monkeypatch):
    # the engine stores str(e), which can be ""; lane_failures tests `is not None`, so must this
    rc, sent, renders, notified = c8._run_pm(
        monkeypatch, c8._payload(alerts=[c8._BREACH], spy_6mo_age=_AGE, deterioration_error=""))
    assert len(renders) == 1
    assert not [ln for ln in renders[0][1]["footer_lines"] if "6-month history" in ln]


def test_the_new_log_line_never_matches_the_c8_benchmark_age_prefix(monkeypatch, capsys):
    # C8's tests match "benchmark age" by substring; the new line must not satisfy them
    c8._run_pm(monkeypatch, c8._payload(spy_6mo_age=_AGE))
    lines = [ln for ln in capsys.readouterr().out.splitlines() if "6-month S&P age" in ln]
    assert lines and not any("benchmark age" in ln for ln in lines)


# ═════════════════════ C8 sibling: the red failure line's kept-leg wording ═══════════
_RO = {"text": "Risk-off de-risk check couldn't run: VIX couldn't be read.",
       "short": "de-risk check couldn't run"}


def test_failure_line_appends_only_dropped_legs_and_never_a_kept_leg_sentence(monkeypatch):
    # No kept-leg text is ever appended to the red failure line (only `benchmark_age.note(
    # dropped, icon=False)`), so there is no `trims_armed=False` variant to use there.
    stale = c8._VIX_DROPPED + c8._SPY_KEPT
    rc, sent, renders, notified = c8._run_pm(
        monkeypatch, c8._payload(alerts=[c8._BREACH], risk_off_unchecked=_RO, benchmark_stale=stale))
    detail = str(notified[0][1])
    assert "risk_off_unchecked -- " + _RO["text"] + " " + ba.note(c8._VIX_DROPPED, icon=False) in detail
    assert "reads risk-off" not in detail
    assert "before acting on a de-risk trim" not in detail
    assert "yourself" not in detail

"""R7 C7: one meaning of `followed_signal` (the journal stores TEXT), and the Debrief's
held-build baseline + unread macro calendar.

Fed the STORED shapes ("yes", "no", "discretionary", None, "YES ") as well as bools.
"""

from datetime import date

import pandas as pd
import pytest

from stock_analyzer import decision_journal, entry_day_view, evening_debrief as ed
from stock_analyzer import trade_review


# ── A. followed_signal: text and bool read the same ──────────────────────────

_STORED = [
    ("yes", "app_followed"), ("YES ", "app_followed"), (" Yes", "app_followed"),
    (True, "app_followed"),
    ("no", "deviated"), ("No", "deviated"), (False, "deviated"),
    ("discretionary", "discretionary"), ("", "discretionary"), (None, "discretionary"),
    (float("nan"), "discretionary"), ("maybe", "discretionary"),
]


@pytest.mark.parametrize("value,category", _STORED)
def test_trade_review_classify_reads_stored_text_and_bool(value, category):
    assert trade_review._classify(value) == category


def _trade(fs, action="SELL", tk="AAA"):
    return {"id": 1, "ticker": tk, "action": action, "shares": 1.0, "price": 10.0,
            "cost_basis": 9.0, "realized_pnl": 1.0, "trigger_type": "",
            "signal_seen": "", "followed_signal": fs, "notes": "",
            "traded_at": pd.Timestamp("2026-12-11 15:00")}


def _summary(values):
    rows = [_trade(v) for v in values]
    df = pd.DataFrame(rows)
    today = ed._trades_today(df, date(2026, 12, 11))
    return ed._today_summary(today)


def test_debrief_summary_counts_stored_text():
    s = _summary(["yes", "YES ", "no", "discretionary", None, "no "])
    assert (s["n_followed"], s["n_deviated"]) == (2, 2)


def test_debrief_summary_counts_bools_the_same():
    s = _summary([True, True, False, None])
    assert (s["n_followed"], s["n_deviated"]) == (2, 1)


def test_debrief_summary_sell_marked_yes_counts_as_followed():
    # Owner 2026-12-09: no exclusion for a SELL.
    rows = [_trade("yes", action="SELL"), _trade("yes", action="BUY")]
    today = ed._trades_today(pd.DataFrame(rows), date(2026, 12, 11))
    assert ed._today_summary(today)["n_followed"] == 2


def _journal(fs_values):
    rows = []
    for i, fs in enumerate(fs_values):
        rows.append({"ticker": f"T{i}", "action": "SELL", "realized_pnl": 10.0 * (i + 1) * (1 if i % 2 == 0 else -1),
                     "signal_seen": "", "followed_signal": fs, "deviation_reason": "",
                     "lesson": f"lesson {i}", "lesson_category": "",
                     "traded_at": "2026-12-01"})
    return pd.DataFrame(rows)


def test_decision_journal_stored_text_unchanged():
    # i=0 yes +10, i=1 no -20, i=2 YES  +30, i=3 discretionary, i=4 None
    p = decision_journal.compute_patterns(
        _journal(["yes", "no", "YES ", "discretionary", None]))
    assert p["total_with_context"] == 3
    assert (p["followed_wins"], p["followed_losses"]) == (2, 0)
    assert (p["ignored_wins"], p["ignored_losses"]) == (0, 1)
    assert [x["followed"] for x in p["lessons"]].count("yes") == 2
    assert [x["followed"] for x in p["lessons"]].count("no") == 1
    assert all(x["followed"] in ("yes", "no") for x in p["lessons"])


def test_decision_journal_bool_reads_like_the_text():
    text = decision_journal.compute_patterns(_journal(["yes", "no", "yes"]))
    real = decision_journal.compute_patterns(_journal([True, False, True]))
    for k in ("total_with_context", "followed_wins", "followed_losses", "followed_pnl",
              "ignored_wins", "ignored_losses", "ignored_pnl"):
        assert text[k] == real[k]


def test_decision_journal_only_discretionary_is_empty():
    p = decision_journal.compute_patterns(_journal(["discretionary", None, ""]))
    assert p["total_with_context"] == 0


# ── B1. entry_day_view.hold_kind is public and never raises ──────────────────

def test_hold_kind_public_and_private_alias():
    assert entry_day_view._hold_kind is entry_day_view.hold_kind
    assert entry_day_view.hold_kind({"check": "tone_not_today", "phase": "after_close"}) == "after_close"
    assert entry_day_view.hold_kind({"check": "trend"}) == "trend"


@pytest.mark.parametrize("bad", [None, "x", 5, [], ["check"], {"check": 3}, {}])
def test_hold_kind_never_raises_on_a_non_dict(bad):
    assert entry_day_view.hold_kind(bad) is None


# ── B2. held_baseline ────────────────────────────────────────────────────────

def _brief_with_hold(hold):
    return {"grow_today": {"new_picks": [], "add_positions": [],
                           "composite_skipped": [], "entry_hold": hold}}


_PHASES = [
    ("pre_open", "before the open"),
    ("after_close", "after the close"),
    ("closed_day", "while the market was closed"),
    ("earlier_day", "an earlier day"),
]


@pytest.mark.parametrize("phase,label", _PHASES)
def test_held_baseline_phase_text(phase, label):
    b = _brief_with_hold({"check": "tone_not_today", "phase": phase, "reason": "r"})
    out = ed._plan_vs_reality(b, [], {})["held_baseline"]
    assert out == (f"Your latest Home build is from {label}, so Grow Today was held "
                   "and today's picks can't be graded from it.")


@pytest.mark.parametrize("check", ["macro_unread", "trades_unread", "tone_unread",
                                   "trend_unread"])
def test_held_baseline_unread_kinds_use_the_short_reason(check):
    b = _brief_with_hold({"check": check, "reason": "  The macro calendar was unread.  "})
    out = ed._plan_vs_reality(b, [], {})["held_baseline"]
    assert out == ("Grow Today was held in your latest Home build "
                   "(The macro calendar was unread), so today's picks can't be graded from it.")


@pytest.mark.parametrize("check", ["macro_unread", "trades_unread"])
@pytest.mark.parametrize("phase,label", _PHASES)
def test_held_baseline_phase_wins_over_an_unread_kind(check, phase, label):
    b = _brief_with_hold({"check": check, "phase": phase,
                          "reason": "The macro calendar was unread."})
    out = ed._plan_vs_reality(b, [], {})["held_baseline"]
    assert out == (f"Your latest Home build is from {label}, so Grow Today was held "
                   "and today's picks can't be graded from it.")


@pytest.mark.parametrize("phase", [None, "", "soon", 5])
def test_held_baseline_unknown_phase_on_an_unread_kind_names_the_reason(phase):
    b = _brief_with_hold({"check": "macro_unread", "phase": phase, "reason": "Unread."})
    out = ed._plan_vs_reality(b, [], {})["held_baseline"]
    assert out == ("Grow Today was held in your latest Home build (Unread), "
                   "so today's picks can't be graded from it.")


@pytest.mark.parametrize("reason", [None, "", "   ", ".", 7])
def test_held_baseline_unread_without_a_reason_drops_the_parentheses(reason):
    b = _brief_with_hold({"check": "macro_unread", "reason": reason})
    out = ed._plan_vs_reality(b, [], {})["held_baseline"]
    assert out == ("Grow Today was held in your latest Home build, "
                   "so today's picks can't be graded from it.")


def test_held_baseline_trend_hold_keeps_todays_text():
    b = _brief_with_hold({"check": "trend", "reason": "S&P 500 trend"})
    assert ed._plan_vs_reality(b, [], {})["held_baseline"] is None


@pytest.mark.parametrize("brief", [
    None, {}, {"grow_today": None}, {"grow_today": {}},
    {"grow_today": {"entry_hold": None}}, {"grow_today": {"entry_hold": "held"}},
    {"grow_today": {"entry_hold": {"check": "something_new"}}},
    {"grow_today": {"entry_hold": {"check": "tone_not_today"}}},   # legacy: no phase
    {"grow_today": []},
])
def test_held_baseline_is_none_on_every_other_shape(brief):
    out = ed._plan_vs_reality(brief, [], {})
    assert "held_baseline" in out and out["held_baseline"] is None


def test_held_baseline_present_on_every_return_path_of_the_build():
    b = ed.build_evening_debrief(None, None, None, None, [], date(2026, 12, 11))
    assert b["plan_vs_reality"]["held_baseline"] is None
    hold = {"check": "tone_not_today", "phase": "after_close"}
    b = ed.build_evening_debrief(_brief_with_hold(hold), None, None, None, [],
                                 date(2026, 12, 11))
    assert "after the close" in b["plan_vs_reality"]["held_baseline"]


# ── B3. an unread macro calendar is not "no events" ──────────────────────────

def test_tomorrow_setup_none_macro_says_it_could_not_be_read():
    s = ed._tomorrow_setup(None, None, date(2026, 12, 11))
    assert s["macro_unread"] is True
    assert s["macro_note"] == "Macro calendar couldn't be read"
    assert s["macro_tomorrow"] == []


def test_tomorrow_setup_empty_macro_keeps_todays_behaviour():
    s = ed._tomorrow_setup([], None, date(2026, 12, 11))
    assert s["macro_unread"] is False and s["macro_note"] is None
    assert s["macro_tomorrow"] == []


def test_tomorrow_setup_events_still_listed():
    ev = [{"date": "2026-12-14", "event": "CPI", "impact": "high", "time": "8:30",
           "category": "inflation", "playbook_note": "n"}]
    s = ed._tomorrow_setup(ev, None, date(2026, 12, 11))   # Fri -> next trading day Mon
    assert s["macro_unread"] is False and s["macro_note"] is None
    assert [e["event"] for e in s["macro_tomorrow"]] == ["CPI"]


def test_build_passes_the_unread_calendar_through():
    b = ed.build_evening_debrief(None, None, None, None, None, date(2026, 12, 11))
    assert b["tomorrow_setup"]["macro_note"] == "Macro calendar couldn't be read"


# ── the app wiring (source tests: no test imports app.py) ────────────────────

def _app_src():
    import pathlib
    return (pathlib.Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")


def test_the_debrief_and_ticker_history_badges_read_through_normalise():
    src = _app_src()
    assert "_followed_normalise(t.get(\"followed_signal\"))" in src
    assert "_followed_normalise(_pt_ep.get(\"followed_signal\"))" in src
    assert 't.get("followed_signal") is True' not in src
    assert '_pt_ep.get("followed_signal")\n' not in src


def test_the_debrief_renders_the_held_baseline_and_the_macro_note():
    src = _app_src()
    assert '_ed_pvr.get("held_baseline")' in src
    assert '_ed_tom.get("macro_note")' in src


def test_intraday_failure_is_not_cached_and_reads_as_none():
    src = _app_src()
    assert "def _ed_fetch_intraday_cached(" in src
    assert 'raise RuntimeError("no intraday move could be read")' in src
    assert "Today's move couldn't be read for these names" in src


def test_the_track_record_says_what_followed_means_for_a_sell():
    assert "For a sell, 'followed' includes acting on the app's stop or exit rule." in _app_src()

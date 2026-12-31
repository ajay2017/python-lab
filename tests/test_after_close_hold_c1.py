"""Round (b) C1 (docs/plans/grow-not-buying-day.md section 1.2 / 1.4 / 5; owner fix (a),
2026-11-30): Grow Today HOLDS every pick, ETF pick and add once a trading day's session
has closed (16:00 ET, or the NYSE_EARLY_CLOSES half-day close), exactly as before the
open.  The hold is `tone_freshness._not_today_hold`'s new after-close branch
(`tone_not_today`, phase `after_close`), judged on `session_phase`.

Covers: `session_phase.phase` / `rerun_due`, the after-close hold's time-context matrix,
the agreement property between the two modules, the full Brief at the close, the unread
merge, the macro / journal phase copy, the trend clause variant, `_CLEARS_UNREAD`, the
`redeploy_grow_hold` cases and the app.py wiring pins.  No network, no DB."""
import ast
import json
import pathlib
from datetime import date, datetime, timedelta, timezone
from unittest import mock
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import gate_ledger, journal_read, macro_read, session_label
from stock_analyzer import session_phase as sp
from stock_analyzer import tone_freshness as tf
from stock_analyzer import trade_entry_checks
from stock_analyzer import trend_hold as th
from tests._ast_cache import shared_tree, source_segment
from tests.test_entry_hold_c4b import _PICK_LISTS, _read, _run, _scn

pytestmark = pytest.mark.fast

ET = ZoneInfo("America/New_York")
UTC = timezone.utc
ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")


def _et(y, m, d, hh, mm, ss=0):
    return datetime(y, m, d, hh, mm, ss, tzinfo=ET)


def _mc(read_at=None, **kw):
    c = {"tone": "bull", "sp500_pct": 0.8, "nasdaq_pct": 1.0, "leading_sectors": [],
         "tone_available": True}
    if read_at is not None:
        c["tone_read_at"] = read_at
    c.update(kw)
    return c


def _hold(t, day=None):
    return tf.grow_entry_hold(_mc(t), day or t.date())


def _ts(as_of, available=True):
    return {"tone": "bull", "sp500_pct": 0.8, "available": available, "source": "home",
            "as_of": as_of, "why": None, "home_read_at": None}


# ═════════════════════ session_phase.phase ════════════════════════════════════
@pytest.mark.parametrize("t,expected", [
    (_et(2026, 12, 1, 9, 29, 59), "pre_open"),
    (_et(2026, 12, 1, 9, 30, 0), "open"),
    (_et(2026, 12, 1, 15, 59, 59), "open"),
    (_et(2026, 12, 1, 16, 0, 0), "after_close"),
    (_et(2026, 12, 1, 23, 59, 59), "after_close"),
    (_et(2026, 12, 5, 10, 0), "closed_day"),                   # Saturday
    (_et(2026, 11, 26, 11, 0), "closed_day"),                  # Thanksgiving
    (_et(2026, 12, 24, 12, 59, 59), "open"),                   # half day
    (_et(2026, 12, 24, 13, 0, 0), "after_close"),
    (_et(2026, 11, 27, 13, 0, 0), "after_close"),
    (datetime(2026, 12, 1, 21, 0, tzinfo=UTC), "after_close"),  # 16:00 EST, converted to ET
])
def test_phase_names(t, expected):
    assert sp.phase(t)["phase"] == expected


def test_phase_keys_and_values_on_a_regular_day():
    p = sp.phase(_et(2026, 12, 1, 20, 44))
    assert p["phase"] == "after_close"
    assert p["session"] == date(2026, 12, 1)
    assert p["next_session"] == date(2026, 12, 2)
    assert p["close_et"] == _et(2026, 12, 1, 16, 0)
    assert set(p) == {"phase", "session", "close_et", "next_session"}


def test_phase_pre_open_and_closed_day_sessions():
    pre = sp.phase(_et(2026, 12, 1, 8, 0))
    assert pre["session"] == date(2026, 11, 30) and pre["next_session"] == date(2026, 12, 2)
    sat = sp.phase(_et(2026, 12, 5, 10, 0))
    assert sat["session"] == date(2026, 12, 4) and sat["next_session"] == date(2026, 12, 7)
    assert sat["close_et"] is None


@pytest.mark.parametrize("bad", [None, "x", 5, datetime(2026, 12, 1, 16, 30), date(2026, 12, 1), []])
def test_phase_bad_input_is_unknown_and_never_raises(bad):
    assert sp.phase(bad)["phase"] == "unknown"


def test_phase_never_raises_when_the_calendar_raises():
    with mock.patch.object(trade_entry_checks, "session_hours", side_effect=RuntimeError("boom")):
        assert sp.phase(_et(2026, 12, 1, 16, 30))["phase"] == "unknown"


# ═════════════════════ rerun_due ══════════════════════════════════════════════
def test_rerun_due_across_the_close_fires_once():
    built = _et(2026, 12, 1, 15, 58)
    now = _et(2026, 12, 1, 16, 0)
    assert sp.rerun_due(built, now, None) is True
    key = sp.rerun_key(built, now)
    assert key is not None
    assert sp.rerun_due(built, now, key) is False                       # already fired
    assert sp.rerun_due(built, _et(2026, 12, 1, 16, 1), key) is False  # same (built, phase)


def test_rerun_due_same_phase_is_false():
    assert sp.rerun_due(_et(2026, 12, 1, 16, 1), _et(2026, 12, 1, 16, 5), None) is False
    assert sp.rerun_due(_et(2026, 12, 1, 10, 0), _et(2026, 12, 1, 15, 59, 59), None) is False


def test_rerun_due_across_the_open_and_a_half_day_close():
    assert sp.rerun_due(_et(2026, 12, 1, 9, 20), _et(2026, 12, 1, 9, 31), None) is True
    assert sp.rerun_due(_et(2026, 12, 24, 12, 55), _et(2026, 12, 24, 13, 0), None) is True
    assert sp.rerun_due(_et(2026, 12, 24, 12, 55), _et(2026, 12, 24, 12, 59, 59), None) is False


def test_rerun_due_weekend_after_a_friday_close_build():
    built = _et(2026, 12, 4, 16, 30)
    sat = _et(2026, 12, 5, 10, 0)
    assert sp.rerun_due(built, sat, None) is True
    assert sp.phase(built)["phase"] != sp.phase(sat)["phase"]
    assert (sp.phase(built)["phase"], sp.phase(built)["session"]) != \
        (sp.phase(sat)["phase"], sp.phase(sat)["session"])


def test_rerun_due_a_new_phase_for_the_same_build_fires_again():
    built = _et(2026, 12, 1, 8, 0)
    k_open = sp.rerun_key(built, _et(2026, 12, 1, 9, 31))
    assert sp.rerun_due(built, _et(2026, 12, 1, 16, 0), k_open) is True


@pytest.mark.parametrize("built,now", [
    (datetime(2026, 12, 1, 15, 58), _et(2026, 12, 1, 16, 0)),
    (_et(2026, 12, 1, 15, 58), datetime(2026, 12, 1, 16, 0)),
    (None, _et(2026, 12, 1, 16, 0)),
    (_et(2026, 12, 1, 15, 58), None),
    ("x", "y"),
])
def test_rerun_due_naive_or_garbage_is_false(built, now):
    assert sp.rerun_due(built, now, None) is False


def test_rerun_due_never_raises_on_a_garbage_last_fired():
    assert sp.rerun_due(_et(2026, 12, 1, 15, 58), _et(2026, 12, 1, 16, 0), object()) is True


# ═════════════════════ the after-close hold: time-context matrix ═══════════════
def test_regular_day_boundaries():
    d = date(2026, 12, 1)
    pre = _hold(_et(2026, 12, 1, 9, 29, 59))
    assert pre["check"] == "tone_not_today" and pre["phase"] == "pre_open"
    assert _hold(_et(2026, 12, 1, 9, 30, 0)) is None
    assert _hold(_et(2026, 12, 1, 15, 59, 59)) is None
    for t in (_et(2026, 12, 1, 16, 0, 0), _et(2026, 12, 1, 20, 44), _et(2026, 12, 1, 23, 59, 59)):
        h = tf.grow_entry_hold(_mc(t), d)
        assert h["check"] == "tone_not_today" and h["phase"] == "after_close", t
        assert h["reason"] == "today's session has closed"
        assert h["clears_when"] == "on Wed Dec 2 after the open"
        assert h["banner"] == ("⏸ No new picks, ETF picks or adds yet: today's session has "
                               "closed. They return on Wed Dec 2 after the open.")
        assert h["session"] == "2026-12-01"
        assert json.loads(json.dumps(h)) == h
        assert all(v is None or isinstance(v, str) for v in h.values())
        assert set(h) == {"check", "reason", "clears_when", "banner", "session", "phase"}


@pytest.mark.parametrize("t,clears", [
    (_et(2026, 12, 24, 13, 0, 0), "on Mon Dec 28 after the open"),   # half day, 12-25 holiday
    (_et(2026, 12, 24, 15, 30), "on Mon Dec 28 after the open"),
    (_et(2026, 11, 27, 13, 0, 0), "on Mon Nov 30 after the open"),   # day after Thanksgiving
    (_et(2026, 11, 25, 16, 0, 0), "on Fri Nov 27 after the open"),   # Thanksgiving eve
    (_et(2026, 12, 31, 16, 0, 0), "on Mon Jan 4 after the open"),    # 2027-01-01 is a holiday
    (_et(2026, 12, 4, 16, 30), "on Mon Dec 7 after the open"),       # Friday
])
def test_after_close_clears_on_the_next_session(t, clears):
    h = _hold(t)
    assert h["phase"] == "after_close" and h["clears_when"] == clears


def test_half_day_boundary():
    assert _hold(_et(2026, 12, 24, 12, 59, 59)) is None
    assert _hold(_et(2026, 12, 24, 13, 0, 0))["phase"] == "after_close"
    assert _hold(_et(2026, 11, 27, 12, 59, 59)) is None


@pytest.mark.parametrize("utc_t,held", [
    (datetime(2026, 11, 2, 21, 0, 0, tzinfo=UTC), True),     # Mon after fall-back: 16:00 EST
    (datetime(2026, 11, 2, 20, 59, 59, tzinfo=UTC), False),
    (datetime(2026, 10, 30, 20, 0, 0, tzinfo=UTC), True),    # Fri before fall-back: 16:00 EDT
    (datetime(2026, 10, 30, 19, 59, 59, tzinfo=UTC), False),
    (datetime(2026, 3, 9, 20, 0, 0, tzinfo=UTC), True),      # Mon after spring-forward
    (datetime(2026, 3, 9, 19, 59, 59, tzinfo=UTC), False),
])
def test_dst_boundaries_are_judged_in_et(utc_t, held):
    et_t = utc_t.astimezone(ET)
    h = tf.grow_entry_hold(_mc(utc_t), et_t.date())
    assert (h is not None and h["phase"] == "after_close") is held


def test_weekend_and_earlier_day_branches_keep_their_wording_and_gain_a_phase():
    sat = _hold(_et(2026, 12, 5, 10, 0))
    assert sat["phase"] == "closed_day" and "market is closed today" in sat["reason"]
    assert sat["clears_when"] == "on Mon Dec 7 after the open"
    # a Fri 23:59:59 read seen on Saturday: the earlier-day branch, not the after-close one
    old = tf.grow_entry_hold(_mc(_et(2026, 12, 4, 23, 59, 59)), date(2026, 12, 5))
    assert old["phase"] == "earlier_day" and "earlier day" in old["reason"]
    assert old["clears_when"] == tf.CLEARS_READ_AGAIN
    later = tf.grow_entry_hold(_mc(_et(2026, 12, 2, 10, 0)), date(2026, 12, 1))
    assert later["phase"] == "earlier_day" and "a different day" in later["reason"]


def test_bad_input_fails_closed():
    d = date(2026, 12, 1)
    for bad in (datetime(2026, 12, 1, 16, 30), "16:30", None, 1.5):
        ctx = _mc()
        ctx["tone_read_at"] = bad                       # present but not an aware datetime
        h = tf.grow_entry_hold(ctx, d)
        assert h["check"] == "tone_unread"
    with mock.patch.object(trade_entry_checks, "session_hours", side_effect=RuntimeError("x")):
        h = tf.grow_entry_hold(_mc(_et(2026, 12, 1, 10, 0)), d)
        assert h["check"] == "tone_unread"
        h = tf.grow_entry_hold(_mc(_et(2026, 12, 1, 16, 30)), d)
        assert h["check"] == "tone_unread"


def test_now_et_is_used_when_aware_and_ignored_when_naive():
    read, d = _et(2026, 12, 1, 15, 55), date(2026, 12, 1)
    assert tf._not_today_hold(read, d) is None
    assert tf._not_today_hold(read, d, _et(2026, 12, 1, 15, 59, 59)) is None
    h = tf._not_today_hold(read, d, _et(2026, 12, 1, 16, 0))
    assert h["phase"] == "after_close"
    assert tf._not_today_hold(read, d, datetime(2026, 12, 1, 18, 0)) is None     # naive: ignored
    # a UTC "now" is converted to ET first
    assert tf._not_today_hold(read, d, datetime(2026, 12, 1, 21, 0, tzinfo=UTC))["phase"] == "after_close"


_DAYS = [date(2026, 12, 1), date(2026, 12, 24), date(2026, 11, 27), date(2026, 11, 25),
         date(2026, 12, 31), date(2026, 12, 4), date(2026, 12, 5), date(2026, 11, 2),
         date(2026, 10, 30), date(2026, 3, 9), date(2026, 11, 26), date(2026, 12, 6)]


def test_agreement_property_over_a_minute_grid():
    """`_not_today_hold(t, t.date()) is None` exactly when `phase(t)` is "open"."""
    bad = []
    for d in _DAYS:
        base = datetime(d.year, d.month, d.day, tzinfo=ET)
        for m in range(0, 24 * 60):
            t = base.replace(hour=m // 60, minute=m % 60)
            free = tf._not_today_hold(t, d) is None
            if free != (sp.phase(t)["phase"] == "open"):
                bad.append(t)
        for s in ((9, 29, 59), (9, 30, 0), (12, 59, 59), (13, 0, 0), (15, 59, 59), (16, 0, 0)):
            t = base.replace(hour=s[0], minute=s[1], second=s[2])
            if (tf._not_today_hold(t, d) is None) != (sp.phase(t)["phase"] == "open"):
                bad.append(t)
    assert bad == []


def test_session_open_agrees_with_the_calendar_open():
    for d in _DAYS:
        hrs = trade_entry_checks.session_hours(d)
        if hrs is not None:
            assert hrs[0].time() == session_label.SESSION_OPEN, d


# ═════════════════════ the full Brief at the close ════════════════════════════
_TODAY_BRIEF = date(2026, 10, 15)


def _brief_read(h, m, s=0, **kw):
    return _read(datetime(2026, 10, 15, h, m, s, tzinfo=ET), **kw)


def test_after_close_bull_day_holds_every_list_and_writes_no_rows():
    g = _run(_scn(), _brief_read(16, 0))
    assert g["entry_hold"]["check"] == "tone_not_today"
    assert g["entry_hold"]["phase"] == "after_close"
    assert g["tone"] == "bull"
    for k in _PICK_LISTS:
        assert g[k] == [], k
    assert gate_ledger.build_suppression_rows(
        g, rec_date=_TODAY_BRIEF, source="app", tone="bull", sp500_pct=0.8) == []


def test_after_close_bear_day_takes_the_bear_branch_with_one_g23_row():
    g = _run(_scn(), _brief_read(16, 0, tone="bear", sp500_pct=-2.0))
    assert g["tone"] == "bear" and g["entry_hold"] is None and g["message"]
    assert g["new_picks"] == []
    rows = gate_ledger.build_suppression_rows(
        g, rec_date=_TODAY_BRIEF, source="app", tone="bear", sp500_pct=-2.0)
    assert [r["gate_id"] for r in rows] == ["G-23"]


def test_one_second_before_the_close_the_brief_is_fully_evaluated():
    g = _run(_scn(), _brief_read(15, 59, 59))
    assert g["entry_hold"] is None
    assert g["new_picks"] and g["add_positions"]


def test_compute_morning_picks_after_the_close_makes_no_picks():
    from stock_analyzer import headless_alert_engine as hae
    ctx = {
        "ok": True, "errors": [],
        "port_df": pd.DataFrame({"Ticker": ["AAPL"], "Market Value": [1000.0]}),
        "held_data": {"AAPL": {}}, "fragility": None, "spy_6mo": None, "spy_1y": None,
        "vix": None, "holdings_df": pd.DataFrame({"Ticker": ["AAPL"]}),
        "trades_df": pd.DataFrame(), "trades_read": True,   # the held set reads today's journal buys
    }
    scanner = pd.DataFrame([{"Ticker": "NVDA", "Score": 90.0, "Price": 100.0, "Signal": "Buy",
                             "Sector": "Technology", "RSI": 60.0, "1M Momentum": 5.0,
                             "Trend": "Up"}])

    def _run_at(read_at):
        mkt = {"tone": "bull", "sp500_pct": 1.0, "nasdaq_pct": 1.0, "leading_sectors": [],
               "tone_available": True, "tone_read_at": read_at}
        with mock.patch.object(hae, "_build_context", return_value=ctx), \
             mock.patch.object(hae, "_read_market_context", return_value=mkt), \
             mock.patch.object(hae, "_read_trend_state", return_value=None), \
             mock.patch.object(hae, "load_bundle", return_value={}), \
             mock.patch("stock_analyzer.data.curate_news_items", return_value=[]), \
             mock.patch("stock_analyzer.macro_calendar.build_macro_calendar", return_value=[]):
            return hae.compute_morning_picks(date(2026, 10, 16), scanner_results=scanner)

    after = _run_at(datetime(2026, 10, 16, 16, 30, tzinfo=ET))
    assert after["picks"] == []
    assert after["grow"]["entry_hold"]["phase"] == "after_close"
    assert after["diag"]["entry_hold"] == "tone_not_today"
    control = _run_at(datetime(2026, 10, 16, 15, 59, 59, tzinfo=ET))
    assert control["grow"]["entry_hold"] is None


# ═════════════════════ unread merge, macro / journal copy ═════════════════════
def test_unread_hold_merges_the_after_close_clears():
    t = _et(2026, 12, 1, 20, 0)
    h = tf.grow_entry_hold(_mc(t, tone_available=False), date(2026, 12, 1))
    assert h["check"] == "tone_unread"
    assert h["clears_when"] == "once the S&P 500 read succeeds, and on Wed Dec 2 after the open"
    assert ("They return once the S&P 500 read succeeds, and on Wed Dec 2 after the open."
            in h["banner"])
    assert h["session"] is None
    assert json.loads(json.dumps(h)) == h


def test_unread_hold_merges_the_pre_open_clears():
    h = tf.grow_entry_hold(_mc(_et(2026, 12, 1, 8, 0), tone_available=False), date(2026, 12, 1))
    assert h["check"] == "tone_unread"
    assert h["clears_when"] == "once the S&P 500 read succeeds, and after the 9:30 AM ET open"


def test_unread_hold_is_unchanged_when_the_time_hold_would_not_fire_or_there_is_no_read_time():
    plain = "once the S&P 500 read succeeds"
    d = date(2026, 12, 1)
    assert tf.grow_entry_hold(_mc(_et(2026, 12, 1, 11, 0), tone_available=False), d)["clears_when"] == plain
    assert tf.grow_entry_hold({"tone_available": False}, d)["clears_when"] == plain
    assert tf.grow_entry_hold(None, d)["clears_when"] == plain
    # a naive read time is not an aware datetime: no merge
    assert tf.grow_entry_hold(_mc(datetime(2026, 12, 1, 20, 0), tone_available=False),
                              d)["clears_when"] == plain
    # an earlier-day read's "read again" clears would only repeat the unread clears
    assert tf.grow_entry_hold(_mc(_et(2026, 11, 30, 11, 0), tone_available=False),
                              d)["clears_when"] == plain


def test_macro_and_journal_holds_copy_the_phase_and_the_clears():
    after = _hold(_et(2026, 12, 1, 20, 0))
    for mod, base in ((macro_read, "when the macro calendar is read again"),
                      (journal_read, "when the trade journal can be read again")):
        h = mod.grow_hold(tone_hold=after)
        assert h["phase"] == "after_close", mod
        assert h["session"] == "2026-12-01"
        assert h["clears_when"] == f"{base}, and on Wed Dec 2 after the open"
        assert "phase" not in mod.grow_hold()                # unmerged: the old five keys
        pre = mod.grow_hold(tone_hold=_hold(_et(2026, 12, 1, 8, 0)))
        assert pre["phase"] == "pre_open"
        unread = mod.grow_hold(tone_hold={"check": "tone_unread", "phase": "after_close"})
        assert "phase" not in unread                         # only a tone_not_today hold merges
        assert json.loads(json.dumps(h)) == h


# ═════════════════════ trend wording ══════════════════════════════════════════
def _result(as_of, label="falling", reason="below both averages"):
    return {"as_of": as_of,
            "indices": [{"symbol": "^GSPC", "label": label, "reason": reason, "confirm_k": 3},
                        {"symbol": "^IXIC", "label": "steady", "reason": "x"}],
            "sectors": [], "not_checked": []}


_NOW_TREND = _et(2026, 12, 1, 10, 0)                                   # as-of Mon 11-30
HOLD_F = th.state_from(_result(date(2026, 11, 30), "falling"), _NOW_TREND)
UNKNOWN = th.state_from(None, _NOW_TREND)


def _grow_with(hold):
    return {"tone": "bull", "entry_hold": hold, "new_picks": [], "add_positions": [],
            "overflow_picks": [], "flat_day_held": []}


def test_trend_clause_after_close_never_forecasts():
    after = _hold(_et(2026, 12, 1, 16, 30))
    out = th.apply_to_grow(_grow_with(after), HOLD_F)
    b = out["entry_hold"]["banner"]
    assert b.startswith(after["banner"])
    assert ("Also held by the market trend: the S&P 500 read Falling (as of Mon Nov 30 close; "
            "today's close is read tomorrow); that hold clears on the first day after an S&P 500 close that reads Steady or "
            "Rising.") in b
    assert "stay held after this clears" not in b
    assert out["entry_hold"]["phase"] == "after_close"
    assert out["entry_hold"]["also_check"] == "trend"
    assert out["trend_held_picks"] == [] and out["trend_held_adds"] == []
    assert out["trend_held_other"] == []


def test_trend_clause_pre_open_and_closed_day_wording_is_unchanged():
    for hold in (_hold(_et(2026, 12, 1, 8, 0)), _hold(_et(2026, 12, 5, 10, 0))):
        out = th.apply_to_grow(_grow_with(hold), HOLD_F)
        assert th.also_clause(HOLD_F) in out["entry_hold"]["banner"]
        assert "stay held after this clears" in out["entry_hold"]["banner"]


def test_trend_unknown_clause_is_the_same_after_close():
    after = _hold(_et(2026, 12, 1, 16, 30))
    out = th.apply_to_grow(_grow_with(after), UNKNOWN)
    assert th.also_clause(UNKNOWN) in out["entry_hold"]["banner"]
    assert out["entry_hold"]["also_check"] == "trend_unread"


def test_also_clause_after_close_variant_is_exposed_and_clear_has_none():
    clear = th.state_from(_result(date(2026, 11, 30), "steady"), _NOW_TREND)
    assert th.also_clause(clear, after_close=True) is None
    assert "stay held" not in th.also_clause(HOLD_F, after_close=True)
    assert "stay held" in th.also_clause(HOLD_F)


def test_clears_unread_new_wording():
    assert th._CLEARS_UNREAD == ("the S&P 500 trend can be read — re-checked within a few "
                                 "minutes when you open this page")
    assert "re-checked every time you open this page" not in th.grow_hold(UNKNOWN)["banner"]
    assert "re-checked within a few minutes when you open this page" in th.grow_hold(UNKNOWN)["banner"]


# ═════════════════════ redeploy_grow_hold ═════════════════════════════════════
_D = date(2026, 12, 1)
_HOME_PRE = _hold(_et(2026, 12, 1, 8, 0))
_HOME_UNREAD = tf.grow_entry_hold({"tone_available": False}, _D)


def test_redeploy_case_1_a_home_unread_hold_passes_through():
    assert tf.redeploy_grow_hold(_HOME_UNREAD, _ts(_et(2026, 12, 1, 16, 30)), _D,
                                 now_et=_et(2026, 12, 1, 17, 0)) is _HOME_UNREAD


def test_redeploy_case_2_a_home_time_hold_with_no_usable_page_read_stands():
    assert tf.redeploy_grow_hold(_HOME_PRE, None, _D, now_et=_et(2026, 12, 1, 20, 0)) is _HOME_PRE
    assert tf.redeploy_grow_hold(_HOME_PRE, _ts(_et(2026, 12, 1, 10, 0), available=False), _D,
                                 now_et=_et(2026, 12, 1, 20, 0)) is _HOME_PRE


def test_redeploy_case_3_own_none_drops_a_stale_home_hold():
    assert tf.redeploy_grow_hold(_HOME_PRE, _ts(_et(2026, 12, 1, 10, 0)), _D,
                                 now_et=_et(2026, 12, 1, 12, 0)) is None
    assert tf.redeploy_grow_hold(_HOME_PRE, _ts(_et(2026, 12, 1, 10, 0)), _D) is None


def test_redeploy_case_4_a_different_phase_replaces_home_with_the_pages_own_hold():
    h = tf.redeploy_grow_hold(_HOME_PRE, _ts(_et(2026, 12, 1, 10, 0)), _D,
                              now_et=_et(2026, 12, 1, 20, 0))
    assert h["phase"] == "after_close" and h["clears_when"] == "on Wed Dec 2 after the open"
    assert h is not _HOME_PRE


def test_redeploy_case_5_the_same_phase_keeps_homes_hold_and_its_trend_note():
    home = dict(_HOME_PRE, also_check="trend")
    assert tf.redeploy_grow_hold(home, _ts(_et(2026, 12, 1, 9, 0)), _D,
                                 now_et=_et(2026, 12, 1, 9, 10)) is home
    ac = _hold(_et(2026, 12, 1, 16, 30))
    assert tf.redeploy_grow_hold(ac, _ts(_et(2026, 12, 1, 10, 0)), _D,
                                 now_et=_et(2026, 12, 1, 17, 0)) is ac


def test_redeploy_case_6_no_home_hold_judges_the_page_read_on_now():
    # a Home build at 15:00 (no hold), the page's read 15:55, seen at 16:20
    h = tf.redeploy_grow_hold(None, _ts(_et(2026, 12, 1, 15, 55)), _D, now_et=_et(2026, 12, 1, 16, 20))
    assert h["check"] == "tone_not_today" and h["phase"] == "after_close"
    # without a clock the read's own time decides (as before)
    assert tf.redeploy_grow_hold(None, _ts(_et(2026, 12, 1, 15, 55)), _D) is None
    assert tf.redeploy_grow_hold(None, _ts(_et(2026, 12, 1, 16, 30)), _D)["phase"] == "after_close"
    # an unusable page read has its own wording: no hold here
    assert tf.redeploy_grow_hold(None, None, _D, now_et=_et(2026, 12, 1, 17, 0)) is None
    assert tf.redeploy_grow_hold(None, _ts(_et(2026, 12, 1, 10, 0), available=False), _D,
                                 now_et=_et(2026, 12, 1, 17, 0)) is None


def test_redeploy_an_exception_fails_closed_with_an_unread_style_hold():
    with mock.patch.object(trade_entry_checks, "session_hours", side_effect=RuntimeError("x")):
        h = tf.redeploy_grow_hold(None, _ts(_et(2026, 12, 1, 10, 0)), _D,
                                  now_et=_et(2026, 12, 1, 12, 0))
    assert h is not None and h["check"] == "tone_unread"
    assert h["banner"] and h["clears_when"]
    h2 = tf.redeploy_grow_hold(None, _ts(_et(2026, 12, 1, 10, 0)), "not a date")
    assert h2 is None or h2["check"] in ("tone_unread", "tone_not_today")


def test_redeploy_matches_grow_entry_hold_after_the_close():
    t = _et(2026, 12, 1, 16, 30)
    assert tf.redeploy_grow_hold(None, _ts(t), _D) == tf.grow_entry_hold(_mc(t), _D)


# ═════════════════════ wiring pins (both ends) ════════════════════════════════
def _app_fn(name):
    tree = shared_tree(ROOT / "app.py")
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def test_pin_synth_sig_carries_the_phase_term_and_the_schema_is_49():
    tree = shared_tree(ROOT / "app.py")
    assigns = [n for n in ast.walk(tree) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_synth_sig" for t in n.targets)]
    assert assigns
    seg = source_segment(_APP, assigns[0])
    assert "session_phase.phase(" in seg
    assert "session_label.price_move_session(" in seg
    i = _APP.index("_SYNTH_SCHEMA_VER = ")
    line = _APP[i:_APP.index("\n", i)]
    assert line.startswith("_SYNTH_SCHEMA_VER = 93  # bumped: ")
    assert "; was 48: Grow Today may be held by the S&P 500 trend" in line


def test_pin_the_watchdog_calls_rerun_due_before_its_market_hours_gate():
    fn = _app_fn("_brief_freshness_watchdog")
    seg = source_segment(_APP, fn)
    assert "session_phase.rerun_due(" in seg
    assert seg.index("session_phase.rerun_due(") < seg.index("market_status()")
    assert seg.index("session_phase.rerun_due(") < seg.index("BRIEF_AUTO_REFRESH_MINUTES")
    assert '_refresh_gate("data")' in seg[seg.index("session_phase.rerun_due("):
                                          seg.index("market_status()")]
    assert "_brief_auto_refresh_nonce" in seg
    # the phase basis is the signature's clock, not the build finish time (Opus review C1)
    assert 'st.session_state.get("_brief_phase_basis_at") or _wd_built_at' in seg
    assert "session_phase.rerun_due(_wd_basis," in seg and "session_phase.rerun_key(_wd_basis," in seg


def test_pin_one_clock_feeds_the_signature_and_the_phase_basis():
    i = _APP.index("    _sig_now = _now_et()")
    j = _APP.index("    _synth_sig = (")
    assert i < j
    assert "session_label.price_move_session(_sig_now)" in _APP
    assert "session_phase.phase(_sig_now)" in _APP
    assert 'st.session_state["_brief_phase_basis_at"] = _sig_now' in _APP


def test_a_build_straddling_the_close_reruns_once_from_its_basis():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    basis = datetime(2026, 12, 1, 15, 59, 40, tzinfo=et)     # keyed while open
    built = datetime(2026, 12, 1, 16, 0, 10, tzinfo=et)      # finished after the close
    now = datetime(2026, 12, 1, 16, 1, tzinfo=et)
    assert sp.rerun_due(built, now, None) is False  # the bug: finish time hides the flip
    assert sp.rerun_due(basis, now, None) is True
    key = sp.rerun_key(basis, now)
    assert sp.rerun_due(basis, now, key) is False   # once only


def test_pin_both_redeploy_callers_pass_now_et():
    tree = shared_tree(ROOT / "app.py")
    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "redeploy_grow_hold"]
    assert len(calls) == 2
    for c in calls:
        kw = {k.arg: k.value for k in c.keywords}
        assert "now_et" in kw
        assert ast.unparse(kw["now_et"]) == "_now_et()"


def test_session_phase_is_pure_and_registered():
    import sys
    src = (ROOT / "stock_analyzer" / "session_phase.py").read_text(encoding="utf-8")
    mods = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Import):
            mods.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            mods.add((n.module or "").split(".")[0])
    assert not mods & {"streamlit", "requests", "yfinance", "supabase", "app"}
    assert "stock_analyzer.db" not in src and "import db" not in src
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/session_phase.py" in p._GATE_FILES
    from tests.test_margin import _GATE_MODULES
    assert "stock_analyzer.session_phase" in _GATE_MODULES

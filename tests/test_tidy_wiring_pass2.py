"""Tidy batch, pass 2 (app.py wiring) of WatchlistOfflineMislabel, HeldFlatOverflowHeaders,
TrendAsOfEveningWording (Watchlist leg) and ToneExceptNoReadAt (docs/bug-register.md).

The pure helpers are tested in test_watchlist_offline.py / test_trend_hold_evening_wording.py;
this file pins the app.py wiring no test imports (AST / source) and the pure behaviour the
wiring leans on: `watchlist_offline.todays_risk_coverage`, `entry_eligibility.watchlist_banner(
after_close=)`, and that a FAILED market context that carries a read time still reads as
unread everywhere.  No network, no DB."""
import ast
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import entry_eligibility as ee
from stock_analyzer import tone_freshness as tf
from stock_analyzer import trend_hold as th
from stock_analyzer import watchlist_offline as wo
from tests._ast_cache import shared_tree, source_segment

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
APP = (ROOT / "app.py").read_text(encoding="utf-8")
ET = ZoneInfo("America/New_York")


def _tree():
    return shared_tree(ROOT / "app.py")


def _fn(name):
    return next(n for n in ast.walk(_tree())
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)


# ═════ WatchlistOfflineMislabel: the page and the Analysis note ═════
def test_the_watchlist_page_names_the_cause_through_decide():
    assert "watchlist_offline.decide(" in APP
    assert "Visit the Portfolio page first to rebuild the briefing" not in APP
    assert "Today's Brief offline" not in APP          # the wording lives in watchlist_offline
    i = APP.index("watchlist_offline.decide(")
    seg = APP[i - 200:i + 900]
    # the three inputs are the three terms of the old flag, read the same way
    assert 'st.session_state.get("_daily_brief_offline", False)' in seg
    assert "grow_sectors=_wl_grow_sectors_raw" in seg
    assert 'st.session_state.get("_risk_high_alerts_cache")' in seg
    assert "risk_coverage=watchlist_offline.todays_risk_coverage(" in seg
    assert '" ".join(_wl_offline["lines"]).replace("$", "\\\\$")' in seg   # $ escaped


def test_the_decide_call_takes_the_three_cause_inputs_and_the_old_flag_is_gone():
    assert "_wl_brief_offline" not in APP          # the merged flag is dead; decide() replaced it
    i = APP.index("watchlist_offline.decide(")
    call = ast.parse(APP[i:].split("\n    if _wl_offline is not None:")[0].strip())
    kw = {k.arg: ast.unparse(k.value) for k in call.body[0].value.keywords}
    assert kw["brief_offline"] == "st.session_state.get('_daily_brief_offline', False)"
    assert kw["grow_sectors"] == "_wl_grow_sectors_raw"
    assert kw["risk_high_alerts"] == "st.session_state.get('_risk_high_alerts_cache')"


def test_both_coverage_call_sites_pass_the_coordination_epoch():
    # Watchlist, Analysis and (since sell-check 3C C3) 🔗 Risk Analysis' banner / plan.
    calls = [n for n in ast.walk(_tree())
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "todays_risk_coverage"]
    assert len(calls) == 3
    for c in calls:
        assert [ast.unparse(k.value) for k in c.keywords if k.arg == "epoch"] == ["_coord_epoch()"]


def test_analysis_trade_plan_uses_the_context_note():
    assert "watchlist_offline.analysis_context_note(" in APP
    assert "visit the Portfolio page first" not in APP.lower()
    i = APP.index("watchlist_offline.analysis_context_note(")
    seg = APP[i - 200:i + 700]
    assert "port_risk=_sa_port_risk" in seg
    assert "risk_coverage=watchlist_offline.todays_risk_coverage(" in seg
    assert "if _wo_note is not None:" in seg and "st.info(_wo_note)" in seg


def test_home_synth_bundle_stores_risk_coverage_beside_port_risk():
    assert '"risk_coverage": _risk_coverage,   # travels WITH _port_risk' in APP


_TODAY = "2026-12-01"
_COV = {"state": "unmeasured", "left_out": [], "late_start": None}


def _synth(date_=_TODAY, cov=_COV):
    return {"date": date_, "bundle": {"risk_coverage": cov}}


def test_todays_risk_coverage_reads_only_todays_bundle():
    assert wo.todays_risk_coverage(_synth(), _TODAY) == _COV
    assert wo.todays_risk_coverage(_synth("2026-11-30"), _TODAY) is None   # another day's book


def test_todays_risk_coverage_epoch_check_only_when_given():
    s = _synth()
    s["epoch"] = 4
    assert wo.todays_risk_coverage(s, _TODAY, epoch=4) == _COV
    assert wo.todays_risk_coverage(s, _TODAY, epoch=5) is None     # a trade bumped the epoch
    assert wo.todays_risk_coverage(s, _TODAY) == _COV              # epoch=None skips the check
    assert wo.todays_risk_coverage(_synth(), _TODAY, epoch=0) is None   # no stamp -> not current


@pytest.mark.parametrize("synth", [None, {}, {"date": _TODAY}, {"date": _TODAY, "bundle": None},
                                   {"date": _TODAY, "bundle": {}},
                                   {"date": _TODAY, "bundle": {"risk_coverage": None}},
                                   {"date": _TODAY, "bundle": {"risk_coverage": "x"}}, "x", 3])
def test_todays_risk_coverage_none_on_missing_or_garbage(synth):
    assert wo.todays_risk_coverage(synth, _TODAY) is None


def test_flag_true_always_yields_a_banner():
    """Every case where the old merged flag fired shows a banner (decide is never None)."""
    for brief in (False, True):
        for sectors in (None, [], ["Tech"]):
            for alerts in (None, [], ["x"]):
                flag = bool(brief) or sectors is None or alerts is None
                got = wo.decide(brief_offline=brief, grow_sectors=sectors,
                                risk_high_alerts=alerts, risk_coverage=None)
                assert (got is not None) == flag, (brief, sectors, alerts)


# ═════ HeldFlatOverflowHeaders: Grow Today's held path ═════
def test_flat_held_and_overflow_take_a_held_note():
    for name in ("_render_grow_flat_held", "_render_grow_overflow"):
        args = [a.arg for a in _fn(name).args.args]
        assert args == ["grow", "held_note"], name
        assert _fn(name).args.defaults and isinstance(_fn(name).args.defaults[0], ast.Constant)
        assert _fn(name).args.defaults[0].value is None


def test_flat_held_caption_sits_right_under_its_header_and_escapes_dollars():
    body = source_segment(APP, _fn("_render_grow_flat_held"))
    i = body.index("_hold_reasons.FLAT_HELD_HEADER")
    j = body.index('st.caption(held_note.replace("$", "\\\\$"))')
    k = body.index('st.markdown("\\n".join(_lines))')
    assert i < j < k
    assert "isinstance(held_note, str) and held_note" in body


def test_overflow_header_swaps_only_when_held():
    body = source_segment(APP, _fn("_render_grow_overflow"))
    assert ("trend_hold.HELD_OVERFLOW_HEADER if _held_note else "
            "_hold_reasons.OVERFLOW_HEADER") in body
    assert "trend_hold.HELD_WATCHLIST_TAG" in body and "_hold_reasons.FOOTER" in body


def test_held_path_passes_both_notes_and_the_buying_day_calls_are_unchanged():
    assert ("_render_grow_flat_held(_disp, held_note=trend_hold.flat_held_note("
            'grow.get("trend_hold")))') in APP
    assert ("_render_grow_overflow(_disp, held_note=trend_hold.overflow_footer("
            'grow.get("trend_hold")))') in APP
    assert "_render_grow_flat_held(grow)\n" in APP
    assert "_render_grow_overflow(grow)\n" in APP


# ═════ TrendAsOfEveningWording: the Watchlist leg ═════
_FLAT = {"tone": "flat", "sp500_pct": -0.1, "available": True, "source": "live", "as_of": None}
_CLEAR_MAP = {"sectors": set(), "reasons": {}}


def _hold_state():
    result = {"as_of": date(2026, 11, 30),
              "indices": [{"symbol": "^GSPC", "label": "falling",
                           "reason": "below both averages", "confirm_k": 3}],
              "sectors": [], "not_checked": []}
    return th.state_from(result, datetime(2026, 12, 1, 18, 0, tzinfo=ET))


def test_watchlist_banner_after_close_says_the_close_is_read_tomorrow():
    st = _hold_state()
    late = ee.watchlist_banner(_FLAT, _CLEAR_MAP, [], trend_state=st, after_close=True)
    assert "Today's close is read tomorrow." in late["trend"]["body"]
    assert late["trend"]["body"].index("Today's close") < late["trend"]["body"].index("Clears")
    assert late["trend"]["title"] == th.banner(st, [], after_close=True)["title"]


def test_watchlist_banner_default_and_false_are_byte_identical_to_before():
    st = _hold_state()
    base = ee.watchlist_banner(_FLAT, _CLEAR_MAP, [], trend_state=st)
    assert ee.watchlist_banner(_FLAT, _CLEAR_MAP, [], trend_state=st, after_close=False) == base
    assert base["trend"] == th.banner(st, [])
    assert "close is read" not in base["trend"]["body"]


def test_watchlist_banner_after_close_leaves_a_clear_trend_alone():
    clear = th.state_from({"as_of": date(2026, 11, 30),
                           "indices": [{"symbol": "^GSPC", "label": "steady", "reason": "x",
                                        "confirm_k": 3}],
                           "sectors": [], "not_checked": []},
                          datetime(2026, 12, 1, 18, 0, tzinfo=ET))
    assert ee.watchlist_banner(_FLAT, _CLEAR_MAP, [], trend_state=clear,
                               after_close=True)["trend"] is None


def test_app_passes_after_close_into_watchlist_banner_from_session_phase():
    call = next(n for n in ast.walk(_tree())
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == "watchlist_banner")
    kw = {k.arg: k.value for k in call.keywords}
    assert "after_close" in kw
    src = ast.unparse(kw["after_close"])
    assert src == ("session_phase.phase(_now_et()).get('phase') == "
                   "session_phase.AFTER_CLOSE")


# ═════ ToneExceptNoReadAt ═════
def _except_fallback_dicts():
    found = []
    for n in ast.walk(_tree()):
        if (isinstance(n, ast.Assign) and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name)
                # IndexReadMissingSession C3: the build's index read assigns `_tone_ctx`
                and n.targets[0].id in ("_market_context", "_tone_ctx")
                and isinstance(n.value, ast.Dict)):
            keys = {k.value: v for k, v in zip(n.value.keys, n.value.values)
                    if isinstance(k, ast.Constant)}
            if "tone_available" in keys and isinstance(keys["tone_available"], ast.Constant) \
                    and keys["tone_available"].value is False:
                found.append(keys)
    assert len(found) == 2          # the build's except path + the brief-crash sibling
    return found


def test_the_except_fallbacks_carry_the_read_time_and_stay_unavailable():
    for keys in _except_fallback_dicts():
        assert ast.unparse(keys["tone_read_at"]) == "_now_et()"
        assert keys["tone_available"].value is False


def _failed(read_at):
    return {"tone": "flat", "sp500_pct": 0.0, "nasdaq_pct": 0.0, "leading_sectors": [],
            "leading_checked": False, "tone_available": False, "tone_read_at": read_at}


_TODAY_D = date(2026, 12, 1)                                 # Tuesday
_AFTER = datetime(2026, 12, 1, 16, 30, tzinfo=ET)
_BEFORE = datetime(2026, 12, 1, 8, 15, tzinfo=ET)
_MIDDAY = datetime(2026, 12, 1, 11, 0, tzinfo=ET)


@pytest.mark.parametrize("read_at,now_et", [(_AFTER, _AFTER.replace(hour=17)),
                                           (_BEFORE, _BEFORE.replace(minute=40)),
                                           (_MIDDAY, _MIDDAY.replace(minute=30))])
def test_a_failed_context_with_a_read_time_is_still_unread_everywhere(read_at, now_et):
    ctx = _failed(read_at)
    assert tf.tone_unread(ctx) is True
    hold = tf.grow_entry_hold(ctx, _TODAY_D, now_et)
    assert hold is not None and hold["check"] == tf.CHECK_UNREAD
    assert tf.home_read_state(ctx, True, now_et)["state"] == tf.STATE_FAILED
    assert ee.home_tone_state(ctx, True) == ee.HOME_TODAY_TONE_FAILED
    for ts in (ee.resolve_tone_state(ctx, True, read_at, None, False, now_et=now_et),
               ee.resolve_tone_state(ctx, True, read_at, None, False, now_et=None)):
        assert ts["available"] is False and ts["source"] is None     # never "Home's read"
        assert ee.tone_source_line(ts, ee.HOME_TODAY_TONE_FAILED) is None


def test_the_time_clears_merge_after_the_close_and_before_the_open_not_midday():
    after = tf.grow_entry_hold(_failed(_AFTER), _TODAY_D, _AFTER.replace(hour=17))
    pre = tf.grow_entry_hold(_failed(_BEFORE), _TODAY_D, _BEFORE.replace(minute=40))
    mid = tf.grow_entry_hold(_failed(_MIDDAY), _TODAY_D, _MIDDAY.replace(minute=30))
    assert after["check"] == pre["check"] == mid["check"] == tf.CHECK_UNREAD
    assert after["phase"] == tf.PHASE_AFTER_CLOSE and pre["phase"] == tf.PHASE_PRE_OPEN
    for h in (after, pre):
        assert h["clears_when"].startswith("once the S&P 500 read succeeds, and ")
    assert mid["clears_when"] == "once the S&P 500 read succeeds" and "phase" not in mid


def test_without_a_read_time_the_hold_still_binds_with_the_short_clears():
    ctx = {k: v for k, v in _failed(_AFTER).items() if k != "tone_read_at"}
    hold = tf.grow_entry_hold(ctx, _TODAY_D, _AFTER.replace(hour=17))
    assert hold["check"] == tf.CHECK_UNREAD
    assert hold["clears_when"] == "once the S&P 500 read succeeds"

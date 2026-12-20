"""R3 C3 Snapshot expiry (docs/plans/r3-overnight-caches.md, owner decision Q1 (b) / Q2).

A Home snapshot is EXPIRED when the ET calendar date differs from the stamp's date OR the
price-move session differs (it flips at today's 09:30 open, and at a weekend / holiday
boundary). The 16:00 close does NOT expire it. Pure functions: no clock reads, `now` is
always passed in, so every boundary is testable.
"""
import ast
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import coord_freshness, home_currency as hc
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

ET = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parent.parent


def _et(y, m, d, hh, mm, ss=0):
    return datetime(y, m, d, hh, mm, ss, tzinfo=ET)


def _fresh(build, read):
    return hc.is_expired(hc.snapshot_stamp(build), read) is False


def _expired(build, read):
    return hc.is_expired(hc.snapshot_stamp(build), read) is True


# ═══════════════════════════ is_expired matrix ═══════════════════════════════
def test_friday_build_saturday_read_is_expired():
    assert _expired(_et(2026, 12, 4, 14, 0), _et(2026, 12, 5, 10, 0))


def test_thursday_build_christmas_friday_read_is_expired():
    assert _expired(_et(2026, 12, 24, 10, 0), _et(2026, 12, 25, 9, 0))


def test_preopen_build_is_fresh_until_0930_and_expired_at_0930():
    build = _et(2026, 12, 8, 8, 0)
    assert hc.is_expired(hc.snapshot_stamp(build), _et(2026, 12, 8, 9, 29, 59)) is False
    assert hc.is_expired(hc.snapshot_stamp(build), _et(2026, 12, 8, 9, 30, 0)) is True


def test_afternoon_build_read_in_the_evening_utc_next_day_is_fresh():
    build = _et(2026, 12, 8, 15, 0)
    read = datetime(2026, 12, 9, 1, 30, tzinfo=timezone.utc)   # = 20:30 ET on 12-08
    assert hc.is_expired(hc.snapshot_stamp(build), read) is False


def test_the_close_does_not_expire():
    assert _fresh(_et(2026, 12, 8, 16, 1), _et(2026, 12, 8, 23, 0))
    assert _fresh(_et(2026, 12, 8, 15, 59), _et(2026, 12, 8, 16, 0, 1))


def test_midnight_expires():
    assert _expired(_et(2026, 12, 8, 23, 59, 59), _et(2026, 12, 9, 0, 0, 0))


def test_holiday_morning_build_read_later_the_same_holiday_is_fresh():
    assert _fresh(_et(2026, 12, 25, 8, 0), _et(2026, 12, 25, 10, 0))


def test_dst_spring_forward_sunday_is_fresh():
    assert _fresh(_et(2027, 3, 14, 1, 30), _et(2027, 3, 14, 3, 30))


def test_dst_monday_flip_at_0930_edt():
    build = _et(2027, 3, 15, 9, 0)
    assert hc.is_expired(hc.snapshot_stamp(build), _et(2027, 3, 15, 9, 29)) is False
    assert hc.is_expired(hc.snapshot_stamp(build), _et(2027, 3, 15, 9, 30)) is True


@pytest.mark.parametrize("bad", ["x", {}, {"day": "bad"}, {"day": None, "session": None},
                                 42, [], {"session": "2026-12-08"}])
def test_malformed_stamp_is_expired(bad):
    assert hc.is_expired(bad, _et(2026, 12, 8, 10, 0)) is True


def test_none_stamp_is_not_expired():
    assert hc.is_expired(None, _et(2026, 12, 8, 10, 0)) is False


def test_naive_now_fails_closed():
    stamp = hc.snapshot_stamp(_et(2026, 12, 8, 10, 0))
    assert hc.is_expired(stamp, datetime(2026, 12, 8, 10, 0)) is True


# ═══════════════════════════ snapshot_stamp ══════════════════════════════════
def test_snapshot_stamp_shape_on_a_trading_morning():
    s = hc.snapshot_stamp(_et(2026, 12, 8, 10, 0))
    assert s["day"] == "2026-12-08" and s["session"] == "2026-12-08"
    assert s["at"].startswith("2026-12-08T10:00:00")


def test_snapshot_stamp_preopen_session_is_the_prior_trading_day():
    assert hc.snapshot_stamp(_et(2026, 12, 8, 8, 0))["session"] == "2026-12-07"


def test_snapshot_stamp_on_a_weekend_names_the_last_session():
    s = hc.snapshot_stamp(_et(2026, 12, 5, 10, 0))
    assert s["day"] == "2026-12-05" and s["session"] == "2026-12-04"


def test_snapshot_stamp_converts_utc_to_et():
    s = hc.snapshot_stamp(datetime(2026, 12, 9, 1, 30, tzinfo=timezone.utc))
    assert s["day"] == "2026-12-08"     # 20:30 ET, not 12-09
    assert s["session"] == "2026-12-08"


def test_snapshot_stamp_rejects_a_naive_datetime():
    with pytest.raises(ValueError):
        hc.snapshot_stamp(datetime(2026, 12, 8, 10, 0))


def test_snapshot_stamp_session_is_none_safe(monkeypatch):
    monkeypatch.setattr(hc.session_label, "price_move_session", lambda n: (False, None))
    s = hc.snapshot_stamp(_et(2026, 12, 8, 10, 0))
    assert s["session"] is None
    # and a None session round-trips as fresh against the same None
    assert hc.is_expired(s, _et(2026, 12, 8, 10, 0)) is False


# ═══════════════════════════ expiry-set constants ════════════════════════════
def test_expiry_keys_is_home_plus_extras_plus_the_earnings_badge_minus_self_checked():
    ek = hc.expiry_keys()
    assert isinstance(ek, frozenset)
    assert set(coord_freshness.keys_for_producer("home")) - hc.DAY_SELF_CHECKED <= ek
    assert hc.EXPIRY_EXTRA_KEYS <= ek
    assert "_earnings_posture_alerts_cache" in ek
    assert not (ek & hc.DAY_SELF_CHECKED)


def test_other_producers_keys_are_not_expired():
    ek = hc.expiry_keys()
    for p in ("my_edge", "intelligence"):
        for k in coord_freshness.keys_for_producer(p):
            assert k not in ek


def test_the_three_sets_are_disjoint():
    ek = hc.expiry_keys()
    assert not (ek & hc.DAY_SELF_CHECKED)
    assert not (ek & hc.DAY_INDEPENDENT)
    assert not (hc.DAY_SELF_CHECKED & hc.DAY_INDEPENDENT)


def test_the_documented_extras_are_present():
    for k in ("_port_df_enriched", "_last_port_df", "_last_held_data", "_last_held_tickers",
              "_holdings_sig_at_home_build", "_portfolio_value", "_manual_stops",
              "_leading_sectors_cache", "_leading_funds_unread_cache", "_market_tone_cache",
              "_day_shock_cache",
              "_grow_composites_coverage", "_broker_drift_cache", "_journal_match_cache",
              "_news_feed_cache", "_xc_bad_prev_tickers", "_daily_brief_offline",
              "_signals_computed_at", "_home_data_outage_at", "_refresh_error",
              "_home_dock_digest"):
        assert k in hc.expiry_keys(), k
    # Opus C3 review B1: off Home the price strip needs `_last_held_tickers`, so a
    # surviving `_live_prices` would freeze and feed 📈 Analysis' current_price.
    assert "_live_prices" in hc.expiry_keys()
    # self-dated headlines stay; popping them would print a false "No news found"
    assert "_sidebar_news" not in hc.expiry_keys() and "_sidebar_news" in hc.DAY_INDEPENDENT


def test_journal_match_memo_leaves_with_its_cache():
    # Opus C3 review B2: Home republishes `_journal_match_cache` only on a memo MISS;
    # a popped cache under a surviving memo reads "not checked" for the rest of the day.
    ek = hc.expiry_keys()
    assert "_journal_match_cache" in ek and "_journal_match_memo" in ek
    plan = hc.plan_expiry({"_journal_match_cache", "_journal_match_memo"}, {},
                          hc.snapshot_stamp(_et(2026, 12, 8, 8, 0)), _et(2026, 12, 8, 9, 30))
    assert plan["pop"] == ["_journal_match_cache", "_journal_match_memo"]


def _sentinel_keys():
    src = (ROOT / "scripts" / "check_antipatterns.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    for n in tree.body:
        if isinstance(n, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "_SENTINEL_KEYS" for t in n.targets):
            return {c.value for c in ast.walk(n.value) if isinstance(c, ast.Constant)
                    and isinstance(c.value, str)}
    raise AssertionError("_SENTINEL_KEYS not found")


def test_every_sentinel_key_is_classified_exactly_once():
    ek, sc, di = hc.expiry_keys(), hc.DAY_SELF_CHECKED, hc.DAY_INDEPENDENT
    for k in sorted(_sentinel_keys()):
        n = (k in ek) + (k in sc) + (k in di)
        assert n == 1, f"{k}: in {n} of expiry_keys / DAY_SELF_CHECKED / DAY_INDEPENDENT"


def test_day_self_checked_and_independent_hold_what_the_plan_says():
    assert {"_wl_budget_plan_cache", "_wl_held_cache",
            "_new_position_budget_cache"} <= hc.DAY_SELF_CHECKED
    for k in ("_mirror_orphans", "_mirror_overexp", "_mirror_overhangs",
              "_pi_factor_tilt_cache", "_coord_epoch", "_coord_stamps", "_prev_signals"):
        assert k in hc.DAY_INDEPENDENT, k


# ═══════════════════════════ plan_expiry ═════════════════════════════════════
_NOW_EXPIRED = _et(2026, 12, 5, 10, 0)
_STAMP = hc.snapshot_stamp(_et(2026, 12, 4, 14, 0))


def _present():
    return set(hc.expiry_keys()) | {
        "_mirror_orphans", "_mirror_overexp", "_mirror_overhangs", "_pi_factor_tilt_cache",
        "_wl_held_cache", "_wl_budget_plan_cache", "_new_position_budget_cache",
        "_coord_epoch", "_coord_stamps", "_brief_refresh_nonce", "_prev_signals",
        "holdings_df", "nav_page", "_privacy", "_snapshot_stamp"}


def _stamps():
    s = {k: 3 for k in hc.expiry_keys() if k in coord_freshness.PORTFOLIO_DEPENDENT_KEYS}
    s.update({"_mirror_orphans": 3, "_pi_factor_tilt_cache": 3, "_wl_held_cache": 3})
    return s


def test_plan_expiry_pops_exactly_the_present_expiry_keys():
    plan = hc.plan_expiry(_present(), _stamps(), _STAMP, _NOW_EXPIRED)
    assert plan["expire"] is True
    assert plan["pop"] == sorted(hc.expiry_keys())
    assert plan["expired_from"] == _STAMP


def test_plan_expiry_pops_only_what_is_present():
    plan = hc.plan_expiry({"_home_synth_cache", "nav_page"}, _stamps(), _STAMP, _NOW_EXPIRED)
    assert plan["pop"] == ["_home_synth_cache"]


def test_plan_expiry_prunes_only_the_expiry_stamps():
    plan = hc.plan_expiry(_present(), _stamps(), _STAMP, _NOW_EXPIRED)
    assert set(plan["stamps"]) == {"_mirror_orphans", "_pi_factor_tilt_cache", "_wl_held_cache"}


def test_plan_expiry_leaves_the_day_independent_and_self_checked_keys():
    plan = hc.plan_expiry(_present(), _stamps(), _STAMP, _NOW_EXPIRED)
    for k in ("_mirror_orphans", "_mirror_overexp", "_mirror_overhangs",
              "_pi_factor_tilt_cache", "_wl_held_cache", "_wl_budget_plan_cache",
              "_new_position_budget_cache", "_coord_epoch", "_coord_stamps",
              "_brief_refresh_nonce", "_prev_signals", "holdings_df", "nav_page", "_privacy"):
        assert k not in plan["pop"], k


def test_plan_expiry_is_idempotent_once_the_stamp_is_gone():
    first = hc.plan_expiry(_present(), _stamps(), _STAMP, _NOW_EXPIRED)
    again = hc.plan_expiry(set(_present()) - set(first["pop"]) - {"_snapshot_stamp"},
                           first["stamps"], None, _NOW_EXPIRED)
    assert again["expire"] is False and again["pop"] == []
    assert again["stamps"] == first["stamps"] and again["expired_from"] is None


def test_plan_expiry_not_expired_is_a_no_op():
    stamps = _stamps()
    fresh = hc.snapshot_stamp(_et(2026, 12, 8, 10, 0))
    plan = hc.plan_expiry(_present(), stamps, fresh, _et(2026, 12, 8, 11, 0))
    assert plan == {"expire": False, "pop": [], "stamps": stamps, "expired_from": None}


def test_plan_expiry_tolerates_missing_stamps():
    plan = hc.plan_expiry({"_home_synth_cache"}, None, _STAMP, _NOW_EXPIRED)
    assert plan["expire"] is True and plan["stamps"] == {}


def test_a_republisher_stamp_after_expiry_survives_the_day():
    first = hc.plan_expiry(_present(), _stamps(), _STAMP, _NOW_EXPIRED)
    assert first["expire"]
    # the expiry cleared the stamp, so the republisher stamps the day it builds
    republish = hc.republish_stamp(None, _et(2026, 12, 5, 10, 5))
    later = hc.plan_expiry(_present(), first["stamps"], republish, _et(2026, 12, 5, 20, 0))
    assert later["expire"] is False


# ═══════════════════════════ not_loaded_reason ═══════════════════════════════
def test_reason_none_when_not_expired():
    assert hc.not_loaded_reason(None, _et(2026, 12, 5, 10, 0)) is None


def test_reason_names_the_prior_day():
    r = hc.not_loaded_reason(hc.snapshot_stamp(_et(2026, 12, 4, 14, 0)), _et(2026, 12, 5, 10, 0))
    assert r == "Your holdings were last loaded on Fri Dec 4 — open Home to load today's."


def test_reason_day_has_no_zero_padding():
    r = hc.not_loaded_reason(hc.snapshot_stamp(_et(2026, 12, 4, 14, 0)), _et(2026, 12, 9, 10, 0))
    assert "Fri Dec 4" in r and "Dec 04" not in r


def test_reason_names_the_time_when_it_crossed_the_open():
    r = hc.not_loaded_reason(hc.snapshot_stamp(_et(2026, 12, 8, 8, 12)), _et(2026, 12, 8, 9, 31))
    assert r == ("Your holdings were last loaded at 8:12 AM, before today's open — "
                 "open Home to load them again.")


def test_reason_afternoon_style_time_is_12_hour():
    # same-day expiry can only be the open flip, but the formatter must be 12-hour regardless
    stamp = {"day": "2026-12-08", "session": "2026-12-07", "at": "2026-12-08T13:05:00-05:00"}
    r = hc.not_loaded_reason(stamp, _et(2026, 12, 8, 14, 0))
    assert "at 1:05 PM" in r


def test_reason_uses_et_for_a_utc_now():
    # 01:30 UTC on 12-09 is still 12-08 in ET: a 12-08 stamp is the same day
    stamp = {"day": "2026-12-08", "session": "2026-12-07", "at": "2026-12-08T08:12:00-05:00"}
    r = hc.not_loaded_reason(stamp, datetime(2026, 12, 9, 1, 30, tzinfo=timezone.utc))
    assert "before today's open" in r


def test_reason_for_a_malformed_stamp_states_nothing_false():
    r = hc.not_loaded_reason({"day": "bad"}, _et(2026, 12, 5, 10, 0))
    assert isinstance(r, str) and "open Home" in r
    assert "Fri" not in r and "AM" not in r and "PM" not in r


def test_reason_has_no_dollar_or_html():
    r = hc.not_loaded_reason(hc.snapshot_stamp(_et(2026, 12, 4, 14, 0)), _et(2026, 12, 5, 10, 0))
    assert "$" not in r and "<" not in r


# ═══════════════════════════ drift guard on the republisher ══════════════════
def test_every_key_the_republishers_atomic_block_assigns_is_expired():
    tree = shared_tree(ROOT / "app.py")
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
              and n.name == "_refresh_portfolio_cache_after_trade")
    keys = set()
    for n in ast.walk(fn):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if (isinstance(t, ast.Subscript) and isinstance(t.value, ast.Attribute)
                        and t.value.attr == "session_state"
                        and isinstance(t.slice, ast.Constant) and isinstance(t.slice.value, str)):
                    keys.add(t.slice.value)
    # keys the function writes that are NOT snapshot content: bookkeeping or self-checked
    not_snapshot = {"_snapshot_stamp", "_coord_stamps", "_budget_trades_cache",
                    "_new_position_budget_cache", "_budget_downstream_cache"}
    must = keys - not_snapshot
    assert {"_last_port_df", "_port_df_enriched", "_portfolio_value", "_acct_gate_cache",
            "_refresh_error", "_holdings_sig_at_home_build"} <= must
    missing = sorted(k for k in must if k not in hc.expiry_keys())
    assert not missing, f"republisher writes keys the expiry would not pop: {missing}"


def test_republisher_never_redates_an_existing_home_stamp():
    # Home built pre-open at 08:00; a trade at 09:35 must not re-date the snapshot,
    # or Home's pre-open tone / sectors / Brief would read current all day.
    home = hc.snapshot_stamp(_et(2026, 12, 8, 8, 0))
    kept = hc.republish_stamp(home, _et(2026, 12, 8, 9, 35))
    assert kept == home
    assert hc.is_expired(kept, _et(2026, 12, 8, 9, 36)) is True
    # same-session trade after a post-open build: the stamp is unchanged and fresh
    post = hc.snapshot_stamp(_et(2026, 12, 8, 10, 0))
    assert hc.republish_stamp(post, _et(2026, 12, 8, 14, 0)) == post
    assert hc.is_expired(post, _et(2026, 12, 8, 14, 1)) is False

"""EtfBuyBarSplit C2a (dormant engine; owner answers Q1-Q3 2026-12-28): the two page checks
`entry_eligibility.check_fund_bar` / `check_fund_up_day`, their wording
(`fund_buy_bar.hold_text`), the banner branch, the Shares label, the gate tiles and the
`fund_ctx` threading.

The checks are in `DEFAULT_CHECKS` since C2b; here they are called directly or through
`entry_check(checks=...)`.

Time-context matrix for the up-day leg (the read's own `as_of` is judged, never the wall clock):
pre-open, 09:30:00, 15:59, 16:00, a half-day 13:00, a Saturday, an NYSE holiday, both sides of a
DST change, a UTC-stamped read, an intraday reversal (bull then flat).
"""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import entry_eligibility as ee
from stock_analyzer import fund_buy_bar as fbb
from stock_analyzer.constants import (
    COMPOSITE_STRONG_BUY, ETF_AUM_THIN_FLOOR_USD, MARKET_TONE_BULL_PCT,
)

pytestmark = pytest.mark.fast

ET = ZoneInfo("America/New_York")
_BAR = COMPOSITE_STRONG_BUY
_FLOOR = ETF_AUM_THIN_FLOOR_USD

# A normal Monday session, a half day (Thu Dec 24 2026, close 13:00), a Saturday, the Christmas
# holiday (Fri Dec 25 2026), and the Mondays after / before the two 2026 DST changes.
MON = (2026, 12, 21)
HALF_DAY = (2026, 12, 24)
SAT = (2026, 12, 19)
HOLIDAY = (2026, 12, 25)
AFTER_SPRING_DST = (2026, 3, 9)    # EDT began Sun Mar 8
BEFORE_SPRING_DST = (2026, 3, 6)   # still EST
AFTER_FALL_DST = (2026, 11, 2)     # EST began Sun Nov 1


def _at(day, h, m, s=0, tz=ET):
    return datetime(*day, h, m, s, tzinfo=tz)


def _fund(total=_BAR + 5.0, aum=_FLOOR + 1.0, **over):
    b = {"asset_type": "etf", "etf_total": total, "etf_facts": {"total_assets": aum}}
    b.update(over)
    return b


def _ts(tone="bull", pct=1.0, as_of=None, available=True):
    return {"tone": tone, "sp500_pct": pct, "available": available, "source": "live",
            "as_of": _at(MON, 10, 0) if as_of is None else as_of}


def _ctx(bundle, ts=None, fund_ctx=None, ticker="VOO"):
    return {"bundle": bundle, "tone_state": ts, "fund_ctx": fund_ctx, "ticker": ticker}


CLEAR_GROUP = {"state": "clear"}
HELD_GROUP = {"state": "held_group", "held": "SPY", "group": "Broad Market"}
UNREAD_GROUP = {"state": "unread", "why": "x"}


class _RaisingGet(dict):
    def get(self, *a, **k):
        raise RuntimeError("boom")


class _RaisesOnTotal(dict):
    """asset_type reads fine (a fund); every other key blows up."""
    def get(self, key, default=None):
        if key == "asset_type":
            return "etf"
        raise RuntimeError("boom")


# ═══════════════ score_legs fallback leg (C1 review carry-over (c)) ═══════════════
def test_score_legs_own_fault_is_its_own_leg_not_the_composite():
    s = fbb.score_legs(_RaisesOnTotal())
    assert s["state"] == "unread" and s["leg"] == fbb.LEG_CHECK_FAILED
    assert s["leg"] != fbb.LEG_TOTAL_UNREAD
    t = fbb.hold_text(s["leg"], ticker="VOO")
    assert "composite" not in t["banner_title"]
    assert t["banner_title"] == "No decision on VOO: the fund check couldn't run"


def test_a_genuinely_missing_composite_still_says_composite():
    s = fbb.score_legs({"asset_type": "etf"})
    assert s["leg"] == fbb.LEG_TOTAL_UNREAD
    assert fbb.hold_text(s["leg"], ticker="VOO")["banner_title"] == \
        "No decision on VOO: its composite couldn't be read"


def test_grow_still_refuses_a_fund_whose_read_blew_up(monkeypatch):
    # Grow's legacy path must not fall through to a pass on the new fallback leg.
    from stock_analyzer import etf_candidates as ec
    bundle = {"asset_type": "etf", "stale_as_of": None, "etf_available": True,
              "t_available": True, "etf_total": 80.0,
              "etf_facts": {"total_assets": _FLOOR + 1}}
    assert ec.etf_newpick_eligible(bundle, "bull") == (True, None)
    monkeypatch.setattr(
        fbb, "score_legs",
        lambda b: {"state": "unread", "leg": fbb.LEG_CHECK_FAILED,
                   "values": {"total": None, "aum": None}})
    assert ec.etf_newpick_eligible(bundle, "bull") == (False, "ETF composite unavailable")


# ═════════════════════════════ bar_legs: policy before abstention ═════════════════
def test_bar_legs_aum_unread_below_the_bar_is_the_score_hold():
    s = fbb.bar_legs(_fund(total=70.0, etf_facts=None))
    assert (s["state"], s["leg"]) == ("hold", fbb.LEG_SCORE)
    assert s["values"]["total"] == 70.0


def test_bar_legs_aum_unread_at_the_bar_stays_unread():
    s = fbb.bar_legs(_fund(total=_BAR, etf_facts=None))
    assert (s["state"], s["leg"]) == ("unread", fbb.LEG_AUM_UNREAD)


def test_bar_legs_total_unread_and_clear_are_score_legs_unchanged():
    assert fbb.bar_legs({"asset_type": "etf"})["leg"] == fbb.LEG_TOTAL_UNREAD
    assert fbb.bar_legs(_fund())["state"] == "clear"
    assert fbb.bar_legs(None)["state"] == "not_fund"


# ═════════════════════════════ check_fund_bar ═════════════════════════════════════
@pytest.mark.parametrize("bundle", [
    None, {}, [], "str", 5, {"asset_type": "stock", "etf_total": 10.0},
    {"etf_total": 10.0},                      # legacy: no asset_type
    {"asset_type": "equity"}, _RaisingGet(), _RaisingGet(asset_type="etf"),
])
def test_a_non_fund_is_never_held_by_either_fund_check(bundle):
    ts = _ts("flat")
    fc = {"listed": False, "group": HELD_GROUP}
    assert ee.check_fund_bar(_ctx(bundle, ts, fc)) is None
    assert ee.check_fund_up_day(_ctx(bundle, ts, fc)) is None


def test_checks_never_raise_on_a_malformed_ctx():
    for ctx in ({}, {"bundle": _fund()}, {"bundle": _fund(), "tone_state": "x"},
                {"bundle": _fund(), "fund_ctx": "x", "tone_state": _ts()},
                {"bundle": _fund(), "fund_ctx": {"group": 5}}):
        for fn in (ee.check_fund_bar, ee.check_fund_up_day):
            r = fn(ctx)
            assert r is None or isinstance(r, dict)


def test_a_fund_check_that_blows_up_is_the_unread_hold_never_a_pass():
    r = ee.check_fund_bar(_ctx(_RaisesOnTotal()))
    assert r["kind"] == "hold" and r["check"] == "fund_bar_unread"
    assert r["banner_title"] == "No decision on VOO: the fund check couldn't run"


def test_pass_note_names_composite_assets_and_same_index():
    r = ee.check_fund_bar(_ctx(_fund(total=80.0, aum=2e10), fund_ctx={"group": CLEAR_GROUP}))
    assert r == {"kind": "passed", "check": "fund_bar",
                 "detail": ("VOO clears the fund bar: composite 80.0, fund assets "
                            "20 billion dollars, no fund you hold tracks the same index")}


def test_pass_note_drops_the_group_clause_when_the_registry_is_not_wired():
    for fc in (None, {"group": None}):
        r = ee.check_fund_bar(_ctx(_fund(total=80.0, aum=2e10), fund_ctx=fc))
        assert r["kind"] == "passed"
        assert "same index" not in r["detail"]
        assert r["detail"].endswith("fund assets 20 billion dollars")


@pytest.mark.parametrize("total,want", [(74.9, "hold"), (_BAR, "passed"), (_BAR + 0.1, "passed")])
def test_the_composite_bar_boundary(total, want):
    assert ee.check_fund_bar(_ctx(_fund(total=total)))["kind"] == want


@pytest.mark.parametrize("aum,want", [(_FLOOR - 1, "hold"), (_FLOOR, "passed"),
                                      (_FLOOR + 1, "passed")])
def test_the_fund_size_floor_boundary(aum, want):
    assert ee.check_fund_bar(_ctx(_fund(aum=aum)))["kind"] == want


def test_policy_first_held_group_binds_over_a_low_score():
    r = ee.check_fund_bar(_ctx(_fund(total=70.0), fund_ctx={"group": HELD_GROUP}))
    assert r["check"] == "fund_bar" and r["leg"] == fbb.LEG_GROUP_HELD
    assert r["banner_title"] == ("Not a buy: you already hold SPY, which tracks the same "
                                 "Broad Market index")


def test_policy_first_a_70_fund_with_unread_size_is_the_score_hold_not_unread():
    r = ee.check_fund_bar(_ctx(_fund(total=70.0, etf_facts=None)))
    assert r["check"] == "fund_bar" and r["leg"] == fbb.LEG_SCORE


def test_policy_first_a_70_fund_with_unread_registry_is_the_score_hold():
    r = ee.check_fund_bar(_ctx(_fund(total=70.0), fund_ctx={"group": UNREAD_GROUP}))
    assert r["check"] == "fund_bar" and r["leg"] == fbb.LEG_SCORE


def test_aum_low_binds_over_unread_registry():
    r = ee.check_fund_bar(_ctx(_fund(aum=_FLOOR - 1), fund_ctx={"group": UNREAD_GROUP}))
    assert r["check"] == "fund_bar" and r["leg"] == fbb.LEG_AUM_LOW


def test_an_80_fund_with_unread_size_is_the_unread_abstention():
    r = ee.check_fund_bar(_ctx(_fund(total=80.0, etf_facts=None)))
    assert r["check"] == "fund_bar_unread" and r["leg"] == fbb.LEG_AUM_UNREAD
    assert r["banner_title"] == "No decision on VOO: its fund size couldn't be read"


def test_an_80_fund_with_unread_registry_is_the_unread_abstention():
    r = ee.check_fund_bar(_ctx(_fund(total=80.0), fund_ctx={"group": UNREAD_GROUP}))
    assert r["check"] == "fund_bar_unread" and r["leg"] == fbb.LEG_GROUP_UNREAD
    assert "can't tell whether you hold a fund on the same index" in r["banner_title"]


def test_unread_registry_comes_before_the_other_abstentions():
    r = ee.check_fund_bar(_ctx(_fund(total=80.0, etf_facts=None),
                               fund_ctx={"group": UNREAD_GROUP}))
    assert r["leg"] == fbb.LEG_GROUP_UNREAD


def test_total_unread_is_an_abstention():
    r = ee.check_fund_bar(_ctx({"asset_type": "etf", "etf_facts": {"total_assets": _FLOOR + 1}}))
    assert r["check"] == "fund_bar_unread" and r["leg"] == fbb.LEG_TOTAL_UNREAD


def test_an_unrecognised_group_state_fails_closed_as_unread():
    r = ee.check_fund_bar(_ctx(_fund(total=80.0), fund_ctx={"group": {"state": "??"}}))
    assert r["check"] == "fund_bar_unread" and r["leg"] == fbb.LEG_GROUP_UNREAD


def test_hold_dict_shape_no_gate_id_and_no_same_check_sentence():
    r = ee.check_fund_bar(_ctx(_fund(total=70.0)))
    assert r["kind"] == "hold" and r["gate_id"] is None and r["same_check"] is None
    for k in ("reason", "clears_when", "banner_title", "banner_body"):
        assert k in r
    assert (r["gate_value"], r["gate_threshold"]) == (70.0, COMPOSITE_STRONG_BUY)


def test_abstention_binds_after_a_policy_hold_in_entry_check():
    assert "fund_bar_unread" in ee._ABSTENTION_CHECKS
    assert "fund_bar" not in ee._ABSTENTION_CHECKS
    assert "fund_up_day" not in ee._ABSTENTION_CHECKS
    unread = {"kind": "hold", "check": "fund_bar_unread", "reason": "u"}
    policy = {"kind": "hold", "check": "fund_up_day", "reason": "p"}
    out = ee.entry_check(checks=(lambda c: unread, lambda c: policy))
    assert out["binding"]["check"] == "fund_up_day"
    assert [h["check"] for h in out["holds"]] == ["fund_bar_unread", "fund_up_day"]


@pytest.mark.parametrize("fc", ["x", 5, [], {}, {"listed": True}, {"listed": False}])
def test_a_given_but_malformed_fund_ctx_is_an_unread_registry_not_a_skip(fc):
    r = ee.check_fund_bar(_ctx(_fund(total=80.0), fund_ctx=fc))
    assert r["check"] == "fund_bar_unread" and r["leg"] == fbb.LEG_GROUP_UNREAD


def test_only_fund_ctx_none_or_an_explicit_none_group_is_not_wired():
    assert ee.check_fund_bar(_ctx(_fund(total=80.0), fund_ctx=None))["kind"] == "passed"
    assert ee.check_fund_bar(_ctx(_fund(total=80.0), fund_ctx={"group": None}))["kind"] == "passed"


def test_a_malformed_fund_ctx_still_yields_to_a_policy_hold():
    r = ee.check_fund_bar(_ctx(_fund(total=70.0), fund_ctx="x"))
    assert r["check"] == "fund_bar" and r["leg"] == fbb.LEG_SCORE


def test_bar_legs_unread_composite_with_a_thin_readable_size_is_the_aum_policy_hold():
    b = {"asset_type": "etf", "etf_facts": {"total_assets": _FLOOR - 1}}
    s = fbb.bar_legs(b)
    assert (s["state"], s["leg"]) == ("hold", fbb.LEG_AUM_LOW)
    assert s["values"]["aum"] == float(_FLOOR - 1)
    r = ee.check_fund_bar(_ctx(b))
    assert r["check"] == "fund_bar" and r["leg"] == fbb.LEG_AUM_LOW


def test_bar_legs_unread_composite_with_size_at_or_above_floor_or_unread_stays_unread():
    for facts in ({"total_assets": _FLOOR}, {"total_assets": _FLOOR + 1}, {}, None):
        s = fbb.bar_legs({"asset_type": "etf", "etf_facts": facts})
        assert (s["state"], s["leg"]) == ("unread", fbb.LEG_TOTAL_UNREAD)


def test_grow_refuses_structurally_on_any_state_that_is_not_clear_or_hold(monkeypatch):
    from stock_analyzer import etf_candidates as ec
    bundle = {"asset_type": "etf", "stale_as_of": None, "etf_available": True,
              "t_available": True, "etf_total": 80.0,
              "etf_facts": {"total_assets": _FLOOR + 1}}
    for leg in (fbb.LEG_AUM_UNREAD, "some-future-leg", None):
        monkeypatch.setattr(
            fbb, "score_legs",
            lambda b, leg=leg: {"state": "unread", "leg": leg,
                                "values": {"total": None, "aum": None}})
        ok, why = ec.etf_newpick_eligible(bundle, "bull")
        assert ok is False
        assert why == ("fund size unknown" if leg == fbb.LEG_AUM_UNREAD
                       else "ETF composite unavailable")
    monkeypatch.setattr(
        fbb, "score_legs",
        lambda b: {"state": "mystery", "leg": None, "values": {"total": 80.0, "aum": 1.0}})
    assert ec.etf_newpick_eligible(bundle, "bull") == (False, "ETF composite unavailable")


# ═════════════════════════════ check_fund_up_day ══════════════════════════════════
def _up(tone, as_of, fund_ctx=None, pct=0.8, bundle=None):
    return ee.check_fund_up_day(_ctx(bundle or _fund(), _ts(tone, pct, as_of), fund_ctx))


def test_bull_is_a_pass_note():
    r = _up("bull", _at(MON, 10, 0), pct=0.8)
    assert r == {"kind": "passed", "check": "fund_up_day",
                 "detail": f"Up day: S&P +0.8% (bar +{MARKET_TONE_BULL_PCT:g}%)"}


def test_flat_is_a_hold():
    r = _up("flat", _at(MON, 10, 0), pct=0.1)
    assert r["kind"] == "hold" and r["check"] == "fund_up_day" and r["gate_id"] is None
    assert r["banner_title"] == (
        "Not an entry today: funds are bought only on an up day "
        f"(S&P +0.1% now, needs +{MARKET_TONE_BULL_PCT:g}%)")
    assert r["banner_body"] == "No size is offered today. 🏠 Grow Today applies the same rule."
    assert r["clears_when"] == (
        f"a read during the session shows the S&P up {MARKET_TONE_BULL_PCT:g}% or more")
    assert (r["gate_value"], r["gate_threshold"]) == (0.1, MARKET_TONE_BULL_PCT)


def test_flat_and_listed_is_a_pass_with_the_lane_note():
    r = _up("flat", _at(MON, 10, 0), fund_ctx={"listed": True})
    assert r == {"kind": "passed", "check": "fund_up_day", "lane": "grow",
                 "detail": "🏠 Grow Today's own fund pick today (on Home's list)"}


@pytest.mark.parametrize("fc", [{"listed": False}, {"listed": None}, {}, None, "x",
                                {"listed": "yes"}, {"listed": 1}])
def test_flat_not_listed_or_not_wired_holds(fc):
    assert _up("flat", _at(MON, 10, 0), fund_ctx=fc)["check"] == "fund_up_day"


def test_listed_does_not_rescue_a_non_flat_unknown_tone():
    assert _up("weird", _at(MON, 10, 0), fund_ctx={"listed": True})["check"] == "fund_up_day"


def test_listed_is_ignored_on_a_bull_day_note_is_the_up_day_note():
    r = _up("bull", _at(MON, 10, 0), fund_ctx={"listed": True})
    assert "lane" not in r and r["detail"].startswith("Up day")


def test_bear_is_none_the_tone_check_speaks():
    assert _up("bear", _at(MON, 10, 0)) is None


@pytest.mark.parametrize("ts", [None, "x", [], _ts(available=False), _ts(available=None)])
def test_an_unavailable_market_read_is_none_tone_unread_speaks(ts):
    assert ee.check_fund_up_day(_ctx(_fund(), ts)) is None


@pytest.mark.parametrize("as_of", [None, "2026-12-21T10:00", datetime(2026, 12, 21, 10, 0), 5])
def test_an_undatable_read_holds_as_the_unread_abstention(as_of):
    ts = {"tone": "bull", "sp500_pct": 1.0, "available": True, "source": "home",
          "as_of": as_of}
    r = ee.check_fund_up_day(_ctx(_fund(), ts))
    assert r["check"] == "fund_bar_unread" and r["leg"] == fbb.LEG_DATE_UNREAD
    assert r["banner_title"] == "No decision on VOO: today's market move couldn't be dated"


def test_a_bear_read_with_no_date_is_still_none():
    ts = {"tone": "bear", "sp500_pct": -1.0, "available": True, "as_of": None}
    assert ee.check_fund_up_day(_ctx(_fund(), ts)) is None


# ── time matrix: only a read inside today's open session is judged ────────────────
@pytest.mark.parametrize("label,as_of,evaluated", [
    ("pre-open 09:29:59", _at(MON, 9, 29, 59), False),
    ("open 09:30:00", _at(MON, 9, 30, 0), True),
    ("midday", _at(MON, 12, 0), True),
    ("15:59:59", _at(MON, 15, 59, 59), True),
    ("close 16:00:00", _at(MON, 16, 0, 0), False),
    ("after hours 17:30", _at(MON, 17, 30), False),
    ("half-day 12:59", _at(HALF_DAY, 12, 59), True),
    ("half-day 13:00 close", _at(HALF_DAY, 13, 0), False),
    ("half-day 15:00", _at(HALF_DAY, 15, 0), False),
    ("Saturday", _at(SAT, 11, 0), False),
    ("NYSE holiday", _at(HOLIDAY, 11, 0), False),
    ("day after spring DST 09:30 EDT", _at(AFTER_SPRING_DST, 9, 30), True),
    ("day after spring DST 09:29 EDT", _at(AFTER_SPRING_DST, 9, 29), False),
    ("day before spring DST 09:30 EST", _at(BEFORE_SPRING_DST, 9, 30), True),
    ("day after fall DST 09:30 EST", _at(AFTER_FALL_DST, 9, 30), True),
    ("day after fall DST 15:59 EST", _at(AFTER_FALL_DST, 15, 59), True),
    ("day after fall DST 16:00 EST", _at(AFTER_FALL_DST, 16, 0), False),
])
def test_time_matrix_a_bull_read_is_judged_only_inside_the_session(label, as_of, evaluated):
    r = _up("bull", as_of)
    if evaluated:
        assert r is not None and r["kind"] == "passed", label
    else:
        assert r is None, label


@pytest.mark.parametrize("as_of,evaluated", [
    # 13:30 UTC = 09:30 EDT on the day after the spring change; 14:30 UTC = 09:30 EST before it.
    (datetime(2026, 3, 9, 13, 30, tzinfo=timezone.utc), True),
    (datetime(2026, 3, 9, 13, 29, tzinfo=timezone.utc), False),
    (datetime(2026, 3, 6, 14, 30, tzinfo=timezone.utc), True),
    (datetime(2026, 3, 6, 14, 29, tzinfo=timezone.utc), False),
    # 21:00 UTC on Dec 21 = 16:00 EST: the close.
    (datetime(2026, 12, 21, 21, 0, tzinfo=timezone.utc), False),
    (datetime(2026, 12, 21, 20, 59, tzinfo=timezone.utc), True),
])
def test_time_matrix_a_utc_stamped_read_is_judged_in_et(as_of, evaluated):
    r = _up("bull", as_of)
    assert (r is not None) is evaluated


def test_time_matrix_a_flat_read_outside_the_session_is_none_not_a_hold():
    assert _up("flat", _at(SAT, 11, 0)) is None
    assert _up("flat", _at(MON, 16, 0)) is None
    assert _up("flat", _at(MON, 9, 0)) is None


def test_intraday_reversal_bull_at_10_then_flat_later_is_pass_then_hold():
    first = _up("bull", _at(MON, 10, 0), pct=0.7)
    later = _up("flat", _at(MON, 11, 30), pct=0.2)
    assert first["kind"] == "passed" and later["kind"] == "hold"
    # ... and the reverse (flat, then a bull read): hold, then pass.
    assert _up("flat", _at(MON, 10, 0), pct=0.2)["kind"] == "hold"
    assert _up("bull", _at(MON, 11, 30), pct=0.6)["kind"] == "passed"


def test_a_read_a_day_late_a_stale_friday_read_on_monday_is_judged_by_its_own_time():
    # A read stamped Friday 14:00 is inside Friday's session, so it is judged; the page's
    # `page_sizing.session_hold` (not this check) withholds a size on a Saturday visit.
    fri = (2026, 12, 18)
    assert _up("bull", _at(fri, 14, 0))["kind"] == "passed"


def test_up_day_hold_reads_a_missing_move_without_inventing_a_number():
    ts = {"tone": "flat", "sp500_pct": None, "available": True, "as_of": _at(MON, 10, 0)}
    r = ee.check_fund_up_day(_ctx(_fund(), ts))
    assert r["check"] == "fund_up_day" and "now" not in r["banner_title"]
    assert r["gate_value"] is None


# ═════════════════════════════ wording and the banner ═════════════════════════════
def _entry_with(bundle, ts=None, fund_ctx=None, ticker="VOO", extra=()):
    return ee.entry_check(bundle=bundle, tone_state=ts, ticker=ticker, fund_ctx=fund_ctx,
                          checks=(ee.check_fund_bar, ee.check_fund_up_day, *extra))


def _decision(entry, basis="etf", label="Strong Buy"):
    return {**ee.analysis_entry_hold(basis=basis, label=label, held=False, entry=entry),
            "basis": basis}


def test_banner_for_a_score_hold_is_exact():
    e = _entry_with(_fund(total=74.9), _ts("bull"))
    b = ee.analysis_hold_banner(_decision(e), _ts("bull"))
    assert b == {
        "title": "Not a buy: a fund needs a composite of 75 or more (VOO is 74.9)",
        "body": ("No size is offered. 🏠 Grow Today buys a fund only at 75 or more. "
                 "Clears when: VOO's composite reaches 75."),
        "source": None,
    }
    assert f"{_BAR:g}" == "75"   # the text is built from the constant


def test_banner_for_the_held_group_hold_is_exact():
    e = _entry_with(_fund(), _ts("bull"), {"group": HELD_GROUP}, ticker="IVV")
    b = ee.analysis_hold_banner(_decision(e), _ts("bull"))
    assert b["title"] == ("Not a buy: you already hold SPY, which tracks the same "
                          "Broad Market index")
    assert b["body"] == ("No size is offered. 🏠 Grow Today screens IVV out for the same "
                         "reason. Clears when: you no longer hold SPY.")


def test_banner_for_a_thin_fund_has_no_clears_when_and_words_not_dollar_signs():
    e = _entry_with(_fund(aum=_FLOOR - 1), _ts("bull"))
    b = ee.analysis_hold_banner(_decision(e), _ts("bull"))
    assert b["title"] == ("Not a buy: VOO's fund assets are 49.99 million dollars, under the "
                          "floor of 50 million dollars")
    assert b["body"] == "No size is offered. 🏠 Grow Today never buys a fund this small."
    assert "Clears when" not in b["body"]


def test_banner_for_the_up_day_hold_is_exact():
    ts = _ts("flat", 0.1, _at(MON, 10, 0))
    e = _entry_with(_fund(), ts)
    b = ee.analysis_hold_banner(_decision(e), ts)
    assert b["title"] == ("Not an entry today: funds are bought only on an up day "
                          "(S&P +0.1% now, needs +0.5%)")
    assert b["body"] == ("No size is offered today. 🏠 Grow Today applies the same rule. "
                         "Clears when: a read during the session shows the S&P up 0.5% or more.")
    assert MARKET_TONE_BULL_PCT == 0.5


def test_banner_for_an_unread_hold_starts_no_decision_on():
    e = _entry_with(_fund(total=80.0, etf_facts=None), _ts("bull"))
    b = ee.analysis_hold_banner(_decision(e), _ts("bull"))
    assert b["title"].startswith("No decision on VOO")
    assert b["body"] == ("No buy call until it can be read; re-checked every time you open "
                         "this page. Clears when: it can be read.")


def test_banner_lists_the_second_hold_under_also_and_never_says_verdict_stands():
    # A 70 fund on a flat day: the score hold binds (policy, first), the up-day hold is "Also".
    ts = _ts("flat", 0.1, _at(MON, 10, 0))
    e = _entry_with(_fund(total=70.0), ts)
    assert [h["check"] for h in e["holds"]] == ["fund_bar", "fund_up_day"]
    b = ee.analysis_hold_banner(_decision(e), ts)
    assert b["title"].startswith("Not a buy: a fund needs a composite of 75")
    assert " Also: funds are bought only on an up day (S&P +0.1% now, needs +0.5%)." in b["body"]
    assert b["body"].endswith("Clears when: VOO's composite reaches 75.")
    for text in (b["title"], b["body"]):
        assert "verdict stands" not in text.lower()


def test_a_stock_banner_is_unchanged_by_the_fund_branch():
    stock = ee.analysis_hold_banner(
        {"entry_checked": True, "offer_size": False, "held": False,
         "hold": {"check": "tone", "reason": "market risk-off", "clears_when": "x"},
         "holds": [{"check": "tone", "reason": "market risk-off"}]},
        {"available": True, "source": "live"})
    assert stock["title"] == "Not an entry today — deferred: market risk-off"
    assert "The verdict stands on its own numbers" in stock["body"]


def test_every_text_has_no_dollar_sign_and_no_bold_marker():
    legs = [fbb.LEG_TOTAL_UNREAD, fbb.LEG_AUM_UNREAD, fbb.LEG_AUM_LOW, fbb.LEG_SCORE,
            fbb.LEG_UP_DAY, fbb.LEG_CHECK_FAILED, fbb.LEG_GROUP_HELD, fbb.LEG_GROUP_UNREAD,
            fbb.LEG_DATE_UNREAD, "no-such-leg"]
    texts = []
    for leg in legs:
        t = fbb.hold_text(leg, ticker="VOO", total=74.9, aum=_FLOOR - 1, held="SPY",
                          group="Broad Market", pct=0.1)
        texts += [v for v in t.values() if isinstance(v, str)]
    texts += [fbb.pass_detail("VOO", 80.0, 2e10, True), fbb.up_day_pass_detail(0.9),
              fbb.PASS_DETAIL_LISTED, fbb.money_words(_FLOOR)]
    assert texts
    for text in texts:
        assert "$" not in text and "**" not in text, text


def test_interpolated_names_cannot_smuggle_a_dollar_sign_or_a_bold_marker():
    t = fbb.hold_text(fbb.LEG_GROUP_HELD, ticker="V**OO$", held="S$PY**", group="Br**oad $ Mkt")
    for v in t.values():
        if isinstance(v, str):
            assert "$" not in v and "**" not in v


def test_format_boundaries_come_from_the_constants():
    assert fbb.hold_text(fbb.LEG_SCORE, ticker="X", total=74.9)["banner_title"].endswith(
        "(X is 74.9)")
    # A figure just under the bar never prints as the bar.
    assert "(X is 74.9)" in fbb.hold_text(fbb.LEG_SCORE, ticker="X", total=74.96)["banner_title"]
    assert fbb.money_words(_FLOOR) == "50 million dollars"
    assert fbb.money_words(_FLOOR - 1) == "49.99 million dollars"
    assert fbb.money_words(1.5e9) == "1.5 billion dollars"
    assert fbb.money_words(float("nan")) == "an unreadable amount"
    assert fbb.money_words(None) == "an unreadable amount"
    assert fbb.money_words(True) == "an unreadable amount"


def test_hold_text_never_raises_on_garbage():
    for kw in ({}, {"ticker": None, "total": "x", "aum": object(), "pct": float("nan")},
               {"held": 5, "group": ["a"]}):
        for leg in (fbb.LEG_SCORE, fbb.LEG_AUM_LOW, fbb.LEG_UP_DAY, fbb.LEG_GROUP_HELD, None, 3):
            t = fbb.hold_text(leg, **kw)
            assert isinstance(t["banner_title"], str) and t["banner_title"]


def test_not_a_buy_checks_are_the_three_fund_checks():
    assert fbb.NOT_A_BUY_CHECKS == frozenset({"fund_bar", "fund_bar_unread", "fund_up_day"})
    assert set(fbb.CHECK_BY_LEG.values()) == set(fbb.NOT_A_BUY_CHECKS)


# ═════════════════════════════ shares label, tiles ═══════════════════════════════
@pytest.mark.parametrize("check,text", [
    ("fund_bar", "— (on hold: fund bar)"),
    ("fund_up_day", "— (on hold: funds buy on up days only)"),
    ("fund_bar_unread", "— (on hold: fund check couldn't run)"),
])
def test_shares_label_for_the_three_checks(check, text):
    assert ee.analysis_shares_label({"hold": {"check": check}}) == text


def _tiles(entry, basis="etf", crashed=False, trend_state=None):
    d = {**ee.analysis_entry_hold(basis=basis, label="Strong Buy", held=False, entry=entry,
                                  check_crashed=crashed), "basis": basis}
    return ee.analysis_gate_tiles(d, trend_state)


def test_fund_tiles_are_appended_last_after_the_stretch_tile():
    ts = _ts("flat", 0.1, _at(MON, 10, 0))
    e = _entry_with(_fund(total=70.0), ts)
    base = ee.analysis_gate_tiles(_decision(ee.entry_check(
        bundle=_fund(), tone_state=ts, checks=())))
    tiles = _tiles(e)
    assert [t["label"] for t in tiles[:len(base)]] == [t["label"] for t in base]
    assert [t["label"] for t in tiles[-2:]] == ["Fund bar", "Fund up day"]
    assert tiles[-2]["state"] is False and tiles[-1]["state"] is False
    assert tiles[-2]["detail"].startswith("composite of 75 or more needed")


def test_fund_tiles_pass_and_unread_states():
    ts = _ts("bull", 0.9, _at(MON, 10, 0))
    tiles = _tiles(_entry_with(_fund(total=80.0), ts))
    assert tiles[-2]["label"] == "Fund bar" and tiles[-2]["state"] is True
    assert tiles[-2]["detail"].startswith("VOO clears the fund bar")
    assert tiles[-1] == {"label": "Fund up day", "state": True,
                         "detail": "Up day: S&P +0.9% (bar +0.5%)"}
    un = _tiles(_entry_with(_fund(total=80.0, etf_facts=None), ts))
    assert un[-2] == {"label": "Fund bar", "state": False,
                      "detail": "No decision: its fund size couldn't be read"}


def test_an_undated_read_shows_on_the_up_day_tile_not_the_bar_tile():
    ts = {"tone": "bull", "sp500_pct": 1.0, "available": True, "as_of": None}
    tiles = _tiles(_entry_with(_fund(total=80.0), ts))
    labels = [t["label"] for t in tiles[-2:]]
    assert labels == ["Fund bar", "Fund up day"]
    assert tiles[-1]["state"] is False and "couldn't be dated" in tiles[-1]["detail"]
    assert tiles[-2]["state"] is True


def test_a_crashed_fund_check_reads_not_checked_on_both_tiles_a_stock_gets_none():
    tiles = _tiles(None, basis="etf", crashed=True)
    # D1 C2: the "Own chart" tile (also "not checked" on a crash) is appended after the fund tiles
    assert tiles[-3:-1] == [{"label": "Fund bar", "state": None, "detail": "not checked"},
                            {"label": "Fund up day", "state": None, "detail": "not checked"}]
    assert tiles[-1] == {"label": "Own chart", "state": None, "detail": "not checked"}
    stock = _tiles(None, basis="equity", crashed=True)
    assert all(t["label"] not in ("Fund bar", "Fund up day") for t in stock)


def test_a_stock_never_gets_a_fund_tile():
    stock = {"asset_type": "stock", "etf_total": 10.0}
    e = _entry_with(stock, _ts("flat", 0.1, _at(MON, 10, 0)))
    assert e["holds"] == [] and e["passed"] == []
    tiles = _tiles(e, basis="equity")
    assert all(t["label"] not in ("Fund bar", "Fund up day") for t in tiles)


# ═════════════════════════════ fund_ctx threading ═════════════════════════════════
def test_entry_check_hands_fund_ctx_to_the_checks_and_defaults_to_none():
    seen = []

    def probe(ctx):
        seen.append(ctx["fund_ctx"])
        return None

    ee.entry_check(checks=(probe,))
    fc = {"listed": True, "group": CLEAR_GROUP}
    ee.entry_check(checks=(probe,), fund_ctx=fc)
    assert seen == [None, fc]


def test_analysis_entry_decision_threads_fund_ctx_into_entry_check(monkeypatch):
    seen = []

    def probe(ctx):
        seen.append(ctx["fund_ctx"])
        return None

    monkeypatch.setattr(ee, "DEFAULT_CHECKS", (probe,))
    fc = {"listed": False, "group": None}
    import datetime as _dt
    for kwargs, want in (({}, None), ({"fund_ctx": fc}, fc)):
        ee.analysis_entry_decision(
            bundle={}, basis="etf", label="Strong Buy", held=False,
            run_ctx={"tone_state": _ts(), "macro_map": {"sectors": set(), "reasons": {}}},
            sector="Technology", classified=True, news_items=[], earnings=None,
            today=_dt.date(2026, 12, 21), **kwargs)
        assert seen[-1] == want


def test_default_checks_carry_the_fund_checks_in_the_spec_order_c2b():
    names = [f.__name__ for f in ee.DEFAULT_CHECKS]
    assert names[:5] == ["check_stale", "check_fund_bar", "check_tone", "check_fund_up_day",
                         "check_macro"]
    assert ee.DEFAULT_CHECKS.index(ee.check_fund_bar) < ee.DEFAULT_CHECKS.index(ee.check_trend)
    assert names[-1] == "check_price_dispute"


def _imported(name):
    import ast
    import pathlib
    src = (pathlib.Path(__file__).resolve().parent.parent / "stock_analyzer"
           / name).read_text(encoding="utf-8")
    got = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Import):
            got |= {a.name.split(".")[-1] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            got |= {n.module.split(".")[-1]} | {a.name for a in n.names}
    return got


def test_import_discipline_no_cycle_into_the_fund_module():
    # entry_eligibility cannot import entry_rr_hold (cycle); fund_buy_bar imports none of the
    # modules that import it.
    assert "entry_rr_hold" not in _imported("entry_eligibility.py")
    assert "fund_buy_bar" in _imported("entry_eligibility.py")
    assert not ({"entry_eligibility", "entry_rr_hold", "etf_candidates", "buy_decision"}
                & _imported("fund_buy_bar.py"))


# ═══════════ review fixes: a stale / other binding hold beside a fund hold ═══════════
_STALE = "2026-11-20"


def _stale_fund_entry(total, ts):
    return ee.entry_check(
        bundle=_fund(total=total, stale_as_of=_STALE), tone_state=ts, ticker="VOO",
        checks=(ee.check_stale, ee.check_fund_bar, ee.check_fund_up_day))


def test_stale_fund_at_70_gets_the_fund_banner_with_the_stale_hold_under_also():
    ts = _ts("bull", 1.0, _at(MON, 10, 0))
    e = _stale_fund_entry(70.0, ts)
    assert e["binding"]["check"] == "stale"              # stale binds first in C2b order
    assert [h["check"] for h in e["holds"]][:2] == ["stale", "fund_bar"]
    b = ee.analysis_hold_banner(_decision(e), ts)
    assert b["title"] == "Not a buy: a fund needs a composite of 75 or more (VOO is 70.0)"
    assert "verdict stands" not in b["body"].lower()
    assert b["body"].startswith("No size is offered. 🏠 Grow Today buys a fund only at 75 or more.")
    assert f"Also: score uses cached data from {_STALE}" in b["body"]
    assert b["body"].endswith("Clears when: VOO's composite reaches 75.")
    assert "fresh data" not in b["body"]                 # the stale hold's clears_when is not used
    assert b["source"] is None


def test_stale_fund_with_both_fund_holds_lists_stale_and_up_day_under_also():
    ts = _ts("flat", 0.1, _at(MON, 10, 0))
    e = _stale_fund_entry(70.0, ts)
    b = ee.analysis_hold_banner(_decision(e), ts)
    assert b["title"].startswith("Not a buy: a fund needs a composite of 75")
    assert "score uses cached data" in b["body"] and "funds are bought only on an up day" in b["body"]
    assert "verdict stands" not in b["body"].lower()


def test_stale_beside_only_an_up_day_hold_keeps_the_stock_path_without_verdict_stands():
    ts = _ts("flat", 0.1, _at(MON, 10, 0))
    e = _stale_fund_entry(80.0, ts)                      # clears the bar; flat day, not listed
    assert [h["check"] for h in e["holds"]] == ["stale", "fund_up_day"]
    b = ee.analysis_hold_banner(_decision(e), ts)
    assert b["title"] == f"Not an entry today — held: score uses cached data from {_STALE}"
    assert "verdict stands" not in b["body"].lower()
    assert b["body"].startswith("No size is offered today.")
    assert "Also: funds are bought only on an up day" in b["body"]


def test_stale_beside_only_a_fund_unread_hold_drops_verdict_stands_too():
    ts = _ts("bull", 1.0, _at(MON, 10, 0))
    e = ee.entry_check(
        bundle=_fund(total=80.0, etf_facts=None, stale_as_of=_STALE), tone_state=ts,
        ticker="VOO", checks=(ee.check_stale, ee.check_fund_bar))
    assert [h["check"] for h in e["holds"]] == ["stale", "fund_bar_unread"]
    b = ee.analysis_hold_banner(_decision(e), ts)
    assert "verdict stands" not in b["body"].lower()
    assert b["title"].startswith("Not an entry today — held:")


def test_a_stock_with_a_stale_hold_has_the_byte_identical_stock_banner():
    stock = {"asset_type": "stock", "stale_as_of": _STALE}
    ts = {"available": True, "tone": "flat", "sp500_pct": 0.0}
    e = ee.entry_check(bundle=stock, tone_state=ts, ticker="ABC",
                       checks=(ee.check_stale, ee.check_tone, ee.check_fund_bar,
                               ee.check_fund_up_day))
    d = {**ee.analysis_entry_hold(basis="equity", label="Strong Buy", held=False, entry=e),
         "basis": "equity"}
    assert ee.analysis_hold_banner(d, {"available": True, "source": "live"}) == {
        "title": f"Not an entry today — held: score uses cached data from {_STALE}",
        "body": ("The verdict stands on its own numbers; no size is offered today. "
                 "📋 Watchlist applies the same check. Clears when: a refresh brings fresh "
                 "data — reload the page."),
        "source": None,
    }


# ═══════════ review fix: a crash inside check_fund_up_day marks the up-day tile ═══════════
def test_a_crash_inside_check_fund_up_day_marks_the_up_day_tile_not_the_bar_tile(monkeypatch):
    def boom(day):
        raise RuntimeError("calendar down")

    monkeypatch.setattr(ee._sp, "session_close", boom)
    ts = _ts("bull", 1.0, _at(MON, 10, 0))
    e = _entry_with(_fund(total=80.0), ts)
    up = next(h for h in e["holds"] if h["check"] == "fund_bar_unread")
    assert up["leg"] == fbb.LEG_CHECK_FAILED and up["origin"] == "fund_up_day"
    tiles = _tiles(e)
    assert tiles[-2]["label"] == "Fund bar" and tiles[-2]["state"] is True
    assert tiles[-1] == {"label": "Fund up day", "state": False,
                         "detail": "No decision: the fund check couldn't run"}


def test_a_crash_inside_check_fund_bar_still_marks_the_bar_tile():
    ts = _ts("bull", 1.0, _at(MON, 10, 0))
    e = ee.entry_check(bundle=_RaisesOnTotal(), tone_state=ts, ticker="VOO",
                       checks=(ee.check_fund_bar,))
    assert e["holds"][0]["origin"] == "fund_bar"
    tiles = _tiles(e)
    assert tiles[-1] == {"label": "Fund bar", "state": False,
                         "detail": "No decision: the fund check couldn't run"}

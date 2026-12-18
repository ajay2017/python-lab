"""W1 C3: macro wording (no change to any trim, size, gate outcome or which events reach a tab).

  FomcActualIsMonthlyAvg   the FOMC card's "Actual" is labelled as the month's average effective
                           rate, so it never reads as the decision's result (series / value unchanged).
  PreEventRuleAddWording   the pre-event "If beat" rule carries no add instruction (D6 pointer).
  PostRulesCaptionAfterOpen the "Check {ticker} pre-market" rule and the post-release caption match
                           the clock (time-context matrix: release day before / after the open,
                           after hours, a weekend visit, a DST change day, an EST date, a holiday).
  MacroExcludedNamedUncovered a name left out of the macro pick is never "no longer covered".
"""
from datetime import date, datetime, timezone

import pandas as pd
import pytest

from stock_analyzer import macro_affected
from stock_analyzer import macro_calendar as mc
from stock_analyzer import macro_playbook as mp
from stock_analyzer import macro_trim_target as mtt
from stock_analyzer.macro_release import post_rules_caption, premarket_window_passed
from stock_analyzer.market_time import ET
from tests.test_macro_playbook import _row

pytestmark = pytest.mark.fast


def _et(y, mo, d, h, mi=0):
    return ET.localize(datetime(y, mo, d, h, mi))        # pytz: never tzinfo=ET


def _utc(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=timezone.utc)


# ── FomcActualIsMonthlyAvg ────────────────────────────────────────────────────

_FOMC_LABEL = "Fed Funds (monthly avg, effective)"


def test_fomc_actual_is_labelled_as_the_monthly_average_effective_rate():
    cfg = mc._FRED_MAP["FOMC Rate Decision"]
    assert cfg["label"] == _FOMC_LABEL
    # the series, transform and unit are unchanged: only the label moved
    assert (cfg["series"], cfg["transform"], cfg["unit"]) == ("FEDFUNDS", "level", "%")
    ev = {"event": "FOMC Rate Decision"}
    mc._apply_reading(ev, "actual", {"status": "ok", "value": 3.64, "period": date(2026, 12, 1)}, cfg)
    assert ev["actual"] == f"{_FOMC_LABEL}: 3.64%"
    # the first number (what _parse_number reads) is still the value, not part of the label
    assert mp._parse_number(ev["actual"]) == pytest.approx(3.64)


def test_no_other_label_changed():
    assert {n: c["label"] for n, c in mc._FRED_MAP.items() if n != "FOMC Rate Decision"} == {
        "CPI Inflation": "CPI YoY", "Non-Farm Payrolls": "NFP Chg",
        "GDP Advance Estimate": "GDP QoQ Ann.", "PPI Producer Prices": "PPI MoM",
        "Retail Sales": "Retail Sales MoM",
    }


# ── PreEventRuleAddWording ────────────────────────────────────────────────────

def test_the_if_beat_rule_has_no_add_instruction_and_points_to_analysis():
    # Non-Farm Payrolls: Financials bull +2.5 (> the mention move) and bear -2.0 (both lines)
    text = mp._post_event_rules(_row(Ticker="XYZ", Sector="Financials"), "Non-Farm Payrolls")
    bull = [p for p in text.split("  ·  ") if p.startswith("**If Strong Beat:**")]
    assert len(bull) == 1
    assert "30-min" not in text and "candle" not in text and "before adding" not in text
    assert "Resist chasing the open gap on XYZ." in bull[0]
    assert "For an add, check 📈 Analysis" in bull[0] and "Grow Today" in bull[0]


# ── PostRulesCaptionAfterOpen ─────────────────────────────────────────────────

D = date(2027, 3, 15)      # the Monday after the 2027-03-14 spring-forward change


@pytest.mark.parametrize("now,want", [
    (_et(2027, 3, 15, 8, 0), False),       # release day, before the open (and before the 08:30 print)
    (_et(2027, 3, 15, 8, 45), False),      # released, pre-market still open
    (_et(2027, 3, 15, 9, 29), False),
    (_et(2027, 3, 15, 9, 30), True),       # the open: the window has passed
    (_et(2027, 3, 15, 10, 0), True),
    (_et(2027, 3, 15, 17, 0), True),       # after hours
    (_et(2027, 3, 12, 12, 0), False),      # the Friday before: still ahead
    (_et(2027, 3, 20, 12, 0), True),       # a Saturday visit the week after
])
def test_premarket_window_for_an_0830_release(now, want):
    assert premarket_window_passed(D, "08:30", now) is want


@pytest.mark.parametrize("now,want", [
    (_utc(2027, 3, 15, 12, 0), False),     # 08:00 EDT (UTC-4 after the change)
    (_utc(2027, 3, 15, 13, 29), False),    # 09:29 EDT
    (_utc(2027, 3, 15, 13, 30), True),     # 09:30 EDT
    (_utc(2027, 3, 15, 14, 0), True),      # 10:00 EDT: a UTC-5 misread would say 09:00 (False)
])
def test_premarket_window_on_the_dst_change_monday(now, want):
    assert premarket_window_passed(D, "08:30", now) is want


@pytest.mark.parametrize("now,want", [
    (_utc(2027, 2, 11, 12, 0), False),     # 07:00 EST (UTC-5)
    (_utc(2027, 2, 11, 14, 29), False),    # 09:29 EST
    (_utc(2027, 2, 11, 14, 30), True),     # 09:30 EST
])
def test_premarket_window_on_an_est_date(now, want):
    assert premarket_window_passed(date(2027, 2, 11), "08:30", now) is want


@pytest.mark.parametrize("now,want", [
    (_et(2027, 3, 17, 10, 0), False),      # FOMC day before the 14:00 release: tomorrow's window
    (_et(2027, 3, 17, 15, 0), False),      # released, but "pre-market" means Thursday's: still ahead
    (_et(2027, 3, 18, 8, 0), False),
    (_et(2027, 3, 18, 9, 30), True),
    (_et(2027, 3, 20, 12, 0), True),       # a Saturday visit
])
def test_premarket_window_for_a_1400_release_is_the_next_session(now, want):
    assert premarket_window_passed(date(2027, 3, 17), "14:00", now) is want


def test_premarket_window_skips_a_holiday_and_the_weekend():
    # a 14:00 release on Thu 2026-12-24: 12-25 is a holiday, 12-26/27 the weekend -> Mon 12-28
    rel = date(2026, 12, 24)
    assert premarket_window_passed(rel, "14:00", _et(2026, 12, 25, 10, 0)) is False
    assert premarket_window_passed(rel, "14:00", _et(2026, 12, 28, 9, 29)) is False
    assert premarket_window_passed(rel, "14:00", _et(2026, 12, 28, 9, 30)) is True


def test_premarket_window_with_an_unknown_time_uses_the_release_day():
    assert premarket_window_passed(D, None, _et(2027, 3, 15, 8, 0)) is False
    assert premarket_window_passed(D, None, _et(2027, 3, 15, 10, 0)) is True
    assert premarket_window_passed(D, "garbage", _et(2027, 3, 15, 10, 0)) is True


def test_premarket_window_unreadable_input_keeps_the_pre_market_wording():
    assert premarket_window_passed(None, "08:30", _et(2027, 3, 15, 10, 0)) is False
    assert premarket_window_passed(D, "08:30", None) is False


def test_naive_now_is_read_as_et():
    assert premarket_window_passed(D, "08:30", datetime(2027, 3, 15, 10, 0)) is True
    assert premarket_window_passed(D, "08:30", datetime(2027, 3, 15, 8, 0)) is False


def test_the_rule_line_says_pre_market_before_the_window_closes_and_now_after():
    row = _row(Ticker="XYZ", Sector="Financials")
    before = mp._post_event_rules(row, "Non-Farm Payrolls")
    assert "Check XYZ pre-market." in before and "pre-market window has passed" not in before
    after = mp._post_event_rules(row, "Non-Farm Payrolls", premarket_passed=True)
    assert "Check XYZ now; the pre-market window has passed." in after
    assert "pre-market." not in after
    # the default is unchanged for every other caller
    assert mp._post_event_rules(row, "Non-Farm Payrolls", False) == before


def _event(ev_date, time_et, name="Non-Farm Payrolls"):
    return {"event": name, "date": ev_date, "impact": "HIGH", "time_et": time_et,
            "category": "Employment", "days_label": "", "description": ""}


@pytest.mark.parametrize("now,want_now", [
    (_et(2027, 3, 15, 8, 0), False),       # before the print
    (_et(2027, 3, 15, 8, 45), False),      # printed, pre-market open
    (_et(2027, 3, 15, 10, 0), True),
    (_et(2027, 3, 15, 17, 0), True),       # after hours
    (_et(2027, 3, 20, 12, 0), True),       # weekend visit
    (_utc(2027, 3, 15, 12, 0), False),     # DST change Monday, 08:00 EDT
    (_utc(2027, 3, 15, 14, 0), True),      # DST change Monday, 10:00 EDT
])
def test_the_playbook_rules_follow_the_clock(monkeypatch, now, want_now):
    monkeypatch.setattr(mp, "today_et", lambda: D)
    port = pd.DataFrame([_row(Ticker="XYZ", Sector="Financials")])
    pb = mp.build_event_playbooks([_event(D, "08:30")], port, 5000.0, now=now)[0]
    (pos,) = pb["positions"]
    rule = pos["post_event"]
    assert ("the pre-market window has passed" in rule) is want_now
    assert ("Check XYZ pre-market." in rule) is (not want_now)
    assert "30-min" not in rule


def test_the_fomc_rule_keeps_pre_market_until_the_next_sessions_window_closes(monkeypatch):
    monkeypatch.setattr(mp, "today_et", lambda: date(2027, 3, 17))
    port = pd.DataFrame([_row(Ticker="XYZ", Sector="Semiconductors")])   # FOMC bear -2.2
    ev = _event(date(2027, 3, 17), "14:00", "FOMC Rate Decision")
    after_release = mp.build_event_playbooks([ev], port, 5000.0, now=_et(2027, 3, 17, 15, 0))[0]
    assert after_release["released"] is True
    assert "Check XYZ pre-market." in after_release["positions"][0]["post_event"]


def test_post_rules_caption_matches_the_clock_wording():
    out = post_rules_caption(True, "08:30")
    assert "apply these rules now" in out
    assert "pre-market" in out and "check now" in out
    # before the release: unchanged
    assert post_rules_caption(False, "08:30") == (
        "These rules apply when the release drops (08:30 ET). "
        "Have a plan before the release — not after.")


# ── MacroExcludedNamedUncovered ───────────────────────────────────────────────

def _all_covered_item(names, sizes, exposure=40.0):
    return {
        "kind": "macro", "action": {"type": "WATCH"},
        "why": mtt.all_covered_why(exposure, macro_affected.affected_text(names)),
        "_macro_all_covered": {"exposure_pct": exposure, "names": list(names),
                               "trim_shares": dict(sizes)},
    }


def _resolved(*tickers):
    return [{"ticker": t} for t in tickers]


def test_a_name_left_out_of_the_pick_is_not_named_no_longer_covered():
    # AAA was macro_exclude'd (not in sizes) AND is a resolved breach; BBB was sized.
    it = _all_covered_item(["AAA", "BBB", "CCC"], {"BBB": 5, "CCC": 4})
    (out,) = macro_affected.refresh_after_recovery([it], _resolved("AAA", "BBB"), {})
    assert "the stop-breach sale on BBB is off" in out["why"]
    assert "AAA is off" not in out["why"] and "on AAA" not in out["why"]
    assert "CCC is off" not in out["why"]


def test_a_sized_name_that_recovered_is_still_named():
    it = _all_covered_item(["AAA", "BBB"], {"AAA": 5, "BBB": 5})
    (out,) = macro_affected.refresh_after_recovery([it], _resolved("AAA", "BBB"), {})
    assert "the stop-breach sale on AAA, BBB is off" in out["why"]


def test_only_an_excluded_name_resolved_leaves_the_card_as_built():
    it = _all_covered_item(["AAA", "BBB"], {"BBB": 5})
    (out,) = macro_affected.refresh_after_recovery([it], _resolved("AAA"), {})
    assert out == it

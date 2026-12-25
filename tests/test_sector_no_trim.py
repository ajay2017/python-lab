"""RiskAdvisorElevatedVsRoom C2: `sector_no_trim` (the sector no-trim card line, the Trade
Journal lines, the Health line), the `portfolio.alerts` sector leg, the portfolio_thesis line
and the concentration.py raw fields. Spec: docs/plans/risk-advisor-elevated-vs-room.md BUILD SPEC."""
import ast
import inspect
from datetime import date, datetime, timezone

import pandas as pd
import pytest

from stock_analyzer import concentration, concentration_band as cb
from stock_analyzer import portfolio, portfolio_thesis
from stock_analyzer import sector_no_trim as snt
from stock_analyzer import stale_withhold as sw
from stock_analyzer.buy_check_state import UNPRICED_ALL
from stock_analyzer.constants import (
    SECTOR_CEILING, SECTOR_ELEVATED, SECTOR_TRIM_TRIGGER, SINGLE_NAME_CEILING,
    SINGLE_NAME_TRIM_TRIGGER,
)
from stock_analyzer.coord_freshness import FRESH, STALE
from tests.conftest import make_port_df
from tests.test_a6_c5_signals import _view
from tests.test_stale_withhold import BOOK, ET, _bs, _memo, _row, _sig
from tests.test_stale_withhold_c1b import _act

pytestmark = pytest.mark.fast

C, T, E = SECTOR_CEILING, SECTOR_TRIM_TRIGGER, SECTOR_ELEVATED
N15, N18 = SINGLE_NAME_CEILING, SINGLE_NAME_TRIM_TRIGGER


def _ok(sector="Tech", rec="No trim: Tech is 30.0% of your holdings."):
    return {"type": "sector_concentration", "priority": "OK", "sector_band": "under_cap",
            "sector": sector, "recommendation": rec}


def _band(sector="Tech", rec="No trim: Tech is 36.0% of your holdings, buys held."):
    return {"type": "sector_concentration", "priority": "MEDIUM", "sector_band": "at_cap",
            "sector": sector, "recommendation": rec}


def _read(book, view="__view__"):
    v = _view(_act("deterioration_exit", "AAA")) if view == "__view__" else view
    return {"view": v, "why": None, "book": book, "partial": None}


def _cur_read():
    return _read(_bs())


# ── is_no_trim ───────────────────────────────────────────────────────────────

def test_is_no_trim_only_for_the_two_no_trim_cards():
    assert snt.is_no_trim(_ok()) and snt.is_no_trim(_band())
    high = dict(_ok(), priority="HIGH", sector_band="trim")
    assert not snt.is_no_trim(high)
    assert not snt.is_no_trim(dict(_ok(), sector_band="at_cap"))     # (OK, at_cap)
    assert not snt.is_no_trim(dict(_band(), sector_band="under_cap"))
    assert not snt.is_no_trim(dict(_ok(), type="single_name_concentration"))
    assert not snt.is_no_trim({"type": "sector_concentration", "priority": "OK"})
    for junk in (None, "x", 5, [], {}):
        assert snt.is_no_trim(junk) is False


# ── card_line: the time-context matrix on the verified read ──────────────────

_OFF = sw.text("offline", noun="sector trim")          # step 1: not a no-trim rec / no sector
_OFF_TECH = sw.text("offline", noun="Tech trim")       # step 2: the read check's own wording


def test_card_line_current_book_with_every_holding_priced_states_the_recommendation():
    for rec in (_ok(), _band()):
        out = snt.card_line(rec, _cur_read(), {})
        assert out == {"withheld": False, "cover": None, "text": rec["recommendation"],
                       "refresh": False}


def test_card_line_a_buy_logged_after_the_build_is_changed():
    live = _sig(_row("AAA", 15), _row("BBB", 5), _row("CCC", 2.5))     # backdated / late BUY
    read = _read(_bs(epoch=4, live_sig=live, reduce_freshness=STALE))
    out = snt.card_line(_ok(), read, {})
    assert out["withheld"] is True and out["refresh"] is True and out["cover"] is None
    assert out["text"] == sw.text("changed", noun="Tech trim")
    assert out["text"].startswith("No Tech trim decision: your holdings or sectors changed")


def test_card_line_a_sell_logged_a_day_late_is_changed_both_directions():
    live = _sig(_row("AAA", 10), _row("BBB", 2), _row("CCC", 2.5))     # BBB part-sold
    out = snt.card_line(_band(), _read(_bs(epoch=4, live_sig=live, reduce_freshness=STALE)), {})
    assert out["withheld"] and out["refresh"] and out["text"] == sw.text("changed", noun="Tech trim")


def test_card_line_weekend_holiday_and_dst_day_reads_are_unread_with_refresh():
    fri = _memo(date_iso="2026-12-18")
    for today in (date(2026, 12, 19), date(2026, 12, 21)):               # Sat, Mon on Friday's build
        out = snt.card_line(_ok(), _read(_bs(memo=fri, today=today)), {})
        assert out["withheld"] and out["refresh"]
        assert out["text"] == sw.text("unread", noun="Tech trim")
    hol = snt.card_line(_ok(), _read(_bs(memo=_memo(date_iso="2026-12-24"),
                                         today=date(2026, 12, 25))), {})
    assert hol["text"] == sw.text("unread", noun="Tech trim") and hol["refresh"]
    # the DST day before the first build: 2027-03-14 00:30 EST (05:30 UTC) vs the 13th's memo
    dst = datetime(2027, 3, 14, 5, 30, tzinfo=timezone.utc)
    out = snt.card_line(_ok(), _read(_bs(memo=_memo(date_iso="2027-03-13"), today=dst)), {})
    assert out["text"] == sw.text("unread", noun="Tech trim") and out["refresh"]
    # after hours, no build today: yesterday's memo at 20:00 ET
    late = datetime(2026, 12, 22, 20, 0, tzinfo=ET)
    out = snt.card_line(_ok(), _read(_bs(memo=_memo(date_iso="2026-12-21"), today=late)), {})
    assert out["text"] == sw.text("unread", noun="Tech trim") and out["refresh"]


def test_card_line_offline_reads_have_no_refresh():
    naive = datetime(2026, 12, 22, 12, 0)                               # naive clock: offline
    for read in (_read(_bs(today=naive)),
                 _read(_bs(brief_offline=True)),
                 _read(_bs(), view=None)):                              # CURRENT, view unread
        out = snt.card_line(_ok(), read, {})
        assert out == {"withheld": True, "cover": None, "text": _OFF_TECH, "refresh": False}


@pytest.mark.parametrize("read", [None, "x", {}, 7, {"book": "x"}, {"book": {"state": "weird"}}])
def test_card_line_garbage_reads_fail_closed(read):
    assert snt.card_line(_ok(), read, {}) == {
        "withheld": True, "cover": None, "text": _OFF_TECH, "refresh": False}


def test_card_line_not_a_no_trim_rec_or_no_sector_is_withheld_offline():
    cur = _cur_read()
    for rec in (dict(_ok(), priority="HIGH", sector_band="trim"), None, "x", {},
                dict(_ok(), sector=None), dict(_ok(), sector="  ")):
        assert snt.card_line(rec, cur, {}) == {
            "withheld": True, "cover": None, "text": _OFF, "refresh": False}


def test_card_line_a_missing_recommendation_is_withheld():
    for r in (None, "", 5):
        out = snt.card_line(dict(_ok(), recommendation=r), _cur_read(), {})
        assert out["withheld"] and out["text"] == _OFF


def test_card_line_unpriced_cases():
    cur = _cur_read()
    unknown = snt.card_line(_ok(), cur, None)
    assert unknown == {"withheld": True, "cover": None, "refresh": False, "text":
                       "No Tech trim decision: the app couldn't check whether every holding "
                       "was priced."}
    same = snt.card_line(_ok(), cur, {"ZZZ": "Tech", "AAA": "Energy"})
    assert same["text"] == ("No Tech trim decision: ZZZ couldn't be priced, so Tech's real "
                            "weight may be higher than shown.")
    assert same["withheld"] and same["refresh"] is False
    # a name whose sector is unknown could be in any sector; the union is sorted
    union = snt.card_line(_band(), cur, {"MMM": UNPRICED_ALL, "ZZZ": "Tech", "AAA": "Energy",
                                         "BBB": "Tech"})
    assert union["text"] == ("No Tech trim decision: BBB, MMM and ZZZ couldn't be priced, so "
                             "Tech's real weight may be higher than shown.")
    # an unpriced holding in ANOTHER sector does not withhold this card
    other = snt.card_line(_ok(), cur, {"AAA": "Energy"})
    assert other["withheld"] is False
    for junk in ([], "x", 5):
        assert snt.card_line(_ok(), cur, junk)["withheld"] is True


def test_card_line_read_check_comes_before_the_unpriced_check():
    live = _sig(_row("AAA", 15), _row("BBB", 5), _row("CCC", 2.5))
    out = snt.card_line(_ok(), _read(_bs(epoch=4, live_sig=live, reduce_freshness=STALE)),
                        {"ZZZ": "Tech"})
    assert out["text"] == sw.text("changed", noun="Tech trim") and out["refresh"] is True


# ── journal_lines ────────────────────────────────────────────────────────────

def _cc(**kw):
    base = dict(name_breach=False, sector_hard=False, post_name_wt=10.0,
                post_sector_wt_raw=30.0, post_total=100_000.0)
    base.update(kw)
    return base


def _pdf(extra=()):
    rows = [{"ticker": "A", "weight": 30.0, "sector": "Tech", "market_value": 30_000.0},
            {"ticker": "B", "weight": 20.0, "sector": "Health", "market_value": 20_000.0},
            {"ticker": "C", "weight": 10.0, "sector": "Other", "market_value": 10_000.0}]
    return make_port_df(rows + list(extra))


def test_journal_name_lines():
    out = snt.journal_lines(_cc(name_breach=True, post_name_wt=16.04), "AAA", "Tech", _pdf())
    assert out["name"] == (f"**AAA** is now ~**16.0%** of your book, at or above the {N15:.0f}% "
                           f"single-name cap: adds to it are held, and no trim is made at or "
                           f"below {N18:.0f}%.")
    out = snt.journal_lines(_cc(name_breach=True, post_name_wt=19.0), "AAA", "Tech", _pdf())
    assert out["name"] == (f"**AAA** is now ~**19.0%** of your book, over the {N18:.0f}% "
                           f"single-name trim trigger: adds to it are held, and 🏠 Act Today "
                           f"states today's trim of it back to {N15:.0f}%.")
    out = snt.journal_lines(_cc(name_breach=True, post_name_wt=18.0), "AAA", "Tech", _pdf())
    assert "at or above the" in out["name"]                     # 18.0 is not over the trigger
    assert snt.journal_lines(_cc(), "AAA", "Tech", _pdf()) == {"name": None, "sector": None}


def test_journal_sector_at_cap_line():
    out = snt.journal_lines(_cc(sector_hard=True, post_sector_wt_raw=36.04), "A", "Tech", _pdf())
    assert out["sector"] == (f"Sector **Tech** is now ~**36.0%**, at or above your {C:.0f}% "
                             f"sector cap: new buys in it are held. No trim below {T:.0f}%.")


def test_journal_sector_trim_largest():
    # Tech post-trade 38.5% is above every other real sector (Health 20% of 100,000)
    out = snt.journal_lines(_cc(sector_hard=True, post_sector_wt_raw=38.5), "A", "Tech", _pdf())
    assert out["sector"] == (f"Sector **Tech** is now ~**38.5%**, at or above the {T:.0f}% "
                             f"sector trim trigger: new buys in it are held, and 🏠 Act Today "
                             f"states today's trim of it back to {E:.0f}% of what stays "
                             f"invested.")


def test_journal_sector_trim_not_largest():
    # Health is 45% of the post-trade book: Tech at 38.5% is not the largest
    pdf = make_port_df([
        {"ticker": "A", "weight": 30.0, "sector": "Tech", "market_value": 30_000.0},
        {"ticker": "B", "weight": 45.0, "sector": "Health", "market_value": 45_000.0}])
    out = snt.journal_lines(_cc(sector_hard=True, post_sector_wt_raw=38.5), "A", "Tech", pdf)
    assert out["sector"] == (f"Sector **Tech** is now ~**38.5%**, at or above your {C:.0f}% "
                             f"sector cap: new buys in it are held. No trim: 🏠 Act Today "
                             f"sizes a sector trim only for your largest sector.")


def test_journal_sector_trim_largest_unknown():
    unusable = (None, pd.DataFrame(), pd.DataFrame({"Sector": ["Tech"]}))
    for pdf in unusable:
        out = snt.journal_lines(_cc(sector_hard=True, post_sector_wt_raw=38.5), "A", "Tech", pdf)
        assert out["sector"] == (f"Sector **Tech** is now ~**38.5%**, at or above the {T:.0f}% "
                                 f"sector trim trigger: new buys in it are held; 🏠 Act Today "
                                 f"decides the trim on Home's next build.")
    # a missing post_total is also unknown
    out = snt.journal_lines(_cc(sector_hard=True, post_sector_wt_raw=38.5, post_total=None),
                            "A", "Tech", _pdf())
    assert "decides the trim on Home's next build" in out["sector"]


def test_journal_unclassified_or_blank_sector():
    for sector, shown in (("Other", "Other"), ("", "Other"), (None, "Other")):
        out = snt.journal_lines(_cc(sector_hard=True, post_sector_wt_raw=40.0), "A", sector, _pdf())
        assert out["sector"] == (f"**{shown}** (no sector yet) is now ~**40.0%**: it is outside "
                                 f"the {C:.0f}% sector cap, so no sector trim is made for it.")


def test_journal_lines_never_raise_on_garbage():
    for cc in (None, "x", 5, [], {"name_breach": True}):
        out = snt.journal_lines(cc, "A", "Tech", _pdf())
        assert set(out) == {"name", "sector"}


def test_assess_add_concentration_carries_the_raw_sector_share_and_post_total():
    cc = concentration.assess_add_concentration(
        ticker="A", add_shares=10, price=100.0, existing_name_mv=0.0, sector_mv=36_000.0,
        portfolio_value=100_000.0, single_ceiling=N15, sector_ceiling=C, sector_elevated=E)
    assert cc["post_total"] == 101_000.0
    assert cc["post_sector_wt_raw"] == pytest.approx(37_000.0 / 101_000.0 * 100.0)
    assert cc["post_sector_wt"] == round(cc["post_sector_wt_raw"], 1)
    assert cc["sector_hard"] is True


# ── health_line (more in test_portfolio_health) ──────────────────────────────

def test_health_line_has_no_markup_dollar_or_retired_copy():
    for sp, nw in ((30.0, 12.0), (36.0, 12.0), (39.0, 12.0), (30.0, 16.0), (30.0, 19.0)):
        t = snt.health_line({"sector_raw_pct": sp, "sector_raw_name": "Tech",
                             "max_name_wt": nw, "worst_name": "AAA"})
        assert "$" not in t and "**" not in t and "<" not in t
        assert "trim before adding" not in t and "hard cap" not in t.lower()


# ── portfolio.alerts sector leg ──────────────────────────────────────────────

def _alert_df(*mvs_by_sector):
    rows = []
    for i, (sec, mv) in enumerate(mvs_by_sector):
        for j in range(4):       # split so no single name trips the single-name alert
            rows.append({"Ticker": f"S{i}{j}", "Weight (%)": mv / 4000.0, "Market Value": mv / 4,
                         "Sector": sec, "Signal": "Hold", "P&L (%)": 0.0, "Stop": 90.0,
                         "Price": 100.0, "Gap to Stop (%)": 10.0, "Score": 60.0,
                         "Shares": 10})
    return pd.DataFrame(rows)


def _sector_alerts(df):
    return [a["msg"] for a in portfolio.alerts(df) if "🏭" in a["msg"]]


def test_alerts_sector_leg_bands():
    # Tech 39 (trim, largest), Health 20, Energy 41? build separately
    msgs = _sector_alerts(_alert_df(("Tech", 39_000.0), ("Health", 61_000.0 - 21_000.0),
                                    ("Energy", 21_000.0)))
    # Health 40% is the largest and at the trigger; Tech 39% is not the largest
    assert msgs == [
        f"🏭 **Tech** is 39.0% of portfolio, at or above your {C:.0f}% sector cap: new buys in "
        f"it are held. No trim: 🏠 Act Today sizes a sector trim only for your largest sector.",
        f"🏭 **Health** is 40.0% of portfolio, at or above the {T:.0f}% sector trim trigger: "
        f"new buys in it are held, and 🏠 Act Today states today's trim of it back to "
        f"{E:.0f}% of what stays invested.",
    ]
    msgs = _sector_alerts(_alert_df(("Tech", 36_000.0), ("Health", 64_000.0 - 30_000.0),
                                    ("Energy", 30_000.0)))
    assert msgs == [
        f"🏭 **Tech** is 36.0% of portfolio, at or above your {C:.0f}% sector cap: new buys in "
        f"it are held. No trim below {T:.0f}%."]


def test_alerts_sector_leg_under_cap_other_and_unreadable():
    assert _sector_alerts(_alert_df(("Tech", 34_990.0), ("Health", 30_000.0),
                                    ("Energy", 20_000.0), ("Fin", 15_010.0))) == []
    assert _sector_alerts(_alert_df(("Other", 60_000.0), ("Tech", 20_000.0),
                                    ("Health", 20_000.0))) == []
    # no Market Value column: no sector line (never a guess)
    df = _alert_df(("Tech", 50_000.0), ("Health", 50_000.0)).drop(columns=["Market Value"])
    assert _sector_alerts(df) == []


def test_alerts_sector_leg_levels_and_category():
    a = [x for x in portfolio.alerts(_alert_df(("Tech", 40_000.0), ("Health", 60_000.0 - 30_000.0),
                                               ("Energy", 30_000.0))) if "🏭" in x["msg"]]
    assert len(a) == 1 and a[0]["level"] == "warning" and a[0]["category"] == "concentration"
    assert "high sector concentration" not in a[0]["msg"]


# ── portfolio_thesis :181 ────────────────────────────────────────────────────

def test_portfolio_thesis_sector_line():
    src = inspect.getsource(portfolio_thesis)
    assert (f"A sector is at or above the {{SECTOR_CEILING:.0f}}% sector cap; 🔗 Risk Analysis "
            f"states today's decision on it.") in src
    assert "is elevated above the" not in src.split("sector_elevated")[1][:200]


# ── source scans ─────────────────────────────────────────────────────────────

def test_sector_no_trim_and_band_are_gate_files_and_pure():
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root / ".claude" / "hooks"))
    import pre_tool_checks as p
    for f in ("concentration_band.py", "sector_no_trim.py"):
        assert f"stock_analyzer/{f}" in p._GATE_FILES
    tree = ast.parse(inspect.getsource(snt))
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not any(m and ("streamlit" in m or m.endswith(".db")) for m in mods)
    # no hard-coded thresholds: every % figure in the text comes from a constant
    src = inspect.getsource(snt)
    assert "35%" not in src and "38%" not in src and "18%" not in src

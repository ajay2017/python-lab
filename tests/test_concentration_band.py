"""RiskAdvisorElevatedVsRoom C1: `concentration_band` (the one place that bands a sector /
single-name weight and prints a raw share), the sector trim trigger's invariants, and the
readers that now use it (G-16 in daily_briefing, sector_fit, the watchlist_offline sentence)."""
import ast
import inspect
import math
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import concentration_band as cb
from stock_analyzer import daily_briefing, sector_fit
from stock_analyzer.constants import (
    SECTOR_CEILING, SECTOR_ELEVATED, SECTOR_TRIM_TRIGGER, SINGLE_NAME_CEILING,
    SINGLE_NAME_TRIM_TRIGGER,
)
from tests.conftest import make_port_df

pytestmark = pytest.mark.fast


def test_constants_are_ordered():
    assert SECTOR_ELEVATED < SECTOR_CEILING < SECTOR_TRIM_TRIGGER
    assert SINGLE_NAME_CEILING < SINGLE_NAME_TRIM_TRIGGER


def test_sector_band_edges():
    assert cb.sector_band(34.99) == cb.UNDER
    assert cb.sector_band(35.0) == cb.AT_CAP
    assert cb.sector_band(37.99) == cb.AT_CAP
    assert cb.sector_band(38.0) == cb.TRIM
    assert cb.sector_band(34.9999996) == cb.AT_CAP      # rounds to 35.0 at 6 dp
    assert cb.sector_band(37.9999996) == cb.TRIM
    assert cb.sector_band(0) == cb.UNDER
    for bad in (None, float("nan"), float("inf"), "x"):
        assert cb.sector_band(bad) is None


def test_name_band_edges_trim_is_strictly_above():
    assert cb.name_band(14.9) == cb.UNDER
    assert cb.name_band(15.0) == cb.AT_CAP
    assert cb.name_band(18.0) == cb.AT_CAP
    assert cb.name_band(18.1) == cb.TRIM
    assert cb.name_band(None) is None and cb.name_band(float("nan")) is None


def test_pct_text_floors_to_one_decimal():
    assert cb.pct_text(34.96) == "34.9"
    assert cb.pct_text(37.96) == "37.9"
    assert cb.pct_text(35.0) == "35.0"
    assert cb.pct_text(38.0) == "38.0"
    assert cb.pct_text(34.999999) == "34.9"
    assert cb.pct_text(34.9999996) == "35.0"
    assert cb.pct_text(None) == "—" and cb.pct_text(float("nan")) == "—"


def test_pct_of():
    assert cb.pct_of(35.0, 100.0) == 35.0
    assert cb.pct_of(1, 3) == round(1 / 3 * 100, 6)
    for v, d in ((-1, 100), (1, 0), (1, -5), (None, 100), (1, None), (float("nan"), 100),
                 (1, float("inf"))):
        assert cb.pct_of(v, d) is None


def _df(rows):
    return pd.DataFrame(rows)


def test_raw_sector_pcts_excludes_other_nan_blank_from_keys_but_counts_them_in_total():
    df = _df([
        {"Sector": "Tech", "Market Value": 30.0},
        {"Sector": "Health", "Market Value": 10.0},
        {"Sector": "Other", "Market Value": 20.0},
        {"Sector": float("nan"), "Market Value": 10.0},
        {"Sector": "  ", "Market Value": 10.0},
        {"Sector": None, "Market Value": 20.0},
    ])
    out = cb.raw_sector_pcts(df)
    assert out == {"Tech": 30.0, "Health": 10.0}            # of a 100 total
    assert cb.raw_sector_pcts(df, denom=200.0) == {"Tech": 15.0, "Health": 5.0}


def test_raw_sector_pcts_strips_keys_and_sums_rows():
    df = _df([{"Sector": " Tech ", "Market Value": 10.0}, {"Sector": "Tech", "Market Value": 15.0},
              {"Sector": "Health", "Market Value": 75.0}])
    assert cb.raw_sector_pcts(df) == {"Tech": 25.0, "Health": 75.0}


def test_raw_sector_pcts_bad_market_values_count_as_zero():
    df = _df([{"Sector": "Tech", "Market Value": float("nan")},
              {"Sector": "Tech", "Market Value": -50.0},
              {"Sector": "Tech", "Market Value": float("inf")},
              {"Sector": "Health", "Market Value": 40.0}])
    assert cb.raw_sector_pcts(df) == {"Tech": 0.0, "Health": 100.0}


def test_raw_sector_pcts_none_cases():
    assert cb.raw_sector_pcts(None) is None
    assert cb.raw_sector_pcts(pd.DataFrame()) is None
    assert cb.raw_sector_pcts(_df([{"Sector": "Tech"}])) is None                # no Market Value
    assert cb.raw_sector_pcts(_df([{"Market Value": 5.0}])) is None             # no Sector
    assert cb.raw_sector_pcts(_df([{"Sector": "Tech", "Market Value": 0.0}])) is None   # total 0
    assert cb.raw_sector_pcts(_df([{"Sector": "Tech", "Market Value": 5.0}]), denom=0) is None
    assert cb.raw_sector_pcts(_df([{"Sector": "Tech", "Market Value": 5.0}]), denom=-3) is None
    assert cb.raw_sector_pcts(_df([{"Sector": "Tech", "Market Value": 5.0}]),
                              denom=float("nan")) is None


def test_module_imports_only_constants_and_math():
    tree = ast.parse(inspect.getsource(cb))
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mods.add(n.module)
    assert mods == {"__future__", "math", "stock_analyzer.constants"}


# ── readers ──────────────────────────────────────────────────────────────────

def test_sector_fit_weight_is_the_raw_share_not_the_rounded_column():
    # weights 11.7 x 3 round to 35.1; the dollars are 34.996% of the book
    rows = [{"ticker": t, "weight": 11.7, "sector": "Technology", "market_value": mv}
            for t, mv in zip("ABC", (11_660.0, 11_660.0, 11_676.0))]
    rows.append({"ticker": "Z", "weight": 65.0, "sector": "Health", "market_value": 65_004.0})
    df = make_port_df(rows)
    ctx = sector_fit.sector_gate_context("A", "Technology", df)
    assert ctx["weight_pct"] == pytest.approx(34.996, abs=1e-3)
    assert ctx["weight_pct"] < SECTOR_CEILING
    assert sector_fit.sector_gate_context("A", "Other", df)["weight_pct"] == 0.0


def test_sector_fit_falls_back_to_the_column_sum_without_market_value():
    df = make_port_df([{"ticker": "A", "weight": 12.0, "sector": "Tech"}])
    ctx = sector_fit.sector_gate_context("A", "Tech", df.drop(columns=["Market Value"]))
    assert ctx["weight_pct"] == 12.0


def test_sources_call_raw_sector_pcts():
    assert "raw_sector_pcts" in inspect.getsource(daily_briefing)
    assert "raw_sector_pcts" in inspect.getsource(sector_fit)


def _g16_book(mvs, weights, pv_other=None):
    rows = [{"ticker": f"T{i}", "weight": w, "sector": "Tech", "market_value": mv,
             "shares": 100, "price": mv / 100.0}
            for i, (mv, w) in enumerate(zip(mvs, weights))]
    rows.append({"ticker": "Z", "weight": 50.0, "sector": "Health",
                 "market_value": 100_000.0 - sum(mvs), "shares": 100,
                 "price": (100_000.0 - sum(mvs)) / 100.0})
    return make_port_df(rows)


def _g16_sectors(df):
    """(_breached_sectors, _sector_wt_map) as G-16 builds them: run the pick loop on a
    one-pick brief and read the ledger row."""
    from datetime import date
    scanner = pd.DataFrame([{"Ticker": "NEW", "Score": 80.0, "Price": 50.0, "Signal": "Buy",
                             "Sector": "Tech", "RSI": 60.0, "1M Momentum": 5.0,
                             "Trend": "Up"}])
    return daily_briefing._grow_today(df, scanner, [], {}, date(2026, 12, 3), 100_000.0,
                                      {"tone": "bull"})


def test_g16_holds_at_raw_35_and_not_at_raw_34_99_when_the_rounded_sum_disagrees():
    # rounded sum 35.1 (11.7 x 3) but raw 34.996: G-16 must NOT hold
    under = _g16_book((11_660.0, 11_660.0, 11_676.0), (11.7, 11.7, 11.7))
    # rounded sum 34.8 (11.6 x 3) but raw 35.1: G-16 MUST hold
    over = _g16_book((11_700.0, 11_700.0, 11_700.0), (11.6, 11.6, 11.6))

    def _held(df):
        b = _g16_sectors(df)
        rows = b["sector_blocked_picks"]
        return [r for r in rows if r.get("gate_id") == "G-16"]

    assert _held(under) == []
    g = _held(over)
    assert g and g[0]["gate_value"] == pytest.approx(35.1)
    assert g[0]["gate_threshold"] == SECTOR_CEILING


def test_g16_add_reason_is_the_hold_wording():
    src = inspect.getsource(daily_briefing)
    assert ("no add while it is there. A Strong Buy here is a \"\n"
            "                            \"KEEP, not an add.") in src
    assert "trim the sector before adding" not in src
    assert "the Risk Advisor is simultaneously telling the user to TRIM" not in src


def test_watchlist_offline_plan_sentence_and_ok_only_lists():
    from stock_analyzer import watchlist_offline as wo
    ok = {"type": "sector_concentration", "priority": "OK", "sector": "Tech",
          "sector_band": "under_cap", "recommendation": "r"}
    band = dict(ok, priority="MEDIUM", sector_band="at_cap")
    v = wo.risk_action_plan_view(None, [ok], None)
    assert v["recs"] == [ok] and v["note"].endswith(wo.PLAN_NO_CARD_SENTENCE)
    assert wo.PLAN_NO_CARD_SENTENCE == (
        " The size-limit checks raised no sector trim or single-name card here. A large "
        "holding with a low score is flagged on 🏠 Home's Brief instead.")
    assert wo.PLAN_NO_CARD_SENTENCE not in wo.risk_action_plan_view(None, [band], None)["note"]
    assert wo._RA_CONC_TYPES == ("sector_concentration", "single_name_concentration")


# ── invariants ───────────────────────────────────────────────────────────────

def test_room_fill_on_the_production_path_stays_under_the_cap_so_the_advisor_says_ok():
    """Fill the sector room with whole shares (`cap_room.Ledger.room_for` / `spend`); the
    resulting book reads OK on the advisor and G-16 does not hold."""
    import math
    from stock_analyzer import cap_room, concentration_recs
    price = 1_500.0
    rows = [("T1", 15_000.0, "Tech"), ("T2", 10_000.0, "Tech"), ("H1", 25_000.0, "Health"),
            ("E1", 25_000.0, "Energy"), ("F1", 25_000.0, "Financials")]
    frame = cap_room.frame_of(pd.DataFrame(rows, columns=["Ticker", "Market Value", "Sector"]))
    meta = {"N0": {"sector": "Tech", "group": None}}
    led = cap_room.Ledger(frame, meta, {}, {})
    assert led.ok
    room = led.room_for("N0")["sector"]["dollars"]
    assert room == 10_000.0, room                 # 35% of the 100k book less the 25k held
    shares = math.floor(room / price)
    assert shares == 6
    led.spend("N0", shares * price)
    bought = shares * price
    assert led.room_for("X", {"sector": "Tech", "group": None})["sector"]["dollars"] < price
    book = rows + [("N0", bought, "Tech")]
    df = pd.DataFrame(
        [{"Ticker": t, "Market Value": mv, "Sector": s, "Weight (%)": mv / 1090.0,
          "Price": 100.0, "Score": 60.0} for t, mv, s in book])
    total = 100_000.0 + bought
    (rec,) = [r for r in concentration_recs.build(df, {}, total)
              if r["type"] == "sector_concentration"]
    assert rec["priority"] == "OK", rec["title"]
    assert cb.raw_sector_pcts(df)["Tech"] < SECTOR_CEILING


def test_briefing_has_no_sector_card_at_37_99_and_one_at_38_0():
    from datetime import date
    from stock_analyzer import concentration_recs

    def _book_at(tech_mv):
        rows = []
        for i in range(4):
            rows.append({"ticker": f"T{i}", "weight": tech_mv / 4000.0, "sector": "Tech",
                         "market_value": tech_mv / 4, "score": 70.0})
        rest = (100_000.0 - tech_mv) / 4
        for i, sec in enumerate(("Health", "Energy", "Financials", "Staples")):
            rows.append({"ticker": f"R{i}", "weight": rest / 1000.0, "sector": sec,
                         "market_value": rest, "score": 70.0})
        return make_port_df(rows)

    def _cards(tech_mv):
        df = _book_at(tech_mv)
        recs = concentration_recs.build(df, {}, 100_000.0)
        brief = daily_briefing.build_daily_briefing(
            port_df=df, alert_list=[], risk_recs=None, concentration_recs=recs, news_items=[],
            macro_events=[], held_data={}, scanner_results=None, portfolio_value=100_000.0,
            today=date(2026, 12, 3), market_context={"tone": "bull"})
        act = [i for i in brief["act_today"] if i.get("kind") == "risk" and any(
            f.get("rec_type") == "sector_concentration" for f in (i.get("risk_flags") or []))]
        tune = [c for c in brief["portfolio_tuneup"] if c.get("type") == "sector_concentration"]
        return act, tune

    act, tune = _cards(37_990.0)
    assert act == [] and tune == []
    act, tune = _cards(38_000.0)
    assert len(act) == 1 and tune == []

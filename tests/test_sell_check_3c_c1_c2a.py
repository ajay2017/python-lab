"""Sell-check batch 3C, chunks C1 + C2a (spec docs/plans/sell-check-unread-3c.md).

C1: `stock_analyzer/concentration_recs.py`, the sector Hard Cap / Elevated / single-name
ceiling / unclassified cards moved verbatim out of `risk_advisor.py`, plus `build`
(None when it cannot be built, `[]` when nothing is breached), `CONCENTRATION_TYPES` and
`filter_full`. The measured-book output of `build_risk_advisor_recommendations` must be
byte-identical to before the move (L3): `tests/fixtures/risk_advisor_pre_c1_grid.json` was
captured from the pre-move code over `_grid_cases()`.
Regenerated for R4 C1 on 2026-12-06 (the beta card no longer trims a name at or below the
book's beta), in cases `sector_high_with_bad_metrics` and `same_day_buy` only.
Regenerated for A4 C2 (F-363) on 2026-12-22: only `problem` / `root_cause` /
`recommendation` / `expected_outcome` / `institutional_lens` of the sharpe, volatility, drawdown
and tail_risk cards, and `institutional_lens` of the ok_beta / ok_sharpe / ok_drawdown and the
sector / single-name concentration cards, changed (the metric cards state one decision in
`risk_card_decision`, so the advisor's advice text is blank).
Regenerated for A4 C3a-i on 2026-12-22: only `recommendation` / `expected_outcome` of the
single-name concentration cards changed (blank: the card states its decision in
`single_name_decision`, and 🏠 Act Today owns the sale).

Regenerated for RiskAdvisorElevatedVsRoom C1 on 2026-12-25: only the sector concentration rec
changed (the band rec / OK rec / the 38% trim trigger, raw market-value basis; new keys
`sector_band` / `sector_pct`). The grid's existing cases keep their frames (market values that
are NOT proportional to the weights), so every NON-sector rec in them is byte-identical to the
pre-change output (checked when the fixture was regenerated); five new `*_raw` cases carry
market values proportional to the weights, so the HIGH / band / OK sector branches are in the
grid too.

Regenerated for C5c-2 on 2026-12-25: only the OK sector card's sentence changed ("Any size 🏠 Grow
Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email gives a stock keeps its sector ...");
every other field of every rec is byte-identical.

C2a: `build_risk_bundle` publishes `concentration_recs`; `build_daily_briefing` takes
`concentration_recs=` and uses it wherever `risk_recs` is None; `tuneup_note` words the
"Tune-up checks are off" disclosure; the sector rec carries `trim_unscored` (U2) and the
L1 "without ANT the sector is under the cap" line.
"""
import json
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest
import pytz

from stock_analyzer import daily_briefing as db
from stock_analyzer import home_risk_synthesis as hrs
from stock_analyzer import risk_window
from stock_analyzer.constants import (
    SECTOR_CEILING,
    SECTOR_ELEVATED,
    SECTOR_TRIM_TRIGGER,
    SINGLE_NAME_CEILING,
)
from stock_analyzer.risk_advisor import build_risk_advisor_recommendations
from tests.conftest import find_rec, make_port_df, make_risk_advisor_inputs

pytestmark = pytest.mark.fast

GRID_PATH = Path(__file__).parent / "fixtures" / "risk_advisor_pre_c1_grid.json"
_NEW_SECTOR_KEYS = ("trim_unscored", "trim_unscored_note")   # additive in C2a, not in the grid
_NAN = float("nan")
_PV = 100_000.0
_SAFE_RISK = {"beta": 1.0, "ann_volatility": 15.0, "sharpe": 1.2, "sortino": 1.0,
              "var_95_pct": None, "cvar_95_pct": None, "max_drawdown": -5.0}


def _cr():
    from stock_analyzer import concentration_recs
    return concentration_recs


def _book(rows):
    """port_df via make_port_df; a market_value of weight% of _PV so $ sizing is sane."""
    rows = [dict(r) for r in rows]
    for r in rows:
        r.setdefault("shares", 100)
        r.setdefault("price", 100.0)
        r.setdefault("market_value", r["weight"] / 100.0 * _PV)
        r.setdefault("score", 70.0)       # strong, so a name over the ceiling fires the card
    return make_port_df(rows)


def _types(recs):
    return [r["type"] for r in recs]


# ── C1: the move is a no-op for a measured book (L3) ──────────────────────────

def _grid_cases():
    """(name, kwargs for make_risk_advisor_inputs, trades_df | None). Fixed dates only."""
    old_buy = pd.DataFrame([{"ticker": "AAA", "action": "BUY", "traded_at": "2020-01-01"}])
    tech_hi = [
        {"ticker": "AAA", "weight": 12.0, "sector": "Tech", "score": 70, "beta": 1.9},
        {"ticker": "BBB", "weight": 12.0, "sector": "Tech", "score": 55, "beta": 1.6},
        {"ticker": "CCC", "weight": 11.0, "sector": "Tech", "score": 40, "beta": 1.4},
        {"ticker": "DDD", "weight": 8.0, "sector": "Health", "score": 65, "beta": 0.6},
    ]
    return [
        ("sector_high_35", dict(rows=tech_hi), None),
        ("sector_high_with_bad_metrics", dict(
            rows=tech_hi, beta=2.0, ann_volatility=40.0, sharpe=-0.3, sortino=-0.2,
            var_95_pct=-3.5, cvar_95_pct=-9.0, max_drawdown=-35.0), old_buy),
        ("sector_34_99", dict(rows=[
            {"ticker": "AAA", "weight": 12.0, "sector": "Tech", "score": 60},
            {"ticker": "BBB", "weight": 12.0, "sector": "Tech", "score": 60},
            {"ticker": "CCC", "weight": 10.99, "sector": "Tech", "score": 60}]), None),
        ("sector_elevated_25", dict(rows=[
            {"ticker": "AAA", "weight": 10.0, "sector": "Tech", "score": 60},
            {"ticker": "BBB", "weight": 10.0, "sector": "Tech", "score": 61},
            {"ticker": "CCC", "weight": 5.0, "sector": "Tech", "score": 62}]), None),
        ("single_name_15_and_unscored_16", dict(rows=[
            {"ticker": "AAA", "weight": 15.0, "sector": "Health", "score": 80},
            {"ticker": "BBB", "weight": 16.0, "sector": "Energy", "score": _NAN},
            {"ticker": "CCC", "weight": 14.99, "sector": "Financials", "score": 80},
            {"ticker": "DDD", "weight": 20.0, "sector": "Utilities", "score": 20}]), None),
        ("other_bucket_40", dict(rows=[
            {"ticker": "AAA", "weight": 20.0, "sector": "Other", "score": 60},
            {"ticker": "BBB", "weight": 20.0, "sector": "Other", "score": 60},
            {"ticker": "CCC", "weight": 8.0, "sector": "Tech", "score": 60}]), None),
        ("gate_denom_60k", dict(rows=tech_hi, gate_denom=60_000.0), old_buy),
        ("nothing_breached", dict(rows=[
            {"ticker": "AAA", "weight": 10.0, "sector": "Tech", "score": 60},
            {"ticker": "BBB", "weight": 10.0, "sector": "Health", "score": 60}]), None),
        # a same-day BUY (the beta rec's trim pick and the sector rec's trim_candidates both
        # walk past it); "today" is pinned to 2026-12-03 in `_grid_output`
        ("same_day_buy", dict(rows=[
            {"ticker": "OLDCO", "weight": 20.0, "sector": "Tech", "score": 50, "beta": 1.8},
            {"ticker": "NEWCO", "weight": 20.0, "sector": "Tech", "score": 40, "beta": 2.1},
            {"ticker": "DDD", "weight": 8.0, "sector": "Health", "score": 65, "beta": 0.6}],
            beta=1.9),
         pd.DataFrame([{"ticker": "NEWCO", "action": "BUY",
                        "traded_at": "2026-12-03T17:00:00+00:00"}])),
        # a HIGH sector with an unscored member (new additive keys are stripped on compare)
        ("sector_high_with_unscored", dict(rows=[
            {"ticker": "AAA", "weight": 20.0, "sector": "Tech", "score": 60},
            {"ticker": "BBB", "weight": 10.0, "sector": "Tech", "score": 55},
            {"ticker": "ANT", "weight": 8.0, "sector": "Tech", "score": _NAN},
            {"ticker": "DDD", "weight": 8.0, "sector": "Health", "score": 65}]), None),
    ] + _raw_grid_cases(old_buy)


def _raw_grid_cases(old_buy):
    """RiskAdvisorElevatedVsRoom: cases whose market values are proportional to the weights
    (the sector band reads the raw market-value share), one per band plus the account basis."""
    def raw(rows):
        return [dict(r, market_value=r["weight"] * 1000.0) for r in rows]
    tech = lambda ws, extra=(): raw(      # noqa: E731
        [{"ticker": t, "weight": w, "sector": "Tech", "score": s, "beta": b}
         for t, w, s, b in zip(("AAA", "BBB", "CCC"), ws, (70, 55, 40), (1.9, 1.6, 1.4))]
        + [{"ticker": "DDD", "weight": 8.0, "sector": "Health", "score": 65, "beta": 0.6}]
        + list(extra))
    return [
        ("raw_sector_under_cap_34_99", dict(rows=tech((12.0, 12.0, 10.99))), None),
        ("raw_sector_at_cap_36", dict(rows=tech((12.0, 12.0, 12.0))), None),
        ("raw_sector_trim_38", dict(rows=tech((13.0, 13.0, 12.0)), beta=2.0, sharpe=-0.3,
                                    ann_volatility=40.0, sortino=-0.2, var_95_pct=-3.5,
                                    cvar_95_pct=-9.0, max_drawdown=-35.0), old_buy),
        ("raw_gate_denom_60k_trim", dict(rows=tech((12.0, 12.0, 11.0)), gate_denom=60_000.0),
         old_buy),
        ("raw_other_bucket_with_real_top_20", dict(rows=raw([
            {"ticker": "AAA", "weight": 40.0, "sector": "Other", "score": 60},
            {"ticker": "BBB", "weight": 20.0, "sector": "Tech", "score": 60}])), None),
    ]


_GRID_TODAY = date(2026, 12, 3)


def _grid_output():
    """Run every grid case with "today" pinned (`_today_et` in whichever module holds the
    same-day-BUY predicate: risk_advisor before the C1 move, concentration_recs after)."""
    from stock_analyzer import risk_advisor
    holders = [risk_advisor]
    try:
        from stock_analyzer import concentration_recs
        holders.append(concentration_recs)
    except ImportError:          # the pre-move code the expected file was captured from
        pass
    saved = [(m, m._today_et) for m in holders if hasattr(m, "_today_et")]
    for m, _ in saved:
        m._today_et = lambda: _GRID_TODAY
    try:
        out = []
        for name, kw, trades in _grid_cases():
            kw = dict(kw)
            rows = kw.pop("rows")
            port_df, held_data, port_risk, h_rets, pv, gd = make_risk_advisor_inputs(rows, **kw)
            recs = build_risk_advisor_recommendations(
                port_df, held_data, port_risk, h_rets, pv, gd, trades_df=trades)
            out.append({"case": name, "recs": recs})
        return out
    finally:
        for m, fn in saved:
            m._today_et = fn


def _strip_new_keys(grid):
    for case in grid:
        for rec in case["recs"] or []:
            for k in _NEW_SECTOR_KEYS:
                rec.pop(k, None)
    return grid


def test_measured_book_output_is_identical_to_the_pre_move_grid():
    expected = GRID_PATH.read_text(encoding="utf-8")
    actual = json.dumps(_strip_new_keys(_grid_output()), indent=1, default=str)
    assert actual == expected


# ── C1: boundaries of the moved cards ─────────────────────────────────────────

def test_build_none_when_it_cannot_be_built_and_empty_list_when_there_is_no_real_sector():
    cr = _cr()
    assert cr.build(pd.DataFrame(), {}, _PV) is None
    ok = _book([{"ticker": "AAA", "weight": 10.0, "sector": "Tech"}])
    assert cr.build(ok, {}, 0.0) is None
    assert cr.build(ok, {}, -5.0) is None
    assert cr.build(ok, {}, None) is None
    # a checked book with a real sector always carries its sector rec (the OK card here)
    (rec,) = cr.build(ok, {}, _PV)
    assert rec["type"] == "sector_concentration" and rec["priority"] == "OK"
    # only the unclassified bucket (under its note level): nothing to say
    other = _book([{"ticker": "AAA", "weight": 10.0, "sector": "Other"}])
    assert cr.build(other, {}, _PV) == []


def _tech_mv(*mvs, pv=_PV, gate_denom=None):
    """A Tech-only book whose market values total the given dollars (the band reads these).
    Each figure is split over four names so no single name reaches the single-name cap."""
    rows = []
    for i, mv in enumerate(mvs):
        for j in range(4):
            rows.append({"ticker": f"T{i}{j}", "weight": mv / 4 / pv * 100.0, "sector": "Tech",
                         "market_value": mv / 4, "score": 60.0})
    return make_port_df(rows)


def test_sector_boundaries_are_raw_market_value_over_the_portfolio_value():
    cr = _cr()
    assert (SECTOR_ELEVATED, SECTOR_CEILING, SECTOR_TRIM_TRIGGER) == (25.0, 35.0, 38.0)
    for mvs, pri, title in [
        ((34_990.0,), "OK", "Tech 34.9% — No Sector Trim"),
        ((35_000.0,), "MEDIUM", "Tech 35.0% — Buys Held, No Trim"),
        ((37_990.0,), "MEDIUM", "Tech 37.9% — Buys Held, No Trim"),
        ((38_000.0,), "HIGH", "Tech 38.0% — Sector Trim Trigger Reached"),
        ((25_000.0,), "OK", "Tech 25.0% — No Sector Trim"),     # the old Elevated tier is gone
        ((10_000.0, 10_000.0, 4_990.0), "OK", "Tech 24.9% — No Sector Trim"),
    ]:
        (rec,) = cr.build(_tech_mv(*mvs), {}, _PV)
        assert rec["type"] == "sector_concentration", mvs
        assert (rec["priority"], rec["title"]) == (pri, title), mvs
        assert rec["sector_pct"] == pytest.approx(sum(mvs) / _PV * 100.0)


def test_the_band_follows_the_raw_share_not_the_rounded_weight_column():
    cr = _cr()
    # weights 11.7 x 3 round to a 35.1 sum, the dollars say 34.996%: under the cap, OK
    rows = [{"ticker": t, "weight": 11.7, "sector": "Tech", "market_value": mv, "score": 60.0}
            for t, mv in zip("ABC", (11_660.0, 11_660.0, 11_676.0))]
    (rec,) = cr.build(make_port_df(rows), {}, _PV)
    assert rec["priority"] == "OK" and rec["title"] == "Tech 34.9% — No Sector Trim"
    # weights 11.6 x 3 round to 34.8, the dollars say 35.1%: at the cap
    rows = [{"ticker": t, "weight": 11.6, "sector": "Tech", "market_value": 11_700.0,
             "score": 60.0} for t in "ABC"]
    (rec,) = cr.build(make_port_df(rows), {}, _PV)
    assert rec["priority"] == "MEDIUM" and rec["sector_band"] == "at_cap"
    # the same at the trim trigger: 12.7 x 3 (38.1 rounded) vs 37.996 raw -> still no trim
    rows = [{"ticker": t, "weight": 12.7, "sector": "Tech", "market_value": mv, "score": 60.0}
            for t, mv in zip("ABC", (12_660.0, 12_660.0, 12_676.0))]
    (rec,) = cr.build(make_port_df(rows), {}, _PV)
    assert rec["priority"] == "MEDIUM" and rec["title"] == "Tech 37.9% — Buys Held, No Trim"
    rows = [{"ticker": t, "weight": 12.6, "sector": "Tech", "market_value": 12_700.0,
             "score": 60.0} for t in "ABC"]
    (rec,) = cr.build(make_port_df(rows), {}, _PV)
    assert rec["priority"] == "HIGH"


def test_account_basis_bands_and_the_trim_size_use_the_gate_denominator():
    cr = _cr()
    for mv, pri in [(20_994.0, "OK"), (21_000.0, "MEDIUM"), (22_800.0, "HIGH")]:
        (rec,) = cr.build(_tech_mv(mv), {}, _PV, gate_denom=60_000.0)
        assert rec["priority"] == pri, mv
    assert rec["trim_target_dollar"] == 7_800 and rec["trim_target_pp"] == 13.0
    assert rec["trim_basis"] == "cash_net_capital"


def test_equity_basis_trim_at_the_trigger_is_17_334():
    (rec,) = _cr().build(_tech_mv(38_000.0), {}, _PV)
    assert rec["trim_target_dollar"] == 17_334 and rec["trim_target_pp"] == 17.3
    assert rec["trim_basis"] == "cash_equity"


def test_ok_and_band_recs_carry_no_trim_payload_and_blank_advice_fields():
    cr = _cr()
    trim_keys = ("trim_candidates", "trim_excluded_recent", "trim_unscored", "trim_unscored_note",
                 "trim_target_pp", "trim_target_dollar", "trim_target_denom", "sector_value",
                 "trim_basis", "sector_members", "redeploy_sectors")
    (ok,) = cr.build(_tech_mv(30_000.0), {}, _PV)
    (band,) = cr.build(_tech_mv(36_000.0), {}, _PV)
    for rec in (ok, band):
        for k in trim_keys:
            assert k not in rec, (rec["priority"], k)
        assert rec["expected_outcome"] == "" and rec["institutional_lens"] == ""
        assert rec["sector"] == "Tech" and "sector_band" in rec and "sector_pct" in rec
    assert ok["problem"] == "" and ok["root_cause"] == "" and ok["root_tickers"] == []
    assert ok["sector_band"] == "under_cap" and band["sector_band"] == "at_cap"
    assert band["root_cause"].startswith("Largest Tech positions: ")
    assert len(band["root_tickers"]) == 3
    assert band["problem"] == ("**36.0% of your portfolio sits in Tech**, at or above your 35% "
                               "sector cap and under the 38% sector trim trigger.")
    assert ok["recommendation"] == (
        "No trim: Tech is 30.0% of your holdings, under your 35% sector cap. Any size 🏠 Grow "
        "Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email gives a stock keeps its sector at or under 35% at the price it "
        "was sized at. At 35% new buys in a sector are held; at 38% 🏠 Act Today trims your "
        "largest sector back to 25% of what stays invested.")
    assert band["recommendation"] == (
        "No trim: Tech is 36.0% of your holdings, at or above your 35% sector cap, so new "
        "buys in it are held. 🏠 Act Today trims Tech back to 25% of what stays invested only "
        "if it reaches 38%.")
    for r in (ok, band):
        assert "warn level" not in r["recommendation"] and "elevated" not in r["recommendation"].lower()


def test_high_rec_strings_are_the_trim_trigger_wording():
    (rec,) = _cr().build(_tech_mv(20_000.0, 20_000.0), {}, _PV)      # Tech 40.0%
    assert rec["priority"] == "HIGH" and rec["sector_band"] == "trim"
    assert rec["title"] == "Tech 40.0% — Sector Trim Trigger Reached"
    assert rec["problem"].startswith(
        "**40.0% of your portfolio sits in Tech**, at or above the 38% sector trim trigger. "
        "A single sector-wide shock")
    assert rec["recommendation"].startswith(
        "Trim Tech exposure by approximately **$")
    assert ("to bring it back to 25% of what stays invested, even if you keep the cash. "
            "Grow Today's room for Tech then reopens up to 35%. If you redeploy, "
            "under-represented sectors: no under-represented sectors detected. Trim the "
            "lowest-conviction Tech names first — keep your best ideas, prune the marginal "
            "ones.") in rec["recommendation"]
    assert "from 40.0% to 25% of what stays invested" in rec["expected_outcome"]
    for t in (rec["title"], rec["problem"], rec["recommendation"], rec["expected_outcome"]):
        assert "warn level" not in t and "Hard Cap Breach" not in t and "institutional" not in t


def test_priority_comes_from_sector_band_and_elevated_is_not_a_priority_tier():
    import inspect
    import re
    src = inspect.getsource(_cr())
    assert "concentration_band.sector_band(top_pct)" in src
    assert "concentration_band.raw_sector_pcts(port_df, denom=_gd)" in src
    # the priority block compares nothing against the sector constants
    assert "top_wt" not in src and "sec_priority" not in src
    # SECTOR_ELEVATED is only the trim TARGET, the unclassified note level and the redeploy cutoff
    cmp_lines = [ln.strip() for ln in src.splitlines()
                 if re.search(r"[<>]=?\s*SECTOR_ELEVATED", ln)]
    assert len(cmp_lines) == 2, cmp_lines
    assert not re.search(r"[<>]=?\s*SECTOR_CEILING", src)


def test_single_name_boundaries_14_99_nothing_15_fires():
    cr = _cr()
    assert SINGLE_NAME_CEILING == 15.0
    assert "single_name_concentration" not in _types(
        cr.build(_book([{"ticker": "A", "weight": 14.99, "sector": "Health"}]), {}, _PV))
    (rec,) = [r for r in cr.build(_book([{"ticker": "A", "weight": 15.0, "sector": "Health"}]),
                                  {}, _PV) if r["type"] == "single_name_concentration"]
    assert rec["priority"] == "MEDIUM"
    assert rec["root_tickers"][0]["ticker"] == "A"


def test_other_bucket_is_excluded_from_the_sector_cap_but_noted():
    cr = _cr()
    recs = cr.build(_book([{"ticker": "A", "weight": 10.0, "sector": "Other"},
                           {"ticker": "B", "weight": 10.0, "sector": "Other"},
                           {"ticker": "C", "weight": 10.0, "sector": "Other"}]), {}, _PV)
    assert _types(recs) == ["unclassified_holdings"]


def test_concentration_types_and_filter():
    cr = _cr()
    assert set(cr.CONCENTRATION_TYPES) == {
        "unclassified_holdings", "sector_concentration", "single_name_concentration"}
    full = [{"type": "beta"}, {"type": "sector_concentration"}, {"type": "ok_beta"},
            {"type": "single_name_concentration"}, {"type": "unclassified_holdings"},
            {"type": "sharpe"}]
    assert [r["type"] for r in cr.filter_full(full)] == [
        "sector_concentration", "single_name_concentration", "unclassified_holdings"]
    assert cr.filter_full([]) == []
    assert cr.filter_full(None) is None


def test_build_equals_filter_of_the_full_recs_on_a_measured_book():
    cr = _cr()
    port = _book([{"ticker": "A", "weight": 12.0}, {"ticker": "B", "weight": 12.0},
                  {"ticker": "C", "weight": 11.0},
                  {"ticker": "D", "weight": 16.0, "sector": "Health", "score": _NAN},
                  {"ticker": "E", "weight": 5.0, "sector": "Other"}])
    full = build_risk_advisor_recommendations(port, {}, dict(_SAFE_RISK), {}, _PV)
    assert cr.build(port, {}, _PV) == cr.filter_full(full)
    assert _types(cr.build(port, {}, _PV)) == _types(cr.filter_full(full))


# ── C1: same-day BUY exclusion, ET time context ───────────────────────────────

_ET = pytz.timezone("America/New_York")


def _et_iso(y, m, d, hh, mm):
    return _ET.localize(datetime(y, m, d, hh, mm)).astimezone(pytz.utc).isoformat()


def _excluded_for(monkeypatch, today, trade_rows):
    cr = _cr()
    monkeypatch.setattr(cr, "_today_et", lambda: today)
    port = _book([
        {"ticker": "OLDCO", "weight": 20.0, "score": 50},
        {"ticker": "NEWCO", "weight": 20.0, "score": 40},
    ])
    (rec,) = cr.build(port, {}, _PV, trades_df=pd.DataFrame(trade_rows))
    return ({c["ticker"] for c in rec["trim_candidates"]},
            {c["ticker"] for c in rec["trim_excluded_recent"]})


def test_buy_2130_et_the_evening_before_is_not_today_even_though_utc_says_today(monkeypatch):
    iso = _et_iso(2026, 12, 2, 21, 30)
    assert iso.startswith("2026-12-03")                      # UTC is already the 3rd
    cands, excl = _excluded_for(monkeypatch, date(2026, 12, 3),
                                [{"ticker": "NEWCO", "action": "BUY", "traded_at": iso}])
    assert cands == {"OLDCO", "NEWCO"} and excl == set()


def test_buy_0030_et_today_is_today(monkeypatch):
    cands, excl = _excluded_for(monkeypatch, date(2026, 12, 3), [
        {"ticker": "NEWCO", "action": "BUY", "traded_at": _et_iso(2026, 12, 3, 0, 30)}])
    assert cands == {"OLDCO"} and excl == {"NEWCO"}


def test_friday_buy_viewed_saturday_is_not_today(monkeypatch):
    cands, excl = _excluded_for(monkeypatch, date(2026, 11, 28), [
        {"ticker": "NEWCO", "action": "BUY", "traded_at": _et_iso(2026, 11, 27, 15, 0)}])
    assert cands == {"OLDCO", "NEWCO"} and excl == set()


def test_dst_change_day_2027_03_14(monkeypatch):
    today = date(2027, 3, 14)
    # 23:30 EST on the 13th is already the 14th in UTC, but not in ET
    late_before = _et_iso(2027, 3, 13, 23, 30)
    assert late_before.startswith("2027-03-14")
    assert _excluded_for(monkeypatch, today, [
        {"ticker": "NEWCO", "action": "BUY", "traded_at": late_before}])[1] == set()
    # 03:30 EDT (after the 2 AM jump) on the 14th is today
    assert _excluded_for(monkeypatch, today, [
        {"ticker": "NEWCO", "action": "BUY", "traded_at": _et_iso(2027, 3, 14, 3, 30)}])[1] == {"NEWCO"}
    # 23:30 EDT on the 14th is the 15th in UTC but still today in ET
    late_on = _et_iso(2027, 3, 14, 23, 30)
    assert late_on.startswith("2027-03-15")
    assert _excluded_for(monkeypatch, today, [
        {"ticker": "NEWCO", "action": "BUY", "traded_at": late_on}])[1] == {"NEWCO"}


def test_a_buy_imported_a_day_late_is_dated_by_its_trade_not_its_import(monkeypatch):
    cands, excl = _excluded_for(monkeypatch, date(2026, 12, 3), [
        {"ticker": "NEWCO", "action": "BUY", "traded_at": _et_iso(2026, 12, 2, 11, 0),
         "created_at": _et_iso(2026, 12, 3, 9, 0)}])
    assert excl == set() and cands == {"OLDCO", "NEWCO"}


def test_a_sell_today_never_excludes_and_a_missing_date_is_skipped(monkeypatch):
    cands, excl = _excluded_for(monkeypatch, date(2026, 12, 3), [
        {"ticker": "NEWCO", "action": "SELL", "traded_at": _et_iso(2026, 12, 3, 10, 0)},
        {"ticker": "OLDCO", "action": "BUY", "traded_at": None}])
    assert excl == set() and cands == {"OLDCO", "NEWCO"}


# ── C2a: trim_unscored (U2) and the L1 line ───────────────────────────────────

def _sector_rec(recs):
    (rec,) = [r for r in recs if r["type"] == "sector_concentration"]
    return rec


def _tech(weights_scores):
    return _book([{"ticker": t, "weight": w, "score": s, "sector": "Tech"}
                  for t, w, s in weights_scores])


def test_trim_unscored_lists_an_unscored_member_and_no_unscored_means_empty():
    cr = _cr()
    rec = _sector_rec(cr.build(_tech([("AAA", 13.0, 60), ("BBB", 13.0, 55), ("ANT", 12.0, _NAN)]),
                               {}, _PV))
    assert [u["ticker"] for u in rec["trim_unscored"]] == ["ANT"]
    assert rec["trim_unscored"][0]["weight"] == 12.0
    assert "ANT" not in [c["ticker"] for c in rec["trim_candidates"]]
    assert rec["trim_unscored_note"].startswith(
        "Not ranked in the trim order (score withheld): ANT.")
    clean = _sector_rec(cr.build(_tech([("AAA", 13.0, 60), ("BBB", 13.0, 55), ("CCC", 12.0, 50)]),
                                 {}, _PV))
    assert clean["trim_unscored"] == [] and clean["trim_unscored_note"] is None


def _after_sale(rec, sold_dollars, shrinks=True):
    """The card's own cash-basis figure: the sector's % after selling `sold_dollars` of it."""
    from stock_analyzer import sector_trim_size
    return sector_trim_size.post_sale_pct(
        rec["sector_value"], rec["trim_target_denom"], sold_dollars, denom_shrinks=shrinks)


def test_l1_line_when_selling_the_unscored_member_would_clear_the_cap_on_the_cash_basis():
    cr = _cr()
    # Tech 38.0%: selling ANT (8.0%) and keeping the cash leaves 30000 / 92000 = 32.6%
    rec = _sector_rec(cr.build(_tech([("AAA", 20.0, 60), ("BBB", 10.0, 55), ("ANT", 8.0, _NAN)]), {}, _PV))
    assert rec["priority"] == "HIGH"
    assert _after_sale(rec, 8000.0) < SECTOR_TRIM_TRIGGER
    assert ("If ANT were sold and the cash kept, the sector would be at 32.6% of what stays "
            "invested, under the 38% sector trim trigger: ANT (score withheld) is what puts it "
            "over.") in rec["trim_unscored_note"]


def test_l1_line_is_decided_on_the_cash_basis_not_the_fixed_denominator_subtraction():
    cr = _cr()
    # Tech 40.0%, ANT 2.5%: the old fixed-denominator reading said 37.5% (under the trigger), but
    # selling ANT and keeping the cash leaves 37500 / 97500 = 38.46%, still over: no L1 line.
    rec = _sector_rec(cr.build(_tech([("AAA", 22.0, 60), ("BBB", 15.5, 55), ("ANT", 2.5, _NAN)]), {}, _PV))
    assert rec["priority"] == "HIGH"
    assert _after_sale(rec, 2500.0) >= SECTOR_TRIM_TRIGGER
    assert "If " not in rec["trim_unscored_note"] and "ANT" in rec["trim_unscored_note"]


def test_l1_boundary_pair_either_side_of_the_cap_through_post_sale_pct():
    cr = _cr()
    # Tech 40.0%; the cash-basis trigger-clearing size is ~3225.8, so ANT 3.2% is just over the
    # line and ANT 3.3% just under it. Asserted through the module the card sizes with, so float
    # error at exactly 38.0 cannot decide the test.
    over = _sector_rec(cr.build(_tech([("AAA", 20.0, 60), ("BBB", 16.8, 55), ("ANT", 3.2, _NAN)]), {}, _PV))
    under = _sector_rec(cr.build(_tech([("AAA", 20.0, 60), ("BBB", 16.7, 55), ("ANT", 3.3, _NAN)]), {}, _PV))
    assert _after_sale(over, over["trim_unscored"][0]["market_value"]) >= SECTOR_TRIM_TRIGGER
    assert "If " not in over["trim_unscored_note"]
    assert _after_sale(under, under["trim_unscored"][0]["market_value"]) < SECTOR_TRIM_TRIGGER
    assert "If ANT were sold" in under["trim_unscored_note"]


def test_l1_net_capital_basis_equals_the_plain_subtraction():
    cr = _cr()
    # gate_denom 60000 < portfolio value: the denominator does not shrink with the sale.
    # Tech = 23000 = 38.33% of 60000; ANT 1500 = 2.5% of 60000 -> 21500 / 60000 = 35.83% either way.
    port = _book([
        {"ticker": "AAA", "weight": 12.5, "score": 60, "sector": "Tech"},
        {"ticker": "BBB", "weight": 9.0, "score": 55, "sector": "Tech"},
        {"ticker": "ANT", "weight": 1.5, "score": _NAN, "sector": "Tech"},
    ])
    rec = _sector_rec(cr.build(port, {}, _PV, gate_denom=60_000.0))
    assert rec["priority"] == "HIGH" and rec["trim_basis"] == "cash_net_capital"
    assert round(_after_sale(rec, 1500.0, shrinks=False), 4) == 35.8333
    assert ("If ANT were sold and the cash kept, the sector would be at 35.8% of what stays "
            "invested, under the 38% sector trim trigger") in rec["trim_unscored_note"]


def test_a_sector_under_the_trim_trigger_has_no_unscored_note_at_all():
    cr = _cr()
    # Tech 26% (OK) and 37% (at the cap, no trim): neither carries any trim payload or note
    for ws in ([("AAA", 10.0, 60), ("BBB", 10.0, 55), ("ANT", 6.0, _NAN)],
               [("AAA", 20.0, 60), ("BBB", 11.0, 55), ("ANT", 6.0, _NAN)]):
        rec = _sector_rec(cr.build(_tech(ws), {}, _PV))
        assert rec["priority"] in ("OK", "MEDIUM")
        assert "trim_unscored_note" not in rec and "trim_unscored" not in rec


def test_l1_line_names_several_unscored_members():
    cr = _cr()
    rec = _sector_rec(cr.build(_tech([("AAA", 22.0, 60), ("ANT", 9.0, _NAN), ("NEW", 8.0, _NAN)]), {}, _PV))
    note = rec["trim_unscored_note"]
    assert "(score withheld): ANT, NEW." in note
    assert ("If ANT and NEW were sold and the cash kept, the sector would be at 26.5% of what "
            "stays invested, under the 38% sector trim trigger: ANT and NEW (score withheld) "
            "are what put it over.") in note


def test_notes_carry_no_dollar_or_bold_markup():
    cr = _cr()
    rec = _sector_rec(cr.build(_tech([("AAA", 20.0, 60), ("BBB", 10.0, 55), ("ANT", 8.0, _NAN)]), {}, _PV))
    assert "If ANT" in rec["trim_unscored_note"]
    assert "$" not in rec["trim_unscored_note"] and "**" not in rec["trim_unscored_note"]


# ── C2a: tuneup_note ──────────────────────────────────────────────────────────

_COV_UNMEASURED = {
    "state": "unmeasured", "unmeasured_pct": 18.0, "max_unmeasured_pct": 10.0, "min_returns": 20,
    "left_out": [{"ticker": "ANT", "reason": "short_history", "n_returns": 10, "weight_pct": 18.0}],
}


def test_tuneup_note_unmeasured_uses_the_coverage_note():
    cr = _cr()
    cn = risk_window.coverage_note(_COV_UNMEASURED)
    assert cn.startswith("Portfolio risk can't be measured")
    reason = cr.coverage_reason(cn)
    # RaPlanNoteDoubleColon: the note's own opener is dropped, one colon, one "can't be measured"
    assert cr.tuneup_note(None, [], _COV_UNMEASURED, True) == (
        "🔧 The beta, Sharpe, volatility, drawdown and tail-risk Tune-up checks are off "
        f"because portfolio risk can't be measured: {reason} "
        "The sector and single-name size limits are still checked.")
    assert ": Portfolio risk can't be measured" not in cr.tuneup_note(
        None, [], _COV_UNMEASURED, True)


_OPEN = "Portfolio risk can't be measured"


def test_coverage_reason_strips_each_opener_variant():
    cr = _cr()
    assert cr.coverage_reason(f"{_OPEN}: ANT leaves out 14.3% of the book.") == (
        "ANT leaves out 14.3% of the book.")
    assert cr.coverage_reason(f"{_OPEN} yet: not enough price history across the book.") == (
        "not enough price history across the book.")
    # the reason's own colons survive; only the opener's colon goes
    assert cr.coverage_reason(f"{_OPEN}: ANT (14.3% of the book: 9 days) leaves out x.") == (
        "ANT (14.3% of the book: 9 days) leaves out x.")


def test_coverage_reason_none_for_a_non_str_another_opener_or_an_empty_remainder():
    cr = _cr()
    for junk in (None, 5, [], {}, b"x"):
        assert cr.coverage_reason(junk) is None
    assert cr.coverage_reason("Portfolio risk was measured without some holdings.") is None
    assert cr.coverage_reason("") is None
    assert cr.coverage_reason(f"{_OPEN}:") is None
    assert cr.coverage_reason(f"{_OPEN} yet:   ") is None
    assert cr.coverage_reason(f"{_OPEN} right now.") is None     # no colon, no opener match


def test_coverage_reason_reads_every_real_unmeasured_note():
    cr = _cr()
    base = {"state": "unmeasured", "min_returns": 20, "max_unmeasured_pct": 10.0,
            "unmeasured_pct": 18.0}
    young = [{"ticker": "ANT", "reason": "short_history", "n_returns": 10, "weight_pct": 18.0}]
    covs = [
        dict(base, left_out=young),                                              # over the limit
        dict(base, left_out=young, unmeasured_pct=5.0),                          # "yet" + left out
        dict(base, left_out=[]),                                                 # "yet", bare
        dict(base, left_out=[{"ticker": "ANT", "reason": "no_prices", "weight_pct": 5.0}]),
    ]
    for cov in covs:
        note = risk_window.coverage_note(cov)
        reason = cr.coverage_reason(note)
        assert reason and not reason.startswith(_OPEN) and not reason.startswith(":")
        out = cr.tuneup_note(None, [], cov, True)
        assert ": Portfolio risk can't be measured" not in out
        assert out.count(":") == 1 + reason.count(":")     # the leading lead-in colon only


def test_tuneup_note_unmeasured_without_a_usable_coverage_note_falls_back():
    cr = _cr()
    want = ("🔧 The beta, Sharpe, volatility, drawdown and tail-risk Tune-up checks are off: "
            "portfolio risk can't be measured right now. "
            "The sector and single-name size limits are still checked.")
    # unmeasured state but a malformed dict whose note does not open with the known phrase
    assert cr.tuneup_note(None, [], {"state": "unmeasured", "min_returns": "x"}, True) == want


def test_tuneup_note_build_failed_when_risk_none_but_coverage_not_unmeasured():
    cr = _cr()
    want = ("🔧 The beta, Sharpe, volatility, drawdown and tail-risk Tune-up checks couldn't run: "
            "the portfolio risk metrics couldn't be computed in this build. "
            "The sector and single-name size limits are still checked.")
    assert cr.tuneup_note(None, [], None, True) == want
    assert cr.tuneup_note(None, [], {"state": "full"}, True) == want
    assert cr.tuneup_note(None, [{"type": "single_name_concentration"}], {"state": "partial"}, True) == want


def test_tuneup_note_both_none_while_holdings_exist():
    cr = _cr()
    want = ("🔧 Portfolio Tune-up couldn't run: neither the risk metrics nor the size limits "
            "could be computed in this build.")
    assert cr.tuneup_note(None, None, None, True) == want
    assert cr.tuneup_note(None, None, _COV_UNMEASURED, True) == want


def test_tuneup_note_none_when_measured_or_no_holdings():
    cr = _cr()
    assert cr.tuneup_note([], [], None, True) is None                    # cron path: risk_recs=[]
    assert cr.tuneup_note([{"type": "beta"}], None, _COV_UNMEASURED, True) is None
    assert cr.tuneup_note(None, [], _COV_UNMEASURED, False) is None
    assert cr.tuneup_note(None, None, None, False) is None


# ── C2a: build_risk_bundle ────────────────────────────────────────────────────

_SPY_STUB = pd.DataFrame({"Close": [400.0, 401.0, 402.0]})


def _bundle(port_df, trades_df=None):
    return hrs.build_risk_bundle(
        port_df, {}, {}, _PV, _PV, trades_df, _SPY_STUB, 0.04, 1.2, 1.8, -10.0)


_HARD_CAP_BOOK = [        # Tech 38.0%: the sector trim trigger
    {"ticker": "AAA", "weight": 13.0}, {"ticker": "BBB", "weight": 13.0},
    {"ticker": "CCC", "weight": 12.0},
    {"ticker": "DDD", "weight": 15.0, "sector": "Health"},
]


def test_bundle_unmeasured_publishes_concentration_but_never_a_partial_advisor_list(monkeypatch):
    monkeypatch.setattr(hrs, "compute_portfolio_risk_metrics", lambda *a, **kw: None)
    port = _book(_HARD_CAP_BOOK)
    b = _bundle(port)
    assert b["port_risk"] is None
    assert b["risk_advisor_recs"] is None and b["risk_high_alerts"] is None
    assert b["concentration_recs"] == _cr().build(port, {}, _PV, gate_denom=_PV)
    assert sorted(_types(b["concentration_recs"])) == [
        "sector_concentration", "single_name_concentration"]


def test_bundle_measured_concentration_is_the_filter_of_the_full_recs(monkeypatch):
    monkeypatch.setattr(hrs, "compute_portfolio_risk_metrics",
                        lambda *a, **kw: dict(_SAFE_RISK))
    port = _book(_HARD_CAP_BOOK)
    b = _bundle(port)
    assert isinstance(b["risk_advisor_recs"], list)
    assert b["concentration_recs"] == _cr().filter_full(b["risk_advisor_recs"])
    assert b["risk_high_alerts"] == [r["title"] for r in b["risk_advisor_recs"]
                                     if r["priority"] == "HIGH"]


def test_bundle_measured_does_not_rebuild_the_concentration_list(monkeypatch):
    monkeypatch.setattr(hrs, "compute_portfolio_risk_metrics",
                        lambda *a, **kw: dict(_SAFE_RISK))
    cr = _cr()
    real_build, calls = cr.build, []

    def _counting(*a, **kw):
        calls.append(1)
        return real_build(*a, **kw)
    monkeypatch.setattr(cr, "build", _counting)
    b = _bundle(_book(_HARD_CAP_BOOK))
    assert isinstance(b["concentration_recs"], list)
    assert len(calls) == 1      # the advisor's own call; the bundle only filters its result


def test_bundle_concentration_failure_is_none_and_independent_of_the_advisor_lists(monkeypatch):
    monkeypatch.setattr(hrs, "compute_portfolio_risk_metrics", lambda *a, **kw: None)
    monkeypatch.setattr(_cr(), "build",
                        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    b = _bundle(_book(_HARD_CAP_BOOK))
    assert b["concentration_recs"] is None
    assert b["risk_advisor_recs"] is None and b["risk_high_alerts"] is None


def test_bundle_concentration_is_none_when_the_book_cannot_be_built(monkeypatch):
    monkeypatch.setattr(hrs, "compute_portfolio_risk_metrics", lambda *a, **kw: None)
    b = _bundle(pd.DataFrame(columns=["Ticker", "Weight (%)"]))
    assert b["concentration_recs"] is None


# ── C2a: build_daily_briefing ─────────────────────────────────────────────────

_TODAY = date(2026, 12, 3)


def _brief(port, risk_recs, concentration_recs="__omit__", **kw):
    args = dict(
        port_df=port, alert_list=[], risk_recs=risk_recs, news_items=[], macro_events=[],
        held_data={}, scanner_results=None, portfolio_value=_PV, today=_TODAY,
        market_context={"tone": "bull"})
    args.update(kw)
    if concentration_recs != "__omit__":
        args["concentration_recs"] = concentration_recs
    return db.build_daily_briefing(**args)


def _sector_cards(items):
    return [i for i in items if i.get("kind") == "risk"
            and any(f.get("rec_type") == "sector_concentration" for f in (i.get("risk_flags") or []))]


def test_unmeasured_brief_still_gets_the_hard_cap_card_and_the_single_name_tuneup_card():
    cr = _cr()
    port = _book(_HARD_CAP_BOOK)           # Tech 38.0 and DDD at 15.0
    conc = cr.build(port, {}, _PV)
    b = _brief(port, None, conc, risk_coverage=_COV_UNMEASURED)
    assert len(_sector_cards(b["act_today"])) == 1
    flag = _sector_cards(b["act_today"])[0]["risk_flags"][0]
    assert flag["sector"] == "Tech"
    tune = [c for c in b["portfolio_tuneup"] if c["type"] == "single_name_concentration"]
    assert [c["subject"] for c in tune] == ["DDD"]
    assert b["tuneup_unchecked_note"] == cr.tuneup_note(None, conc, _COV_UNMEASURED, True)
    assert b["tuneup_unchecked_note"].startswith("🔧 The beta, Sharpe")


def test_without_concentration_recs_an_unmeasured_brief_is_empty_and_says_so():
    port = _book(_HARD_CAP_BOOK)
    b = _brief(port, None)
    assert _sector_cards(b["act_today"]) == [] and b["portfolio_tuneup"] == []
    assert b["tuneup_unchecked_note"] == _cr().tuneup_note(None, None, None, True)


def test_the_flag_carries_trim_unscored_from_the_rec():
    cr = _cr()
    port = _tech([("AAA", 20.0, 60), ("BBB", 10.0, 55), ("ANT", 8.0, _NAN)])
    conc = cr.build(port, {}, _PV)
    flag = _sector_cards(_brief(port, None, conc)["act_today"])[0]["risk_flags"][0]
    assert [u["ticker"] for u in flag["trim_unscored"]] == ["ANT"]
    assert "If ANT were sold" in flag["trim_unscored_note"]


_ELEVATED_BOOK = [        # Tech 25%: the OK "No Sector Trim" card
    {"ticker": "AAA", "weight": 10.0}, {"ticker": "BBB", "weight": 10.0},
    {"ticker": "CCC", "weight": 5.0},
    {"ticker": "DDD", "weight": 15.0, "sector": "Health"},
]
_AT_CAP_BOOK = [          # Tech 36%: the MEDIUM "Buys Held, No Trim" card, no Act card
    {"ticker": "AAA", "weight": 12.0}, {"ticker": "BBB", "weight": 12.0},
    {"ticker": "CCC", "weight": 12.0},
    {"ticker": "DDD", "weight": 15.0, "sector": "Health"},
]


@pytest.mark.parametrize("rows,tier", [(_HARD_CAP_BOOK, "HIGH"), (_ELEVATED_BOOK, "OK"),
                                       (_AT_CAP_BOOK, "MEDIUM")])
def test_l2_measured_and_unmeasured_give_identical_cards_only_the_note_differs(rows, tier):
    cr = _cr()
    port = _book(rows)
    full = build_risk_advisor_recommendations(port, {}, dict(_SAFE_RISK), {}, _PV)
    conc = cr.build(port, {}, _PV)
    assert conc == cr.filter_full(full)
    assert [r["priority"] for r in conc if r["type"] == "sector_concentration"] == [tier]
    # the same risk_coverage / fragility on both sides: `risk_off_unchecked` reads them, not the
    # recs, so only the recs differ here
    measured = _brief(port, full, cr.filter_full(full), risk_coverage=_COV_UNMEASURED)
    unmeasured = _brief(port, None, conc, risk_coverage=_COV_UNMEASURED)
    assert bool(_sector_cards(measured["act_today"])) == (tier == "HIGH")   # Hard Cap card
    assert [c for c in measured["portfolio_tuneup"] if c["type"] == "single_name_concentration"]
    assert measured["act_today"] == unmeasured["act_today"]
    assert measured["portfolio_tuneup"] == unmeasured["portfolio_tuneup"]
    assert measured["portfolio_tuneup_deferred"] == unmeasured["portfolio_tuneup_deferred"]
    rest = lambda b: {k: v for k, v in b.items() if k != "tuneup_unchecked_note"}   # noqa: E731
    assert rest(measured) == rest(unmeasured)
    assert measured["tuneup_unchecked_note"] is None
    assert unmeasured["tuneup_unchecked_note"] is not None


def test_measured_brief_ignores_concentration_recs():
    cr = _cr()
    port = _book(_HARD_CAP_BOOK)
    full = build_risk_advisor_recommendations(port, {}, dict(_SAFE_RISK), {}, _PV)
    plain = _brief(port, full)
    with_conc = _brief(port, full, [{"priority": "HIGH", "type": "sector_concentration",
                                     "sector": "Bogus", "title": "Bogus 99%", "root_tickers": []}])
    assert plain == with_conc
    assert plain["tuneup_unchecked_note"] is None


def test_cron_path_empty_risk_recs_is_unchanged_even_when_a_list_is_passed():
    cr = _cr()
    port = _book(_HARD_CAP_BOOK)
    conc = cr.build(port, {}, _PV)
    plain = _brief(port, [])
    assert _sector_cards(plain["act_today"]) == [] and plain["portfolio_tuneup"] == []
    assert plain["tuneup_unchecked_note"] is None
    assert _brief(port, [], conc) == plain


def test_effective_list_reaches_every_internal_use(monkeypatch):
    cr = _cr()
    # AAA breaches its stop so _breach_alternate_pass runs a second _act_today
    port = make_port_df([
        {"ticker": "AAA", "weight": 13.0, "gap_to_stop": -3.0, "stop": 100.0, "price": 100.0,
         "shares": 130, "score": 70.0, "market_value": 13_000.0},
        {"ticker": "BBB", "weight": 13.0, "score": 70.0, "market_value": 13_000.0},
        {"ticker": "CCC", "weight": 12.0, "score": 70.0, "market_value": 12_000.0},
    ])
    conc = cr.build(port, {}, _PV)
    assert conc and conc[0]["type"] == "sector_concentration"
    seen = {"act": [], "tune": [], "grow": []}
    real_act, real_tune, real_grow = db._act_today, db._portfolio_tuneup, db._grow_today

    def _act(port_df, alert_list, risk_recs, *a, **kw):
        seen["act"].append(risk_recs)
        return real_act(port_df, alert_list, risk_recs, *a, **kw)

    def _tune(risk_recs, *a, **kw):
        seen["tune"].append(risk_recs)
        return real_tune(risk_recs, *a, **kw)

    def _grow(*a, **kw):
        seen["grow"].append(kw.get("risk_recs"))
        return real_grow(*a, **kw)

    monkeypatch.setattr(db, "_act_today", _act)
    monkeypatch.setattr(db, "_portfolio_tuneup", _tune)
    monkeypatch.setattr(db, "_grow_today", _grow)
    b = _brief(port, None, conc)
    assert len(seen["act"]) == 2                       # the main pass and the breach alternate
    assert all(x is conc for x in seen["act"] + seen["tune"] + seen["grow"])
    assert b["breach_alternates"]                      # the alternate pass ran on the effective list


def test_the_result_key_is_always_present():
    port = _book([{"ticker": "AAA", "weight": 10.0}])
    assert "tuneup_unchecked_note" in _brief(port, [])
    assert "tuneup_unchecked_note" in _brief(port, None)
    assert _brief(port, None)["tuneup_unchecked_note"] is not None
    empty = _brief(pd.DataFrame(columns=["Ticker", "Weight (%)"]), None)
    assert empty["tuneup_unchecked_note"] is None     # no holdings: nothing to tune up


def test_find_rec_helper_still_importable():
    assert find_rec([{"type": "x"}], "x") == {"type": "x"}


def test_concentration_recs_is_a_gate_file():
    import sys
    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/concentration_recs.py" in p._GATE_FILES

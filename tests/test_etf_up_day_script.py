"""EtfUpDayShadowReadout: scripts/etf_up_day_readout.py, the CSV-driven runner for the G-41 fund
up-day shadow readout. Plumbing only: the rule and every pre-registered value are in
stock_analyzer/etf_up_day_readout.py (tested in test_etf_up_day_readout.py). Every price comes
from an injected `fetch`, "now" is injected, so no network and no clock."""
import importlib.util
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import etf_up_day_readout as m
from stock_analyzer.constants import NYSE_HOLIDAYS
from stock_analyzer.market_time import ET

pytestmark = pytest.mark.fast

_ROOT = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location("etf_up_day_readout_script",
                                               _ROOT / "scripts" / "etf_up_day_readout.py")
S = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(S)

HOL = NYSE_HOLIDAYS
_G41_COLS = ["id", "rec_date", "ticker", "gate_id", "source", "lane", "tone", "composite_score",
             "gate_value", "gate_threshold", "suppressed_at"]
_PICK_COLS = ["ticker", "rec_date", "rec_type", "asset_type"]


def D(s):
    return date.fromisoformat(s)


def at(day, hh=9, mm=46):
    """A UTC ISO stamp for `hh:mm` ET on `day` (DST-correct)."""
    return ET.localize(datetime(day.year, day.month, day.day, hh, mm)).astimezone(timezone.utc).isoformat()


def now_et(day, hh=17, mm=0):
    return ET.localize(datetime(day.year, day.month, day.day, hh, mm))


def fund(day, ticker="VTI", comp=80.0, hh=9, mm=46):
    return {"id": "1", "rec_date": day.isoformat(), "ticker": ticker, "gate_id": "G-41",
            "source": "cron", "lane": "shadow", "tone": "", "composite_score": str(comp),
            "gate_value": "", "gate_threshold": "", "suppressed_at": at(day, hh, mm)}


def marker(day, tone="bull", hh=9, mm=46):
    r = fund(day, "__MARKET__", "", hh, mm)
    r["tone"] = tone
    return r


def pick(day, ticker, asset_type="etf", rec_type="new_pick"):
    return {"ticker": ticker, "rec_date": day.isoformat(), "rec_type": rec_type, "asset_type": asset_type}


def registry(groups):
    return [{"name": "etf_registry", "payload": json.dumps(groups), "as_of": "2026-12-01"}]


def make_fetch(prices=None, *, default=100.0, missing=(), calls=None):
    """fetch(symbol, start, end): every weekday non-holiday session in [start, end) with an Adj
    Close of `prices[symbol][day]` or `default`; `missing` = {(symbol, day)} bars left out."""
    prices = prices or {}

    def fetch(symbol, start, end):
        if calls is not None:
            calls.append((symbol, start, end))
        days = [d for d in (start + timedelta(days=i) for i in range((end - start).days))
                if d.weekday() < 5 and d.isoformat() not in HOL and (symbol, d) not in set(missing)]
        if not days:
            return None
        adj = [prices.get(symbol, {}).get(d, default) for d in days]
        return pd.DataFrame({"Close": adj, "Adj Close": adj}, index=pd.DatetimeIndex([pd.Timestamp(d) for d in days]))
    return fetch


def data_of(g41=(), picks=(), reg=None):
    return {"g41": list(g41), "picks": list(picks), "registry": reg if reg is not None else registry({"broad": ["VTI", "SPY"]})}


def write_dir(d: Path, data):
    pd.DataFrame(data["g41"], columns=_G41_COLS).to_csv(d / "g41_rows.csv", index=False)
    pd.DataFrame(data["picks"], columns=_PICK_COLS).to_csv(d / "grow_picks.csv", index=False)
    pd.DataFrame(data["registry"], columns=["name", "payload", "as_of"]).to_csv(d / "etf_registry.csv", index=False)
    return d


def analyze(data, *, now, fetch=None, holidays=HOL):
    return S.analyze(data, fetch=fetch or make_fetch(), now=now, holidays=holidays)


# one episode: VTI kept 2027-01-04, bull marker 2027-01-06
FIRST, CMP = D("2027-01-04"), D("2027-01-06")


def one_episode(**kw):
    return data_of([fund(FIRST), marker(CMP)], **kw)


# -- inputs -------------------------------------------------------------------

def test_missing_file_aborts_with_the_precedent_wording(tmp_path):
    write_dir(tmp_path, one_episode())
    (tmp_path / "grow_picks.csv").unlink()
    with pytest.raises(SystemExit) as e:
        S.load_csvs(tmp_path)
    assert "Missing input file:" in str(e.value) and "grow_picks.csv" in str(e.value)
    assert "Nothing was computed." in str(e.value)


def test_expect_is_required_and_a_mismatch_aborts_with_both_numbers(tmp_path, capsys):
    write_dir(tmp_path, one_episode())          # 2 g41 rows, 0 picks
    with pytest.raises(SystemExit):             # argparse: --expect is required
        S.main(["--from-csv", str(tmp_path)], fetch=make_fetch(), now=now_et(D("2027-02-10")))
    capsys.readouterr()
    code = S.main(["--from-csv", str(tmp_path), "--expect", "g41=3,picks=0"],
                  fetch=make_fetch(), now=now_et(D("2027-02-10")))
    cap = capsys.readouterr()
    assert code == 2 and "g41: 2 rows read, 3 expected" in cap.err and "Nothing was computed." in cap.err
    assert cap.out == ""
    for bad in ("g41=1", "g41=1,picks=x", "g41=1,g41=1", "g41=1,foo=1"):
        with pytest.raises(ValueError):
            S.parse_expect(bad)


def test_end_to_end_through_main_prints_the_report(tmp_path, capsys):
    write_dir(tmp_path, one_episode(picks=[pick(FIRST, "VTI")]))
    code = S.main(["--from-csv", str(tmp_path), "--expect", "g41=2,picks=1"],
                  fetch=make_fetch({"VTI": {CMP: 103.0}}), now=now_et(D("2027-02-16")))
    out = capsys.readouterr().out
    assert code == 0 and "G-41 FUND UP-DAY SHADOW READOUT" in out
    assert f"VERDICT: {m.NOT_ENOUGH}" in out      # 1 episode: the module decides


# -- the 10:45 ET filter and the one-fund-per-session collapse ----------------

def test_1050_row_excluded_0946_edt_and_est_kept():
    est, edt, late = D("2027-01-12"), D("2027-04-13"), D("2027-01-13")
    rep = analyze(data_of([fund(est), fund(edt), fund(late, hh=10, mm=50)]), now=now_et(D("2027-06-01")))
    assert rep["g41_rows"] == 3 and rep["kept_rows"] == 2 and rep["fund_sessions"] == 2


def test_two_fund_rows_one_session_keeps_the_higher_composite():
    rep = analyze(data_of([fund(FIRST, "AAA", 70.0), fund(FIRST, "VTI", 90.0), marker(CMP)]),
                  now=now_et(D("2027-02-10")))
    assert rep["fund_sessions"] == 1 and rep["episodes"][0]["ticker"] == "VTI"


# -- episodes: cost, same-day pick, unpriceable, immature ---------------------

def test_episode_cost_is_the_adj_close_ratio():
    rep = analyze(one_episode(), now=now_et(D("2027-02-10")),
                  fetch=make_fetch({"VTI": {FIRST: 100.0, CMP: 103.0}}))
    ep = rep["episodes"][0]
    assert ep["mature"] and ep["comparison"] == CMP and not ep["capped"]
    assert ep["cost"] == pytest.approx((103.0 / 100.0 - 1.0) * 100.0)
    assert rep["costs"] == [pytest.approx(3.0)]


def test_same_day_pick_costs_zero_and_untyped_matches_are_counted():
    rep = analyze(one_episode(picks=[pick(FIRST, "VTI", asset_type=""), pick(FIRST, "OTHER"),
                                     pick(FIRST, "VTI", rec_type="add_winner")]),
                  now=now_et(D("2027-02-10")), fetch=make_fetch({"VTI": {CMP: 103.0}}))
    ep = rep["episodes"][0]
    assert ep["same_day_pick"] and ep["cost"] == 0.0 and ep["same_day_untyped"] == 1
    lines = "\n".join(S.render(rep))
    assert "same-day-pick episodes (matured, cost 0): 1" in lines
    assert "matched new_pick rows on matured episodes, not typed 'etf' (NULL or stock): 1" in lines


def test_a_missing_bar_makes_the_episode_unpriceable_and_listed():
    rep = analyze(one_episode(), now=now_et(D("2027-02-10")), fetch=make_fetch(missing={("VTI", CMP)}))
    assert rep["costs"] == [] and len(rep["unpriceable"]) == 1
    lines = "\n".join(S.render(rep))
    assert "UNPRICEABLE VTI first 2027-01-04 comparison 2027-01-06" in lines
    assert "unpriceable 1" in lines and "n 0" in lines


def test_a_failed_fund_download_is_unpriceable_never_imputed():
    base = make_fetch()
    rep = analyze(one_episode(), now=now_et(D("2027-02-10")),
                  fetch=lambda sym, s, e: None if sym == "VTI" else base(sym, s, e))
    assert rep["costs"] == [] and len(rep["unpriceable"]) == 1


def test_an_immature_episode_is_excluded_and_never_priced():
    first = D("2027-02-01")
    calls = []
    rep = analyze(data_of([fund(first), marker(D("2027-02-03"))]), now=now_et(D("2027-02-10")),
                  fetch=make_fetch(calls=calls))
    ep = rep["episodes"][0]
    assert not ep["mature"] and rep["costs"] == []
    assert [c[0] for c in calls] == ["SPY"]           # no fund history for an immature episode
    assert "matured 0" in "\n".join(S.render(rep))


def test_no_kept_session_skips_the_price_fetch_and_prints_the_empty_report():
    calls = []
    rep = analyze(data_of([fund(FIRST, hh=10, mm=50)]), now=now_et(D("2027-02-10")), fetch=make_fetch(calls=calls))
    assert calls == [] and rep["episodes"] == []
    lines = S.render(rep)
    assert any("No kept fund session" in x for x in lines)
    assert lines[-1] == S.PRE_READ_LINE


def test_capped_episode_is_reported():
    first = D("2027-01-04")                      # no bull marker at all: the 20th session after
    rep = analyze(data_of([fund(first)]), now=now_et(D("2027-03-10")))
    ep = rep["episodes"][0]
    assert ep["capped"] and ep["comparison"] == m.nyse_sessions(first, D("2027-03-10"), HOL)[m.CAP_SESSIONS]
    assert "capped (no bull marker within 20 sessions) 1" in "\n".join(S.render(rep))


# -- the last close -----------------------------------------------------------

def test_last_close_1500_et_with_todays_bar_is_yesterday():
    assert S.last_close_date(now_et(D("2027-01-12"), 15, 0), HOL, True) == D("2027-01-11")


def test_last_close_1630_et_is_today_when_the_bar_exists():
    assert S.last_close_date(now_et(D("2027-01-12"), 16, 30), HOL, True) == D("2027-01-12")
    assert S.last_close_date(now_et(D("2027-01-12"), 16, 30), HOL, False) == D("2027-01-11")


def test_last_close_on_a_saturday_is_friday():
    assert S.last_close_date(now_et(D("2027-01-09"), 12, 0), HOL, True) == D("2027-01-08")


def test_last_close_on_the_new_year_holiday_is_dec_31():
    assert S.last_close_date(now_et(D("2027-01-01"), 17, 0), HOL, True) == D("2026-12-31")


def test_analyze_reads_the_last_close_from_the_clock_and_the_spy_bar():
    day = D("2027-01-12")
    rep = analyze(one_episode(), now=now_et(day, 15, 0))        # fetch serves a bar dated today
    assert rep["last_close"] == D("2027-01-11")
    rep = analyze(one_episode(), now=now_et(day, 16, 30))
    assert rep["last_close"] == day


# -- verdict gating by date ---------------------------------------------------

def test_before_the_first_read_date_prints_the_pre_read_line_and_no_verdict():
    rep = analyze(one_episode(), now=now_et(D("2027-02-12")))
    text = "\n".join(S.render(rep))
    assert S.PRE_READ_LINE in text and "2027-02-15" in S.PRE_READ_LINE
    assert "VERDICT" not in text
    for v in (m.NOT_ENOUGH, m.RELAX, m.KEEP):
        assert v not in text


def test_on_or_after_the_first_read_date_prints_the_modules_verdict():
    for day in (D("2027-02-15"), D("2027-02-16")):
        rep = analyze(one_episode(), now=now_et(day, 17, 0))
        text = "\n".join(S.render(rep))
        assert f"VERDICT: {m.NOT_ENOUGH}" in text and "PRE-READ" not in text


# -- the script feeds the module the matured, priced costs --------------------

def _twenty(costs, *, drop_bar=None):
    sess = m.nyse_sessions(D("2027-01-04"), D("2027-05-14"), HOL)
    firsts, cmps = sess[0::2][:len(costs)], sess[1::2][:len(costs)]
    g41 = [fund(f) for f in firsts] + [marker(c) for c in cmps]
    px = {c: 100.0 * (1.0 + x / 100.0) for c, x in zip(cmps, costs)}
    return data_of(g41), {"VTI": px}


def test_twenty_episodes_mean_1pct_small_sd_prints_relax():
    data, px = _twenty([0.9, 1.1] * 10)
    rep = analyze(data, now=now_et(D("2027-07-01")), fetch=make_fetch(px))
    assert rep["stats"]["n"] == 20
    text = "\n".join(S.render(rep))
    assert f"VERDICT: {m.RELAX}" in text


def test_twenty_episodes_mean_04pct_prints_keep():
    data, px = _twenty([0.3, 0.5] * 10)
    rep = analyze(data, now=now_et(D("2027-07-01")), fetch=make_fetch(px))
    assert f"VERDICT: {m.KEEP}" in "\n".join(S.render(rep))


def test_nineteen_priced_episodes_is_not_enough_data():
    data, px = _twenty([0.9, 1.1] * 9 + [1.0])
    rep = analyze(data, now=now_et(D("2027-07-01")), fetch=make_fetch(px))
    assert rep["stats"]["n"] == 19 and f"VERDICT: {m.NOT_ENOUGH}" in "\n".join(S.render(rep))


def test_the_report_carries_the_baseline_and_the_pre_registered_values():
    data, px = _twenty([0.9, 1.1] * 10)
    text = "\n".join(S.render(analyze(data, now=now_et(D("2027-07-01")), fetch=make_fetch(px))))
    assert "no-cost baseline median +0.57% / share > 0 64%" in text and "reference only, never in the verdict" in text
    assert "CAP 20 sessions, MATURITY 20 sessions" in text and "MIN mean cost 0.5%" in text
    assert re.search(r"2027-01-04 \| VTI \| 2027-01-05 \| no \| 1 \| \+0\.90%", text)


# -- same-group / same-fund line, flat sessions -------------------------------

def test_episodes_ending_with_a_grow_pick_of_the_fund_or_its_group():
    picks = [pick(CMP, "SPY")]                                   # same group as VTI (today's registry)
    rep = analyze(one_episode(picks=picks), now=now_et(D("2027-02-10")))
    text = "\n".join(S.render(rep))
    assert "that fund 0; a same-group fund only 1; either 1 (today's registry), of 1 matured" in text
    rep = analyze(one_episode(picks=[pick(CMP, "VTI")]), now=now_et(D("2027-02-10")))
    assert "that fund 1; a same-group fund only 0; either 1" in "\n".join(S.render(rep))
    rep = analyze(one_episode(picks=[pick(CMP, "VTI"), pick(CMP, "SPY")]), now=now_et(D("2027-02-10")))
    assert "that fund 1; a same-group fund only 0; either 1" in "\n".join(S.render(rep))


def test_unreadable_registry_is_reported_not_fatal():
    rep = analyze(one_episode(reg=[{"name": "etf_registry", "payload": "not json", "as_of": ""}]),
                  now=now_et(D("2027-02-10")))
    assert "same-group fund not read (registry unreadable)" in "\n".join(S.render(rep))
    assert S.registry_groups([]) is None


def test_flat_sessions_and_flat_with_fund_are_reported():
    rep = analyze(data_of([fund(FIRST), marker(CMP), marker(D("2027-01-05"), "flat"),
                           marker(D("2027-01-04"), "flat")]), now=now_et(D("2027-02-10")))
    assert "flat trend-clear sessions 2, of which held a fund 1" in "\n".join(S.render(rep))


# -- holiday-list coverage ----------------------------------------------------

def test_a_holiday_list_that_ends_before_the_last_close_aborts():
    with pytest.raises(SystemExit) as e:
        analyze(one_episode(), now=now_et(D("2027-02-16")), holidays={"2026-12-25"})
    assert "the NYSE holiday list ends 2026; extend it before reading" in str(e.value)
    with pytest.raises(SystemExit):
        S.check_holiday_cover(D("2027-01-04"), set())
    S.check_holiday_cover(D("2026-12-31"), {"2026-12-25"})        # covered: no abort


def test_the_real_holiday_list_covers_the_prior_session_of_today():
    S.check_holiday_cover(S.prior_session(D("2027-02-16"), HOL), HOL)


# -- the owner export SQL -----------------------------------------------------

_SQL = _ROOT / "docs" / "sql" / "readonly-etf-up-day-export.sql"


def _queries():
    text = _SQL.read_text(encoding="utf-8")
    body = "\n".join(ln for ln in text.splitlines() if not ln.strip().startswith("--"))
    return [q.strip() for q in body.split(";") if q.strip()]


def _cols(sql):
    return [c.strip() for c in re.search(r"SELECT (.*?)\s+FROM", sql, re.S).group(1).split(",")]


def _ddl_cols(text, start_pat):
    seg = text[re.search(start_pat, text).start():]
    seg = seg[:seg.index(");")]
    return {mm.group(1) for mm in re.finditer(r"^\s*([a-z_]+)\s+[a-z]", seg, re.M | re.I)}


def test_export_sql_names_only_columns_that_exist():
    qs = _queries()
    assert len(qs) == 5                                    # 1, 1c, 2, 2c, 3
    q1, q1c, q2, q2c, q3 = qs
    assert "FROM gate_suppressions" in q1 and "gate_id = 'G-41'" in q1 and "count(*) AS g41" in q1c
    assert "rec_type = 'new_pick'" in q2 and "DATE '2026-12-29'" in q2 and "count(*) AS picks" in q2c
    assert "name = 'etf_registry'" in q3
    arch = (_ROOT / "docs" / "architecture.md").read_text(encoding="utf-8")
    gs = _ddl_cols(arch, r"CREATE TABLE IF NOT EXISTS public\.gate_suppressions \(")
    assert set(_cols(q1)) <= gs
    assert "asset_type" in (_ROOT / "stock_analyzer" / "db.py").read_text(encoding="utf-8")
    dbtxt = (_ROOT / "stock_analyzer" / "db.py").read_text(encoding="utf-8")
    rec = _ddl_cols(dbtxt, r"create table if not exists recommendations \(") | {"asset_type"}
    assert re.search(r"public\.recommendations ADD COLUMN IF NOT EXISTS asset_type", dbtxt)
    assert set(_cols(q2)) <= rec
    rt = _ddl_cols(arch, r"CREATE TABLE IF NOT EXISTS reference_tables \(")
    assert {"name", "payload", "as_of"} <= rt


def test_export_sql_is_read_only_and_states_the_registry_limits():
    text = _SQL.read_text(encoding="utf-8")
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE)\b", "\n".join(
        ln for ln in text.splitlines() if not ln.strip().startswith("--")), re.I)
    assert "TODAY" in text and "never for the verdict" in text
    assert "g41_rows.csv" in text and "grow_picks.csv" in text and "etf_registry.csv" in text


# -- same-day-pick counts are matured-only -------------------------------------

def test_same_day_pick_counts_ignore_immature_episodes():
    first = D("2027-02-01")                                       # immature at the 2027-02-15 read
    rep = analyze(data_of([fund(first), marker(D("2027-02-03"))], picks=[pick(first, "VTI", asset_type="")]),
                  now=now_et(D("2027-02-16")))
    lines = "\n".join(S.render(rep))
    assert "same-day-pick episodes (matured, cost 0): 0" in lines
    assert "on matured episodes, not typed 'etf' (NULL or stock): 0" in lines


# -- the data cut: reads pinned to the pre-registered dates ---------------------

def _late_data():
    """An early episode (matured by the 02-15 read) and one maturing only after it."""
    early_c, late_f, late_c = D("2027-01-06"), D("2027-02-01"), D("2027-02-02")
    data = data_of([fund(FIRST), marker(early_c), fund(late_f), marker(late_c)])
    return data, {"VTI": {early_c: 103.0, late_c: 110.0}}


def test_read_dates_are_the_pre_registered_ones():
    assert S.READ_DATES == (date(2027, 2, 15), date(2027, 6, 30), date(2027, 12, 31))
    assert not hasattr(S, "FIRST_READ_DATE")
    assert S.READ_DATES[0].isoformat() in S.PRE_READ_LINE


def test_current_read_picks_the_latest_read_on_or_before_today():
    assert S.current_read(D("2027-02-14")) is None
    assert S.current_read(D("2027-02-15")) == D("2027-02-15")
    assert S.current_read(D("2027-06-29")) == D("2027-02-15")
    assert S.current_read(D("2027-06-30")) == D("2027-06-30")
    assert S.current_read(D("2027-07-03")) == D("2027-06-30")
    assert S.current_read(D("2027-12-31")) == D("2027-12-31")
    assert S.current_read(D("2028-03-01")) == D("2027-12-31")


def test_runs_between_two_reads_give_the_same_data_and_verdict():
    data, px = _late_data()
    a = analyze(data, now=now_et(D("2027-02-16")), fetch=make_fetch(px))
    b = analyze(data, now=now_et(D("2027-04-20")), fetch=make_fetch(px))
    assert a["last_close"] == b["last_close"] == D("2027-02-12")     # the session before the 02-15 read
    assert a["costs"] == b["costs"] == [pytest.approx(3.0)]          # the later episode is still immature
    assert a["verdict"] == b["verdict"] and a["stats"] == b["stats"]
    assert a["read"] == b["read"] == D("2027-02-15")


def test_the_cut_is_the_earlier_of_the_clock_rule_and_the_read():
    # on a read date itself, today's own bar never counts
    rep = analyze(one_episode(), now=now_et(D("2027-06-30"), 17, 0))
    assert rep["read"] == D("2027-06-30") and rep["last_close"] == D("2027-06-29")
    # the clock rule still wins when it is earlier (the day after a read, before the close is final)
    rep = analyze(one_episode(), now=now_et(D("2027-07-01"), 15, 0))
    assert rep["last_close"] == D("2027-06-29")


def test_the_0630_read_boundary_and_a_later_run_match():
    first = D("2027-06-01")                      # 19 sessions to 06-29, 20 to 06-30
    data = data_of([fund(first), marker(D("2027-06-02"))])
    a = analyze(data, now=now_et(D("2027-06-30"), 17, 0))
    b = analyze(data, now=now_et(D("2027-07-03"), 12, 0))
    for rep in (a, b):
        assert rep["last_close"] == D("2027-06-29") and not rep["episodes"][0]["mature"]
        assert rep["read"] == D("2027-06-30")
    assert a["costs"] == b["costs"] and a["verdict"] == b["verdict"]


def test_a_run_on_or_after_the_last_read_uses_the_1231_read():
    for day in (D("2027-12-31"), D("2028-01-04")):
        rep = analyze(one_episode(), now=now_et(day, 17, 0))
        assert rep["read"] == D("2027-12-31") and rep["last_close"] == D("2027-12-30")


def test_before_the_first_read_there_is_no_read_and_no_cut():
    rep = analyze(one_episode(), now=now_et(D("2027-02-12"), 17, 0))
    assert rep["read"] is None and rep["last_close"] == D("2027-02-12")
    text = "\n".join(S.render(rep))
    assert S.PRE_READ_LINE in text and "VERDICT" not in text


def test_the_read_and_the_cut_print_in_the_header_and_before_the_verdict():
    rep = analyze(one_episode(), now=now_et(D("2027-04-20")))
    lines = S.render(rep)
    line = "read 2027-02-15, data through 2027-02-12"
    assert line in lines[:4]
    assert lines[-2] == line and lines[-1].startswith("VERDICT: ")


# -- NaN is no bar -------------------------------------------------------------

def test_nan_adj_close_is_no_bar():
    df = pd.DataFrame({"Adj Close": [float("nan"), 5.0]},
                      index=pd.DatetimeIndex([pd.Timestamp("2027-01-04"), pd.Timestamp("2027-01-05")]))
    assert S.adj_close_on(df, D("2027-01-04")) is None
    assert S.adj_close_on(df, D("2027-01-05")) == 5.0


def test_a_nan_spy_bar_today_does_not_make_today_the_last_close():
    day = D("2027-03-02")
    base = make_fetch()

    def fetch(sym, s, e):
        df = base(sym, s, e)
        if sym == "SPY":
            df.loc[pd.Timestamp(day), "Adj Close"] = float("nan")
        return df
    rep = analyze(one_episode(), now=now_et(day, 17, 0), fetch=fetch)
    assert rep["last_close"] == D("2027-02-12") and rep["spy_has_today"] is False
    # control: with a real bar today the clock rule alone would pick today, the read cap then cuts it
    assert analyze(one_episode(), now=now_et(day, 17, 0))["spy_has_today"] is True


# -- the picks export floor ----------------------------------------------------

def test_a_kept_session_before_the_picks_export_floor_aborts_naming_both_dates():
    early = D("2026-12-28")
    with pytest.raises(SystemExit) as e:
        analyze(data_of([fund(early)]), now=now_et(D("2027-02-10")))
    msg = str(e.value)
    assert "2026-12-28" in msg and "2026-12-29" in msg and "Nothing was computed." in msg
    analyze(data_of([fund(D("2026-12-29"))]), now=now_et(D("2027-02-10")))     # on the floor: fine


def test_the_picks_floor_matches_the_export_sql():
    assert f"DATE '{S.PICKS_EXPORT_FLOOR.isoformat()}'" in _SQL.read_text(encoding="utf-8")


def test_docstring_carries_the_plumbing_interpretations():
    assert "Plumbing interpretations (cite at a read)" in S.__doc__

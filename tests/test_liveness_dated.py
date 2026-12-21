"""Batch 2 C2d (LivenessMissesDelisted sweep leg): the liveness sweep dates the
last price of every suspect.

Contracts locked here (docs/plans/batch-2-buys-surface.md, C2d):
  1. A suspect whose last price is dated MORE than ROSTER_STALE_MAX_SESSIONS
     trading sessions before the current price session is dead (ROKU: Finnhub
     answered c > 0 with a 2026-11-06 timestamp on a 2026-12-12 run), and the
     dead entry carries `last_price_date`. Exactly N sessions behind is alive.
  2. Finnhub's `t` is UTC epoch seconds; the date is the America/New_York one
     (a Friday 20:00 ET print is Saturday in UTC and must read Friday).
  3. A price with no date is `unconfirmed` (kept, no dead call). The layer
     returning None / raising / hitting the cap makes EVERY suspect
     `unconfirmed` (it used to read clean).
  4. No price from any source stays dead (an empty Yahoo history included).
  5. cron_runner emails on `unconfirmed`; render_liveness_email states the call
     ("Kept in the roster, no dead call: ...") and shows a dead name's last
     price date, HTML-escaped.
  6. ticker_liveness gains NO new yf.download call site (the YfBatchDropsTicker
     population is pre-registered); the per-name read is Ticker.history.
"""
from __future__ import annotations

import ast
import pathlib
from datetime import date, datetime, timezone

import pandas as pd
import pytest

from stock_analyzer import market_time
from stock_analyzer import ticker_liveness as _tl
from stock_analyzer.constants import ROSTER_STALE_MAX_SESSIONS
from stock_analyzer.ticker_liveness import (
    _default_fetch_dated,
    _finnhub_as_of,
    classify_suspect,
    sweep,
)
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

_N = ROSTER_STALE_MAX_SESSIONS


# ── Helpers ────────────────────────────────────────────────────────────────────

def _et(y, mo, d, h=12, mi=0) -> datetime:
    return market_time.ET.localize(datetime(y, mo, d, h, mi))


def _epoch(dt_et: datetime) -> int:
    return int(dt_et.timestamp())


def _df(alive, dead):
    tuples = [("Close", t) for t in alive + dead]
    idx = pd.date_range("2026-08-11", periods=5)
    data = {("Close", t): [1.0] * 5 for t in alive}
    data.update({("Close", t): [float("nan")] * 5 for t in dead})
    df = pd.DataFrame(data, index=idx)
    df.columns = pd.MultiIndex.from_tuples(tuples)
    return df


def _fixture(n_suspects=3, n_total=30):
    """30 names, the last `n_suspects` dead in the batch (90% == threshold, the
    conclusive boundary) so escalation runs."""
    tickers = [f"T{i:02d}" for i in range(1, n_total + 1)]
    suspects = tickers[-n_suspects:]
    alive = [t for t in tickers if t not in suspects]
    rosters = {"sector_universe": {"A": tickers[:10]},
               "sector_candidates": {"B": tickers[10:20]},
               "discovery_universe": {"C": tickers[20:]}}
    return suspects, alive, rosters


def _run(entries, now_et, n_suspects=1):
    """sweep() with fetch_dated returning `entries` (a dict, None, or callable)."""
    suspects, alive, rosters = _fixture(n_suspects)
    fd = entries if callable(entries) else (lambda ts: entries)
    return suspects, sweep(
        **rosters,
        fetch_batch=lambda _ts: _df(alive, suspects),
        fetch_dated=fd,
        now_et=now_et,
    )


def _entry(as_of, price=10.0, source="finnhub"):
    return {"price": price, "as_of": as_of, "source": source}


# Saturday 2026-12-12 run: the current price session is Fri 2026-12-11.
_SAT = _et(2026, 12, 12, 9, 0)
_REF_SAT = date(2026, 12, 11)


# ── 1. ROKU shape and the N / N+1 boundary ─────────────────────────────────────

def test_roku_shape_stale_finnhub_quote_is_dead_with_last_price_date():
    """Finnhub c > 0 with t = 2026-11-06 on a 2026-12-12 run → dead,
    last_price_date 2026-11-06 (the price alone is not proof of life)."""
    t_stale = _epoch(_et(2026, 11, 6, 16, 0))
    quote = {"c": 12.34, "pc": 12.0, "t": t_stale}
    suspects, res = _run(
        lambda ts: _default_fetch_dated(
            ts, quote_fn=lambda t: quote, history_fn=lambda t: pytest.fail("no yahoo")),
        _SAT)
    assert res["unconfirmed"] == []
    assert [(d["ticker"], d["last_price_date"]) for d in res["dead"]] == [
        (suspects[0], "2026-11-06")]


def test_exactly_n_sessions_behind_is_alive_and_n_plus_one_is_dead():
    # ref = Fri 12-11. Fri 12-04 is 5 sessions behind (12-07..12-11).
    assert _N == 5, "the spec's fixture dates assume N == 5; re-derive them"
    _, res = _run({"T30": _entry(date(2026, 12, 4))}, _SAT)
    assert res["dead"] == [] and res["unconfirmed"] == []
    _, res = _run({"T30": _entry(date(2026, 12, 3))}, _SAT)
    assert [d["ticker"] for d in res["dead"]] == ["T30"]
    assert res["dead"][0]["last_price_date"] == "2026-12-03"


def test_as_of_on_or_after_ref_is_alive():
    for d in (_REF_SAT, date(2026, 12, 12)):   # ref itself; a newer print
        _, res = _run({"T30": _entry(d)}, _SAT)
        assert res["dead"] == [] and res["unconfirmed"] == []


# ── 2. Finnhub `t` is UTC; the date is the ET one ──────────────────────────────

def test_friday_2000_et_print_reads_friday_and_is_alive_on_saturday():
    t = _epoch(_et(2026, 12, 11, 20, 0))        # Saturday 01:00 UTC
    assert datetime.fromtimestamp(t, tz=timezone.utc).date() == date(2026, 12, 12)  # the trap
    assert _finnhub_as_of(t) == date(2026, 12, 11)
    suspects, res = _run(
        lambda ts: _default_fetch_dated(
            ts, quote_fn=lambda x: {"c": 5.0, "t": t},
            history_fn=lambda x: pytest.fail("no yahoo")),
        _SAT)
    assert res["dead"] == [] and res["unconfirmed"] == []


def test_finnhub_as_of_missing_zero_or_garbage_is_none():
    for bad in (None, 0, 0.0, -5, "x", float("nan")):
        assert _finnhub_as_of(bad) is None


# ── 3. Undated price / layer failures → unconfirmed ────────────────────────────

def test_finnhub_t_missing_is_unconfirmed_not_dead():
    """Finnhub priced it, `t` missing/0, Yahoo has nothing to date it with:
    unconfirmed, never dead (Finnhub HAD a price)."""
    for tmiss in (None, 0):
        suspects, res = _run(
            lambda ts, tm=tmiss: _default_fetch_dated(
                ts, quote_fn=lambda x: {"c": 5.0, "t": tm},
                history_fn=lambda x: pd.DataFrame()),
            _SAT)
        assert res["dead"] == []
        assert res["unconfirmed"] == [
            {"ticker": suspects[0], "rosters": res["unconfirmed"][0]["rosters"],
             "reason": "couldn't date its last price"}]


# ── 3b. Finnhub price with no date: Yahoo dates it ─────────────────────────────

def _undated_finnhub(history_fn):
    return lambda ts: _default_fetch_dated(
        ts, quote_fn=lambda x: {"c": 5.0, "t": 0}, history_fn=history_fn)


def test_finnhub_undated_yahoo_recent_bar_is_alive_with_yahoos_close():
    hist = pd.DataFrame({"Close": [8.0, 9.0]},
                        index=pd.to_datetime(["2026-12-10", "2026-12-11"]))
    out = _undated_finnhub(lambda x: hist)(["T30"])
    # One consistent bar: Yahoo's close and date, source "yahoo".
    assert out["T30"] == {"price": 9.0, "as_of": date(2026, 12, 11), "source": "yahoo"}
    _, res = _run(_undated_finnhub(lambda x: hist), _SAT)
    assert res["dead"] == [] and res["unconfirmed"] == []


def test_finnhub_undated_yahoo_stale_bar_is_dead_with_its_date():
    hist = pd.DataFrame({"Close": [8.0]}, index=pd.to_datetime(["2026-11-06"]))
    _, res = _run(_undated_finnhub(lambda x: hist), _SAT)
    assert res["unconfirmed"] == []
    assert [(d["ticker"], d["last_price_date"]) for d in res["dead"]] == [
        ("T30", "2026-11-06")]


def test_finnhub_undated_yahoo_empty_is_unconfirmed_not_dead():
    out = _undated_finnhub(lambda x: pd.DataFrame())(["T30"])
    assert out["T30"] == {"price": 5.0, "as_of": None, "source": "finnhub"}
    suspects, res = _run(_undated_finnhub(lambda x: pd.DataFrame()), _SAT)
    assert res["dead"] == []
    assert [(u["ticker"], u["reason"]) for u in res["unconfirmed"]] == [
        (suspects[0], "couldn't date its last price")]


def test_finnhub_undated_yahoo_raises_is_unconfirmed_not_dead():
    def boom(x):
        raise RuntimeError("429")
    out = _undated_finnhub(boom)(["T30"])
    assert out["T30"] == {"price": 5.0, "as_of": None, "source": "finnhub"}
    suspects, res = _run(_undated_finnhub(boom), _SAT)
    assert res["dead"] == []
    assert [u["ticker"] for u in res["unconfirmed"]] == [suspects[0]]


def test_history_window_stays_well_above_the_stale_session_limit():
    """The 1-month history must not shrink toward ROSTER_STALE_MAX_SESSIONS: a
    name halted within N sessions would get an empty history and read dead."""
    assert _tl._HISTORY_PERIOD == "1mo"
    assert _tl._HISTORY_WINDOW_SESSIONS > 2 * _N


def test_layer_none_makes_every_suspect_unconfirmed():
    suspects, res = _run(None, _SAT, n_suspects=3)
    assert res["status"] == "ok" and res["dead"] == []
    assert [u["ticker"] for u in res["unconfirmed"]] == suspects
    assert {u["reason"] for u in res["unconfirmed"]} == {"couldn't check"}


def test_layer_raising_and_malformed_whole_payload_are_unconfirmed():
    def boom(ts):
        raise RuntimeError("provider exploded")
    suspects, res = _run(boom, _SAT, n_suspects=3)
    assert res["dead"] == [] and len(res["unconfirmed"]) == 3
    suspects, res = _run(["not", "a", "dict"], _SAT, n_suspects=3)
    assert res["dead"] == [] and len(res["unconfirmed"]) == 3


def test_cap_breach_makes_every_suspect_unconfirmed(monkeypatch):
    import time
    monkeypatch.setattr(_tl, "_SWEEP_ESCALATION_CAP_SEC", 0.05)

    def slow(ts):
        time.sleep(0.5)
        return {}   # would mark all dead if the bound were broken

    suspects, res = _run(slow, _SAT, n_suspects=3)
    assert res["dead"] == []
    assert [u["ticker"] for u in res["unconfirmed"]] == suspects


def test_both_default_legs_raising_returns_none():
    def boom(t):
        raise RuntimeError("down")
    assert _default_fetch_dated(["A", "B"], quote_fn=boom, history_fn=boom) is None
    _, res = _run(
        lambda ts: _default_fetch_dated(ts, quote_fn=boom, history_fn=boom),
        _SAT, n_suspects=2)
    assert res["dead"] == [] and len(res["unconfirmed"]) == 2


def test_one_names_failed_yahoo_read_is_unconfirmed_not_dead():
    """A RAISED per-name read is a failed read, not "no price"."""
    hist = pd.DataFrame({"Close": [9.0]}, index=pd.to_datetime(["2026-12-11"]))

    def history(t):
        if t == "T29":
            raise RuntimeError("429")
        return hist

    suspects, res = _run(
        lambda ts: _default_fetch_dated(ts, quote_fn=lambda x: None, history_fn=history),
        _SAT, n_suspects=2)
    assert res["dead"] == []
    assert [u["ticker"] for u in res["unconfirmed"]] == ["T29"]


# ── 4. Yahoo leg ───────────────────────────────────────────────────────────────

def test_finnhub_miss_yahoo_recent_bar_is_alive_with_source_yahoo():
    idx = pd.DatetimeIndex(["2026-12-09", "2026-12-10", "2026-12-11"],
                           tz="America/New_York")
    hist = pd.DataFrame({"Close": [8.0, 9.0, float("nan")]}, index=idx)
    out = _default_fetch_dated(["T30"], quote_fn=lambda t: None,
                               history_fn=lambda t: hist)
    # The last row has a NaN Close: the last VALID Close (12-10) is the bar.
    assert out["T30"] == {"price": 9.0, "as_of": date(2026, 12, 10), "source": "yahoo"}
    _, res = _run(lambda ts: out, _SAT)
    assert res["dead"] == [] and res["unconfirmed"] == []


def test_yahoo_history_empty_is_dead_no_price():
    for empty in (pd.DataFrame(), pd.DataFrame({"Close": [float("nan")]},
                                               index=pd.to_datetime(["2026-12-11"]))):
        suspects, res = _run(
            lambda ts, e=empty: _default_fetch_dated(
                ts, quote_fn=lambda t: None, history_fn=lambda t: e),
            _SAT)
        assert res["unconfirmed"] == []
        assert res["dead"] == [{"ticker": suspects[0],
                                "rosters": res["dead"][0]["rosters"],
                                "last_price_date": None}]


def test_yahoo_stale_bar_is_dead_with_its_date():
    hist = pd.DataFrame({"Close": [8.0]}, index=pd.to_datetime(["2026-11-06"]))
    _, res = _run(lambda ts: _default_fetch_dated(
        ts, quote_fn=lambda t: None, history_fn=lambda t: hist), _SAT)
    assert res["dead"][0]["last_price_date"] == "2026-11-06"


def test_finnhub_zero_price_falls_through_to_yahoo():
    hist = pd.DataFrame({"Close": [8.0]}, index=pd.to_datetime(["2026-12-11"]))
    out = _default_fetch_dated(["T30"], quote_fn=lambda t: {"c": 0, "t": 1},
                               history_fn=lambda t: hist)
    assert out["T30"]["source"] == "yahoo"


# ── 5. Time-context matrix ─────────────────────────────────────────────────────

def test_holiday_ref_2026_12_25():
    """Fri 12-25 is closed: the current price session is Thu 12-24, whether the
    run is on the holiday or the Saturday after."""
    for now in (_et(2026, 12, 25, 12, 0), _et(2026, 12, 26, 9, 0)):
        _, res = _run({"T30": _entry(date(2026, 12, 24))}, now)
        assert res["dead"] == [] and res["unconfirmed"] == []
        # 12-17: sessions 12-18, 21, 22, 23, 24 = 5 (12-25 never counts) → alive
        _, res = _run({"T30": _entry(date(2026, 12, 17))}, now)
        assert res["dead"] == []
        _, res = _run({"T30": _entry(date(2026, 12, 16))}, now)
        assert [d["ticker"] for d in res["dead"]] == ["T30"]


def test_dst_change_day_2027_03_14():
    # The spring-forward instants read as the right ET calendar dates.
    assert _finnhub_as_of(_epoch(_et(2027, 3, 13, 23, 30))) == date(2027, 3, 13)
    assert datetime.fromtimestamp(_epoch(_et(2027, 3, 13, 23, 30)), tz=timezone.utc).date() == date(2027, 3, 14)
    # Sunday 2027-03-14 03:30 EDT run: ref = Fri 03-12.
    sun = _et(2027, 3, 14, 3, 30)
    fri_print = _epoch(_et(2027, 3, 12, 20, 0))      # EST, Saturday 01:00 UTC
    assert _finnhub_as_of(fri_print) == date(2027, 3, 12)
    _, res = _run({"T30": _entry(_finnhub_as_of(fri_print))}, sun)
    assert res["dead"] == [] and res["unconfirmed"] == []
    # N sessions behind (03-05 → 03-08..03-12) is alive, N+1 (03-04) is dead.
    _, res = _run({"T30": _entry(date(2027, 3, 5))}, sun)
    assert res["dead"] == []
    _, res = _run({"T30": _entry(date(2027, 3, 4))}, sun)
    assert [d["ticker"] for d in res["dead"]] == ["T30"]


def test_run_before_the_open_on_a_trading_day_uses_the_prior_session():
    """Mon 2026-12-14 08:00 ET (before 09:30): ref = Fri 12-11, so a Friday
    print is current, not a session behind."""
    mon_early = _et(2026, 12, 14, 8, 0)
    _, res = _run({"T30": _entry(date(2026, 12, 11))}, mon_early)
    assert res["dead"] == [] and res["unconfirmed"] == []


# ── classify_suspect edges ─────────────────────────────────────────────────────

def test_classify_suspect_edges():
    ref = _REF_SAT
    assert classify_suspect(None, ref)["verdict"] == "dead"
    assert classify_suspect({"price": None, "as_of": None}, ref)["verdict"] == "dead"
    assert classify_suspect("junk", ref)["verdict"] == "unconfirmed"
    assert classify_suspect({"price": 5.0, "as_of": None}, ref)["verdict"] == "unconfirmed"
    assert classify_suspect({"price": 5.0, "as_of": ref, "error": True}, ref)["verdict"] == "unconfirmed"
    assert classify_suspect({"price": 5.0, "as_of": ref}, None)["verdict"] == "unconfirmed"
    assert classify_suspect({"price": 5.0, "as_of": datetime(2026, 12, 11, 15)}, ref)["verdict"] == "alive"


def test_inconclusive_result_carries_an_empty_unconfirmed_list():
    tickers = [f"T{i}" for i in range(1, 11)]
    res = sweep(
        sector_universe={"A": tickers}, discovery_universe={}, sector_candidates={},
        fetch_batch=lambda _ts: _df(tickers[:8], tickers[8:]),
        fetch_dated=lambda ts: pytest.fail("must not escalate"), now_et=_SAT)
    assert res["status"] == "inconclusive" and res["unconfirmed"] == []


# ── cron_runner sends on `unconfirmed` ─────────────────────────────────────────

def _run_lane(monkeypatch, sweep_result):
    from tests.test_ticker_liveness import _setup_maintenance_lane
    return _setup_maintenance_lane(monkeypatch, sweep_result=sweep_result)


def test_cron_sends_the_email_when_only_unconfirmed(monkeypatch):
    rc, emails, notified = _run_lane(monkeypatch, {
        "status": "ok", "health_pct": 99.0, "dead": [],
        "unconfirmed": [{"ticker": "ROKU", "rosters": ["x"],
                         "reason": "couldn't check"}],
        "suspects_n": 1, "roster_n": 230})
    assert any("liveness" in e for e in emails)
    assert notified == [] and rc == 0


def test_cron_stays_quiet_on_empty_or_absent_unconfirmed(monkeypatch):
    for res in ({"status": "ok", "health_pct": 100.0, "dead": [], "unconfirmed": [],
                 "suspects_n": 0, "roster_n": 230},
                {"status": "ok", "health_pct": 100.0, "dead": [],
                 "suspects_n": 0, "roster_n": 230}):
        _, emails, _ = _run_lane(monkeypatch, res)
        assert [e for e in emails if "liveness" in e] == []


# ── The email ──────────────────────────────────────────────────────────────────

def _render(sweep_dict):
    from stock_analyzer.notify import render_liveness_email
    return render_liveness_email(sweep=sweep_dict, shelf_down=[], shelf_warn=[],
                                 built_at="2026-12-12T08:00:00")


def test_email_unconfirmed_section_states_the_call_and_escapes():
    subj, html = _render({
        "status": "ok", "health_pct": 99.0, "dead": [],
        "unconfirmed": [
            {"ticker": "ROKU", "rosters": [], "reason": "couldn't date its last price"},
            {"ticker": "<b>X</b>", "rosters": [], "reason": "couldn't <check>"}],
        "suspects_n": 2, "roster_n": 230})
    assert "kept, no dead call this week" in subj
    assert "kept in the roster" not in subj
    assert "Kept in the roster, no dead call:" in html
    from stock_analyzer.util import safe_html
    assert safe_html("couldn't date its last price") in html
    assert "<b>X</b>" not in html and "&lt;b&gt;X&lt;/b&gt;" in html
    assert "couldn't <check>" not in html and "&lt;check&gt;" in html
    assert "All 230 roster tickers alive" not in html


def test_email_subject_says_no_verdict_when_every_name_could_not_be_checked():
    subj, _ = _render({
        "status": "ok", "health_pct": 99.0, "dead": [],
        "unconfirmed": [{"ticker": t, "rosters": [], "reason": "couldn't check"}
                        for t in ("AAA", "BBB", "CCC")],
        "suspects_n": 3, "roster_n": 230})
    assert "no verdict this week" in subj
    assert "the check couldn't run for 3 names" in subj
    assert "no dead call" not in subj
    # One name that WAS read (just undated) keeps the "kept" wording.
    subj, _ = _render({
        "status": "ok", "health_pct": 99.0, "dead": [],
        "unconfirmed": [
            {"ticker": "AAA", "rosters": [], "reason": "couldn't check"},
            {"ticker": "BBB", "rosters": [], "reason": "couldn't date its last price"}],
        "suspects_n": 2, "roster_n": 230})
    assert "2 roster names kept, no dead call this week" in subj


def test_email_dead_row_shows_last_price_date_or_no_price():
    _, html = _render({
        "status": "ok", "health_pct": 99.0,
        "dead": [{"ticker": "ROKU", "rosters": ["scanner.py SECTOR_UNIVERSE"],
                  "last_price_date": "2026-11-06"},
                 {"ticker": "GONE", "rosters": ["x"], "last_price_date": None},
                 {"ticker": "OLD", "rosters": ["x"]}],
        "unconfirmed": [], "suspects_n": 3, "roster_n": 230})
    assert "last price 2026-11-06" in html
    assert html.count("no price from any source") == 2
    assert f"more than {_N} trading" in html


def test_email_dead_and_unconfirmed_together_and_clean_still_clean():
    subj, html = _render({
        "status": "ok", "health_pct": 99.0,
        "dead": [{"ticker": "ROKU", "rosters": [], "last_price_date": "2026-11-06"}],
        "unconfirmed": [{"ticker": "AAA", "rosters": [], "reason": "couldn't check"}],
        "suspects_n": 2, "roster_n": 230})
    assert "dead ticker" in subj
    assert "ROKU" in html and "Kept in the roster, no dead call:" in html
    _, html = _render({"status": "ok", "health_pct": 100.0, "dead": [],
                       "suspects_n": 0, "roster_n": 230})
    assert "All 230 roster tickers alive" in html


# ── No new yf.download site ────────────────────────────────────────────────────

def test_ticker_liveness_has_no_new_yf_download_call_site():
    """The only `.download` reference is the batch screen, passed as the second
    argument of yf_watch.watched("ticker_liveness", ...). The escalation reads
    Ticker.history, so the YfBatchDropsTicker population is untouched."""
    path = pathlib.Path(_tl.__file__)
    tree = shared_tree(path)
    parent = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parent[child] = node
    refs = [n for n in ast.walk(tree)
            if isinstance(n, ast.Attribute) and n.attr == "download"]
    assert len(refs) == 1
    wrapper = parent[refs[0]]
    assert isinstance(wrapper, ast.Call)
    assert isinstance(wrapper.func, ast.Attribute) and wrapper.func.attr == "watched"
    assert wrapper.args[0].value == "ticker_liveness" and wrapper.args[1] is refs[0]
    # ...and nothing calls a bare `download(...)` either.
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Name) and n.func.id == "download"]

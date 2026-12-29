"""YoungListingPolicy C0: stock_analyzer.young_listing (what the app does about a young listing).

Pure module, not wired anywhere yet (lead build spec c0_build_spec.md; owner decisions
c:/tmp/lane_c/young/decisions.md). Thresholds come from constants, never typed here. Synthetic
frames only, built on the repo's own NYSE calendar (fill_session) so a holiday or a DST day is
a real one. The group date is pinned against group_cap.read itself.
"""
import ast
import copy
import inspect
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import data, fill_session, group_cap, listing_age, market_trend, young_listing
from stock_analyzer import util
from stock_analyzer.constants import (
    CORR_MIN_OBS_TRUSTED,
    HELD_STOP_MIN_BARS,
    TECHNICAL_MIN_BARS,
)

pytestmark = pytest.mark.fast

_ROOT = Path(__file__).resolve().parent.parent
D0 = date(2026, 12, 16)                     # a young name's first close (MLK 2027-01-18 falls after)
TK = "NEW"

AUTO = {"ticker": TK, "missing": ["Technical"], "t_bars": 30, "stop_state": "auto",
        "manual_stop": None, "stop_reason": None}
MANUAL = {"ticker": TK, "missing": ["Technical"], "t_bars": 30, "stop_state": "manual",
          "manual_stop": 123.45, "stop_reason": "short_history"}
NONE_SHORT = {"ticker": TK, "missing": ["Technical"], "t_bars": 10, "stop_state": "none",
              "manual_stop": None, "stop_reason": "short_history"}
NONE_OTHER = {"ticker": TK, "missing": ["Technical"], "t_bars": 30, "stop_state": "none",
              "manual_stop": None, "stop_reason": "other"}
ENTRIES = {"auto": AUTO, "manual": MANUAL, "none_short": NONE_SHORT, "none_other": NONE_OTHER}


# ── synthetic data ────────────────────────────────────────────────────────────
def _sessions(start, end):
    out, d = [], start
    while d <= end:
        if fill_session.is_session(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def _n_sessions(start, n):
    out, d = [], fill_session.session_on_or_after(start)
    while len(out) < n:
        out.append(d)
        d = fill_session.next_session(d)
    return out


def _frame(days, *, tz=None, seed=1):
    rng = np.random.default_rng(seed)
    close = 100.0 * np.cumprod(1.0 + rng.normal(0.0, 0.01, len(days)))
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in days])
    if tz:
        idx = (idx + pd.Timedelta(hours=16)).tz_localize(tz)
    return pd.DataFrame({"Close": close}, index=idx)


def _bundle(days, *, t_bars=None, asset="stock", fund=True, val=True, etf_avail=True, tz=None):
    return {"df": _frame(days, tz=tz), "t_bars": len(days) if t_bars is None else t_bars,
            "asset_type": asset, "t_available": False,
            "fundamentals_available": fund, "val_available": val, "etf_available": etf_avail}


def _young(n, **kw):
    """A bundle with n closes from D0, and the session after its last close as `today`."""
    days = _n_sessions(D0, n)
    return _bundle(days, **kw), fill_session.next_session(days[-1])


def _decide(bundle, today, *, held=False, stop_entry=None, surface="analysis"):
    return young_listing.decide(TK, bundle, held=held, stop_entry=stop_entry, today=today,
                                surface=surface)


def _fmt(d):
    return market_trend.fmt_session(d)


def _text(bundle, today, **kw):
    held = kw.get("held", False)
    return young_listing.text(_decide(bundle, today, **kw), TK, held=held)


# ── 3. branches ───────────────────────────────────────────────────────────────
def test_49_bars_is_decided_and_50_is_not_applicable():
    b, today = _young(TECHNICAL_MIN_BARS - 1)
    assert _decide(b, today)["state"] == "decided"
    b50 = dict(b, t_bars=TECHNICAL_MIN_BARS)
    d = _decide(b50, today)
    assert d["state"] == "not_applicable"
    assert young_listing.text(d, TK) == []


def test_a_flat_quote_with_long_history_is_not_applicable():
    b, today = _young(TECHNICAL_MIN_BARS + 10)
    d = _decide(b, today)
    assert d["state"] == "not_applicable"
    assert young_listing.text(d, TK) == []


def test_a_bundle_that_is_not_withheld_on_technical_is_not_applicable():
    b, today = _young(30)
    b["t_available"] = True
    assert _decide(b, today)["state"] == "not_applicable"


def test_technical_only_withhold_names_the_verdict_date():
    b, today = _young(30)
    d = _decide(b, today)
    vf = listing_age.dates(D0)["verdict_from"]
    assert d["withheld_split"] == (True, False)
    assert _text(b, today)[0] == f"Not a buy: its verdict is withheld until about {_fmt(vf)}."
    assert _text(b, today, held=True, stop_entry=AUTO)[0] == (
        f"No add today: its verdict is withheld until about {_fmt(vf)}.")


def test_other_pillars_missing_names_them_and_gives_no_verdict_date():
    vf = listing_age.dates(D0)["verdict_from"]
    b, today = _young(30, fund=False)
    lines = _text(b, today)
    assert _decide(b, today)["withheld_split"] == (True, True)
    assert lines[0] == "Not a buy: its verdict is withheld."
    assert lines[1] == (f"Its technical trend is measured from about {_fmt(vf)}; "
                        "its verdict also needs Business Quality.")
    b2, today2 = _young(30, fund=False, val=False)
    assert _text(b2, today2)[1].endswith("its verdict also needs Business Quality and Valuation.")
    held = _text(b, today, held=True, stop_entry=AUTO)
    assert held[0] == "No add today: its verdict is withheld."


def test_etf_with_expense_ratio_missing_names_the_expense_ratio():
    b, today = _young(30, asset="etf", etf_avail=False)
    lines = _text(b, today)
    assert lines[0] == "Not a buy: its verdict is withheld."
    assert lines[1].endswith("its verdict also needs Expense ratio.")


def test_etf_with_expense_ratio_known_is_technical_only():
    b, today = _young(30, asset="etf", etf_avail=True)
    assert _decide(b, today)["withheld_split"] == (True, False)
    assert "withheld until about" in _text(b, today)[0]


def test_watchlist_etf_gets_the_history_too_short_opening_and_no_verdict_date():
    b, today = _young(30, asset="etf", etf_avail=False)
    lines = _text(b, today, surface="watchlist")
    assert lines[0] == ("Not a buy: the Watchlist gives funds no verdict, and its price history "
                        "is too short for the group, stop and trend checks "
                        f"(30 of {TECHNICAL_MIN_BARS} sessions).")
    assert "withheld" not in lines[0]
    held = _text(b, today, surface="watchlist", held=True, stop_entry=AUTO)
    assert held[0].startswith("No add today: the Watchlist gives funds no verdict")
    assert not any("also needs" in x for x in lines)
    # other surfaces and a stock on the watchlist keep the verdict wording
    assert "withheld" in _text(b, today, surface="analysis")[0]
    bs, ts = _young(30)
    assert "withheld until about" in _text(bs, ts, surface="watchlist")[0]


def test_group_line_present_at_19_returns_absent_at_20():
    need = CORR_MIN_OBS_TRUSTED
    b19, t19 = _young(need)                    # `need` closes = need - 1 returns before today
    d19 = _decide(b19, t19)
    assert d19["r_before_today"] == need - 1
    gf = listing_age.dates(D0)["group_from"]
    expect = (f"If bought now, it would put every other app buy and add on no decision until "
              f"about {_fmt(gf)}: the correlated-group check can't measure it yet "
              f"({need - 1} of {need} daily returns). After that it counts in the group cap "
              "like any holding.")
    assert expect in young_listing.text(d19, TK)
    b20, t20 = _young(need + 1)
    d20 = _decide(b20, t20)
    assert d20["r_before_today"] == need
    assert not any("app buy and add" in x for x in young_listing.text(d20, TK))


def test_group_line_held_form_is_present_tense():
    need = CORR_MIN_OBS_TRUSTED
    b, today = _young(need)
    gf = listing_age.dates(D0)["group_from"]
    lines = _text(b, today, held=True, stop_entry=AUTO)
    assert (f"{TK} keeps every other app buy and add on no decision until about {_fmt(gf)}: the "
            f"correlated-group check can't measure it yet ({need - 1} of {need} daily "
            "returns).") in lines


def test_not_held_stop_line_only_below_the_held_stop_floor():
    b, today = _young(HELD_STOP_MIN_BARS - 1)
    sf = listing_age.dates(D0)["stop_from"]
    expect = (f"If bought now, it would have no automatic stop until about {_fmt(sf)}; until "
              "then only concentration limits would protect it.")
    assert expect in _text(b, today)
    b2, t2 = _young(HELD_STOP_MIN_BARS)
    assert not any("automatic stop" in x for x in _text(b2, t2))


def test_not_held_block_shape_golden():
    b, today = _young(HELD_STOP_MIN_BARS - 1)
    dd = listing_age.dates(D0)
    assert _text(b, today) == [
        f"Not a buy: its verdict is withheld until about {_fmt(dd['verdict_from'])}.",
        "If you buy it anyway:",
        f"If bought now, it would put every other app buy and add on no decision until about "
        f"{_fmt(dd['group_from'])}: the correlated-group check can't measure it yet "
        f"({HELD_STOP_MIN_BARS - 2} of {CORR_MIN_OBS_TRUSTED} daily returns). After that it "
        "counts in the group cap like any holding.",
        f"If bought now, it would have no automatic stop until about {_fmt(dd['stop_from'])}; "
        "until then only concentration limits would protect it.",
        f"The trend-break exit can't assess it until about {_fmt(dd['trend_from'])}.",
    ]


def test_held_block_has_no_if_you_buy_header_and_a_trend_line():
    b, today = _young(30)
    lines = _text(b, today, held=True, stop_entry=AUTO)
    assert "If you buy it anyway:" not in lines
    assert lines[-1].startswith("The trend-break exit can't assess it until about ")
    assert "Only its stop and concentration limits protect it." in lines


def test_decision_carries_what_text_reads():
    b, today = _young(30)
    d = _decide(b, today, held=True, stop_entry=AUTO)
    for key in ("state", "reason", "ticker", "held", "surface", "asset_type", "bars",
                "r_before_today", "dates", "withheld_split", "missing_pillars",
                "completed_bars", "shown"):
        assert key in d
    assert d["bars"] == 30 and d["held"] is True and d["surface"] == "analysis"
    assert d["asset_type"] == "stock" and d["missing_pillars"] == ["Technical"]
    assert d["dates"] == listing_age.dates(D0)
    assert d["completed_bars"] == 30 and d["r_before_today"] == 29
    assert d["shown"] == {k: d["dates"][k] for k in
                          ("group_from", "stop_from", "verdict_from", "trend_from")}   # no gap


# ── 4. the group date, through group_cap's own calendar ──────────────────────
PEER_START = date(2026, 6, 1)
END_STEP = date(2027, 1, 21)


def _peer_days(drop=()):
    return [d for d in _sessions(PEER_START, END_STEP) if d not in drop]


def _book(drop_aaa=(), drop_new=()):
    new_days = [d for d in _sessions(D0, END_STEP) if d not in drop_new]
    held = {
        TK: {"df": _frame(new_days, seed=11)},
        "AAA": {"df": _frame(_peer_days(drop_aaa), seed=12)},
        "BBB": {"df": _frame(_peer_days(), seed=13)},
    }
    weights = {TK: 5.0, "AAA": 30.0, "BBB": 30.0}
    return held, weights, held[TK]["df"]


def _read(held, weights, today):
    return group_cap.read(held, list(held), weights, today)


def _unmeasured(res):
    assert res["state"] == "ok", res
    return {u["ticker"] for u in res["unmeasured"]}


def _days(start, end):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def test_group_from_is_the_first_session_group_cap_measures_the_name():
    held, weights, frame = _book()
    gf = listing_age.dates(D0)["group_from"]
    assert gf == date(2027, 1, 19)
    measured_sessions = []
    for today in _days(date(2027, 1, 14), date(2027, 1, 20)):
        res = _read(held, weights, today)
        un = TK in _unmeasured(res)
        bundle = {"df": frame, "t_bars": 40, "asset_type": "stock", "t_available": False,
                  "fundamentals_available": True, "val_available": True}
        lines = young_listing.text(_decide(bundle, today), TK)
        # the group line and group_cap agree on every visit day, weekend and holiday included
        assert any("app buy and add" in x for x in lines) == un, today
        if fill_session.is_session(today) and not un:
            measured_sessions.append(today)
    assert measured_sessions[0] == gf


def test_non_session_visits_before_group_from_read_like_the_next_session():
    held, weights, _ = _book()
    tue = _unmeasured(_read(held, weights, date(2027, 1, 19)))
    for today in (date(2027, 1, 16), date(2027, 1, 17), date(2027, 1, 18)):   # Sat, Sun, MLK
        assert _unmeasured(_read(held, weights, today)) == tue


def test_thin_edge_on_group_from_then_ok_one_session_later():
    held, weights, _ = _book(drop_aaa=(date(2026, 12, 30),))   # one interior bar missing in a peer
    gf = listing_age.dates(D0)["group_from"]
    on = _read(held, weights, gf)
    assert on["state"] == "unread"
    assert "shared daily return" in on["reason"]
    nxt = _read(held, weights, fill_session.next_session(gf))
    assert nxt["state"] == "ok"
    assert TK not in _unmeasured(nxt)
    before = _read(held, weights, date(2027, 1, 15))           # still young: left out, read ok
    assert TK in _unmeasured(before)


# ── 6. protection parity with util.score_withheld_banner_text ────────────────
def _stop_line(lines):
    return next(x for x in lines if "protect it" in x)


def _same_words(clause, util_text):
    """The clause, lead capitalisation and its final period aside, is a sentence of util's."""
    u = util_text.replace("\\$", "")
    body = clause.rstrip(".")
    return body in u or (body[0].lower() + body[1:]) in u


@pytest.mark.parametrize("name", list(ENTRIES))
def test_protection_clause_equals_the_util_sentence(name):
    entry = ENTRIES[name]
    b, today = _young(entry["t_bars"])
    clause = _stop_line(_text(b, today, held=True, stop_entry=entry))
    banner = util.score_withheld_banner_text([entry])
    assert _same_words(clause, banner), (clause, banner)
    if name == "manual":
        assert "(123.45)" in clause and "\\$" not in clause
    if name == "none_short":
        assert f"No stop can be built yet ({HELD_STOP_MIN_BARS} sessions needed)" in clause
    if name == "none_other":
        assert "No stop could be built for it" in clause


def test_manual_clause_without_a_readable_price_names_no_price():
    entry = dict(MANUAL, manual_stop=None)
    b, today = _young(30)
    clause = _stop_line(_text(b, today, held=True, stop_entry=entry))
    assert clause == "Only your manual stop and concentration limits protect it."
    assert _same_words(clause, util.score_withheld_banner_text([entry]))


@pytest.mark.parametrize("bad", [None, "", "weird", 3, "AUTO"])
def test_an_entry_without_a_known_stop_state_is_unread(bad):
    entry = {k: v for k, v in AUTO.items() if k != "stop_state"}
    if bad is not None:
        entry["stop_state"] = bad
    b, today = _young(30)
    lines = _text(b, today, held=True, stop_entry=entry)
    assert "No decision on its stop on this page: 🏠 Home's Act Today states it." in lines
    assert not any("protect it" in x for x in lines)


# ── 7. text checks across every branch ───────────────────────────────────────
def _all_texts():
    out = []
    for n in (10, HELD_STOP_MIN_BARS - 1, HELD_STOP_MIN_BARS, CORR_MIN_OBS_TRUSTED,
              CORR_MIN_OBS_TRUSTED + 1, TECHNICAL_MIN_BARS - 1):
        for kw in ({}, {"fund": False}, {"fund": False, "val": False},
                   {"asset": "etf", "etf_avail": False}, {"asset": "etf"}):
            for surface in ("analysis", "research", "watchlist"):
                b, today = _young(n, **kw)
                out.append(_text(b, today, surface=surface))
                for entry in (None, *ENTRIES.values()):
                    out.append(_text(b, today, held=True, stop_entry=entry, surface=surface))
    b, today = _young(30)
    out.append(young_listing.text(None, TK))
    out.append(young_listing.text(None, TK, held=True))
    old = dict(b, df=None, history=None)
    out.append(_text(old, today))                                       # no prices
    behind = _n_sessions(D0, 30)
    out.append(_text(_bundle(behind), fill_session.next_session(
        fill_session.next_session(behind[-1]))))                        # behind
    return out


def test_every_text_is_plain_and_advice_free():
    banned_words = ("consider", "verify", "awareness", "earliest", "sell", "trim")
    for lines in _all_texts():
        for line in lines:
            assert isinstance(line, str)
            for ch in ("$", "**", "<", ">", "%", "`", "#"):
                assert ch not in line, (ch, line)
            assert not re.search(r"\d\s+shares?\b", line), line
            low = line.lower()
            for w in banned_words:
                assert w not in low, (w, line)
            assert not re.search(r"add at most|add more|add up to", low), line
            assert not re.match(r"Add ", line), line
            assert "if you buy it" not in low or line == "If you buy it anyway:"


def test_every_decided_list_opens_with_the_decision():
    seen = 0
    for lines in _all_texts():
        if not lines:
            continue
        first = lines[0]
        if first.startswith("No decision"):
            continue
        assert first.startswith(("Not a buy", "No add today")), first
        seen += 1
    assert seen > 50


def test_no_constant_value_is_typed_as_a_literal():
    banned = {10, 15, 20, 35, 50}
    for name in ("young_listing.py", "listing_age.py"):
        tree = ast.parse((_ROOT / "stock_analyzer" / name).read_text(encoding="utf-8"))
        bad = [n.value for n in ast.walk(tree)
               if isinstance(n, ast.Constant) and not isinstance(n.value, bool)
               and isinstance(n.value, (int, float)) and n.value in banned]
        assert bad == [], (name, bad)


def test_modules_read_no_clock_and_no_streamlit():
    for name in ("young_listing.py", "listing_age.py"):
        src = (_ROOT / "stock_analyzer" / name).read_text(encoding="utf-8")
        for needle in ("date.today", "utcnow", "datetime.now", "unsafe_allow_html"):
            assert needle not in src, (name, needle)
        imported = set()
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
            elif isinstance(node, ast.Import):
                imported.update(a.name for a in node.names)
        assert not any(m.split(".")[0] in ("streamlit", "requests", "yfinance") for m in imported)
        assert "stock_analyzer.db" not in imported, name
        assert not re.search(r"\.get\([^)]*\)\s+or\s+[\[{]", src), name


# ── 8. time-context matrix ───────────────────────────────────────────────────
def test_weekend_holiday_and_next_session_visits_give_one_decision():
    days = _n_sessions(D0, 30)
    last = days[-1]                                  # Fri 2027-01-29? compute from the calendar
    b = _bundle(days)
    nxt = fill_session.next_session(last)
    visits = [nxt]
    d = last + timedelta(days=1)
    while d < nxt:
        visits.append(d)                             # every weekend / holiday day in between
        d += timedelta(days=1)
    base = _decide(b, nxt)
    assert base["state"] == "decided"
    for v in visits:
        assert _decide(b, v) == base, v
        assert young_listing.text(_decide(b, v), TK) == young_listing.text(base, TK)


def test_the_mlk_holiday_and_the_weekend_before_it():
    days = _sessions(date(2026, 12, 16), date(2027, 1, 15))     # last close Fri 2027-01-15
    assert days[-1] == date(2027, 1, 15) and date(2027, 1, 18) not in days
    b = _bundle(days, t_bars=len(days))
    out = [_decide(b, t) for t in (date(2027, 1, 16), date(2027, 1, 17), date(2027, 1, 18),
                                   date(2027, 1, 19))]
    assert all(o == out[0] for o in out)
    assert out[0]["state"] == "decided"


def test_the_dst_change_monday():
    days = _sessions(date(2027, 1, 26), date(2027, 3, 12))
    b = _bundle(days, t_bars=len(days))
    assert date(2027, 3, 14) not in days                       # the spring-forward Sunday
    out = [_decide(b, t) for t in (date(2027, 3, 13), date(2027, 3, 14), date(2027, 3, 15))]
    assert all(o == out[0] for o in out)
    assert out[0]["state"] == "decided"
    # an ET clock stamped across the change reduces to the same day
    aware = datetime(2027, 3, 15, 9, 45, tzinfo=timezone(timedelta(hours=-4)))
    assert _decide(b, aware) == out[0]


def test_a_partial_bar_dated_today_moves_no_date():
    days = _n_sessions(D0, 30)
    today = fill_session.next_session(days[-1])
    after_close = _bundle(days)                                  # no bar for today yet
    intraday = _bundle(days, t_bars=len(days) + 1)             # bundle_loader counts today's bar
    extra = pd.DataFrame({"Close": [101.0]}, index=pd.DatetimeIndex([pd.Timestamp(today)])
                         + pd.Timedelta(hours=10, minutes=30))
    intraday["df"] = pd.concat([intraday["df"], extra])
    done = _bundle(days, t_bars=len(days) + 1)
    done["df"] = pd.concat([done["df"], extra.rename(index=lambda t: t.normalize())])
    a = _decide(after_close, today)
    for other in (intraday, done):
        o = _decide(other, today)
        assert o["r_before_today"] == a["r_before_today"]
        assert o["dates"] == a["dates"] and o["state"] == a["state"]
        assert young_listing.text(o, TK) == young_listing.text(a, TK)


def test_a_tz_aware_et_index_gives_the_same_d0_as_a_naive_one():
    days = _sessions(date(2027, 3, 12), date(2027, 3, 16))
    assert days[0] == date(2027, 3, 12)
    naive = _bundle(days)
    aware = _bundle(days, tz="America/New_York")
    assert aware["df"].index.tz is not None
    today = date(2027, 3, 17)
    dn, da = _decide(naive, today), _decide(aware, today)
    assert dn["dates"]["d0"] == da["dates"]["d0"] == date(2027, 3, 12)
    assert dn == da


def test_decide_has_no_trade_date_parameter():
    params = set(inspect.signature(young_listing.decide).parameters)
    assert params == {"ticker", "bundle", "held", "stop_entry", "today", "surface"}
    assert not any("trade" in p or "bought" in p for p in params)


def test_a_frame_two_sessions_behind_is_no_decision_prices_behind():
    days = _n_sessions(D0, 30)
    last = days[-1]
    today = fill_session.next_session(fill_session.next_session(last))
    d = _decide(_bundle(days), today)
    assert d["state"] == "no_decision"
    assert d["reason"] == f"its prices are behind (last bar {_fmt(last)})"
    assert young_listing.text(d, TK) == [
        f"No decision on what buying {TK} would put on hold: its prices are behind "
        f"(last bar {_fmt(last)})."]
    held = young_listing.text(_decide(_bundle(days), today, held=True), TK, held=True)
    assert held == [f"No decision on what {TK} puts on hold: its prices are behind "
                    f"(last bar {_fmt(last)})."]
    # one session behind is still current: the frame ends the session before today
    assert _decide(_bundle(days), fill_session.next_session(last))["state"] == "decided"


def test_no_price_history_is_no_decision():
    b = {"df": None, "history": None, "t_bars": 10, "asset_type": "stock", "t_available": False,
         "fundamentals_available": True, "val_available": True}
    d = _decide(b, date(2026, 12, 29))
    assert d["state"] == "no_decision" and d["reason"] == "no price history could be read"
    assert young_listing.text(d, TK) == [
        f"No decision on what buying {TK} would put on hold: no price history could be read."]


def test_dates_past_the_market_calendar_are_no_decision():
    days = _sessions(date(2028, 12, 20), date(2028, 12, 28))
    b = _bundle(days, t_bars=len(days))
    d = _decide(b, date(2028, 12, 29))
    assert d["state"] == "no_decision"
    assert d["reason"] == "its dates run past the market calendar"


# ── 9. stop_entry_for ────────────────────────────────────────────────────────
def _port(entries):
    df = pd.DataFrame({"Ticker": [TK]})
    if entries is not ...:
        df.attrs["score_withheld"] = entries
    return df


GOOD = dict(from_home_build=True, book_ready=True, manual_stops_read=True)


def test_stop_entry_for_returns_the_entry_unchanged():
    other = {"ticker": "ZZZ", "stop_state": "auto"}
    got = young_listing.stop_entry_for(_port([other, MANUAL]), TK, **GOOD)
    assert got is MANUAL
    assert young_listing.stop_entry_for(_port([MANUAL]), "new", **GOOD) is MANUAL   # any case


@pytest.mark.parametrize("name, port, kw", [
    ("book not ready", _port([AUTO]), dict(GOOD, book_ready=False)),
    ("book_ready not strictly True", _port([AUTO]), dict(GOOD, book_ready=1)),
    ("not Home's build", _port([AUTO]), dict(GOOD, from_home_build=False)),
    ("attr missing", _port(...), GOOD),
    ("attr not a list", _port((AUTO,)), GOOD),
    ("attr None", _port(None), GOOD),
    ("no entry for the ticker", _port([{"ticker": "ZZZ", "stop_state": "auto"}]), GOOD),
    ("manual stops unread", _port([AUTO]), dict(GOOD, manual_stops_read=False)),
    ("manual stops unread (None)", _port([AUTO]), dict(GOOD, manual_stops_read=None)),
    ("no frame", None, GOOD),
])
def test_stop_entry_for_unread_cases_are_none_and_text_says_no_decision(name, port, kw):
    assert young_listing.stop_entry_for(port, TK, **kw) is None, name
    b, today = _young(30)
    lines = _text(b, today, held=True, stop_entry=None)
    assert "No decision on its stop on this page: 🏠 Home's Act Today states it." in lines
    assert not any("No stop could be built" in x for x in lines)


def test_stop_entry_for_never_raises_on_odd_entries():
    port = _port([None, 5, "x", {"ticker": None}, {"stop_state": "auto"}])
    assert young_listing.stop_entry_for(port, TK, **GOOD) is None
    assert young_listing.stop_entry_for(object(), TK, **GOOD) is None


def test_stop_entry_is_ignored_for_a_name_not_held():
    b, today = _young(30)
    assert _text(b, today, held=False, stop_entry=MANUAL) == _text(b, today, held=False)


# ── 10. purity ───────────────────────────────────────────────────────────────
def test_decide_and_text_do_not_mutate_their_inputs():
    b, today = _young(30)
    entry = copy.deepcopy(MANUAL)
    b_before, e_before = copy.deepcopy(b), copy.deepcopy(entry)
    d = _decide(b, today, held=True, stop_entry=entry)
    d_before = copy.deepcopy(d)
    young_listing.text(d, TK, held=True)
    assert entry == e_before
    assert d == d_before
    assert set(b) == set(b_before)
    pd.testing.assert_frame_equal(b["df"], b_before["df"])
    assert {k: v for k, v in b.items() if k != "df"} == {k: v for k, v in b_before.items()
                                                         if k != "df"}
    port = _port([entry])
    young_listing.stop_entry_for(port, TK, **GOOD)
    assert port.attrs["score_withheld"] == [e_before]


class _Boom(dict):
    def get(self, *a, **k):
        raise RuntimeError("boom")


def test_a_raising_bundle_gives_none_and_the_couldnt_run_line():
    b, today = _young(30)
    boom = _Boom(b)
    assert _decide(boom, today) is None
    assert young_listing.decide(TK, None, held=False, stop_entry=None, today=today,
                                surface="analysis") is None
    assert young_listing.text(None, TK) == [
        f"No decision on what buying {TK} would put on hold: the check couldn't run."]
    assert young_listing.text(None, TK, held=True) == [
        f"No decision on what {TK} puts on hold: the check couldn't run."]
    assert young_listing.text({"state": "decided"}, TK)       # a broken decision still says something


# ── parity with the modules this one mirrors ─────────────────────────────────
def test_closes_of_mirrors_group_caps():
    frame = _frame(_n_sessions(D0, 25))
    hist = _frame(_n_sessions(D0, 22), seed=3)
    cases = [{"df": frame}, {"history": hist}, {"df": frame, "history": hist},
             {"df": None, "history": hist}, {"df": None}, {}, None, "x", {"df": pd.DataFrame()}]
    for c in cases:
        mine, theirs = young_listing._closes_of(c), group_cap._closes_of(c)
        if theirs is None:
            assert mine is None
        else:
            pd.testing.assert_series_equal(mine, theirs)


def test_the_date_label_is_market_trends():
    for d in (date(2026, 11, 20), date(2027, 1, 5), date(2027, 3, 15), date(2026, 12, 31)):
        assert fill_session.date_label(d) == market_trend.fmt_session(d)


def test_previous_session_matches_the_repos_other_calendar():
    for d in _days(date(2026, 12, 1), date(2027, 3, 31)):
        assert young_listing._previous_session(d) == data.previous_trading_day(d), d


# ── completed bars: the stop line counts closes before today (review fold) ───
def _stop_present(lines):
    return any("no automatic stop" in x for x in lines)


@pytest.mark.parametrize("intraday", [True, False])
def test_stop_line_counts_completed_bars_not_the_bar_dated_today(intraday):
    days = _n_sessions(D0, HELD_STOP_MIN_BARS - 1)           # 14 completed bars
    today = fill_session.next_session(days[-1])
    b = _bundle(days, t_bars=HELD_STOP_MIN_BARS)             # the loader counts today's bar: 15
    stamp = pd.Timestamp(today) + (pd.Timedelta(hours=10, minutes=30) if intraday
                                   else pd.Timedelta(0))
    extra = pd.DataFrame({"Close": [101.0]}, index=pd.DatetimeIndex([stamp]))
    b["df"] = pd.concat([b["df"], extra])
    d = _decide(b, today)
    assert d["completed_bars"] == HELD_STOP_MIN_BARS - 1
    assert d["bars"] == HELD_STOP_MIN_BARS
    lines = young_listing.text(d, TK)
    assert _stop_present(lines)
    sf = listing_age.dates(D0)["stop_from"]
    assert (f"If bought now, it would have no automatic stop until about {_fmt(sf)}; until "
            "then only concentration limits would protect it.") in lines
    assert d["shown"]["stop_from"] == sf


def test_stop_line_absent_once_the_completed_bars_reach_the_floor():
    b, today = _young(HELD_STOP_MIN_BARS)
    assert _decide(b, today)["completed_bars"] == HELD_STOP_MIN_BARS
    assert not _stop_present(_text(b, today))


# ── a gap in the history never prints a date that is already past (review fold) ──
def _gap_case(last_offset, gap_at, t_bars):
    """closes on the d0 session through d0 + last_offset, one interior session (the
    `gap_at`-th) missing; `today` is the session after the last close."""
    days = _n_sessions(D0, last_offset + 1)
    days.pop(gap_at)
    b = _bundle(days, t_bars=t_bars)
    return b, fill_session.next_session(days[-1]), days


def test_group_date_after_a_gap_is_in_the_future_and_matches_group_cap():
    need = CORR_MIN_OBS_TRUSTED
    d0_based = listing_age.dates(D0)["group_from"]
    # closes d0 .. d0 + need (one missing): `today` is the d0-based group_from, r is still need - 1
    b, today, days = _gap_case(need, 3, 40)
    assert today == d0_based
    d = _decide(b, today)
    assert d["r_before_today"] == need - 1
    shown = d["shown"]["group_from"]
    assert shown > today
    assert shown == fill_session.next_session(today)         # one more return, seen next session
    lines = young_listing.text(d, TK)
    assert any(f"until about {_fmt(shown)}" in x and "app buy and add" in x for x in lines)
    # group_cap's own read: still unmeasured on `today`, measured on the printed date
    held, weights, frame = _book(drop_new=(_sessions(D0, END_STEP)[3],))
    assert TK in _unmeasured(_read(held, weights, today))
    assert TK not in _unmeasured(_read(held, weights, shown))


def test_stop_date_after_a_gap_is_in_the_future():
    b, today, days = _gap_case(HELD_STOP_MIN_BARS - 1, 3, HELD_STOP_MIN_BARS - 1)
    assert today == listing_age.dates(D0)["stop_from"]       # the d0-based date is today
    d = _decide(b, today)
    assert d["completed_bars"] == HELD_STOP_MIN_BARS - 1
    assert d["shown"]["stop_from"] > today
    assert d["shown"]["stop_from"] == fill_session.next_session(today)


def test_verdict_and_trend_dates_after_a_gap_are_in_the_future():
    b, today, days = _gap_case(TECHNICAL_MIN_BARS - 2, 3, TECHNICAL_MIN_BARS - 2)
    dd = listing_age.dates(D0)
    assert today == dd["verdict_from"]
    d = _decide(b, today)
    assert d["state"] == "decided"
    assert d["shown"]["verdict_from"] > today and d["shown"]["trend_from"] > today
    lines = young_listing.text(d, TK)
    assert lines[0] == f"Not a buy: its verdict is withheld until about {_fmt(d['shown']['verdict_from'])}."
    assert lines[-1] == ("The trend-break exit can't assess it until about "
                         f"{_fmt(d['shown']['trend_from'])}.")


def test_a_printed_date_never_runs_ahead_of_the_d0_based_one():
    b, today = _young(30)                                    # no gap: both agree
    d = _decide(b, today)
    for key in ("group_from", "stop_from", "verdict_from", "trend_from"):
        assert d["shown"][key] == d["dates"][key]


def test_trend_line_uses_the_trend_constant(monkeypatch):
    monkeypatch.setattr(listing_age, "DETERIORATION_TREND_MA", 30)
    monkeypatch.setattr(young_listing, "DETERIORATION_TREND_MA", 30)
    b, today = _young(20)
    d = _decide(b, today)
    lines = young_listing.text(d, TK)
    assert d["dates"]["trend_from"] != d["dates"]["verdict_from"]
    assert lines[-1] == ("The trend-break exit can't assess it until about "
                         f"{_fmt(d['dates']['trend_from'])}.")
    assert f"until about {_fmt(d['dates']['verdict_from'])}." in lines[0]

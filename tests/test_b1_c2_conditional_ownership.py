"""B1 C2 (docs/plans/b1-conditional-exit.md): ownership. A "watch the close" stop (a breach below
the stop only on today's live price, the last completed close above it) sells nothing today, so a
same-name definite sell (deterioration EXIT, Sell, deterioration TRIM) owns the card and the
stop's watch-the-close sentence rides on it as one line (`conditional_exit.fold`), in BOTH the
Brief (`daily_briefing._act_today`) and the 08:00 email engine
(`headless_alert_engine.compute_protective_alerts`). Every other timing keeps today's behaviour
(the stop owns). The cover map (act_sell_cover / risk_off_pool / ...) is C3a and not touched here.

Mon 2026-12-07 is a trading day (previous trading day Fri 12-04); Mon 2027-03-15 is the Monday
after the spring DST change (previous trading day Fri 2027-03-12)."""
import pathlib
import re
from datetime import date, datetime
from unittest.mock import patch

import pandas as pd
import pytest

import stock_analyzer.daily_briefing as db
from stock_analyzer import conditional_exit as ce
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import risk_off_pool
from stock_analyzer import stop_breach_timing as sbtm
from stock_analyzer.market_time import ET
from tests.conftest import find_item, make_port_df

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 7)
FRI = "2026-12-04"


def _at(y, m, d, hh, mm=0):
    return ET.localize(datetime(y, m, d, hh, mm))


MON_10 = _at(2026, 12, 7, 10, 30)       # in session
MON_PRE = _at(2026, 12, 7, 8, 0)        # before the open
MON_1601 = _at(2026, 12, 7, 16, 1)      # just after the close
SAT = _at(2026, 12, 12, 10, 30)         # a weekend
XMAS = _at(2026, 12, 25, 10, 30)        # a Friday market holiday
DST_MON = _at(2027, 3, 15, 10, 30)      # the Monday after the spring-forward Sunday


def _det(tier, t="AAA", shares=100):
    return {"tier": tier, "ticker": t, "shares": shares, "dd_from_peak_pct": 22.0,
            "peak": 130.0, "trend_ma": 50, "below_ma_count": 3, "rel_strength": -4.0,
            "trim_floor": 10.0, "exit_floor": 20.0, "pnl_pct": -5.0, "weight_pct": 14.0,
            "price": 100.0, "dollar_risk": 10000.0, "peak_basis": "entry"}


def _port(last_close=105.0, *, ticker="AAA", signal="Hold", score=50.0,
          last_session=FRI, stop_since=None, sector="Tech", gap=-2.0, extra_rows=(), shares=2):
    rows = [{"ticker": ticker, "gap_to_stop": gap, "shares": shares, "stop": 100.0,
             "signal": signal, "score": score, "sector": sector}, *extra_rows]
    df = make_port_df(rows)
    df["Stop Last Close"] = last_close
    df["Stop Last Session"] = last_session
    if stop_since is not None:
        df["Stop Since"] = stop_since
    return df


def _act(df, now, det=(), today=TODAY):
    return db._act_today(df, [], [], [], [], today, deterioration=list(det), now_et=now)


def _cards(items, t="AAA"):
    return [i for i in items if str(i.get("ticker")).upper() == t
            and i.get("kind") not in ("risk", "premortem_triggered")]


def _kinds(items, t="AAA"):
    return [c["kind"] for c in _cards(items, t)]


# ── the conditional stop folds into the definite same-name sell ──────────────

def test_conditional_stop_plus_exit_gives_one_exit_card_carrying_the_rider():
    items = _act(_port(105.0), MON_10, [_det("EXIT")])
    cards = _cards(items)
    assert [c["kind"] for c in cards] == ["deterioration_exit"]
    c = cards[0]
    assert c["stop_watch"]["text"] and c["stop_watch"]["text"] in c["trigger"]
    assert c["stop_watch"]["breach_timing"]["when"] == sbtm.WATCH_CLOSE
    assert "only if" in c["stop_watch"]["text"]
    assert not any(i.get("kind") == "stop_breach" for i in items)


def test_conditional_stop_plus_sell_gives_one_sell_card_carrying_the_rider():
    # SellSignalEitherOr: the Sell is a sized trim (25% of 2 shares floors to 0, so the fixture
    # holds 100): it is the definite sale that owns the name beside a conditional stop
    items = _act(_port(105.0, signal="Sell", score=28.0, shares=100), MON_10)
    cards = _cards(items)
    assert [c["kind"] for c in cards] == ["sell_signal"]
    c = cards[0]
    assert c["trigger"].endswith(c["stop_watch"]["text"])
    assert not any(i.get("kind") == "stop_breach" for i in items)


def test_conditional_stop_plus_trim_gives_one_trim_card_carrying_the_rider():
    items = _act(_port(105.0), MON_10, [_det("TRIM")])
    cards = _cards(items)
    assert [c["kind"] for c in cards] == ["deterioration_trim"]
    assert cards[0]["stop_watch"]["text"] in cards[0]["trigger"]


def test_conditional_stop_plus_sell_plus_exit_tier_gives_the_exit_with_both_riders():
    items = _act(_port(105.0, signal="Sell", score=28.0), MON_10, [_det("EXIT")])
    cards = _cards(items)
    assert [c["kind"] for c in cards] == ["deterioration_exit"]
    c = cards[0]
    assert c["sell_also"]["signal"] == "Sell"
    assert "stop_watch" in c and c["stop_watch"]["text"] in c["trigger"]


def test_conditional_stop_plus_sell_plus_trim_tier_gives_the_sell_card():
    items = _act(_port(105.0, signal="Sell", score=28.0, shares=100), MON_10, [_det("TRIM")])
    assert _kinds(items) == ["sell_signal"]
    assert "stop_watch" in _cards(items)[0]


def test_conditional_stop_alone_keeps_its_own_card_unchanged():
    items = _act(_port(105.0), MON_10)
    cards = _cards(items)
    assert [c["kind"] for c in cards] == ["stop_breach"]
    assert cards[0]["action"] == "WATCH THE CLOSE — Below Stop Intraday"
    assert "stop_watch" not in cards[0]
    assert ce.is_conditional(cards[0])


def test_conditional_name_beside_a_definite_one_are_independent():
    extra = [{"ticker": "BBB", "gap_to_stop": -2.0, "shares": 2, "stop": 100.0}]
    df = _port(105.0, extra_rows=extra)
    df["Stop Last Close"] = [105.0, 95.0]     # AAA above the stop, BBB below it
    items = _act(df, MON_10, [_det("EXIT", "AAA"), _det("EXIT", "BBB")])
    assert _kinds(items, "AAA") == ["deterioration_exit"]
    assert "stop_watch" in _cards(items, "AAA")[0]
    assert _kinds(items, "BBB") == ["stop_breach"]
    assert "stop_watch" not in _cards(items, "BBB")[0]


# ── the Sell card's own trigger ──────────────────────────────────────────────

def test_sell_trigger_drops_the_held_stop_clause_on_a_conditional_name():
    # re-pinned (SellSignalEitherOr): the old "Confirm ...; if price is also below stop, exit fully."
    # trigger is gone; a conditional stop leaves the trigger as just the sell timing, and the stop's
    # own sentence (`stop_watch`) is appended by the fold
    items = _act(_port(105.0, signal="Sell", score=28.0, shares=100), MON_10)
    c = _cards(items)[0]
    assert c["kind"] == "sell_signal"
    assert "exit fully" not in c["trigger"] and "The rest stays under its held stop" not in c["trigger"]
    assert c["trigger"] == f"Sell before close. {c['stop_watch']['text']}"


def test_sell_trigger_keeps_the_held_stop_clause_on_a_normal_name():
    items = _act(_port(105.0, signal="Sell", score=28.0, gap=5.0, shares=100), MON_10)
    c = _cards(items)[0]
    assert c["kind"] == "sell_signal"
    assert c["trigger"] == ("Sell before close. The rest stays under its held stop: a close below "
                            "it is a full exit at the next open.")
    assert "stop_watch" not in c


# ── every other timing: the stop still owns ─────────────────────────────────

_SELL_NAME = dict(signal="Sell", score=28.0)


@pytest.mark.parametrize("now,label", [
    (MON_1601, "after the close"), (SAT, "a Saturday"), (XMAS, "a market holiday")])
@pytest.mark.parametrize("tier", [None, "EXIT", "TRIM"])
@pytest.mark.parametrize("sell", [False, True])
def test_closed_market_stop_owns_with_next_open(now, label, tier, sell):
    df = _port(105.0, **(_SELL_NAME if sell else {}))
    items = _act(df, now, [_det(tier)] if tier else [])
    assert _kinds(items) == ["stop_breach"], label
    c = _cards(items)[0]
    assert c["breach_timing"]["when"] == sbtm.NEXT_OPEN
    assert "stop_watch" not in c and not ce.is_conditional(c)


@pytest.mark.parametrize("tier", ["EXIT", "TRIM", None])
def test_pre_open_with_the_last_close_below_is_today_open_and_the_stop_owns(tier):
    items = _act(_port(95.0, **_SELL_NAME), MON_PRE, [_det(tier)] if tier else [])
    assert _kinds(items) == ["stop_breach"]
    assert _cards(items)[0]["breach_timing"]["when"] == sbtm.TODAY_OPEN


def test_pre_open_with_the_last_close_above_is_conditional_and_folds():
    items = _act(_port(105.0), MON_PRE, [_det("EXIT")])
    assert _kinds(items) == ["deterioration_exit"]
    assert _cards(items)[0]["stop_watch"]["breach_timing"]["when"] == sbtm.WATCH_CLOSE


def test_in_session_close_breach_is_sell_now_and_the_stop_owns():
    items = _act(_port(95.0, **_SELL_NAME), MON_10, [_det("EXIT")])
    assert _kinds(items) == ["stop_breach"]
    assert _cards(items)[0]["breach_timing"]["when"] == sbtm.SELL_NOW


@pytest.mark.parametrize("tier", ["EXIT", "TRIM", None])
def test_check_close_stale_last_session_the_stop_owns(tier):
    # the last readable session is older than the previous trading day -> UNKNOWN -> CHECK_CLOSE
    df = _port(105.0, last_session="2026-12-03", **_SELL_NAME)
    items = _act(df, MON_10, [_det(tier)] if tier else [])
    assert _kinds(items) == ["stop_breach"]
    assert _cards(items)[0]["breach_timing"]["when"] == sbtm.CHECK_CLOSE


@pytest.mark.parametrize("junk", [None, {}, {"when": "junk"}, "x", {"when": sbtm.NO_CLOCK}])
def test_junk_or_missing_timing_the_stop_owns(junk):
    with patch.object(db._stop_breach_timing, "decide_for_row", return_value=junk):
        items = _act(_port(105.0, **_SELL_NAME), MON_10, [_det("EXIT")])
    assert _kinds(items) == ["stop_breach"]
    assert "stop_watch" not in _cards(items)[0]


def test_a_port_df_without_the_stop_columns_is_never_conditional():
    df = make_port_df([{"ticker": "AAA", "gap_to_stop": -2.0, "shares": 2, "stop": 100.0}])
    items = _act(df, MON_10, [_det("EXIT")])
    assert _kinds(items) == ["stop_breach"]


def test_dst_change_monday_at_1030_edt_is_conditional_and_folds():
    df = _port(105.0, last_session="2027-03-12")
    items = _act(df, DST_MON, [_det("EXIT")], today=date(2027, 3, 15))
    assert _kinds(items) == ["deterioration_exit"]
    w = _cards(items)[0]["stop_watch"]["breach_timing"]
    assert w["when"] == sbtm.WATCH_CLOSE and w["next_session"] == date(2027, 3, 16)


def test_dst_change_monday_after_the_close_the_stop_owns():
    df = _port(105.0, last_session="2027-03-12")
    items = _act(df, _at(2027, 3, 15, 16, 1), [_det("EXIT")], today=date(2027, 3, 15))
    assert _kinds(items) == ["stop_breach"]


def test_a_position_bought_today_below_its_stop_is_conditional_and_folds_into_exit():
    # a stop that stood at no completed close (bought today) reads INTRADAY, even with a "close" below
    df = _port(95.0, stop_since=TODAY.isoformat())
    items = _act(df, MON_10, [_det("EXIT")])
    assert _kinds(items) == ["deterioration_exit"]
    w = _cards(items)[0]["stop_watch"]["breach_timing"]
    assert w["when"] == sbtm.WATCH_CLOSE and w["cause"] == sbtm.INTRADAY


def test_an_etf_holding_folds_the_same_way():
    df = _port(105.0, ticker="QQQ", sector="ETF")
    items = _act(df, MON_10, [_det("EXIT", "QQQ")])
    assert _kinds(items, "QQQ") == ["deterioration_exit"]
    assert "stop_watch" in _cards(items, "QQQ")[0]


def test_lowercase_det_ticker_still_folds():
    items = _act(_port(105.0), MON_10, [_det("EXIT", "aaa")])
    assert not any(i.get("kind") == "stop_breach" for i in items)
    assert [i["kind"] for i in items if "stop_watch" in i] == ["deterioration_exit"]


# ── the exit_signals capture still reads a now-built EXIT card ───────────────

def test_exit_card_built_beside_a_conditional_stop_keeps_the_capture_keys():
    plain = _cards(_act(_port(105.0, gap=5.0), MON_10, [_det("EXIT")]))[0]
    folded = _cards(_act(_port(105.0), MON_10, [_det("EXIT")]))[0]
    assert folded["kind"] == "deterioration_exit"
    for k in ("ticker", "price", "dd_from_peak_pct", "pnl_pct", "below_ma_count",
              "rel_strength", "shares"):
        assert folded[k] == plain[k], k
    assert folded["shares"] == 100 and folded["price"] == 100.0


# ── the email engine: same owner, same rider ─────────────────────────────────

def _engine(df, now, det=()):
    ctx = {"ok": True, "errors": [], "port_df": df, "held_data": {}, "fragility": None,
           "spy_6mo": None, "spy_1y": None, "vix": None}
    seen = {}
    real = risk_off_pool.full_exit_names

    def _spy(alerts, det_):
        seen["alerts"] = [dict(a) for a in alerts]
        return real(alerts, det_)

    with patch("stock_analyzer.headless_alert_engine._build_context", return_value=ctx), \
         patch("stock_analyzer.headless_alert_engine.deterioration_signals",
               return_value=[dict(d) for d in det]), \
         patch("stock_analyzer.headless_alert_engine.db.load_broker_position_snapshot",
               return_value=None), \
         patch("stock_analyzer.exit_advisor.assess_risk_off_derisk", return_value=[]), \
         patch("stock_analyzer.headless_alert_engine._risk_off_pool.full_exit_names",
               side_effect=_spy):
        res = hae.compute_protective_alerts(TODAY, now_et=now)
    return res["alerts"], seen.get("alerts")


def _engine_df(last_close, **kw):
    df = _port(last_close, ticker="AAA", **kw)
    df["Shares Exact"] = 2.0
    return df


def _engine_cards(alerts, t="AAA"):
    return [a for a in alerts if a.get("ticker") == t and a.get("kind") != "risk_off_derisk"]


def test_engine_conditional_stop_plus_exit_emails_one_exit_alert_with_the_rider():
    alerts, seen = _engine(_engine_df(105.0), MON_10, [_det("EXIT")])
    cards = _engine_cards(alerts)
    assert [a["kind"] for a in cards] == ["deterioration_exit"]
    assert cards[0]["stop_watch"]["text"] in cards[0]["trigger"]
    assert not any(a.get("kind") == "stop_breach" for a in alerts)


def test_engine_fold_runs_before_the_risk_off_pool_reads_the_alerts():
    _, seen = _engine(_engine_df(105.0), MON_10, [_det("EXIT")])
    assert seen is not None
    assert not any(a.get("kind") == "stop_breach" for a in seen)
    assert [a["kind"] for a in seen if a.get("ticker") == "AAA"] == ["deterioration_exit"]


def test_engine_conditional_stop_alone_keeps_its_alert():
    alerts, seen = _engine(_engine_df(105.0), MON_10)
    assert [a["kind"] for a in _engine_cards(alerts)] == ["stop_breach"]
    assert "stop_watch" not in alerts[0]
    assert any(a.get("kind") == "stop_breach" for a in seen)


@pytest.mark.parametrize("now,last_close", [
    (MON_10, 95.0), (MON_PRE, 95.0), (MON_1601, 105.0), (SAT, 105.0), (XMAS, 105.0)])
def test_engine_definite_stop_still_owns_and_reduces_the_exit(now, last_close):
    alerts, _ = _engine(_engine_df(last_close), now, [_det("EXIT")])
    assert [a["kind"] for a in _engine_cards(alerts)] == ["stop_breach"]


def test_engine_check_close_and_junk_timing_the_stop_owns():
    alerts, _ = _engine(_engine_df(105.0, last_session="2026-12-03"), MON_10, [_det("EXIT")])
    assert [a["kind"] for a in _engine_cards(alerts)] == ["stop_breach"]
    with patch.object(hae._stop_breach_timing, "decide_for_row", return_value={"when": "junk"}):
        alerts, _ = _engine(_engine_df(105.0), MON_10, [_det("EXIT")])
    assert [a["kind"] for a in _engine_cards(alerts)] == ["stop_breach"]


@pytest.mark.parametrize("now,last_close,sell,tier", [
    (MON_10, 105.0, False, "EXIT"),
    (MON_10, 105.0, True, "EXIT"),
    (MON_PRE, 105.0, False, "EXIT"),
    (MON_10, 95.0, False, "EXIT"),
    (MON_1601, 105.0, False, "EXIT"),
    (XMAS, 105.0, False, "EXIT"),
])
def test_engine_and_brief_pick_the_same_owner_and_the_same_rider(now, last_close, sell, tier):
    kw = _SELL_NAME if sell else {}
    brief = _cards(_act(_port(last_close, **kw), now, [_det(tier)]))
    alerts, _ = _engine(_engine_df(last_close, **kw), now, [_det(tier)])
    email = _engine_cards(alerts)
    assert [c["kind"] for c in brief] == [a["kind"] for a in email]
    assert brief[0].get("stop_watch") == email[0].get("stop_watch")
    if "stop_watch" in brief[0]:
        assert brief[0]["stop_watch"]["text"] in brief[0]["trigger"]
        assert email[0]["stop_watch"]["text"] in email[0]["trigger"]


def test_engine_conditional_name_with_only_a_sell_signal_emails_the_stop_alone():
    # named residual (plan, "Risks"): the email engine has no Sell / TRIM alert kinds
    alerts, _ = _engine(_engine_df(105.0, **_SELL_NAME), MON_10)
    assert [a["kind"] for a in _engine_cards(alerts)] == ["stop_breach"]


# ── the memo schema version ──────────────────────────────────────────────────

def test_synth_schema_version_keeps_the_b1_c2_clause_in_its_history():
    # C2 bumped 63 -> 64; C3a bumped 64 -> 65 and put its own clause first (tests/test_b1_c3a_cover_map.py)
    src = (_ROOT / "app.py").read_text(encoding="utf-8")
    line = next(ln for ln in src.splitlines()
                if "_SYNTH_SCHEMA_VER = " in ln and "bumped:" in ln)
    assert line.strip().startswith("_SYNTH_SCHEMA_VER = 79  # bumped: ")
    c2 = line.split("was 64:", 1)[1].split("was 63:", 1)[0]
    assert "watch-the-close stop" in c2 and "stop_watch" in c2 and "B1 C2" in c2
    assert re.search(r"was 63: the Brief Review list may carry the at-risk Awareness WATCH", line)


def test_fold_is_wired_in_both_builders_before_their_risk_off_readers():
    db_src = (_ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    he_src = (_ROOT / "stock_analyzer" / "headless_alert_engine.py").read_text(encoding="utf-8")
    assert db_src.count("conditional_exit.fold(") == 1
    assert he_src.count("conditional_exit.fold(") == 1
    assert (db_src.index("conditional_exit.fold(")
            < db_src.index("# 2.6 — Pre-Commitment Enforcement"))
    assert (he_src.index("conditional_exit.fold(")
            < he_src.index("_risk_off_pool.full_exit_names(alerts"))

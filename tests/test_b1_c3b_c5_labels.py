"""B1 C3b + C4 + C5 (docs/plans/b1-conditional-exit.md): labels, buckets, surfaces, prefill, email.

A "watch the close" stop (below the stop only on today's live price, the last completed close
above it) sells nothing today, so no label may call it a sale:

  C3b  decision_bucket.bucket_act_by_type / _card_label, summary_view badge, broker_qty_check
       item_has_size / card_line (STOP_WATCH gives no line, never an all-clear) and its callers.
  C4   app.py movers badge (conditional_exit.mover_badge), the Home "Log this sell" offer
       (conditional_exit.sell_log_offer: caption, no button), sell_trigger_prefill text.
  C5   protective_resend.box_label / exit_box_items / book_timings (the 09:45 exit box),
       the premarket card headline (notify), morning_email sell_tickers / watch_tickers /
       subject / preview.

Unknown / missing timing, NO_CLOCK, CHECK_CLOSE, TODAY_OPEN, NEXT_OPEN and SELL_NOW stay a sale.
Mon 2026-12-07 is a trading day (previous trading day Fri 12-04)."""
import ast
import pathlib
from datetime import date, datetime

import pandas as pd
import pytest

from stock_analyzer import broker_qty_check as bq
from stock_analyzer import conditional_exit as ce
from stock_analyzer import decision_bucket as dbk
from stock_analyzer import morning_email as me
from stock_analyzer import notify
from stock_analyzer import protective_resend as pr
from stock_analyzer import sell_trigger_prefill as stp
from stock_analyzer import stop_breach_timing as sbt
from stock_analyzer import summary_view as sv
from stock_analyzer.constants import STOP_RECOVERY_MARGIN_PCT
from stock_analyzer.market_time import ET
from tests._ast_cache import parse_file_cached
from tests.conftest import make_port_df

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
FRI = "2026-12-04"
TODAY = date(2026, 12, 7)


def _at(y, m, d, hh, mm=0):
    return ET.localize(datetime(y, m, d, hh, mm))


MON_10 = _at(2026, 12, 7, 10, 30)       # in session
MON_PRE = _at(2026, 12, 7, 8, 0)        # before the open
MON_1601 = _at(2026, 12, 7, 16, 1)      # just after the close
SAT = _at(2026, 12, 12, 10, 30)         # a weekend
XMAS = _at(2026, 12, 25, 10, 30)        # a Friday market holiday


def _decide(now, *, last_close, last_session=FRI, stop=100.0):
    return sbt.decide(now, stop=stop, last_close=last_close, last_session=last_session,
                      stop_type="Auto", auto_stop=stop, stop_since="2026-01-05")


WATCH = _decide(MON_10, last_close=105.0)        # in session, last close above: WATCH_CLOSE
SELL_NOW = _decide(MON_10, last_close=95.0)      # in session, last close below: SELL_NOW
PRE_WATCH = _decide(MON_PRE, last_close=105.0)   # pre-open, last close above: WATCH_CLOSE
PRE_OPEN = _decide(MON_PRE, last_close=95.0)     # pre-open, last close below: TODAY_OPEN
AFTER = _decide(MON_1601, last_close=105.0)      # after the close: NEXT_OPEN
WEEKEND = _decide(SAT, last_close=105.0)         # Saturday: NEXT_OPEN
HOLIDAY = _decide(XMAS, last_close=105.0)        # 12-25: NEXT_OPEN
NO_CLOCK = sbt.decide(None, stop=100.0, last_close=105.0, last_session=FRI)


def _stop(timing, ticker="AAA", **kw):
    return {"kind": "stop_breach", "ticker": ticker, "_source": "act", "shares": 10,
            "action": sbt.action(timing) if timing is not None else "SELL — Stop Breached",
            "breach_timing": timing, **kw}


COND = _stop(WATCH)


def test_the_fixture_timings_are_what_the_tests_assume():
    assert sbt.is_watch_close(WATCH) and sbt.is_watch_close(PRE_WATCH)
    assert SELL_NOW["when"] == sbt.SELL_NOW
    assert PRE_OPEN["when"] == sbt.TODAY_OPEN
    for t in (AFTER, WEEKEND, HOLIDAY):
        assert t["when"] == sbt.NEXT_OPEN
    assert NO_CLOCK["when"] == sbt.NO_CLOCK
    assert ce.is_conditional(COND)


_DEFINITE = [("sell_now", SELL_NOW), ("today_open", PRE_OPEN), ("after_close", AFTER),
             ("saturday", WEEKEND), ("xmas", HOLIDAY), ("no_clock", NO_CLOCK),
             ("none", None), ("junk", {"when": "junk"})]


# ── C3b: decision_bucket ──────────────────────────────────────────────────────

def test_a_conditional_stop_lands_in_the_watch_chip_not_exit():
    out = dbk.bucket_act_by_type([COND])
    assert out["WATCH"] == [COND] and out["EXIT"] == [] and out["TRIM"] == []
    assert out["counts"] == {"EXIT": 0, "TRIM": 0, "WATCH": 1}


@pytest.mark.parametrize("name,timing", _DEFINITE)
def test_a_definite_or_unknown_timing_stop_stays_in_exit(name, timing):
    item = _stop(timing)
    out = dbk.bucket_act_by_type([item])
    assert out["EXIT"] == [item] and out["WATCH"] == []


def test_bucketing_a_mixed_list_keeps_each_item_in_its_own_chip():
    other = _stop(SELL_NOW, ticker="BBB")
    exit_card = {"kind": "deterioration_exit", "ticker": "CCC", "_source": "act"}
    out = dbk.bucket_act_by_type([COND, other, exit_card])
    assert out["EXIT"] == [other, exit_card] and out["WATCH"] == [COND]


def test_a_conditional_stop_label_says_watch_the_close():
    label = dbk._card_label(COND, "act")
    assert label.startswith("Act Today") and label.endswith(" — watch the close")
    assert "EXIT" not in label


@pytest.mark.parametrize("name,timing", _DEFINITE)
def test_a_definite_stop_label_is_unchanged(name, timing):
    assert dbk._card_label(_stop(timing), "act") == "Act Today · EXIT"


def test_a_conditional_stop_still_blocks_buys_and_stays_a_reduce_call():
    """The sibling readers are deliberately unchanged: a conditional stop is in Act Today,
    pauses an add and is a reduce call (it only stops being a SALE)."""
    assert dbk.classify_bucket(COND) == "act"
    assert "AAA" in dbk.add_blocking_cards([COND], [])
    assert dbk.add_blocking_cards([COND], [])["AAA"].endswith(" — watch the close")
    assert "AAA" in dbk.reduce_call_items([COND], [])


# ── C3b: summary_view ─────────────────────────────────────────────────────────

def test_the_position_badge_for_a_conditional_stop_reads_watch():
    b = sv.position_status_badge(reduce_call=COND, weight_pct=5.0, single_name_ceiling=20.0)
    assert b == {"label": "WATCH", "kind": "stop_breach"}


@pytest.mark.parametrize("name,timing", _DEFINITE)
def test_the_position_badge_for_a_definite_stop_reads_exit(name, timing):
    b = sv.position_status_badge(reduce_call=_stop(timing), weight_pct=5.0,
                                 single_name_ceiling=20.0)
    assert b["label"] == "EXIT"


def test_other_badges_are_unchanged():
    f = lambda it: sv.position_status_badge(reduce_call=it, weight_pct=5.0,
                                            single_name_ceiling=20.0)["label"]
    assert f({"_source": "act", "kind": "deterioration_exit"}) == "EXIT"
    assert f({"_source": "act", "kind": "deterioration_trim"}) == "TRIM"
    assert f({"_source": "review"}) == "TRIM"
    assert f({"_source": "act", "kind": "critical_news"}) == "WATCH"


# ── C3b: broker_qty_check ─────────────────────────────────────────────────────

_ENTRY = {"case": bq.CASE_RH_LESS, "rh": 3.0, "book": 10.0, "captured_at": None, "stale": False}


def test_item_has_size_is_false_for_a_conditional_stop_and_true_for_a_definite_one():
    assert bq.item_has_size(COND) is False
    for _n, t in _DEFINITE:
        assert bq.item_has_size(_stop(t)) is True


def test_card_line_gives_no_line_for_a_watch_close_kind():
    kind = ce.sale_kind(COND)
    assert kind == ce.STOP_WATCH
    for case, rh in ((bq.CASE_RH_MORE, 12.0), (bq.CASE_RH_LESS, 3.0), (bq.CASE_RH_NONE, 0.0)):
        entry = {"case": case, "rh": rh, "book": 10.0, "captured_at": None, "stale": False}
        assert bq.card_line(entry, "AAA", kind, has_size=bq.item_has_size(COND)) is None


def test_card_line_for_a_definite_stop_is_unchanged():
    kind = ce.sale_kind(_stop(SELL_NOW))
    assert kind == "stop_breach"
    line = bq.card_line(_ENTRY, "AAA", kind, has_size=True)
    assert line and "Sell what you hold" in line


def test_the_two_card_line_callers_pass_sale_kind():
    app_src = (_ROOT / "app.py").read_text(encoding="utf-8")
    i = app_src.index("broker_qty_check.card_line(\n                        _bq_map.get(")
    seg = app_src[i:i + 400]
    assert "conditional_exit.sale_kind(_db_item)" in seg
    assert '_db_item.get("kind")' not in seg
    eng = (_ROOT / "stock_analyzer" / "headless_alert_engine.py").read_text(encoding="utf-8")
    j = eng.index("broker_qty_check.card_line(")
    assert "conditional_exit.sale_kind(_a)" in eng[j:j + 250]
    assert '_a.get("kind")' not in eng[j:j + 250]


# ── C4: sell_trigger_prefill ──────────────────────────────────────────────────

_PRE_TEXT = "Sell trigger: stop below intraday (before the close)"


def test_a_conditional_item_gets_the_intraday_trigger_text():
    got = stp.default_for_sell("AAA", TODAY, TODAY, {"AAA": COND}, True)
    assert got == _PRE_TEXT
    assert got.startswith(stp.SELL_TRIGGER_PREFIX)


@pytest.mark.parametrize("name,timing", _DEFINITE)
def test_a_definite_stop_keeps_the_stop_breach_text(name, timing):
    got = stp.default_for_sell("AAA", TODAY, TODAY, {"AAA": _stop(timing)}, True)
    assert got == "Sell trigger: stop breach"


def test_prefill_for_a_sell_today_uses_the_conditional_text_and_a_buy_falls_back():
    assert stp.prefill_for("SELL", "AAA", TODAY, TODAY, {"AAA": COND}, True,
                           "Composite: Hold") == _PRE_TEXT
    assert stp.prefill_for("BUY", "AAA", TODAY, TODAY, {"AAA": COND}, True,
                           "Composite: Hold") == "Composite: Hold"
    assert stp.prefill_for("SELL", "AAA", date(2026, 12, 4), TODAY, {"AAA": COND}, True,
                           "Composite: Hold") == ""


def test_keep_at_save_keeps_the_conditional_text_only_on_a_sell_dated_today():
    assert stp.keep_at_save(_PRE_TEXT, "SELL", TODAY, TODAY) is True
    assert stp.keep_at_save(_PRE_TEXT, "BUY", TODAY, TODAY) is False
    assert stp.keep_at_save(_PRE_TEXT, "SELL", date(2026, 12, 4), TODAY) is False
    assert stp.signal_seen_for_save(_PRE_TEXT, "BUY", TODAY, TODAY) is None
    assert stp.signal_seen_for_save(_PRE_TEXT, "SELL", date(2026, 12, 4), TODAY) is None
    assert stp.signal_seen_for_save(_PRE_TEXT, "SELL", TODAY, TODAY) == _PRE_TEXT
    assert stp.drop_notice(_PRE_TEXT, "BUY", TODAY, TODAY) == stp.DROP_NOTICE


# ── C4: app.py wiring (AST: both ends) ────────────────────────────────────────

_APP = (_ROOT / "app.py").read_text(encoding="utf-8")
_APP_TREE = parse_file_cached(_ROOT / "app.py")


def _calls(tree, owner, attr):
    return [n for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == attr and isinstance(n.func.value, ast.Name)
            and n.func.value.id == owner]


def _names_in(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def test_app_imports_conditional_exit():
    assert any(isinstance(n, ast.ImportFrom) and n.module == "stock_analyzer"
               and any(a.name == "conditional_exit" for a in n.names)
               for n in ast.walk(_APP_TREE))


def test_the_movers_badge_calls_mover_badge_inside_the_mv_act_guard():
    calls = _calls(_APP_TREE, "conditional_exit", "mover_badge")
    assert len(calls) == 1
    guarded = []
    for n in ast.walk(_APP_TREE):
        if (isinstance(n, ast.If) and isinstance(n.test, ast.Name) and n.test.id == "_mv_act"):
            guarded += [c for b in n.body for c in ast.walk(b) if c is calls[0]]
    assert guarded, "mover_badge must sit under the existing `if _mv_act:` guard"
    assert "_mv_act" in _names_in(calls[0])
    # the old substring test is gone
    i = _APP.index("# Alert badge when Act Today has an action on this mover")
    seg = _APP[i:i + 1800]
    assert '"SELL" in _act_action' not in seg and '"Stop" in _act_action' not in seg
    # all three badges still render exactly as before
    assert seg.count("⚠ SELL SIGNAL") == 1 and seg.count("⚠ Act Today") == 2


def test_the_log_this_sell_block_reads_sell_log_offer_and_has_a_caption_branch():
    calls = _calls(_APP_TREE, "conditional_exit", "sell_log_offer")
    assert len(calls) == 1
    i = _APP.index("conditional_exit.sell_log_offer(_db_item)")
    seg = _APP[i - 200:i + 2600]
    # the caption branch: shows the offer caption and renders no button
    cap = seg.index('_db_offer["caption"]')
    btn = seg.index('key_suffix="stopsell"')
    assert "st.caption(_db_offer[\"caption\"])" in seg
    assert "_render_trade_button" not in seg[cap:seg.index("if _db_sell_shares:")]
    assert '_db_offer["shares"]' in seg
    # the existing button is unchanged: same trigger, followed_intent and label
    btn_seg = seg[seg.index("if _db_sell_shares:"):btn + 400]
    assert 'trigger="RECOMMENDATION"' in btn_seg and 'followed_intent="yes"' in btn_seg
    assert "📒 Log this sell (" in btn_seg
    # the offered shares, not the raw item field, size the button
    assert '_db_item.get("shares")' not in seg[:btn + 200]


# ── C5: protective_resend ─────────────────────────────────────────────────────

def _alert(timing, kind="stop_breach", ticker="AAA", gap=-1.0):
    a = {"kind": kind, "ticker": ticker, "gap_pct": gap, "pnl_pct": 2.0}
    if timing is not None:
        a["breach_timing"] = timing
    return a


def _payload(alerts, **kw):
    return {"alerts": alerts, "errors": [], "coverage": {"state": "full"}, **kw}


def test_box_label_is_the_conditional_label_only_for_a_watch_close_stop():
    assert pr.box_label("stop_breach", WATCH) == "STOP — WATCH CLOSE" == pr.WATCH_BOX_LABEL
    assert pr.box_label("stop_breach", PRE_WATCH) == "STOP — WATCH CLOSE"
    for _n, t in _DEFINITE:
        assert pr.box_label("stop_breach", t) == "STOP BREACHED"
    assert pr.box_label("deterioration_exit", WATCH) == "EXIT"
    assert pr.box_label("risk_off_derisk", WATCH) == "RISK-OFF TRIM"


def test_exit_box_labels_a_conditional_stop_alert_and_keeps_its_timing():
    items, _ = pr.exit_box_items(_payload([_alert(WATCH)]), [], False)
    assert [(i["ticker"], i["signal_type"], i["kind"]) for i in items] == [
        ("AAA", "STOP — WATCH CLOSE", "stop_breach")]
    assert ce.is_conditional(items[0])      # the box item reads as conditional downstream


def test_exit_box_labels_a_definite_stop_alert_stop_breached():
    items, _ = pr.exit_box_items(_payload([_alert(SELL_NOW)]), [], False)
    assert items[0]["signal_type"] == "STOP BREACHED"
    assert not ce.is_conditional(items[0])


def test_exit_box_with_no_timing_on_the_alert_is_a_sale():
    items, _ = pr.exit_box_items(_payload([_alert(None)]), [], False)
    assert items[0]["signal_type"] == "STOP BREACHED"


def test_exit_box_other_kinds_are_unchanged_beside_a_conditional_stop():
    alerts = [_alert(WATCH), {"kind": "deterioration_exit", "ticker": "BBB"},
              {"kind": "risk_off_derisk", "ticker": "CCC"}]
    items, _ = pr.exit_box_items(_payload(alerts), [], False)
    assert {i["ticker"]: i["signal_type"] for i in items} == {
        "AAA": "STOP — WATCH CLOSE", "BBB": "EXIT", "CCC": "RISK-OFF TRIM"}


def _band_gap():
    return STOP_RECOVERY_MARGIN_PCT / 2.0


def test_a_hysteresis_item_with_a_watch_close_timing_gets_the_conditional_label():
    gaps = {"AAA": {"gap_pct": _band_gap(), "pnl_pct": 1.0}}
    items, _ = pr.exit_box_items(_payload([]), [], False, breached_today={"AAA"},
                                 gaps=gaps, timings={"AAA": WATCH})
    assert [(i["ticker"], i["signal_type"], i["kind"]) for i in items] == [
        ("AAA", "STOP — WATCH CLOSE", "stop_breach")]
    assert ce.is_conditional(items[0])


def test_a_hysteresis_item_without_a_timing_keeps_stop_breached():
    gaps = {"AAA": {"gap_pct": _band_gap(), "pnl_pct": 1.0}}
    for kw in ({}, {"timings": None}, {"timings": {}}, {"timings": {"AAA": None}},
               {"timings": {"AAA": SELL_NOW}}, {"timings": {"AAA": {"when": "junk"}}},
               {"timings": "junk"}):
        items, _ = pr.exit_box_items(_payload([]), [], False, breached_today={"AAA"},
                                     gaps=gaps, **kw)
        assert items[0]["signal_type"] == "STOP BREACHED", kw


def test_a_recovered_hysteresis_name_is_still_dropped_with_a_timing():
    gaps = {"AAA": {"gap_pct": STOP_RECOVERY_MARGIN_PCT + 1.0, "pnl_pct": 1.0}}
    items, _ = pr.exit_box_items(_payload([]), [], False, breached_today={"AAA"},
                                 gaps=gaps, timings={"AAA": WATCH})
    assert items == []


def _book(last_close, *, gap=1.0, last_session=FRI):
    df = make_port_df([{"ticker": "AAA", "gap_to_stop": gap, "stop": 100.0, "price": 101.0},
                       {"ticker": "BBB", "gap_to_stop": 20.0, "stop": 80.0}])
    df["Stop Last Close"] = last_close
    df["Stop Last Session"] = last_session
    df["Stop Type"] = "Auto"
    df["Auto Stop"] = df["Stop"]
    df["Stop Since"] = "2026-01-05"
    return df


@pytest.mark.parametrize("now,last_close,when", [
    (MON_10, 105.0, sbt.WATCH_CLOSE),
    (MON_10, 95.0, sbt.SELL_NOW),
    (MON_PRE, 105.0, sbt.WATCH_CLOSE),
    (MON_PRE, 95.0, sbt.TODAY_OPEN),
    (MON_1601, 105.0, sbt.NEXT_OPEN),
    (SAT, 105.0, sbt.NEXT_OPEN),
    (XMAS, 105.0, sbt.NEXT_OPEN),
])
def test_book_timings_decides_from_the_book_row_with_real_clocks(now, last_close, when):
    t = pr.book_timings(_book(last_close), now)
    assert t["AAA"]["when"] == when
    assert (pr.box_label("stop_breach", t["AAA"]) == "STOP — WATCH CLOSE") == (
        when == sbt.WATCH_CLOSE)


def test_book_timings_is_fail_quiet():
    assert pr.book_timings(None, MON_10) == {}
    assert pr.book_timings(pd.DataFrame(), MON_10) == {}
    assert pr.book_timings(pd.DataFrame({"x": [1]}), MON_10) == {}
    out = pr.book_timings(_book(105.0), None)           # no clock: a sale, never conditional
    assert all(not sbt.is_watch_close(v) for v in out.values())


def test_the_cron_scan_lane_passes_the_book_timings_to_the_box():
    src = (_ROOT / "cron_runner.py").read_text(encoding="utf-8")
    i = src.index("_protective_resend.exit_box_items(")
    assert "timings=_bx_timings" in src[i:i + 400]
    assert "_protective_resend.book_timings(" in src[:i]


# ── C5: the premarket protective card headline (notify) ───────────────────────

def test_card_headline_is_the_watch_the_close_label_for_a_conditional_alert():
    cond = _alert(WATCH)
    assert pr.card_headline(cond, "🛑 STOP BREACH") == "🛑 BELOW STOP — WATCH THE CLOSE"
    assert pr.WATCH_CARD_HEADLINE == "🛑 BELOW STOP — WATCH THE CLOSE"
    for _n, t in _DEFINITE:
        assert pr.card_headline(_alert(t), "🛑 STOP BREACH") == "🛑 STOP BREACH"
    assert pr.card_headline(_alert(WATCH, kind="deterioration_exit"), "X") == "X"
    assert pr.card_headline(None, "X") == "X"


def _render(alerts):
    return notify.render_alert_email(alerts, "2026-12-07T08:00:00-05:00")


def test_the_protective_email_card_headline_for_a_conditional_stop():
    cond = {**_alert(WATCH), "directive": "d", "why": "w", "trigger": "t"}
    _subject, html = _render([cond])
    assert "BELOW STOP — WATCH THE CLOSE" in html
    assert "🛑 STOP BREACH" not in html


def test_the_protective_email_card_headline_for_a_definite_stop_is_unchanged():
    d = {**_alert(SELL_NOW), "directive": "d", "why": "w", "trigger": "t"}
    _subject, html = _render([d])
    assert "🛑 STOP BREACH" in html and "WATCH THE CLOSE" not in html


def test_the_morning_box_colours_the_conditional_label_amber():
    top = {"ticker": "ZZZ", "composite_score": 80.0, "sizing": {}}
    items = [{"ticker": "AAA", "signal_type": "STOP — WATCH CLOSE", "pnl_pct": 1.0,
              "kind": "stop_breach", "breach_timing": WATCH},
             {"ticker": "BBB", "signal_type": "STOP BREACHED", "pnl_pct": 1.0},
             {"ticker": "CCC", "signal_type": "TRIM", "pnl_pct": 1.0}]
    _s, html = notify.render_daily_action_email(top, items, [], "2026-12-07T09:45:00-05:00")
    amber = "color:#f59e0b;font-weight:700'>STOP — WATCH CLOSE"
    red = "color:#ef4444;font-weight:700'>STOP BREACHED"
    assert amber in html and red in html


# ── C5: morning_email ─────────────────────────────────────────────────────────

def _box(timing_or_none, ticker, label="STOP BREACHED"):
    it = {"ticker": ticker, "kind": "stop_breach", "signal_type": label}
    if timing_or_none is not None:
        it["breach_timing"] = timing_or_none
    return it


def test_sell_tickers_excludes_a_conditional_stop_and_watch_tickers_lists_it():
    box = [_box(WATCH, "AAA", "STOP — WATCH CLOSE"), _box(SELL_NOW, "bbb"),
           {"ticker": "CCC", "kind": "exit", "signal_type": "EXIT"}, _box(None, "DDD")]
    assert me.sell_tickers(box) == ["BBB", "CCC", "DDD"]
    assert me.watch_tickers(box) == ["AAA"]


def test_sell_tickers_and_watch_tickers_are_unchanged_for_plain_input():
    assert me.sell_tickers(None) == [] and me.watch_tickers(None) == []
    assert me.sell_tickers([{"ticker": "x"}, "junk", {"ticker": ""}]) == ["X"]
    assert me.watch_tickers([{"ticker": "x"}, "junk"]) == []


def test_subject_has_a_watch_group_between_the_sells_and_the_buys():
    s = me.subject(["KO"], ["LIN"], sizes_shown=True, watchlist_unchecked=False,
                   new_names=[], watch_tickers=["DELL"])
    assert s == "DRISHTA · Sell KO · Watch DELL · Buy LIN"


def test_subject_watch_only_and_the_four_name_cap_counts_watch_names():
    s = me.subject([], ["LIN"], sizes_shown=True, watchlist_unchecked=False, new_names=[],
                   watch_tickers=["DELL", "KO"])
    assert s == "DRISHTA · Watch DELL, KO · Buy LIN"
    s = me.subject(["A"], ["LIN", "HUBB"], sizes_shown=True, watchlist_unchecked=False,
                   new_names=[], watch_tickers=["B", "C"])
    assert s == "DRISHTA · Sell A · Watch B, C · Buy LIN +1 more"


def test_subject_without_watch_names_is_byte_identical_to_before():
    s1 = me.subject(["KO", "DELL"], ["LIN", "HUBB"], sizes_shown=True,
                    watchlist_unchecked=False, new_names=[])
    s2 = me.subject(["KO", "DELL"], ["LIN", "HUBB"], sizes_shown=True,
                    watchlist_unchecked=False, new_names=[], watch_tickers=[])
    assert s1 == s2 == "DRISHTA · Sell KO, DELL · Buy LIN, HUBB"


def test_a_watch_name_is_not_also_a_sell_in_the_subject():
    box = [_box(WATCH, "AAA", "STOP — WATCH CLOSE"), _box(SELL_NOW, "BBB")]
    s = me.subject(me.sell_tickers(box), ["LIN"], sizes_shown=True, watchlist_unchecked=False,
                   new_names=[], watch_tickers=me.watch_tickers(box))
    assert s == "DRISHTA · Sell BBB · Watch AAA · Buy LIN"
    assert len(s) < 90


def test_preview_names_the_watch_tickers_after_the_sells():
    p = me.preview(["KO"], [("LIN", 9, 1593.0)], watchlist_unchecked=False,
                   new_since_at=None, new_names=[], watch_tickers=["DELL"])
    assert p == "Sell KO first · Watch DELL · LIN 9 sh (~$1,593)"
    p0 = me.preview(["KO"], [("LIN", 9, 1593.0)], watchlist_unchecked=False,
                    new_since_at=None, new_names=[])
    assert p0 == "Sell KO first · LIN 9 sh (~$1,593)"


def test_the_cron_morning_email_passes_the_watch_names_to_subject_and_preview():
    src = (_ROOT / "cron_runner.py").read_text(encoding="utf-8")
    assert "morning_email.watch_tickers(exit_alerts)" in src
    assert src.count("watch_tickers=_watch") == 4


# ── review fix: a real sale on the name replaces a conditional stop as its reduce call ─────

_RISK_OFF = {"kind": "risk_off_derisk", "ticker": "AAA", "trim_shares": 3,
             "action": "TRIM", "directive": "d"}
_REVIEW_TRIM = {"ticker": "AAA", "headline": "weight 14.0% over target",
                "action": {"type": "TRIM_TO_TARGET"}}
_PROTECTIVE_REVIEW = {"ticker": "AAA", "headline": "macro", "action": {"type": "PROTECTIVE_TRIM"}}


def _rc(act, review=()):
    return dbk.reduce_call_items(list(act), list(review))


def _badge(item):
    return sv.position_status_badge(reduce_call=item, weight_pct=5.0,
                                    single_name_ceiling=20.0)["label"]


def _text(calls):
    return stp.default_for_sell("AAA", TODAY, TODAY, calls, True)


def test_a_risk_off_trim_replaces_a_conditional_stop_as_the_reduce_call():
    calls = _rc([COND, _RISK_OFF])
    assert calls["AAA"]["kind"] == "risk_off_derisk"
    assert _badge(calls["AAA"]) == "TRIM"
    assert _text(calls) == "Sell trigger: risk-off trim"


@pytest.mark.parametrize("review", [_REVIEW_TRIM, _PROTECTIVE_REVIEW])
def test_a_review_trim_replaces_a_conditional_stop_as_the_reduce_call(review):
    calls = _rc([COND], [review])
    assert calls["AAA"]["_source"] == "review"
    assert _badge(calls["AAA"]) == "TRIM"
    assert _text(calls) == "Sell trigger: Brief trim"


def test_a_conditional_stop_alone_stays_the_reduce_call_with_watch_and_its_prefill():
    calls = _rc([COND])
    assert calls["AAA"]["kind"] == "stop_breach"
    assert _badge(calls["AAA"]) == "WATCH"
    assert _text(calls) == "Sell trigger: stop below intraday (before the close)"


@pytest.mark.parametrize("name,timing", _DEFINITE)
def test_a_definite_stop_still_wins_over_a_later_trim(name, timing):
    calls = _rc([_stop(timing), _RISK_OFF], [_REVIEW_TRIM])
    assert calls["AAA"]["kind"] == "stop_breach"
    assert _badge(calls["AAA"]) == "EXIT"
    assert _text(calls) == "Sell trigger: stop breach"


_RISK_CARD = {"kind": "risk", "ticker": "AAA", "action": "SECTOR HARD CAP — trim the sector",
              "directive": "d"}   # ticker is an attribution (the sector's largest holding)


@pytest.mark.parametrize("act", [[COND, _RISK_CARD], [COND, _RISK_CARD, {**_RISK_CARD}]])
def test_a_risk_card_never_replaces_a_conditional_stop(act):
    # Opus C3b-C5 round 2: an Act `risk` card names an attribution, not a sale of that name
    # (ReduceCallFirstItemHides class), so it must not take over a watch-the-close stop.
    calls = _rc(act)
    assert calls["AAA"]["kind"] == "stop_breach" and ce.is_conditional(calls["AAA"])
    assert _badge(calls["AAA"]) == "WATCH"
    assert _text(calls) == "Sell trigger: stop below intraday (before the close)"


def test_a_real_sale_after_a_risk_card_still_replaces_a_conditional_stop():
    calls = _rc([COND, _RISK_CARD, _RISK_OFF])
    assert calls["AAA"]["kind"] == "risk_off_derisk"


def test_a_conditional_stop_is_not_replaced_by_another_conditional_stop():
    other = _stop(PRE_WATCH)
    first = _rc([COND, other])["AAA"]      # first wins when both are conditional
    assert ce.is_conditional(first) and first["breach_timing"] is WATCH


def test_the_reduce_call_key_set_is_unchanged_by_the_replacement():
    for act, review in (([COND], []), ([COND, _RISK_OFF], []), ([COND], [_REVIEW_TRIM]),
                        ([_stop(SELL_NOW), _RISK_OFF], [_REVIEW_TRIM]), ([_RISK_OFF, COND], [])):
        calls = _rc(act, review)
        assert set(calls) == {"AAA"} == dbk.reduce_call_tickers(act, review)
    # a second name is unaffected
    both = _rc([COND, _stop(SELL_NOW, ticker="BBB"), _RISK_OFF])
    assert set(both) == {"AAA", "BBB"} and both["BBB"]["kind"] == "stop_breach"
    assert "AAA" in dbk.add_blocking_cards([COND, _RISK_OFF], [])

"""B1 C1 (docs/plans/b1-conditional-exit.md): the shared "conditional exit" predicate and the
`sell_card_owner.owner_kind(breach_conditional=)` parameter. Nothing is wired into a caller
yet; these tests pin the pure module."""
import copy
import itertools
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from stock_analyzer import conditional_exit as ce
from stock_analyzer import sell_card_owner as sco
from stock_analyzer import stop_breach_timing as sbt
from stock_analyzer.market_time import ET

_ROOT = Path(__file__).resolve().parent.parent


def _at(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


def _decide(now, *, last_close, last_session, stop=100.0):
    return sbt.decide(now, stop=stop, last_close=last_close, last_session=last_session,
                      stop_type="Auto", auto_stop=stop, stop_since="2026-01-05")


# Tue 2026-12-15: previous trading day is Mon 2026-12-14.
_WATCH_OPEN = _decide(_at(2026, 12, 15, 10, 30), last_close=105.0, last_session="2026-12-14")
_WATCH_PRE = _decide(_at(2026, 12, 15, 8, 0), last_close=105.0, last_session="2026-12-14")
_SELL_NOW = _decide(_at(2026, 12, 15, 10, 30), last_close=99.0, last_session="2026-12-14")
_TODAY_OPEN = _decide(_at(2026, 12, 15, 8, 0), last_close=99.0, last_session="2026-12-14")
_NEXT_OPEN = _decide(_at(2026, 12, 15, 16, 30), last_close=105.0, last_session="2026-12-14")
# the last readable close is older than the previous session -> UNKNOWN cause -> CHECK_CLOSE
_CHECK = _decide(_at(2026, 12, 15, 10, 30), last_close=105.0, last_session="2026-12-11")
_NO_CLOCK = sbt.decide(datetime(2026, 12, 15, 10, 30), stop=100.0, last_close=105.0,
                       last_session="2026-12-14")


def _closed_check():
    """The retime variant: a CHECK_CLOSE card read after the close (breach_retime)."""
    return dict(_CHECK, phase="after_close")


def _stop(tk="AAA", timing=None, **kw):
    d = {"kind": "stop_breach", "ticker": tk, "action": "x", "trigger": "t0", "shares": 10}
    if timing is not None:
        d["breach_timing"] = timing
    d.update(kw)
    return d


def _det(kind, tk="AAA", **kw):
    d = {"kind": kind, "ticker": tk, "action": kind, "trigger": "own trigger", "shares": 5}
    d.update(kw)
    return d


def test_fixture_timings_are_what_we_think():
    assert _WATCH_OPEN["when"] == sbt.WATCH_CLOSE
    assert _WATCH_PRE["when"] == sbt.WATCH_CLOSE
    assert _SELL_NOW["when"] == sbt.SELL_NOW
    assert _TODAY_OPEN["when"] == sbt.TODAY_OPEN
    assert _NEXT_OPEN["when"] == sbt.NEXT_OPEN
    assert _CHECK["when"] == sbt.CHECK_CLOSE
    assert _NO_CLOCK["when"] == sbt.NO_CLOCK


# ── is_conditional / sale_kind ───────────────────────────────────────────────
def test_stop_watch_label():
    assert ce.STOP_WATCH == "stop_watch"


@pytest.mark.parametrize("timing", [_WATCH_OPEN, _WATCH_PRE])
def test_watch_close_stop_is_conditional(timing):
    it = _stop(timing=timing)
    assert ce.is_conditional(it) is True
    assert ce.sale_kind(it) == ce.STOP_WATCH


@pytest.mark.parametrize("timing", [
    _SELL_NOW, _TODAY_OPEN, _NEXT_OPEN, _CHECK, _closed_check(), _NO_CLOCK,
    None, {}, {"when": "junk"}, {"when": None}, "watch_close", 7, ["watch_close"],
])
def test_other_timings_are_not_conditional(timing):
    it = {"kind": "stop_breach", "ticker": "AAA", "breach_timing": timing}
    assert ce.is_conditional(it) is False
    assert ce.sale_kind(it) == "stop_breach"


def test_missing_timing_key_is_not_conditional():
    it = {"kind": "stop_breach", "ticker": "AAA"}
    assert ce.is_conditional(it) is False
    assert ce.sale_kind(it) == "stop_breach"


@pytest.mark.parametrize("kind", ["deterioration_exit", "sell_signal", "deterioration_trim",
                                  "risk_off_derisk", "critical_news", None, ""])
def test_watch_close_timing_on_a_non_stop_kind_is_not_conditional(kind):
    it = {"kind": kind, "ticker": "AAA", "breach_timing": _WATCH_OPEN}
    assert ce.is_conditional(it) is False
    assert ce.sale_kind(it) == kind


@pytest.mark.parametrize("junk", [None, "stop_breach", 3, [], {}, ("a",), float("nan")])
def test_non_dict_items_never_raise(junk):
    assert ce.is_conditional(junk) is False
    assert ce.sale_kind(junk) is None
    assert ce.mover_badge(junk) in ("sell", "risk", "act")
    assert ce.sell_log_offer(junk) == {"shares": None, "caption": None}


# ── ticker sets ──────────────────────────────────────────────────────────────
def test_ticker_sets_split_conditional_from_definite():
    items = [
        _stop(" aaa ", _WATCH_OPEN), _stop("bbb", _SELL_NOW), _stop("ccc"),
        _det("deterioration_exit", "ddd"), "junk", None,
    ]
    assert ce.conditional_tickers(items) == frozenset({"AAA"})
    assert ce.definite_breach_tickers(items) == frozenset({"BBB", "CCC"})


@pytest.mark.parametrize("bad", [None, 5, "abc"])
def test_ticker_sets_on_junk_input(bad):
    assert ce.conditional_tickers(bad) == frozenset()
    assert ce.definite_breach_tickers(bad) == frozenset()


def test_ticker_sets_skip_blank_tickers():
    items = [_stop("", _WATCH_OPEN), _stop(None, _SELL_NOW), {"kind": "stop_breach"}]
    assert ce.conditional_tickers(items) == frozenset()
    assert ce.definite_breach_tickers(items) == frozenset()


# ── owner_kind ───────────────────────────────────────────────────────────────
def test_owner_kind_default_is_unchanged():
    for breached, sell, tier in itertools.product(
            (False, True), (False, True), (None, "WATCH", "TRIM", "EXIT")):
        want = ("stop_breach" if breached else "deterioration_exit" if tier == "EXIT"
                else "sell_signal" if sell else "deterioration_trim" if tier == "TRIM"
                else None)
        assert sco.owner_kind(breached=breached, sell_signal=sell, det_tier=tier) == want
        assert sco.owner_kind(breached=breached, sell_signal=sell, det_tier=tier,
                              breach_conditional=False) == want


@pytest.mark.parametrize("sell,tier,want", [
    (False, None, "stop_breach"),
    (False, "WATCH", "stop_breach"),
    (False, "TRIM", "deterioration_trim"),
    (False, "EXIT", "deterioration_exit"),
    (True, None, "sell_signal"),
    (True, "WATCH", "sell_signal"),
    (True, "TRIM", "sell_signal"),
    (True, "EXIT", "deterioration_exit"),
])
def test_owner_kind_conditional_stop_loses_to_every_definite_sell(sell, tier, want):
    assert sco.owner_kind(breached=True, sell_signal=sell, det_tier=tier,
                          breach_conditional=True) == want


@pytest.mark.parametrize("sell,tier", list(itertools.product((False, True),
                                                              (None, "WATCH", "TRIM", "EXIT"))))
def test_owner_kind_definite_stop_beats_everything(sell, tier):
    assert sco.owner_kind(breached=True, sell_signal=sell, det_tier=tier) == "stop_breach"
    assert sco.owner_kind(breached=True, sell_signal=sell, det_tier=tier,
                          breach_conditional=False) == "stop_breach"


@pytest.mark.parametrize("sell,tier", list(itertools.product((False, True),
                                                              (None, "WATCH", "TRIM", "EXIT"))))
def test_owner_kind_flag_is_ignored_when_not_breached(sell, tier):
    assert (sco.owner_kind(breached=False, sell_signal=sell, det_tier=tier,
                           breach_conditional=True)
            == sco.owner_kind(breached=False, sell_signal=sell, det_tier=tier))
    assert sco.owner_kind(breached=False, sell_signal=False, det_tier=None,
                          breach_conditional=True) is None


def test_owner_kind_flag_is_keyword_only():
    with pytest.raises(TypeError):
        sco.owner_kind(True, False, None, True)  # type: ignore[misc]


# ── rider_text ───────────────────────────────────────────────────────────────
_LEAD = ("Stop: the price went below the stop today but not at a completed close; "
         "for any shares you keep, ")


def test_rider_text_for_a_watch_close_timing():
    assert ce.rider_text(_WATCH_OPEN) == (
        _LEAD + "sell at tomorrow's open (Wed Dec 16) only if it closes below the stop.")


def test_rider_text_pre_open_watch_close_names_the_same_next_open():
    t = ce.rider_text(_WATCH_PRE)
    assert t == _LEAD + "sell at tomorrow's open (Wed Dec 16) only if it closes below the stop."
    assert "$" not in t and "**" not in t


def test_rider_text_friday_goes_to_monday():
    fri = _decide(_at(2026, 12, 11, 10, 30), last_close=105.0, last_session="2026-12-10")
    assert fri["when"] == sbt.WATCH_CLOSE
    t = ce.rider_text(fri)
    assert t == _LEAD + "sell at the next open (Mon Dec 14) only if it closes below the stop."
    assert "$" not in t and "**" not in t


def test_rider_text_pre_holiday_day_skips_christmas():
    eve = _decide(_at(2026, 12, 24, 10, 30), last_close=105.0, last_session="2026-12-23")
    assert eve["when"] == sbt.WATCH_CLOSE
    t = ce.rider_text(eve)
    assert t == _LEAD + "sell at the next open (Mon Dec 28) only if it closes below the stop."
    assert "$" not in t and "**" not in t


@pytest.mark.parametrize("timing", [_SELL_NOW, _TODAY_OPEN, _NEXT_OPEN, _CHECK, _NO_CLOCK,
                                    None, {}, "x", 3])
def test_rider_text_is_empty_for_a_non_conditional_timing(timing):
    assert ce.rider_text(timing) == ""


def test_rider_text_empty_when_clause_falls_back_to_an_unconditional_sale():
    # a WATCH_CLOSE dict with string dates makes `clause` raise inside and fall back to
    # "sell at the next open"; the rider must not carry that (fails toward a sale)
    bad = dict(_WATCH_OPEN, next_session="2026-12-16", today="2026-12-15")
    assert sbt.clause(bad) == "sell at the next open"
    assert ce.rider_text(bad) == ""
    items = [_stop("AAA", bad), _det("deterioration_exit", "AAA")]
    assert ce.is_conditional(items[0]) is True
    assert ce.fold(items) == items          # no fold: both cards are kept


def test_fold_two_conditional_stops_on_one_name_add_one_rider():
    items = [_stop("AAA", _WATCH_OPEN), _stop("AAA", _WATCH_OPEN),
             _det("deterioration_exit", "AAA")]
    out = ce.fold(items)
    assert len(out) == 1
    assert out[0]["trigger"].count("Stop: the price went below") == 1


def test_fold_does_not_stack_a_rider_on_an_owner_that_already_carries_one():
    owner = _det("deterioration_exit", "AAA", stop_watch={"text": "x"}, trigger="own trigger")
    out = ce.fold([_stop("AAA", _WATCH_OPEN), owner])
    assert len(out) == 1 and out[0]["trigger"] == "own trigger"
    assert out[0]["stop_watch"] == {"text": "x"}


# ── real timings: weekend, holiday, DST Monday, and a re-timed memo card ─────
def test_saturday_and_christmas_are_next_open_and_not_conditional():
    for now in (_at(2026, 12, 19, 10, 30), _at(2026, 12, 25, 10, 30)):
        t = _decide(now, last_close=105.0, last_session="2026-12-18")
        assert t["when"] == sbt.NEXT_OPEN
        it = _stop("AAA", t)
        assert ce.is_conditional(it) is False and ce.rider_text(t) == ""
        assert ce.sale_kind(it) == "stop_breach"


def test_dst_monday_in_session_is_conditional_with_the_tuesday_open():
    t = _decide(_at(2027, 3, 15, 10, 30), last_close=105.0, last_session="2027-03-12")
    assert t["when"] == sbt.WATCH_CLOSE
    assert ce.is_conditional(_stop("AAA", t)) is True
    assert ce.rider_text(t) == (
        _LEAD + "sell at tomorrow's open (Tue Mar 16) only if it closes below the stop.")


def _memo_card(timing, shares="10"):
    return {"kind": "stop_breach", "ticker": "AAA", "shares": 10,
            "directive": sbt.directive(timing, shares), "action": sbt.action(timing),
            "trigger": sbt.trigger(timing), "reason": sbt.directive(timing, shares) + " more",
            "breach_timing": timing}


def _df():
    import pandas as pd
    return pd.DataFrame([{"Ticker": "AAA", "Stop": 100.0, "Stop Last Close": 105.0,
                          "Stop Last Session": "2026-12-14"}])


def test_retimed_watch_close_card_stays_conditional_after_the_close():
    from stock_analyzer import breach_retime as br
    card = _memo_card(_WATCH_OPEN)
    out = br.retime_cards([card], _df(), _at(2026, 12, 15, 18, 0))
    assert ce.is_conditional(out[0]) is True
    assert ce.rider_text(out[0]["breach_timing"]) == ce.rider_text(_WATCH_OPEN)


def test_retimed_check_close_card_stays_a_sale():
    from stock_analyzer import breach_retime as br
    card = _memo_card(_CHECK)
    out = br.retime_cards([card], _df(), _at(2026, 12, 15, 18, 0))
    assert out[0]["breach_timing"]["when"] == sbt.CHECK_CLOSE
    assert out[0]["breach_timing"]["phase"] != _CHECK["phase"]     # it really was re-timed
    assert ce.is_conditional(out[0]) is False
    assert ce.rider_text(out[0]["breach_timing"]) == ""


# ── fold ─────────────────────────────────────────────────────────────────────
def _trigger_has_rider(it):
    return ce.rider_text(_WATCH_OPEN) in it["trigger"]


@pytest.mark.parametrize("kind", ["deterioration_exit", "sell_signal", "deterioration_trim"])
def test_fold_conditional_stop_into_each_definite_owner(kind):
    stop = _stop("AAA", _WATCH_OPEN)
    owner = _det(kind, "AAA")
    out = ce.fold([stop, owner])
    assert len(out) == 1
    c = out[0]
    assert c["kind"] == kind and c["ticker"] == "AAA"
    assert c["stop_watch"] == {"breach_timing": _WATCH_OPEN, "text": ce.rider_text(_WATCH_OPEN)}
    assert c["trigger"].startswith("own trigger") and _trigger_has_rider(c)
    assert c["trigger"] != "own trigger"


def test_fold_does_not_mutate_inputs():
    stop = _stop("AAA", _WATCH_OPEN)
    owner = _det("deterioration_exit", "AAA")
    items = [stop, owner]
    snap = copy.deepcopy(items)
    out = ce.fold(items)
    assert items == snap and len(items) == 2
    assert out[0] is not owner
    assert "stop_watch" not in owner and owner["trigger"] == "own trigger"


def test_fold_conditional_with_sell_and_exit_tier_exit_card_carries_both():
    # sell_signal is not its own card on an EXIT-tier name (the Sell rides as sell_also)
    exit_card = _det("deterioration_exit", "AAA",
                     sell_also={"signal": "Sell", "score": 28.0})
    out = ce.fold([_stop("AAA", _WATCH_OPEN), exit_card])
    assert len(out) == 1 and out[0]["kind"] == "deterioration_exit"
    assert out[0]["sell_also"] == {"signal": "Sell", "score": 28.0}
    assert out[0]["stop_watch"]["text"] == ce.rider_text(_WATCH_OPEN)


def test_fold_exit_beats_sell_when_both_cards_exist():
    items = [_stop("AAA", _WATCH_OPEN), _det("sell_signal", "AAA"),
             _det("deterioration_exit", "AAA")]
    out = ce.fold(items)
    exits = [i for i in out if i.get("stop_watch")]
    assert len(exits) == 1 and exits[0]["kind"] == "deterioration_exit"
    assert not any(i["kind"] == "stop_breach" for i in out)
    assert len(out) == 2


def test_fold_sell_beats_trim_when_both_cards_exist():
    items = [_stop("AAA", _WATCH_OPEN), _det("deterioration_trim", "AAA"),
             _det("sell_signal", "AAA")]
    out = ce.fold(items)
    carriers = [i for i in out if i.get("stop_watch")]
    assert len(carriers) == 1 and carriers[0]["kind"] == "sell_signal"


def test_fold_conditional_alone_is_unchanged():
    items = [_stop("AAA", _WATCH_OPEN), _det("critical_news", "AAA"), _det("risk_off_derisk", "BBB")]
    out = ce.fold(items)
    assert out == items and out is not items


def test_fold_definite_stop_with_exit_is_unchanged():
    items = [_stop("AAA", _SELL_NOW), _det("deterioration_exit", "AAA")]
    assert ce.fold(items) == items
    items = [_stop("AAA"), _det("sell_signal", "AAA")]
    assert ce.fold(items) == items


@pytest.mark.parametrize("timing", [None, {"when": "junk"}, _CHECK, _NO_CLOCK, _TODAY_OPEN,
                                    _NEXT_OPEN, _closed_check()])
def test_fold_unknown_or_non_watch_timing_is_unchanged(timing):
    items = [_stop("AAA", timing), _det("deterioration_exit", "AAA")]
    assert ce.fold(items) == items


def test_fold_is_case_and_space_insensitive():
    out = ce.fold([_stop(" aaa", _WATCH_OPEN), _det("deterioration_trim", "AAA ")])
    assert len(out) == 1 and out[0]["kind"] == "deterioration_trim" and "stop_watch" in out[0]


def test_fold_an_etf_name_folds_like_any_other():
    out = ce.fold([_stop("QQQ", _WATCH_OPEN), _det("deterioration_exit", "QQQ")])
    assert len(out) == 1 and out[0]["ticker"] == "QQQ" and "stop_watch" in out[0]


def test_fold_two_names_are_independent():
    items = [
        _stop("AAA", _WATCH_OPEN), _det("deterioration_exit", "AAA"),
        _stop("BBB", _WATCH_OPEN),                         # no owner: kept
        _stop("CCC", _SELL_NOW), _det("sell_signal", "CCC"),   # definite: kept
        _det("deterioration_trim", "DDD"),                 # untouched
    ]
    out = ce.fold(items)
    assert [(i["kind"], i["ticker"]) for i in out] == [
        ("deterioration_exit", "AAA"), ("stop_breach", "BBB"), ("stop_breach", "CCC"),
        ("sell_signal", "CCC"), ("deterioration_trim", "DDD")]
    assert "stop_watch" in out[0]
    assert all("stop_watch" not in i for i in out[1:])


def test_fold_trigger_missing_gets_the_rider_alone():
    owner = {"kind": "deterioration_exit", "ticker": "AAA"}
    out = ce.fold([_stop("AAA", _WATCH_OPEN), owner])
    assert out[0]["trigger"] == ce.rider_text(_WATCH_OPEN)


def test_fold_with_a_definite_stop_on_the_same_name_keeps_everything():
    items = [_stop("AAA", _WATCH_OPEN), _stop("AAA", _SELL_NOW), _det("deterioration_exit", "AAA")]
    assert ce.fold(items) == items


@pytest.mark.parametrize("bad", [None, 5, "abc", {"a": 1}])
def test_fold_on_junk_input_returns_it_as_a_list_or_unchanged(bad):
    out = ce.fold(bad)
    assert isinstance(out, list)


def test_fold_junk_members_survive():
    items = [None, "x", _stop("AAA", _WATCH_OPEN), 4, _det("sell_signal", "AAA")]
    out = ce.fold(items)
    assert out[:2] == [None, "x"] and 4 in out
    assert not any(isinstance(i, dict) and i.get("kind") == "stop_breach" for i in out)


def test_fold_any_exception_returns_the_input_unchanged(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(sco, "owner_kind", boom)
    items = [_stop("AAA", _WATCH_OPEN), _det("deterioration_exit", "AAA")]
    out = ce.fold(items)
    assert out == items


# ── mover_badge ──────────────────────────────────────────────────────────────
def test_mover_badge_conditional_is_act_even_though_its_text_has_stop():
    it = {"kind": "stop_breach", "ticker": "AAA", "breach_timing": _WATCH_OPEN,
          "action": sbt.action(_WATCH_OPEN)}
    assert "Stop" in it["action"]
    assert ce.mover_badge(it) == "act"


def test_mover_badge_definite_stop_is_sell():
    it = {"kind": "stop_breach", "ticker": "AAA", "breach_timing": _SELL_NOW,
          "action": sbt.action(_SELL_NOW)}
    assert it["action"] == "SELL — Stop Breached"
    assert ce.mover_badge(it) == "sell"


@pytest.mark.parametrize("timing", [_CHECK, None, _NO_CLOCK, _TODAY_OPEN, _NEXT_OPEN])
def test_mover_badge_unclear_timing_stays_sell(timing):
    it = {"kind": "stop_breach", "ticker": "AAA", "breach_timing": timing,
          "action": "SELL — Stop Breached"}
    assert ce.mover_badge(it) == "sell"


@pytest.mark.parametrize("action,want", [
    ("REVIEW — Signal: Sell", "act"),         # "Sell" is not "SELL": today's rule is case-sensitive
    ("SELL — Stop Breached", "sell"),
    ("REDUCE — Deterioration Exit", "act"),
    ("RISK-OFF — de-risk", "risk"),
    ("TRIM — Deterioration", "act"),
    ("Stop moved", "sell"),
    ("", "act"),
    ("SELL RISK", "sell"),                    # the SELL test runs before the RISK test
])
def test_mover_badge_substring_rule_matches_app_today(action, want):
    assert ce.mover_badge({"kind": "x", "action": action}) == want


def test_mover_badge_missing_action_is_act():
    assert ce.mover_badge({"kind": "deterioration_exit"}) == "act"
    assert ce.mover_badge({"kind": "deterioration_exit", "action": None}) == "act"


# ── sell_log_offer ───────────────────────────────────────────────────────────
def test_sell_log_offer_conditional_has_no_shares_and_a_caption():
    o = ce.sell_log_offer(_stop("AAA", _WATCH_OPEN, shares=40))
    assert o["shares"] is None
    assert o["caption"].startswith("No sale to log yet: the stop rule sells only on a close below the stop.")
    assert "Trade Journal" in o["caption"] and "your own call" in o["caption"]
    assert "$" not in o["caption"] and "**" not in o["caption"]


@pytest.mark.parametrize("kind", ["stop_breach", "deterioration_exit"])
def test_sell_log_offer_definite_exit_kinds_offer_their_shares(kind):
    it = {"kind": kind, "ticker": "AAA", "shares": 12.5}
    if kind == "stop_breach":
        it["breach_timing"] = _SELL_NOW
    assert ce.sell_log_offer(it) == {"shares": 12.5, "caption": None}


@pytest.mark.parametrize("kind", ["sell_signal", "deterioration_trim", "risk_off_derisk", None])
def test_sell_log_offer_other_kinds_offer_nothing(kind):
    assert ce.sell_log_offer({"kind": kind, "shares": 9}) == {"shares": None, "caption": None}


@pytest.mark.parametrize("shares", [None, 0, 0.0, -3, float("nan"), float("inf"), "x"])
def test_sell_log_offer_unusable_share_counts_give_no_button(shares):
    it = {"kind": "deterioration_exit", "ticker": "AAA", "shares": shares}
    assert ce.sell_log_offer(it) == {"shares": None, "caption": None}


def test_sell_log_offer_missing_shares_and_tiny_positive():
    assert ce.sell_log_offer({"kind": "stop_breach"}) == {"shares": None, "caption": None}
    assert ce.sell_log_offer({"kind": "deterioration_exit", "shares": 0.25})["shares"] == 0.25


def test_sell_log_offer_exit_card_with_a_folded_rider_still_offers_its_shares():
    out = ce.fold([_stop("AAA", _WATCH_OPEN), _det("deterioration_exit", "AAA", shares=7)])
    assert ce.sell_log_offer(out[0]) == {"shares": 7.0, "caption": None}


# ── import graph ─────────────────────────────────────────────────────────────
def _run(code):
    return subprocess.run([sys.executable, "-c", code], cwd=str(_ROOT),
                          capture_output=True, text=True, timeout=120)


def test_import_graph_has_no_cycle_and_no_data_import():
    r = _run("import sys\n"
             "import stock_analyzer.conditional_exit\n"
             "assert 'stock_analyzer.data' not in sys.modules, 'data imported eagerly'\n"
             "assert 'stock_analyzer.stop_breach_timing' not in sys.modules\n"
             "import stock_analyzer.decision_bucket\n")
    assert r.returncode == 0, r.stderr


def test_import_decision_bucket_first_then_conditional_exit():
    r = _run("import stock_analyzer.decision_bucket\nimport stock_analyzer.conditional_exit\n")
    assert r.returncode == 0, r.stderr


def test_is_conditional_works_after_a_fresh_import():
    r = _run("from stock_analyzer import conditional_exit as c\n"
             "assert c.is_conditional({'kind': 'stop_breach', 'breach_timing': "
             "{'when': 'watch_close'}}) is True\n")
    assert r.returncode == 0, r.stderr


def test_the_module_adds_no_numeric_threshold():
    import ast
    tree = ast.parse((_ROOT / "stock_analyzer" / "conditional_exit.py").read_text(encoding="utf-8"))
    nums = [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, (int, float))
            and not isinstance(n.value, bool)]
    assert set(nums) <= {0, 1}, nums


def test_conditional_exit_is_a_gate_file():
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/conditional_exit.py" in p._GATE_FILES

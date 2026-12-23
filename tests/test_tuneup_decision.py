"""A4 C1 step 1 (TuneupSellNotDecided, docs/plans/lane-b-design-risk-check.md section 1): the pure
decision behind the 🔧 Tune-up / 🔗 Risk Analysis beta card, and `act_sell_mention.verified_view`.

Tune-up never sells (owner 2026-12-21): the app's only beta sale is 🏠 Act Today's risk-off trim.
Pins: the state order and each exact string, the risk-off names read from a REAL
`act_today_view`, the act-sells subject (an exit / a sized trim; a watch-the-close stop and a
MAYBE report-day trim are no sale), guard 1 (`strip_beta_sale` through the REAL settlers), guard 4
(hold names from the raw rec, never Sharpe), the no-sell invariant over every state, the called
line, never-raises, and the `verified_view` time-context matrix with parity against
`verified_sell_cover`. Nothing here imports app.py (step 1 is pure modules only); the step 2 block at the end executes two app.py helpers
and pins the Home / Risk Analysis wiring by source order."""
import copy
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import act_name_collapse as anc
from stock_analyzer import act_sell_cover as asc
from stock_analyzer import act_sell_mention as asm
from stock_analyzer import coord_freshness as cf
from stock_analyzer import daily_briefing
from stock_analyzer import single_name_decision
from stock_analyzer import standing_trim_settle
from stock_analyzer import stop_breach_timing as sbt
from stock_analyzer import tuneup_cover
from stock_analyzer import tuneup_decision as td
from stock_analyzer.act_today_view import act_today_view
from stock_analyzer.constants import (
    PORTFOLIO_BETA_CEILING,
    PORTFOLIO_BETA_ELEVATED,
    RISK_OFF_TREND_MA,
    RISK_OFF_VIX_LEVEL,
    STOP_RECOVERY_MARGIN_PCT,
)
from stock_analyzer.risk_advisor import trim_target_tickers

pytestmark = pytest.mark.fast

_ET = ZoneInfo("America/New_York")


# -- fixtures -------------------------------------------------------------------------

def _view(act=None, rev=None):
    """The REAL Act Today view over a hand-built Brief (no live book: a stop breach stays active,
    exactly as tests/test_act_name_collapse.py builds it)."""
    brief = {"act_today": list(act or []), "review_list": list(rev or [])}
    return act_today_view(brief, False, None, {}, STOP_RECOVERY_MARGIN_PCT)


def _act(kind, ticker="SNDK", **kw):
    return {"kind": kind, "ticker": ticker, "directive": "x", "why": "w", **kw}


def _stop(ticker="SNDK", **kw):
    return _act("stop_breach", ticker, action="x", trigger="t0", shares=10, priority="critical",
                icon="x", weight=10.0, pnl_pct=0.0, **kw)


def _ro(ticker="SNDK", shares=1):
    return _act("risk_off_derisk", ticker, trim_shares=shares)


def _rev(ticker="SNDK", shares=2, **action):
    return {"icon": "🔍", "ticker": ticker, "headline": "h", "why": "w", "trigger": "t",
            "priority": "high",
            "action": {"type": "TRIM_TO_TARGET", "trim_shares": shares, **action}}


# a "watch the close" stop timing, built by the real decider (tests/test_b1_c3a_cover_map.py)
_WATCH = sbt.decide(datetime(2026, 12, 15, 10, 30, tzinfo=_ET), stop=100.0, last_close=105.0,
                    last_session="2026-12-14", stop_type="Auto", auto_stop=100.0,
                    stop_since="2026-01-05")

ROOT_VIEW = _view(act=[_stop("SNDK"), _ro("SNDK", 1)])        # folded: risk-off in `collapsed`
OKTA_VIEW = _view(act=[_ro("OKTA", 2)])                       # not folded: a lone risk-off card
EXIT_VIEW = _view(act=[_stop("SNDK")])
TRIM_VIEW = _view(act=[_act("deterioration_trim", "SNDK", trim_shares=3)])
CLEAR_VIEW = _view()
OFFLINE_VIEW = act_today_view(None, False, None, {}, STOP_RECOVERY_MARGIN_PCT)


def _beta_rec(priority="HIGH", trim_shares=7, subject="SNDK", levers=True):
    rec = {"type": "beta", "priority": priority, "title": "Beta", "subject": subject,
           "trim_shares": trim_shares, "tickers": [subject, "ANT"],
           "root_tickers": [{"ticker": "ANT"}, {"ticker": "CRWD"}, {"ticker": "OKTA"}]}
    if levers:
        rec["beta_levers"] = {"trim": {"ticker": subject, "shares": trim_shares}, "add": None}
    return rec


def _single_card(ticker="SNDK", shares=3):
    return {"type": "single_name_concentration", "priority": "HIGH", "subject": ticker,
            "trim_shares": shares, "root_tickers": [{"ticker": ticker}]}


# -- 1. state order + exact strings -----------------------------------------------------

def test_unread_wins_over_everything():
    d = td.decide(ROOT_VIEW, subject="SNDK", risk_off_unchecked=["X"], unread=True,
                  risk_off_done=["OKTA"])
    assert d == {"state": td.STATE_UNREAD, "reason": "stale", "text": td.UNREAD_TEXT, "names": ()}


def test_risk_off_over_unchecked():
    d = td.decide(OKTA_VIEW, risk_off_unchecked=["X"], subject="OKTA")
    assert d["state"] == td.STATE_RISK_OFF and d["reason"] == "act" and d["names"] == ("OKTA",)
    assert d["text"] == td.RISK_OFF_TEXT.format(names="OKTA")


def test_unchecked_over_act_sells():
    d = td.decide(EXIT_VIEW, subject="SNDK", risk_off_unchecked=["X"])
    assert d["state"] == td.STATE_UNCHECKED and d["reason"] == "risk_off_check"
    assert d["text"] == td.UNCHECKED_RISK_OFF_TEXT and d["names"] == ()


def test_act_sells_over_no_trim():
    sells = td.decide(EXIT_VIEW, subject="SNDK")
    none = td.decide(EXIT_VIEW)                       # no subject: nothing to defer to
    assert sells["state"] == td.STATE_ACT_SELLS and none["state"] == td.STATE_NO_TRIM


def test_view_offline_is_unchecked_view_even_with_a_subject():
    for bad in (None, OFFLINE_VIEW, "x", []):
        d = td.decide(bad, subject="SNDK")
        assert (d["state"], d["reason"], d["text"]) == (
            td.STATE_UNCHECKED, "view", td.UNCHECKED_VIEW_TEXT)


def test_risk_off_done_decides_on_a_clean_view_but_not_without_one():
    # C1 full review: with no readable view the done list can't decide (unchecked first)
    assert td.decide(None, risk_off_done=["OKTA"])["state"] == td.STATE_UNCHECKED
    d = td.decide(CLEAR_VIEW, risk_off_done=["okta", "OKTA", "sndk"])
    assert d["state"] == td.STATE_RISK_OFF and d["reason"] == "done"
    assert d["names"] == ("OKTA", "SNDK")
    assert d["text"] == td.RISK_OFF_DONE_TEXT.format(names="OKTA and SNDK")
    # empty / not a collection: no "done" claim
    assert td.decide(None, risk_off_done=[])["state"] == td.STATE_UNCHECKED
    assert td.decide(None, risk_off_done="OKTA")["state"] == td.STATE_UNCHECKED


def test_risk_off_done_none_and_empty_fall_through_nonempty_list_is_done():
    # lane B's Brief key `risk_off_done_tickers`: sorted list, [] = nothing done, None = unread
    for nothing in (None, []):
        assert td.decide(CLEAR_VIEW, risk_off_done=nothing)["state"] == td.STATE_NO_TRIM
        assert td.decide(None, risk_off_done=nothing)["state"] == td.STATE_UNCHECKED
    d = td.decide(CLEAR_VIEW, risk_off_done=["OKTA"])
    assert (d["state"], d["reason"], d["names"]) == (td.STATE_RISK_OFF, "done", ("OKTA",))
    assert d["text"] == td.RISK_OFF_DONE_TEXT.format(names="OKTA")
    assert "today" not in d["text"].split("No beta trim today:")[1]    # fully time-neutral


def test_each_exact_string_pinned_once():
    assert td.UNREAD_TEXT == ("No beta decision: 🏠 Home's last check isn't for your current book "
                              "today (your holdings changed after it, or it hasn't run today). "
                              "🔄 Refresh from Home.")
    assert td.RISK_OFF_TEXT == ("No beta trim today: today's beta sale is 🏠 Act Today's "
                                "risk-off trim of {names}.")
    assert td.RISK_OFF_DONE_TEXT == ("No beta trim today: 🏠 Act Today's risk-off trim of {names}, "
                                     "the app's beta sale, is already sold.")
    assert td.UNCHECKED_VIEW_TEXT == ("No beta decision today: 🏠 Act Today couldn't be built, so "
                                      "today's risk-off trim, the app's only beta sale, couldn't "
                                      "be checked.")
    assert td.UNCHECKED_RISK_OFF_TEXT == ("No beta decision today: the risk-off check, the app's "
                                          "only beta sale, couldn't fully run; 🏠 Act Today's "
                                          "warning says what wasn't checked.")
    assert td.UNCHECKED_ERROR_TEXT == "No beta decision today: this check couldn't run."
    assert td.ACT_SELLS_TEXT == ("No beta trim today: Act Today's {t} {noun} comes first; this "
                                 "card re-checks beta after it's logged.")
    assert td.ROOT_CAUSE_TEXT == "The names below add the most beta (each name's beta × its weight)."
    assert td.HOLD_TEXT.startswith("Adds held: 📈 Grow Today adds nothing to {names} while "
                                   "portfolio beta is above ")
    assert td.CALLED_TEXT == ("🚨 Net capital is at or below zero (from your last cash entry): "
                              "meet the margin call at Robinhood today. The app doesn't size a "
                              "sale for it yet.")


def test_no_trim_text_is_built_from_the_constants():
    t = td.NO_TRIM_TEXT
    assert t == (f"No beta trim today: the app sells beta only through 🏠 Act Today's risk-off "
                 f"trim, which arms when portfolio beta is {PORTFOLIO_BETA_ELEVATED:.1f} or "
                 f"higher and the market is risk-off (the S&P 500 below its "
                 f"{RISK_OFF_TREND_MA}-day average, or VIX at {RISK_OFF_VIX_LEVEL:g} or higher). "
                 f"Today's Act Today has no risk-off trim.")
    assert "1.3" in t and "200-day" in t and "VIX at 25" in t
    assert td.decide(CLEAR_VIEW)["text"] == t
    assert td.MEASURE_HIGH == (f"Portfolio beta is above both the {PORTFOLIO_BETA_ELEVATED:.1f} "
                               f"target and the {PORTFOLIO_BETA_CEILING:.1f} ceiling.")
    assert td.MEASURE_MEDIUM == (f"Portfolio beta is above the {PORTFOLIO_BETA_ELEVATED:.1f} "
                                 f"target (ceiling {PORTFOLIO_BETA_CEILING:.1f}).")
    assert f"{PORTFOLIO_BETA_ELEVATED:.1f}" in td.HOLD_TEXT


# -- 2. risk_off_names from a REAL view -------------------------------------------------

def test_folded_risk_off_is_read_from_collapsed():
    assert [i["kind"] for i in ROOT_VIEW["collapsed"]] == ["risk_off_derisk"]
    assert not any(i.get("kind") == "risk_off_derisk" for i in ROOT_VIEW["active"])
    assert any(anc.RIDER_KEY in i for i in ROOT_VIEW["active"])
    assert td.risk_off_names(ROOT_VIEW) == ("SNDK",)


def test_unfolded_risk_off_is_read_from_active():
    assert td.risk_off_names(OKTA_VIEW) == ("OKTA",)


def test_active_then_collapsed_order_and_dedup():
    v = {"state": "act",
         "active": [_ro("okta"), _ro("OKTA"), _act("stop_breach", "ANT")],
         "collapsed": [_ro("SNDK"), _ro("sndk"), _ro("OKTA")]}
    assert td.risk_off_names(v) == ("OKTA", "SNDK")


def test_a_view_without_a_collapsed_list_fails_closed():
    # N1: a RIDER_KEY host's `ticker` can be None or another name, so it is never guessed from
    for host in ({**_act("stop_breach", "sndk"), anc.RIDER_KEY: "r"},
                 {**_act("stop_breach", None), anc.RIDER_KEY: "r"}):
        v = {"state": "act", "active": [host]}                     # `collapsed` absent
        assert td.risk_off_names(v) is None
        assert td.risk_off_names({**v, "collapsed": "bad"}) is None
        d = td.decide(v)
        assert (d["state"], d["reason"], d["text"]) == (
            td.STATE_UNCHECKED, "error", td.UNCHECKED_ERROR_TEXT)
        # a `collapsed` list that IS present is authoritative: the host adds nothing
        assert td.risk_off_names({**v, "collapsed": []}) == ()


def test_an_internal_read_failure_on_an_online_view_is_unchecked_never_no_trim(monkeypatch):
    # B1: risk_off_names hits an internal error on an ONLINE view -> None -> not "no risk-off"
    def boom(_items):
        raise RuntimeError("boom")
    monkeypatch.setattr(td, "_dedup_names", boom)
    assert td.risk_off_names(CLEAR_VIEW) is None
    for view in (CLEAR_VIEW, EXIT_VIEW, OKTA_VIEW):
        for subject in (None, "SNDK"):
            d = td.decide(view, subject=subject)
            assert (d["state"], d["reason"], d["text"]) == (
                td.STATE_UNCHECKED, "error", td.UNCHECKED_ERROR_TEXT)
    # an offline view keeps its own reason
    d = td.decide(OFFLINE_VIEW)
    assert (d["state"], d["reason"]) == (td.STATE_UNCHECKED, "view")


def test_unreadable_names_on_an_online_view_outrank_a_done_list(monkeypatch):
    # Step-1 confirming review: a done sale can't vouch for a risk-off trim on another name
    # the failed read couldn't see, so an online view whose names can't be read is "error"
    # even with a done list. `risk_off_names` is patched (not `_dedup_names`, which the done
    # list also uses) so only the names read fails.
    monkeypatch.setattr(td, "risk_off_names", lambda view: None)
    for view in (CLEAR_VIEW, EXIT_VIEW, OKTA_VIEW):
        d = td.decide(view, subject="SNDK", risk_off_done=["OKTA"])
        assert (d["state"], d["reason"], d["text"]) == (
            td.STATE_UNCHECKED, "error", td.UNCHECKED_ERROR_TEXT)


def test_an_offline_view_outranks_a_done_list_too():
    # C1 full review: a done sale can't vouch for a trim an offline view couldn't show
    d = td.decide(OFFLINE_VIEW, risk_off_done=["okta"])
    assert (d["state"], d["reason"]) == (td.STATE_UNCHECKED, "view")
    assert d["text"] == td.UNCHECKED_VIEW_TEXT


def test_strip_beta_sale_blanks_the_sale_text():
    out = td.strip_beta_sale([{"type": "beta", "subject": "OKTA", "trim_shares": 3,
                               "recommendation": "Sell ≈20% of OKTA",
                               "expected_outcome": "beta 1.45 -> 1.30"}])
    assert out[0]["recommendation"] is None and out[0]["expected_outcome"] is None


def test_risk_off_names_none_when_offline_and_empty_when_clean():
    assert td.risk_off_names(None) is None
    assert td.risk_off_names(OFFLINE_VIEW) is None
    assert td.risk_off_names(CLEAR_VIEW) == ()
    assert td.risk_off_names(EXIT_VIEW) == ()


def test_two_names_are_joined_in_the_text():
    d = td.decide(_view(act=[_ro("OKTA", 1), _ro("ANT", 1)]))
    assert d["names"] == ("OKTA", "ANT")
    assert d["text"] == td.RISK_OFF_TEXT.format(names="OKTA and ANT")
    d3 = td.decide({"state": "act", "active": [_ro("A"), _ro("B"), _ro("C")], "collapsed": []})
    assert "A, B and C" in d3["text"]


# -- 3. act_sells_subject -----------------------------------------------------------------

def test_an_exit_reads_as_exit_and_a_sized_trim_as_trim():
    e = td.decide(EXIT_VIEW, subject="sndk")
    assert e["state"] == td.STATE_ACT_SELLS and e["reason"] == "act" and e["names"] == ("SNDK",)
    assert e["text"] == td.ACT_SELLS_TEXT.format(t="SNDK", noun="exit")
    t = td.decide(TRIM_VIEW, subject="SNDK")
    assert t["state"] == td.STATE_ACT_SELLS
    assert t["text"] == td.ACT_SELLS_TEXT.format(t="SNDK", noun="trim")


def test_a_watch_the_close_stop_and_a_maybe_report_day_trim_are_no_sale():
    watch = _view(act=[_stop("SNDK", breach_timing=_WATCH)])
    maybe = _view(rev=[_rev("SNDK", 2, report_conditional=True)])
    for v in (watch, maybe):
        assert asc.cover_for(asc.view_sell_cover(v), "SNDK") is None     # outside item_covers
        d = td.decide(v, subject="SNDK")
        assert d["state"] == td.STATE_NO_TRIM, d


def test_a_name_that_is_not_the_subject_does_not_trigger_act_sells():
    assert td.decide(EXIT_VIEW, subject="OTHER")["state"] == td.STATE_NO_TRIM
    assert td.decide(EXIT_VIEW, subject="")["state"] == td.STATE_NO_TRIM
    assert td.decide(EXIT_VIEW, subject=None)["state"] == td.STATE_NO_TRIM


# -- 4. guard 1 through the REAL settlers ------------------------------------------------

def _settle(cards, cover):
    """The app's call order (app.py: A4 C3a-i `restore_deferred` / `strip_sale` in place of the old
    `reconcile_tuneup`, then `_db_tuneup_td` / `_db_tuneup_sn`)."""
    rec = {"cards": single_name_decision.strip_sale(
        single_name_decision.restore_deferred(cards, {})), "deferred_texts": {}}
    drv = tuneup_cover.reconcile_trim_drivers(rec["cards"], cover)
    sn = standing_trim_settle.settle_same_name(drv["cards"])
    return rec, drv, sn


COVERS = {"exit": {"SNDK": {"exit": True, "shares": None}},
          "shares_10": {"SNDK": {"exit": False, "shares": 10}},
          "partial_1": {"SNDK": {"exit": False, "shares": 1}},
          "none": {}}


@pytest.mark.parametrize("name", sorted(COVERS))
def test_stripped_beta_card_survives_every_settler_unannotated(name):
    cover = COVERS[name]
    beta, single = _beta_rec(trim_shares=7), _single_card("SNDK", 3)
    cards = td.strip_beta_sale([beta, single])
    before = copy.deepcopy(cards)
    rec, drv, sn = _settle(cards, cover)
    assert cards == before                                         # the settlers never mutate
    kept_beta = [c for c in sn["cards"] if c.get("type") == "beta"]
    assert len(kept_beta) == 1                                      # the beta card is kept
    assert "act_cover_note" not in kept_beta[0] and "same_name_note" not in kept_beta[0]
    # no settler note speaks about the beta card
    texts = list(rec["deferred_texts"].values()) + drv["notes"] + sn["notes"]
    assert not any("beta" in t.lower() for t in texts), texts
    # A4 C3a-i: the single-name card is never dropped for an Act sale (it states its decision),
    # and it is never settled against the beta trim
    assert not sn["notes"]
    assert any(c.get("type") == "single_name_concentration" for c in sn["cards"])


def test_the_raw_beta_card_is_what_the_settlers_would_have_dropped():
    # proof the strip matters: unstripped, an exit cover drops the beta card from Home
    beta = _beta_rec(trim_shares=7)
    drv = tuneup_cover.reconcile_trim_drivers([beta], COVERS["exit"])
    assert drv["cards"] == [] and drv["notes"]
    # and a same-name pair annotates / drops one of the two
    beta2 = _beta_rec(trim_shares=2)
    assert standing_trim_settle.same_name_annotations([beta2, _single_card("SNDK", 3)])


def test_strip_beta_sale_blanks_only_the_sale_fields():
    beta = _beta_rec()
    other = {"type": "sharpe", "priority": "HIGH", "tickers": ["A"]}
    plain = "not a dict"
    before = copy.deepcopy([beta, other])
    out = td.strip_beta_sale([beta, other, plain])
    assert [beta, other] == before                                  # input untouched
    assert out[0] is not beta and out[0]["subject"] is None and out[0]["trim_shares"] is None
    assert out[0]["beta_levers"]["trim"] is None and out[0]["beta_levers"]["add"] is None
    assert beta["beta_levers"]["trim"] is not None
    assert out[0]["tickers"] == beta["tickers"] and out[0]["root_tickers"] == beta["root_tickers"]
    assert out[1] is other and out[2] is plain                      # passed through as-is
    assert td.strip_beta_sale(None) == [] and td.strip_beta_sale("x") == []
    # a beta card with no beta_levers key gets none invented
    assert "beta_levers" not in td.strip_beta_sale([_beta_rec(levers=False)])[0]


def test_same_name_annotations_has_no_entry_at_the_stripped_beta_index():
    recs = [_beta_rec(trim_shares=2), _single_card("SNDK", 3)]
    assert 0 in standing_trim_settle.same_name_annotations(recs)           # raw: annotated
    assert standing_trim_settle.same_name_annotations(td.strip_beta_sale(recs)) == {}


# -- 5. guard 4: hold names come from the raw rec --------------------------------------

def _rank4_beta():
    rec = _beta_rec(subject="DDD")
    rec["root_tickers"] = [{"ticker": "AAA"}, {"ticker": "BBB"}, {"ticker": "CCC"}]
    return rec


def test_hold_names_equal_trim_target_tickers_including_a_fourth_ranked_subject():
    rec = _rank4_beta()
    assert td.beta_hold_names(rec) == tuple(trim_target_tickers(rec)) == ("AAA", "BBB", "CCC", "DDD")
    # stripped, the sold name is gone from `beta_levers`: this is why the NAMES are read from the raw rec
    assert td.beta_hold_names(td.strip_beta_sale([rec])[0]) == ("AAA", "BBB", "CCC")


def test_hold_names_match_the_grow_today_beta_block_set_and_never_sharpe():
    beta = _rank4_beta()
    sharpe = {"type": "sharpe", "priority": "MEDIUM", "title": "s",
              "root_tickers": [{"ticker": "EEE"}, {"ticker": "AAA"}]}
    targets = daily_briefing._trim_targets([beta, sharpe])
    beta_side = {k for k, v in targets.items() if v["reason"] == "beta"}
    assert set(td.beta_hold_names(beta)) == beta_side
    assert "EEE" not in td.beta_hold_names(beta) and td.beta_hold_names(sharpe) == ()
    view = td.beta_card_view(beta, td.decide(CLEAR_VIEW))
    assert "EEE" not in view["hold_line"] and "DDD" in view["hold_line"]


def test_hold_names_empty_for_anything_but_a_hot_beta_rec():
    assert td.beta_hold_names(None) == () and td.beta_hold_names("x") == ()
    assert td.beta_hold_names(_beta_rec(priority="LOW")) == ()
    assert td.beta_hold_names({"type": "ok_beta", "priority": "HIGH"}) == ()


def test_find_beta_rec():
    a, b = _beta_rec("LOW"), _beta_rec("MEDIUM")
    assert td.find_beta_rec([{"type": "sharpe", "priority": "HIGH"}, a, b]) is b
    assert td.find_beta_rec([a]) is None
    assert td.find_beta_rec(None) is None and td.find_beta_rec("x") is None
    assert td.find_beta_rec([None, 3, b]) is b


# -- 6. the no-sell invariant ----------------------------------------------------------

def _all_decisions():
    return [
        td.decide(None, unread=True),
        td.decide(OKTA_VIEW),
        td.decide(None, risk_off_done=["OKTA"]),
        td.decide(None),
        td.decide(CLEAR_VIEW, risk_off_unchecked=["x"]),
        {"state": td.STATE_UNCHECKED, "reason": "error", "text": td.UNCHECKED_ERROR_TEXT,
         "names": ()},
        td.decide(EXIT_VIEW, subject="SNDK"),
        td.decide(TRIM_VIEW, subject="SNDK"),
        td.decide(CLEAR_VIEW),
    ]


def _strings(view):
    return [v for k, v in view.items() if isinstance(v, str)]


@pytest.mark.parametrize("priority", ["HIGH", "MEDIUM"])
@pytest.mark.parametrize("shares", [None, 0, 7])
@pytest.mark.parametrize("called", [True, False, None])
def test_no_view_string_sells_or_sizes_anything(priority, shares, called):
    rec = _beta_rec(priority, shares)
    allowed = (f"{PORTFOLIO_BETA_ELEVATED:.1f}", f"{PORTFOLIO_BETA_CEILING:.1f}",
               str(RISK_OFF_TREND_MA), f"{RISK_OFF_VIX_LEVEL:g}")
    for dec in _all_decisions():
        for text in _strings(td.beta_card_view(rec, dec, called=called)):
            for bad in ("$", "**", " sh", "Sell ", "sell ≈"):
                assert bad not in text, (bad, text)
            rest = text.replace("S&P 500", "")           # the index's name, not a figure
            for a in allowed:
                rest = rest.replace(a, "")
            assert not re.search(r"\d", rest), text


# -- 7. the called line ----------------------------------------------------------------

def test_called_line_in_all_states_when_called_is_true_and_absent_otherwise():
    rec = _beta_rec()
    seen_states = set()
    for dec in _all_decisions():
        seen_states.add(dec["state"])
        assert td.beta_card_view(rec, dec, called=True)["called_line"] == td.CALLED_TEXT
        assert td.beta_card_view(rec, dec, called=False)["called_line"] is None
        assert td.beta_card_view(rec, dec)["called_line"] is None
    assert seen_states == {td.STATE_UNREAD, td.STATE_RISK_OFF, td.STATE_UNCHECKED,
                           td.STATE_ACT_SELLS, td.STATE_NO_TRIM}


@pytest.mark.parametrize("basis,want", [
    ("called", True), ("unread", None), (None, None), ("levered", False),
    ("unlevered", False), ("stale", False), (5, None),
])
def test_called_from_basis(basis, want):
    assert td.called_from_basis(basis) is want


# -- 8. the hold line ------------------------------------------------------------------

def test_hold_line_by_state():
    rec = _beta_rec()
    names = td.beta_hold_names(rec)
    assert names
    absent = [td.decide(None, unread=True), td.decide(None),
              {"state": td.STATE_UNCHECKED, "reason": "error", "text": td.UNCHECKED_ERROR_TEXT,
               "names": ()}]
    for dec in absent:
        assert td.beta_card_view(rec, dec)["hold_line"] is None, dec
    present = [td.decide(CLEAR_VIEW, risk_off_unchecked=["x"]), td.decide(OKTA_VIEW),
               td.decide(EXIT_VIEW, subject="SNDK"), td.decide(CLEAR_VIEW),
               td.decide(CLEAR_VIEW, risk_off_done=["OKTA"])]
    for dec in present:
        line = td.beta_card_view(rec, dec)["hold_line"]
        assert line == td.HOLD_TEXT.format(names=", ".join(names[:-1]) + " and " + names[-1]), dec
    # no names -> no line, even in a present state
    assert td.beta_card_view({"type": "beta", "priority": "HIGH"},
                             td.decide(CLEAR_VIEW))["hold_line"] is None


def test_measure_root_cause_refresh_and_state():
    hi = td.beta_card_view(_beta_rec("HIGH"), td.decide(CLEAR_VIEW))
    assert hi["measure"] == td.MEASURE_HIGH and hi["root_cause"] == td.ROOT_CAUSE_TEXT
    assert hi["state"] == td.STATE_NO_TRIM and hi["refresh"] is False
    assert hi["decision"] == td.NO_TRIM_TEXT
    med = td.beta_card_view(_beta_rec("MEDIUM"), td.decide(None, unread=True))
    assert med["measure"] == td.MEASURE_MEDIUM and med["refresh"] is True


@pytest.mark.parametrize("rec", [None, "x", {}, {"type": "beta", "priority": "LOW"},
                                 {"type": "sharpe", "priority": "HIGH"}, _beta_rec("LOW")])
@pytest.mark.parametrize("called", [True, False, None])
def test_no_hot_beta_rec_means_no_decision_beside_no_measure(rec, called):
    # N4: a decision with no measure beside it is never shown, whatever `decide` said
    for dec in _all_decisions():
        v = td.beta_card_view(rec, dec, called=called)
        assert v == {"state": td.STATE_UNCHECKED, "decision": td.UNCHECKED_ERROR_TEXT,
                     "measure": None, "root_cause": None, "hold_line": None,
                     "called_line": td.CALLED_TEXT if called is True else None,
                     "refresh": False}


# -- 9. never raises -------------------------------------------------------------------

@pytest.mark.parametrize("bad", [None, "x", [], 7, {"state": "act", "active": "bad"},
                                 {"state": "act", "active": [None, 3, "x"], "collapsed": "bad"}])
def test_decide_never_raises(bad):
    for kw in ({}, {"subject": "SNDK"}, {"unread": False, "risk_off_done": [None, 3]},
               {"risk_off_unchecked": 5}):
        d = td.decide(bad, **kw)
        assert isinstance(d["text"], str) and d["state"] in {
            td.STATE_UNREAD, td.STATE_RISK_OFF, td.STATE_UNCHECKED, td.STATE_ACT_SELLS,
            td.STATE_NO_TRIM}


@pytest.mark.parametrize("rec", [None, "x", [], {"type": "beta", "root_tickers": "bad"},
                                 {"type": "beta", "priority": "HIGH", "beta_levers": "bad"}])
@pytest.mark.parametrize("dec", [None, "bad", {}, {"state": 5, "text": None}, {"text": 7},
                                 td.decide(CLEAR_VIEW)])
def test_beta_card_view_never_raises(rec, dec):
    v = td.beta_card_view(rec, dec, called="yes")
    assert isinstance(v["decision"], str) and v["decision"]
    assert set(v) == {"state", "decision", "measure", "root_cause", "hold_line", "called_line",
                      "refresh"}


def test_malformed_decision_reads_as_the_error_text():
    assert td.beta_card_view(_beta_rec(), {"text": 7})["decision"] == td.UNCHECKED_ERROR_TEXT
    assert td.beta_card_view(_beta_rec(), None)["decision"] == td.UNCHECKED_ERROR_TEXT


def test_the_decider_never_mutates_its_inputs():
    v = copy.deepcopy(ROOT_VIEW)
    before = copy.deepcopy(v)
    td.decide(v, subject="SNDK", risk_off_unchecked=["x"], risk_off_done=["OKTA"])
    td.risk_off_names(v)
    assert v == before


def test_module_is_pure_and_hardcodes_no_threshold():
    import ast
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "stock_analyzer" / "tuneup_decision.py"
           ).read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import)
                for a in n.names}
    imported |= {(n.module or "").split(".")[0] for n in ast.walk(tree)
                 if isinstance(n, ast.ImportFrom)}
    assert not imported & {"streamlit", "requests", "yfinance", "pandas", "supabase"}, imported
    nums = [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, (int, float))
            and not isinstance(n.value, bool)]
    # no float and no multi-digit int: every boundary value is imported from constants.py
    assert not [v for v in nums if isinstance(v, float) or abs(v) >= 10], nums


# -- 10. verified_view: the time-context matrix, with parity ---------------------------

def _vkw(view, **over):
    kw = dict(reduce_state="ready", session_brief_offline=False, freshness=cf.FRESH,
              built_date="2026-12-22", today=date(2026, 12, 22), view=view)
    kw.update(over)
    return kw


def _parity(view, expect_view, **over):
    kw = _vkw(view, **over)
    got = asm.verified_view(**kw)
    cov = asm.verified_sell_cover(**kw)
    assert (got is None) == (cov is None)                 # None exactly when the cover is None
    if expect_view:
        assert got is view
        assert cov == asc.view_sell_cover(view)
    else:
        assert got is None and cov is None


def test_verified_view_returns_the_view_when_every_leg_holds():
    _parity(EXIT_VIEW, True)
    _parity(CLEAR_VIEW, True)                              # checked and clean is still a view


@pytest.mark.parametrize("built,today", [
    ("2026-12-24", date(2026, 12, 26)),                    # built Thursday, visited Saturday
    ("2027-03-12", date(2027, 3, 14)),                     # built Friday, visited on the DST change Sunday
    ("2026-12-22", date(2026, 12, 23)),                    # built yesterday
    ("2026-12-23", date(2026, 12, 22)),                    # built "tomorrow" (a clock mismatch)
])
def test_verified_view_is_none_when_built_on_another_day(built, today):
    _parity(EXIT_VIEW, False, built_date=built, today=today)


def test_verified_view_after_hours_datetime_still_matches_the_et_date():
    after = datetime(2026, 12, 22, 20, 30, tzinfo=_ET)
    _parity(EXIT_VIEW, True, today=after)
    _parity(EXIT_VIEW, True, built_date=date(2026, 12, 22), today=after)


@pytest.mark.parametrize("over", [
    dict(freshness=cf.STALE), dict(freshness=cf.ABSENT), dict(freshness=None),
    dict(reduce_state="offline"), dict(reduce_state="missing"), dict(reduce_state=None),
    dict(session_brief_offline=True),
    dict(built_date=None), dict(built_date="garbage"), dict(today=None), dict(today="2026-12-22"),
])
def test_verified_view_is_none_when_any_gate_leg_fails(over):
    _parity(EXIT_VIEW, False, **over)


@pytest.mark.parametrize("bad", [None, OFFLINE_VIEW, "x", [], {"state": "offline"}])
def test_verified_view_is_none_for_an_offline_view(bad):
    _parity(bad, False)


def test_verified_view_and_the_cover_never_mutate_the_view():
    v = copy.deepcopy(EXIT_VIEW)
    before = copy.deepcopy(v)
    asm.verified_view(**_vkw(v))
    asm.verified_sell_cover(**_vkw(v))
    assert v == before


def test_verified_view_feeds_decide_without_a_second_verification():
    # the guard-6 shape: the Risk Analysis card hands decide() the verified view (or None)
    ok = asm.verified_view(**_vkw(OKTA_VIEW))
    assert td.decide(ok)["state"] == td.STATE_RISK_OFF
    stale = asm.verified_view(**_vkw(OKTA_VIEW, freshness=cf.STALE))
    assert td.decide(stale)["state"] == td.STATE_UNCHECKED


# =====================================================================================
# A4 C1 step 2: the app.py wiring (Home + Risk Analysis). app.py has no unit tests, so the
# two Risk Analysis helpers are EXECUTED here (cut out of app.py by AST, run against a stubbed
# session) and the render wiring is pinned by source order.
# =====================================================================================

import ast as _ast                                   # noqa: E402
from functools import lru_cache as _lru_cache        # noqa: E402
from pathlib import Path as _Path                    # noqa: E402
from types import SimpleNamespace as _NS             # noqa: E402

import pandas as _pd                                 # noqa: E402

from stock_analyzer import account_cash_state as _acs   # noqa: E402
from stock_analyzer import act_today_view as _atv       # noqa: E402
from stock_analyzer import home_currency as _hc         # noqa: E402
from stock_analyzer import stale_withhold as _sw        # noqa: E402
from stock_analyzer.util import get_or_offline as _goo  # noqa: E402
from tests._ast_cache import shared_tree as _shared_tree, source_segment as _source_segment  # noqa: E402

_APP = _Path(__file__).resolve().parents[1] / "app.py"
_TODAY = date(2026, 12, 22)
_NOW = datetime(2026, 12, 22, 21, 0, tzinfo=_ET)       # 21:00 ET = already 23 Dec in UTC


def _app_src() -> str:
    return _APP.read_text(encoding="utf-8")


@_lru_cache(maxsize=None)
def _app_func(name: str) -> str:
    tree = _shared_tree(_APP)
    node = next(n for n in tree.body if isinstance(n, _ast.FunctionDef) and n.name == name)
    return _source_segment(_app_src(), node)


def _page_block(start_marker: str) -> str:
    src = _app_src()
    a = src.index(start_marker)
    b = src.index('\nelif page == "', a + 10)
    return src[a:b]


_BETA_REC = {"type": "beta", "priority": "HIGH", "title": "Portfolio Beta 1.80",
             "root_tickers": [{"ticker": "SNDK", "value": 2.0, "label": "x"}],
             "beta_levers": {"target": 1.3, "trim": {"ticker": "SNDK"}}}


def _session(*, built=_TODAY, epoch=3, stamp=3, act=None, brief_extra=None, reduce_calls=None,
             brief_offline=False, bundle_offline=False, memo=True):
    pe = _pd.DataFrame([{"Ticker": "SNOW", "Gap to Stop (%)": 10.0, "Stop": 45.0}])
    brief = {"act_today": list(act or []), "review_list": [], **(brief_extra or {})}
    # A6 C2: a CURRENT book: the live holdings are the ones the memo was built for.
    hrows = [{"Ticker": "SNOW", "Shares": 10.0, "Avg Cost ($)": 50.0, "Asset Type": "Stock"}]
    s = {
        "holdings_df": _pd.DataFrame(hrows),
        "_reduce_calls": {} if reduce_calls is None else reduce_calls,
        "_daily_brief_offline": brief_offline,
        "_coord_epoch": epoch,
        "_coord_stamps": {"_reduce_calls": stamp},
        "_port_df_enriched": pe,
        "_live_prices": {},
    }
    if memo:
        s["_home_synth_cache"] = {
            "date": None if built is None else built.isoformat(),
            "epoch": epoch,
            "book_sig": _hc.holdings_signature(hrows),
            "bundle": {"_daily_brief": brief, "_daily_brief_offline": bundle_offline},
        }
    return s


def _ns(session, *, cash_rec=None, cash_boom=False, view_fn=None):
    def _load_cash():
        if cash_boom:
            raise RuntimeError("db down")
        return cash_rec
    ns = {
        "st": _NS(session_state=session),
        "_get_or_offline": _goo,
        "act_today_view": view_fn or _atv.act_today_view,
        "act_sell_mention": asm,
        "act_sell_cover": asc,
        "coord_freshness": cf,
        "stale_withhold": _sw,      # A6 C2: the read now splits on the book state
        "pd": _pd,
        "tuneup_decision": td,
        "standing_trim_settle": standing_trim_settle,
        "account_cash_state": _acs,
        "db": _NS(load_account_cash_or_none=_load_cash),
        "ACCOUNT_CASH_STALE_DAYS": 7,
        "_today_et": lambda: _TODAY,
        "_now_et": lambda: _NOW,
    }
    for fn in ("_coord_cache_state", "_coord_epoch", "_holdings_pairs_sig", "_live_book_sig",
               "_current_book_state", "_frame_current", "_verified_act_today_read",
               "_verified_act_today_sell_cover", "_beta_card_called", "_ra_beta_decision",
               "_ra_beta_card_view"):
        exec(compile(_app_func(fn), "<app.py>", "exec"), ns)
    return ns


# -- C1.2b: _verified_act_today_read exposes WHY there is no view ---------------------

def test_read_returns_the_view_and_the_brief_when_every_leg_holds():
    ns = _ns(_session(act=[_ro("OKTA", 2)], brief_extra={"risk_off_done_tickers": ["ABC"]}))
    got = ns["_verified_act_today_read"]()
    assert got["why"] is None
    assert td.risk_off_names(got["view"]) == ("OKTA",)
    assert got["brief"]["risk_off_done_tickers"] == ["ABC"]


@pytest.mark.parametrize("name,kw", [
    ("a trade logged after the build", dict(epoch=4, stamp=3)),
    ("the reduce cache was never stamped", dict(stamp=None)),
    ("memo from yesterday", dict(built=_TODAY - timedelta(days=1))),
    ("memo from a Friday seen on a Tuesday", dict(built=date(2026, 12, 18))),
    ("memo with no date", dict(built=None)),
    # A6 C2: no Home build yet this session reads UNREAD (stale_withhold.book_state):
    # "stale" with Refresh offered, so the owner is sent to Home, which builds it.
    ("no memo at all", dict(memo=False)),
])
def test_read_says_stale_for_the_freshness_and_built_date_legs(name, kw):
    s = _session(act=[_ro("OKTA", 2)], **kw)
    if kw.get("stamp", 0) is None:
        s["_coord_stamps"] = {}
    got = _ns(s)["_verified_act_today_read"]()
    assert got["view"] is None and got["why"] == "stale", name
    assert got["brief"] is None, name         # an unverified Brief never feeds a decision


@pytest.mark.parametrize("name,kw", [
    ("the session's Brief failed", dict(brief_offline=True)),
    ("the memo's bundle is the offline stub", dict(bundle_offline=True)),
])
def test_read_says_offline_when_the_brief_or_view_could_not_be_built(name, kw):
    got = _ns(_session(act=[_ro("OKTA", 2)], **kw))["_verified_act_today_read"]()
    assert got["view"] is None and got["why"] == "offline", name
    assert got["brief"] is None, name


def test_read_unpublished_reduce_cache_is_stale_and_a_published_none_is_offline():
    # A6 C2: a reduce cache never published this session reads UNREAD ("stale", Refresh
    # offered); a published None means Home's producer failed: "offline", no Refresh.
    s = _session(act=[_ro("OKTA", 2)])
    del s["_reduce_calls"]
    got = _ns(s)["_verified_act_today_read"]()
    assert got["view"] is None and got["why"] == "stale"
    s = _session(act=[_ro("OKTA", 2)])
    s["_reduce_calls"] = None
    got = _ns(s)["_verified_act_today_read"]()
    assert got["view"] is None and got["why"] == "offline"


def test_read_offline_wins_over_stale_when_both_hold():
    got = _ns(_session(act=[_ro("OKTA", 2)], brief_offline=True, epoch=4, stamp=3)
              )["_verified_act_today_read"]()
    assert got["why"] == "offline"


def test_read_is_none_and_never_raises_when_the_view_build_fails(caplog):
    def boom(**_kw):
        raise RuntimeError("view build failed")
    with caplog.at_level("WARNING"):
        got = _ns(_session(act=[_ro("OKTA", 2)]), view_fn=boom)["_verified_act_today_read"]()
    assert got is None
    assert any("Act Today sell cross-check failed" in r.getMessage() for r in caplog.records)


def test_the_cover_accessor_is_unchanged_over_the_read():
    ns = _ns(_session(act=[_stop("SNDK")]))
    assert ns["_verified_act_today_sell_cover"]() == {"SNDK": {"exit": True, "shares": None}}
    for kw in (dict(epoch=4, stamp=3), dict(brief_offline=True), dict(memo=False)):
        assert _ns(_session(act=[_stop("SNDK")], **kw))["_verified_act_today_sell_cover"]() is None
    assert _ns(_session(act=[_ro("OKTA", 2)]), view_fn=lambda **_k: 1 / 0
               )["_verified_act_today_sell_cover"]() is None


# -- C1.4: the Risk Analysis card's decision, executed -------------------------------

def _ra(session, rec=_BETA_REC, gross=100_000.0, **kw):
    return _ns(session, **kw)["_ra_beta_card_view"](rec, gross)


def test_ra_stale_read_is_the_unread_state_with_a_refresh_button():
    v = _ra(_session(act=[_ro("OKTA", 2)], epoch=4, stamp=3))
    assert v["state"] == td.STATE_UNREAD and v["refresh"] is True
    assert v["decision"] == td.UNREAD_TEXT


@pytest.mark.parametrize("name,kw", [
    ("offline reduce cache", dict(reduce_calls=None)),     # replaced below with a None cache
    ("offline session Brief", dict(brief_offline=True)),
    ("offline bundle", dict(bundle_offline=True)),
])
def test_ra_offline_read_is_unchecked_view_text_never_unread(name, kw):
    s = _session(act=[_ro("OKTA", 2)], **{k: v for k, v in kw.items() if k != "reduce_calls"})
    if "reduce_calls" in kw:
        s["_reduce_calls"] = None
    v = _ra(s)
    assert v["state"] == td.STATE_UNCHECKED, name
    assert v["decision"] == td.UNCHECKED_VIEW_TEXT, name
    assert v["refresh"] is False, name                    # no refresh button for an offline read


def test_ra_no_memo_is_the_unread_state_with_a_refresh_button():
    # A6 C2: no Home build yet this session is UNREAD, not offline: Refresh sends the
    # owner to Home, which builds the read.
    v = _ra(_session(act=[_ro("OKTA", 2)], memo=False))
    assert v["state"] == td.STATE_UNREAD and v["refresh"] is True


def test_ra_a_failed_view_build_is_unchecked_view_text_never_unread():
    v = _ra(_session(act=[_ro("OKTA", 2)]), view_fn=lambda **_k: 1 / 0)
    assert v["state"] == td.STATE_UNCHECKED and v["decision"] == td.UNCHECKED_VIEW_TEXT
    assert v["refresh"] is False


def test_ra_offline_read_ignores_a_done_list_from_an_unverified_brief():
    # the Brief on an offline / stale read is never trusted for "already sold"
    s = _session(act=[], brief_offline=True, brief_extra={"risk_off_done_tickers": ["OKTA"]})
    assert _ra(s)["decision"] == td.UNCHECKED_VIEW_TEXT


def test_ra_verified_read_decides_from_the_view_and_the_brief():
    assert _ra(_session(act=[_ro("OKTA", 2)]))["state"] == td.STATE_RISK_OFF
    assert _ra(_session(act=[], brief_extra={"risk_off_done_tickers": ["OKTA"]})
               )["state"] == td.STATE_RISK_OFF
    assert _ra(_session(act=[], brief_extra={"risk_off_unchecked": "regime_unread"})
               )["state"] == td.STATE_UNCHECKED
    assert _ra(_session(act=[], brief_extra={"risk_off_done_tickers": None}))["state"] \
        == td.STATE_NO_TRIM


def test_ra_act_sells_the_subject_is_read_from_the_rec_subject():
    v = _ra(_session(act=[_stop("SNDK")]))
    assert v["state"] == td.STATE_ACT_SELLS


def test_ra_called_line_from_a_strict_cash_read():
    rec = {"cash_balance": -150_000.0, "updated_at": "2026-12-20T15:00:00+00:00"}
    assert _ra(_session(), cash_rec=rec)["called_line"] == td.CALLED_TEXT
    assert _ra(_session(), cash_rec=None)["called_line"] is None          # unread: no claim
    assert _ra(_session(), cash_rec={})["called_line"] is None            # unset: not called
    assert _ra(_session(), cash_boom=True)["called_line"] is None         # a raising read: no claim


def test_ra_no_hot_beta_rec_is_never_a_bare_decision():
    v = _ra(_session(), rec=None)
    assert v["state"] == td.STATE_UNCHECKED and v["decision"] == td.UNCHECKED_ERROR_TEXT


# -- C1.3 / C1.4 / C1.5 / C1R wiring pins (source order) -----------------------------

def test_home_strips_the_beta_sale_after_decide_and_before_the_settlers():
    src = _app_src()
    d = src.index("_db_beta_dec = tuneup_decision.decide(")
    s = src.index("_db_tuneup = tuneup_decision.strip_beta_sale(_db_tuneup)", d)
    r = src.index("single_name_decision.restore_deferred(", d)     # A4 C3a-i (was `reconcile_tuneup`)
    assert d < s < r
    assert s < src.index("single_name_decision.strip_sale(", d)
    assert src.index("tuneup_cover.reconcile_trim_drivers(_db_tuneup", d) > s
    assert src.index("standing_trim_settle.settle_same_name(_db_tuneup)", d) > s
    # the rec the decision reads is the RAW advisor list (the G-01 hold names, guard 4)
    assert "tuneup_decision.find_beta_rec(_risk_advisor_recs)" in src[d - 600:d]
    assert re.search(r"_db_beta_dec = tuneup_decision\.decide\(\s*_act_view,", src)
    assert 'risk_off_done=_get_or_offline(_daily_brief, "risk_off_done_tickers")' in src[d:s]
    assert 'risk_off_unchecked=_get_or_offline(_daily_brief, "risk_off_unchecked")' in src[d:s]


def test_home_beta_branch_renders_the_view_never_the_card_recommendation():
    src = _app_src()
    a = src.index('if _tu.get("type") == "beta" and isinstance(_db_beta_view, dict):')
    b = src.index("continue", a)
    seg = src[a:b]
    for banned in ("recommendation", "trim_shares", "subject", "_md_bold"):
        assert banned not in seg, banned
    for needle in ("_db_beta_view['decision']", '_db_beta_view["measure"]',
                   '_db_beta_view["hold_line"]', '_db_beta_view["called_line"]',
                   "st.error(", "_home_unpriced_sell_note"):
        assert needle in seg, needle
    # every interpolation of the card is escaped, the title included
    assert "_safe_html(_tu.get('title'" in seg or '_safe_html(_tu.get("title"' in seg


def test_home_strict_cash_read_has_no_lenient_sibling():
    seg = _app_func("_beta_card_called")
    assert "db.load_account_cash_or_none()" in seg and "load_account_cash()" not in seg
    assert "account_cash_state.resolve_basis(" in seg
    assert "tuneup_decision.called_from_basis(" in seg


def test_risk_analysis_loop_has_no_beta_sale_left():
    page = _page_block('elif page == "🔗 Risk Analysis":')
    for gone in ("risk_analysis_beta_line", "leverage_side_effect", "_bl_trim", "_bl_effect",
                 "_bl_acct_cash", "UNREAD_TRIM_CAPTION", "Risk Analysis beta Act Today cross-check",
                 "trimming remains"):
        assert gone not in page, gone
    flat = re.sub(r"\s+", " ", page)
    assert "same_name_annotations( tuneup_decision.strip_beta_sale(_sorted_recs))" in flat
    assert "same_name_annotations(_sorted_recs)" not in flat
    assert '_rtype in ("beta", "single_name_concentration")' not in page
    assert 'if _rtype == "single_name_concentration":' in page
    assert "_ra_beta_card_view(" in page


def test_risk_analysis_beta_card_renders_the_view_and_never_the_rec_sale_text():
    page = _page_block('elif page == "🔗 Risk Analysis":')
    a = page.index("_ra_beta_card_view(")
    assert '_render_stale_refresh("ra_beta_unread")' in page
    # the one refresh button (`_render_stale_refresh`) routes through _pending_page, never nav_page
    i = page.index('_render_stale_refresh("ra_beta_unread")')
    assert "nav_page" not in page[i:i + 400]
    assert 'st.button("🔄 Refresh from Home"' not in page
    for needle in ('_rbv["decision"]', "_rbv['root_cause']", '_rbv["hold_line"]',
                   '_rbv["called_line"]', "_ra_beta_card_view(_ra_beta_rec, total_val)"):
        assert needle in page, needle
    # A4 C2: no card carries a 'Why this matters' lens any more (the advisor lens text is gone)
    assert "Why this matters" not in page and '_rec.get("institutional_lens")' not in page
    assert "_rec['institutional_lens']" not in page
    assert a >= 0


def test_the_standing_quality_wording_is_gone_from_app_py():
    src = _app_src()
    assert "standing quality — not time-sensitive" not in src
    assert "not on the clock" not in src
    assert "Not* time-sensitive" not in src


def test_risk_analysis_metric_tiles_state_priority_not_a_call_to_act():
    page = _page_block('elif page == "🔗 Risk Analysis":')
    assert '"🔴 Act Today"' not in page and '"🟡 Watch"' not in page
    # A4 C2: the tile labels come from `risk_card_decision.plan_tile_labels` (never the 🔴 tier)
    assert "risk_card_decision.plan_tile_labels()" in page
    assert '"🔴 High"' not in page and '"🟡 Elevated"' not in page
    assert "Requires attention this week" not in page
    assert "Review before next rebalance" not in page


def test_g01_and_g02_wording_states_the_hold_not_a_trim_to_resolve():
    src = _app_src()
    assert "Resolve in 🔗 Risk Analysis → Action Plan before adding" not in src
    assert "aren't verified against active trim calls" not in src
    assert "aren't checked against today's portfolio-risk holds" in src
    assert "Add Held — Portfolio Risk Driver (G-01)" in src
    assert "Rebalance ADD Held — Portfolio Risk Driver" in src


# -- risk_off_held (lane B RiskOffCompounds C2 key `risk_off_held_tickers`) ----------------

def test_held_only_day_reads_held_never_sold():
    # the pace holds after a sale of ANY size (held review B1): never "already sold"
    d = td.decide(CLEAR_VIEW, risk_off_held=["sndk"])
    assert (d["state"], d["reason"]) == (td.STATE_RISK_OFF, "held")
    assert d["names"] == ("SNDK",)
    assert d["text"] == td.RISK_OFF_HELD_TEXT.format(names="SNDK")
    assert "sold." not in d["text"] and "already" not in d["text"]


def test_done_and_held_are_worded_apart_done_first():
    d = td.decide(CLEAR_VIEW, risk_off_done=["OKTA"], risk_off_held=["okta", "ANT"])
    assert d["reason"] == "done_held"
    assert d["names"] == ("OKTA", "ANT")
    assert d["text"] == td.RISK_OFF_DONE_HELD_TEXT.format(done="OKTA", held="ANT")
    # a held name that is also done reads done only
    d = td.decide(CLEAR_VIEW, risk_off_done=["OKTA"], risk_off_held=["okta"])
    assert (d["reason"], d["text"]) == ("done", td.RISK_OFF_DONE_TEXT.format(names="OKTA"))


def test_held_none_or_empty_makes_no_claim():
    for held in (None, [], "SNDK", {"SNDK": 1}):
        assert td.decide(CLEAR_VIEW, risk_off_held=held)["state"] == td.STATE_NO_TRIM, held
    # a done list still decides when the held list couldn't be read
    d = td.decide(CLEAR_VIEW, risk_off_done=["OKTA"], risk_off_held=None)
    assert d["names"] == ("OKTA",)


def test_held_never_outranks_a_live_risk_off_card_or_an_unreadable_view():
    assert td.decide(OKTA_VIEW, risk_off_held=["SNDK"])["reason"] == "act"
    assert td.decide(OFFLINE_VIEW, risk_off_held=["SNDK"])["state"] == td.STATE_UNCHECKED
    assert td.decide(None, risk_off_held=["SNDK"])["state"] == td.STATE_UNCHECKED
    assert td.decide(CLEAR_VIEW, unread=True, risk_off_held=["SNDK"])["state"] == td.STATE_UNREAD


def test_both_app_callers_pass_the_held_list():
    src = _APP.read_text(encoding="utf-8")
    assert src.count('risk_off_held=_get_or_offline(_rb_brief, "risk_off_held_tickers")') == 1
    assert src.count('risk_off_held=_get_or_offline(_daily_brief, "risk_off_held_tickers")') == 1

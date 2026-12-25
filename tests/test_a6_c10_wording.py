"""A6 C10a (lead, failing first; spec c:/tmp/a6_handoff/a6_c10_spec.md, Opus planner 2026-12-24): the A4
modules (tuneup_decision, risk_card_decision, single_name_decision, signals_card_decision) state a withheld
decision through ONE wording source, `stale_withhold.text(reason, noun=...)`, and the 🔗 Risk Analysis page
passes them `stale_withhold.unread_reason(read)` ("changed" / "unread" / None) instead of a bare truthy flag.

Groups follow the spec's section 4 (C10a only; groups 14-16 are C10b):
 1 withheld_reason   2 unread_reason   3 tuneup   4 risk cards   5 banner_view(withheld=)
 6 single-name       7 signals          8 UNREAD end to end   9 one source   10 text() byte pins
 11 phrase guard     12 app.py wiring   13 import order

Group 12 (app.py wiring) turns green only after the app.py leg of C10a lands (lane B holds app.py right now).
Everything else is pure and turns green with the stock_analyzer/ leg alone. Several tests (the byte pins on
`text()`, the "not unread" legs, the CURRENT / OFFLINE legs) pass already: they pin behaviour that must not
change."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from stock_analyzer import risk_card_decision as rcd
from stock_analyzer import signals_card_decision as scd
from stock_analyzer import single_name_decision as snd
from stock_analyzer import stale_withhold as sw
from stock_analyzer import tuneup_decision as td
from tests.test_stale_withhold_c1b import _act, _book, _read_rows  # noqa: F401
from tests.test_tuneup_decision import ROOT_VIEW

_ROOT = Path(__file__).resolve().parent.parent
_APP = (_ROOT / "app.py").read_text(encoding="utf-8")

_REASONS = ("changed", "unread")
_EXIT = {"exit": True, "shares": None}

# the same phrase list the antipattern gate uses (DISCLAIMER_TEXT), with a local fallback
try:
    _spec = importlib.util.spec_from_file_location("check_antipatterns_c10",
                                                   _ROOT / "scripts" / "check_antipatterns.py")
    _ca = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_ca)
    _DISCLAIMERS = tuple(_ca._DISCLAIMER_PHRASES)
except Exception:  # pragma: no cover - fallback only
    _DISCLAIMERS = ("awareness only", "informational only", "not investment advice")
assert _DISCLAIMERS


# ── fixtures ─────────────────────────────────────────────────────────────────────────────────────

def _read(state, why=None, view=None):
    """A read with a known book (the shape `_verified_act_today_read()` returns)."""
    return {"view": view, "why": why, "book": _book(state, None, None), "partial": None}


_UNREAD_READ = _read(sw.UNREAD, why="stale")
_CURRENT_READ = _read(sw.CURRENT)
_OFFLINE_READ = _read(sw.OFFLINE, why="offline")


def _card(kind, t="AAA", shares=100, weight=19.0):
    return {"type": kind, "ticker": t, "weight": weight, "shares": shares,
            "earnings_days": None, "n_positions": 10, "price": 100.0}


def _beta_rec(priority="HIGH", subject="SNDK"):
    return {"type": "beta", "priority": priority, "title": "Beta", "subject": subject,
            "trim_shares": 7, "tickers": [subject, "ANT"],
            "root_tickers": [{"ticker": "ANT"}, {"ticker": "CRWD"}, {"ticker": "OKTA"}],
            "beta_levers": {"trim": {"ticker": subject, "shares": 7}, "add": None}}


_ALL = {"beta": 1.0, "ann_volatility": 10.0, "sharpe": 1.0, "max_drawdown": -5.0,
        "var_95_pct": -2.0, "cvar_95_pct": -2.5}


def _pr(**kw):
    return {**_ALL, **kw}


_HOT_RECS = [
    {"type": "beta", "priority": "HIGH", "title": "T-beta", "root_tickers": [{"ticker": "AAA"}]},
    {"type": "sharpe", "priority": "MEDIUM", "title": "T-sh", "root_tickers": [{"ticker": "AAA"}]},
    {"type": "drawdown", "priority": "HIGH", "title": "T-dd", "root_tickers": [{"ticker": "BBB"}]},
]


def _banner_cases():
    """(recs, decisions, beta_view, port_risk) fixtures the banner is checked over."""
    bv = td.beta_card_view(_beta_rec(), td.decide(None))
    return [
        pytest.param(None, {}, None, _pr(), id="recs-none"),
        pytest.param([], {}, None, _pr(), id="recs-empty"),
        pytest.param(_HOT_RECS, rcd.decide_cards(_HOT_RECS, {"AAA": _EXIT}), bv, _pr(), id="hot"),
        pytest.param([], {}, None, _pr(beta=None), id="unmeasured-beta"),
        pytest.param(_HOT_RECS, rcd.decide_cards(_HOT_RECS, {}), bv, None, id="hot-unmeasured"),
    ]


class _BoomBool:
    def __bool__(self):
        raise RuntimeError("no truth value")


class _BoomGetRead(dict):
    def get(self, *a, **k):
        raise RuntimeError("boom")


# ── 1. withheld_reason ───────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("flag", ["changed", "unread"])
def test_withheld_reason_passes_a_reason_string_through(flag):
    assert sw.withheld_reason(flag) == flag


@pytest.mark.parametrize("flag", [None, False, 0, "", np.False_])
def test_withheld_reason_reads_a_false_flag_as_not_withheld(flag):
    assert sw.withheld_reason(flag) is None


@pytest.mark.parametrize("flag", [True, 1, np.True_, "current", "offline", "x", [1]])
def test_withheld_reason_reads_any_other_truthy_value_as_changed(flag):
    assert sw.withheld_reason(flag) == "changed"


def test_withheld_reason_with_a_raising_truth_value_fails_closed():
    assert sw.withheld_reason(_BoomBool()) == "changed"


# ── 2. unread_reason ─────────────────────────────────────────────────────────────────────────────

_BOOK_TO_REASON = {sw.CHANGED: "changed", sw.UNREAD: "unread", sw.CURRENT: None, sw.OFFLINE: None}


@pytest.mark.parametrize("state", list(_BOOK_TO_REASON))
@pytest.mark.parametrize("why", [None, "stale", "offline"])
@pytest.mark.parametrize("view", [None, {"state": "ok", "active": [], "resolved": []}])
def test_unread_reason_follows_the_books_state_not_the_why(state, why, view):
    r = sw.unread_reason(_read(state, why=why, view=view))
    assert r == _BOOK_TO_REASON[state]
    assert r not in ("current", "offline")


@pytest.mark.parametrize("read", [None, "x", {}, 5, [], {"book": None}, {"book": {"state": "zzz"}}])
def test_unread_reason_with_no_known_book_and_no_stale_why_is_none(read):
    assert sw.unread_reason(read) is None


@pytest.mark.parametrize("read", [{"why": "stale"}, {"why": "stale", "book": 5},
                                  {"why": "stale", "book": {"state": "zzz"}, "view": None}])
def test_unread_reason_legacy_stale_read_with_no_book_fails_closed_to_changed(read):
    assert sw.unread_reason(read) == "changed"


def test_unread_reason_never_raises_and_an_exception_reads_changed():
    assert sw.unread_reason(_BoomGetRead(why="stale")) == "changed"


# ── 3. tuneup_decision ───────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("r", _REASONS)
def test_tuneup_unread_text_comes_from_stale_withhold(r):
    d = td.decide(ROOT_VIEW, subject="SNDK", risk_off_unchecked=["X"], risk_off_done=["OKTA"],
                  unread=r)
    assert d == {"state": "unread", "reason": "stale", "text": sw.text(r, noun="beta"),
                 "names": ()}


def test_tuneup_unread_true_reads_the_changed_text():
    d = td.decide(ROOT_VIEW, subject="SNDK", risk_off_unchecked=["X"], risk_off_done=["OKTA"],
                  unread=True)
    assert d == {"state": "unread", "reason": "stale", "text": sw.text("changed", noun="beta"),
                 "names": ()}


@pytest.mark.parametrize("flag", [None, False])
def test_tuneup_a_false_or_missing_flag_is_not_unread(flag):
    assert td.decide(ROOT_VIEW, subject="SNDK", unread=flag)["state"] != "unread"


@pytest.mark.parametrize("r", _REASONS)
def test_tuneup_beta_card_view_offers_the_refresh_and_no_hold_line(r):
    v = td.beta_card_view(_beta_rec(), td.decide(None, unread=r))
    assert v["state"] == "unread" and v["refresh"] is True and v["hold_line"] is None
    assert v["decision"] == sw.text(r, noun="beta")


@pytest.mark.parametrize("r", _REASONS)
def test_tuneup_ok_beta_caption_is_the_withheld_text_alone(r):
    assert rcd.ok_caption({"type": "ok_beta"}, beta_decision=td.decide(None, unread=r)) \
        == sw.text(r, noun="beta")


# ── 4. risk_card_decision.decide_card / decide_cards ─────────────────────────────────────────────

@pytest.mark.parametrize("r", _REASONS)
@pytest.mark.parametrize("rtype,noun", [("sharpe", "Sharpe"), ("drawdown", "drawdown")])
def test_card_unread_text_comes_from_stale_withhold(rtype, noun, r):
    d = rcd.decide_card(rtype, ["aaa", "BBB"], {}, unread=r)
    assert d["state"] == "unread" and d["reason"] == "stale"
    assert d["text"] == sw.text(r, noun=noun)
    assert d["hold_line"] is None and d["names"] == ("AAA", "BBB")


@pytest.mark.parametrize("flag", [None, False])
@pytest.mark.parametrize("rtype", ["sharpe", "drawdown"])
def test_card_a_false_or_missing_flag_is_not_unread(rtype, flag):
    assert rcd.decide_card(rtype, ["AAA"], {}, unread=flag)["state"] != "unread"


@pytest.mark.parametrize("rtype", ["volatility", "tail_risk"])
@pytest.mark.parametrize("flag", [True, "changed", "unread", None, "x"])
def test_card_no_rule_text_is_the_same_for_every_unread_value(rtype, flag):
    base = rcd.decide_card(rtype, ["AAA"], {}, unread=False)
    assert base["state"] == "no_rule"
    assert rcd.decide_card(rtype, ["AAA"], {}, unread=flag) == base


def test_decide_cards_carries_the_reason_to_each_card():
    items = [{"type": "sharpe", "priority": "HIGH", "root_tickers": [{"ticker": "AAA"}]},
             {"type": "drawdown", "priority": "MEDIUM", "root_tickers": [{"ticker": "AAA"}]},
             {"type": "volatility", "priority": "HIGH", "root_tickers": [{"ticker": "AAA"}]}]
    out = rcd.decide_cards(items, None, unread="unread")
    assert out["sharpe"]["text"] == sw.text("unread", noun="Sharpe")
    assert out["drawdown"]["text"] == sw.text("unread", noun="drawdown")
    assert out["volatility"]["state"] == "no_rule"


# ── 5. banner_view(withheld=) ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("recs,decisions,bv,port_risk", _banner_cases())
@pytest.mark.parametrize("r", _REASONS)
def test_banner_withheld_is_one_sentence_for_one_cause(recs, decisions, bv, port_risk, r):
    b = rcd.banner_view(recs, decisions, beta_view=bv, port_risk=port_risk, withheld=r)
    assert b == {"tone": "warning", "text": sw.text(r, noun="risk-metric")}


def test_banner_withheld_true_reads_the_changed_text():
    b = rcd.banner_view(_HOT_RECS, {}, beta_view=None, port_risk=_pr(), withheld=True)
    assert b == {"tone": "warning", "text": sw.text("changed", noun="risk-metric")}


@pytest.mark.parametrize("recs,decisions,bv,port_risk", _banner_cases())
@pytest.mark.parametrize("flag", [None, False])
def test_banner_not_withheld_equals_heads_call(recs, decisions, bv, port_risk, flag):
    head = rcd.banner_view(recs, decisions, beta_view=bv, port_risk=port_risk)
    assert rcd.banner_view(recs, decisions, beta_view=bv, port_risk=port_risk,
                           withheld=flag) == head


# ── 6. single_name_decision ──────────────────────────────────────────────────────────────────────

_T = "AAA"


def _snd(**kw):
    return snd.decide(_T, 18.1, 100.0, {}, **kw)


@pytest.mark.parametrize("r", _REASONS)
def test_single_name_unread_text_comes_from_stale_withhold(r):
    d = _snd(unread=r)
    assert d["state"] == "unread" and d["reason"] == "stale"
    assert d["text"] == sw.text(r, noun="single-name")
    assert d["refresh"] is True and d["hold_line"] is None


@pytest.mark.parametrize("r", _REASONS)
def test_single_name_home_surface_says_homes_next_build_re_checks_it(r):
    assert _snd(unread=r, surface="home")["text"] == sw.text(r, noun="single-name", surface="home")


@pytest.mark.parametrize("r", _REASONS)
def test_single_name_any_other_surface_reads_the_page_tail(r):
    for surface in ("card", "rebalancer"):
        t = _snd(unread=r, surface=surface)["text"]
        assert t == sw.text(r, noun="single-name", surface="page")
        assert t.endswith("🔄 Refresh from Home.")


@pytest.mark.parametrize("flag", [True, "changed", "current", "x"])
def test_single_name_a_truthy_flag_still_reads_unread(flag):
    assert snd._is_unread(flag) is True


@pytest.mark.parametrize("flag", [None, False])
def test_single_name_a_false_flag_is_not_unread(flag):
    assert snd._is_unread(flag) is False
    assert _snd(unread=flag)["state"] != "unread"


def test_single_name_a_raising_truth_value_is_unread():
    assert snd._is_unread(_BoomBool()) is True


_MISMATCH = (f"No single-name decision today: {_T} is over the {snd.SINGLE_NAME_TRIM_TRIGGER:.0f}% "
             "trim trigger but 🏠 Act Today has no trim of it, so the check didn't finish. ")


def test_mismatch_text_tails_are_byte_identical_to_head():
    assert _snd()["text"] == _MISMATCH + "🔄 Refresh from Home."
    assert _snd(surface="home")["text"] == _MISMATCH + "It is re-checked on Home's next build."


@pytest.mark.parametrize("surface", ["home", "card", "rebalancer", None])
def test_single_name_refresh_tail_is_the_one_sources_tail(surface):
    assert snd._refresh_tail(surface) == sw.tail("home" if surface == "home" else "page")


# ── 7. signals_card_decision.decide ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("r", _REASONS)
def test_signals_review_unread_text_comes_from_stale_withhold(r):
    d = scd.decide(_card("review"), {}, unread=r)
    assert d["state"] == "unread" and d["reason"] == "stale"
    assert d["text"] == sw.text(r, noun="sell")
    assert d["refresh"] is True and d["sell_button"] == {"show": False, "shares": None}


def test_signals_review_unread_true_reads_the_changed_text():
    assert scd.decide(_card("review"), {}, unread=True)["text"] == sw.text("changed", noun="sell")


@pytest.mark.parametrize("r", _REASONS)
def test_signals_trim_unread_text_is_the_single_name_text(r):
    d = scd.decide(_card("trim"), {}, unread=r)
    assert d["state"] == "unread"
    assert d["text"] == sw.text(r, noun="single-name")
    assert d["refresh"] is True and d["sell_button"] == {"show": False, "shares": None}


@pytest.mark.parametrize("kind", ["review", "trim"])
@pytest.mark.parametrize("flag", [None, False])
def test_signals_a_false_flag_is_not_unread(kind, flag):
    d = scd.decide(_card(kind), {}, unread=flag)
    # (a trim card over an empty cover is the "check didn't finish" mismatch, which offers a
    # refresh of its own: the only claim here is that it is not the withheld-decision state)
    assert d["state"] != "unread" and d["reason"] != "stale"


# ── 8. UNREAD end to end ─────────────────────────────────────────────────────────────────────────

def test_signals_review_card_on_an_unread_book_says_the_unread_reason():
    assert scd.decide_read(_card("review"), _UNREAD_READ)["text"] == sw.text("unread", noun="sell")


def test_signals_trim_card_on_an_unread_book_says_the_unread_reason():
    assert scd.decide_read(_card("trim"), _UNREAD_READ)["text"] \
        == sw.text("unread", noun="single-name")


def test_rebalancer_row_on_an_unread_book_says_the_unread_reason():
    d = snd.decide_read(_T, 20.0, 100.0, _UNREAD_READ)
    assert d["state"] == "unread"
    assert d["text"] == sw.text("unread", noun="single-name")
    assert d["refresh"] is True


def test_relay_input_unread_book_carries_the_reason():
    assert sw.relay_input(_UNREAD_READ, "AAA", "name")["unread"] == "unread"


def test_relay_input_legacy_stale_read_with_no_book_reads_changed():
    assert sw.relay_input({"view": None, "why": "stale"}, "AAA", "name")["unread"] == "changed"


@pytest.mark.parametrize("read", [_CURRENT_READ, _OFFLINE_READ, None, "x", {}])
def test_relay_input_off_a_withheld_book_unread_is_false(read):
    assert sw.relay_input(read, "AAA", "name")["unread"] is False


def test_relay_input_changed_book_d_case_stays_true_with_its_own_text():
    ri = sw.relay_input(_read_rows(act=[_act("deterioration_exit", "AAA")]), "ZZZ", "name")
    assert ri["changed"] is True and ri["unread"] is True
    assert isinstance(ri["text"], str) and ri["text"]


# ── 9. one source ────────────────────────────────────────────────────────────────────────────────

def test_the_legacy_unread_texts_are_gone():
    assert not hasattr(td, "UNREAD_TEXT")
    assert not hasattr(rcd, "unread_text")
    assert not hasattr(rcd, "_UNREAD_TEMPLATE")


def _module_unread_texts():
    out = []
    for r in (*_REASONS, True):
        out.append(td.decide(ROOT_VIEW, subject="SNDK", unread=r)["text"])
        out.append(td.beta_card_view(_beta_rec(), td.decide(None, unread=r))["decision"])
        out.append(rcd.ok_caption({"type": "ok_beta"}, beta_decision=td.decide(None, unread=r)))
        for rtype in ("sharpe", "drawdown"):
            out.append(rcd.decide_card(rtype, ["AAA"], {}, unread=r)["text"])
        for surface in ("card", "home", "rebalancer"):
            out.append(_snd(unread=r, surface=surface)["text"])
        out.append(scd.decide(_card("review"), {}, unread=r)["text"])
        out.append(scd.decide(_card("trim"), {}, unread=r)["text"])
    out.append(scd.decide_read(_card("review"), _UNREAD_READ)["text"])
    out.append(scd.decide_read(_card("trim"), _UNREAD_READ)["text"])
    out.append(snd.decide_read(_T, 20.0, 100.0, _UNREAD_READ)["text"])
    return out


def test_no_module_text_says_isnt_for_your_current_book():
    texts = _module_unread_texts()
    assert len(texts) > 20 and all(isinstance(t, str) and t for t in texts)
    for t in texts:
        assert "isn't for your current book" not in t, t


def test_every_unread_text_is_a_stale_withhold_text():
    ok = {sw.text(r, noun=n, surface=s)
          for r in (*_REASONS,) for n in ("beta", "Sharpe", "drawdown", "single-name", "sell")
          for s in ("page", "home")}
    for t in _module_unread_texts():
        assert t in ok, t


# ── 10. text() byte pins (unchanged by the clause refactor) ──────────────────────────────────────

def test_text_changed_unread_offline_byte_pins():
    assert sw.text("changed", noun="beta") == (
        "No beta decision: your holdings or sectors changed after 🏠 Home's last check. "
        "🔄 Refresh from Home.")
    assert sw.text("unread", noun="beta") == (
        "No beta decision: 🏠 Home hasn't checked today's holdings yet. 🔄 Refresh from Home.")
    assert sw.text("offline", noun="beta") == (
        "No beta decision today: 🏠 Act Today couldn't be built, so today's sales couldn't be "
        "checked.")


def test_text_surface_tails_and_the_except_literal_byte_pins():
    assert sw.text("changed", noun="sell", surface="home").endswith(
        "after 🏠 Home's last check. It is re-checked on Home's next build.")
    assert sw.text("unread", noun="sell", surface="dock").endswith("yet. Open 🏠 Home.")

    class _Boom:
        def __str__(self):
            raise RuntimeError("boom")
    last = "No decision today: 🏠 Act Today couldn't be built, so today's sales couldn't be checked."
    assert sw.text("changed", noun=_Boom()) == last
    assert sw._LAST_RESORT_TEXT == last


def test_summary_act_and_reduce_view_keep_their_hand_built_clause_bytes():
    kept_only = sw.summary_act(_read_rows(act=[_act("deterioration_exit", "AAA")]))["line"]
    assert kept_only == ("No decision on anything else: your holdings or sectors changed after "
                         "🏠 Home's last check. 🔄 Refresh from Home.")
    some_withheld = sw.summary_act(_read_rows(
        act=[_act("deterioration_exit", "AAA"), _act("risk", "CCC")]))["line"]
    assert some_withheld == ("No decision on 1 call from 🏠 Home's last check or on anything "
                             "else: your holdings or sectors changed after it. "
                             "🔄 Refresh from Home.")


def test_tail_helper():
    assert sw.tail("page") == "🔄 Refresh from Home."
    assert sw.tail("home") == "It is re-checked on Home's next build."
    assert sw.tail(None) == "Open 🏠 Home."


@pytest.mark.parametrize("surface", ["dock", "sidebar", "", 5, [], ("page",), object()])
def test_tail_never_raises_and_an_unknown_surface_reads_the_no_button_tail(surface):
    assert sw.tail(surface) == "Open 🏠 Home."


def test_text_is_built_from_the_clause_constants():
    assert sw._WHY_CHANGED == "your holdings or sectors changed after 🏠 Home's last check"
    assert sw._WHY_UNREAD == "🏠 Home hasn't checked today's holdings yet"
    assert sw._WHY_OFFLINE == "🏠 Act Today couldn't be built, so today's sales couldn't be checked"
    assert sw.text("changed", noun="beta") == f"No beta decision: {sw._WHY_CHANGED}. " \
        f"{sw.tail('page')}"
    assert sw.text("unread", noun="beta") == f"No beta decision: {sw._WHY_UNREAD}. " \
        f"{sw.tail('page')}"
    assert sw.text("offline", noun="beta") == f"No beta decision today: {sw._WHY_OFFLINE}."


# ── 11. phrase guard over every new text ─────────────────────────────────────────────────────────

def _guard_texts():
    out = []
    for r in (*_REASONS, "offline"):
        for n in (None, "beta", "Sharpe", "drawdown", "single-name", "sell", "risk-metric"):
            for s in ("page", "home", None):
                out.append(sw.text(r, noun=n, surface=s))
    out += [sw.tail(s) for s in ("page", "home", None, "dock")]
    out += [getattr(sw, k) for k in ("_WHY_CHANGED", "_WHY_UNREAD", "_WHY_OFFLINE")]
    out += [b["text"] for b in (
        rcd.banner_view(_HOT_RECS, {}, beta_view=None, port_risk=_pr(), withheld=r)
        for r in (*_REASONS, True))]
    out += _module_unread_texts()
    return out


def test_new_texts_carry_no_dollar_bold_html_digit_or_disclaimer():
    texts = _guard_texts()
    assert len(texts) > 100
    for t in texts:
        assert isinstance(t, str) and t
        for bad in ("$", "**", "<", ">"):
            assert bad not in t, (bad, t)
        assert not any(ch.isdigit() for ch in t), t
        low = t.lower()
        for ph in _DISCLAIMERS:
            assert ph not in low, (ph, t)


# ── 12. app.py wiring (turns green only after the app.py leg; lane B holds app.py) ───────────────

_RA_START = _APP.index('elif page == "🔗 Risk Analysis":')
_RA = _APP[_RA_START:_APP.index('\nelif page == "', _RA_START + 10)]


def _ra_beta_decision_body():
    i = _APP.index("def _ra_beta_decision(")
    return _APP[i:_APP.index("\ndef ", i + 10)]


def test_wiring_ra_unread_is_the_reason_before_the_tabs():
    tabs = _RA.index("= st.tabs([")
    i = _RA.index("_ra_unread = stale_withhold.unread_reason(_ra_read)")
    assert 0 <= i < tabs


def test_wiring_beta_decision_passes_the_reason():
    assert "unread=stale_withhold.unread_reason(read)" in _ra_beta_decision_body()


def test_wiring_no_bare_why_stale_boolean_is_left_on_the_page_or_in_the_beta_decision():
    assert '["why"] == "stale"' not in _ra_beta_decision_body()
    assert '["why"] == "stale"' not in _RA


def test_wiring_banner_view_gets_withheld():
    i = _RA.index("risk_card_decision.banner_view(")
    seg = _RA[i:_RA.index("_ra_banner_txt =", i)]
    assert "withheld=_ra_unread" in seg


# ── 13. import order (fresh interpreters) ────────────────────────────────────────────────────────

def _run(code: str):
    return subprocess.run([sys.executable, "-c", code], cwd=str(_ROOT), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=300)


def test_importing_the_a4_modules_together_exits_zero():
    r = _run("import stock_analyzer.risk_advisor, stock_analyzer.tuneup_decision, "
             "stock_analyzer.signals_card_decision")
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("first", ["tuneup_decision", "risk_card_decision", "single_name_decision",
                                   "signals_card_decision", "risk_advisor"])
def test_each_a4_module_imports_first_in_a_fresh_interpreter(first):
    others = [m for m in ("tuneup_decision", "risk_card_decision", "single_name_decision",
                          "signals_card_decision", "risk_advisor", "stale_withhold")
              if m != first]
    code = (f"import stock_analyzer.{first}\n"
            + "\n".join(f"import stock_analyzer.{m}" for m in others))
    r = _run(code)
    assert r.returncode == 0, r.stderr


def test_stale_withhold_alone_loads_none_of_the_a4_modules():
    mods = ("risk_advisor", "risk_card_decision", "tuneup_decision", "daily_briefing")
    code = ("import sys, stock_analyzer.stale_withhold\n"
            f"bad = [m for m in {mods!r} if 'stock_analyzer.' + m in sys.modules]\n"
            "print('LOADED:' + ','.join(bad))\n"
            "sys.exit(1 if bad else 0)")
    r = _run(code)
    assert r.returncode == 0, r.stdout + r.stderr


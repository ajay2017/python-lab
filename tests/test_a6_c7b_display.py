"""A6 C7b (lead, failing first; spec c:/tmp/a6_handoff/a6_c7_spec.md §4 / §6, Opus planner + adversarial pass
2026-12-24): 📈 Analysis display legs after a trade.

- BuyTabStopLabelHeld: a held name's Buy-tab Stop tile shows the stop on your shares (the held stop), not the
  fresh-entry ATR stop, unless an add is offered ("Stop for a new add"); the Price Scenarios line follows.
- The beta envelope reads the book leg (`stale_withhold.book_leg`, "No beta decision: ...") when the risk cache
  isn't for today's book.
- The breach banner never states a pre-trade share count: when the frame isn't the live book it says
  "Sell all your shares ..." (`stale_withhold.UNKNOWN_SHARES`)."""
import pathlib
import re

import pytest

from stock_analyzer import analysis_verdict_line as avl
from stock_analyzer import stale_withhold as sw
from stock_analyzer import stop_breach_timing as sbt

_APP = pathlib.Path(__file__).resolve().parent.parent / "app.py"


def _detail():
    src = _APP.read_text(encoding="utf-8")
    a = src.index('st.subheader("Detailed Analysis")')
    return src[a:src.index("\nelif page ==", a)]


# ── 33 stop_tile ─────────────────────────────────────────────────────────────

def test_33_stop_tile_matrix():
    assert avl.stop_tile(50.0, None, held=False, add_offered=False) == \
        {"label": "Stop Loss", "value": 50.0, "tip": "ATR Stop"}
    assert avl.stop_tile(50.0, 44.0, held=True, add_offered=True) == \
        {"label": "Stop for a new add", "value": 50.0, "tip": "ATR Stop"}
    for offered in (False, None, "yes"):
        assert avl.stop_tile(50.0, 44.0, held=True, add_offered=offered) == \
            {"label": "Stop on your shares", "value": 44.0, "tip": "Protective Stop"}
    # never a non-positive / non-finite value
    for bad in (None, 0, -1.0, float("nan"), True, "44"):
        assert avl.stop_tile(bad, bad, held=True, add_offered=False)["value"] is None
        assert avl.stop_tile(bad, None, held=False, add_offered=False)["value"] is None
    # a held name with no held stop never falls back to the entry stop
    assert avl.stop_tile(50.0, None, held=True, add_offered=False)["value"] is None


def test_33b_stop_tile_never_raises():
    class Boom:
        def __bool__(self):
            raise RuntimeError

    out = avl.stop_tile(50.0, 44.0, held=Boom(), add_offered=False)
    assert set(out) == {"label", "value", "tip"} and out["value"] is None


# ── 34 beta envelope book leg ────────────────────────────────────────────────

def test_34_beta_leg_wiring():
    det = _detail()
    leg = det.index('_sa_be_leg = stale_withhold.book_leg(_an_ar["book"], coord_freshness.classify(')
    head = det.index('_sa_port_risk = st.session_state.get("_port_risk_cache") or {}')
    assert leg < head
    blk = det[leg:head]
    assert '"_port_risk_cache"), noun="beta")' in blk
    assert "if _sa_be_leg is not None:" in blk and "st.warning(_sa_be_leg)" in blk
    assert '_render_stale_refresh("an_beta")' in blk
    assert sw.book_leg({"state": sw.CHANGED}, None, noun="beta").startswith("No beta decision")


# ── 35 stop tile wiring ──────────────────────────────────────────────────────

def test_35_stop_tile_wiring():
    det = _detail()
    assert "_bs_tile = analysis_verdict_line.stop_tile(" in det
    a = det.index("_bs_tile = analysis_verdict_line.stop_tile(")
    blk = det[a:a + 900]
    assert '_held_stop_view.display_stop(r["stop"], _sa_holding) if _sa_holding else None' in blk
    # review C7b nb1: a holding Home couldn't price / unreadable holdings never show the entry stop
    assert ('held=bool(_sa_holding) or _da_entry.get("unpriced") is True '
            'or _da_entry.get("holdings_unknown") is True') in blk
    assert 'add_offered=bool(_ap_ab and _ap_ab["show"])' in blk
    assert '_stop_distance_delta(price, _bs_tile["value"])' in blk
    assert 'c3.metric(_bs_tile["label"]' in blk
    assert 'help=_tip(_bs_tile["tip"])' in blk
    assert 'c3.metric("Stop Loss"' not in det
    assert 'add_hline(y=r["stop"]' not in det
    assert 'add_hline(y=_bs_tile["value"]' in det
    assert det.index("_ap_ab = (analysis_verdict_line.add_button(") < a


# ── 36 breach banner shares guard ────────────────────────────────────────────

def test_36_unknown_shares_directive():
    assert sw.UNKNOWN_SHARES == "your"
    whens = [{}, {"when": sbt.SELL_NOW}, {"when": sbt.TODAY_OPEN}, {"when": sbt.NEXT_OPEN},
             {"when": sbt.WATCH_CLOSE}, {"when": sbt.CHECK_CLOSE}]
    for t in whens:
        d = sbt.directive(t, sw.UNKNOWN_SHARES)
        assert "your shares" in d, (t, d)
        assert not re.search(r"\d+(\.\d+)? (share|shares)\b", d), d


def test_36b_banner_wiring():
    det = _detail()
    assert ('_br_shares = (_trim_sizing.fmt_shares(_trim_sizing.exact_shares(_sa_holding)) '
            'if _an_ar["frame_shares_ok"] else None)') in det
    assert "_stop_breach_timing.directive(_br_t, _br_shares or stale_withhold.UNKNOWN_SHARES)" in det
    assert ('_br_lead = (f"You hold {_br_shares} {_share_word(_br_shares)} and price " '
            'if _br_shares else "Price ")') in det
    assert det.count("{_safe_html(_br_lead)}") == 2
    assert "You hold <b>{_safe_html(_br_shares)}" not in det
    assert "_br_shares   = _trim_sizing.fmt_shares(" not in det


@pytest.mark.parametrize("held,offered,label", [(False, False, "Stop Loss"),
                                                (True, True, "Stop for a new add"),
                                                (True, False, "Stop on your shares")])
def test_33c_labels_are_count_free(held, offered, label):
    out = avl.stop_tile(10.0, 9.0, held=held, add_offered=offered)
    assert out["label"] == label and not re.search(r"\d", out["label"])


# ── Review C7a nb2: the last-resort row fails closed for a held name ─────────

def test_last_resort_row_fails_closed(monkeypatch):
    def boom(**k):
        raise RuntimeError

    monkeypatch.setattr(sw, "_analysis_row", boom)
    out = sw.analysis_read(None, None, "AAA", decision={"held": True})
    assert out["withheld"] is True and out["hold_box_ok"] is False
    assert isinstance(out["line"], str) and out["line"] and not re.search(r"\d", out["line"])
    assert out["refresh"] is False and out["act_sold"] is None and out["sells"] is None
    nh = sw.analysis_read(None, None, "AAA", decision={"held": False})
    assert nh["withheld"] is False and nh["line"] is None
    ov = sw.analysis_read(None, None, "AAA", decision={"held": None}, held=True)
    assert ov["withheld"] is True


# ── C7b FIX-FIRST #1: the strip caption never sits under a line that replaced the view ──

from tests.test_buy_decision import TICKER, _decide, _held_book, _run, _rv  # noqa: E402
from tests.test_trend_hold_a1 import HOLD_S  # noqa: E402
from stock_analyzer import act_sell_mention as asm  # noqa: E402

_WL = sw.text("changed", ticker=TICKER)
_WC = sw.text("changed", noun="sell")


def _withheld_note():
    return asm.analysis_plan_note(TICKER, "buy", None, held=True, why="changed")


def test_strip_caption_pure():
    v = {"title": "T", "tone": "amber", "caption": _WC, "badge": "No add today"}
    assert avl.strip_caption(v, {"text": "T", "tone": "amber"}, _WL) == _WC
    assert avl.strip_caption(v, {"text": "⛔ sell all at the next open", "tone": "red"}, _WL) is None
    for wl in (None, "", 3):
        assert avl.strip_caption(v, {"text": "T"}, wl) is None
    assert avl.strip_caption(dict(v, caption=None), {"text": "T"}, _WL) is None
    assert avl.strip_caption(dict(v, caption=""), {"text": "T"}, _WL) is None
    for bad_v, bad_l in ((None, {"text": "T"}), (v, None), ("x", "y"), ({}, {})):
        assert avl.strip_caption(bad_v, bad_l, _WL) is None


def test_strip_caption_breach_over_reduce_view_has_no_caption():
    d = _decide(book=_held_book())
    v = _rv(d, sells=None, reduce=True, act_note=_withheld_note(), withheld_line=_WL,
            withheld_caption=_WC)
    assert v["caption"] == _WC                       # C4 (ii): the Reduce view carries it
    breach = avl.decision_line(d, view=v, held_sell={"state": "breached", "line": None},
                               breach_caption="⛔ Stop breached: sell all at the next open.")
    assert breach["tone"] == "red"
    assert avl.strip_caption(v, breach, _WL) is None
    # not breached: the line is the view's own, so its caption shows
    plain = avl.decision_line(d, view=v, held_sell={"state": "unknown", "line": "x"},
                              breach_caption=None)
    assert avl.strip_caption(v, plain, _WL) == _WC


def test_strip_caption_trend_hold_keeps_caption():
    th = _decide(book=_held_book(), run=_run(trend=HOLD_S))
    v = _rv(th, sells=None, trend_state=HOLD_S, act_note=_withheld_note(), withheld_line=_WL,
            withheld_caption=_WC)
    line = avl.decision_line(th, view=v, held_sell=None, breach_caption=None)
    assert avl.strip_caption(v, line, _WL) == _WC

"""A6 C7a (lead, failing first; spec c:/tmp/a6_handoff/a6_c7_spec.md, Opus planner + adversarial Opus pass
2026-12-24): 📈 Analysis and 🏠 Research state the calls that still stand after a trade.

One pure read, `stale_withhold.analysis_read`, says per held name what the page may relay from 🏠 Home's
Act Today: on a current book HEAD's inputs; after a trade (CHANGED) a sale that still stands on an untouched
name keeps its line (a kept partial sale as a floor), everything else reads "No decision on T: ...";
UNREAD / OFFLINE / a current book whose view couldn't be built fail closed (no Hold box, no add). The
"⚪ Reduce/Exit cross-check unavailable" disclaimers go. Grow Today's held add is read only while the book is
CURRENT (`buy_decision.held_add_for` + `book_state`). Owner OQ1-OQ4 as recommended; golden rule."""
import pathlib
import re
import subprocess
import sys

import pytest

from stock_analyzer import act_sell_cover, act_sell_mention as asm
from stock_analyzer import buy_decision as bd
from stock_analyzer import stale_withhold as sw
from stock_analyzer.coord_freshness import FRESH
from tests.test_a6_c5_signals import _changed, _cur, _view
from tests.test_buy_decision import (
    EPOCH, NOW, TICKER, TODAY, _decide, _held_book, _memo, _run, _rv,
)
from tests.test_stale_withhold_c1b import _WATCH_BT, _act, _book, _breach  # noqa: F401
from tests.test_trend_hold_a1 import HOLD_S

_APP = pathlib.Path(__file__).resolve().parent.parent / "app.py"
_DIGIT = re.compile(r"\d")
_KEYS = {"book", "state", "sells", "why", "cover", "act_sold", "held_shares_ok", "frame_shares_ok", "rc",
         "reduce_map", "withheld", "hold_box_ok", "line", "hold_text", "sell_text", "add_text",
         "withheld_caption", "rider", "refresh"}
_TEXT_KEYS = ("line", "hold_text", "sell_text", "add_text", "withheld_caption", "rider")
_ADD_HELD = "📒 Add button hidden — no add today (see the hold above)."
_FLOOR = "At least this sale; the rest of today's call on {t}: No decision. 🔄 Refresh from Home."
_HELD = {"held": True, "label": "Hold", "basis": "ok"}
_NOT_HELD = {"held": False, "label": "Buy", "basis": "ok"}


def _unread():
    return {"view": None, "why": "stale", "book": _book(sw.UNREAD, None, None), "partial": None}


def _offline():
    return {"view": None, "why": "offline", "book": _book(sw.OFFLINE, None, None), "partial": None}


def _ar(read, t="AAA", rc=None, decision=_HELD, **kw):
    return sw.analysis_read(read, rc, t, decision=decision, **kw)


# ── 1-17 analysis_read ───────────────────────────────────────────────────────

def test_1_current_is_head():
    v = _view(_act("deterioration_exit", "AAA"))
    out = _ar(_cur(v), "aaa")
    cov = act_sell_cover.view_sell_cover(v)
    assert out["state"] == sw.CURRENT and out["why"] is None
    assert out["sells"] == set(cov) and out["cover"] == cov
    assert out["act_sold"] is True and out["held_shares_ok"] is True
    assert out["withheld"] is False and out["hold_box_ok"] is True
    for k in _TEXT_KEYS:
        assert out[k] is None
    assert out["refresh"] is False
    other = _ar(_cur(v), "ZZZ")
    assert other["act_sold"] is False and other["sells"] == set(cov)


def test_2_current_without_view_fails_closed():
    out = _ar(_cur(None, why="offline"), "AAA")
    assert out["sells"] is None and out["why"] == "offline" and out["cover"] is None
    assert out["withheld"] is True and out["hold_box_ok"] is False
    assert out["line"] == sw.text("offline", ticker="AAA")
    assert out["sell_text"] is None and out["add_text"] is None     # HEAD captions stay on offline
    assert out["refresh"] is False


def test_3_changed_untouched_exit_stands():
    out = _ar(_changed(), "AAA")
    assert out["state"] == sw.CHANGED and out["why"] is None
    assert out["sells"] == {"AAA"} and out["act_sold"] is True
    assert act_sell_cover.cover_for(out["cover"], "AAA") is not None
    assert out["held_shares_ok"] is True and out["withheld"] is False
    assert out["rider"] is None and out["refresh"] is False


def test_4_changed_untouched_partial_is_a_floor():
    out = _ar(_changed(), "EEE")
    assert out["sells"] == {"EEE"} and out["act_sold"] is True
    assert act_sell_cover.cover_for(out["cover"], "EEE")["shares"] == 2
    assert out["rider"] == _FLOOR.format(t="EEE")
    assert out["refresh"] is True                                   # the rider names the button
    assert out["hold_box_ok"] is False                              # the sale is stated, no hold box


def test_5_changed_touched_redecided_breach_stands_book_level_is_withheld():
    # BBB is touched, its breach re-decided on the republished row: a sale that still stands
    # (as 🥧's drill-down keeps it), share count not trusted.
    b = _ar(_changed(), "BBB")
    assert b["why"] is None and b["sells"] == {"BBB"} and b["act_sold"] is True
    assert act_sell_cover.cover_for(b["cover"], "BBB") is not None
    assert b["held_shares_ok"] is False and b["withheld"] is False
    # CCC carries only a book-level risk card: No decision.
    out = _ar(_changed(), "CCC")
    assert out["why"] == "changed" and out["sells"] is None and out["act_sold"] is None
    assert out["held_shares_ok"] is False and out["withheld"] is True
    assert out["line"] == sw.text("changed", ticker="CCC")
    assert out["sell_text"] == out["line"]
    assert out["add_text"] == sw.text("changed", noun="add")
    assert out["withheld_caption"] == sw.text("changed", noun="sell")
    assert out["refresh"] is True
    # DDD, an untouched watch-the-close call, is not relayed here either (DrillDownConditionalUnrelayed)
    assert _ar(_changed(), "DDD")["withheld"] is True


@pytest.mark.parametrize("t", ["AAA", "BBB", "CCC", "DDD", "EEE", "ZZZ", "SSS"])
def test_6_oq4_never_doesnt_sell(t):
    read = _changed(sold=frozenset({"SSS"}), touched=frozenset({"BBB", "SSS"}))
    out = _ar(read, t, rc={"AAA": {"kind": "deterioration_exit", "ticker": "AAA"}})
    assert out["act_sold"] in (True, None)
    assert out["reduce_map"] != {}
    if isinstance(out["cover"], dict):
        assert act_sell_cover.cover_for(out["cover"], t) is not None
    else:
        assert out["withheld"] is True and out["line"]


def test_7_sold_name():
    read = _changed(sold=frozenset({"SSS"}), touched=frozenset({"BBB", "SSS"}))
    out = _ar(read, "SSS")
    assert out["line"] == sw.text("changed", ticker="SSS", sold=True)
    assert "sold since" in out["line"]


def test_8_unread():
    out = _ar(_unread(), "aaa")
    assert out["state"] == sw.UNREAD and out["why"] == "unread"
    assert out["sells"] is None and out["withheld"] is True and out["hold_box_ok"] is False
    assert out["line"] == sw.text("unread", ticker="AAA")
    assert out["sell_text"] == out["line"]
    assert out["add_text"] == sw.text("unread", noun="add")
    assert out["refresh"] is True


@pytest.mark.parametrize("read", [_offline(), None, "garbage", {"book": {"state": "?"}}, {}])
def test_9_offline_or_bad(read):
    out = _ar(read, "AAA")
    assert out["state"] == sw.OFFLINE and out["why"] == "offline"
    assert out["sells"] is None and out["cover"] is None and out["act_sold"] is None
    assert out["withheld"] is True and out["hold_box_ok"] is False
    assert out["sell_text"] is None and out["add_text"] is None
    assert out["refresh"] is False and out["rc"] is None and out["reduce_map"] is None
    assert out["frame_shares_ok"] is False


def test_10_add_held_by_the_trend_or_withheld_verdict():
    for dec in ({"held": True, "label": "Buy", "trend_held": True},
                {"held": True, "label": "Buy", "basis": "withheld"}):
        out = _ar(_changed(), "CCC", decision=dec)
        assert out["hold_text"] == sw.text("changed", noun="sell")
        assert out["add_text"] == _ADD_HELD
        assert out["line"] == sw.text("changed", ticker="CCC")
    plain = _ar(_changed(), "CCC")
    assert plain["hold_text"] == plain["line"]


def test_11_research_surface_tails():
    out = _ar(_changed(), "CCC", surface="research")
    assert out["line"] == sw.text("changed", ticker="CCC", surface="home")
    assert out["line"].endswith("It is re-checked on Home's next build.")
    assert out["refresh"] is False                                   # no button on Home
    u = _ar(_unread(), "BBB", surface="research")
    assert u["line"] == sw.text("unread", ticker="BBB", surface="home") and u["refresh"] is False


def test_12_not_held_says_nothing():
    for read in (_changed(), _unread(), _offline(), _cur(None, why="offline")):
        out = _ar(read, "BBB", decision=_NOT_HELD)
        assert out["withheld"] is False and out["hold_box_ok"] is True
        for k in _TEXT_KEYS:
            assert out[k] is None
        assert out["refresh"] is False


def test_13_reduce_leg():
    entry = {"kind": "deterioration_exit", "ticker": "AAA"}
    cur = _ar(_cur(_view()), "AAA", rc={"AAA": entry})
    assert cur["rc"] == entry and cur["reduce_map"] == {"AAA": entry}
    clean = _ar(_cur(_view()), "AAA", rc={})
    assert clean["rc"] is None and clean["reduce_map"] == {}
    off = _ar(_cur(_view()), "AAA", rc=None)
    assert off["rc"] is None and off["reduce_map"] is None
    # CHANGED: never {} (OQ4); a touched name's entry is withheld
    ch = _ar(_changed(), "BBB", rc={"BBB": {"kind": "deterioration_exit", "ticker": "BBB"}})
    assert ch["rc"] is None and ch["reduce_map"] is None
    ch_clean = _ar(_changed(), "AAA", rc={})
    assert ch_clean["reduce_map"] is None


def test_14_frame_shares_ok_matrix():
    assert _ar(_cur(_view()), "AAA")["frame_shares_ok"] is True
    assert _ar(_changed(), "AAA")["frame_shares_ok"] is True          # untouched
    assert _ar(_changed(), "BBB")["frame_shares_ok"] is False         # touched
    assert _ar(_changed(touched=None), "AAA")["frame_shares_ok"] is False
    assert _ar(_changed(), "BBB", frame_current=True)["frame_shares_ok"] is True
    assert _ar(_unread(), "AAA")["frame_shares_ok"] is False
    assert _ar(_unread(), "AAA", frame_current=True)["frame_shares_ok"] is True


def test_15_never_raises_and_held_override(monkeypatch):
    monkeypatch.setattr(sw, "relay_input", lambda *a, **k: 1 / 0)
    out = _ar(_changed(), "EEE")
    assert set(out) == _KEYS
    assert out["act_sold"] in (True, None) and out["frame_shares_ok"] is False
    assert out["refresh"] is False and out["rc"] is None and out["reduce_map"] is None
    # C5: `held` overrides the decision's own flag (a crashed decide dict has held None)
    crashed = {"held": None, "decide_crashed": True}
    h = sw.analysis_read(_unread(), None, "AAA", decision=crashed, held=True)
    assert h["withheld"] is True and h["hold_box_ok"] is False and h["line"]
    n = sw.analysis_read(_unread(), None, "AAA", decision=crashed)
    assert n["withheld"] is False                                     # None reads decision["held"]
    for bad in (None, "x", 3):
        o = sw.analysis_read(_unread(), None, "AAA", decision=bad, held=True)
        assert o["withheld"] is True


@pytest.mark.parametrize("read", [_changed(), _unread(), _offline(), _cur(None, why="offline")])
@pytest.mark.parametrize("t", ["AAA", "BBB", "CCC", "EEE", "SSS"])
def test_16_count_free(read, t):
    out = _ar(read, t, decision={"held": True, "label": "Buy", "trend_held": True})
    for k in _TEXT_KEYS:
        assert out[k] is None or not _DIGIT.search(out[k]), (k, out[k])
        assert out[k] is None or ("$" not in out[k] and "**" not in out[k])


@pytest.mark.parametrize("read", [_cur(_view()), _changed(), _unread(), _offline(), None])
def test_17_fixed_key_set(read):
    assert set(_ar(read, "AAA")) == _KEYS
    assert set(_ar(read, "AAA", decision=_NOT_HELD)) == _KEYS


# ── 18 analysis_plan_note(why=) ──────────────────────────────────────────────

def test_18_plan_note_why():
    head = asm.analysis_plan_note("AAA", "hold", None, held=True)
    assert asm.analysis_plan_note("AAA", "hold", None, held=True, why=None) == head
    for why in ("changed", "unread", "offline"):
        n = asm.analysis_plan_note("AAA", "hold", None, held=True, why=why)
        assert n["show_add"] is False and n["act_sell"] is False
        assert n["caption"] == asm.unverified_caption("analysis", "AAA", why=why)
        c = asm.analysis_plan_note("AAA", "hold", None, held=True, covered=True, why=why)
        assert c["caption"] is None and c["show_add"] is False
    # a verified sells set ignores why
    assert asm.analysis_plan_note("AAA", "hold", {"AAA"}, held=True, why="changed") == \
        asm.analysis_plan_note("AAA", "hold", {"AAA"}, held=True)
    assert asm.analysis_plan_note("AAA", "hold", set(), held=True, why="changed") == \
        asm.analysis_plan_note("AAA", "hold", set(), held=True)


# ── 19 research_view withheld order (+ C4 ii) ────────────────────────────────

_WL = sw.text("changed", ticker=TICKER, surface="home")
_WC = sw.text("changed", noun="sell", surface="home")


def _note_withheld():
    return asm.analysis_plan_note(TICKER, "buy", None, held=True, surface="research", why="changed")


def test_19_research_view_withheld_order():
    d = _decide(book=_held_book())
    assert d["held_add"]["state"] == "add"
    # wl None: HEAD byte-for-byte
    assert _rv(d, withheld_line=None, withheld_caption=None) == _rv(d)
    # withheld: never "Add today", reads the No-decision line
    v = _rv(d, sells=None, act_note=_note_withheld(), withheld_line=_WL, withheld_caption=_WC)
    assert (v["badge"], v["tone"], v["title"]) == ("No decision", "grey", _WL)
    assert v["badge"] != "Add today"
    # a real Reduce call still reads step 2, with the withheld caption (C4 ii)
    r = _rv(d, sells=None, reduce=True, act_note=_note_withheld(), withheld_line=_WL,
            withheld_caption=_WC)
    assert r["title"] == f"No add today — {TICKER} has an open Reduce/Exit call."
    assert r["caption"] == _WC
    # a breached stop keeps its view, no "couldn't be checked" caption
    b = _rv(d, sells=None, stop_breached=True, act_note=_note_withheld(), withheld_line=_WL,
            withheld_caption=_WC)
    assert b["badge"] == "No add today" and b["caption"] is None
    # K: the trend hold stands before the withheld line, with the withheld caption
    th = _decide(book=_held_book(), run=_run(trend=HOLD_S))
    t = _rv(th, sells=None, trend_state=HOLD_S, act_note=_note_withheld(), withheld_line=_WL,
            withheld_caption=_WC)
    assert t["badge"] == "Not an add today" and t["caption"] == _WC
    # an Act Today sale still wins
    s = _rv(d, sells={TICKER}, withheld_line=_WL, withheld_caption=_WC)
    assert s["badge"] == "Act Today sells"
    # not held ignores both kwargs
    nh = _decide()
    assert _rv(nh, withheld_line=_WL, withheld_caption=_WC) == _rv(nh)


# ── 20 held_sell_line(unread_text=) ──────────────────────────────────────────

def test_20_held_sell_line_unread_text():
    t = sw.text("changed", ticker="AAA")
    assert bd.held_sell_line("AAA", None, 10.0, unread_text=t) == {"state": "unknown", "line": t}
    assert bd.held_sell_line("AAA", None, 10.0, unread_text=None) == bd.held_sell_line("AAA", None, 10.0)
    assert bd.held_sell_line("AAA", None, 10.0, unread_text="") == bd.held_sell_line("AAA", None, 10.0)
    assert bd.held_sell_line("AAA", None, 10.0, price=9.0, unread_text=t)["state"] == "breached"
    assert bd.held_sell_line("AAA", {"AAA"}, 10.0, unread_text=t)["state"] == "sold"


# ── 21 held_add_for + book_state (C1, C2) ────────────────────────────────────

def _current_dict():
    memo = {"date": TODAY.isoformat(), "bundle": {"_daily_brief": {"act_today": []}},
            "epoch": EPOCH, "book_sig": frozenset()}
    bs = sw.book_state(memo=memo, today=TODAY, epoch=EPOCH, live_sig=frozenset(),
                       reduce_state="ready", reduce_freshness=FRESH, brief_offline=False)
    assert bs["state"] == sw.CURRENT
    return bs


def _haf(book):
    return bd.held_add_for(TICKER, book, today=TODAY, now_et=NOW, epoch=EPOCH)


def test_21_held_add_for_book_state(monkeypatch):
    head = _haf(_held_book())
    assert head["state"] == "add"
    assert _haf(_held_book(book_state=_current_dict())) == head        # the real dict, CURRENT = HEAD
    for st_ in (sw.CHANGED, sw.UNREAD):
        out = _haf(_held_book(book_state=_book(st_, None, None)))
        assert out == {"state": "unknown", "reason": sw.text(st_, noun="add", surface=None),
                       "gate_id": None, "item": None}
        assert out["reason"].endswith("Open 🏠 Home.")
        assert set(out) == {"state", "reason", "gate_id", "item"}
    seen = []
    real = bd._sizing_path.held_add_verdict

    def spy(*a, **k):
        seen.append(k.get("brief_epoch"))
        return real(*a, **k)

    monkeypatch.setattr(bd._sizing_path, "held_add_verdict", spy)
    for other in (_book(sw.OFFLINE, None, None), None, "current", {"state": "?"}, 3):
        seen.clear()
        assert _haf(_held_book(book_state=other))["state"] == "unknown"
        assert seen == [None]
    seen.clear()
    _haf(_held_book(book_state=_current_dict()))
    assert seen == [_memo()["epoch"]]


def test_21b_decide_offers_no_size_on_changed():
    d = _decide(book=_held_book(book_state=_book(sw.CHANGED)))
    assert d["held_add"]["state"] == "unknown" and d["offer_size"] is False


# ── 22 import guard ──────────────────────────────────────────────────────────

def test_22_stale_withhold_import_guard():
    code = ("import sys; import stock_analyzer.stale_withhold; "
            "bad=[m for m in ('stock_analyzer.buy_decision','stock_analyzer.sizing_path',"
            "'stock_analyzer.analysis_verdict_line','stock_analyzer.act_sell_mention',"
            "'stock_analyzer.risk_off_session') if m in sys.modules]; print(bad); "
            "sys.exit(1 if bad else 0)")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                       cwd=str(_APP.parent), encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr


# ── 23-32 app.py wiring ──────────────────────────────────────────────────────

def _src():
    return _APP.read_text(encoding="utf-8")


def _fn(src, name):
    a = src.index(f"def {name}(")
    return src[a:src.index("\ndef ", a + 10)]


def _dloop(src):
    a = src.index("    _an_dline = {}")
    return src[a:src.index('st.subheader("Detailed Analysis")', a)]


def _detail(src):
    a = src.index('st.subheader("Detailed Analysis")')
    b = src.index("\nelif page ==", a)
    return src[a:b]


def test_23_decision_view_inputs_reads_analysis_read():
    fn = _fn(_src(), "_decision_view_inputs")
    assert "stale_withhold.analysis_read(" in fn and "_verified_act_today_read()" in fn
    assert "_verified_act_today_sells()" not in fn
    assert 'why=_vi_ar["why"]' in fn
    assert 'risk_off_session.active_reduce_call(_vi_ar["reduce_map"], ticker)' in fn
    for k in ('"withheld_line": _vi_ar["line"]', '"withheld_caption": _vi_ar["withheld_caption"]',
              '"sell_text": _vi_ar["sell_text"]', '"refresh": _vi_ar["refresh"]'):
        assert k in fn, k
    assert "_daily_brief_offline" not in fn


def test_24_research_and_loop_kwargs():
    src = _src()
    # batch 1b C3b: Research reaches research_view through `_relay_buy_view` ->
    # `buy_call_relay.compose` (the withheld_line / withheld_caption mapping is pinned in
    # tests/test_buy_call_relay.py); pin both ends of that wiring here.
    assert "_qr_rl = _relay_buy_view(" in src
    relay = _fn(src, "_relay_buy_view")
    assert "buy_call_relay.compose(" in relay
    assert "view_inputs_for=lambda _rb_d: _decision_view_inputs(" in relay
    compose = (pathlib.Path(__file__).resolve().parent.parent / "stock_analyzer"
               / "buy_call_relay.py").read_text(encoding="utf-8")
    assert 'withheld_line=vi["withheld_line"]' in compose
    assert 'withheld_caption=vi["withheld_caption"]' in compose
    loop = _dloop(src)
    b = loop.index("_adl_vw = buy_decision.research_view(")
    vblk = loop[b:loop.index("today=_today_et(), now_et=_an_now_et)", b)]
    assert 'withheld_line=_adl_vi["withheld_line"]' in vblk
    assert 'withheld_caption=_adl_vi["withheld_caption"]' in vblk
    assert 'unread_text=_adl_vi["sell_text"]' in loop


def test_25_strip_caption_then_refresh():
    loop = _dloop(_src())
    assert "_an_dref = {}" in loop and "_an_dcap = {}" in loop
    assert '_an_dref[_t] = _adl_vi["refresh"]' in loop
    # C7b (review C7a nb1, C7b FIX-FIRST #1): the caption shows only when the strip line IS the
    # view's own line (never under a breach line that replaced it), decided in a pure helper.
    assert ('_an_dcap[_t] = analysis_verdict_line.strip_caption('
            '_adl_vw, _an_dline[_t], _adl_vi["withheld_line"])') in loop
    assert loop.index("_an_dline[_t] = analysis_verdict_line.decision_line(") < loop.index(
        "_an_dcap[_t] = analysis_verdict_line.strip_caption(")
    assert '_adl_vw.get("badge") == "Not an add today"' not in loop
    cap = loop.index("st.caption(_an_dcap[_an_strip_t])")
    ref = loop.index('_render_stale_refresh("an_dline")')
    assert cap < ref
    assert loop.index("if _an_strip_l is not None:") < cap


def test_26_one_read_per_run():
    det = _detail(_src())
    a = det.index("_an_read = _verified_act_today_read()")
    assert a < det.index("for tab, (ticker, r) in zip(ticker_tabs, results.items()):")
    assert det.count("_verified_act_today_read()") == 1
    assert ('stale_withhold.analysis_read(_an_read, _an_rc_raw, ticker, decision=_da_entry, '
            'frame_current=_an_fc, held=bool(_sa_holding))') in det


def test_27_no_fail_open_on_analysis():
    det = _detail(_src())
    for gone in ("_verified_act_today_sells()", "_sa_reduce_verified", "_hold_reduce_verified",
                 "Reduce/Exit cross-check unavailable", '.get("_reduce_calls") or {}',
                 "stop-ladder above may show"):
        assert gone not in det, gone
    assert '_an_act_sells = _an_ar["sells"] if _sa_holding else None' in det
    assert '_rc = _an_ar["rc"]' in det and '_hold_rc = _an_ar["rc"]' in det


def test_28_protection_order():
    det = _detail(_src())
    a = det.index("def _sa_held_protection(withheld):")
    fn = det[a:det.index("_an_note_b = act_sell_mention.analysis_plan_note(", a)]
    hold = fn.index('elif _sa_holding and _an_ar["hold_text"] is not None:')
    assert hold < fn.index("elif _sa_holding and not withheld:")
    assert '_render_stale_refresh("an_plan")' in fn
    nb = det[det.index("_an_note_b = act_sell_mention.analysis_plan_note("):]
    nb = nb[:nb.index("with plan_tab:")]
    assert 'covered=bool(_stop_breached or _under_reduce or _an_ar["withheld"])' in nb
    assert 'why=_an_ar["why"]' in nb
    # C4 i: a standing NAME-level reduce entry while the sale is withheld still says "No sell decision"
    c4 = det[a:det.index("with plan_tab:", a)]
    assert ('if _sa_holding and _an_ar["withheld"] and _under_reduce and not _stop_breached:'
            in c4)
    assert 'st.caption(_an_ar["withheld_caption"])' in c4
    assert c4.index('st.caption(_an_ar["withheld_caption"])') < c4.index(
        "_an_note_b = act_sell_mention.analysis_plan_note(")


def test_29_hold_branch_order():
    det = _detail(_src())
    a = det.index('_hold_rc = _an_ar["rc"]')
    blk = det[a:a + 9000]
    assert 'covered=_an_ar["withheld"]' in blk and 'why=_an_ar["why"]' in blk
    e = blk.index("if _hold_exit is not None:")
    h = blk.index('elif _an_ar["hold_text"] is not None:')
    ok = blk.index('elif not _an_ar["hold_box_ok"]:')
    stop = blk.index("elif _hold_stop:")
    assert e < h < ok < stop
    assert '_render_stale_refresh("an_hold")' in blk
    assert ('under_reduce=(bool(_hold_rc) and not risk_off_session.is_hold_item(_hold_rc)) '
            'or _an_ar["act_sold"] is True') in blk


def test_30_buttons_hoisted_above_plan_tab():
    det = _detail(_src())
    ab = det.index("_ap_ab = (analysis_verdict_line.add_button(")
    sb = det.index("_ap_sb = (analysis_verdict_line.sell_button(")
    assert ab < det.index("with plan_tab:") and sb < det.index("with plan_tab:")
    assert det.count("_ap_ab = (analysis_verdict_line.add_button(") == 1
    assert '_ap_cover = _an_ar["cover"] if _sa_holding else None' in det
    assert 'unread_text=_an_ar["sell_text"]' in det[sb:ab + 600]
    assert 'unread_text=_an_ar["add_text"]' in det[ab:ab + 600]
    assert 'held_shares=(_ap_held_shares if _an_ar["held_shares_ok"] else None)' in det
    assert det.index('_an_ar = stale_withhold.analysis_read(') < sb


def test_31_ladder_withheld_return():
    src = _src()
    fn = _fn(src, "_render_stop_ladder")
    assert "withheld_text=None" in fn[:400]
    ret = fn.index("if isinstance(withheld_text, str) and withheld_text:")
    assert ret < fn.index("# ── C) What-if simulator")
    det = _detail(src)
    assert det.count('withheld_text=_an_ar["hold_text"]') == 2


def test_31b_exit_plan_relays():
    det = _detail(_src())
    a = det.index("buy_decision.held_sell_line(")
    assert 'unread_text=_an_ar["sell_text"]' in det[a:a + 700]
    assert '_render_stale_refresh("an_exit")' in det


def test_32_book_state_in_buy_book_inputs():
    fn = _fn(_src(), "_buy_book_inputs")
    assert '"book_state": _current_book_state(_an_memo)' in fn


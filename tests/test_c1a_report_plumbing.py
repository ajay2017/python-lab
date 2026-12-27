"""A8 ResearchReportPack C1-a: the pure plumbing the research report reads (not wired to any surface).

* `verdict_distance`: `buy_boundary` / `held_boundaries` / `buy_line` / `held_lines`, the boundary
  helpers (every number from `constants`, read at call time), plus coupling pins so the helper
  can't drift from the rules it describes (`daily_briefing._add_entry_ok`, `sell_signal_trim.bucket`,
  the Sell signal's own score cut).
* `analysis_fit_hold.apply_group`: the three-state `group_decision` pass-through.
* `group_cap_surfaces.also_held_line`: the one shared "Also held when ... lifts" sentence.
The `by` key on `buy_decision.research_view`'s views is tested in tests/test_buy_decision.py.
"""
from __future__ import annotations

import pytest

from stock_analyzer import analysis_fit_hold as afh
from stock_analyzer import daily_briefing as dbr
from stock_analyzer import group_cap, sell_card_owner
from stock_analyzer import group_cap_surfaces as gcs
from stock_analyzer import scoring, sell_signal_trim
from stock_analyzer import verdict_distance as vd
from stock_analyzer.constants import (
    ADD_WINNER_MIN_GAP_PCT, COMPOSITE_BUY, COMPOSITE_HOLD, COMPOSITE_SELL, COMPOSITE_STRONG_BUY,
)
from tests.test_group_cap_c2a import _firm_read, _free_df
from tests.test_group_cap_c2b import _UNREAD, _linked_df, _offering

pytestmark = pytest.mark.fast

_GOLDEN_RULE_PHRASES = ("consider", "your call", "your judgment", "may want", "awareness only",
                        "informational", "not a verdict")
_BAD = (None, float("nan"), float("inf"), float("-inf"), True, False, "x", "", [], {})


def _g(n):
    return f"{n:g}"


# ═══════════════ buy_boundary ═══════════════════════════════════════════════════════════
@pytest.mark.parametrize("x,pts,above", [
    (COMPOSITE_BUY, 0.0, True),
    (COMPOSITE_BUY + 0.01, 0.0, True),          # rounds to 0.0, still above
    (COMPOSITE_BUY - 0.01, 0.0, False),         # rounds to 0.0, still below
    (COMPOSITE_BUY + 7.25, 7.2, True),          # float: round(7.25, 1)
    (COMPOSITE_BUY - 12.0, 12.0, False),
    (0, float(COMPOSITE_BUY), False),
    (100, float(100 - COMPOSITE_BUY), True),
])
def test_buy_boundary_reads_the_buy_line(x, pts, above):
    bb = vd.buy_boundary({"total": x}, "equity")
    assert bb == {"score": float(x), "line": COMPOSITE_BUY, "pts": round(abs(x - COMPOSITE_BUY), 1),
                  "above": above}
    assert bb["pts"] == pytest.approx(pts, abs=0.11)


def test_buy_boundary_score_source_by_basis():
    r = {"total": 70.0, "etf_total": 50.0}
    assert vd.buy_boundary(r, "equity")["score"] == 70.0
    assert vd.buy_boundary(r, "etf")["score"] == 50.0
    assert vd.buy_boundary(r, "anything-else")["score"] == 70.0
    assert vd.buy_boundary(r, "withheld") is None
    assert vd.buy_boundary({"total": 70.0}, "etf") is None        # an ETF with no etf_total
    assert vd.buy_boundary({"etf_total": 70.0}, "equity") is None


@pytest.mark.parametrize("bad", _BAD)
def test_buy_boundary_unreadable_score_is_none(bad):
    assert vd.buy_boundary({"total": bad}, "equity") is None
    assert vd.buy_boundary({"etf_total": bad}, "etf") is None


@pytest.mark.parametrize("r", [None, "x", 5, [], ()])
def test_buy_boundary_non_dict_row_is_none(r):
    assert vd.buy_boundary(r, "equity") is None


def test_buy_boundary_follows_a_patched_constant(monkeypatch):
    r = {"total": 70.0}
    assert vd.buy_boundary(r, "equity")["above"] is True
    monkeypatch.setattr(vd, "COMPOSITE_BUY", COMPOSITE_BUY + 10)
    moved = vd.buy_boundary(r, "equity")
    assert moved["line"] == COMPOSITE_BUY + 10 and moved["above"] is False and moved["pts"] == 5.0


# ═══════════════ held_boundaries ════════════════════════════════════════════════════════
def test_held_boundaries_shape_and_values():
    x = 70.0
    hb = vd.held_boundaries(x, in_earnings_window=True)
    assert hb == {
        "score": 70.0,
        "add": {"line": COMPOSITE_STRONG_BUY, "gap_pct": ADD_WINNER_MIN_GAP_PCT,
                "pts": round(abs(x - COMPOSITE_STRONG_BUY), 1), "met": False},
        "trim": {"line": COMPOSITE_HOLD, "pts": round(abs(x - COMPOSITE_HOLD), 1), "below": False},
        "exit": {"line": COMPOSITE_SELL, "pts": round(abs(x - COMPOSITE_SELL), 1), "below": False},
    }


@pytest.mark.parametrize("window", [False, None, "yes", 1, 0])
def test_held_boundaries_exit_exists_only_when_the_window_is_known_open(window):
    # Act Today never exits on an unread date (sell_signal_trim._window: in_win False on a failed
    # read; the exit needs `in_win and not maybe`), so only an explicit True carries an exit line
    hb = vd.held_boundaries(50.0, in_earnings_window=window)
    assert hb["exit"] is None and set(hb) == {"score", "add", "trim", "exit"}


def test_held_boundaries_open_window_exit_has_no_conditional_key():
    ex = vd.held_boundaries(50.0, in_earnings_window=True)["exit"]
    assert set(ex) == {"line", "pts", "below"}


@pytest.mark.parametrize("line,key,flag", [
    (COMPOSITE_STRONG_BUY, "add", "met"),
    (COMPOSITE_HOLD, "trim", "below"),
    (COMPOSITE_SELL, "exit", "below"),
])
def test_held_boundaries_flags_at_each_line(line, key, flag):
    on = vd.held_boundaries(line, in_earnings_window=True)[key]
    below = vd.held_boundaries(line - 0.01, in_earnings_window=True)[key]
    above = vd.held_boundaries(line + 0.01, in_earnings_window=True)[key]
    # `met` is "at or above"; `below` is "strictly under"
    if flag == "met":
        assert (on[flag], below[flag], above[flag]) == (True, False, True)
    else:
        assert (on[flag], below[flag], above[flag]) == (False, True, False)
    assert on["pts"] == 0.0 and below["pts"] == 0.0 and above["pts"] == 0.0   # 0.01 rounds to 0.0


@pytest.mark.parametrize("bad", _BAD)
def test_held_boundaries_unreadable_score_is_none(bad):
    assert vd.held_boundaries(bad, in_earnings_window=True) is None


def test_held_boundaries_follow_patched_constants(monkeypatch):
    for name, key, bump in (("COMPOSITE_STRONG_BUY", "add", 3), ("COMPOSITE_HOLD", "trim", 3),
                            ("COMPOSITE_SELL", "exit", 3)):
        base = vd.held_boundaries(60.0, in_earnings_window=True)[key]
        monkeypatch.setattr(vd, name, getattr(vd, name) + bump)
        moved = vd.held_boundaries(60.0, in_earnings_window=True)[key]
        assert moved["line"] == base["line"] + bump and moved["pts"] != base["pts"], name
    monkeypatch.setattr(vd, "ADD_WINNER_MIN_GAP_PCT", 12.0)
    assert vd.held_boundaries(60.0, in_earnings_window=True)["add"]["gap_pct"] == 12.0


def test_the_module_reads_the_constants_module_values():
    from stock_analyzer import constants as C
    for n in ("COMPOSITE_BUY", "COMPOSITE_STRONG_BUY", "COMPOSITE_HOLD", "COMPOSITE_SELL",
              "ADD_WINNER_MIN_GAP_PCT"):
        assert getattr(vd, n) == getattr(C, n), n


# ═══════════════ buy_line ═══════════════════════════════════════════════════════════════
def test_buy_line_every_variant_exactly():
    L = _g(COMPOSITE_BUY)
    above = vd.buy_boundary({"total": COMPOSITE_BUY + 3.04}, "equity")
    assert vd.buy_line(above, "nvda") == (
        f"NVDA's score {COMPOSITE_BUY + 3.04:.1f} is 3.0 pts above the Buy line ({L}); below it "
        "the verdict becomes Hold and the app doesn't buy NVDA.")
    at = vd.buy_boundary({"total": COMPOSITE_BUY}, "equity")
    assert vd.buy_line(at, "NVDA") == (
        f"NVDA's score {COMPOSITE_BUY:.1f} is at the Buy line ({L}); below it the verdict becomes "
        "Hold and the app doesn't buy NVDA.")
    below = vd.buy_boundary({"total": COMPOSITE_BUY - 4.0}, "equity")
    assert vd.buy_line(below, "NVDA") == (
        f"NVDA's score {COMPOSITE_BUY - 4.0:.1f} is 4.0 pts below the Buy line ({L}); the app "
        "doesn't buy NVDA below it.")
    just = vd.buy_boundary({"total": COMPOSITE_BUY - 0.01}, "equity")
    assert vd.buy_line(just, "NVDA") == (
        f"NVDA's score {COMPOSITE_BUY - 0.01:.1f} is just below the Buy line ({L}); the app "
        "doesn't buy NVDA below it.")


def test_buy_line_none_and_malformed():
    assert vd.buy_line(None, "X") is None
    for bad in ("x", 3, [], {}, {"score": 1}):
        assert vd.buy_line(bad, "X") is None


def test_buy_line_follows_a_patched_line(monkeypatch):
    monkeypatch.setattr(vd, "COMPOSITE_BUY", 60)
    bb = vd.buy_boundary({"total": 61.0}, "equity")
    assert "(60)" in vd.buy_line(bb, "x")


# ═══════════════ held_lines ═════════════════════════════════════════════════════════════
SB, HD, SL, GP = _g(COMPOSITE_STRONG_BUY), _g(COMPOSITE_HOLD), _g(COMPOSITE_SELL), _g(
    ADD_WINNER_MIN_GAP_PCT)


def test_held_lines_a_score_inside_every_band_with_the_window_open():
    x = 60.0
    lines = vd.held_lines(vd.held_boundaries(x, in_earnings_window=True), "abc")
    add_pts, trim_pts, exit_pts = (round(abs(x - COMPOSITE_STRONG_BUY), 1),
                                   round(abs(x - COMPOSITE_HOLD), 1),
                                   round(abs(x - COMPOSITE_SELL), 1))
    assert lines == [
        f"Grow Today adds to ABC at Strong Buy ({SB}) with the stop at least {GP}% below; "
        f"ABC is {add_pts:.1f} pts short.",
        f"Act Today's sell-signal trim starts below {HD}; ABC is {trim_pts:.1f} pts above it.",
        f"In the earnings window a score below {SL} is a full exit on Act Today; ABC is "
        f"{exit_pts:.1f} pts above it.",
    ]


def test_held_lines_no_exit_line_when_the_window_is_closed():
    lines = vd.held_lines(vd.held_boundaries(60.0, in_earnings_window=False), "ABC")
    assert len(lines) == 2 and "earnings window" not in " ".join(lines)


def test_held_lines_add_met_and_just_short():
    met = vd.held_lines(vd.held_boundaries(COMPOSITE_STRONG_BUY, in_earnings_window=False), "abc")[0]
    assert met == (f"ABC is at or above Grow Today's add line (Strong Buy, {SB}); the add itself is "
                   f"Grow Today's call on 🏠 Home, when the stop is at least {GP}% below.")
    short = vd.held_lines(vd.held_boundaries(COMPOSITE_STRONG_BUY - 0.01, in_earnings_window=False),
                          "abc")[0]
    assert short == (f"Grow Today adds to ABC at Strong Buy ({SB}) with the stop at least {GP}% "
                     "below; ABC is just short.")


def test_held_lines_trim_variants():
    at = vd.held_lines(vd.held_boundaries(COMPOSITE_HOLD, in_earnings_window=False), "abc")[1]
    assert at == f"Act Today's sell-signal trim starts below {HD}; ABC is at it."
    just = vd.held_lines(vd.held_boundaries(COMPOSITE_HOLD - 0.01, in_earnings_window=False), "abc")[1]
    assert just == (f"ABC is just below {HD}, where Act Today's sell-signal trim starts; the trim is "
                    "Act Today's call on 🏠 Home.")
    x = COMPOSITE_HOLD - 5.0
    below = vd.held_lines(vd.held_boundaries(x, in_earnings_window=False), "abc")[1]
    assert below == (f"ABC is 5.0 pts below {HD}, where Act Today's sell-signal trim starts; the "
                     "trim is Act Today's call on 🏠 Home.")


def test_held_lines_exit_variants_window_true():
    at = vd.held_lines(vd.held_boundaries(COMPOSITE_SELL, in_earnings_window=True), "abc")[2]
    assert at == f"In the earnings window a score below {SL} is a full exit on Act Today; ABC is at it."
    just = vd.held_lines(vd.held_boundaries(COMPOSITE_SELL - 0.01, in_earnings_window=True), "abc")[2]
    assert just == (f"ABC is just below {SL}, the earnings-window full-exit line; the exit is Act "
                    "Today's call on 🏠 Home.")
    below = vd.held_lines(vd.held_boundaries(COMPOSITE_SELL - 6.0, in_earnings_window=True), "abc")[2]
    assert below == (f"ABC is 6.0 pts below {SL}, the earnings-window full-exit line; the exit is "
                     "Act Today's call on 🏠 Home.")


@pytest.mark.parametrize("window", [False, None])
@pytest.mark.parametrize("x", [COMPOSITE_SELL - 5.0, COMPOSITE_SELL, COMPOSITE_SELL + 5.0, 60.0])
def test_held_lines_have_no_exit_sentence_unless_the_window_is_known_open(window, x):
    lines = vd.held_lines(vd.held_boundaries(x, in_earnings_window=window), "abc")
    assert len(lines) == 2
    text = " ".join(lines)
    assert "earnings" not in text and "full exit" not in text and "If ABC" not in text


def test_held_lines_none_and_malformed_are_empty():
    assert vd.held_lines(None, "X") == []
    for bad in ("x", 3, [], {}, {"score": 1}):
        assert vd.held_lines(bad, "X") == []


def test_held_lines_follow_patched_constants(monkeypatch):
    monkeypatch.setattr(vd, "COMPOSITE_STRONG_BUY", 80)
    monkeypatch.setattr(vd, "COMPOSITE_HOLD", 50)
    monkeypatch.setattr(vd, "COMPOSITE_SELL", 35)
    monkeypatch.setattr(vd, "ADD_WINNER_MIN_GAP_PCT", 10.0)
    lines = vd.held_lines(vd.held_boundaries(60.0, in_earnings_window=True), "x")
    assert "Strong Buy (80)" in lines[0] and "at least 10% below" in lines[0]
    assert "below 50;" in lines[1] and "below 35 " in lines[2]


@pytest.mark.parametrize("x", [COMPOSITE_BUY - 30, COMPOSITE_HOLD - 0.01, COMPOSITE_HOLD,
                               COMPOSITE_SELL - 0.01, COMPOSITE_SELL, 60.0, COMPOSITE_STRONG_BUY,
                               99.0])
def test_no_line_carries_a_golden_rule_phrase(x):
    texts = [vd.buy_line(vd.buy_boundary({"total": x}, "equity"), "abc")]
    for w in (True, False, None):
        texts += vd.held_lines(vd.held_boundaries(x, in_earnings_window=w), "abc")
    for t in texts:
        assert t, t
        low = t.lower()
        assert not [p for p in _GOLDEN_RULE_PHRASES if p in low], t
        assert "$" not in t and "**" not in t


def test_helpers_never_raise_on_garbage():
    for bad in _BAD:
        vd.buy_boundary(bad, bad)
        vd.held_boundaries(bad, in_earnings_window=bad)
        vd.buy_line(bad, bad)
        vd.held_lines(bad, bad)


def test_compute_is_untouched_by_the_new_helpers():
    # the R1 identity block lives in tests/test_verdict_distance.py; this only pins the shape
    out = vd.compute({"total": 70.0})
    assert set(out) == {"composite", "upgrade", "downgrade"} and out["composite"] == 70.0


# ═══════════════ coupling pins: the helper can't drift from the rules it describes ═══════
def _held_row(signal, score, gap):
    return {"Signal": signal, "Score": score, "Gap to Stop (%)": gap}


def test_the_add_line_is_the_add_to_winner_rule():
    # held "Strong Buy" row at the Strong Buy line with the gap met: the add rule passes
    assert dbr._add_entry_ok(_held_row("Strong Buy", COMPOSITE_STRONG_BUY,
                                       ADD_WINNER_MIN_GAP_PCT)) is True
    assert vd.held_boundaries(COMPOSITE_STRONG_BUY, in_earnings_window=False)["add"]["met"] is True
    # a "Buy" signal clears COMPOSITE_BUY but is not Strong Buy: no add (the helper's line is Strong Buy)
    assert dbr._add_entry_ok(_held_row("Buy", COMPOSITE_STRONG_BUY + 5,
                                       ADD_WINNER_MIN_GAP_PCT)) is False
    assert dbr._add_entry_ok(_held_row("Strong Buy", COMPOSITE_STRONG_BUY,
                                       ADD_WINNER_MIN_GAP_PCT - 0.1)) is False
    # and the label a score carries flips to Strong Buy exactly at the helper's line
    assert scoring.recommendation(COMPOSITE_STRONG_BUY)["label"] == "Strong Buy"
    assert scoring.recommendation(COMPOSITE_STRONG_BUY - 0.01)["label"] != "Strong Buy"


def test_the_exit_line_is_the_strong_sell_bucket():
    assert sell_signal_trim.bucket(COMPOSITE_SELL - 0.01) == "strong"
    assert sell_signal_trim.bucket(COMPOSITE_SELL) != "strong"
    assert vd.held_boundaries(COMPOSITE_SELL - 0.01, in_earnings_window=True)["exit"]["below"] is True
    assert vd.held_boundaries(COMPOSITE_SELL, in_earnings_window=True)["exit"]["below"] is False


def test_the_trim_line_is_where_the_sell_signal_begins():
    # The sell-signal trim is built for a held row whose Signal is a Sell word
    # (`sell_card_owner.is_sell_signal`, daily_briefing section 2); a score's Signal is
    # `scoring.recommendation(score)["label"]`: Hold at the Hold floor, Sell just under it.
    at = scoring.recommendation(COMPOSITE_HOLD)["label"]
    under = scoring.recommendation(COMPOSITE_HOLD - 0.01)["label"]
    assert (at, under) == ("Hold", "Sell")
    assert sell_card_owner.is_sell_signal(at) is False
    assert sell_card_owner.is_sell_signal(under) is True
    assert vd.held_boundaries(COMPOSITE_HOLD, in_earnings_window=False)["trim"]["below"] is False
    assert vd.held_boundaries(COMPOSITE_HOLD - 0.01, in_earnings_window=False)["trim"]["below"] is True


def test_the_buy_line_is_where_the_buy_label_begins():
    assert scoring.recommendation(COMPOSITE_BUY)["label"] == "Buy"
    assert scoring.recommendation(COMPOSITE_BUY - 0.01)["label"] == "Hold"
    assert vd.buy_boundary({"total": COMPOSITE_BUY}, "equity")["above"] is True
    assert vd.buy_boundary({"total": COMPOSITE_BUY - 0.01}, "equity")["above"] is False


# ═══════════════ apply_group: `group_decision` ══════════════════════════════════════════
def _snapshot(d):
    import copy
    return copy.deepcopy(d)


def test_group_decision_absent_when_the_step_did_not_run():
    r, _ = _firm_read()
    cand = {"df": _linked_df()}
    for bad in (None, "x", 3):
        assert afh.apply_group(bad, ticker="XYZ", candidate=cand, group_read=r) is bad
    on = _offering()
    assert afh.apply_group(on, ticker="XYZ", candidate=cand, group_read=None) is on
    off = _offering(offer_size=False)
    out = afh.apply_group(off, ticker="XYZ", candidate=cand, group_read=r)
    assert out is off and "group_decision" not in out
    assert "group_decision" not in on


def test_group_decision_on_a_clear_decision_is_the_decide_for_result(monkeypatch):
    r, _ = _firm_read()
    cand = {"df": _free_df()}
    real = gcs.decide_for(r, "XYZ", cand)
    assert real["decision"] == group_cap.CLEAR
    seen = {}

    def fake(read, ticker, candidate):
        seen["d"] = real
        return real
    monkeypatch.setattr(gcs, "decide_for", fake)
    on = _offering()
    before = _snapshot(on)
    out = afh.apply_group(on, ticker="XYZ", candidate=cand, group_read=r)
    assert out is not on and on == before                      # the input is never mutated
    assert out["group_decision"] is seen["d"] and out["offer_size"] is True
    assert "group_room" in out


@pytest.mark.parametrize("read,cand", [
    ("firm", "linked"),                  # a firm hold
    ("unread", None),                    # an unread decision
])
def test_group_decision_on_a_hold_is_the_decide_for_result(monkeypatch, read, cand):
    if read == "firm":
        r, _ = _firm_read()
        candidate = {"df": _linked_df()}
    else:
        r, candidate = _UNREAD, {"df": None}
    real = gcs.decide_for(r, "XYZ", candidate)
    assert real["decision"] != group_cap.CLEAR
    monkeypatch.setattr(gcs, "decide_for", lambda *a, **k: real)
    on = _offering()
    before = _snapshot(on)
    out = afh.apply_group(on, ticker="XYZ", candidate=candidate, group_read=r)
    assert on == before and out["offer_size"] is False
    assert out["group_decision"] is real
    assert out["hold"]["check"] == real["check"]


def test_group_decision_is_none_when_the_step_raised(monkeypatch):
    r, _ = _firm_read()

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(gcs, "decide_for", boom)
    on = _offering()
    out = afh.apply_group(on, ticker="XYZ", candidate={"df": _linked_df()}, group_read=r)
    assert out["offer_size"] is False and out["hold"]["check"] == afh.CHECK_FIT_FAILED
    assert "group_decision" in out and out["group_decision"] is None
    assert "group_decision" not in on


def test_ask_for_copies_only_the_group_room_stamp():
    import inspect
    from stock_analyzer import buy_size
    src = inspect.getsource(buy_size.ask_for)
    assert "group_decision" not in src and 'decision["group_room"]' in src


# ═══════════════ also_held_line ═════════════════════════════════════════════════════════
def test_also_held_line_default_reproduces_the_home_text():
    r, _ = _firm_read()
    d = gcs.decide_for(r, "XYZ", {"df": _linked_df()})
    c = gcs.clause(d)
    assert c
    assert gcs.also_held_line(d) == gcs._ALSO_HELD + c == f"Also held when the trend lifts: {c}"


def test_also_held_line_other_lift_wording():
    r, _ = _firm_read()
    d = gcs.decide_for(r, "XYZ", {"df": _linked_df()})
    assert gcs.also_held_line(d, lifts="today's hold") == (
        f"Also held when today's hold lifts: {gcs.clause(d)}")


def test_also_held_line_clear_is_none():
    r, _ = _firm_read()
    d = gcs.decide_for(r, "XYZ", {"df": _free_df()})
    assert d["decision"] == group_cap.CLEAR
    assert gcs.also_held_line(d) is None
    assert gcs.also_held_line({"decision": group_cap.CLEAR, "reason": "x"}) is None


@pytest.mark.parametrize("bad", [None, "x", 3, [], {}, {"decision": "hold"},
                                 {"decision": "hold", "reason": ""},
                                 {"decision": "hold", "reason": 5}])
def test_also_held_line_unusable_decision_is_the_unread_line(bad):
    assert gcs.also_held_line(bad) == gcs._ALSO_HELD_UNREAD
    assert gcs.also_held_line(bad, lifts="today's hold") == (
        "Also held when today's hold lifts: the group check didn't complete.")


def test_also_held_line_a_raising_clause_is_the_unread_line(monkeypatch):
    def boom(d):
        raise RuntimeError("x")
    monkeypatch.setattr(gcs, "clause", boom)
    assert gcs.also_held_line({"decision": "hold", "reason": "a: b"}) == gcs._ALSO_HELD_UNREAD


def test_the_trend_held_card_text_is_the_helpers_line():
    r, _ = _firm_read()
    d = gcs.decide_for(r, "XYZ", {"df": _linked_df()})
    grow = {"trend_held_pick_cards": [{"ticker": "XYZ"}], "trend_held_add_cards": []}
    out = gcs.annotate_trend_held(grow, r, {"XYZ": {"df": _linked_df()}})
    assert out["trend_held_pick_cards"][0]["group_also_held"] == gcs.also_held_line(d)


def test_the_sell_signal_trim_is_built_only_for_rows_that_pass_is_sell_signal():
    """The Brief's Sell loop (daily_briefing section 2) skips every row whose Signal is not a Sell
    word BEFORE it calls `sell_signal_trim.decide`; a name above the Hold floor has no trim."""
    import re
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "stock_analyzer" / "daily_briefing.py").read_text(
        encoding="utf-8")
    flat = re.sub(r"\s+", " ", src)
    guard = ('sig = str(row.get("Signal", "")) if not sell_card_owner.is_sell_signal(sig): continue')
    call = 'sell_signal_trim.decide(row["Ticker"], row, _ss_ent, fixed_trim, _now)'
    assert flat.count(guard) == 1 and flat.count(call) == 1
    assert flat.index(guard) < flat.index(call)
    # nothing between the guard and the call re-opens the filter with a different rule on the signal
    between = flat[flat.index(guard):flat.index(call)]
    assert between.count("is_sell_signal") == 1

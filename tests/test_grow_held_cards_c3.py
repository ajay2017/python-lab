"""Round (b) C3 (docs/plans/grow-not-buying-day.md section 1.4 - 1.6, 3 item 3, 5 "C3"; owner
2026-12-01, mockup approved): the names the S&P 500 trend held are greyed cards under ONE trend
box, the hero tone card says the trend also holds new entries, and the bear day carries the
trend caption.

Covers: the two always-present card keys of `trend_hold.apply_to_grow` (equal to the originals
minus `sizing`, input untouched, JSON-safe, `[]` on every other path) and that the ledger, the
budget collector and the G-32 shadow rows are IDENTICAL with and without them; the wording
helpers (`grow_held_heading`, `held_chip`, `card_hold_sentence`, `hero_clause`,
`bear_caption`); `entry_day_view` (`hero_line`, `held_card_view` incl. an ETF pick and a
legacy identity record, `display_grow_for_disclosures`, `card_line_is_unsized`); the
CorrUnreadReasonNarrow string; and the app.py wiring pins.  No network, no DB."""
from __future__ import annotations

import ast
import copy
import json
import re
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import budget_view, corr_add_unread, g32_shadow, gate_ledger
from stock_analyzer import journal_read, macro_read, tone_freshness
from stock_analyzer import entry_day_view as edv
from stock_analyzer import signal_reconciliation as sr
from stock_analyzer import trend_hold as th
from tests._ast_cache import shared_tree, source_segment

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
APP = (ROOT / "app.py").read_text(encoding="utf-8")
EDV_SRC = (ROOT / "stock_analyzer" / "entry_day_view.py").read_text(encoding="utf-8")
ET = ZoneInfo("America/New_York")

_NOW = datetime(2026, 12, 1, 10, 0, tzinfo=ET)          # Tue: as-of Mon 2026-11-30


def _result(label):
    return {"as_of": date(2026, 11, 30),
            "indices": [{"symbol": "^GSPC", "label": label, "reason": "below both averages",
                         "confirm_k": 3}],
            "sectors": [], "not_checked": []}


HOLD_F = th.state_from(_result("falling"), _NOW)
HOLD_W = th.state_from(_result("weakening"), _NOW)
CLEAR_S = th.state_from(_result("steady"), _NOW)
UNKNOWN = th.state_from(None, _NOW)

_GO_ONE = ("Breakout today · Score: Buy (80/100) — technical momentum and full-score "
           "analysis agree. " + sr.GO_TAIL)
_OK_RR = {"rr": 2.5, "state": "ok", "why": "ok"}
_BAD_RR = {"rr": 0.6, "state": "ok", "why": "ok"}
_SENT_F = "Not a buy today: the S&P 500 trend is Falling (as of Mon Nov 30 close)."
_CARD_KEYS = ("ticker", "chip", "score_line", "sector", "verdict_label", "conviction_text",
              "mover_pct", "one_liner", "thesis", "rr_text", "group_line")


def _pick(tk="TER", **kw):
    it = {"ticker": tk, "sector": "Semiconductors", "price": 101.5, "score": 72.0,
          "composite_score": 79.0, "composite_label": "Buy", "asset_type": "stock",
          "conviction": "high", "thesis": "A thesis.", "entry_rr": _OK_RR,
          "is_mover": False, "day_change": 1.2,
          "sizing": {"shares": 10, "total_cost": 1015.0, "stop": 90.0},
          "xref": {"verdict_reconciled": {"label": "✅ Go", "color": "#22c55e",
                                          "one_liner": _GO_ONE}}}
    it.update(kw)
    return it


def _etf(tk="VOO"):
    return _pick(tk, asset_type="etf", score=None, sector="Broad Market",
                 composite_score=91.0, composite_label="Strong Buy")


def _add(tk="MSFT", **kw):
    it = {"ticker": tk, "signal": "Strong Hold", "score": 70.0, "pnl_pct": 12.34,
          "sector": "Technology", "thesis": "Added thesis.", "entry_rr": _OK_RR,
          "sizing": {"shares": 3, "total_cost": 1200.0, "stop": 300.0}}
    it.update(kw)
    return it


def _grow(**kw):
    g = {"tone": "bull", "entry_hold": None, "message": None,
         "new_picks": [_pick(), _etf()], "add_positions": [_add()],
         "overflow_picks": [{"ticker": "OVF", "composite_score": 70.0, "reason": "pacing"}],
         "flat_day_held": [{"ticker": "FLT", "composite_score": 66.0, "reason": "flat"}]}
    g.update(kw)
    return g


def _early_hold(phase="pre_open", reason="the market hasn't opened yet"):
    return {"check": "tone_not_today", "phase": phase, "reason": reason,
            "clears_when": "after the open", "banner": "⏸ held.", "session": None}


# ═══ apply_to_grow: the two card keys ════════════════════════════════════════

def test_full_evaluation_hold_card_keys_are_the_originals_minus_sizing_only():
    g = _grow()
    out = th.apply_to_grow(g, HOLD_F)
    assert out["trend_held_pick_cards"] == [
        {k: v for k, v in p.items() if k != "sizing"} for p in g["new_picks"]]
    assert out["trend_held_add_cards"] == [
        {k: v for k, v in a.items() if k != "sizing"} for a in g["add_positions"]]
    for c in out["trend_held_pick_cards"] + out["trend_held_add_cards"]:
        assert "sizing" not in c
    assert [c["ticker"] for c in out["trend_held_pick_cards"]] == ["TER", "VOO"]
    assert out["trend_held_pick_cards"][1]["asset_type"] == "etf"
    json.dumps(out["trend_held_pick_cards"])
    json.dumps(out["trend_held_add_cards"])


def test_card_keys_are_shallow_copies_never_the_input_dicts():
    g = _grow()
    out = th.apply_to_grow(g, HOLD_F)
    for src, card in zip(g["new_picks"], out["trend_held_pick_cards"]):
        assert card is not src
        assert "sizing" in src                      # the original keeps its sizing


def test_trend_unread_full_evaluation_day_carries_the_card_keys_too():
    g = _grow()
    out = th.apply_to_grow(g, UNKNOWN)
    assert out["entry_hold"]["check"] == "trend_unread"
    assert [c["ticker"] for c in out["trend_held_pick_cards"]] == ["TER", "VOO"]
    assert [c["ticker"] for c in out["trend_held_add_cards"]] == ["MSFT"]
    assert all("sizing" not in c for c in out["trend_held_pick_cards"])


def test_non_dict_items_are_skipped_in_the_card_keys():
    g = _grow(new_picks=[_pick(), None, "x", 3], add_positions=[None, _add()])
    out = th.apply_to_grow(g, HOLD_F)
    assert [c["ticker"] for c in out["trend_held_pick_cards"]] == ["TER"]
    assert [c["ticker"] for c in out["trend_held_add_cards"]] == ["MSFT"]


def test_apply_to_grow_never_mutates_its_input_with_the_card_keys():
    g = _grow()
    snap = copy.deepcopy(g)
    for st in (None, CLEAR_S, HOLD_F, UNKNOWN):
        th.apply_to_grow(g, st)
        assert g == snap
    assert "trend_held_pick_cards" not in g


def test_card_keys_are_empty_lists_on_every_other_path():
    g = _grow()
    cases = [
        th.apply_to_grow(g, None),                                       # not wired
        th.apply_to_grow(g, CLEAR_S),                                    # clear
        th.apply_to_grow(_grow(entry_hold=_early_hold()), HOLD_F),       # early-return day
        th.apply_to_grow(_grow(entry_hold=_early_hold("after_close")), HOLD_F),
        th.apply_to_grow(_grow(entry_hold=_early_hold()), UNKNOWN),
        th.apply_to_grow(_grow(tone="bear"), HOLD_F),                    # bear early return
        th.apply_to_grow(_grow(tone="bear"), UNKNOWN),
    ]
    for out in cases:
        assert out["trend_held_pick_cards"] == [] and out["trend_held_add_cards"] == []
        json.dumps(out["trend_held_pick_cards"])


def test_non_dict_grow_comes_back_as_given():
    assert th.apply_to_grow(None, HOLD_F) is None
    assert th.apply_to_grow("x", HOLD_F) == "x"


def test_ledger_records_are_unchanged_by_the_card_keys():
    out = th.apply_to_grow(_grow(), HOLD_F)
    for rec in out["trend_held_picks"] + out["trend_held_adds"]:
        assert set(rec) == {"ticker", "gate_id", "check", "price", "composite_score",
                            "momentum_score", "sector", "asset_type", "reason",
                            "clears_when", "counterfactual", "gate_value", "gate_threshold"}
    assert [r["ticker"] for r in out["trend_held_picks"]] == ["TER", "VOO"]
    assert [r["ticker"] for r in out["trend_held_adds"]] == ["MSFT"]
    assert {i["held_from"] for i in out["trend_held_other"]} == {"overflow_picks",
                                                                  "flat_day_held"}


def _without_cards(d):
    return {k: v for k, v in d.items()
            if k not in ("trend_held_pick_cards", "trend_held_add_cards")}


def test_invariance_gate_ledger_budget_and_g32_shadow_ignore_the_card_keys():
    out = th.apply_to_grow(_grow(), HOLD_F)
    assert out["trend_held_pick_cards"]                       # the keys ARE present
    bare = _without_cards(out)
    rows = gate_ledger.build_suppression_rows(out, rec_date="2026-12-01", source="app",
                                              tone="bull")
    assert rows                                               # G-37g rows exist (non-vacuous)
    assert rows == gate_ledger.build_suppression_rows(bare, rec_date="2026-12-01",
                                                      source="app", tone="bull")
    assert budget_view.collect_candidates(out) == []
    assert budget_view.collect_candidates(bare) == []
    shadow = g32_shadow.build_shadow_rows(out, "2026-12-01", "app")
    assert shadow == g32_shadow.build_shadow_rows(bare, "2026-12-01", "app")


# ═══ wording helpers ═════════════════════════════════════════════════════════

def test_grow_held_heading():
    assert th.grow_held_heading("picks", 2) == ("Would otherwise be today's picks (2) — "
                                                 "no size, not buy calls")
    assert th.grow_held_heading("adds", 1) == ("Would otherwise be today's adds (1) — "
                                                "no size, not buy calls")
    assert th.grow_held_heading("other", 1) is None
    assert th.grow_held_heading(None, 1) is None
    for k in ("picks", "adds"):
        assert "Ready" not in th.grow_held_heading(k, 3)


def test_held_chip_states():
    assert th.held_chip(HOLD_F) == "📉 Held — market trend"
    assert th.held_chip(HOLD_W) == "📉 Held — market trend"
    assert th.held_chip(UNKNOWN) == "⏸ Held — trend unread"
    assert th.held_chip(CLEAR_S) is None
    assert th.held_chip(None) is None


def test_card_hold_sentence_states():
    assert th.card_hold_sentence(HOLD_F) == _SENT_F
    assert th.card_hold_sentence(HOLD_W) == ("Not a buy today: the S&P 500 trend is Weakening "
                                              "(as of Mon Nov 30 close).")
    assert th.card_hold_sentence(UNKNOWN) == ("Not a buy today: the S&P 500 trend couldn't "
                                               "be read.")
    assert th.card_hold_sentence(CLEAR_S) is None
    assert th.card_hold_sentence(None) is None


def test_hero_clause_states():
    assert th.hero_clause(HOLD_F) == ("The S&P 500 trend also holds them (Falling, as of "
                                      "Mon Nov 30 close).")
    assert th.hero_clause(HOLD_F, lead=True) == (
        "The S&P 500 trend also holds new entries (Falling, as of Mon Nov 30 close).")
    assert th.hero_clause(UNKNOWN) == ("The S&P 500 trend couldn't be read, which also "
                                       "holds them.")
    assert th.hero_clause(UNKNOWN, lead=True) == ("The S&P 500 trend couldn't be read, which "
                                                  "also holds new entries.")
    assert th.hero_clause(CLEAR_S) is None and th.hero_clause(CLEAR_S, lead=True) is None
    assert th.hero_clause(None) is None and th.hero_clause("hold") is None


def test_bear_caption_states():
    assert th.bear_caption(HOLD_F) == (
        "Also held by the market trend: the S&P 500 is Falling (as of Mon Nov 30 close); "
        f"that hold clears {th._CLEARS_HOLD}.")
    assert th.bear_caption(UNKNOWN) == ("Also held: the S&P 500 trend couldn't be read, so "
                                        "new entries stay held until it can be.")
    assert th.bear_caption(CLEAR_S) is None and th.bear_caption(None) is None


def test_overflow_footer_three_states():
    hold = th.overflow_footer(HOLD_F)
    assert hold == ("Same checks as the picks above, held back by pacing; today the S&P 500 "
                    "trend also holds them. No share size — not a second buy list.")
    assert th.overflow_footer(HOLD_W) == hold
    unread = th.overflow_footer(UNKNOWN)
    assert unread == ("Same checks as the picks above, held back by pacing; today the S&P 500 "
                      "trend couldn't be read, which also holds them. No share size — not a "
                      "second buy list.")
    assert th.overflow_footer(CLEAR_S) is None
    assert th.overflow_footer(None) is None
    for s in (hold, unread):
        assert "$" not in s and "**" not in s
        assert "only by pacing" not in s and "Ready to Enter" not in s


def test_held_watchlist_tag_never_points_at_ready_to_enter():
    assert th.HELD_WATCHLIST_TAG == "📋 On your Watchlist"
    assert "Ready" not in th.HELD_WATCHLIST_TAG


def test_the_new_helpers_carry_no_dollar_sign_or_markdown_bold():
    for ts in (HOLD_F, HOLD_W, UNKNOWN):
        for s in (th.held_chip(ts), th.card_hold_sentence(ts), th.hero_clause(ts),
                  th.hero_clause(ts, lead=True), th.bear_caption(ts)):
            assert "$" not in s and "**" not in s


# ═══ entry_day_view.hero_line ════════════════════════════════════════════════

def _hero(grow, tone="bull"):
    return edv.day_state(grow, tone=tone)["hero_line"]


@pytest.mark.parametrize("check,phase,reason", [
    ("tone_not_today", "pre_open", "the market hasn't opened yet"),
    ("tone_not_today", "after_close", "today's session has closed"),
    ("tone_not_today", "closed_day", "the market is closed today"),
    ("tone_not_today", "earlier_day", "the read is from an earlier session"),
    ("macro_unread", None, "the macro calendar couldn't be read"),
    ("trades_unread", None, "your trades couldn't be read"),
])
def test_hero_line_for_every_time_or_data_hold_kind(check, phase, reason):
    hold = {"check": check, "reason": reason, "clears_when": "later", "banner": "b"}
    if phase:
        hold["phase"] = phase
    assert _hero(_grow(entry_hold=hold, new_picks=[], add_positions=[])) == (
        f"New entries held: {reason}.")


_TUE_PRE = datetime(2026, 12, 1, 8, 0, tzinfo=ET)
_TUE_POST = datetime(2026, 12, 1, 16, 30, tzinfo=ET)
_SAT = datetime(2026, 12, 5, 10, 0, tzinfo=ET)
_MON_EARLIER = datetime(2026, 11, 30, 10, 0, tzinfo=ET)
_TODAY = date(2026, 12, 1)


def _real_holds():
    """(label, hold dict) from the REAL builders, never invented reason strings."""
    pre = tone_freshness._not_today_hold(_TUE_PRE, _TODAY, _TUE_PRE)
    post = tone_freshness._not_today_hold(_TUE_POST, _TODAY, _TUE_POST)
    closed = tone_freshness._not_today_hold(_SAT, date(2026, 12, 5), _SAT)
    earlier = tone_freshness._not_today_hold(_MON_EARLIER, _TODAY, _TUE_PRE)
    return [
        ("pre_open", pre), ("after_close", post), ("closed_day", closed),
        ("earlier_day", earlier),
        ("macro", macro_read.grow_hold()), ("macro_merged", macro_read.grow_hold(pre)),
        ("journal", journal_read.grow_hold()), ("journal_merged", journal_read.grow_hold(post)),
        ("trend_hold", th.grow_hold(HOLD_F)), ("trend_unknown", th.grow_hold(UNKNOWN)),
    ]


@pytest.mark.parametrize("label,hold", _real_holds(), ids=[l for l, _ in _real_holds()])
def test_hero_line_from_the_real_hold_builders(label, hold):
    assert isinstance(hold, dict) and hold.get("reason"), label
    line = _hero(_grow(entry_hold=hold, new_picks=[], add_positions=[]))
    assert line.startswith("New entries held: ")
    assert line.endswith(".") and not line.endswith("..")
    assert ".." not in line
    assert hold["reason"] in line
    assert line == f"New entries held: {hold['reason']}."


@pytest.mark.parametrize("trend_state,clause", [
    (HOLD_F, "also holds them (Falling, as of Mon Nov 30 close; today's close is read "
             "tomorrow)."),
    (UNKNOWN, "couldn't be read, which also holds them."),
])
def test_hero_line_real_after_close_hold_plus_trend_via_apply_to_grow(trend_state, clause):
    post = tone_freshness._not_today_hold(_TUE_POST, _TODAY, _TUE_POST)
    g = th.apply_to_grow(_grow(entry_hold=post), trend_state)
    assert g["entry_hold"]["also_check"] in ("trend", "trend_unread")
    day = edv.day_state(g, tone="bull")
    line = day["hero_line"]
    assert day["hold_kind"] == "after_close" and day["also_trend"] is True
    assert line.startswith("New entries held: today's session has closed. ")
    assert line.endswith(clause) and line.endswith(".") and ".." not in line
    assert line.count(". ") == 1


def test_hero_line_trend_alone_matches_the_mockup():
    g = th.apply_to_grow(_grow(), HOLD_F)
    day = edv.day_state(g, tone="bull")
    assert day["state"] == "held" and day["hold_kind"] == "trend"
    assert day["hero_line"] == ("New entries held: S&P 500 trend is Falling "
                                "(as of Mon Nov 30 close).")


def test_hero_line_trend_unread_alone_has_no_second_clause():
    g = th.apply_to_grow(_grow(), UNKNOWN)
    day = edv.day_state(g, tone="bull")
    assert day["hold_kind"] == "trend_unread" and day["also_trend"] is False
    assert day["hero_line"] == "New entries held: the S&P 500 trend couldn't be read."


def test_hero_line_after_close_plus_trend_matches_the_mockup():
    g = th.apply_to_grow(_grow(entry_hold=_early_hold("after_close",
                                                      "today's session has closed")), HOLD_F)
    day = edv.day_state(g, tone="bull")
    assert day["hold_kind"] == "after_close" and day["also_trend"] is True
    assert day["hero_line"] == ("New entries held: today's session has closed. The S&P 500 "
                                "trend also holds them (Falling, as of Mon Nov 30 close; "
                                "today's close is read tomorrow).")


def test_hero_line_pre_open_plus_unread_trend():
    g = th.apply_to_grow(_grow(entry_hold=_early_hold()), UNKNOWN)
    assert _hero(g) == ("New entries held: the market hasn't opened yet. The S&P 500 trend "
                        "couldn't be read, which also holds them.")


def test_hero_line_held_with_no_reason_reads_plain():
    g = _grow(entry_hold={"check": "tone_not_today", "phase": "pre_open", "banner": "b"})
    assert _hero(g) == "New entries held."


def test_hero_line_tone_unread_is_none_even_with_a_trend_clause():
    hold = {"check": "tone_unread", "reason": "the S&P 500 read failed", "clears_when": "x",
            "banner": "b"}
    assert _hero(_grow(entry_hold=hold)) is None
    g = th.apply_to_grow(_grow(entry_hold=hold), HOLD_F)
    assert edv.day_state(g, tone="flat")["also_trend"] is True
    assert _hero(g, "flat") is None


def test_hero_line_none_when_the_trend_clears_or_is_not_wired_on_a_buying_day():
    for st in (CLEAR_S, None):
        assert _hero(th.apply_to_grow(_grow(), st)) is None


def test_hero_line_protect_day_with_and_without_the_trend():
    bear = _grow(tone="bear", new_picks=[], add_positions=[])
    assert _hero(th.apply_to_grow(bear, HOLD_F), "bear") == (
        "The S&P 500 trend also holds new entries (Falling, as of Mon Nov 30 close).")
    assert _hero(th.apply_to_grow(bear, UNKNOWN), "bear") == (
        "The S&P 500 trend couldn't be read, which also holds new entries.")
    assert _hero(th.apply_to_grow(bear, CLEAR_S), "bear") is None
    assert _hero(th.apply_to_grow(bear, None), "bear") is None
    assert edv.day_state(th.apply_to_grow(bear, None), tone="bear")["state"] == "protect"


def test_hero_line_none_on_every_other_state_and_offline():
    assert _hero(None) is None
    assert _hero(_grow(new_picks=[], add_positions=[])) is None           # no_setups
    sized = _grow(new_picks=[_pick()], add_positions=[])
    assert edv.day_state(sized, tone="bull")["state"] == "buying"
    assert _hero(sized) is None
    assert edv.day_state(None, tone="bull")["hero_line"] is None
    assert edv.day_state("garbage", tone="bull")["hero_line"] is None


def test_day_state_stays_json_safe_with_the_hero_line():
    for g in (th.apply_to_grow(_grow(), HOLD_F), th.apply_to_grow(_grow(), UNKNOWN), None):
        json.dumps(edv.day_state(g, tone="bull"))


# ═══ entry_day_view.held_card_view ═══════════════════════════════════════════

def test_held_card_view_stock_pick():
    p = _pick(is_mover=False)
    v = edv.held_card_view(p, "pick", HOLD_F)
    assert tuple(v) == _CARD_KEYS
    assert v["ticker"] == "TER" and v["chip"] == "📉 Held — market trend"
    assert v["score_line"] == "Momentum 72/100 · Composite 79/100 (Buy)"
    assert v["sector"] == "Semiconductors"
    assert v["verdict_label"] is None                 # HeldCardGoPill: no Go badge on a held card
    assert v["conviction_text"] is None               # the hold chip is the call
    assert v["mover_pct"] is None
    assert v["one_liner"] == ("Breakout today · Score: Buy (80/100) — technical momentum and "
                              "full-score analysis agree. " + _SENT_F)
    assert v["thesis"] == "A thesis."
    assert v["rr_text"] is None                       # R:R clears the bar: no note
    json.dumps(v)


@pytest.mark.parametrize("conv", ["high", "moderate", "low", "unverified", "nonsense", None])
def test_held_card_view_carries_no_conviction_text(conv):
    # HeldCardGoPill: a held card states no conviction, whatever the pick's own conviction
    assert edv.held_card_view(_pick(conviction=conv), "pick", HOLD_F)["conviction_text"] is None


def test_held_card_view_etf_pick_has_no_momentum_part():
    v = edv.held_card_view(_etf(), "pick", HOLD_F)
    assert v["score_line"] == "Composite 91/100 (Strong Buy)"
    assert "Momentum" not in v["score_line"]
    assert v["sector"] == "Broad Market" and v["mover_pct"] is None
    # an ETF pick with a numeric score still takes the no-momentum path
    v2 = edv.held_card_view(_pick(asset_type="etf", score=55.0), "pick", HOLD_F)
    assert "Momentum" not in v2["score_line"]


def test_held_card_view_mover_pick():
    v = edv.held_card_view(_pick(is_mover=True, day_change=12.34), "pick", HOLD_F)
    assert v["mover_pct"] == 12.34
    assert "Momentum" not in v["score_line"]
    assert edv.held_card_view(_pick(is_mover=True, day_change=None), "pick",
                              HOLD_F)["mover_pct"] is None
    assert edv.held_card_view(_pick(is_mover=True, day_change=float("nan")), "pick",
                              HOLD_F)["mover_pct"] is None
    assert edv.held_card_view(_pick(is_mover=False, day_change=3.0), "pick",
                              HOLD_F)["mover_pct"] is None


def test_held_card_view_pick_with_no_composite_or_label():
    v = edv.held_card_view(_pick(composite_score=None, composite_label=""), "pick", HOLD_F)
    assert v["score_line"] == "Momentum 72/100"
    v2 = edv.held_card_view(_pick(composite_label=""), "pick", HOLD_F)
    assert v2["score_line"] == "Momentum 72/100 · Composite 79/100"


def test_held_card_view_carries_no_verdict_label_even_a_legacy_one():
    p = _pick()
    p["xref"] = {"verdict_label": "Legacy Go", "verdict_one_liner": _GO_ONE}
    v = edv.held_card_view(p, "pick", HOLD_F)
    assert v["verdict_label"] is None                 # HeldCardGoPill
    assert v["one_liner"].endswith(_SENT_F)
    p["xref"] = {}
    assert edv.held_card_view(p, "pick", HOLD_F)["verdict_label"] is None


def test_held_card_view_one_liner_go_tail_swap_append_and_empty():
    swapped = edv.held_card_view(_pick(), "pick", HOLD_F)["one_liner"]
    assert sr.GO_TAIL not in swapped and swapped.endswith(_SENT_F)
    no_tail = _pick()
    no_tail["xref"]["verdict_reconciled"]["one_liner"] = "Verify first: earnings are close."
    assert edv.held_card_view(no_tail, "pick", HOLD_F)["one_liner"] == (
        "Verify first: earnings are close. " + _SENT_F)
    empty = _pick()
    empty["xref"] = {}
    assert edv.held_card_view(empty, "pick", HOLD_F)["one_liner"] == _SENT_F
    unread = edv.held_card_view(_pick(), "pick", UNKNOWN)
    assert unread["one_liner"].endswith("Not a buy today: the S&P 500 trend couldn't be read.")
    assert unread["chip"] == "⏸ Held — trend unread"


def test_held_card_view_rr_text_comes_from_the_card_note():
    v = edv.held_card_view(_pick(entry_rr=_BAD_RR), "pick", HOLD_F)
    assert v["rr_text"] == "Entry R:R 0.6:1."      # batch 1e C1: a number, no warning tail
    assert edv.held_card_view(_pick(entry_rr=None), "pick", HOLD_F)["rr_text"].startswith(
        "Entry R:R couldn't be measured")


def test_held_card_view_add():
    v = edv.held_card_view(_add(), "add", HOLD_F)
    assert tuple(v) == _CARD_KEYS
    assert v["ticker"] == "MSFT" and v["chip"] == "📉 Held — market trend"
    assert v["score_line"] == "Strong Hold · Composite 70/100 · P&L +12.3%"
    assert v["sector"] == "Technology" and v["thesis"] == "Added thesis."
    assert v["verdict_label"] is None and v["conviction_text"] is None
    assert v["mover_pct"] is None and v["one_liner"] == _SENT_F
    json.dumps(v)
    assert edv.held_card_view(_add(pnl_pct=float("nan")), "add",
                              HOLD_F)["score_line"] == "Strong Hold · Composite 70/100"
    assert edv.held_card_view(_add(pnl_pct=-4.04), "add",
                              HOLD_F)["score_line"].endswith("P&L -4.0%")


def test_held_card_view_works_on_a_legacy_identity_record():
    th_out = th.apply_to_grow(_grow(), HOLD_F)
    rec = th_out["trend_held_picks"][0]
    assert "xref" not in rec and "thesis" not in rec
    v = edv.held_card_view(rec, "pick", HOLD_F)
    assert tuple(v) == _CARD_KEYS
    assert v["ticker"] == "TER" and v["sector"] == "Semiconductors"
    assert v["score_line"] == "Composite 79/100"           # from composite_score, no label
    assert v["verdict_label"] is None and v["thesis"] is None
    assert v["conviction_text"] is None and v["mover_pct"] is None
    assert v["one_liner"] == _SENT_F
    arec = th_out["trend_held_adds"][0]
    av = edv.held_card_view(arec, "add", HOLD_F)
    assert av["ticker"] == "MSFT" and av["score_line"] == "Composite 70/100"
    assert av["thesis"] is None and av["one_liner"] == _SENT_F
    json.dumps(v), json.dumps(av)


@pytest.mark.parametrize("item", [
    None, "TER", 7, [], {}, {"ticker": "X", "score": "abc", "composite_score": "n"},
    {"ticker": "X", "composite_score": object()},
])
@pytest.mark.parametrize("kind", ["pick", "add", "bogus"])
def test_held_card_view_never_raises_on_garbage(item, kind):
    v = edv.held_card_view(item, kind, HOLD_F)
    assert set(v) == set(_CARD_KEYS)
    json.dumps(v)


def test_held_card_view_exception_fallback_keeps_identity_chip_and_sentence():
    v = edv.held_card_view({"ticker": "X", "score": "abc"}, "pick", HOLD_F)
    assert v == {"ticker": "X", "chip": "📉 Held — market trend", "score_line": None,
                 "sector": None, "verdict_label": None, "conviction_text": None,
                 "mover_pct": None, "one_liner": _SENT_F, "thesis": None, "rr_text": None,
                 "group_line": None}
    g = edv.held_card_view(None, "pick", HOLD_F)
    assert g["ticker"] is None and g["one_liner"] == _SENT_F and g["chip"] is not None


def test_held_card_view_never_mutates_the_item_and_keeps_text_raw():
    nasty = "Costs $5 <script>alert(1)</script> **bold** & more"
    p = _pick(thesis=nasty)
    snap = copy.deepcopy(p)
    v = edv.held_card_view(p, "pick", HOLD_F)
    assert p == snap
    assert v["thesis"] == nasty                     # escaped at the HTML sink, never here
    a = _add(thesis=nasty)
    assert edv.held_card_view(a, "add", HOLD_F)["thesis"] == nasty


def test_the_held_card_view_sizing_is_never_read():
    p = _pick()
    p["sizing"] = {"shares": 99, "total_cost": 9999.0}
    v = edv.held_card_view(p, "pick", HOLD_F)
    assert "99" not in json.dumps(v) and "9999" not in json.dumps(v)


def test_entry_day_view_types_no_trend_label_text():
    for word in ("Weakening", "Falling", "Steady", "Rising"):
        assert word not in EDV_SRC


# ═══ display_grow_for_disclosures ════════════════════════════════════════════

def test_display_grow_restores_overflow_and_flat_by_held_from_without_the_marker():
    g = th.apply_to_grow(_grow(), HOLD_F)
    assert g["overflow_picks"] == [] and g["flat_day_held"] == []
    snap = copy.deepcopy(g)
    d = edv.display_grow_for_disclosures(g)
    assert g == snap                                           # never mutated
    assert d is not g
    assert d["overflow_picks"] == [{"ticker": "OVF", "composite_score": 70.0,
                                    "reason": "pacing"}]
    assert d["flat_day_held"] == [{"ticker": "FLT", "composite_score": 66.0,
                                   "reason": "flat"}]
    assert all("held_from" not in i for i in d["overflow_picks"] + d["flat_day_held"])
    assert g["trend_held_other"][0]["held_from"] == "overflow_picks"   # source keeps it
    # the held cards and every other key ride along untouched
    assert d["trend_held_pick_cards"] == g["trend_held_pick_cards"]
    assert d["entry_hold"] == g["entry_hold"]


def test_display_grow_returns_a_copy_unchanged_when_there_is_nothing_to_restore():
    g = _grow()
    g["trend_held_other"] = []
    d = edv.display_grow_for_disclosures(g)
    assert d == g and d is not g
    g2 = _grow()                                    # key absent
    assert edv.display_grow_for_disclosures(g2) == g2
    g3 = _grow()
    g3["trend_held_other"] = "junk"
    assert edv.display_grow_for_disclosures(g3) == g3


def test_display_grow_non_dict_comes_back_as_given_and_junk_items_are_skipped():
    assert edv.display_grow_for_disclosures(None) is None
    assert edv.display_grow_for_disclosures("x") == "x"
    g = {"trend_held_other": [None, "x", {"ticker": "A", "held_from": "overflow_picks"},
                              {"ticker": "B", "held_from": "elsewhere"},
                              {"ticker": "C", "held_from": "flat_day_held"}]}
    d = edv.display_grow_for_disclosures(g)
    assert d["overflow_picks"] == [{"ticker": "A"}]
    assert d["flat_day_held"] == [{"ticker": "C"}]


# ═══ card_line_is_unsized (UnsizedCardGoColour) ═══════════════════════════════

def test_card_line_is_unsized_sized_unsized_and_verify_verdict():
    day = {"called": False}
    # sized = an order line exists (PickZoneGuardEmailOnly C3): shares AND a band holding the price
    sized = _pick(sizing={"shares": 10, "total_cost": 1000.0, "entry_lo": 99.0, "entry_hi": 102.0})
    unsized = _pick(sizing={"shares": 0, "budget_exhausted": True})
    assert edv.card_line_is_unsized(sized, day) is False
    assert edv.card_line_is_unsized(unsized, day) is True
    verify_sizing = {"shares": 0, "budget_exhausted": True}
    verify_base = "Verify first: earnings are close."
    verify = _pick(sizing=verify_sizing)
    verify["xref"]["verdict_reconciled"]["one_liner"] = verify_base
    # GrowCardNotABuy: an unsized Verify pick's line now says it isn't sized (so it is amber too)
    assert edv.card_line_is_unsized(verify, day) is True
    assert edv.card_one_liner(verify, day) == (
        verify_base + " Not sized today: " + budget_view.unsized_reason(verify_sizing) + ".")
    # a sized Verify pick with an order line keeps its line
    verify_sized = _pick(sizing={"shares": 10, "total_cost": 1000.0, "entry_lo": 99.0, "entry_hi": 102.0})
    verify_sized["xref"]["verdict_reconciled"]["one_liner"] = verify_base
    assert edv.card_line_is_unsized(verify_sized, day) is False
    assert edv.card_one_liner(verify_sized, day) == verify_base
    etf = _etf()
    etf["sizing"] = {"shares": 0, "budget_exhausted": True}
    assert edv.card_line_is_unsized(etf, day) is True


def test_card_line_is_unsized_never_raises():
    for bad in (None, "x", 3, {}, {"xref": 5}):
        assert edv.card_line_is_unsized(bad, None) is False
        assert edv.card_line_is_unsized(bad, "junk") is False


# ═══ CorrUnreadReasonNarrow ═════════════════════════════════════════════════

def test_corr_unread_reason_says_built_or_read_reliably():
    d = corr_add_unread.decide(None, {}, True)
    assert "the correlation map couldn't be built or read reliably" in d["reason"]
    assert "the correlation map couldn't be built)" not in d["reason"]


# ═══ app.py wiring pins ══════════════════════════════════════════════════════

def _fn(tree, name):
    return next(n for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)


def _tree():
    return shared_tree(ROOT / "app.py")


def test_pin_the_held_cards_helper_has_no_banner_and_builds_cards_from_the_view():
    helper = source_segment(APP, _fn(_tree(), "_render_grow_trend_held"))
    assert "trend_hold.banner(" not in helper
    assert "entry_day_view.held_card_view(" in helper
    assert "trend_hold.grow_held_heading(" in helper
    assert "trend_held_pick_cards" in helper and "trend_held_add_cards" in helper
    assert "_gt_held_" in helper and "_pending_page" in helper
    assert "**" not in helper                       # no markdown bold inside raw HTML
    for banned in ("sizing", "shares", "Debate", "Log BUY", "budget"):
        assert banned not in helper
    assert "_safe_text(" in helper


def test_pin_every_interpolation_in_the_held_card_html_goes_through_safe_text():
    node = _fn(_tree(), "_render_grow_trend_held")
    n_html = 0
    for js in (n for n in ast.walk(node) if isinstance(n, ast.JoinedStr)):
        consts = "".join(v.value for v in js.values if isinstance(v, ast.Constant))
        if "<" not in consts:
            continue
        n_html += 1
        for fv in (v for v in js.values if isinstance(v, ast.FormattedValue)):
            call = fv.value
            assert (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                    and call.func.id == "_safe_text"), ast.unparse(fv)
    assert n_html >= 2                              # the markup really is built here


def test_pin_tone_card_reads_the_hero_line_from_grow_day():
    assert "_safe_text(_grow_day['hero_line'])" in APP
    i = APP.index('_grow_day.get("hero_line")')
    j = APP.index("_tone_view['note']")
    assert j < i < j + 1500                         # right after the note div


def test_pin_the_held_path_uses_the_disclosure_copy_and_one_box():
    render = source_segment(APP, _fn(_tree(), "_render_grow_today"))
    i_hold = render.index('grow.get("entry_hold")')
    i_bear = render.index("if bear_msg:")
    block = render[i_hold:i_bear]
    assert "entry_day_view.display_grow_for_disclosures(grow)" in block
    flat_call = "_render_grow_flat_held(_disp, held_note=trend_hold.flat_held_note("
    assert flat_call in block
    call = "_render_grow_overflow(_disp, held_note=trend_hold.overflow_footer("
    assert call in block
    assert "_render_grow_pacing_disclosures(_disp, tone)" in block
    assert block.count("st.info(") == 1             # the ONE trend box
    assert block.index("st.info(") < block.index("_render_grow_trend_held(grow)")
    assert block.index("_render_grow_trend_held(grow)") < block.index(flat_call)
    assert block.index(call) < block.index("_render_grow_pacing_disclosures(_disp, tone)")


def test_pin_overflow_box_takes_the_held_note_and_the_buying_day_call_is_unchanged():
    body = source_segment(APP, _fn(_tree(), "_render_grow_overflow"))
    assert "held_note" in body and "trend_hold.HELD_WATCHLIST_TAG" in body
    assert "_hold_reasons.FOOTER" in body and "_hold_reasons.WATCHLIST_TAG" in body
    assert "_render_grow_overflow(grow)" in APP             # the buying-day call site


def test_pin_the_bear_path_carries_the_trend_caption_and_escapes_dollars():
    render = source_segment(APP, _fn(_tree(), "_render_grow_today"))
    i_bear = render.index("if bear_msg:")
    block = render[i_bear:i_bear + 1800]
    assert 'trend_hold.bear_caption(grow.get("trend_hold"))' in block
    assert 'st.caption(_bc.replace("$", "\\\\$"))' in block
    assert block.index("tone_freshness.bear_hold_caption(") < block.index("trend_hold.bear_caption")


def test_pin_bear_path_caption_reads_home_tone_read_at_and_no_trend_rule():
    # ToneFlipCaptionWrongRule: the bear caption comes from the one pure source, fed Home's
    # tone read time; the old trend-line / volatility rule is gone from app.py entirely.
    render = source_segment(APP, _fn(_tree(), "_render_grow_today"))
    i_bear = render.index("if bear_msg:")
    block = render[i_bear:i_bear + 1800]
    assert "tone_freshness.bear_hold_caption(" in block
    assert '_get_or_offline(_market_context, "tone_read_at")' in block
    assert "_today_et()" in block and "_now_et()" in block
    assert "Tone flips to Neutral or Growth" not in APP
    assert "recovers above its trend line" not in APP


def test_pin_pacing_disclosures_do_not_repeat_a_held_name_as_a_lead():
    seg = source_segment(APP, _fn(_tree(), "_render_grow_pacing_disclosures"))
    for k in ("trend_held_pick_cards", "trend_held_add_cards", "trend_held_picks",
              "trend_held_adds"):
        assert f'"{k}"' in seg


def test_pin_unsized_card_go_colour_and_banner_none_green():
    # GrowCardNotABuy: the colour (amber for a hold, the Go colour for a buy) is
    # grow_pick_card.pick_card_view's line_color, which reads entry_day_view's own call
    assert re.search(r'_v_one_clr\s*=\s*_pv\["line_color"\]', APP)
    assert "grow_pick_card.pick_card_view(_gp, day)" in APP
    assert "color:{_v_one_clr};font-size:0.85em;margin-top:6px;" in APP
    assert '_pb is None or _pb["muted"]' in APP


def test_pin_schema_version_is_50_and_names_the_card_keys():
    m = re.search(r"^\s*_SYNTH_SCHEMA_VER = 87  # bumped: (.*)$", APP, re.M)
    assert m
    line = m.group(1)
    assert "trend_held_pick_cards / trend_held_add_cards" in line
    assert "(round (b) C3, TrendHeldCardsGreyed); was 49: Grow Today's entry_hold also holds" in line

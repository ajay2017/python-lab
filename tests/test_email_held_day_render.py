"""HeldDayEmailBuyWords chunk 3: `notify.render_daily_action_email` states the app's call on every
part it prints no size for. The owner-approved mock: docs/mockups/2026-12-29-email-held-day-mockup.html
(2026-12-29, Q1 = approve, Q2 = a').

  * R1  a leverage-held day: no buy voice anywhere (no HIGH CONVICTION, no "Each is a buy", no thesis),
        "TOP SCAN PICK · NOT A BUY AT 9:45 AM", the Still Ready and OTHER not-a-buy lines, the banner
        once, ONE pointer under it.
  * R3  a normal all-buy day: byte-identical to HEAD except the OTHER title and the deleted footer
        sentence (documented `.replace`; the golden is `fixtures/held_day_email/head_renders.json`).
  * R4 / R5 / R6  unknown, used-up and partial days.
  * R7  a pick with shares but no order line is NO DECISION.
  * R8  "HIGH CONVICTION" / "MODERATE" in the pick header iff "→ Buy today" in the pick card.
  * R9  every interpolated string is escaped.   R10  the slot clock.   R11  one voice with Home.
"""
import html as _html
import json
import re
from pathlib import Path

import pytest

from stock_analyzer import budget_view, notify, pick_order
from stock_analyzer import watchlist_card_call as C
from tests import _card_call_grid as G
from tests import _held_day_fixtures as F

_GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "held_day_email" / "head_renders.json")
                     .read_text(encoding="utf-8"))
POINTER = "🏠 Grow Today states today's call on each name below when you open it, or that it can't decide."
_FOOTER_SENTENCE = " This email sizes each one only on the day it first clears."


def _render(**kw):
    base = dict(top_pick=F.pick(), exit_alerts=[], other_picks=[], built_at=F.T, budget=dict(F.BUDGET_OK),
                watchlist_entries=[], still_ready=[], watchlist_state="ok", list_label="this email",
                slot_time=F.SLOT)
    base.update(kw)
    return notify.render_daily_action_email(**base)[1]


def _text(html):
    """The email's visible text: tags gone, entities decoded, whitespace collapsed."""
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", html))).strip()


def _held(**kw):
    args = dict(top_pick=F.pick("AAA", F.LEVERAGE_HELD),
                other_picks=[F.other(t, F.LEVERAGE_HELD) for t in ("CCC", "DDD", "EEE")],
                budget=dict(F.BUDGET_CALLED_LEV), watchlist_entries=[F.entry("LIN", F.LEVERAGE_HELD)],
                still_ready=[{"ticker": "BBB", "score": 70.0}])
    args.update(kw)
    return _render(**args)


_LEV = f"Not buying today: {F.LEV_WHY}."


# ── R1: a leverage-held day ───────────────────────────────────────────────────

def test_r1_a_leverage_held_day_has_no_buy_voice_anywhere():
    html = _held()
    t = _text(html)
    for bad in ("HIGH CONVICTION", "MODERATE", "Each is a buy", "A buy;", "OTHER BUYS TODAY",
                F.THESIS, "→ Buy today", "sizes each one only", "no size in this email",
                "READY TO ENTER"):
        assert bad not in html and bad not in t, bad
    assert "TOP SCAN PICK · NOT A BUY AT 9:45 AM AAA" in t
    assert f"📐 {_LEV}" in t
    assert "Still Ready since yesterday: BBB — not a buy at 9:45 AM. 📐 " + _LEV in t
    assert "OTHER 🏠 GROW TODAY PICKS" in t
    assert f"NOT A BUY AT 9:45 AM — 📐 {_LEV} CCC" in t
    assert t.count("⛔ Not buying today") == 1


def test_r1_the_one_pointer_sits_under_the_banner_once():
    html = _held()
    assert _text(html).count(POINTER) == 1
    assert html.index("⛔") < html.index(_html.escape(POINTER)) < html.index("TOP SCAN PICK")


def test_r1_the_other_rows_stay_after_one_group_line_in_head_order():
    t = _text(_held())
    assert t.index("OTHER 🏠 GROW TODAY PICKS") < t.index(f"📐 {_LEV} CCC") < t.index("DDD") < t.index("EEE")
    assert t.count(f"📐 {_LEV}") >= 4        # pick, the 📋 card, Still Ready, the one OTHER group line


def test_r1_the_amber_header_and_border_state_the_call_and_the_ticker_stays():
    html = _held()
    card = F.pick_card_of(html)
    assert "border-left:4px solid #f59e0b" in card and "NOT A BUY AT 9:45 AM" in card
    assert "AAA" in card and "Tech" in card and "Momentum 80" in card and "Composite" in card
    assert "HIGH" not in card


def test_r1_the_old_label_has_gone_and_the_new_one_is_neutral_on_a_normal_day_too():
    assert "OTHER BUYS TODAY" not in _render(other_picks=[F.other("CCC")])
    assert "OTHER 🏠 GROW TODAY PICKS" in _text(_render(other_picks=[F.other("CCC")]))


def test_r1_the_footer_sentence_is_deleted_with_nothing_in_its_place():
    for html in (_held(), _render(watchlist_entries=[F.entry()])):
        t = _text(html)
        assert "This email sizes each one only on the day it first clears" not in t
        assert "you hold none of them. " in t            # the sentence before it is intact
    assert "you hold none of them. Exit signals" in _text(_render(watchlist_entries=[F.entry()]))


# ── R3: a normal day is byte-identical to HEAD apart from the two documented changes ───

def _head_to_now(html):
    return (html.replace("OTHER BUYS TODAY", "OTHER 🏠 GROW TODAY PICKS")
                .replace(_FOOTER_SENTENCE, ""))


def test_r3_a_normal_all_buy_day_matches_head_apart_from_the_other_title_and_the_footer_sentence():
    s, html = notify.render_daily_action_email(**F.normal_day_args())
    assert s == _GOLDEN["normal_day_subject"]
    assert html == _head_to_now(_GOLDEN["normal_day_html"])
    assert _FOOTER_SENTENCE in _GOLDEN["normal_day_html"] and "Each is a buy" in html
    assert POINTER not in _text(html)


@pytest.mark.parametrize("name", sorted(F.PICK_VARIANTS))
def test_r3_a_sized_pick_card_is_byte_identical_to_head(name):
    got = F.pick_card_renders(lambda **kw: notify.render_daily_action_email(**kw))[name]
    assert got == _GOLDEN["pick_cards"][name]
    assert "→ Buy today" in got


def test_r3_head_goldens_are_real_buy_cards():
    for name, card in _GOLDEN["pick_cards"].items():
        assert "→ Buy today" in card and ("HIGH CONVICTION" in card or "MODERATE" in card), name


def test_r3_a_sized_pick_stays_a_buy_beside_a_used_up_budget_in_the_email():
    html = _render(top_pick=F.pick(), budget=F.ok_budget(0.0, 5000.0),
                   other_picks=[F.other("CCC", F.EXHAUSTED)])
    assert F.pick_card_of(html) == _GOLDEN["pick_cards"]["sized"]


# ── R4: the budget couldn't be checked ────────────────────────────────────────

def test_r4_an_unknown_budget_is_no_decision_on_the_pick_still_ready_and_other_rows():
    why = "the trade log couldn't be read"
    bu = F.unsized(budget_unknown=True, budget_reason=why)
    html = _render(top_pick=F.pick("AAA", bu), other_picks=[F.other("XYZ", bu)],
                   budget=dict(F.BUDGET_UNKNOWN_STATE), still_ready=[{"ticker": "BBB"}])
    t = _text(html)
    line = f"Size withheld — today's new-position budget couldn't be checked ({why})."
    assert "TOP SCAN PICK · NO DECISION AAA" in t and f"📐 {line}" in t
    assert "NOT A BUY" not in t and "HIGH CONVICTION" not in t and "Each is a buy" not in t
    assert f"Still Ready since yesterday: BBB — no decision. 📐 {line}" in t
    assert f"NO DECISION — 📐 {line} XYZ" in t
    assert t.count(POINTER) == 1
    assert "border-left:4px solid #9ca3af" in F.pick_card_of(html)
    assert "Grow Today states today's call on each Ready Watchlist name" not in t     # no per-part pointer


# ── R5: a used-up day ─────────────────────────────────────────────────────────

def test_r5_a_used_up_day_splits_the_other_rows_into_a_buy_group_and_a_not_a_buy_group():
    html = _render(top_pick=F.pick(), budget=F.ok_budget(0.0, 5000.0),
                   other_picks=[F.other("CCC", F.BUY_SZ), F.other("DDD", F.EXHAUSTED)],
                   still_ready=[{"ticker": "BBB"}])
    t = _text(html)
    assert F.pick_card_of(html) == _GOLDEN["pick_cards"]["sized"]
    assert "Each is a buy" not in t and "A buy; no size in this email" in t       # one buy row: singular
    assert t.index("A buy; no size in this email") < t.index("CCC") < t.index("NOT A BUY AT 9:45 AM — 📐 One of today's picks") < t.index("DDD")
    assert "Still Ready since yesterday: BBB — not a buy at 9:45 AM. 📐 Not sized: today's new-position budget" in t
    assert t.count(POINTER) == 1


def test_r5_the_pointer_is_not_printed_when_only_a_watchlist_card_is_not_a_buy():
    t = _text(_render(top_pick=F.pick(), watchlist_entries=[F.entry("LIN", F.EXHAUSTED)],
                      other_picks=[F.other("CCC", F.BUY_SZ)], still_ready=[{"ticker": "BBB"}]))
    assert "NOT A BUY AT 9:45 AM · LIN" in t and POINTER not in t           # the 📋 card keeps its own


# ── R6: a partial size is a buy ───────────────────────────────────────────────

def test_r6_a_partial_pick_and_a_partial_other_row_are_buys():
    partial = dict(F.BUY_SZ, shares=7, total_cost=714.0, budget_capped=True, budget_uncapped_shares=10)
    html = _render(top_pick=F.pick(sizing=partial), other_picks=[F.other("CCC", partial)])
    t = _text(html)
    assert F.pick_card_of(html) == _GOLDEN["pick_cards"]["partial"]
    assert "Sized from what's left of today's budget — 7 of 10 shares." in t
    assert "A buy; no size in this email" in t and "NOT A BUY" not in t and POINTER not in t


# ── R7: shares but no order line ──────────────────────────────────────────────

def test_r7_a_pick_with_shares_but_no_order_line_is_no_decision_not_sized():
    no_band = dict(F.BUY_SZ, entry_lo=None, entry_hi=None)
    t = _text(_render(top_pick=F.pick(sizing=no_band)))
    assert "TOP SCAN PICK · NO DECISION" in t and "📐 Not sized: no usable price or stop." in t
    assert "HIGH CONVICTION" not in t and "→ Buy" not in t and t.count(POINTER) == 1
    t2 = _text(_render(top_pick=F.pick(sizing={})))
    assert "NO DECISION" in t2 and "Not sized: no usable price or stop." in t2


# ── the non-buy card's allowlist ──────────────────────────────────────────────

def test_a_non_buy_pick_prints_only_the_allowlist():
    sz = dict(F.LEVERAGE_HELD, ceiling_capped=True, uncapped_shares=14, capital_capped=True, capital_pct=30)
    p = F.pick("AAA", sz, entry_rr=None, price_unchecked={"why": "AAA's price couldn't be checked"})
    html = _render(top_pick=p, budget=dict(F.BUDGET_CALLED_LEV), wash_notes={"AAA": "Wash sale: AAA"},
                   new_tags={"AAA": "NEW SINCE 9:45 AM"})
    card = _text(F.pick_card_of(html))
    assert "Entry R:R couldn't be measured" in card and "Not checked: AAA's price couldn't be checked" in card
    assert "Wash sale: AAA" in card and "NEW SINCE 9:45 AM" in card
    for gone in (F.THESIS, "Size capped", "also capped", "HIGH CONVICTION", "→ Buy"):
        assert gone not in card, gone
    assert card.count("📐") == 1


# ── R8: a conviction badge iff an order line ──────────────────────────────────

_GRID = [(cid, c, called) for cid, c, called in G.GRID + G.HOSTILE_CASES]


@pytest.mark.parametrize("cid,card,called", _GRID, ids=[g[0] for g in _GRID])
def test_r8_a_conviction_badge_in_the_pick_header_iff_the_card_has_a_buy_line(cid, card, called):
    p = F.pick("AAA")
    if "sizing" not in card:
        del p["sizing"]
    else:
        p["sizing"] = card["sizing"]
    p.update({k: v for k, v in card.items() if k == "sizing_failed"})
    budget = dict(F.BUDGET_CALLED_NET if called else F.BUDGET_OK)
    html = _render(top_pick=p, budget=budget)
    pc = F.pick_card_of(html)
    badge = "HIGH CONVICTION" in pc or "MODERATE" in pc
    assert badge == ("→ Buy today" in pc), cid
    sz = card.get("sizing")
    has_line = isinstance(sz, dict) and pick_order.order_line(sz, mode=pick_order.MORNING) is not None
    assert badge == (has_line and C.decide(card)["kind"] == C.KIND_BUY), cid
    if not badge:
        assert ("NOT A BUY AT 9:45 AM" in pc) != ("NO DECISION" in pc), cid


@pytest.mark.parametrize("comp", [66.0, 75.0])
def test_r8_both_conviction_tiers_still_print_on_a_buy(comp):
    pc = F.pick_card_of(_render(top_pick=F.pick(composite_score=comp)))
    assert ("HIGH CONVICTION" if comp >= 70 else "MODERATE") in pc and "→ Buy today" in pc


# ── R9: escaping ──────────────────────────────────────────────────────────────

HOSTILE = "<b>x</b> & <script>alert(1)</script>"


def test_r9_a_hostile_budget_reason_is_escaped_through_the_pick_other_and_still_ready_lines():
    bu = F.unsized(budget_unknown=True, budget_reason=HOSTILE)
    html = _render(top_pick=F.pick("AAA", bu), other_picks=[F.other("XYZ", bu)],
                   budget={"state": "unknown", "reason": HOSTILE}, still_ready=[{"ticker": "BBB"}])
    assert "<b>x</b>" not in html and "<script>" not in html
    assert html.count("&lt;b&gt;x&lt;/b&gt;") >= 3 and "&lt;script&gt;" in html


def test_r9_a_hostile_leverage_reason_and_room_label_are_escaped():
    lev = F.unsized(budget_exhausted=True, budget_leverage_held=True, budget_leverage_by="limit",
                    budget_leverage_max=2.25, budget_reason=HOSTILE)
    html = _held(top_pick=F.pick("AAA", lev), other_picks=[F.other("CCC", lev)],
                 budget=dict(F.BUDGET_CALLED_LEV, reason=HOSTILE))
    assert "<b>x</b>" not in html and "<script>" not in html and "&lt;b&gt;" in html
    room = dict(F.ROOM_AT_CAP, budget_room_label=HOSTILE)
    html = _render(top_pick=F.pick("AAA", room), other_picks=[F.other("CCC", room)])
    assert "<b>x</b>" not in html and "<script>" not in html and "&lt;b&gt;" in html


def test_r9_a_hostile_ticker_and_slot_are_escaped_in_the_new_blocks():
    html = _held(top_pick=F.pick("<i>A", F.LEVERAGE_HELD), slot_time="<b>9</b>",
                 other_picks=[F.other("<u>C", F.LEVERAGE_HELD)])
    assert "<i>A" not in html and "<u>C" not in html and "<b>9</b>" not in html
    assert "&lt;b&gt;9&lt;/b&gt;" in html


# ── R10: the slot clock ───────────────────────────────────────────────────────

@pytest.mark.parametrize("slot,want,phrase", [
    ("9:45 AM", "NOT A BUY AT 9:45 AM", "not a buy at 9:45 AM"),
    ("10:45 AM", "NOT A BUY AT 10:45 AM", "not a buy at 10:45 AM"),     # the EDT second slot
    ("12:45 PM", "NOT A BUY AT 12:45 PM", "not a buy at 12:45 PM"),     # the 2026-11-27 half day
    ("11:02 AM", "NOT A BUY AT 11:02 AM", "not a buy at 11:02 AM"),     # a Saturday --force run
    ("5:00 PM", "NOT A BUY AT 5:00 PM", "not a buy at 5:00 PM"),
    (None, "NOT A BUY TODAY", "not a buy today"), ("", "NOT A BUY TODAY", "not a buy today"),
    ("  ", "NOT A BUY TODAY", "not a buy today")])
def test_r10_every_dated_line_reads_the_runs_clock(slot, want, phrase):
    t = _text(_held(slot_time=slot))
    assert f"TOP SCAN PICK · {want} AAA" in t
    assert f"{want} — 📐" in t                                         # the OTHER group
    assert f"BBB — {phrase}. 📐" in t                                  # the Still Ready line


def test_r10_a_buy_never_reads_the_clock_and_a_no_decision_never_prints_it():
    a = _render(slot_time="9:45 AM", other_picks=[F.other("CCC")])
    b = _render(slot_time="10:45 AM", other_picks=[F.other("CCC")])
    assert a == b
    assert "AT 9:45" not in _text(_render(top_pick=F.pick("AAA", {}), slot_time="9:45 AM"))


# ── R11: one voice with Home ──────────────────────────────────────────────────

def test_r11_the_pick_line_is_homes_pick_card_note():
    for sz, budget, called in [(F.EXHAUSTED, F.BUDGET_OK, False), (F.LEVERAGE_HELD, F.BUDGET_CALLED_LEV, True),
                               (F.BUDGET_UNKNOWN, F.BUDGET_UNKNOWN_STATE, False),
                               (G.unsized(budget_exhausted=True), F.BUDGET_CALLED_NET, True)]:
        want = budget_view.card_note(sz, "pick", called)
        assert want and f"📐 {want}" in _text(_render(top_pick=F.pick("AAA", sz), budget=dict(budget)))


def test_r11_the_pick_line_for_an_f255_state_is_not_sized_with_homes_phrase():
    for sz, phrase in [(F.CEILING, "one share exceeds the single-name cap"),
                       (F.CAPITAL, "one share exceeds the net-capital cap")]:
        assert budget_view.unsized_reason(sz, False) == phrase
        assert f"📐 Not sized: {phrase}." in _text(_render(top_pick=F.pick("AAA", sz)))
    assert "NOT A BUY AT 9:45 AM" in _text(_render(top_pick=F.pick("AAA", F.CEILING)))


def test_r11_the_still_ready_line_is_the_lane_card_text_for_the_same_budget():
    from tests.test_email_day_call import _produce, _PARITY
    for name in ("called_leverage", "leverage_room_gone", "day_budget_used"):
        card, budget, _res = _produce(**_PARITY[name])
        lane = C.decide(card, called=budget["state"] == "called")["line"]
        t = _text(_render(top_pick=F.pick(), budget=dict(budget, pct_used=1.0), still_ready=[{"ticker": "BBB"}]))
        assert f"Still Ready since yesterday: BBB — not a buy at 9:45 AM. 📐 {lane}" in t, name


def test_the_legacy_layout_pick_follows_the_same_rule():
    """`watchlist_state=None` (the pre-1c layout) states the same call for a pick with no order line."""
    html = notify.render_daily_action_email(F.pick("AAA", F.EXHAUSTED), [], [], F.T, slot_time=F.SLOT)[1]
    assert "NOT A BUY AT 9:45 AM" in html and "HIGH CONVICTION" not in html
    ok = notify.render_daily_action_email(F.pick(), [], [], F.T)[1]
    assert "HIGH CONVICTION" in ok and POINTER not in _text(ok)

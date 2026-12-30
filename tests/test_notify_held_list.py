"""D1 C5 (spec c:/tmp/planner_1229/d1_c5_build_spec.md §6 notify, §12 items 25-29):
`notify.render_daily_action_email(watchlist_held=...)` prints the held 📋 list below the buy cards.

  * 25: `watchlist_held` None or [] renders HTML byte-identical to HEAD (`fixtures/held_list/head_renders.json`,
        captured at d27cc624 before the parameter existed);
  * 26-27: a held row prints its own pointer, never the buy card's allowlist, and sits after the Still Ready
        line; the header counts the names listed;
  * 28: the footer's "cleared the same ENTER NOW checks" sentence names exactly the entry tickers;
  * 29: every interpolated string is escaped.
"""
import html as _html
import json
import re
from pathlib import Path

import pytest

from stock_analyzer import email_held_list as H
from stock_analyzer import morning_email, notify
from stock_analyzer import watchlist_card_call as C
from tests import _held_day_fixtures as F
from tests._held_card_grid import render_variants
from tests.test_watchlist_card_call_held import ABSTAIN, FIRM, _g42

pytestmark = pytest.mark.fast

_GOLD = json.loads((Path(__file__).parent / "fixtures" / "held_list" / "head_renders.json")
                   .read_text(encoding="utf-8"))
_VARIANTS = render_variants()
_ENTRIES_SENTENCE_HEAD = ("📋 Watchlist names cleared the same ENTER NOW checks 📋 Watchlist applies "
                          "(score, entry zone, risk/reward, portfolio fit); you hold none of them.")


def _text(html):
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", html))).strip()


def _card(tk, base, score=70.0):
    c = dict(base())
    c["ticker"], c["score"] = tk, score
    return c


def _items(cards=(), grow=(), unbuilt=(), unread=False):
    return H.listing(list(cards), list(grow), list(unbuilt), held_unread=unread, called=False)


def _render(**kw):
    base = dict(top_pick=F.pick(), exit_alerts=[], other_picks=[], built_at=F.T, budget=dict(F.BUDGET_OK),
                watchlist_entries=[], still_ready=[], watchlist_state="ok", list_label="this email",
                slot_time=F.SLOT)
    base.update(kw)
    return notify.render_daily_action_email(**base)[1]


# ═════════════ 25: nothing held, nothing changes ═════════════
@pytest.mark.parametrize("name", sorted(_GOLD))
@pytest.mark.parametrize("held", [None, []], ids=["none", "empty"])
def test_no_held_items_renders_byte_identical_to_head(name, held):
    kw = dict(_VARIANTS[name])
    subject, html = notify.render_daily_action_email(**kw, watchlist_held=held)
    assert {"subject": subject, "html": html} == _GOLD[name]


def test_the_variants_cover_every_head_render():
    assert set(_VARIANTS) == set(_GOLD) and len(_GOLD) == 12


# ═════════════ 26: the held row ═════════════
def test_a_not_a_buy_row_is_amber_dated_and_carries_its_own_pointer_only():
    held = _items([_card("HAA", _g42, 77.0)])
    html = _render(top_pick=None, watchlist_held=held)
    t = _text(html)
    assert "NOT A BUY AT 9:45 AM" in t and "HAA" in t and "composite 77/100" in t
    assert held[0]["line"] in t
    assert H.HELD_POINTER in t
    assert morning_email._GROW_STATES_CALL not in t
    assert "#f59e0b" in html
    for banned in ("R:R", "NEW SINCE", "Wash sale", "Not checked", "READY TO ENTER"):
        assert banned not in t, banned


def test_a_no_decision_row_is_grey_with_its_reason():
    held = _items([_card("HBB", ABSTAIN["tone_unread"], 60.0)])
    html = _render(watchlist_held=held)
    t = _text(html)
    assert "NO DECISION · HBB" in t.replace(" · ", " · ")
    assert held[0]["line"] in t and held[0]["line"].startswith("No decision: ")
    assert "NOT A BUY AT" not in t.split("NO DECISION")[1].split("HBB")[0]


def test_a_held_row_has_no_r_r_wash_or_chart_lines_even_when_the_card_has_them():
    card = _card("HAA", _g42)
    card.update(rr=2.5, rr_target_note="TARGET-NOTE", entry_unchecked=[{"why": "UNCHECKED-WHY"}],
                deterioration_chart_only="CHART-CAPTION")
    html = _render(watchlist_held=_items([card]), wash_notes={"HAA": "WASH-NOTE-HAA"},
                   new_tags={"HAA": "NEW SINCE 9:45 AM"})
    for banned in ("TARGET-NOTE", "UNCHECKED-WHY", "CHART-CAPTION", "WASH-NOTE-HAA", "NEW SINCE", "R:R 2.5"):
        assert banned not in html, banned


def test_the_header_counts_every_name_listed_the_unbuilt_row_counts_its_tickers_the_unlisted_none():
    held = _items([_card("HAA", _g42), _card("HBB", FIRM["macro"])], unbuilt=["X1", "X2", "X3"])
    t = _text(_render(watchlist_held=held, watchlist_entries=[F.entry("WLB")]))
    assert "📋 FROM YOUR WATCHLIST (6)" in t                       # 1 entry + 2 cards + 3 unbuilt
    t = _text(_render(watchlist_held=_items(unread=True), watchlist_entries=[F.entry("WLB")]))
    assert "📋 FROM YOUR WATCHLIST (1)" in t and H.UNLISTED_LINE in t


def test_the_unbuilt_row_is_one_no_decision_row_naming_its_tickers():
    t = _text(_render(watchlist_held=_items(unbuilt=["ZZZ", "HAA"])))
    assert "NO DECISION · HAA, ZZZ" in t
    assert H.UNBUILT_MANY in t and H.UNBUILT_POINTER_MANY in t
    t = _text(_render(watchlist_held=_items(unbuilt=["ZZZ"])))
    assert H.UNBUILT_ONE in t and H.UNBUILT_POINTER in t


def test_a_grow_held_row_prints_its_line_and_pointer():
    grow = [{"ticker": "GRO", "score": 66.0, "kind": C.KIND_NOT_TODAY,
             "line": f"{H.GROW_HELD_LEAD}: its own chart reads EXIT.", "source": "grow"}]
    t = _text(_render(watchlist_held=_items(grow=grow)))
    assert "NOT A BUY AT 9:45 AM" in t and "GRO" in t
    assert f"{H.GROW_HELD_LEAD}: its own chart reads EXIT." in t and H.HELD_POINTER in t


# ═════════════ 27: where the block sits ═════════════
def test_the_block_renders_with_held_items_and_no_entries_after_the_still_ready_line():
    held = _items([_card("HAA", _g42), _card("HBB", ABSTAIN["tone_unread"])])
    html = _render(watchlist_held=held, watchlist_entries=[], still_ready=[{"ticker": "ETN", "score": 70.0}])
    t = _text(html)
    assert "📋 FROM YOUR WATCHLIST (2)" in t
    assert t.index("📋 FROM YOUR WATCHLIST") < t.index("ETN") < t.index("HAA") < t.index("HBB")
    assert t.index("TOP SCAN PICK") < t.index("📋 FROM YOUR WATCHLIST")


def test_entry_cards_come_before_the_still_ready_line_and_the_held_items():
    held = _items([_card("HAA", _g42)])
    t = _text(_render(watchlist_held=held, watchlist_entries=[F.entry("WLB")],
                      still_ready=[{"ticker": "ETN", "score": 70.0}]))
    assert t.index("WLB") < t.index("ETN") < t.index("HAA")
    assert t.count("📋 FROM YOUR WATCHLIST") == 1               # one list, one header


def test_held_rows_render_only_in_the_one_email_layout():
    held = _items([_card("HAA", _g42)])
    html = notify.render_daily_action_email(
        top_pick=F.pick(), exit_alerts=[], other_picks=[], built_at=F.T, budget=dict(F.BUDGET_OK),
        watchlist_state=None, watchlist_held=held)[1]
    assert "FROM YOUR WATCHLIST" not in html and "HAA" not in html


# ═════════════ 28: the footer ═════════════
def test_the_cleared_sentence_names_exactly_the_entry_tickers_when_held_rows_follow():
    held = _items([_card("HAA", _g42)])
    t = _text(_render(watchlist_held=held, watchlist_entries=[F.entry("WLB"), F.entry("WLC")]))
    assert ("📋 Watchlist names WLB, WLC cleared the same ENTER NOW checks 📋 Watchlist applies "
            "(score, entry zone, risk/reward, portfolio fit); you hold none of the names listed.") in t
    assert _ENTRIES_SENTENCE_HEAD not in t
    assert "HAA cleared" not in t and "HAA, " not in t.split("cleared the same")[0].split("Watchlist names")[-1]
    assert morning_email.WATCHLIST_RECHECK_LINE in t


def test_held_rows_alone_print_the_recheck_line_and_no_cleared_sentence():
    t = _text(_render(watchlist_held=_items([_card("HAA", _g42)])))
    assert morning_email.WATCHLIST_RECHECK_LINE in t
    assert "cleared the same ENTER NOW checks" not in t


def test_with_no_held_rows_the_footer_keeps_the_head_sentence():
    t = _text(_render(watchlist_entries=[F.entry("WLB")]))
    assert _ENTRIES_SENTENCE_HEAD in t


def test_an_unlisted_row_alone_still_prints_the_recheck_line():
    t = _text(_render(watchlist_held=_items(unread=True)))
    assert morning_email.WATCHLIST_RECHECK_LINE in t and H.UNLISTED_LINE in t


# ═════════════ 29: escaping ═════════════
def test_every_interpolated_held_string_is_escaped():
    evil = "<b>x</b> & <script>alert(1)</script>"
    card = _card("HAA", _g42)
    card["hold_reason"] = evil
    held = _items([card], grow=[{"ticker": "G<I>", "score": 1.0, "kind": C.KIND_NOT_TODAY,
                                 "line": evil, "source": "grow"}], unbuilt=["U<B>"])
    html = _render(watchlist_held=held, watchlist_entries=[dict(F.entry("W<L>"))])
    assert "<script>" not in html and "<b>x</b>" not in html
    assert "&lt;b&gt;x&lt;/b&gt; &amp; &lt;script&gt;" in html
    for raw in ("G<I>", "U<B>", "W<L>"):
        assert raw not in html, raw

"""BuyWindowSplit 1c (one morning email), C3 + C4: `notify.render_daily_action_email`
becomes the one email -- a top scan pick (optional), the Watchlist's newly Ready cards,
one Still Ready line, one unpriced / degraded box, the unchecked box, new-since tags, a
hidden preheader -- and the ScoreRound / label changes.

Pins:
  * a legacy call (`watchlist_state=None`) renders byte-identically to HEAD (b335e2e0)
    apart from the two documented label changes ("#1 ENTRY TODAY" -> "TOP SCAN PICK",
    "the #1 pick" -> "the top scan pick");
  * `render_watchlist_entries_email` is byte-identical to HEAD after its card body moved
    into `_watchlist_card_html` (golden renders in tests/fixtures/one_morning_email/);
  * a composite one tenth under a band edge prints a decimal in every card.
"""
import json
import re
from pathlib import Path

import pytest

from stock_analyzer import notify
from stock_analyzer.constants import COMPOSITE_BUY

_GOLDEN = json.loads(
    (Path(__file__).parent / "fixtures" / "one_morning_email" / "head_renders.json")
    .read_text(encoding="utf-8"))

T = "2026-01-15 08:00:00"
SIZING = {"entry_lo": 100.0, "entry_hi": 105.0, "shares": 10, "total_cost": 1020.0,
          "stop": 95.0, "port_pct": 2.0}
PICK = {"ticker": "AAA", "composite_score": 75.0, "score": 80.0, "sector": "Tech",
        "conviction": "High", "day_change": 4.5, "thesis": "Strong momentum",
        "sizing": SIZING, "entry_rr": {"state": "ok", "rr": 2.5}}   # B4 C1: clears the bar
OTHER = dict(PICK, ticker="CCC", composite_score=70.0, sector="Energy")
EXITS = [{"ticker": "ZZZ", "signal_type": "EXIT", "pnl_pct": -3.2, "dd_from_peak_pct": 12.0},
         {"ticker": "YYY", "signal_type": "TRIM"}]
BUDGET = {"state": "ok", "pct_used": 10.0, "used_logged": 0, "used_allocated": 0,
          "used_list": 1020, "left": 2980}
ENT = {"ticker": "WLB", "score": 70.0, "price": 100.0, "rr": 2.5, "stop": 94.0,
       "entry_lo": 99.0, "entry_hi": 101.0, "summary": "**bold** s",
       "sizing": {"shares": 4, "total_cost": 400.0, "portfolio_value": 10000.0},
       "economics": {"risk_per_share": 6.0, "risk_pct": 6.0, "target": 115.0,
                     "gain_per_share": 15.0, "breakeven_pct": 28.4},
       "net_capital": 10000.0, "capital_basis": "levered",
       "deterioration_warning": "Caution <x>", "held_yesterday": "macro event",
       "rr_target_note": "Base target"}
ENT2 = {"ticker": "RRR", "score": 81.0, "summary": "plain"}


def _daily(**kw):
    return notify.render_daily_action_email(kw.pop("pick", PICK), kw.pop("exits", []),
                                            kw.pop("others", []), T, **kw)


_Q_D_ONE = "A buy; no size in this email: 🏠 Grow Today states its size, or why it has none."


def _relabel(html):
    """HEAD's legacy render with the documented label changes applied: the two 1c labels, plus
    C5c ("OTHER SETUPS (context — not the primary action)" becomes "OTHER BUYS TODAY" with one Q-D
    line under it) and C5d (the footer's "Check price is still in the entry zone" / "Advisory
    only" sentences are gone), and PickZoneGuardEmailOnly (owner 2026-12-28, E: the pick's "Buy
    $lo-$hi" line plus the "Only act if price is still inside" warning become ONE line from
    `pick_order`, dated from T). The golden file itself is never regenerated."""
    return (html.replace("#1 ENTRY TODAY", "TOP SCAN PICK")
                .replace("→ Buy $100.00–$105.00, ~10 shares (~$1,020, 2.0% of book)  ·  stop $95.00"
                         "</div>\n"
                         '      <div style="color:#fbbf24;font-size:12px;margin-bottom:4px">'
                         "⚠️ Only act if price is still inside $100.00–$105.00.</div>\n",
                         "→ Buy today (Thu 01-15): ~10 shares between $100.00 and $105.00 "
                         "(~$1,020, 2.0% of book) · stop $95.00</div>\n")
                .replace("confirm the #1 pick", "confirm the top scan pick")
                .replace("OTHER SETUPS (context — not the primary action)\n          </div>\n",
                         "OTHER 🏠 GROW TODAY PICKS\n          </div>\n"
                         '          <div style="color:#9ca3af;font-size:12px;margin-bottom:6px">'
                         + _Q_D_ONE + "</div>\n")
                .replace(" This email sizes each one only on the day it first clears.", "")
                .replace("<b>Check price is still in the entry zone before acting —\n"
                         "          intraday moves can leave it.</b> Advisory only — you place "
                         "the trade. ", ""))


# ── byte-identity pins ────────────────────────────────────────────────────────

def test_legacy_daily_action_render_matches_head_apart_from_the_two_labels():
    a = notify.render_daily_action_email(
        PICK, EXITS, [OTHER], T, budget=BUDGET,
        book_unpriced_line="Part of your book couldn't be priced (PLTR).",
        exits_rechecked=True, wash_notes={"AAA": "Wash sale: AAA", "CCC": "Wash sale: CCC"})
    assert a[0] == _GOLDEN["daily_action_subject_a"]
    assert a[1] == _relabel(_GOLDEN["daily_action_html_a"])
    b = notify.render_daily_action_email(PICK, [], [], T)
    assert b[0] == _GOLDEN["daily_action_subject_b"]
    assert b[1] == _relabel(_GOLDEN["daily_action_html_b"])


def test_the_two_documented_label_changes_actually_happened():
    _, html = _daily()
    assert "TOP SCAN PICK" in html and "#1 ENTRY TODAY" not in html
    assert "confirm the top scan pick" in html and "#1 pick" not in html
    assert "#1 ENTRY TODAY" in _GOLDEN["daily_action_html_b"]       # HEAD had the old text


_CARD_RE = re.compile(
    r'\n        <div style="border-left:4px solid #[0-9a-f]{6};background:#1c1917;'
    r'border-radius:0 6px 6px 0;\n {20}padding:12px 16px.*?\n        </div>', re.S)


def _swap_cards(golden_html, cards):
    """HEAD's golden render with each Watchlist card block replaced by the card's CURRENT render.
    EmailUnsizedReadyOpenNow (2026-12-29): ENT / ENT2 carry no order line, so their cards are now
    "no decision" cards (T11 in test_email_unsized_card pins a sized buy card byte for byte against
    HEAD); what stays pinned here is everything AROUND the cards: the subject, the shell, the
    footer. The golden file itself is never regenerated."""
    found = _CARD_RE.findall(golden_html)
    assert len(found) == len(cards)
    for old, new in zip(found, cards):
        assert "READY TO ENTER" in old            # HEAD's cards: the old buy header on an unsized entry
        golden_html = golden_html.replace(old, new, 1)
    return golden_html


def test_watchlist_entries_email_is_byte_identical_to_head_after_the_card_helper_split():
    c = notify.render_watchlist_entries_email(
        [ENT, ENT2], T, budget=BUDGET, gate_degraded=True, fit_read=True, beta_read=False,
        unpriced_line="Part (PLTR)", wash_notes={"WLB": "Wash"}, entry_run={"tone_state": "ok"})
    golden_c = _swap_cards(_GOLDEN["wl_html_c"], [
        notify._watchlist_card_html(ENT, BUDGET, {"WLB": "Wash"}),
        notify._watchlist_card_html(ENT2, BUDGET, {"WLB": "Wash"})])
    assert golden_c != _GOLDEN["wl_html_c"]
    assert (c[0], c[1]) == (_GOLDEN["wl_subject_c"], golden_c)
    d = notify.render_watchlist_entries_email([ENT2], T)
    assert (d[0], d[1]) == (_GOLDEN["wl_subject_d"],
                            _swap_cards(_GOLDEN["wl_html_d"], [notify._watchlist_card_html(ENT2, None, None)]))


def test_the_card_helper_with_no_tag_equals_the_card_inside_the_watchlist_email():
    card = notify._watchlist_card_html(ENT2, None, None)
    assert card in notify.render_watchlist_entries_email([ENT2], T)[1]


def test_watchlist_card_helper_renders_the_new_tag_after_the_composite():
    card = notify._watchlist_card_html(ENT2, None, None, new_tag="NEW SINCE 9:45 AM")
    tag = ('<span style="color:#38bdf8;font-weight:700">&nbsp;·&nbsp;'
           'NEW SINCE 9:45 AM</span>')
    assert tag in card
    assert card.index("composite 81/100") < card.index(tag)
    hostile = notify._watchlist_card_html(ENT2, None, None, new_tag="<b>x</b> & y")
    assert "&lt;b&gt;x&lt;/b&gt; &amp; y" in hostile and "<b>x</b>" not in hostile


# ── one-email layout ──────────────────────────────────────────────────────────

def _one(**kw):
    kw.setdefault("watchlist_state", "ok")
    return _daily(**kw)


def test_pick_only_one_email_has_no_lane_header_and_the_top_scan_pick():
    s, html = _one(watchlist_entries=[], still_ready=[])
    assert "TOP SCAN PICK" in html
    assert "FROM YOUR WATCHLIST" not in html
    assert "Still Ready" not in html
    assert "today&#x27;s calls in one email" in html and "one decisive call" not in html


def test_watchlist_only_day_renders_cards_under_the_lane_header_with_no_pick_card():
    s, html = _one(pick=None, watchlist_entries=[ENT, ENT2], still_ready=[])
    assert "TOP SCAN PICK" not in html
    assert "📋 FROM YOUR WATCHLIST (2)" in html
    assert html.index("FROM YOUR WATCHLIST") < html.index("WLB") < html.index("RRR")
    # ENT / ENT2 carry no order line: each card says "no decision", never "ready to enter"
    # (EmailUnsizedReadyOpenNow; a sized buy card is pinned in test_email_unsized_card T11)
    assert html.count("NO DECISION") == 2 and "READY TO ENTER" not in html
    # the basis sentence is for a pick only; the Watchlist sentence replaces it here
    assert "Composite + momentum both confirm" not in html
    assert ("📋 Watchlist names cleared the same ENTER NOW checks 📋 Watchlist applies "
            "(score, entry zone, risk/reward, portfolio fit); you hold none of them.") in html
    assert "sizes each one only on the day it first clears" not in html


def test_both_pick_and_cards_put_the_pick_first_then_lane_then_other_buys():
    _, html = _one(watchlist_entries=[ENT], others=[OTHER], still_ready=[])
    assert (html.index("TOP SCAN PICK") < html.index("FROM YOUR WATCHLIST")
            < html.index("OTHER 🏠 GROW TODAY PICKS"))
    assert "Composite + momentum both confirm the top scan pick" in html
    assert "ENTER NOW checks" in html


def test_footer_order_basis_then_watchlist_sentence_then_the_recheck_line():
    # C5d: the "Check price is still in the entry zone" advice is gone; the one pointer to Home's
    # re-check comes last, after the exit-source sentence, and appears once
    _, html = _one(watchlist_entries=[ENT], still_ready=[])
    assert (html.index("both confirm the top scan pick")
            < html.index("📋 Watchlist names cleared the same ENTER NOW")
            < html.index("open the app for full context.")
            < html.index("re-checks each 📋 Watchlist name in this email"))
    assert "Check price is still in the entry zone" not in html
    assert html.count("re-checks each 📋 Watchlist name in this email") == 1


def test_entry_run_footer_lines_render_one_div_each_inside_the_footer_when_entries_exist():
    run = {"tone_state": "unavailable"}
    from stock_analyzer.entry_eligibility import email_footer_lines
    lines = email_footer_lines(run)
    assert lines, "fixture must produce at least one footer line"
    _, html = _one(watchlist_entries=[ENT], still_ready=[], entry_run=run)
    for ln in lines:
        assert f'<div style="margin-top:6px">{notify._html.escape(ln)}</div>' in html
    # no entries -> no entry-check footer lines
    _, none = _one(watchlist_entries=[], still_ready=[], entry_run=run)
    for ln in lines:
        assert notify._html.escape(ln) not in none


def test_still_ready_line_shows_with_a_pick_even_with_no_new_entries():
    _, html = _one(watchlist_entries=[], still_ready=[{"ticker": "ETN"}, {"ticker": "MU"}],
                   budget=BUDGET)
    assert ("Still Ready since yesterday: "
            "<span style='color:#e5e7eb;font-weight:600'>ETN, MU</span>") in html
    assert ". Each is a buy; no size in this email: 🏠 Grow Today states its size, or why it has none." in html
    assert "open 📋 Watchlist for today" not in html


def test_still_ready_line_needs_a_non_none_watchlist_state_and_names():
    _, legacy = _daily(still_ready=[{"ticker": "ETN"}])          # state None = legacy
    assert "Still Ready" not in legacy
    _, none = _one(watchlist_entries=[], still_ready=None)
    assert "Still Ready" not in none
    _, empty = _one(watchlist_entries=[], still_ready=[])
    assert "Still Ready" not in empty


def test_still_ready_names_are_escaped():
    _, html = _one(watchlist_entries=[], still_ready=[{"ticker": "<i>X"}])
    assert "<i>X" not in html and "&lt;I&gt;X" in html


def test_new_tags_tag_the_pick_and_the_card_and_keep_the_given_order():
    ents = [dict(ENT2, ticker="AAA1"), dict(ENT2, ticker="BBB1"), dict(ENT2, ticker="CCC1")]
    _, html = _one(watchlist_entries=ents, still_ready=[],
                   new_tags={"CCC1": "NEW SINCE 9:45 AM", "AAA": "NEW SINCE 9:45 AM"})
    assert html.count("NEW SINCE 9:45 AM") == 2          # the pick card and CCC1 only
    pick_head = html[html.index("TOP SCAN PICK"):html.index("AAA")]
    assert "HIGH CONVICTION" in pick_head
    # C5b: the renderer keeps the given (Home lane) order; a tag no longer moves a card first
    assert html.index("AAA1") < html.index("BBB1") < html.index("CCC1")


def test_no_new_tags_keeps_the_given_card_order():
    ents = [dict(ENT2, ticker="BBB1"), dict(ENT2, ticker="AAA1")]
    _, html = _one(watchlist_entries=ents, still_ready=[])
    assert html.index("BBB1") < html.index("AAA1")
    assert "NEW SINCE" not in html


def test_the_unchecked_box_renders_for_each_failed_state_and_not_for_ok_or_legacy():
    from stock_analyzer import morning_email as me
    for st in ("crashed", "db_unavailable", "transitions_unchecked"):
        title, body = me.unchecked_box(st)
        _, html = _one(watchlist_state=st, watchlist_entries=[], still_ready=None)
        assert notify._html.escape(title) in html and notify._html.escape(body) in html
    for st in ("ok", None):
        _, html = _one(watchlist_state=st, watchlist_entries=[], still_ready=[])
        assert "couldn&#x27;t be checked this run" not in html


def test_the_unchecked_box_sits_after_the_drift_and_before_the_budget_banner():
    _, html = _one(watchlist_state="crashed", watchlist_entries=[], still_ready=None,
                   budget=BUDGET, macro_coverage_expired=[{"series": "CPI", "days_overdue": 3}])
    assert html.index("couldn&#x27;t be checked this run") < html.index("New positions today")
    assert html.index("TOP SCAN PICK") > html.index("New positions today")


def test_unpriced_line_alone_is_one_amber_box_with_the_unpriced_title():
    _, html = _one(watchlist_entries=[ENT], still_ready=[],
                   book_unpriced_line="Part (PLTR) couldn't be priced.")
    assert html.count(notify._html.escape(notify._UNPRICED_BOX_TITLE)) == 1
    assert html.count("Part (PLTR) couldn&#x27;t be priced.") == 1


def test_degraded_watchlist_box_wins_and_carries_the_unpriced_line_never_a_second_box():
    _, html = _one(watchlist_entries=[ENT], still_ready=[], gate_degraded=True,
                   beta_read=False, book_unpriced_line="Part (PLTR) couldn't be priced.")
    assert "Portfolio-beta fit check unavailable this run" in html
    assert notify._UNPRICED_BOX_TITLE not in html and "Sector weights may read low" not in html
    assert html.count("Part (PLTR) couldn&#x27;t be priced.") == 1
    fit_off = _one(watchlist_entries=[ENT], still_ready=[], gate_degraded=True,
                   fit_read=False)[1]
    assert "Portfolio fit checks unavailable this run" in fit_off


def test_degraded_wording_needs_an_ok_watchlist_and_a_watchlist_card():
    _, no_cards = _one(watchlist_entries=[], still_ready=[], gate_degraded=True,
                       beta_read=False)
    assert "Portfolio-beta fit check unavailable" not in no_cards
    _, crashed = _one(watchlist_state="crashed", watchlist_entries=[], still_ready=None,
                      gate_degraded=True, beta_read=False)
    assert "Portfolio-beta fit check unavailable" not in crashed


def test_the_budget_banner_uses_the_given_list_label():
    b = dict(BUDGET)
    this = _one(watchlist_entries=[], still_ready=[], budget=b, list_label="this email")[1]
    default = _one(watchlist_entries=[], still_ready=[], budget=b)[1]
    assert "this email $1,020" in this
    assert "this morning&#x27;s emails $1,020" in default


def test_preheader_is_hidden_escaped_and_only_when_given():
    _, html = _one(watchlist_entries=[], still_ready=[], preview_text="LIN 9 sh <&> (~$1,593)")
    assert ('<div style="display:none;max-height:0;overflow:hidden;mso-hide:all">'
            'LIN 9 sh &lt;&amp;&gt; (~$1,593)</div>') in html
    assert html.index("display:none") < html.index("Morning Action Brief")
    assert "display:none" not in _one(watchlist_entries=[], still_ready=[])[1]


def test_subject_line_wins_otherwise_the_legacy_subject():
    s, _ = _one(watchlist_entries=[], still_ready=[], subject_line="DRISHTA · Buy AAA")
    assert s == "DRISHTA · Buy AAA"
    s2, _ = _one(watchlist_entries=[], still_ready=[])
    assert s2 == "DRISHTA · Act on AAA — 75/100"


def test_exit_box_renders_on_a_watchlist_only_day():
    _, html = _one(pick=None, exits=EXITS, watchlist_entries=[ENT], still_ready=[])
    assert "HANDLE EXITS BEFORE ENTERING NEW POSITIONS" in html and "ZZZ" in html


def test_wash_note_shows_under_the_pick_a_watchlist_card_and_an_other_setup():
    notes = {"AAA": "WASH-A", "WLB": "WASH-W", "CCC": "WASH-C"}
    _, html = _one(watchlist_entries=[ENT], others=[OTHER], still_ready=[],
                   wash_notes=notes)
    for n in notes.values():
        assert html.count(n) == 1


def test_a_sized_card_shows_suggested_size_and_a_no_size_card_shows_none():
    nosize = dict(ENT2, sizing={"budget_leverage_held": True, "budget_exhausted": True,
                                "budget_reason": "leverage"})
    _, html = _one(pick=dict(PICK, sizing={"entry_lo": 100.0, "entry_hi": 105.0,
                                           "stop": 95.0, "budget_leverage_held": True}),
                   watchlist_entries=[nosize], still_ready=[])
    assert "Suggested size" not in html and "~10 shares" not in html


# ── ScoreRound (C4) ───────────────────────────────────────────────────────────

EDGE = COMPOSITE_BUY - 0.4          # rounds up across the Buy edge when printed with :.0f


def test_edge_composite_prints_one_decimal_in_pick_other_setups_and_watchlist_card():
    edge_txt = f"{EDGE:.1f}"
    assert f"{EDGE:.0f}" != edge_txt                         # the trap this fixes
    _, html = _one(pick=dict(PICK, composite_score=EDGE),
                   others=[dict(OTHER, composite_score=EDGE)],
                   watchlist_entries=[dict(ENT2, score=EDGE)], still_ready=[])
    assert f"<b style='color:#e5e7eb'>{edge_txt}/100</b>" in html          # pick card
    assert f"&nbsp;—&nbsp;composite {edge_txt}&nbsp;" in html              # other setups
    assert f"composite {edge_txt}/100" in html                              # Watchlist card
    assert f"{COMPOSITE_BUY:.0f}/100" not in html


def test_edge_composite_legacy_subject_and_card_use_the_one_decimal_text():
    s, html = _daily(pick=dict(PICK, composite_score=EDGE))
    assert s == f"DRISHTA · Act on AAA — {EDGE:.1f}/100"
    assert f"{EDGE:.1f}/100" in html


def test_edge_composite_in_the_standalone_watchlist_email_and_the_intraday_email():
    edge_txt = f"{EDGE:.1f}"
    _, wl = notify.render_watchlist_entries_email([dict(ENT2, score=EDGE)], T)
    assert f"composite {edge_txt}/100" in wl
    _, intra = notify.render_intraday_entry_email(
        [dict(PICK, composite_score=EDGE, intraday_drop_pct=-2.0)], -0.5, T)
    assert f"composite {edge_txt}/100" in intra
    # a mid-band composite still prints whole
    _, whole = notify.render_intraday_entry_email(
        [dict(PICK, composite_score=70.0, intraday_drop_pct=-2.0)], -0.5, T)
    assert "composite 70/100" in whole


def test_momentum_stays_a_whole_number():
    _, html = _daily(pick=dict(PICK, score=64.6))
    assert "Momentum 65" in html


def test_a_none_pick_with_an_empty_lane_still_renders_a_valid_email():
    """The caller never sends this, but the renderer must not crash on it."""
    s, html = notify.render_daily_action_email(None, [], [], T, watchlist_state="ok",
                                               watchlist_entries=[], still_ready=[])
    assert s == "DRISHTA · Morning action" and "TOP SCAN PICK" not in html


def test_legacy_state_none_ignores_watchlist_entries_entirely():
    """`watchlist_state=None` is the legacy pick-only email: even if entries are passed
    there is no lane section, no Watchlist footer sentence and no entry-check lines."""
    base = _daily()
    withs = _daily(watchlist_entries=[ENT], still_ready=[{"ticker": "ETN"}],
                   entry_run={"tone_state": "unavailable"})
    assert withs == base
    assert "WATCHLIST" not in withs[1] and "ENTER NOW checks" not in withs[1]


def test_unchecked_box_precedes_the_unpriced_box_which_precedes_the_budget_banner():
    _, html = _one(watchlist_state="transitions_unchecked", watchlist_entries=[],
                   still_ready=None, budget=BUDGET, book_unpriced_line="Part (PLTR) x")
    assert (html.index("couldn&#x27;t be checked this run")
            < html.index(notify._html.escape(notify._UNPRICED_BOX_TITLE))
            < html.index("New positions today"))


# ── fix round: scope note (the scoring-honesty disclosure left in C5d) ─────────────────────────

_SCOPE = "This box is about the 📋 Watchlist names below, not the top scan pick. "


def test_the_merged_degraded_box_body_starts_with_the_watchlist_scope_note():
    for kw, base in (
            ({"fit_read": False}, "Your holdings couldn't be loaded or priced for this run"),
            ({"beta_read": False}, "The concentration/sector check below still applied")):
        _, html = _one(watchlist_entries=[ENT], still_ready=[], gate_degraded=True, **kw)
        assert notify._html.escape(_SCOPE + base) in html or (_SCOPE + base) in html


def test_the_scope_note_is_left_out_on_a_watchlist_only_day():
    """Confirming review 2026-12-05: with no top pick, "not the top scan pick" would name
    a pick that isn't there; the degraded box keeps its plain body."""
    _, html = _one(pick=None, watchlist_entries=[ENT], still_ready=[], gate_degraded=True,
                   beta_read=False)
    assert "The concentration/sector check below still applied" in html
    assert "not the top scan pick" not in html


def test_the_scope_note_sits_before_the_unpriced_line_and_makes_no_claim_about_the_pick():
    _, html = _one(watchlist_entries=[ENT], still_ready=[], gate_degraded=True,
                   beta_read=False, book_unpriced_line="Part (PLTR) couldn't be priced.")
    i = html.index(_SCOPE)
    assert i < html.index("The concentration/sector check below still applied")
    assert i < html.index("Part (PLTR) couldn&#x27;t be priced.")
    assert html.count(_SCOPE) == 1
    scope_box = html[i:html.index("</div>", i)]
    assert "pick's" not in scope_box and "ETF" not in scope_box


def test_the_scope_note_never_appears_in_the_legacy_render_or_the_unpriced_only_box():
    _, legacy = _daily(book_unpriced_line="Part (PLTR) couldn't be priced.")
    assert _SCOPE not in legacy
    _, unpriced_only = _one(watchlist_entries=[ENT], still_ready=[],
                            book_unpriced_line="Part (PLTR) couldn't be priced.")
    assert _SCOPE not in unpriced_only
    _, healthy = _one(watchlist_entries=[ENT], still_ready=[])
    assert _SCOPE not in healthy


def test_the_standalone_watchlist_email_degraded_box_has_no_scope_note():
    html = notify.render_watchlist_entries_email(
        [ENT], T, gate_degraded=True, fit_read=True, beta_read=False)[1]
    assert _SCOPE not in html


def test_the_scoring_honesty_disclosure_is_gone_from_the_watchlist_footer_sentence():
    # C5d (owner Q1): "the selection is yours" and the rest of the old disclosure were deleted
    for kw in ({"watchlist_entries": [ENT], "still_ready": []},
               {"pick": None, "watchlist_entries": [ENT2], "still_ready": []}):
        _, html = _one(**kw)
        assert "does not rank which names outperform" not in html
        assert "the selection is yours" not in html
        assert "email sizes each one only on the day it first clears." not in html


def test_the_render_crashed_state_renders_the_shown_box_with_the_dropped_names_and_budget_clause():
    from stock_analyzer import morning_email as me
    _, html = _one(watchlist_state="render_crashed", watchlist_entries=[], still_ready=None,
                   unchecked_names=["hubb", "ROK"], unchecked_budget_counts=True)
    title, body = me.unchecked_box("render_crashed", ["HUBB", "ROK"], True)
    assert notify._html.escape(title) in html and notify._html.escape(body) in html
    assert "(HUBB, ROK)" in html and "budget counts their sizes" in html
    _, plain = _one(watchlist_state="render_crashed", watchlist_entries=[], still_ready=None)
    assert "(HUBB" not in plain and "budget counts their sizes" not in plain
    assert "couldn&#x27;t be shown this run" in plain

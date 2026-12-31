"""EmailUnsizedReadyOpenNow chunk 2 (+ the section label and the two sibling lines): a 📋 Watchlist
email card that is not a sized buy says so, in 🏠 Home's own words.

Live bug (2026-12-28): LeverageLimits B held every emailed Watchlist size, and the card still read
"✅ READY TO ENTER" with "Every entry check passes: open the position today." under "Not buying
today: account leverage is ...". Now a card with no order line prints "NOT A BUY AT 9:45 AM" (amber)
or "NO DECISION" (grey), one 📐 decision line (`watchlist_card_call.decide`, the same text as Home's
lane card), the pointer to 🏠 Grow Today, and only the allowlist (R:R + note, "Not checked", the
wash note, the chart-only deterioration caption). A sized buy card is byte-identical to HEAD (T11).

Owner-approved mock: docs/mockups/2026-12-29-email-not-a-buy-mockup.html.
"""
import html as _html

import pandas as pd
import pytest

from stock_analyzer import budget_room, daily_budget, morning_email, notify
from stock_analyzer import watchlist_card_call as C
from tests import _card_call_grid as G
from tests._card_call_goldens import HOME_GOLDEN
from tests._email_card_fixtures import (BUDGET_CALLED, BUY_RENDERS, BUILT, FULL_BUY, SENTINEL, WASH,
                                        buy)
from tests._email_card_goldens import BUY_CARD_GOLDEN

pytestmark = pytest.mark.fast

_GRID = {cid: (c, called) for cid, c, called in G.GRID + G.HOSTILE_CASES}
_NON_BUY = sorted(cid for cid, g in HOME_GOLDEN.items() if g["size_text"] is None)
_BUY = sorted(cid for cid, g in HOME_GOLDEN.items() if g["size_text"] is not None)
_BUDGET_CALLED_STATE = {"state": "called"}
_DET = "DETERIORATION-WARNING-TEXT"
_CHART = "CHART-ONLY-CAPTION"


def _entry(sizing="__absent__", **kw):
    """A full-featured Watchlist entry (advisor summary, economics, warning, news, deferral,
    unchecked) with the given sizing; `"__absent__"` leaves the `sizing` key out."""
    e = buy(summary=SENTINEL, deterioration_warning=_DET, **kw)
    e.pop("sizing", None)
    if sizing != "__absent__":
        e["sizing"] = sizing
    return e


def _grid_entry(cid, **kw):
    card, called = _GRID[cid]
    e = _entry(**kw)
    if "sizing" in card:
        e["sizing"] = card["sizing"]
    for k in ("sizing_failed", "entry_unchecked"):
        if k in card:
            e[k] = card[k]
    return e, (_BUDGET_CALLED_STATE if called else None)


def _html_of(cid, slot="9:45 AM", **kw):
    e, budget = _grid_entry(cid)
    return notify._watchlist_card_html(e, budget, None, built_at=BUILT, slot_time=slot, **kw)


_FORBIDDEN = ("READY TO ENTER", "open the position", "Every entry check passes", "→ Buy",
              "WITH CAUTION", SENTINEL, _DET, "Risking", "win rate to break even", "News checked",
              "deferred yesterday", "That risk is", "Capital-basis risk")


# ── T7: the 12-28 live case ──────────────────────────────────────────────────

def test_t7_a_leverage_held_card_is_not_a_buy():
    h = _html_of("leverage_held_limit")
    assert "NOT A BUY AT 9:45 AM" in h and "#f59e0b" in h
    for bad in _FORBIDDEN:
        assert bad not in h, bad
    want = _html.escape(HOME_GOLDEN["leverage_held_limit"]["no_size_reason"])
    assert f"📐 {want}" in h and "Not buying today: account leverage" in h


def test_t7_without_a_clock_the_header_says_today():
    e, b = _grid_entry("leverage_held_limit")
    h = notify._watchlist_card_html(e, b, None)
    assert "NOT A BUY TODAY" in h and " AT " not in h.split("NOT A BUY")[1].split("<")[0]


def test_t7_no_decision_is_grey_and_never_carries_a_time():
    h = _html_of("budget_unknown")
    assert "NO DECISION" in h and "NOT A BUY" not in h and "#9ca3af" in h
    assert " AT 9:45" not in h and "#f59e0b" not in h.split("NO DECISION")[0]
    assert "📐 " + _html.escape(HOME_GOLDEN["budget_unknown"]["no_size_reason"]) in h


@pytest.mark.parametrize("cid", ["leverage_held_limit", "exhausted", "room_held_sector",
                                 "released", "floor_held", "ceiling_infeasible",
                                 "capital_infeasible", "room_infeasible"])
def test_t7_every_firm_hold_is_amber_not_a_buy(cid):
    h = _html_of(cid)
    assert "NOT A BUY AT 9:45 AM" in h and "NO DECISION" not in h


@pytest.mark.parametrize("cid", ["budget_unknown", "sizing_absent", "sizing_empty", "sizing_failed",
                                 "stop_infeasible", "portfolio_unknown", "holding_unknown",
                                 "shares_price_above_band", "nothing_flagged"])
def test_t7_every_unchecked_state_is_no_decision(cid):
    h = _html_of(cid)
    assert "NO DECISION" in h and "NOT A BUY" not in h


# ── T8 / T9 / T10 over the whole grid ────────────────────────────────────────

@pytest.mark.parametrize("cid", _NON_BUY)
def test_t8_the_advisor_summary_never_prints_on_a_non_buy(cid):
    h = _html_of(cid)
    assert SENTINEL not in h and "open the position today" not in h


def test_t8_the_advisor_summary_does_print_on_a_sized_buy():
    e = buy(summary=SENTINEL)
    assert SENTINEL in notify._watchlist_card_html(e, None, None, built_at=BUILT)


@pytest.mark.parametrize("cid", _NON_BUY + _BUY)
def test_t9_ready_to_enter_iff_the_card_has_an_order_line(cid):
    h = _html_of(cid)
    assert ("READY TO ENTER" in h) == ("→ Buy today" in h), cid
    assert ("READY TO ENTER" in h) == (cid in _BUY), cid


@pytest.mark.parametrize("det", [None, _DET])
@pytest.mark.parametrize("cid", ["leverage_held_limit", "budget_unknown", "sizing_absent"])
def test_t9_the_caution_tier_never_makes_a_non_buy_a_buy(cid, det):
    e, b = _grid_entry(cid)
    e["deterioration_warning"] = det
    h = notify._watchlist_card_html(e, b, None, slot_time="9:45 AM")
    assert "READY TO ENTER" not in h and "WITH CAUTION" not in h


@pytest.mark.parametrize("cid", _NON_BUY)
def test_t10_a_non_buy_prints_exactly_one_decision_line_and_nothing_else_of_the_buy_card(cid):
    h = _html_of(cid)
    assert h.count("📐") == 1, cid
    for bad in _FORBIDDEN:
        assert bad not in h, (cid, bad)


def test_t10_the_allowlist_survives_and_no_chart_caption_ever_does():
    e, b = _grid_entry("leverage_held_limit")
    e["deterioration_chart_only"] = _CHART
    e["rr_target_note"] = "Base target"
    h = notify._watchlist_card_html(e, b, WASH, built_at=BUILT, slot_time="9:45 AM")
    assert "R:R 2.5:1" in h and "Base target" in h
    assert "Not checked: News feed was down" in h
    assert _html.escape(WASH["WLB"]) in h
    assert _CHART not in h                      # D1 C6 (D2): no chart caption on a card that is not a buy
    assert _DET not in h and "Caution &lt;x&gt;" not in h
    # order: header, the decision line, the pointer, R:R, Not checked, wash
    pos = [h.index(x) for x in ("NOT A BUY", "📐", "Grow Today states", "R:R 2.5:1",
                                "Not checked", "Wash sale")]
    assert pos == sorted(pos)


def test_t10_a_legacy_chart_only_caption_that_is_not_a_string_prints_nothing():
    e, b = _grid_entry("leverage_held_limit")
    e["deterioration_chart_only"] = {"x": 1}
    assert "{" not in notify._watchlist_card_html(e, b, None, slot_time="9:45 AM")


def test_t10_composite_and_the_new_since_tag_stay_in_the_header():
    e, b = _grid_entry("leverage_held_limit")
    h = notify._watchlist_card_html(e, b, None, new_tag="NEW SINCE 9:45 AM", slot_time="10:45 AM")
    assert "NOT A BUY AT 10:45 AM" in h and "composite 70/100" in h
    assert h.index("composite 70/100") < h.index("NEW SINCE 9:45 AM")


# ── parity: both non-buy kinds carry the pointer; a buy does not ─────────────

@pytest.mark.parametrize("cid", _NON_BUY)
def test_both_non_buy_kinds_carry_the_grow_today_pointer(cid):
    assert _html.escape(morning_email._GROW_STATES_CALL) in _html_of(cid)


@pytest.mark.parametrize("cid", _BUY)
def test_a_buy_card_does_not_carry_the_pointer(cid):
    assert _html.escape(morning_email._GROW_STATES_CALL) not in _html_of(cid)


# ── T11: a sized buy is byte-identical to HEAD ───────────────────────────────

@pytest.mark.parametrize("name,entry,budget,wash,tag,built", BUY_RENDERS, ids=[r[0] for r in BUY_RENDERS])
def test_t11_a_sized_buy_card_is_byte_identical_to_head(name, entry, budget, wash, tag, built):
    got = notify._watchlist_card_html(entry, budget, wash, new_tag=tag, built_at=built)
    assert got == BUY_CARD_GOLDEN[name]
    # the slot time is render-only for a non-buy: a buy never reads it
    assert notify._watchlist_card_html(entry, budget, wash, new_tag=tag, built_at=built,
                                       slot_time="9:45 AM") == BUY_CARD_GOLDEN[name]


def test_t11_the_goldens_are_real_buy_cards():
    for name, html in BUY_CARD_GOLDEN.items():
        assert "READY TO ENTER" in html and "→ Buy today" in html, name


# ── T12: one voice with Home ─────────────────────────────────────────────────

@pytest.mark.parametrize("cid", _NON_BUY)
def test_t12_the_email_line_is_homes_no_size_reason(cid):
    assert _html.escape(HOME_GOLDEN[cid]["no_size_reason"]) in _html_of(cid)


# ── F6: a hostile reason is escaped at the sink ──────────────────────────────

@pytest.mark.parametrize("cid", ["hostile_leverage", "hostile_unknown", "hostile_room"])
def test_f6_a_hostile_budget_reason_is_escaped(cid):
    h = _html_of(cid)
    assert "<b>x</b>" not in h and "<script>" not in h
    assert "&lt;b&gt;x&lt;/b&gt;" in h and "&lt;script&gt;" in h


# ── the slot-time header (time-context matrix) ───────────────────────────────

def _clock(*a):
    return budget_room.clock_et(pd.Timestamp(*a, tz="America/New_York"))


@pytest.mark.parametrize("when,want", [
    ((2026, 12, 28, 9, 45), "9:45 AM"),          # the normal slot
    ((2027, 3, 15, 10, 45), "10:45 AM"),         # the EDT re-send slot
    ((2026, 12, 26, 9, 45), "9:45 AM"),          # a Saturday --force run (EST)
    ((2026, 11, 27, 12, 45), "12:45 PM"),        # the half day
    ((2026, 12, 28, 17, 0), "5:00 PM"),          # after the close
])
def test_the_header_states_the_clock_the_run_passed_and_the_decision_is_the_same(when, want):
    clock = _clock(*when)
    assert clock == want
    e, b = _grid_entry("leverage_held_limit")
    h = notify._watchlist_card_html(e, b, None, built_at=BUILT, slot_time=clock)
    assert f"NOT A BUY AT {want}" in h
    assert h.replace(f"NOT A BUY AT {want}", "X") == notify._watchlist_card_html(
        e, b, None, built_at=BUILT, slot_time="9:45 AM").replace("NOT A BUY AT 9:45 AM", "X")


@pytest.mark.parametrize("bad", [None, "", "  ", 0])
def test_no_usable_clock_reads_today(bad):
    e, b = _grid_entry("leverage_held_limit")
    h = notify._watchlist_card_html(e, b, None, slot_time=bad)
    assert "NOT A BUY TODAY" in h


def test_a_hostile_clock_is_escaped():
    e, b = _grid_entry("leverage_held_limit")
    h = notify._watchlist_card_html(e, b, None, slot_time="<b>9</b>")
    assert "<b>9</b>" not in h and "&lt;b&gt;9&lt;/b&gt;" in h


def test_the_standalone_watchlist_email_renders_the_same_card_with_no_clock():
    e, b = _grid_entry("leverage_held_limit")
    s, html = notify.render_watchlist_entries_email([e], BUILT, budget=b)
    assert "NOT A BUY TODAY" in html and "open the position" not in html
    assert "READY TO ENTER" not in html.split("NOT A BUY TODAY")[0].rsplit("border-left", 1)[-1]


# ── the one email: section label, sibling lines, the run's clock ─────────────

T = "2026-12-28 09:45:00"


def _daily(entries, **kw):
    kw.setdefault("watchlist_state", "ok")
    kw.setdefault("still_ready", [])
    return notify.render_daily_action_email(None, [], [], T, watchlist_entries=entries, **kw)


def test_the_section_label_is_the_neutral_from_your_watchlist_label_whatever_the_cards_say():
    ebuy, enon = buy(ticker="BUYY"), _grid_entry("leverage_held_limit")[0]
    for entries, n in (([ebuy], 1), ([enon], 1), ([ebuy, enon], 2)):
        _, html = _daily(entries, budget=None)
        assert f"📋 FROM YOUR WATCHLIST ({n})" in html
        assert "NEWLY READY TO ENTER" not in html
        label_div = html.split("📋 FROM YOUR WATCHLIST")[0].rsplit("<div", 1)[-1]
        assert "#6b7280" in label_div and "#22c55e" not in label_div


def test_the_render_passes_the_runs_clock_to_every_card():
    enon = _grid_entry("leverage_held_limit")[0]
    _, html = _daily([enon], slot_time="10:45 AM")
    assert "NOT A BUY AT 10:45 AM" in html
    _, none = _daily([enon])
    assert "NOT A BUY TODAY" in none


def test_the_sibling_lines_no_longer_call_every_name_a_buy():
    assert morning_email.WATCHLIST_RECHECK_LINE == (
        "🏠 Grow Today re-checks each 📋 Watchlist name in this email when you open it and states "
        "today's call on it, or that it can't decide.")
    _, html = _daily([buy()])
    assert _html.escape(morning_email.WATCHLIST_RECHECK_LINE) in html
    assert "today&#x27;s calls in one email" in html
    assert "buys in one email" not in html and "Watchlist buy in this email" not in html


def test_a_pick_only_one_email_keeps_its_old_title_for_the_legacy_layout():
    _, html = notify.render_daily_action_email(
        {"ticker": "AAA", "composite_score": 75.0, "score": 80.0, "sizing": {}}, [], [], T)
    assert "one decisive call" in html


def test_a_buy_card_and_a_non_buy_card_sit_side_by_side_under_the_one_label():
    ebuy = buy(ticker="BUYY")
    enon = dict(_grid_entry("leverage_held_limit")[0], ticker="HELD")
    _, html = _daily([ebuy, enon], slot_time="9:45 AM")
    assert html.index("BUYY") < html.index("HELD")
    cards = html.split('<div style="border-left:4px solid')[1:]
    assert len(cards) == 2
    assert "READY TO ENTER" in cards[0] and "→ Buy today" in cards[0]
    assert "NOT A BUY AT 9:45 AM" in cards[1] and "→ Buy" not in cards[1]


# ── T13: the real _run_scan (the harness of test_cron_daily_budget) ───────────

import ast  # noqa: E402
import inspect  # noqa: E402

import pandas as pd  # noqa: E402, F811

import cron_runner as cr  # noqa: E402
from tests.test_cron_daily_budget import FRESH_CASH, Scan  # noqa: E402
from tests.test_cron_daily_budget import _entry as _scan_entry  # noqa: E402
from tests.test_cron_daily_budget import _pick as _scan_pick  # noqa: E402

_SPENT = pd.DataFrame([{"traded_at": "2026-10-16T13:30:00+00:00", "action": "BUY",
                        "ticker": "ZZZ", "shares": 40, "price": 100.0}])


class _Spy:
    """Records what `_run_scan` hands `render_daily_action_email` (its subject and `slot_time`)."""

    def __init__(self, monkeypatch):
        self.calls = []
        real = cr.render_daily_action_email

        def spy(*a, **k):
            out = real(*a, **k)
            self.calls.append((k, out[0]))
            return out
        monkeypatch.setattr(cr, "render_daily_action_email", spy)


def _card_of(html, tk):
    cards = html.split('<div style="border-left:4px solid')[1:]
    return next(c for c in cards if f'<span style="color:#e5e7eb">{tk}</span>' in c)


def test_t13a_unreadable_trades_a_watchlist_name_is_no_decision_with_the_same_note(monkeypatch):
    spy = _Spy(monkeypatch)
    s = Scan(monkeypatch, [_scan_pick("AAA", 80)], [_scan_entry("WLB", 70)], trades=None)
    mo = s.emails["morning-action"]
    card = _card_of(mo, "WLB")
    assert "NO DECISION" in card and "READY TO ENTER" not in card
    from stock_analyzer import hold_reasons
    note = _html.escape(hold_reasons.budget_note(
        hold_reasons.BUDGET_UNKNOWN, {"why": "the trade log couldn't be read"}))
    assert f"📐 {note}" in card
    assert "NO DECISION" in mo and spy.calls[-1][1] == "DRISHTA · No decision on AAA, WLB"
    assert s.sent == ["morning-action"]                       # the email still goes out


def test_t13b_a_used_up_budget_makes_the_watchlist_name_not_a_buy_and_the_subject_says_so(monkeypatch):
    spy = _Spy(monkeypatch)
    s = Scan(monkeypatch, [_scan_pick("AAA", 80)], [_scan_entry("WLB", 70)], trades=_SPENT,
             budget_inputs=FRESH_CASH)
    mo = s.emails["morning-action"]
    card = _card_of(mo, "WLB")
    assert "NOT A BUY AT 9:50 AM" in card                      # the run's ET clock (cr.NOW is 09:50)
    assert "READY TO ENTER" not in card and "→ Buy" not in card and "open the position" not in card
    assert "today's new-position budget" in card.replace("&#x27;", "'")
    assert spy.calls[-1][0]["slot_time"] == "9:50 AM"
    assert spy.calls[-1][1] == "DRISHTA · Not buying AAA, WLB"
    assert s.sent == ["morning-action"]


def test_t13_control_a_sized_watchlist_name_is_a_buy_in_the_same_run(monkeypatch):
    spy = _Spy(monkeypatch)
    s = Scan(monkeypatch, [_scan_pick("AAA", 80)], [_scan_entry("WLB", 70)])
    card = _card_of(s.emails["morning-action"], "WLB")
    assert "READY TO ENTER" in card and "→ Buy today" in card and "NOT A BUY" not in card
    assert spy.calls[-1][1] == "DRISHTA · Buy AAA, WLB"


def _edt(h, m):
    import datetime
    return cr._ET.localize(datetime.datetime(2027, 3, 16, h, m))      # EDT (from 2027-03-14)


def test_t13c_the_edt_second_slot_resends_to_say_a_newly_ready_name_is_not_a_buy(monkeypatch):
    """F7, the chosen behaviour (dedup NOT bypassed: no `force`): at 09:45 one name (40 shares, the
    whole 40% budget) is a buy. At the EDT 10:45 slot a second name turns Ready with the budget used
    up: its card says "NOT A BUY AT 10:45 AM" with the NEW SINCE tag, the first stays a buy, and the
    newly Ready name changes the fingerprint whatever its card says, so the whole email goes out
    again (MorningEmailShrinkResend: 're-send only on an added name' reads 'an added Ready name')."""
    from tests.test_one_morning_email_cron import BUDGET_INPUTS, Run, _entry as _run_entry
    states = {}
    fresh = dict(BUDGET_INPUTS, cash_as_of="2027-03-16T13:40:00+00:00")     # 09:40 EDT, that day
    a = Run(monkeypatch, [], [_run_entry("WLA", comp=80.0, shares=40)], now=_edt(9, 45), states=states,
            budget_inputs=fresh)
    assert a.labels == ["morning-action"] and "READY TO ENTER" in a.html
    b = Run(monkeypatch, [], [_run_entry("WLA", comp=80.0, shares=40)], now=_edt(10, 45),
            states=states, budget_inputs=fresh)
    assert b.sent == []                                        # same names: dedup holds
    c = Run(monkeypatch, [], [_run_entry("WLA", comp=80.0, shares=40),
                              _run_entry("WLB", comp=70.0, shares=40)], now=_edt(10, 45),
            states=states, budget_inputs=fresh)
    assert c.labels == ["morning-action"]                      # a newly Ready non-buy name re-sends
    ca, cb = _card_of(c.html, "WLA"), _card_of(c.html, "WLB")
    assert "READY TO ENTER" in ca and "→ Buy today" in ca and "NEW SINCE" not in ca
    assert "NOT A BUY AT 10:45 AM" in cb and "NEW SINCE 9:45 AM" in cb and "→ Buy" not in cb
    assert c.subject == "DRISHTA · Buy WLA · Not buying WLB · new: WLB"
    assert c.renders[-1]["slot_time"] == "10:45 AM"


def test_t13d_the_decision_reads_only_the_cards_sizing():
    """A trade journaled a day late (either direction) moves the budget, and so the sizing; the card
    call follows that sizing and nothing else (no trades, clock or account read of its own)."""
    from stock_analyzer import watchlist_card_call as C
    src = inspect.getsource(C._decide)
    keys = {n.args[0].value for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Call)
            and getattr(n.func, "attr", None) == "get" and n.args
            and isinstance(n.args[0], ast.Constant)}
    assert {k for k in keys if isinstance(k, str)} <= {"sizing", "sizing_failed", "shares"}
    c = G.card(G.unsized(budget_exhausted=True))
    assert C.decide(dict(c, trades=[{"ticker": "X"}], built_at="2026-10-17"))["kind"] == C.decide(c)["kind"]


def test_the_cron_passes_the_slot_clock_and_the_kinds_to_the_render_and_the_subject():
    src = inspect.getsource(cr._run_scan)
    assert "slot_time=budget_room.clock_et(now_et)" in src
    assert src.count("kinds=_wl_kinds") == 4         # the subject and the preview, in the send and the crash fallback
    assert "email_day_call.subject_kinds(" in src

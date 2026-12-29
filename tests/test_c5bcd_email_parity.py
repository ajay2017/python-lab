"""C5b + C5c + C5d (docs: c:/tmp/c4_handoff/c5bcd_spec.md, one commit): the morning email lists its
📋 Watchlist names in 🏠 Home's lane order, words every unsized buy with the one Q-D sentence, and
drops the "check the price" footer advice for one pointer to Home's re-check.

Sections:
  C5b  order parity: `watchlist_lane.lane_sort_key` / `card_is_etf`, `morning_email.watchlist_order`
       against the REAL `watchlist_lane.decide` (both tiers, every permutation), the AST pins, and
       the real `cron_runner._run_scan` (the email, the budget call and the subject follow the order).
  C5c  Q-D rows: `still_ready_line`, `unsized_buy_call`, the OTHER 🏠 GROW TODAY PICKS block and its R:R lines.
  C5d  footer: no zone / "advisory" text in any morning layout, the re-check line exactly once and
       only with Watchlist cards, the pick guard line untouched.
  C5aResiduals: the unread-Grow log wording, the shared pointer wording, an end-to-end `email_gate`.
"""
import ast
import inspect
import itertools
from datetime import date

import pytest

import cron_runner as cr
from stock_analyzer import daily_budget
from stock_analyzer import grow_rr_note, notify
from stock_analyzer import morning_email as me
from stock_analyzer import watchlist_lane as wl
from tests import test_watchlist_lane_c3b2 as C3
from tests import test_watchlist_lane_decide as D
from tests.test_b4_email_rr_line import _ok
from tests.test_b4_email_rr_line import _pick as _rr_pick
from tests.test_one_morning_email_cron import NOW, Run, _entry, _pick
from tests.test_one_morning_email_render import BUDGET, ENT, ENT2, OTHER, PICK, T, _daily, _one

Q_D_ONE = "A buy; no size in this email: 🏠 Grow Today states its size, or why it has none."
Q_D_EACH = "Each is a buy; no size in this email: 🏠 Grow Today states its size, or why it has none."
RECHECK = ("🏠 Grow Today re-checks each 📋 Watchlist name in this email when you open it and states "
           "today's call on it, or that it can't decide.")
RECHECK_HTML = RECHECK.replace("'", "&#x27;")
GONE = ("Check price is still in the entry zone", "intraday moves can leave it", "Advisory only",
        "the selection is yours", "Only act if", "still inside")


# ═════════════════════════ C5b: order parity ═════════════════════════
# A=70, B=85, C=85, D=no score, E=an ETF scored 90 (the literal order is Home's: B, C tie by ticker)
_SCORES = {"A": 70.0, "B": 85.0, "C": 85.0, "D": None, "E": 90.0}
_EXPECTED = ["B", "C", "A", "D", "E"]
_TYPES = {"E": "etf"}

_DAY = date(2026, 12, 28)                 # a Monday
_AT = "2026-12-28T09:45:10-05:00"
_BEAT = {"lane": "scan", "last_run_at": "2026-12-28T09:46:00-05:00", "status": "ok"}
_NOW = D._et(_DAY, 10, 0)


def _lane_cards(allocs):
    payload = D._payload(ready=tuple(_SCORES), etf=("E",))
    record = D._record(payload, day=_DAY, at=_AT)
    cards = {tk: D._card(tk, score=sc) for tk, sc in _SCORES.items()}
    return wl.decide(record, _DAY, _NOW, _BEAT, cards, D._grow(), set(), set(), allocs)


def _entries(order):
    return [{"ticker": tk, "score": _SCORES[tk]} for tk in order]


def test_home_lane_order_is_the_literal_expected_order_in_both_tiers():
    locked = _lane_cards({tk: D._alloc() for tk in _SCORES})
    assert locked["state"] == "ok"
    assert [c["ticker"] for c in locked["cards"]] == _EXPECTED
    assert {c["tier"] for c in locked["cards"]} == {wl.TIER_LOCKED}
    still = _lane_cards({})
    assert [c["ticker"] for c in still["cards"]] == _EXPECTED
    assert {c["tier"] for c in still["cards"]} == {wl.TIER_STILL_READY}


@pytest.mark.parametrize("tier,allocs", [(wl.TIER_LOCKED, True), (wl.TIER_STILL_READY, False)])
def test_watchlist_order_equals_home_lane_order_for_every_input_permutation(tier, allocs):
    home = [c["ticker"] for c in _lane_cards({tk: D._alloc() for tk in _SCORES} if allocs
                                            else {})["cards"]]
    assert home == _EXPECTED
    for perm in itertools.permutations(_SCORES):
        got = me.watchlist_order(_entries(perm), _TYPES, tier)
        assert [e["ticker"] for e in got] == home == _EXPECTED, perm


def test_watchlist_order_is_a_new_list_and_never_mutates_the_input():
    items = _entries("ABCDE")
    snap = [dict(i) for i in items]
    out = me.watchlist_order(items, _TYPES, wl.TIER_LOCKED)
    assert out is not items and items == snap
    assert all(o in items for o in out)


def test_watchlist_order_takes_bare_tickers_and_asset_types_none():
    # Still Ready accepts bare tickers (no score: ties by ticker); asset_types None is {}
    assert me.watchlist_order(["zz", "aa"], None, wl.TIER_STILL_READY) == ["aa", "zz"]
    assert me.watchlist_order(None, None, wl.TIER_LOCKED) == []
    assert me.watchlist_order([], {}, wl.TIER_LOCKED) == []


def test_watchlist_order_never_raises_and_returns_the_input_order_on_an_error(monkeypatch):
    items = _entries("BAC")
    # a non-numeric score never raises (the sort key reads it as missing: last)
    assert [e["ticker"] for e in me.watchlist_order(
        [{"ticker": "B", "score": "x"}, {"ticker": "A", "score": 5}], {}, wl.TIER_LOCKED)] == ["A", "B"]

    def _boom(*_a, **_k):
        raise RuntimeError("boom")
    monkeypatch.setattr(wl, "lane_sort_key", _boom)
    assert me.watchlist_order(items, _TYPES, wl.TIER_LOCKED) == items


def test_card_is_etf_follows_the_decide_rule_exactly():
    assert wl.card_is_etf({"sector_exempt": True}, None) is True
    assert wl.card_is_etf({"asset_type": "etf"}, None) is True
    assert wl.card_is_etf({}, "etf") is True
    assert wl.card_is_etf({"sector_exempt": "yes"}, "stock") is False       # only `is True` counts
    assert wl.card_is_etf({"asset_type": "stock"}, None) is False
    assert wl.card_is_etf({}, None) is False
    assert wl.card_is_etf(None, None) is False


def test_lane_sort_key_is_the_budgets_own_key_for_a_lane_card():
    for tk, sc, etf, tier in [("ab", 70.0, False, -1), ("ab", None, True, 1), ("X", 85, False, 1)]:
        assert wl.lane_sort_key(tk, sc, etf, tier) == daily_budget.candidate_sort_key(
            {"ticker": tk, "composite": sc, "momentum": None, "is_etf": etf, "tier": tier})
    assert wl.lane_sort_key("B", 85.0, False, 1) < wl.lane_sort_key("A", None, False, 1)
    assert wl.lane_sort_key("A", 99.0, True, 1) > wl.lane_sort_key("Z", 1.0, False, 1)
    assert wl.lane_sort_key("Z", None, True, -1) < wl.lane_sort_key("A", 99.0, False, 1)


def _calls(fn, name):
    return [n for n in ast.walk(ast.parse(inspect.getsource(fn)))
            if isinstance(n, ast.Call)
            and (getattr(n.func, "attr", None) == name or getattr(n.func, "id", None) == name)]


def test_ast_decide_sorts_through_lane_sort_key_and_card_is_etf():
    assert _calls(wl._decide, "lane_sort_key") and _calls(wl._decide, "card_is_etf")
    assert not _calls(wl._decide, "candidate_sort_key")      # no second copy of the key in _decide


def test_ast_watchlist_order_uses_the_shared_key_and_etf_rule():
    assert _calls(me.watchlist_order, "lane_sort_key") and _calls(me.watchlist_order, "card_is_etf")


def test_ast_run_scan_orders_both_lists_before_the_budget_the_subject_and_the_render():
    src = inspect.getsource(cr._run_scan)
    order_calls = _calls(cr._run_scan, "watchlist_order")
    assert len(order_calls) == 2
    tiers = {ast.unparse(c.args[2]) for c in order_calls}
    assert tiers == {"watchlist_lane.TIER_LOCKED", "watchlist_lane.TIER_STILL_READY"}
    last_order = max(c.lineno for c in order_calls)
    for later in ("run_daily_budget", "render_daily_action_email", "buy_names", "subject"):
        first = min(c.lineno for c in _calls(cr._run_scan, later))
        assert last_order < first, later
    assert "watchlist_order" in src


# ── the real _run_scan ────────────────────────────────────────────────────────

def _scan_entries():
    # watchlist-table order: the lowest score first, an ETF in the middle
    return [_entry("LOW", comp=60.0), _entry("ETFX", comp=95.0), _entry("TOP", comp=80.0),
            _entry("MID", comp=70.0)]


def test_scan_email_list_handed_to_the_budget_and_subject_follow_homes_lane_order(monkeypatch):
    """The list order only: the budget re-sorts by its own key (see the allocations-unchanged test)."""
    r = Run(monkeypatch, [_pick("AAA")], _scan_entries(), still_ready=[],
            wle_extra={"asset_types": {"ETFX": "etf"}})
    assert r.labels == ["morning-action"]
    order = ["TOP", "MID", "LOW", "ETFX"]                # score desc, the ETF last
    # the budget sizes the five names composite-first (ETFX, AAA, TOP, MID), so LOW, the last, has no
    # room left: its card says "not a buy", and the subject groups it after the buys, cut by the cap
    # (EmailUnsizedReadyOpenNow Q2 = A'); the buys keep Home's lane order, the ETF last
    assert r.subject == "DRISHTA · Buy AAA, TOP, MID, ETFX +1 more"
    assert "NOT A BUY" in r.html.split('<span style="color:#e5e7eb">LOW</span>')[0][-200:]
    idx = [r.html.index(f'<span style="color:#e5e7eb">{t}</span>') for t in order]   # each card header
    assert idx == sorted(idx)
    (_t, _bi, emailed, _o), = r.budget_calls
    assert emailed == [("pick", "AAA")] + [("entry", t) for t in order]
    assert [e["ticker"] for e in r.renders[-1]["watchlist_entries"]] == order


def test_scan_without_asset_types_ranks_the_etf_by_its_score(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], _scan_entries(), still_ready=[])      # no asset_types key at all
    (_t, _bi, emailed, _o), = r.budget_calls
    assert [t for _k, t in emailed] == ["AAA", "ETFX", "TOP", "MID", "LOW"]


def test_the_pick_stays_first_even_when_a_card_outscores_it(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA", comp=50.0)], _scan_entries(), still_ready=[])
    (_t, _bi, emailed, _o), = r.budget_calls
    assert emailed[0] == ("pick", "AAA")


def test_the_sort_leaves_the_allocations_unchanged(monkeypatch):
    # `daily_budget.allocate` sorts its candidates by its own key, so the email's order moves no size
    a = Run(monkeypatch, [_pick("AAA")], _scan_entries(), still_ready=[])
    with pytest.MonkeyPatch.context() as m2:
        b = Run(m2, [_pick("AAA")], list(reversed(_scan_entries())), still_ready=[])
    sized = lambda r: sorted((x["ticker"], x.get("shares"), x.get("dollars")) for x in r.alloc_saved)
    assert sized(a) == sized(b) and sized(a)


def test_still_ready_names_list_in_home_lane_order_with_the_etf_last(monkeypatch):
    sr = [{"ticker": "ZED", "score": 60.0}, {"ticker": "ETFY", "score": 99.0},
          {"ticker": "NIL", "score": None}, {"ticker": "MMM", "score": 75.0}]
    r = Run(monkeypatch, [_pick("AAA")], still_ready=sr, wle_extra={"asset_types": {"ETFY": "etf"}})
    assert ("Still Ready since yesterday: <span style='color:#e5e7eb;font-weight:600'>"
            "MMM, ZED, NIL, ETFY</span>") in r.html


def test_the_new_tag_stays_on_the_card_the_subject_and_the_preview_without_moving_it(monkeypatch):
    # the first send recorded TOP; a later slot adds MID, which is tagged but keeps its place
    from stock_analyzer import morning_email as m_e
    states = {cr._MORNING_SENT_ROW: {"last_emailed_date": NOW.date().isoformat(),
                                     "last_fingerprint": m_e.encode_sent(["AAA", "TOP"], "9:45 AM")}}
    r = Run(monkeypatch, [_pick("AAA")], [_entry("MID", comp=70.0), _entry("TOP", comp=80.0)],
            still_ready=[], states=states, force=True)
    assert r.html.count("NEW SINCE 9:45 AM") == 1
    assert (r.html.index('<span style="color:#e5e7eb">TOP</span>')
            < r.html.index('<span style="color:#e5e7eb">MID</span>'))
    assert "new: MID" in r.subject


# ═════════════════════════ C5c: Q-D rows ═════════════════════════

def test_unsized_buy_call_by_count():
    assert me.unsized_buy_call(0) is None and me.unsized_buy_call(None) is None
    assert me.unsized_buy_call(-1) is None and me.unsized_buy_call("x") is None
    assert me.unsized_buy_call(1) == me.UNSIZED_BUY_ONE == Q_D_ONE
    assert me.unsized_buy_call(2) == me.UNSIZED_BUY_EACH == Q_D_EACH
    assert me.unsized_buy_call(9) == Q_D_EACH
    assert me.OTHER_PICKS_TITLE == "OTHER 🏠 GROW TODAY PICKS"


def test_still_ready_line_two_names_is_the_exact_qd_sentence():
    assert me.still_ready_line([{"ticker": "ETN"}, {"ticker": "MU"}]) == (
        "Still Ready since yesterday: ETN, MU. " + Q_D_EACH)


def test_still_ready_line_one_name_and_duplicates_count_once():
    assert me.still_ready_line([{"ticker": "ETN"}]) == "Still Ready since yesterday: ETN. " + Q_D_ONE
    assert me.still_ready_line(["etn", {"ticker": "ETN"}]) == (
        "Still Ready since yesterday: ETN. " + Q_D_ONE)


def test_still_ready_line_nine_names_respects_the_cap_and_says_each():
    nine = [{"ticker": f"T{i}"} for i in range(9)]
    assert me.still_ready_line(nine) == (
        "Still Ready since yesterday: " + ", ".join(f"T{i}" for i in range(8))
        + ", +1 more. " + Q_D_EACH)


def test_still_ready_line_none_and_empty_say_nothing():
    assert me.still_ready_line(None) is None and me.still_ready_line([]) is None
    assert me.still_ready_parts(None) is None


def test_still_ready_parts_split_lead_names_and_the_qd_tail():
    assert me.still_ready_parts([{"ticker": "ETN"}, {"ticker": "MU"}]) == (
        "Still Ready since yesterday: ", "ETN, MU", ". " + Q_D_EACH)


def test_the_rendered_still_ready_line_carries_the_qd_sentence_escaped_and_no_old_pointer():
    _, html = _one(watchlist_entries=[], still_ready=[{"ticker": "ETN"}, {"ticker": "MU"}],
                   budget=BUDGET)
    assert ("ETN, MU</span>. " + Q_D_EACH) in html
    assert "open 📋 Watchlist for today" not in html and "no size here" not in html


def _other_html(others, **kw):
    return notify.render_daily_action_email(_rr_pick(_ok(2.5)), [], others, T, **kw)[1]


def test_other_buys_block_has_the_new_title_one_call_line_and_no_old_label():
    html = _daily(others=[OTHER])[1]
    assert "OTHER 🏠 GROW TODAY PICKS" in html
    assert "OTHER SETUPS" not in html and "context — not the primary action" not in html
    assert html.count(Q_D_ONE) == 1 and Q_D_EACH not in html
    assert html.index("OTHER 🏠 GROW TODAY PICKS") < html.index(Q_D_ONE) < html.index("CCC")
    two = _daily(others=[OTHER, dict(OTHER, ticker="DDD")])[1]
    assert two.count(Q_D_EACH) == 1 and Q_D_ONE not in two        # once, not once per row


def test_no_other_picks_means_no_block_and_no_qd_line():
    html = _daily(others=[])[1]
    assert "OTHER 🏠 GROW TODAY PICKS" not in html and "no size in this email" not in html


def test_other_row_below_the_bar_shows_the_same_rr_sentence_as_the_top_pick():
    below = _rr_pick(_ok(1.4), ticker="CCC", composite_score=70.0, sector="Energy")
    html = _other_html([below])
    sentence = grow_rr_note.card_note(_ok(1.4))["text"]
    assert sentence.startswith("Entry R:R 1.4:1.")
    assert notify._html.escape(sentence) in html and html.count("Entry R:R") == 1
    # the same helper and text as the top pick's card
    assert notify._rr_line_html(below) in html


def test_other_row_that_clears_the_bar_shows_no_rr_line():
    clears = _rr_pick(_ok(2.5), ticker="CCC", composite_score=70.0, sector="Energy")
    assert "Entry R:R" not in _other_html([clears])


def test_other_row_with_no_entry_rr_says_it_couldnt_be_measured_escaped():
    bare = _rr_pick(ticker="CCC", composite_score=70.0, sector="Energy")
    html = _other_html([bare])
    assert ("Entry R:R couldn&#x27;t be measured (it wasn&#x27;t measured for this card)."
            in html)
    assert "couldn't be measured" not in html


def test_other_row_order_is_ticker_line_rr_then_wash_note():
    below = _rr_pick(_ok(1.4), ticker="CCC", composite_score=70.0, sector="Energy")
    html = _other_html([below], wash_notes={"CCC": "WASH-C"})
    assert html.index("CCC") < html.index("Entry R:R 1.4:1.") < html.index("WASH-C")


def test_other_rows_escape_a_hostile_ticker():
    hostile = _rr_pick(_ok(1.4), ticker="<i>x", composite_score=70.0)
    html = _other_html([hostile])
    assert "<i>x" not in html and "&lt;i&gt;x" in html


# ═════════════════════════ C5d: the footer ═════════════════════════

def _layouts():
    legacy = notify.render_daily_action_email(PICK, [], [OTHER], T)[1]
    pick_only = _one(watchlist_entries=[], still_ready=[])[1]
    one_email = _one(watchlist_entries=[ENT], others=[OTHER], still_ready=[{"ticker": "ETN"}])[1]
    wl_only = _one(pick=None, watchlist_entries=[ENT, ENT2], still_ready=[])[1]
    crashed = _one(watchlist_state="render_crashed", watchlist_entries=[], still_ready=None,
                   unchecked_names=["HUBB"], unchecked_budget_counts=True)[1]
    return {"legacy": legacy, "pick_only": pick_only, "one_email": one_email,
            "watchlist_only": wl_only, "render_crashed": crashed}


@pytest.mark.parametrize("name", ["legacy", "pick_only", "one_email", "watchlist_only",
                                  "render_crashed"])
def test_no_zone_or_advisory_text_in_any_morning_layout(name):
    html = _layouts()[name]
    for phrase in GONE:
        assert phrase not in html, (name, phrase)


def test_the_recheck_line_appears_exactly_once_iff_watchlist_cards_are_shown():
    lay = _layouts()
    assert lay["one_email"].count(RECHECK_HTML) == 1
    assert lay["watchlist_only"].count(RECHECK_HTML) == 1
    for name in ("legacy", "pick_only", "render_crashed"):
        assert "re-checks each 📋 Watchlist name" not in lay[name], name
    # Still Ready names alone are not cards
    only_sr = _one(watchlist_entries=[], still_ready=[{"ticker": "ETN"}])[1]
    assert "re-checks each 📋 Watchlist name" not in only_sr
    assert me.WATCHLIST_RECHECK_LINE == RECHECK


def test_the_recheck_line_is_escaped_where_it_renders():
    assert "can&#x27;t decide" in _layouts()["one_email"]
    assert RECHECK not in _layouts()["one_email"]


def test_the_pick_states_both_band_bounds_as_one_decision_line_and_no_guard_line():
    # PickZoneGuardEmailOnly (owner 2026-12-28, E): was "Only act if price is still inside $lo-$hi";
    # now the band is the pick's buy price (`pick_order`, dated), so no warning is printed
    for name in ("legacy", "pick_only", "one_email"):
        html = _layouts()[name]
        assert html.count("between $100.00 and $105.00") == 1, name
        assert "Only act if" not in html and "still inside" not in html, name
    assert "between $" not in _layouts()["watchlist_only"]


def test_the_footer_still_reads_as_a_sentence_after_the_deletion():
    html = _layouts()["one_email"]
    foot = html[html.index("both confirm the top scan pick"):]
    foot = foot[:foot.index("</div>\n        \n")]
    assert ("you hold none of them. Exit signals\n"
            "          shown above are from the 8am premarket run; open the app for full context."
            in foot)
    # the Watchlist-only day with no cards has no basis sentence and no recheck line
    bare = _one(pick=None, watchlist_entries=[], still_ready=[{"ticker": "ETN"}])[1]
    assert "open the app for full context." in bare and "re-checks each" not in bare


def test_the_scoring_honesty_constant_is_gone():
    assert not hasattr(notify, "_SCORING_HONESTY")


def test_the_cron_email_has_the_recheck_line_once_and_no_forbidden_text(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB"), _entry("ROK")], still_ready=[])
    assert r.html.count(RECHECK_HTML) == 1
    for phrase in GONE:
        assert phrase not in r.html
    with pytest.MonkeyPatch.context() as m2:
        pick_only = Run(m2, [_pick("AAA")])
    assert "re-checks each" not in pick_only.html
    for phrase in GONE:
        assert phrase not in pick_only.html


# ═════════════════════════ C5aResiduals ═════════════════════════

def test_residual_1_the_no_email_log_says_unread_not_held(monkeypatch):
    r = Run(monkeypatch, [], [_entry("HUBB")], morning_extra={"grow": {}})
    assert r.sent == []
    assert any("can't be checked against 🏠 Grow Today's holds (HUBB) — no email." in m
               for m in r.logs)
    assert not any("held by 🏠 Grow Today" in m for m in r.logs)


def test_residual_1_a_real_hold_still_says_held(monkeypatch):
    grow = D._grow(flat_day_held=[{"ticker": "HUBB"}])
    r = Run(monkeypatch, [], [_entry("HUBB")], morning_extra={"grow": grow})
    assert r.sent == []
    assert any("every newly Ready Watchlist name is held by 🏠 Grow Today (HUBB) — no email." in m
               for m in r.logs)


def test_residual_3_every_box_shares_the_one_pointer_wording():
    call = ("🏠 Grow Today states today's call on each Ready Watchlist name, or that it can't "
            "decide, when you open it.")
    assert me._GROW_STATES_CALL == call
    for state in ("crashed", "db_unavailable", "transitions_unchecked", "render_crashed"):
        assert me.unchecked_box(state, ["HUBB"])[1].endswith(call), state


def test_residual_4_a_real_golden_grow_through_email_gate_reads_ok():
    seen = 0
    for name, grow in C3._golden_grows().items():
        if grow.get("entry_hold") is not None or grow.get("tone") == "bear":
            continue                          # a held-day scenario: `email_gate` says "held"
        g = C3._home_chain(grow, None)       # the Home brief's final passes, as `daily_briefing` runs
        gate = wl.email_gate(g)
        assert gate["state"] == "ok" and isinstance(gate["vetoes"], frozenset), (name, gate)
        seen += 1
    assert seen >= 1

"""BuyWindowSplit Part 2 C4b: `watchlist_mirror` (the digest, the Q-B line, the card's decision and its
words) and the additive `buy_size.row_view` / `buy_decision.research_view(now_et=)` branches. NOT wired
into app.py (C4c).

Pinned here:

  1  digest: None for a missing lane key, "unread" for a malformed lane, `vetoes` None when Grow
     Today's holds can't be read (never `{}`), `veto_keys` is the first hit, lines verbatim, no `$`;
  2  not_in_list: every digest state and every veto list's tone and reason;
  3  card_view: green only with a whole share; every other status amber or grey with a line;
  4  card_text: a non-buy card never tells the owner to open the position;
  5  buy_size.row_view / research_gate: the page statuses are checked BEFORE the size (never "Buy today");
     `research_view(now_et=)` never says "Add today" outside the session; defaults byte-identical.
"""
import datetime
import json
import pathlib
import re

import pytest

from stock_analyzer import budget_view as bv
from stock_analyzer import buy_size as bs
from stock_analyzer import daily_budget as dbud
from stock_analyzer import grow_veto_kind as GVK
from stock_analyzer import page_sizing as ps
from stock_analyzer import watchlist_lane as wl
from stock_analyzer import watchlist_mirror as wm
from stock_analyzer.market_time import ET
from tests.test_buy_decision import ROOM, TICKER, _decide, _held_book, _rv

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent


def et(y, m, d, h=0, mi=0, s=0):
    return ET.localize(datetime.datetime(y, m, d, h, mi, s))


def _grow(lane="absent", **lists):
    g = {k: [] for k in wl._ALWAYS_KEYS}
    g.update(lists)
    if lane != "absent":
        g["watchlist_lane"] = lane
    return g


def _lane(state="ok", banner=None, withdrawn=(), cooled=(), no_decision=()):
    return {"state": state, "cards": [], "withdrawn": list(withdrawn), "no_decision": list(no_decision),
            "cooled": list(cooled), "lane_tickers": [], "banner": banner}


WD = {"ticker": "WD", "action": "WAIT", "reason": "r", "reserved_shares": 22, "reserved_dollars": 2200.0,
      "line": "WD: no longer a buy today (r). Its 22 sh stay held."}
CO = {"ticker": "CO", "action": "WAIT", "reason": "r", "line": "CO: not a buy today (r)."}
ND = {"ticker": "ND", "reason": "r", "emailed": True, "reserved_shares": 5, "reserved_dollars": 500.0,
      "line": "ND: no decision today (r). Its 5 sh stay held in today's budget."}


# ═══ 1. digest ═════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("grow", [None, "x", [], 5, {}, {"new_picks": []}, _grow()])
def test_digest_is_none_when_the_lane_is_not_wired(grow):
    assert wm.digest(grow) is None


@pytest.mark.parametrize("lane", [
    None, "x", [], {"state": "bogus"}, {}, {"state": "ok", "withdrawn": "x"},
    {"state": "ok", "withdrawn": [], "cooled": [], "no_decision": [{"ticker": ""}]},
    {"state": "ok", "withdrawn": [5], "cooled": [], "no_decision": []},
])
def test_digest_is_the_unread_shape_for_a_malformed_lane(lane):
    d = wm.digest(_grow(lane))
    assert d["state"] == "unread" and d["banner"] and not d["withdrawn"] and not d["cooled"]
    assert d["no_decision"] == {} and d["vetoes"] is None and d["veto_keys"] is None


def test_digest_reads_a_well_formed_lane_with_lines_verbatim():
    g = _grow(_lane("ok", "b", [WD], [CO], [ND]), news_skipped=[{"ticker": "nv"}])
    d = wm.digest(g)
    assert d["state"] == "ok" and d["banner"] == "b"
    assert d["withdrawn"] == {"WD": {"line": WD["line"], "reserved_shares": 22}}
    assert d["cooled"] == {"CO": {"line": CO["line"]}}
    assert d["no_decision"] == {"ND": {"line": ND["line"], "emailed": True}}
    assert d["vetoes"] == ["NV"] and d["veto_keys"] == {"NV": "news_skipped"}
    assert "$" not in json.dumps(d)


@pytest.mark.parametrize("state", [wl.STATE_NOT_YET, wl.STATE_UNREAD, wl.STATE_CLOSED, wl.STATE_HELD, wl.STATE_OK])
def test_digest_keeps_each_lane_state_and_its_banner(state):
    d = wm.digest(_grow(_lane(state, "the banner")))
    assert d["state"] == state and d["banner"] == "the banner"


def test_digest_vetoes_are_none_when_grows_holds_cannot_be_read_never_empty():
    broken = _grow(_lane())
    del broken["news_skipped"]
    assert wl.grow_vetoes(broken) is None
    d = wm.digest(broken)
    assert d["state"] == "ok" and d["vetoes"] is None and d["veto_keys"] is None
    bad_item = _grow(_lane(), news_skipped=[{"nope": 1}])
    assert wm.digest(bad_item)["vetoes"] is None
    clean = wm.digest(_grow(_lane()))
    assert clean["vetoes"] == [] and clean["veto_keys"] == {}


def test_digest_veto_keys_name_the_first_veto_list_that_holds_the_name():
    first, later = wl.VETO_KEYS[0], wl.VETO_KEYS[5]
    g = _grow(_lane(), **{later: [{"ticker": "AA"}, {"ticker": "BB"}], first: [{"ticker": "AA"}]})
    d = wm.digest(g)
    assert d["veto_keys"] == {"AA": first, "BB": later} and d["vetoes"] == ["AA", "BB"]


def test_digest_never_raises_and_never_mutates():
    g = _grow(_lane("ok", None, [WD]))
    before = json.dumps(g, sort_keys=True)
    wm.digest(g)
    assert json.dumps(g, sort_keys=True) == before


# ═══ 2. not_in_list ═════════════════════════════════════════════════════════════
def _nil(grow, tk="NEW", cache=None):
    return wm.not_in_list(wm.digest(grow), tk, cache)


BUILT = {"brief_built_at": et(2026, 12, 28, 10, 2).isoformat()}


def test_not_in_list_with_no_digest_is_grey_and_never_says_late_ready():
    r = wm.not_in_list(None, "NEW", BUILT)
    assert r == {"line": "No decision on a size: 🏠 Home hasn't decided today's Watchlist buys yet — "
                         "open 🏠 Home.", "tone": "grey", "view": "no_decision"}


def test_not_in_list_ok_and_absent_is_the_late_ready_line():
    r = _nil(_grow(_lane()))
    assert r["line"] == ("Not a buy today: today's scan set the Watchlist buys without it (it turned "
                         "Ready, or joined your 📋 Watchlist, after that scan). The next scan decides it.")
    assert r["tone"] == "amber" and r["view"] == "not_today" and "9:45" not in r["line"]
    # owner 2026-12-27: true for a name added after the scan too (the scan never checked it, so no
    # "again"; no "$", which Streamlit would read as LaTeX)
    assert "again" not in r["line"] and "$" not in r["line"]


def test_not_in_list_not_yet_names_homes_last_sizing_time():
    r = _nil(_grow(_lane("not_yet", "b")), cache=BUILT)
    assert r["line"] == ("No size yet: today's scan hadn't checked the Watchlist when 🏠 Home last "
                         "sized (10:02 AM ET) — open 🏠 Home after the 9:45 scan.")
    assert r["tone"] == "amber" and r["view"] == "not_yet"
    assert "(" not in _nil(_grow(_lane("not_yet", "b")), cache={})["line"].split("sized")[1].split("—")[0]


def test_not_in_list_clock_is_portable_pm_and_midnight_noon():
    for h, mi, want in ((13, 5, "1:05 PM"), (12, 0, "12:00 PM"), (0, 30, "12:30 AM"), (9, 30, "9:30 AM")):
        c = {"brief_built_at": et(2026, 12, 28, h, mi).isoformat()}
        assert want in _nil(_grow(_lane("not_yet", "b")), cache=c)["line"]


def test_not_in_list_unread_and_held_use_homes_banner():
    u = _nil(_grow(_lane("unread", "today's Watchlist couldn't be read")))
    assert u["line"] == "No decision on a size: today's Watchlist couldn't be read" and u["tone"] == "grey"
    banner = "Holding new buys today (r): no Watchlist name is sized."
    h = _nil(_grow(_lane("held", banner)))
    assert h["line"] == banner and h["tone"] == "amber" and h["view"] == "not_today"


def test_not_in_list_closed_while_open_is_treated_as_homes_not_decided():
    r = _nil(_grow(_lane("closed", "before the open")))
    assert r["tone"] == "grey" and r["line"].startswith("No decision on a size: 🏠 Home hasn't decided")


def test_not_in_list_cooled_adds_homes_time_and_the_recheck_pointer():
    r = _nil(_grow(_lane("ok", None, cooled=[CO])), "CO", BUILT)
    assert r["line"] == "CO: not a buy today (r). (🏠 Home checked at 10:02 AM ET; open 🏠 Home to re-check it.)"
    assert r["tone"] == "amber"
    assert _nil(_grow(_lane("ok", None, cooled=[CO])), "CO", {})["line"].endswith("(open 🏠 Home to re-check it.)")


def test_not_in_list_withdrawn_and_no_decision_lines_are_homes_own():
    g = _grow(_lane("ok", None, [WD], [], [ND]))
    assert _nil(g, "WD")["line"] == WD["line"] and _nil(g, "WD")["tone"] == "amber"
    n = _nil(g, "ND")
    assert n["line"] == ND["line"] and n["tone"] == "grey" and n["view"] == "no_decision"


@pytest.mark.parametrize("key", wl.VETO_KEYS)
def test_not_in_list_each_veto_list_states_grows_reason_with_the_right_tone(key):
    r = _nil(_grow(_lane(), **{key: [{"ticker": "NEW"}]}))
    # D1 C3 (intended re-pin): `deterioration_unread_picks` (its own chart couldn't be read) is an
    # abstention, "No decision" by the top rule, so it joins the grey keys; `price_held_picks` stays
    # amber and `deterioration_held_picks` (a read of EXIT) is a firm amber hold.
    grey = key in ("sector_unknown_picks", "beta_unknown_picks", "fit_unpriced_picks",
                   "earnings_unknown_picks", "deterioration_unread_picks")
    # D1 C5 fix (intended re-pin): `composite_skipped` (a composite below the Buy line) is a firm amber hold
    assert r["tone"] == ("grey" if grey else "amber")
    assert r["view"] == ("no_decision" if grey else "not_today")
    assert r["line"].startswith("No decision on a size: " if grey else "Not a buy today: ")
    assert key in GVK.VETO_WORDS and GVK.VETO_WORDS[key][1] in r["line"]
    assert "see 🏠 Home" not in r["line"] and "$" not in r["line"]


def test_every_veto_key_has_a_reason():
    assert set(wl.VETO_KEYS) <= set(GVK.VETO_WORDS)


def test_not_in_list_never_raises():
    assert wm.not_in_list({"state": object()}, None, 5)["tone"] == "grey"
    assert wm.not_in_list({"state": "ok", "withdrawn": 5}, "X", None)["tone"] == "amber"


# ═══ 3. card_view ═══════════════════════════════════════════════════════════════
def _ps(n):
    return {"shares": n, "total_cost": n * 100.0}


@pytest.mark.parametrize("status", [dbud.SIZED, dbud.BUDGET_PARTIAL, dbud.BUDGET_RESERVED, "grow_today_mirror"])
def test_card_view_is_green_only_with_a_whole_share(status):
    v = wm.card_view({"status": status, "ps": _ps(3), "note": "n"})
    assert v == {"kind": "buy", "badge": "Ready to Enter", "tone": "green", "line": "n", "shares": 3}
    for bad in (None, {}, {"shares": 0}, {"shares": 0.9}, {"shares": float("nan")}, {"shares": "x"}):
        w = wm.card_view({"status": status, "ps": bad, "note": "n"})
        assert w["kind"] == "no_decision" and w["tone"] == "grey" and w["shares"] is None and w["line"]


def test_card_view_every_non_sized_status_is_amber_or_grey_with_a_line_never_green():
    rows = [
        {"status": ps.SESSION_HELD, "ps": None, "note": "closed", "badge": "Market closed"},
        {"status": ps.NOT_IN_DAY_LIST, "ps": None, "note": "late", "tone": "amber", "view": "not_today"},
        {"status": ps.NOT_IN_DAY_LIST, "ps": None, "note": "ny", "tone": "amber", "view": "not_yet"},
        {"status": ps.NOT_IN_DAY_LIST, "ps": None, "note": "nd", "tone": "grey", "view": "no_decision"},
        {"status": ps.HOME_WITHDRAWN, "ps": None, "note": "w", "tone": "amber"},
        {"status": ps.HOME_NO_SIZE, "ps": None, "note": "h", "tone": "amber"},
        {"status": ps.NO_DECISION, "ps": None, "note": "x", "tone": "grey"},
        {"status": dbud.BUDGET_EXHAUSTED, "ps": None, "note": "used"},
        {"status": dbud.BUDGET_UNKNOWN, "ps": None, "note": "unk"},
        {"status": dbud.PASSTHROUGH, "ps": _ps(5), "note": None},
        {"status": "weird", "ps": _ps(5)},
        {"status": None, "ps": None}, {}, None, "x", 5,
    ]
    for row in rows:
        v = wm.card_view(row)
        assert v["kind"] != "buy" and v["tone"] in ("amber", "grey") and v["line"], row
        assert v["badge"] != "Ready to Enter" and v["shares"] is None


def test_card_view_kinds_and_badges():
    f = wm.card_view
    assert (f({"status": ps.SESSION_HELD, "note": "n", "badge": "Before the open"})["kind"],
            f({"status": ps.SESSION_HELD, "note": "n", "badge": "Before the open"})["badge"]) == (
        "session", "Before the open")
    late = f({"status": ps.NOT_IN_DAY_LIST, "note": "n", "tone": "amber", "view": "not_today"})
    assert (late["kind"], late["badge"], late["tone"]) == ("not_today", "Not a buy today", "amber")
    ny = f({"status": ps.NOT_IN_DAY_LIST, "note": "n", "tone": "amber", "view": "not_yet"})
    assert (ny["kind"], ny["badge"], ny["tone"]) == ("not_yet", "Not sized yet", "amber")
    nd = f({"status": ps.NOT_IN_DAY_LIST, "note": "n", "tone": "grey", "view": "no_decision"})
    assert (nd["kind"], nd["badge"], nd["tone"]) == ("no_decision", "No decision", "grey")
    ex = f({"status": dbud.BUDGET_EXHAUSTED, "note": "used"})
    assert (ex["kind"], ex["badge"], ex["line"]) == ("not_today", "Not a buy today", "used")


def test_card_view_a_session_dict_wins_over_any_row():
    hold = ps.session_hold(et(2026, 12, 28, 16, 0))
    v = wm.card_view({"status": dbud.SIZED, "ps": _ps(9), "note": "n"}, session=hold)
    assert v["kind"] == "session" and v["badge"] == "Market closed" and v["line"] == hold["line"]
    assert v["tone"] == "grey" and v["shares"] is None


def test_card_view_a_missing_row_says_the_budget_notes_missing_row_line():
    for row in (None, "x"):
        v = wm.card_view(row)
        assert v["kind"] == "no_decision" and v["line"] == bv.MISSING_ROW_NOTE


# ═══ 4. card_text ═══════════════════════════════════════════════════════════════
CARD = {
    "ticker": "ABC", "action": "ENTER_NOW",
    "title": "ABC — Ready to Enter",
    "summary": "Score 78/100 · R:R 2.3:1. Every entry check passes: open the position today.",
    "detail": ("The setup you were waiting for has arrived. Score 78/100 confirms the thesis is intact. "
               "Enter within today's range of $10.00–$11.00. "
               "Risk/reward is 2.3:1 — well above the 2:1 minimum. "
               "**Open the position**, sized to your risk rules. "
               "Place the ATR stop immediately on entry — do not hold without a stop."),
}
CARD_UNCHECKED = dict(CARD, summary=("Score 78/100 · R:R 2.3:1. The entry checks that ran pass (1 couldn't run, "
                                     "named below): open the position today."))
_BANNED = ("open the position", "ready to enter", "every entry check passes", "enter within today's range",
           "open / enter", "place the atr stop", "on entry")


def test_card_text_for_a_buy_is_the_card_unchanged():
    v = wm.card_view({"status": dbud.SIZED, "ps": _ps(24), "note": "n"})
    t = wm.card_text(v, CARD)
    assert (t["title"], t["summary"], t["detail"]) == (CARD["title"], CARD["summary"], CARD["detail"])
    assert t["sized_line"] == "Buy 24 shares (sized above)."
    one = wm.card_text(wm.card_view({"status": dbud.SIZED, "ps": _ps(1), "note": "n"}), CARD)
    assert one["sized_line"] == "Buy 1 share (sized above)."


def test_card_text_for_a_buy_replaces_only_the_sizing_panel_sentence():
    card = dict(CARD, detail=CARD["detail"] + " Use the position sizing panel above to set share count.")
    t = wm.card_text(wm.card_view({"status": dbud.SIZED, "ps": _ps(24), "note": "n"}), card)
    assert t["detail"] == CARD["detail"] + " Buy 24 shares (sized above)."
    assert "sizing panel" not in t["detail"]


_NON_BUY_ROWS = [
    {"status": ps.SESSION_HELD, "ps": None, "note": "No buy is sized after today's 4:00 PM ET close.",
     "badge": "Market closed"},
    {"status": ps.NOT_IN_DAY_LIST, "ps": None, "note": "Not a buy today: late.", "tone": "amber",
     "view": "not_today"},
    {"status": ps.NOT_IN_DAY_LIST, "ps": None, "note": "No size yet: x.", "tone": "amber", "view": "not_yet"},
    {"status": ps.HOME_WITHDRAWN, "ps": None, "note": "WD: no longer a buy today (r).", "tone": "amber"},
    {"status": ps.HOME_NO_SIZE, "ps": None, "note": "🏠 Home has no size for it: x", "tone": "amber"},
    {"status": ps.NO_DECISION, "ps": None, "note": "No decision on a size: x", "tone": "grey"},
    {"status": dbud.BUDGET_EXHAUSTED, "ps": None, "note": "Not sized: budget used."},
    None,
]


@pytest.mark.parametrize("card", [CARD, CARD_UNCHECKED], ids=["clean", "some_unchecked"])
@pytest.mark.parametrize("row", _NON_BUY_ROWS, ids=lambda r: str((r or {}).get("status")))
def test_card_text_for_a_non_buy_never_tells_the_owner_to_open_the_position(row, card):
    v = wm.card_view(row)
    t = wm.card_text(v, card)
    assert t["title"] == "ABC — Ready on its numbers"
    want = v["line"] if v["line"].startswith(v["badge"]) or (
        v["badge"] == "No decision" and v["line"].startswith("No decision")) else f"{v['badge']}: {v['line']}"
    assert t["summary"] == want and t["sized_line"] is None
    for field in ("title", "summary", "detail"):
        low = t[field].lower()
        assert not any(b in low for b in _BANNED), (field, t[field])
    # WatchlistActionBoxNotDecision (owner W1 = a, 2026-12-28): the Recommended Action box of a non-buy
    # card is the card's own decision line and nothing else; no advisor prose survives (an allowlist by
    # construction, so a future buy sentence can't leak onto a not-a-buy card).
    assert t["detail"] == v["line"]
    for prose in ("setup you were waiting", "confirms the thesis", "Risk/reward is", "**", "<"):
        assert prose not in t["detail"], prose


def _session_cases():
    return [
        ("pre_open", et(2026, 12, 29, 8, 0), "Before the open"),
        ("after_close", et(2026, 12, 29, 17, 0), "Market closed"),
        ("half_day_after_close", et(2026, 11, 27, 14, 0), "Market closed"),
        ("saturday", et(2026, 12, 26, 12, 0), "Market closed"),
        ("holiday", et(2026, 12, 25, 12, 0), "Market closed"),
        ("naive_clock", datetime.datetime(2026, 12, 29, 12, 0), "No decision"),
    ]


@pytest.mark.parametrize("card", [CARD, CARD_UNCHECKED], ids=["clean", "some_unchecked"])
@pytest.mark.parametrize("case", _session_cases(), ids=lambda c: c[0])
def test_card_text_session_box_is_the_session_line_only(case, card):
    _, now, badge = case
    sess = ps.session_hold(now)
    assert sess is not None and sess["badge"] == badge
    v = wm.card_view(None, sess)
    t = wm.card_text(v, card)
    assert v["badge"] == badge
    assert t["detail"] == sess["line"] == v["line"]
    assert "setup you were waiting" not in t["detail"]


def test_card_text_half_day_close_names_the_real_close():
    t = wm.card_text(wm.card_view(None, ps.session_hold(et(2026, 11, 27, 14, 0))), CARD)
    assert t["detail"] == "No buy is sized after today's 1:00 PM ET close."


@pytest.mark.parametrize("why", ["ceiling", "stop"])
def test_card_text_no_share_box_is_the_no_share_line(why):
    # a PASSTHROUGH row with no whole share takes the page's own no-share word (amber ceiling / grey stop)
    ns = wm.no_share_view({"state": "ok"}, why, "ABC", price=100.0, portfolio_value=100000.0,
                          net_capital=50000.0)
    v = wm.card_view({"status": dbud.PASSTHROUGH, "ps": None, "note": "n"}, None, no_share=ns)
    assert v["kind"] != wm.KIND_BUY and v["line"] == ns["line"]
    assert wm.card_text(v, CARD)["detail"] == ns["line"]


def test_card_text_missing_row_box_is_the_missing_row_note():
    assert wm.card_text(wm.card_view(None), CARD)["detail"] == bv.MISSING_ROW_NOTE


def test_card_text_empty_line_falls_back_to_the_badge():
    t = wm.card_text({"kind": "not_today", "badge": "Not a buy today", "line": ""}, CARD)
    assert t["detail"] == "Not a buy today"
    u = wm.card_text({"kind": "no_decision"}, CARD)
    assert u["detail"] == "No decision"


def test_card_text_for_a_buy_keeps_the_advisors_buy_prose_byte_for_byte():
    t = wm.card_text(wm.card_view({"status": dbud.SIZED, "ps": _ps(24), "note": "n"}), CARD)
    assert t["detail"] == CARD["detail"]
    assert "The setup you were waiting for has arrived." in t["detail"]
    assert "**Open the position**" in t["detail"]


def test_card_text_summary_never_repeats_the_badge():
    f = wm.card_text
    a = f(wm.card_view({"status": ps.NOT_IN_DAY_LIST, "ps": None, "note": "Not a buy today: late.",
                        "tone": "amber", "view": "not_today"}), CARD)
    assert a["summary"] == "Not a buy today: late."
    b = f(wm.card_view({"status": ps.NO_DECISION, "ps": None, "note": "No decision on a size: x",
                        "tone": "grey"}), CARD)
    assert b["summary"] == "No decision on a size: x"
    c = f(wm.card_view({"status": ps.HOME_NO_SIZE, "ps": None, "note": "🏠 Home has no size for it: x",
                        "tone": "amber"}), CARD)
    assert c["summary"] == "Not a buy today: 🏠 Home has no size for it: x"
    assert "Not a buy today: Not a buy today" not in a["summary"]


def test_card_text_derives_the_ticker_from_the_title_when_the_card_has_none():
    c = {k: v for k, v in CARD.items() if k != "ticker"}
    assert wm.card_text(wm.card_view(None), c)["title"] == "ABC — Ready on its numbers"


@pytest.mark.parametrize("junk", [None, "x", {}, {"detail": 5}])
def test_card_text_never_raises(junk):
    for view in (None, {}, wm.card_view(None), wm.card_view({"status": dbud.SIZED, "ps": _ps(2)})):
        t = wm.card_text(view, junk)
        assert set(t) == {"title", "summary", "detail", "sized_line", "deterioration_warning",
                          "institutional_lens"}


def test_card_text_has_no_sentence_filter_left():
    # WatchlistActionBoxNotDecision: the denylist regex over advisor prose is gone, not just unused.
    src = (ROOT / "stock_analyzer" / "watchlist_mirror.py").read_text(encoding="utf-8")
    for name in ("_strip_enter", "_ENTER_SENTENCE", "_SENT_SPLIT"):
        assert name not in src, name


# ═══ 5. buy_size.row_view / research_gate ═══════════════════════════════════════
def _ask_out(shares=24, price=100.0):
    p = {"shares": shares, "risk_budget": 100.0, "actual_risk": shares * 4.0, "risk_per_share": 4.0,
         "total_cost": shares * price, "portfolio_pct": 5.0, "risk_pct_actual": 0.5, "ceiling_pct": 15.0,
         "ceiling_capped": False, "uncapped_shares": shares, "uncapped_pct": 5.0, "capital_capped": False,
         "capital_pct": 5.0}
    return {"held": False, "ps": p, "size_res": None, "no_size_reason": None,
            "ask": {"ticker": TICKER, "composite": 77.0, "price": price, "ps": p}}


def _gate(row, plan_state="ok"):
    plan = {"state": plan_state, "reason": None, "summary": None, "results": {TICKER: row}}
    return bs.research_gate({"ask": _ask_out(), "plan": plan, "portfolio_value": 14000.0,
                             "net_capital": 10000.0}, TICKER)


def test_research_gate_page_statuses_are_never_buy_today_even_with_a_stale_size_on_the_row():
    for status in (ps.SESSION_HELD, ps.NOT_IN_DAY_LIST, ps.HOME_WITHDRAWN, ps.HOME_NO_SIZE, ps.NO_DECISION):
        for stale_ps in (None, {"shares": 24}):
            v = _gate({"status": status, "ps": stale_ps, "note": "the note"})
            assert v is not None and v["badge"] != "Buy today", status


def test_row_view_tones_and_titles_by_status():
    g = lambda **r: _gate({"ps": None, **r})
    s = g(status=ps.SESSION_HELD, note="No buy is sized before the 9:30 AM ET open.", badge="Before the open")
    assert (s["badge"], s["tone"]) == ("Before the open", "grey") and s["title"] == "Before the open — No buy is sized before the 9:30 AM ET open."
    a = g(status=ps.NOT_IN_DAY_LIST, note="Not a buy today: it wasn't on the Ready list.", tone="amber")
    assert (a["badge"], a["tone"]) == ("Not a buy today", "amber")
    assert a["title"] == "Not a buy today: it wasn't on the Ready list."          # not said twice
    h = g(status=ps.HOME_NO_SIZE, note="🏠 Home has no size for it: x", tone="amber")
    assert h["title"] == "Not a buy today — 🏠 Home has no size for it: x"
    w = g(status=ps.HOME_WITHDRAWN, note="WD: no longer a buy today (r).", tone="amber")
    assert w["tone"] == "amber"
    n = g(status=ps.NOT_IN_DAY_LIST, note="No decision on a size: x", tone="grey")
    assert (n["badge"], n["tone"], n["title"]) == ("No decision", "grey", "No decision on a size: x")
    d = g(status=ps.NO_DECISION, note="No decision on a size: your 📋 Watchlist couldn't be read.", tone="grey")
    assert (d["badge"], d["tone"]) == ("No decision", "grey")
    assert d["title"] == "No decision on a size: your 📋 Watchlist couldn't be read."


def test_research_gate_is_unchanged_for_every_ordinary_row():
    # the extraction moved the tail verbatim: a sized row is None, an exhausted row is amber
    assert _gate({"status": dbud.SIZED, "ps": {"shares": 5}, "note": None}) is None
    v = _gate({"status": dbud.BUDGET_EXHAUSTED, "ps": None, "note": "n"})
    assert v["badge"] == "Not a buy today" and v["tone"] == "amber"
    u = _gate({"status": dbud.BUDGET_UNKNOWN, "ps": None, "note": "n"})
    assert u["badge"] == "No decision" and u["tone"] == "grey"
    assert bs.row_view({"state": "ok"}, None, TICKER, 100.0)["badge"] == "No decision"
    assert bs.row_view(None, {"status": dbud.SIZED, "ps": {"shares": 5}}, TICKER, 100.0)["badge"] == "No decision"


def test_row_view_accepts_no_size_reason_without_changing_the_view():
    row = {"status": ps.NO_DECISION, "ps": None, "note": "x"}
    plan = {"state": "ok", "results": {TICKER: row}}
    assert bs.row_view(plan, row, TICKER, 100.0, no_size_reason="ceiling") == bs.row_view(plan, row, TICKER, 100.0)


def test_session_rows_from_the_real_plan_never_reach_buy_today():
    plan = ps.plan({}, None, {}, None, datetime.date(2026, 12, 28), et(2026, 12, 28, 17, 0),
                   [{"ticker": TICKER, "composite": 70, "price": 100.0, "ps": _ask_out()["ps"]}],
                   mode="analysis")
    v = bs.research_gate({"ask": _ask_out(), "plan": plan, "portfolio_value": 14000.0,
                          "net_capital": 10000.0}, TICKER)
    assert v["tone"] == "grey" and v["badge"] == "Market closed" and v["badge"] != "Buy today"


# ═══ 5b. buy_decision.research_view(now_et=) ═════════════════════════════════════
def test_research_view_default_now_et_is_byte_identical():
    d = _decide(book=_held_book())
    assert _rv(d, budget=ROOM) == _rv(d, budget=ROOM, now_et=None)
    assert _rv(d, budget=ROOM)["badge"] == "Add today"


def test_a_held_add_is_never_add_today_outside_the_session():
    d = _decide(book=_held_book())
    inside = _rv(d, budget=ROOM, now_et=et(2026, 12, 21, 10, 5))
    assert inside["badge"] == "Add today" and inside["tone"] == "green"
    for t in (et(2026, 12, 21, 9, 29, 59), et(2026, 12, 21, 16, 0), et(2026, 12, 20, 11, 0),
              datetime.datetime(2026, 12, 21, 10, 5)):
        v = _rv(d, budget=ROOM, now_et=t)
        hold = ps.session_hold(t)
        assert v["tone"] == "grey" and v["badge"] == hold["badge"] and v["title"] == hold["title"], t
        assert v["badge"] != "Add today" and "Add today" not in v["title"]


def test_a_held_adds_other_views_are_untouched_by_the_session_clock():
    # a name with an open Reduce / Exit call keeps its call whatever the clock says
    d = _decide(book=_held_book())
    a = _rv(d, budget=ROOM, reduce=True, now_et=et(2026, 12, 21, 16, 0))
    b = _rv(d, budget=ROOM, reduce=True)
    assert a == b and a["badge"] == "No add today"


def test_no_literal_dollar_in_the_new_lines():
    for t in (et(2026, 12, 28, 9, 0), et(2026, 12, 28, 17, 0), et(2026, 12, 26, 9, 0)):
        assert "$" not in ps.session_hold(t)["title"]
    assert not re.search(r"\$", wm._LINE_LATE_READY + wm._LINE_NO_DIGEST + "".join(r for _k, r in GVK.VETO_WORDS.values()))

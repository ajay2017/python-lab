"""A6 C3 (lead, failing first; spec c:/tmp/a6_handoff/a6_c3_spec.md): the dock line states the
withholding after a trade instead of a "may be out of date" caveat (DockDigestStaleDisclaimer),
and a current memo's Act Today count shows when the digest didn't finish
(DockNoDigestBesideVerifiedSell). Plus C2-NB1 (a partial load failure is not an unread book)."""
from datetime import datetime
from types import SimpleNamespace

import pytest

from stock_analyzer import coord_freshness as cf
from stock_analyzer import home_dock_digest as hdd
from stock_analyzer import stale_withhold as sw
from stock_analyzer.market_time import ET


def _et(y, mo, d, h, mi):
    return ET.localize(datetime(y, mo, d, h, mi))


NOW = _et(2026, 12, 23, 15, 0)
BUILT = _et(2026, 12, 23, 14, 12)
CHANGED_TAIL = "your holdings or sectors changed after 🏠 Home's last check"


def _dg(act="act", n_act=3, built=BUILT, headline=None, tier=None):
    return {"built_at": built.isoformat() if built else None, "act": act, "n_act": n_act,
            "notices_tier": tier, "notices_headline": headline}


def _book(state, built=BUILT):
    # The memo's `built_at` is `_now_et().strftime("%H:%M")` (app.py's Brief memo), not ISO.
    return {"state": state, "touched": frozenset({"OKTA"}) if state == "changed" else frozenset(),
            "sold": frozenset(), "built_at": built.strftime("%H:%M") if built else None}


def _line(digest, book, kept=None, fresh=cf.FRESH, now=NOW):
    return hdd.digest_line(digest, fresh, now, book=book, kept=kept)


# ── no caveat, anywhere ──────────────────────────────────────────────────────

@pytest.mark.parametrize("state", ["current", "changed", "unread", "offline"])
@pytest.mark.parametrize("fresh", [cf.FRESH, cf.STALE, "absent"])
def test_no_line_ever_says_may_be_out_of_date(state, fresh):
    for built in (BUILT, _et(2026, 12, 22, 16, 0), None):
        out = _line(_dg(built=built), _book(state, built), kept=2, fresh=fresh)
        assert "may be out of date" not in out["text"]
    import inspect
    assert "may be out of date" not in inspect.getsource(hdd)


# ── CHANGED: kept calls stand, everything else is no decision ───────────────

def test_changed_with_kept_calls_states_them_and_withholds_the_rest():
    out = _line(_dg(), _book("changed"), kept=2, fresh=cf.STALE)
    assert out["tier"] == "error"
    assert out["text"] == (f"🏠 Home at 2:12 PM ET: 🔴 2 Act Today calls stand · no decision on "
                           f"anything else: {CHANGED_TAIL} · no notices")


def test_changed_with_one_kept_call_is_singular():
    out = _line(_dg(), _book("changed"), kept=1, fresh=cf.STALE)
    assert "🔴 1 Act Today call stands · no decision on anything else" in out["text"]


@pytest.mark.parametrize("kept", [0, None, True, "2"])
def test_changed_with_no_kept_call_is_no_decision(kept):
    out = _line(_dg(), _book("changed"), kept=kept, fresh=cf.STALE)
    assert out["tier"] == "warning"
    assert out["text"] == f"🏠 Home at 2:12 PM ET: No decision: {CHANGED_TAIL} · no notices"
    assert "🔴" not in out["text"]


# ── UNREAD / unknown / OFFLINE ──────────────────────────────────────────────

def test_unread_from_an_earlier_day_says_home_hasnt_checked_today():
    fri = _et(2026, 12, 18, 16, 5)
    out = _line(_dg(built=fri), _book("unread", fri), now=_et(2026, 12, 20, 11, 0))   # Sunday
    assert out["tier"] == "warning"
    assert out["text"] == ("🏠 Home at Dec 18, 4:05 PM ET: No decision: 🏠 Home hasn't checked "
                           "today's holdings yet · no notices")


def test_after_midnight_a_late_build_is_an_earlier_day():
    late = _et(2026, 12, 23, 23, 50)
    out = _line(_dg(built=late), _book("unread", late), now=_et(2026, 12, 24, 0, 10))
    assert "No decision: 🏠 Home hasn't checked today's holdings yet" in out["text"]


def test_unread_today_and_an_unreadable_book_cant_be_matched():
    want = "🏠 Home at 2:12 PM ET: No decision: 🏠 Home's last check can't be matched to your current holdings"
    for book in (_book("unread"), None, "x", {"state": "weird"}):
        out = _line(_dg(), book, kept=3)
        assert out["tier"] == "warning" and out["text"].startswith(want), book


def test_offline_book_is_no_decision_unless_the_digest_already_says_not_checked():
    out = _line(_dg(), _book("offline"), kept=3)
    assert out["tier"] == "warning"
    assert out["text"].startswith("🏠 Home at 2:12 PM ET: No decision: Act Today couldn't be checked")
    off = _line(_dg(act="offline", n_act=None), _book("offline"))
    assert "Act Today was NOT checked (the Brief couldn't be built)" in off["text"]


@pytest.mark.parametrize("book", [_book("unread"), None, {"state": "weird"}])
@pytest.mark.parametrize("fresh", [cf.FRESH, cf.STALE, "absent"])
def test_an_unmatched_book_beside_a_not_checked_digest_keeps_its_own_reason(book, fresh):
    # No memo after a failed Brief build: the digest's own "NOT checked" reason stands.
    out = _line(_dg(act="offline", n_act=None), book, fresh=fresh)
    assert out["tier"] == "warning"
    assert out["text"] == ("🏠 Home at 2:12 PM ET: Act Today was NOT checked (the Brief "
                           "couldn't be built) · no notices")


@pytest.mark.parametrize("book", [_book("unread"), None])
def test_an_unmatched_book_beside_a_fresh_no_holdings_digest_says_no_holdings(book):
    out = _line(_dg(act="no_holdings", n_act=None), book)
    assert out == {"tier": "info", "text": "🏠 Home at 2:12 PM ET: no holdings yet · no notices"}


def test_a_no_holdings_digest_after_a_trade_or_from_an_earlier_day_is_no_decision():
    stale = _line(_dg(act="no_holdings", n_act=None), _book("unread"), fresh=cf.STALE)
    assert "can't be matched" in stale["text"] and "no holdings yet" not in stale["text"]
    absent = _line(_dg(act="no_holdings", n_act=None), _book("unread"), fresh="absent")
    assert "can't be matched" in absent["text"]
    wed = _et(2026, 12, 23, 16, 0)
    earlier = _line(_dg(act="no_holdings", n_act=None, built=wed), _book("unread", wed),
                    now=_et(2026, 12, 24, 9, 0))
    assert "hasn't checked today's holdings yet" in earlier["text"]


# ── CURRENT: today's line, unchanged ────────────────────────────────────────

def test_current_fresh_today_is_todays_line_unchanged():
    out = _line(_dg(n_act=3), _book("current"), kept=3)
    assert out == {"tier": "error", "text": "🏠 Home at 2:12 PM ET: 🔴 3 Act Today · no notices"}


def test_current_but_stale_or_earlier_day_is_never_todays_count():
    stale = _line(_dg(), _book("current"), kept=3, fresh=cf.STALE)
    assert "can't be matched" in stale["text"] and "🔴" not in stale["text"]
    wed = _et(2026, 12, 23, 16, 0)
    earlier = _line(_dg(built=wed), _book("current", wed), now=_et(2026, 12, 24, 9, 0))
    assert "hasn't checked today's holdings yet" in earlier["text"]


def test_notices_suffix_and_its_tier_ride_on_the_no_decision_lines():
    out = _line(_dg(headline="2 notices need a look", tier="error"), _book("changed"), kept=0,
                fresh=cf.STALE)
    assert out["text"].endswith(" · 2 notices need a look") and out["tier"] == "error"


# ── no digest beside a current memo (DockNoDigestBesideVerifiedSell) ────────

def test_no_digest_with_a_current_memo_and_calls_states_the_count():
    out = _line(None, _book("current"), kept=2)
    assert out == {"tier": "error", "text": ("🏠 Home at 2:12 PM ET: 🔴 2 Act Today · Home's "
                                             "notices didn't finish; open 🏠 Home for them")}


@pytest.mark.parametrize("built_at, label", [("14:12", "2:12 PM ET"), ("09:05", "9:05 AM ET"),
                                              (BUILT.isoformat(), "2:12 PM ET"),
                                              ("junk", hdd.UNKNOWN_TIME), ("25:00", hdd.UNKNOWN_TIME),
                                              (None, hdd.UNKNOWN_TIME), (1412, hdd.UNKNOWN_TIME)])
def test_no_digest_line_reads_the_memos_clock_time(built_at, label):
    book = dict(_book("current"), built_at=built_at)
    out = _line(None, book, kept=2)
    assert out["tier"] == "error"
    assert out["text"].startswith(f"🏠 Home at {label}: 🔴 2 Act Today · Home's notices didn't finish")


@pytest.mark.parametrize("book, kept", [(None, 2), ("changed", 2), ("current", 0), ("current", None)])
def test_no_digest_otherwise_keeps_the_no_digest_text(book, kept):
    b = _book(book) if isinstance(book, str) else book
    assert _line(None, b, kept=kept) == {"tier": "info", "text": hdd.NO_DIGEST_TEXT}


def test_digest_line_never_raises():
    for args in ((5, None, None), ({}, {"state": "changed"}, object()), (_dg(), _book("changed"), -1)):
        out = hdd.digest_line(args[0], cf.FRESH, NOW, book=args[1], kept=args[2])
        assert out["tier"] in ("info", "warning", "error") and isinstance(out["text"], str)


# ── dock_inputs ─────────────────────────────────────────────────────────────

def test_dock_inputs_reads_kept_from_the_partial_or_the_current_view():
    ch = _book("changed")
    assert hdd.dock_inputs({"book": ch, "partial": SimpleNamespace(n_kept=2), "view": None}) == (ch, 2)
    cur = _book("current")
    assert hdd.dock_inputs({"book": cur, "partial": None, "view": {"n_active": 4}}) == (cur, 4)
    assert hdd.dock_inputs({"book": cur, "partial": None, "view": {"n_active": True}}) == (cur, None)
    assert hdd.dock_inputs({"book": ch, "partial": None, "view": {"n_active": 4}}) == (ch, None)
    for bad in (None, "x", {}, {"book": "x"}):
        assert hdd.dock_inputs(bad) == (None, None)


# ── C2-NB1: a partial load failure doesn't unread the book ──────────────────

@pytest.mark.parametrize("rec, unread", [
    (None, False), ({}, True), ({"scope": "holdings"}, True), ({"scope": "partial"}, False),
    ({"scope": "weird"}, True), ("boom", True), (0, False),
])
def test_holdings_unread_only_for_a_holdings_failure(rec, unread):
    assert sw.holdings_unread(rec) is unread


def test_app_wiring_pins():
    import ast, pathlib
    from tests._ast_cache import shared_tree
    app = pathlib.Path(__file__).resolve().parents[1] / "app.py"
    src = app.read_text(encoding="utf-8")
    tree = shared_tree(app)
    fn = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    dock = ast.unparse(fn["_render_dock_digest"])
    assert "home_dock_digest.dock_inputs(" in dock and "book=" in dock and "kept=" in dock
    assert "stale_withhold.holdings_unread(" in ast.unparse(fn["_live_book_sig"])
    i_set = src.index('st.session_state["_sw_returning"] = True')
    assert i_set < src.index('st.session_state["_pending_page"] = _sw_dest')
    assert 'st.session_state.pop("_sw_returning", False)' in src

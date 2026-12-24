"""A6 C2 (c:/tmp/a6_handoff/a6_planner_spec.md "Plan" C2): the core app.py wiring.

Pure decisions live in stale_withhold so app.py stays render-only:
- `live_book_sig`: the live holdings signature for `book_state`, None (never
  holdings_signature(None)) when the holdings are unloaded or the load failed.
- `split_read`: the verified Act Today read gains "book" / "partial"; "view" is handed out
  only while the book is CURRENT (planner forced choice 3: a partial read is never a view).
- `return_page`: after 🔄 Refresh from Home lands and Home rebuilt a CURRENT Brief, go back
  to the page the owner came from.
- `badge_unknown`: the 📡 Signals & Advice nav badge reads "?" when its counts are
  unread or describe an older book (SidebarBadgeStaleAfterTrade).
Then AST / source pins on the app.py wiring. Lead-written before the build (TDD)."""
import ast
import re
from pathlib import Path

import pytest

from stock_analyzer import home_currency
from stock_analyzer import stale_withhold as sw
from stock_analyzer.coord_freshness import ABSENT, FRESH, STALE
from tests._ast_cache import shared_tree, source_segment

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
APP = (ROOT / "app.py").read_text(encoding="utf-8")
TREE = shared_tree(ROOT / "app.py")


def _book(state, touched=frozenset(), sold=frozenset()):
    return {"state": state, "touched": touched, "sold": sold, "built_at": "10:05"}


# ── live_book_sig ───────────────────────────────────────────────────────────
_ROWS = [{"Ticker": "AAA", "Shares": 3.0, "Avg Cost ($)": 10.0, "Asset Type": "Stock"}]


def test_live_book_sig_is_the_holdings_signature():
    assert sw.live_book_sig(_ROWS, load_failed=False) == home_currency.holdings_signature(_ROWS)


def test_live_book_sig_of_an_empty_book_is_an_empty_signature():
    # A loaded book with no holdings is a real state (everything sold), not unread.
    assert sw.live_book_sig([], load_failed=False) == frozenset()


@pytest.mark.parametrize("rows,failed", [(None, False), (_ROWS, True), ([], True),
                                         ("x", False), (5, False)])
def test_live_book_sig_unloaded_or_failed_is_none(rows, failed):
    assert sw.live_book_sig(rows, load_failed=failed) is None


def test_live_book_sig_never_raises():
    assert sw.live_book_sig([object()], load_failed=False) is None or isinstance(
        sw.live_book_sig([object()], load_failed=False), frozenset)


# ── split_read ──────────────────────────────────────────────────────────────
_VIEW = {"state": "ok", "active": []}


def test_split_read_current_hands_out_the_verified_view():
    r = sw.split_read(_VIEW, None, _book(sw.CURRENT), None)
    assert r == {"view": _VIEW, "why": None, "book": _book(sw.CURRENT), "partial": None}


@pytest.mark.parametrize("state,why", [(sw.CHANGED, "stale"), (sw.UNREAD, "stale"),
                                       (sw.OFFLINE, "offline")])
def test_split_read_withholds_the_view_unless_current(state, why):
    r = sw.split_read(_VIEW, None, _book(state, None, None), "P")
    assert r["view"] is None and r["why"] == why
    assert r["book"]["state"] == state


def test_split_read_partial_only_on_a_changed_book():
    assert sw.split_read(None, "stale", _book(sw.CHANGED), "P")["partial"] == "P"
    for st_ in (sw.CURRENT, sw.UNREAD, sw.OFFLINE):
        assert sw.split_read(None, "stale", _book(st_, None, None), "P")["partial"] is None


def test_split_read_keeps_a_legacy_failure_when_the_view_never_verified():
    # The legacy legs already failed: their why stands even on a CURRENT book.
    r = sw.split_read(None, "offline", _book(sw.CURRENT), None)
    assert r["view"] is None and r["why"] == "offline"


@pytest.mark.parametrize("book", [None, "x", {"state": "weird"}, {}])
def test_split_read_bad_book_is_offline(book):
    r = sw.split_read(_VIEW, None, book, "P")
    assert r["view"] is None and r["why"] == "offline" and r["partial"] is None
    assert r["book"]["state"] == sw.OFFLINE


# ── return_page ─────────────────────────────────────────────────────────────
_PAGES = {"🏠 Home", "📡 Signals & Advice", "📈 Analysis"}


def test_return_page_goes_back_after_a_current_rebuild():
    assert sw.return_page("📈 Analysis", _book(sw.CURRENT), brief_offline=False,
                          valid_pages=_PAGES) == "📈 Analysis"


@pytest.mark.parametrize("saved", [None, "", "🏠 Home", "🚫 Gone", 7])
def test_return_page_none_for_a_missing_home_or_unknown_page(saved):
    assert sw.return_page(saved, _book(sw.CURRENT), brief_offline=False,
                          valid_pages=_PAGES) is None


@pytest.mark.parametrize("state", [sw.CHANGED, sw.UNREAD, sw.OFFLINE, "weird"])
def test_return_page_stays_on_home_unless_current(state):
    assert sw.return_page("📈 Analysis", _book(state, None, None), brief_offline=False,
                          valid_pages=_PAGES) is None


def test_return_page_stays_on_home_when_the_brief_is_offline():
    assert sw.return_page("📈 Analysis", _book(sw.CURRENT), brief_offline=True,
                          valid_pages=_PAGES) is None


@pytest.mark.parametrize("book,pages", [(None, _PAGES), (_book(sw.CURRENT), None),
                                        (_book(sw.CURRENT), "📈 Analysis")])
def test_return_page_bad_inputs_stay_on_home(book, pages):
    assert sw.return_page("📈 Analysis", book, brief_offline=False, valid_pages=pages) is None


# ── badge_unknown ───────────────────────────────────────────────────────────
def test_badge_known_when_both_counts_are_fresh():
    assert sw.badge_unknown(0, 2, FRESH, FRESH) is False


@pytest.mark.parametrize("d,w,df,wf", [
    (None, 2, FRESH, FRESH), (1, None, FRESH, FRESH),
    (1, 2, STALE, FRESH), (1, 2, FRESH, STALE),
    (1, 2, ABSENT, FRESH), (1, 2, FRESH, "weird"),
])
def test_badge_unknown_when_a_count_is_unread_or_not_fresh(d, w, df, wf):
    assert sw.badge_unknown(d, w, df, wf) is True


# ── app.py wiring ───────────────────────────────────────────────────────────
def _fn(name):
    return next(n for n in ast.walk(TREE) if isinstance(n, ast.FunctionDef) and n.name == name)


def _calls_in(node, attr):
    return [c for c in ast.walk(node) if isinstance(c, ast.Call)
            and isinstance(c.func, ast.Attribute) and c.func.attr == attr
            and isinstance(c.func.value, ast.Name) and c.func.value.id == "stale_withhold"]


def test_schema_version_bumped_for_the_flags_and_book_sig():
    m = re.search(r"_SYNTH_SCHEMA_VER = (\d+)", APP)
    assert m and int(m.group(1)) >= 80


def test_memo_miss_literal_carries_book_sig():
    i = APP.index('st.session_state["_home_synth_cache"] = {')
    assert '"book_sig":' in APP[i:i + 1500]


def test_memo_hit_restamps_book_sig_beside_the_epoch():
    i = APP.index('_synth_cache["epoch"] = _coord_epoch()')
    assert '_synth_cache["book_sig"] =' in APP[i - 400:i + 600]


def test_memo_hit_republishes_and_stamps_reduce_calls():
    # C1a caller contract: Home re-stamps _reduce_calls on a memo HIT too, or the
    # withholding survives Refresh. The HIT/MISS stamp split is gone.
    i = APP.index("_home_keys = coord_freshness.keys_for_producer(\"home\")")
    window = APP[i:i + 600]
    assert 'if k not in ("_reduce_calls", "_brief_news_flags_cache")' not in window


def test_verified_read_accessors_are_defined_before_the_dock_digest():
    order = [n.name for n in TREE.body if isinstance(n, ast.FunctionDef)]
    for name in ("_verified_act_today_read", "_verified_act_today_sell_cover"):
        assert order.index(name) < order.index("_render_dock_digest"), name


def test_verified_read_builds_book_partial_and_split():
    # The accessor reaches each module call directly or through one of the
    # app-side helpers it calls by name (_current_book_state, _frame_current,
    # _live_book_sig), so the inputs are gathered once.
    def _named_calls(node):
        return {c.func.id for c in ast.walk(node)
                if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}

    allowed = {"_current_book_state", "_frame_current", "_live_book_sig"}
    reach, todo = [], [_fn("_verified_act_today_read")]
    while todo:
        node = todo.pop()
        reach.append(node)
        for name in _named_calls(node) & allowed:
            allowed.discard(name)
            todo.append(_fn(name))
    for attr in ("book_state", "build_partial", "split_read", "live_book_sig", "frame_current"):
        assert any(_calls_in(n, attr) for n in reach), attr


def test_one_refresh_button_helper_owns_every_refresh_from_home_button():
    fn = _fn("_render_stale_refresh")
    inside = source_segment(APP, fn)
    assert inside.count('"🔄 Refresh from Home"') == 1
    # Every other "🔄 Refresh from Home" st.button literal is gone from app.py.
    outside = APP.replace(inside, "")
    assert not re.search(r'st\.button\(\s*"🔄 Refresh from Home"', outside)
    assert '"_sw_return_to"' in inside and '"_pending_page"' in inside
    # A6 C2-NB5: the click reruns, and routes only through _pending_page, never nav_page
    assert "st.rerun()" in inside and '["nav_page"] =' not in inside


def test_home_returns_to_the_saved_page_through_the_module():
    assert 'st.session_state.pop("_sw_return_to", None)' in APP
    assert _calls_in(TREE, "return_page")


def test_signals_nav_badge_uses_the_module_rule():
    i = APP.index("_sa_nav_offline =")
    assert "stale_withhold.badge_unknown(" in APP[i:i + 400]


# ── A6 C3 / C2-NB2 / C2-NB5 pins ────────────────────────────────────────────

def _home_if():
    return next(n for n in TREE.body if isinstance(n, ast.If) and isinstance(n.test, ast.Compare)
                and isinstance(n.test.left, ast.Name) and n.test.left.id == "page"
                and isinstance(n.test.comparators[0], ast.Constant)
                and n.test.comparators[0].value == "🏠 Home")


def test_sw_return_to_is_popped_in_the_home_branch_before_its_first_stop():
    home = _home_if()
    pops = [c.lineno for c in ast.walk(home) if isinstance(c, ast.Call)
            and ast.unparse(c) == "st.session_state.pop('_sw_return_to', None)"]
    stops = [c.lineno for c in ast.walk(home) if isinstance(c, ast.Call)
             and ast.unparse(c) == "st.stop()"]
    assert len(pops) == 1 and stops and pops[0] < min(stops)


def test_home_stamps_its_keys_unconditionally_after_the_memo_hit_publish():
    home = _home_if()
    stamps = [s for s in home.body if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call)
              and isinstance(s.value.func, ast.Name) and s.value.func.id == "_stamp_coord"
              and ast.unparse(s.value) == "_stamp_coord(_home_keys)"]
    assert len(stamps) == 1                       # a direct statement of the Home branch: no if / try
    publishes = [c.lineno for c in ast.walk(home) if isinstance(c, ast.Call)
                 and isinstance(c.func, ast.Name) and c.func.id == "_publish_brief_coord_caches"]
    assert publishes and stamps[0].lineno > max(publishes)


def test_dock_digest_reads_the_book_and_the_kept_count_through_the_module():
    dock = ast.unparse(_fn("_render_dock_digest"))
    assert "home_dock_digest.dock_inputs(_verified_act_today_read())" in dock
    assert "book=_dk_book" in dock and "kept=_dk_kept" in dock
    assert "may be out of date" not in dock


def test_live_book_sig_treats_only_a_holdings_failure_as_unread():
    assert "stale_withhold.holdings_unread(" in ast.unparse(_fn("_live_book_sig"))


def test_home_return_flags_the_nav_and_the_consumer_pops_it_before_the_origin_is_set():
    assert APP.index('st.session_state["_sw_returning"] = True') < APP.index(
        'st.session_state["_pending_page"] = _sw_dest')
    i = APP.index('_sw_back = st.session_state.pop("_sw_returning", False)')
    j = APP.index('st.session_state["_nav_origin"] = st.session_state.get("nav_page", "")', i)
    assert 'if _dest == "📈 Analysis" and not _sw_back:' in APP[i:j]

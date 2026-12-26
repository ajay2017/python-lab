"""M2 C8 (TrendHeldGateListsHidden): a day the S&P 500 trend holds draws the names another
gate also held, as context. AST pins on app.py (no test imports it) plus unit tests of the
pure helper in stock_analyzer/trend_hold.py.

Before: `_render_grow_today` returned right after the trend box on an entry-hold day, so the
held-by-another-gate lists never drew, while `_render_grow_pacing_disclosures` still counted
those names as "shown elsewhere" and dropped them from the leads list: they showed nowhere.
"""
import ast
import re
from pathlib import Path

import pytest

from stock_analyzer import group_cap_surfaces, trend_hold
from tests._ast_cache import shared_tree, source_segment

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")
_TREE = shared_tree(ROOT / "app.py")


def _fns(name):
    return [n for n in ast.walk(_TREE) if isinstance(n, ast.FunctionDef) and n.name == name]


def _held_calls(scope):
    return [c for c in ast.walk(scope) if isinstance(c, ast.Call)
            and isinstance(c.func, ast.Name) and c.func.id == "_render_grow_held_lists"]


def _kw(call, name):
    for k in call.keywords:
        if k.arg == name:
            return k.value
    return None


def _grow_today():
    fns = _fns("_render_grow_today")
    assert len(fns) == 1
    return fns[0]


def _entry_hold_if():
    ifs = [n for n in ast.walk(_grow_today()) if isinstance(n, ast.If)
           and ast.unparse(n.test) == "isinstance(_entry_hold_ui, dict)"]
    assert len(ifs) == 1
    return ifs[0]


# ── (a) one definition, two calls, both inside _render_grow_today ────────────
def test_held_lists_helper_defined_once_and_called_twice_in_grow_today():
    assert len(_fns("_render_grow_held_lists")) == 1
    gt = _grow_today()
    calls = _held_calls(gt)
    assert len(calls) == 2
    # no other caller anywhere in app.py
    assert len(_held_calls(_TREE)) == 2


def test_held_lists_helper_signature():
    fn = _fns("_render_grow_held_lists")[0]
    assert [a.arg for a in fn.args.args] == ["grow", "tone"]
    assert [a.arg for a in fn.args.kwonlyargs] == [
        "bud_called", "sector_unknown", "macro_blocked", "comp_skipped", "news_skipped",
        "earnings_waiting", "context_only"]


# ── (b) the trend-hold path: context_only=True, before the leads and the return ──
def test_entry_hold_path_draws_held_lists_as_context_before_the_leads_and_return():
    body = _entry_hold_if().body
    held_idx = pacing_idx = ret_idx = None
    for i, stmt in enumerate(body):
        if isinstance(stmt, ast.Return):
            ret_idx = i
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            c = stmt.value
            fname = c.func.id if isinstance(c.func, ast.Name) else None
            if fname == "_render_grow_held_lists":
                held_idx = i
                assert isinstance(_kw(c, "context_only"), ast.Constant)
                assert _kw(c, "context_only").value is True
                assert ast.unparse(c.args[0]) == "_disp"
            if fname == "_render_grow_pacing_disclosures":
                pacing_idx = i
    assert held_idx is not None and pacing_idx is not None and ret_idx is not None
    assert held_idx < pacing_idx < ret_idx


def test_held_lists_drawn_after_the_trend_box_cards_and_overflow():
    body = _entry_hold_if().body
    order = [stmt.value.func.id for stmt in body
             if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)
             and isinstance(stmt.value.func, ast.Name)
             and stmt.value.func.id.startswith("_render_grow_")]
    assert order == ["_render_grow_trend_held", "_render_grow_flat_held",
                     # A7 C2f: the composite-unavailable banners draw on the trend path too
                     "_render_grow_overflow", "_render_grow_comp_unavail",
                     # A7 C2e: what the screen read (reach / movers / not-ranked lines), after the lists
                     "_render_grow_held_lists", "_render_grow_scan_coverage",
                     "_render_grow_pacing_disclosures"]


# ── (c) the normal path: context_only=False, at the old spot, last before the leads ──
def test_normal_path_call_is_context_only_false_and_just_before_the_leads():
    gt = _grow_today()
    entry_if = _entry_hold_if()
    normal = [c for c in _held_calls(gt)
              if not (entry_if.lineno <= c.lineno <= entry_if.end_lineno)]
    assert len(normal) == 1
    c = normal[0]
    assert isinstance(_kw(c, "context_only"), ast.Constant)
    assert _kw(c, "context_only").value is False
    assert ast.unparse(c.args[0]) == "grow" and ast.unparse(c.args[1]) == "tone"
    # the last two statements of the function: the held lists, then the leads / paused
    last, prev = gt.body[-1], gt.body[-2]
    assert ast.unparse(prev.value).startswith("_render_grow_held_lists(grow, tone")
    assert ast.unparse(last.value) == "_render_grow_pacing_disclosures(grow, tone)"


def test_held_lists_helper_is_defined_before_its_caller():
    assert _fns("_render_grow_held_lists")[0].lineno < _grow_today().lineno


# ── context_only suppresses the dollar footer and nothing is decided in the helper ──
def test_risk_footer_is_not_drawn_in_context_mode():
    fn = _fns("_render_grow_held_lists")[0]
    assigns = [n for n in ast.walk(fn) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_rf" for t in n.targets)]
    assert len(assigns) == 1
    src = ast.unparse(assigns[0].value)
    assert src.startswith("None if context_only else")
    assert "risk_footer" in src and "bud_called" in src


def test_caption_comes_from_the_pure_helper_and_returns_early_when_none():
    fn = _fns("_render_grow_held_lists")[0]
    first = fn.body[1]          # body[0] is the docstring
    assert isinstance(first, ast.If) and ast.unparse(first.test) == "context_only"
    text = ast.unparse(first)
    assert "trend_hold.held_lists_caption(grow)" in text
    assert "return" in text and "st.caption" in text


def test_helper_buttons_are_the_ones_the_normal_path_always_had():
    """Context mode adds no widget: the three keyed buttons (two ▶ Analyze pointers and the
    pair gate's jump to Signals) are the pre-C8 ones, moved with the blocks."""
    fn = _fns("_render_grow_held_lists")[0]
    btn_keys = [ast.unparse(k.value) for c in ast.walk(fn) if isinstance(c, ast.Call)
                for k in c.keywords if k.arg == "key"]
    assert sorted(btn_keys) == sorted([
        "f'_db_grow_held_add_{_eh_tk}'", "f'_db_grow_room_add_{_rm_tk}'", "'_pair_gate_nav_btn'"])


# ── every bucket the pure helper counts is read by the renderer, and vice versa ──
def test_held_list_keys_match_what_the_renderer_reads():
    fn = _fns("_render_grow_held_lists")[0]
    src = source_segment(_APP, fn)
    read = set(re.findall(r'grow\.get\("([a-z_]+)"', src))
    # five buckets `_render_grow_today` also uses are read there once and passed in
    passed = {"sector_unknown_picks", "macro_blocked_picks", "composite_skipped",
              "news_skipped", "earnings_waiting"}
    assert not (passed & read)
    # XcheckGrowTodaySize C1 added `price_held_picks` to HELD_LIST_KEYS before its renderer (C3,
    # app.py) exists. The reader is never wired on a trend-hold day (`build_daily_briefing` passes it
    # only while the trend reads clear), so the key is always [] there. REMOVE this exemption in C3.
    _PENDING_C3 = {"price_held_picks"}
    assert not (_PENDING_C3 & read), "C3 landed: remove _PENDING_C3 here and the one below"
    assert set(trend_hold.HELD_LIST_KEYS) - _PENDING_C3 <= read | passed, \
        set(trend_hold.HELD_LIST_KEYS) - _PENDING_C3 - read - passed
    gt = ast.unparse(_grow_today())
    for key in passed:
        assert gt.count(f"grow.get('{key}'") == 1, key
    for call in _held_calls(_grow_today()):
        assert {k.arg for k in call.keywords} >= {
            "sector_unknown", "macro_blocked", "comp_skipped", "news_skipped",
            "earnings_waiting"}


def test_leads_exclusion_keys_vs_what_the_trend_path_now_draws():
    """`_grow_shown` counts a name as "shown elsewhere". On the trend-hold path every counted
    bucket is now drawn, except the ones named here (pinned so a change is seen)."""
    fn = _fns("_render_grow_pacing_disclosures")[0]
    tup = [n for n in ast.walk(fn) if isinstance(n, ast.Tuple)
           and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in n.elts)
           and "new_picks" in [e.value for e in n.elts]]
    assert len(tup) == 1
    counted = {e.value for e in tup[0].elts}
    # `price_held_picks` (XcheckGrowTodaySize C1) has no renderer until C3 (app.py): see above.
    _held_src = source_segment(_APP, _fns("_render_grow_held_lists")[0])
    assert "price_held_picks" not in set(re.findall(r'grow\.get\("([a-z_]+)"', _held_src)), \
        "C3 landed: remove this price_held_picks exemption"
    drawn_by_held_lists = set(trend_hold.HELD_LIST_KEYS) - {"price_held_picks"}
    # emptied by apply_to_grow on a trend-hold day, or drawn by the cards / overflow / flat boxes
    drawn_elsewhere = {"new_picks", "add_positions", "overflow_picks", "flat_day_held",
                       "trend_held_pick_cards", "trend_held_add_cards",
                       "trend_held_picks", "trend_held_adds"}
    # ClusterWeightUncapped C2a: the group buckets are always empty on a trend-hold day (the group
    # pass is a no-op when entry_hold is set); on a buying day the group held block draws the
    # picks / adds / other records, and the card copies duplicate those names.
    drawn_elsewhere |= set(group_cap_surfaces.GROUP_BUCKETS) | set(group_cap_surfaces.GROUP_CARD_BUCKETS)
    # counted but NOT drawn on the trend-hold path (the banners above the held lists)
    assert counted - drawn_by_held_lists - drawn_elsewhere == {"composite_unavailable"}
    # drawn by the held lists but never counted as shown
    assert drawn_by_held_lists - counted == {"etf_screened_out"}


# ── the pure caption helper ──────────────────────────────────────────────────
def _grow(check="trend", **buckets):
    g = {"entry_hold": {"check": check}}
    g.update(buckets)
    return g


def test_caption_on_a_trend_hold_day_with_a_held_name():
    cap = trend_hold.held_lists_caption(_grow("trend", macro_blocked_picks=[{"ticker": "NVDA"}]))
    assert cap == ("Also held today by other checks (no new buys while the "
                   "S&P 500 trend hold is on):")


def test_caption_when_the_trend_was_unread():
    cap = trend_hold.held_lists_caption(_grow("trend_unread", cooldown_adds=[{"ticker": "A"}]))
    assert cap is not None and "can't be read" in cap and "context only" not in cap


@pytest.mark.parametrize("check", [
    "tone_unread", "tone_not_today", "macro_unread", "trades_unread", None, "", "other"])
def test_no_caption_on_any_other_entry_hold(check):
    assert trend_hold.held_lists_caption(
        _grow(check, macro_blocked_picks=[{"ticker": "NVDA"}])) is None


def test_no_caption_without_a_hold_or_a_dict():
    assert trend_hold.held_lists_caption(None) is None
    assert trend_hold.held_lists_caption([]) is None
    assert trend_hold.held_lists_caption({"macro_blocked_picks": [{"ticker": "X"}]}) is None
    assert trend_hold.held_lists_caption({"entry_hold": None, "news_skipped": [{"t": 1}]}) is None


def test_no_caption_when_every_bucket_is_empty_or_missing_or_not_a_list():
    assert trend_hold.held_lists_caption(_grow("trend")) is None
    empty = {k: [] for k in trend_hold.HELD_LIST_KEYS}
    assert trend_hold.held_lists_caption(_grow("trend", **empty)) is None
    # a published None (couldn't check) is not a name to draw
    nones = {k: None for k in trend_hold.HELD_LIST_KEYS}
    assert trend_hold.held_lists_caption(_grow("trend", **nones)) is None


@pytest.mark.parametrize("key", trend_hold.HELD_LIST_KEYS)
def test_each_bucket_alone_turns_the_caption_on(key):
    assert trend_hold.held_lists_caption(_grow("trend", **{key: [{"ticker": "T"}]})) is not None


def test_caption_has_no_dollar_and_no_buy_wording():
    for check in ("trend", "trend_unread"):
        cap = trend_hold.held_lists_caption(_grow(check, news_skipped=[{"ticker": "T"}]))
        assert "$" not in cap
        assert "no new buys" in cap


def test_apply_to_grow_leaves_the_held_buckets_in_place_on_a_full_evaluation_day():
    """The premise of C8: the trend hold empties only picks / adds / overflow / flat-day;
    every HELD_LIST_KEYS bucket survives, so the lists have something to draw."""
    trend_state = {"state": trend_hold.STATE_HOLD, "label_text": "Falling",
                   "close_text": "Mon Dec 7 close"}
    base = {k: [{"ticker": "T"}] for k in trend_hold.HELD_LIST_KEYS}
    base.update({"new_picks": [{"ticker": "P"}], "add_positions": [{"ticker": "A"}],
                 "overflow_picks": [{"ticker": "O"}], "flat_day_held": [{"ticker": "F"}],
                 "entry_hold": None, "tone": "bull"})
    out = trend_hold.apply_to_grow(base, trend_state)
    assert out["entry_hold"]["check"] == trend_hold.CHECK_TREND
    for k in trend_hold.HELD_LIST_KEYS:
        assert out[k] == [{"ticker": "T"}], k
    assert out["new_picks"] == [] and out["add_positions"] == []
    assert trend_hold.held_lists_caption(out) is not None

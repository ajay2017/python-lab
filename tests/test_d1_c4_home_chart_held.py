"""D1 C4 (FallingNameEnterNow, docs/plans/falling-name-hold.md; G-42g): the 🏠 Home Grow Today render
of the two own-chart buckets lane B's C3 puts on every `_grow_today` return.

* `deterioration_held_picks` (the firm hold: the own chart reads EXIT; the reason ALREADY ends with its
  clearing clause) and `deterioration_unread_picks` (the abstention: the chart couldn't be read) draw
  through `grow_price_held_view.lines`, generalised with keyword-only options whose defaults keep the
  price-dispute box's lines byte-identical;
* app.py: both boxes read their keys with isinstance checks (a key missing from a legacy cached brief
  renders nothing), both keys join `_grow_shown` (a held name is not also listed as an unevaluated
  lead) and the empty-state `_held_out_groups`, the held box passes `OWN_CHART_HELD_KW`, the unread
  box `OWN_CHART_UNREAD_KW` plus a `clears_override`, `_SYNTH_SCHEMA_VER` is 88. The tests use the
  SAME kwarg dicts app.py passes (the module's public constants).

No network, no DB, no streamlit; app.py is never imported (its source is parsed).
"""
from __future__ import annotations

import ast
import pathlib
import re
from datetime import date

import pytest

from stock_analyzer import grow_price_held_view as gphv
from tests._ast_cache import parse_file_cached
from stock_analyzer.entry_rr_hold import GROW_ALLOC_SOURCES

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")
TODAY = date(2026, 12, 29)
DAY = TODAY.isoformat()
_SRC = sorted(GROW_ALLOC_SOURCES)[0]

_HELD_REASON = ("own chart reads EXIT (12.3% below its 3-month high, under its 50-day average); "
                "clears at or above about 45.20")
_HELD_CLEARS = "the price is at or above about 45.20, its 50-day average"
_UNREAD_REASON = "its own chart couldn't be read (no daily price history)"
_UNREAD_CLEARS = "its daily price history and price can be read"
_OVERRIDE = ("its chart is read again: 🔄 Refresh Signals re-reads it, and the Brief retries on its own "
             "every 10 minutes in pre-market and market hours")


def _held(tk="ABC", reason=_HELD_REASON, clears=_HELD_CLEARS):
    return {"ticker": tk, "kind": "hold", "check": "deterioration", "reason": reason,
            "clears_when": clears, "gate_id": "G-42g"}


def _unread(tk="ABC"):
    return {"ticker": tk, "kind": "hold", "check": "deterioration_unread", "reason": _UNREAD_REASON,
            "clears_when": _UNREAD_CLEARS, "gate_id": None}


def _holder(tk="ABC", shares=5, released=None):
    return {"ticker": tk, "source": _SRC, "shares": shares, "released_at": released}


_HELD_KW = gphv.OWN_CHART_HELD_KW                                           # the dicts app.py passes
_UNREAD_KW = dict(gphv.OWN_CHART_UNREAD_KW, clears_override=_OVERRIDE)      # app.py adds the override


def _one(items, holders=None, day=DAY, releasable=None, **kw):
    out = gphv.lines(items, holders, day, TODAY, releasable, **kw)
    assert len(out) == 1
    return out[0]["line"]


# ── the view: held (own chart reads EXIT) ───────────────────────────────────────────────────────
def test_a_free_held_line_says_not_a_buy_today_and_does_not_double_the_clears_clause():
    line = _one([_held()], **_HELD_KW)
    assert line == (f"**ABC** — not a buy today: {_HELD_REASON}.")
    assert "Clears when" not in line and line.count("clears at or above about 45.20") == 1


def test_a_reserved_held_line_says_no_longer_a_buy_today_and_names_the_room():
    line = _one([_held()], [_holder(shares=5)], **_HELD_KW)
    assert line == (f"**ABC** — no longer a buy today: {_HELD_REASON}. "
                    "Its 5-share room stays reserved in today's budget.")
    assert "Tap" not in line and "Clears when" not in line


def test_a_reserved_held_line_carries_the_release_pointer_only_when_releasable():
    with_ptr = _one([_held()], [_holder()], releasable=["abc"], **_HELD_KW)
    assert with_ptr.endswith(" Tap \"Not buying these today?\" above to free its room.")
    assert "Tap" not in _one([_held()], [_holder()], releasable=["XYZ"], **_HELD_KW)
    assert "Tap" not in _one([_held()], [_holder()], releasable=None, **_HELD_KW)


def test_a_released_or_stale_day_allocation_reads_free():
    assert _one([_held()], [_holder(released="2026-12-29T10:00:00")], **_HELD_KW).startswith(
        "**ABC** — not a buy today:")
    assert _one([_held()], [_holder()], day="2026-12-28", **_HELD_KW).startswith(
        "**ABC** — not a buy today:")


def test_an_empty_held_reason_falls_back_and_still_appends_the_clears_clause():
    line = _one([_held(reason="", clears="")], **_HELD_KW)
    assert line == ("**ABC** — not a buy today: its own chart reads EXIT. "
                    "Clears when its own chart no longer reads EXIT.")
    line = _one([_held(reason="", clears="the price is at or above about 45.20")], **_HELD_KW)
    assert line.endswith("Clears when the price is at or above about 45.20.")


def test_a_non_empty_own_reason_appends_no_clears_clause_even_with_a_clears_when():
    assert "Clears when" not in _one([_held()], **_HELD_KW)


# ── the view: unread (the chart couldn't be read) ───────────────────────────────────────────────
def test_an_unread_line_says_no_decision_and_ends_with_the_override_not_the_item_text():
    line = _one([_unread()], **_UNREAD_KW)
    assert line == ("**ABC** — no decision today: its own chart couldn't be read (no daily price "
                    f"history). Clears when {_OVERRIDE}.")
    assert "every time you open this page" not in line


def test_a_reserved_unread_line_says_no_longer_a_buy_today_and_names_the_room():
    line = _one([_unread()], [_holder(shares=3)], releasable={"ABC"}, **_UNREAD_KW)
    assert line.startswith("**ABC** — no longer a buy today: its own chart couldn't be read")
    assert "Its 3-share room stays reserved in today's budget." in line
    assert "free its room. Clears when its chart is read again: " in line
    assert "Tap \"Not buying these today?\" above to free its room." in line


def test_an_unread_item_with_empty_texts_uses_the_fallbacks():
    line = _one([{"ticker": "abc", "reason": None, "clears_when": ""}], **_UNREAD_KW)
    assert line == (f"**ABC** — no decision today: its own chart couldn't be read. "
                    f"Clears when {_OVERRIDE}.")
    # without the override the unread dict's own fallback reads
    bare = _one([{"ticker": "abc", "reason": None, "clears_when": ""}], **gphv.OWN_CHART_UNREAD_KW)
    assert bare.endswith("Clears when its chart is read again.")


def test_clears_override_replaces_every_clears_when_and_a_blank_one_is_ignored():
    items = [{"ticker": "AAA", "reason": "r", "clears_when": "x"}, {"ticker": "BBB", "reason": "r"}]
    out = gphv.lines(items, None, DAY, TODAY, None, clears_override="the gap closes")
    assert [o["line"] for o in out] == ["**AAA** — not a buy today: r. Clears when the gap closes.",
                                        "**BBB** — not a buy today: r. Clears when the gap closes."]
    for blank in (None, "", "  ", 5):
        plain = gphv.lines(items[:1], None, DAY, TODAY, None, clears_override=blank)
        assert plain[0]["line"] == "**AAA** — not a buy today: r. Clears when x."


# ── the view: defaults unchanged, malformed input ───────────────────────────────────────────────
def test_the_defaults_give_the_price_dispute_lines_unchanged():
    items = [{"ticker": "AAA", "reason": "its two price sources disagree by 4.0%",
              "clears_when": "when its two price sources agree again"},
             {"ticker": "BBB", "reason": "", "clears_when": None},
             {"ticker": "CCC", "reason": "$5 gap **x**", "clears_when": "the gap closes."}]
    holders = [_holder("BBB", shares=7)]
    out = gphv.lines(items, holders, DAY, TODAY, ["BBB"])
    assert [o["line"] for o in out] == [
        "**AAA** — not a buy today: its two price sources disagree by 4.0%. "
        "Clears when its two price sources agree again.",
        "**BBB** — no longer a buy today: its two price sources disagree. Its 7-share room stays "
        "reserved in today's budget. Tap \"Not buying these today?\" above to free its room. "
        "Clears when its two price sources agree again.",
        "**CCC** — not a buy today: 5 gap x. Clears when the gap closes."]
    explicit = gphv.lines(items, holders, DAY, TODAY, ["BBB"], reason_fallback=gphv._REASON_FALLBACK,
                          clears_fallback=gphv._CLEARS_FALLBACK, reason_has_clears=False,
                          free_verb="not a buy today", reserved_verb="no longer a buy today",
                          clears_override=None)
    assert explicit == out


def test_the_options_are_keyword_only():
    with pytest.raises(TypeError):
        gphv.lines([_held()], None, DAY, TODAY, None, "x")   # type: ignore[misc]


def test_a_malformed_item_is_skipped_and_the_rest_render():
    items = [None, "ABC", 7, {"reason": "no ticker"}, {"ticker": ""}, _held("OK"), _held("ok")]
    out = gphv.lines(items, None, DAY, TODAY, None, **_HELD_KW)
    assert [o["ticker"] for o in out] == ["OK"]          # one line per distinct ticker
    assert gphv.lines(None, None, DAY, TODAY, None, **_HELD_KW) == []
    assert gphv.lines("ABC", None, DAY, TODAY, None, **_UNREAD_KW) == []


def test_the_public_kwarg_dicts_are_what_the_app_passes_and_hold_no_private_import():
    assert set(gphv.OWN_CHART_HELD_KW) == {"reason_fallback", "clears_fallback", "reason_has_clears"}
    assert set(gphv.OWN_CHART_UNREAD_KW) == {"reason_fallback", "clears_fallback", "free_verb",
                                             "reserved_verb"}
    assert "own_chart_hold" not in _APP and "_CLEARS_UNREAD" not in _APP and "_unread_hold" not in _APP


# ── app.py wiring pins ──────────────────────────────────────────────────────────────────────────
def _grow_shown_tuple() -> list:
    tree = parse_file_cached(ROOT / "app.py")
    for node in ast.walk(tree):
        if isinstance(node, ast.For) and isinstance(node.target, ast.Name) and node.target.id == "_gk":
            return [e.value for e in node.iter.elts if isinstance(e, ast.Constant)]
    raise AssertionError("the _grow_shown key tuple is gone")


def test_both_keys_are_in_the_grow_shown_tuple():
    keys = _grow_shown_tuple()
    assert "deterioration_held_picks" in keys and "deterioration_unread_picks" in keys
    assert "price_held_picks" in keys


def _held_out_groups_keys() -> set:
    tree = parse_file_cached(ROOT / "app.py")
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "_held_out_groups" for t in node.targets):
            return {c.args[0].value for c in ast.walk(node.value)
                    if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                    and c.func.attr == "get" and c.args and isinstance(c.args[0], ast.Constant)}
    raise AssertionError("the _held_out_groups tuple is gone")


def test_the_empty_state_held_out_groups_name_all_three_held_pick_keys():
    keys = _held_out_groups_keys()
    assert {"price_held_picks", "deterioration_held_picks", "deterioration_unread_picks"} <= keys
    assert '("⛔ own chart reads EXIT", grow.get("deterioration_held_picks", []))' in _APP
    assert '("⏸ own chart couldn\'t be read", grow.get("deterioration_unread_picks", []))' in _APP
    assert '("⏸ price sources disagree", grow.get("price_held_picks", []))' in _APP


def _block() -> str:
    i = _APP.index("FallingNameEnterNow D1 C4 (G-42g)")
    j = _APP.index("# Sector unknown (D1, sector_gate_spec.md", i)
    return _APP[i:j]


def test_both_boxes_read_their_keys_with_isinstance_and_never_default_to_or_empty():
    b = _block()
    assert 'grow.get("deterioration_held_picks", [])' in b
    assert 'grow.get("deterioration_unread_picks", [])' in b
    assert "isinstance(_oc_held, list)" in b and "isinstance(_oc_unread, list)" in b
    assert "isinstance(_oc_items, list)" in b
    assert not re.search(r"\.get\([^)]*\)\s+or\s+(\[\]|\{\})", b)


def test_the_boxes_pass_the_public_kwarg_dicts_and_only_the_unread_box_the_override():
    b = _block()
    held = b[b.index('(_oc_held, "'):b.index('(_oc_unread, "')]
    unread = b[b.index('(_oc_unread, "'):]
    assert "grow_price_held_view.OWN_CHART_HELD_KW" in held and "clears_override" not in held
    assert "grow_price_held_view.OWN_CHART_UNREAD_KW" in unread
    assert "clears_override=_oc_unread_clears" in unread
    assert "every time you open this page" not in b
    # the override is built from the constant, never a literal minute count
    assert "BRIEF_AUTO_REFRESH_MINUTES" in b and "Refresh Signals re-reads it" in b
    assert "⛔ Not a buy today — its own chart reads EXIT" in held
    assert "No decision — own chart couldn't be read" in unread
    assert "#422006" in held and "#1f2937" in unread
    assert "grow_price_held_view.lines(" in b and "held_list_view.split(_oc_lines, 4)" in b
    assert "_today_et()" in b and "releasable" in b and '_get_or_offline(st.session_state, "_new_position_budget_cache")' in b


def test_the_box_sits_after_the_price_held_box_and_escapes_dollars():
    assert _APP.index('"_gt_rest_price_held"') < _APP.index("FallingNameEnterNow D1 C4 (G-42g)")
    b = _block()
    assert 'replace("$", chr(92) + "$")' in b and "_safe_html(_oc_title)" in b
    assert "from stock_analyzer import own_chart_hold" not in _APP


def test_synth_schema_ver_is_87_and_names_the_new_keys_with_the_s1_reason_as_was_86():
    line = next(ln for ln in _APP.splitlines() if ln.lstrip().startswith("_SYNTH_SCHEMA_VER = "))
    assert line.startswith("    _SYNTH_SCHEMA_VER = 93  # bumped: D1 C6 (D2), ")   # 92 -> 93 by D1 C6 (D2); 91 -> 92 by WatchlistHeldSetIgnoresBroker A1
    assert "; was 92: WatchlistHeldSetIgnoresBroker A1: " in line
    assert "; was 91: B-W1 (DeRiskUnreadYourself and CheckBeforeActingEngineLines), " in line
    assert "; was 90: DisputeGraceRepeats (S2b day 2), " in line
    assert "deterioration_held_picks" in line and "deterioration_unread_picks" in line
    assert "every pick carries chart_read" in line
    assert "; was 86: WithheldCompositeSellUnchecked (S1), the Brief's sell_inputs carries composite_withheld" in line
    assert "; was 85: MacroTrimRepeatsAfterLog (S3), " in line
    assert "; was 87: FallingNameEnterNow D1 C3+C4, " in line   # 87 -> 88 by XcheckStraddleStop (S2b)
    assert ";" not in line.split("; was 87: ")[1].split("; was 86:")[0]


# ── the User Guide paragraph ────────────────────────────────────────────────────────────────────
def test_the_guide_chain_replaces_all_three_det_placeholders_with_the_guide_names():
    line = next(ln for ln in _APP.splitlines() if ln.startswith('""".replace("{RELAY_MIN}"'))
    assert '.replace("{DET_EXIT_DD}", f"{_GUIDE_DET_EXIT_DD:g}")' in line
    assert '.replace("{DET_EXIT_CEIL}", f"{_GUIDE_DET_EXIT_CEIL:g}")' in line
    assert '.replace("{DET_MA}", str(int(_GUIDE_DET_MA)))' in line
    # every placeholder in the guide source is one of the three the chain replaces
    guide = _APP[_APP.index("**Falling-chart hold (since 2026-12-29).**"):]
    guide = guide[:guide.index(line) + len(line)]
    assert set(re.findall(r"\{DET_[A-Z_]+\}", guide)) == {"{DET_EXIT_DD}", "{DET_EXIT_CEIL}", "{DET_MA}"}


def test_the_guide_paragraph_wording():
    i = _APP.index("**Falling-chart hold (since 2026-12-29).**")
    para = _APP[i:_APP.index("\n", i)]
    assert _APP.index("**Price stretch (since 2026-12-23).**") < i
    assert "the same pages as the price stretch above" in para and "stretch below" not in para
    assert "the name's own chart (a stock or a fund)" in para and "the stock's own chart" not in para
    assert "A name with fewer than {DET_MA} completed sessions" in para
    assert "today's price is compared against a high and an average read from completed daily bars" in para

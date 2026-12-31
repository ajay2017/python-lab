"""FixedPctTrimRepeatsAfterLog C1b: app.py wiring pins (source / AST level; no test imports
app.py). The engine is tests/test_fixed_trim_session.py; the Brief wiring is
tests/test_fixed_trim_session_brief.py."""
import ast
import re
from pathlib import Path

from stock_analyzer import fixed_trim_session as fts

_ROOT = Path(__file__).resolve().parents[1]
_APP_SRC = (_ROOT / "app.py").read_text(encoding="utf-8")


def _fn_src(name):
    from tests._ast_cache import parse_file_cached, source_segment
    tree = parse_file_cached(_ROOT / "app.py")
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)
    return source_segment(_APP_SRC, fn)


def _schema_line():
    return next(ln for ln in _APP_SRC.splitlines()
                if "_SYNTH_SCHEMA_VER = " in ln and "bumped:" in ln)


def test_publish_merges_both_hold_lists_through_merge_reduce_calls():
    seg = _fn_src("_publish_brief_coord_caches")
    assert seg.count("risk_off_session.merge_reduce_calls(") == 2
    assert 'brief.get("risk_off_hold_items")' in seg
    assert 'brief.get("fixed_trim_hold_items")' in seg
    # chained: the risk-off merge feeds the fixed-trim merge, which is what is published
    assert "_rc = risk_off_session.merge_reduce_calls(" in seg
    assert 'st.session_state["_reduce_calls"] = risk_off_session.merge_reduce_calls(' in seg
    assert "_rc, brief.get(\"fixed_trim_hold_items\")" in seg
    assert "reduce_call_items(brief.get(\"act_today\"), brief.get(\"review_list\"))" in seg
    # the helper is the only place a built Brief sets the cache (MISS path + composite-stale rebuild)
    assert _APP_SRC.count("_publish_brief_coord_caches(_daily_brief)") == 2


def test_act_today_captions_the_fixed_trim_done_line_beside_the_risk_off_one():
    i = _APP_SRC.index('_ro_done = _get_or_offline(_daily_brief, "risk_off_done")')
    seg = _APP_SRC[i:i + 1200]
    assert '_ft_done = _get_or_offline(_daily_brief, "fixed_trim_done")' in seg
    assert 'if isinstance(_ft_done, str) and _ft_done:' in seg
    assert 'st.caption("✂️ " + _ft_done)' in seg
    # plain text: no HTML on the caption
    cap_at = seg.index('st.caption("✂️ " + _ft_done)')
    assert "unsafe_allow_html" not in seg[cap_at:cap_at + 200]
    # the only render of the risk-off done LINE is the Act Today caption, so the new caption
    # sits in exactly one place too
    assert _APP_SRC.count('_get_or_offline(_daily_brief, "fixed_trim_done")') == 1
    assert _APP_SRC.count('_get_or_offline(_daily_brief, "risk_off_done")') == 1


def test_schema_version_is_78_and_keeps_this_row_as_was_76():
    # FixedPct C2 bumped 77 -> 78 and put its own reason first (A4 C3b-1 is the "was 77:" link);
    # this row's is the "was 76:" link.
    line = _schema_line()
    # 79 -> 80 by A6 C2: its reason is first, SellSignalEitherOr's is now the "was 79:" link
    assert line.strip().startswith("_SYNTH_SCHEMA_VER = 93  # bumped: D1 C6 (D2), ") and "; was 92: WatchlistHeldSetIgnoresBroker A1: " in line.strip() and "; was 91: B-W1 (DeRiskUnreadYourself and CheckBeforeActingEngineLines), " in line.strip()
    assert "; was 90: DisputeGraceRepeats (S2b day 2), " in line
    assert "; was 79: SellSignalEitherOr: " in line
    assert "; was 78: FixedPct C2, fixed trims count sales since the last high" in line
    assert "; was 77: A4 C3b-1: " in line
    assert "; was 76: FixedPctTrimRepeatsAfterLog C1: " in line
    reason = line.split("; was 76: ")[1].split("; was 75:")[0]
    assert ";" not in reason                                      # one reason, no inner semicolon
    assert "fixed_trim_done / fixed_trim_hold_items / fixed_trim_done_tickers" in reason
    assert "; was 75: A4 C2: " in line                            # the old text is kept after it


def test_the_sale_window_memo_term_already_signs_the_netting_input():
    # fixed_trim_session reads the SAME sold map as the risk-off settle, so no new memo term
    i = _APP_SRC.index("_synth_sig = (")
    j = _APP_SRC.index('_synth_cache = st.session_state.get("_home_synth_cache")', i)
    seg = _APP_SRC[i:j]
    assert "_SYNTH_SCHEMA_VER," in seg
    assert "risk_off_session.memo_term(_brief_trades, _sig_now.date())" in seg


def test_user_guide_states_the_fixed_trim_netting_and_quotes_the_real_line():
    assert ("The deterioration trim and the stop profit-lock trim work the same way "
            "(since 2026-12-22): after you log a sale, each shows only what is left of "
            "today's trim; once today's sales cover it, the deterioration card goes and a "
            "\"✂️ Deterioration trim: no further trim on X today: …\" line says why, and the "
            "profit-lock card keeps only its stop raise (on a later session each counts the "
            "sales you logged since the name's last high, since 2026-12-22: ") in _APP_SRC
    # FixedPct C2: the sentence names the re-arm size from the constant, never a literal
    assert "a buy of {MATERIAL_ADD_RESET_THRESHOLD}% or more of the position re-arms it" in _APP_SRC
    assert "on a later session each sizes a fresh trim of what you then hold" not in _APP_SRC
    # Opus C1b round: holding a trim across sessions is risk-off only (C2) until FixedPct C2, so
    # the cross-session sentence after this one must name the risk-off trim.
    assert "On later sessions (since 2026-12-22) a risk-off trim you finished" in _APP_SRC
    assert "On later sessions (since 2026-12-22) a trim you finished" not in _APP_SRC
    # the line the guide quotes is the one the code produces
    txt = fts.done_text([{"kind": fts.KIND_DETERIORATION, "ticker": "X", "sold": 1.0,
                          "pct": 25.0}])
    assert txt.startswith("Deterioration trim: no further trim on X today: ")
    # and the guide sentence sits beside the risk-off "no further trim" one
    a = _APP_SRC.index("Risk-off de-risk: no further trim on X today:")
    b = _APP_SRC.index("The deterioration trim and the stop profit-lock trim work the same way")
    assert 0 < b - a < 1500


def test_no_new_dynamic_html_or_offline_collapse_in_the_c1b_edits():
    seg = _fn_src("_publish_brief_coord_caches")
    assert not re.search(r"\.get\([^)]*\)\s+or\s+(\[\]|\{\})", seg)


def test_analysis_done_banner_takes_the_trim_icon_for_a_fixed_trim_entry():
    i = _APP_SRC.index("elif _under_reduce and risk_off_session.done_directive(_rc):")
    seg = _APP_SRC[i:i + 900]
    assert 'risk_off_session.FIXED_TRIM_HOLD_KIND' in seg
    assert '"✂️ "' in seg and '"🛡️ "' in seg
    assert "st.info(_rc_icon + risk_off_session.done_directive(_rc)" in seg

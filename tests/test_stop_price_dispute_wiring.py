"""XcheckStraddleStop (S2b): app.py wiring pins.  app.py is never imported; it is read as text,
and as an AST through `tests._ast_cache.parse_file_cached` (never `ast.parse`)."""
import ast
import pathlib
import re
import sys

import pytest

from stock_analyzer import conditional_exit
from stock_analyzer import stop_price_dispute as spd
from tests._ast_cache import parse_file_cached

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP_PATH = _ROOT / "app.py"
_APP = _APP_PATH.read_text(encoding="utf-8")

_DISPUTE_CALL = "_stop_disputes = stop_price_dispute.disputed_stops("


def _idx(needle, start=0):
    i = _APP.find(needle, start)
    assert i >= 0, needle
    return i


def test_the_dispute_read_sits_after_the_portfolio_build_and_before_the_memo_signature():
    build = _idx("port_df = build_portfolio_df(holdings, held_data, manual_stops=_manual_stops,")
    call = _idx(_DISPUTE_CALL, build)
    sig = _idx("_synth_sig = (", build)
    assert build < call < sig
    assert _APP.count(_DISPUTE_CALL) == 1


def test_the_banner_render_follows_the_dispute_read():
    call = _idx(_DISPUTE_CALL)
    assert _idx("with _alert_ph_xcheck.container():") > call
    assert _APP.count("with _alert_ph_xcheck.container():") == 1


def test_the_history_write_was_not_moved():
    write = _idx("db.save_price_xcheck_history_batch(_xc_rows,")
    assert write < _idx("# Merge live prices into held_data")
    assert write < _idx("with _alert_ph_xcheck.container():")


def test_the_history_write_columns_are_unchanged():
    tree = parse_file_cached(_APP_PATH)
    found = []
    for n in ast.walk(tree):
        if (isinstance(n, ast.Assign) and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "_xc_rows"
                and isinstance(n.value, ast.ListComp) and isinstance(n.value.elt, ast.Dict)):
            found.append({k.value for k in n.value.elt.keys if isinstance(k, ast.Constant)})
    # ESDP O4 F10 adds the two prior closes and the measurement stamp (tests/test_xcheck_history_write.py)
    assert found == [{"ticker", "check_date", "primary_source", "validator_source",
                      "prev_gap_pct", "live_gap_pct", "ok", "primary_pc", "other_pc", "measured_at"}]


def test_the_banner_tail_passes_the_stop_lines():
    assert "stop_lines=stop_price_dispute.banner_lines(_stop_disputes)" in _APP


def test_the_memo_signature_carries_the_disputes_after_the_sell_signal_term():
    seg_start = _idx("_synth_sig = (")
    sell = _idx("sell_signal_trim.memo_term(", seg_start)
    mine = _idx("stop_price_dispute.memo_term(_stop_disputes),", seg_start)
    assert sell < mine


def test_both_brief_builds_pass_the_disputes():
    calls = [m.start() for m in re.finditer(r"build_daily_briefing\(", _APP)]
    assert len(calls) == 2
    n = len(re.findall(r"stop_disputes\s+= _stop_disputes,", _APP))
    assert n == 2


def test_the_schema_line_is_bumped_with_the_reason_and_the_old_chain():
    line = next(ln for ln in _APP.splitlines()
                if ln.strip().startswith("_SYNTH_SCHEMA_VER = "))
    # 88 -> 89 by CondClauseNotRebased (B-F): this commit's reason is kept as "was 88"
    assert "; was 88: XcheckStraddleStop (S2b), " in line
    assert "; was 87: FallingNameEnterNow D1 C3+C4, " in line
    reason = line.split("; was 88: ", 1)[1].split("; was 87: ", 1)[0]
    assert ";" not in reason


def test_the_stop_card_live_caption_branch_has_no_catch_all():
    start = _idx('if _sb_state == "active"')
    end = _idx("_act_cols = st.columns([2, 3, 5])", start)
    block = _APP[start:end]
    assert 'elif _sb_state == "unavailable":' in block
    # a "disputed" card matches neither branch: no live caption draws under it
    assert not re.search(r"\n {20}else:", block)


def test_the_dispute_read_reuses_the_one_stamped_measurement():
    assert _APP.count("_xc_stamped = (_cached_price_xcheck_stamped(_xc_key)") == 1
    i = _idx(_DISPUTE_CALL)
    assert "_xc_stamped, port_df, now_et=_sig_now" in _APP[i:i + 200]
    # `_xc` (the banner's rows) derives from the same object, before the dispute read
    assert _idx('_xc = ((_xc_stamped["rows"]') < i


def test_the_module_import_is_present():
    assert "from stock_analyzer import stop_price_dispute" in _APP


def test_the_conditional_exit_key_is_the_modules():
    assert conditional_exit._DISPUTE_KEY == spd.RECORD_KEY


def test_the_module_is_a_gate_file():
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/stop_price_dispute.py" in p._GATE_FILES


def test_the_user_guide_states_the_dispute_paragraph():
    assert "**When the two price sources disagree around a stop**" in _APP
    assert ("for a holding whose stop sits between the two prices during market hours, it "
            "instead states 🔴 Act Today's stop call") in _APP

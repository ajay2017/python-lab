"""DisputeGraceRepeats: app.py wiring pins.  app.py is never imported; it is read as text and as an
AST through `tests._ast_cache.parse_file_cached` (never `ast.parse`)."""
import ast
import pathlib
import re
import sys

import pytest

from stock_analyzer import data_maintenance
from stock_analyzer import stop_dispute_repeat as sdr
from stock_analyzer import stop_price_dispute as spd
from tests._ast_cache import parse_file_cached, source_segment

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP_PATH = _ROOT / "app.py"
_APP = _APP_PATH.read_text(encoding="utf-8")

_DISPUTE_CALL = "_stop_disputes = stop_price_dispute.disputed_stops("


def _idx(needle, start=0):
    i = _APP.find(needle, start)
    assert i >= 0, needle
    return i


def test_the_wiring_order():
    call = _idx(_DISPUTE_CALL)
    write_rows = _idx("stop_dispute_repeat.write_rows(_stop_disputes", call)
    save = _idx("db.save_stop_dispute_closes(", write_rows)
    lookup = _idx("stop_dispute_repeat.lookup_args(", save)
    annotate = _idx("_stop_disputes = stop_dispute_repeat.annotate(", lookup)
    banner = _idx("with _alert_ph_xcheck.container():", annotate)
    sig = _idx("_synth_sig = (", banner)
    assert call < write_rows < save < lookup < annotate < banner < sig
    assert _APP.count("db.save_stop_dispute_closes(") == 1
    assert _APP.count("_stop_disputes = stop_dispute_repeat.annotate(") == 1


def test_write_rows_reads_the_raw_dispute_before_annotate_reassigns_it():
    call = _idx(_DISPUTE_CALL)
    seg = _APP[call:_idx("_stop_disputes = stop_dispute_repeat.annotate(", call)]
    assert "stop_dispute_repeat.write_rows(_stop_disputes, now_et=_sig_now)" in seg
    assert "stop_dispute_repeat.lookup_args(_stop_disputes, now_et=_sig_now)" in seg
    assert "stop_dispute_repeat.today_args(_stop_disputes, now_et=_sig_now)" in seg
    assert "_stop_disputes =" not in seg.split("write_rows", 1)[1]


def test_the_save_result_is_checked_against_the_rows_sent():
    seg = _APP[_idx("db.save_stop_dispute_closes(") - 120:_idx("db.save_stop_dispute_closes(") + 260]
    assert "stop_dispute_repeat.save_ok(db.save_stop_dispute_closes(_sdr_new), len(_sdr_new))" in seg


def test_the_session_set_is_assigned_only_inside_the_save_ok_branch():
    tree = parse_file_cached(_APP_PATH)
    found = 0
    for n in ast.walk(tree):
        if not isinstance(n, ast.Assign):
            continue
        for t in n.targets:
            if (isinstance(t, ast.Subscript) and isinstance(t.value, ast.Attribute)
                    and t.value.attr == "session_state"):
                seg = source_segment(_APP, t.slice) or ""
                if "stop_dispute_repeat.SESSION_KEY" in seg:
                    found += 1
    assert found == 1
    i = _idx("st.session_state[stop_dispute_repeat.SESSION_KEY] =")
    head = _APP[:i]
    guard = head.rfind("stop_dispute_repeat.save_ok(")
    assert guard > head.rfind("_sdr_new = ")
    assert "\n    if _sdr_new and stop_dispute_repeat.save_ok(" in _APP


def test_recorded_unions_the_session_set_with_the_todays_db_read():
    i = _idx("_stop_disputes = stop_dispute_repeat.annotate(")
    seg = _APP[i:i + 420]
    assert "recorded=stop_dispute_repeat.recorded_tickers(_sdr_rows, _sdr_done, _sdr_today)" in seg
    # the FOUND lookup and the today read are two separate calls
    assert _APP.count("_stop_dispute_prior(*") == 2


def test_the_prior_read_is_cached_on_success_only_and_raises_on_none():
    tree = parse_file_cached(_APP_PATH)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
              and n.name == "_stop_dispute_prior_ok")
    deco = " ".join(source_segment(_APP, d) or "" for d in fn.decorator_list)
    assert "st.cache_data" in deco
    assert any(isinstance(n, ast.Raise) for n in ast.walk(fn))
    assert "db.load_stop_dispute_prior_or_none(" in (source_segment(_APP, fn) or "")
    wrapper = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                   and n.name == "_stop_dispute_prior")
    assert any(isinstance(n, ast.Return) and isinstance(n.value, ast.Constant)
               and n.value.value is None for n in ast.walk(wrapper))


def test_no_sdr_name_is_reused_and_nothing_decides_in_app():
    names = set(re.findall(r"\b_sdr_\w+", _APP))
    assert names == {"_sdr_rows", "_sdr_done", "_sdr_new", "_sdr_args", "_sdr_prior",
                     "_sdr_today_args", "_sdr_today"}
    i = _idx(_DISPUTE_CALL)
    seg = _APP[i:_idx("with _alert_ph_xcheck.container():", i)]
    assert "unsafe_allow_html" not in seg
    assert not re.search(r"\.get\([^)]*\)\s+or\b", seg)


def test_the_repeat_key_and_the_view_import():
    assert spd.REPEAT_KEY == "repeat"
    view = (_ROOT / "stock_analyzer" / "act_today_view.py").read_text(encoding="utf-8")
    assert "REPEAT_KEY as STOP_DISPUTE_REPEAT_KEY" in view


def test_the_module_import_is_present():
    assert re.search(r"^from stock_analyzer import stop_dispute_repeat\b", _APP, re.M)


def test_the_module_is_a_gate_file():
    sys.path.insert(0, str(_ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/stop_dispute_repeat.py" in p._GATE_FILES


def test_the_table_is_protected_and_not_an_orphan_cache_table():
    assert "stop_dispute_closes" in data_maintenance._PROTECTED_TABLES
    assert "stop_dispute_closes" not in data_maintenance._ORPHAN_CACHE_TABLES
    with pytest.raises(ValueError):
        data_maintenance.would_delete_from("stop_dispute_closes")


def test_the_session_key_is_not_a_coordination_cache():
    # a write-side dedupe set: not in the freshness registry, not a sentinel key
    reg = (_ROOT / "stock_analyzer" / "coord_freshness.py").read_text(encoding="utf-8")
    cur = (_ROOT / "stock_analyzer" / "home_currency.py").read_text(encoding="utf-8")
    assert sdr.SESSION_KEY not in reg and sdr.SESSION_KEY not in cur


def test_the_schema_line_is_bumped_with_the_reason_and_the_old_chain():
    line = next(ln for ln in _APP.splitlines() if ln.strip().startswith("_SYNTH_SCHEMA_VER = "))
    assert line.strip().startswith("_SYNTH_SCHEMA_VER = 93  # bumped: D1 C6 (D2), ") and "; was 92: WatchlistHeldSetIgnoresBroker A1: " in line.strip() and "; was 91: B-W1 (DeRiskUnreadYourself and CheckBeforeActingEngineLines), " in line.strip()
    assert "; was 90: DisputeGraceRepeats (S2b day 2), " in line
    assert "; was 89: " in line
    reason = line.split("; was 90: DisputeGraceRepeats (S2b day 2), ", 1)[1].split("; was 89: ", 1)[0]
    assert ";" not in reason
    assert "; was 88: XcheckStraddleStop (S2b), " in line


def test_the_user_guide_states_the_second_close_rule():
    assert "**If they disagree on the last close two sessions running**" in _APP
    assert "the close the stop rule checks (the Yahoo Finance price history behind every " \
           "automatic stop) decides the second one" in _APP

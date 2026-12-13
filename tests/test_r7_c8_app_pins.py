"""R7 C8: source pins for the app.py wiring (no test imports app.py)."""
import pathlib
import re

_SRC = (pathlib.Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")


def _between(start: str, end: str) -> str:
    i = _SRC.index(start)
    return _SRC[i:_SRC.index(end, i)]


def test_split_apply_checks_the_save_trade_return():
    blk = _between('"action":       "SPLIT",', "# Invalidate caches so portfolio rebuilds")
    assert "_sp_row_saved = bool(db.save_trade(_sp_rec))" in blk
    assert "if _sp_row_saved:" in blk and "_split_row_notice.apply_flash(" in blk
    assert 'st.session_state["_split_row_unsaved"] = _sp_unsaved' in blk
    for k in ('"split_date": _sp["split_date"]', '"ratio_str":', '"record":     _sp_rec'):
        assert k in blk


def test_unsaved_split_notice_is_rendered_in_alert_ph_split():
    blk = _between("with _alert_ph_split.container():", "if _pending_splits:\n            _home_notice")
    assert '_render_split_flash("_split_apply_flash")' in blk
    assert 'st.session_state.get("_split_row_unsaved")' in blk
    assert "_split_row_notice.still_missing(" in blk
    assert "_split_row_notice.notice(" in blk
    assert '_home_notice("split", _sp_nt["level"])' in blk
    assert "_young_holding_stop.md_dollars(_sp_nt[\"text\"])" in blk
    assert "db.save_trade(_sp_ue[\"record\"])" in blk
    assert "_reload_trades_after_write()" in blk
    # a cleared entry is dropped, never left to re-render
    assert "_sp_unsaved_all.pop(_sp_ut, None)" in blk


def test_four_realized_pnl_loops_reload_the_trades_frame():
    n_loops = len(re.findall(r"db\.update_trade_realized_pnl\(", _SRC))
    assert n_loops == 4
    # site 1: delete confirm; site 2: Apply rebuild
    d = _between("if db.update_trade_realized_pnl(\n                                                _tid",
                 'st.session_state["_tj_rebuild_warning"] = _tj_notes')
    assert "_reload_trades_after_write()" in d
    assert d.index("_reload_trades_after_write()") < d.index('st.session_state.pop("_tj_drift_checked"')
    # the stale pre-correction frame is not assigned after the reload in the success branch
    ok_branch = d[:d.index("else:\n                                        _tj_notes.append")]
    assert "st.session_state.trades_df = fresh_trades" not in ok_branch
    a = _between("_applied = 0", '"_tj_rebuild_result"] = {\n                                        "level": "success"')
    assert "_reload_trades_after_write()" in a
    assert "st.session_state.trades_df = fresh2" not in a
    assert a.index("_reload_trades_after_write()") < a.index('pop("_tj_drift_checked"')
    # sites 3 and 4: the two statement imports
    csv = _between("_bi_n_corrected += 1", "if _bi_warn is None:")
    assert "_reload_trades_after_write()" in csv
    rh = _between("_ss_n_corrected += 1", "if _ss_warn is None:")
    assert "_reload_trades_after_write()" in rh


def test_delete_confirmation_carries_the_nightly_repair_note_singular_and_plural():
    flat = re.sub(r'"\s*(?:\+\s*\()?\s*"', "", _SRC)
    tail = ("the nightly repair adds late trades but never removes deleted ones.")
    assert ("Daily account figures already saved for days this trade was in the journal "
            "keep it; " + tail) in flat
    assert ("Daily account figures already saved for days these trades were in the journal "
            "keep them; " + tail) in flat
    assert 'if _pn > 1 else' in _SRC


def test_split_row_record_is_stamped_and_keyed_at_apply():
    blk = _between("_sp_rec = {", "_sp_row_saved, _split_err = False, None")
    assert '"traded_at": _now_et().isoformat(),' in blk
    assert '"idempotency_key": str(uuid.uuid4()),' in blk
    assert '"fill_time_typed": False,' in blk
    # the retry re-saves the stored record unchanged
    retry = _between('db.save_trade(_sp_ue["record"])', "st.rerun()")
    assert "_sp_rec" not in retry and "uuid" not in retry and "traded_at" not in retry


def test_apply_reload_is_outside_the_save_try_and_failures_drop_the_budget_cache():
    blk = _between("_sp_row_saved, _split_err = False, None", "# Invalidate caches so portfolio rebuilds")
    assert blk.index("except Exception as _split_err_e:") < blk.index("_reload_trades_after_write()")
    assert 'st.session_state.pop("_budget_trades_cache", None)' in blk
    assert blk.index('pop("_budget_trades_cache"') < blk.index("if _sp_row_saved:")
    seg = _between("else:\n                        st.session_state.pop(\"_budget_trades_cache\", None)",
                   "st.rerun()")
    assert "retry_failed_flash" in seg


def test_duplicate_check_except_sets_check_error():
    blk = _between("_dup_check = trade_confirm.find_duplicate_entries(",
                   'if action == "SELL":\n                        st.session_state["_tj_pending_sell"]')
    assert "except Exception:" in blk
    assert "_dup_check = trade_confirm.check_error()" in blk
    assert "_dup_check = None" not in blk


def test_rebuild_preview_requires_a_tick_before_apply():
    assert "_split_row_notice.preview_split_warnings(" in _SRC
    blk = _between("_rb_split_w = _rb_prev.get(\"split_warns\", [])", "if _rb_apply:")
    assert 'st.checkbox(' in blk
    assert 'key="_tj_rebuild_split_ack"' in blk
    assert "or not _rb_split_ack" in blk
    assert blk.index("st.checkbox(") < blk.index('"✅ Apply rebuild"')
    # a new preview starts with the tick cleared
    assert 'st.session_state.pop("_tj_rebuild_split_ack", None)' in _SRC

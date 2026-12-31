"""RiskAdvisorElevatedVsRoom C3 (lane A, app.py wiring; spec docs/plans/risk-advisor-elevated-vs-room.md
"BUILD SPEC" section 3 "C3 app.py" and section 6 "(C3) app.py wiring strings").

No test imports app.py: these are source scans, each pinning both ends of a wiring (the call into the
lane B module AND the render that shows its text), so a half-wired site fails here. The decisions
themselves (bands, wording, withholds) are unit-tested in tests/test_sector_no_trim.py,
tests/test_concentration_band.py and tests/test_sector_trigger_text.py."""
import pathlib
import re

import pytest

_APP = pathlib.Path(__file__).resolve().parent.parent / "app.py"
_SRC = _APP.read_text(encoding="utf-8")


def _between(start: str, end: str, frm: int = 0) -> str:
    i = _SRC.index(start, frm)
    return _SRC[i:_SRC.index(end, i + len(start))]


# ── imports ──────────────────────────────────────────────────────────────────

def test_the_two_lane_b_modules_are_imported():
    assert re.search(r"^from stock_analyzer import sector_no_trim\b", _SRC, re.M)
    assert re.search(r"^from stock_analyzer import concentration_band\b", _SRC, re.M)
    assert re.search(r"^\s+SECTOR_TRIM_TRIGGER,\s*$", _SRC, re.M)


# ── 🔗 Risk Analysis loop ────────────────────────────────────────────────────

_LOOP = "for _rec_i, _rec in enumerate(_sorted_recs):"


def test_risk_analysis_reads_the_no_trim_line_once_per_card():
    loop = _SRC.index(_LOOP)
    reset = _SRC.index("_ra_sec = None", loop)
    snt = _SRC.index("_ra_snt = sector_no_trim.card_line(_rec, _ra_read, _ra_unpriced)", loop)
    assert reset < snt < _SRC.index("if _tier == STEADY:", loop)
    seg = " ".join(_SRC[snt:snt + 260].split())
    assert 'if ( _rtype == "sector_concentration" and sector_no_trim.is_no_trim(_rec)) else None' in seg


def test_risk_analysis_steady_branch_renders_the_ok_card_from_the_line():
    loop = _SRC.index(_LOOP)
    steady = _SRC.index("if _tier == STEADY:", loop)
    end = _SRC.index("# ── Act Now / Watch action cards", steady)
    seg = _SRC[steady:end]
    assert "if _ra_snt is not None:" in seg
    assert "stale_withhold.risk_sector_title(_rec.get('sector'))" in seg
    assert "f\"✅  {_rec['title']}\"" in seg
    assert 'st.caption(_ra_snt["text"])' in seg
    assert '_render_stale_refresh("ra_sec_ok_unread")' in seg
    assert 'if _ra_snt["refresh"] and not _ra_refresh_drawn:' in seg
    # the OK card leaves through its own `continue`, before the generic steady caption
    assert seg.index("_ra_snt[\"text\"]") < seg.index("continue") < seg.index("steady_card_caption")


def test_risk_analysis_watch_branch_takes_the_line_and_skips_the_pre_trade_captions():
    loop = _SRC.index(_LOOP)
    assert re.search(r'_ra_sec = \(_ra_snt if _ra_snt is not None\s+'
                     r'else stale_withhold\.risk_sector_card\(_ra_read, _rec\.get\("sector"\)\)\)',
                     _SRC[loop:])
    assert 'if not _ra_sec["withheld"] and _ra_snt is None:' in _SRC[loop:]
    el = _SRC.index('elif _rtype == "sector_concentration" and _ra_sec is not None and '
                    '(_ra_sec["withheld"] or _ra_snt is not None):', loop)
    seg = _SRC[el:_SRC.index("\n                        else:\n", el)]
    assert "{_safe_html(_ra_sec['text'])}</span></div>" in seg
    assert '_render_stale_refresh("ra_sec_unread")' in seg


# ── 📡 Signals ───────────────────────────────────────────────────────────────

def test_signals_sector_card_sizes_nothing_and_lists_no_weakest_names():
    card = _between("_sec_state = _sector_trigger_text.card_state(rec, _sec_risk_recs)",
                    'elif rec["type"] == "PAIR_RISK":')
    assert "show_size" not in card
    assert "size_label" not in card and "size_value" not in card
    assert "Weakest names" not in card and "weakest_tickers" not in card
    assert 'elif _sec_state["pointer"]:' not in card
    assert 'if _sec_state["pointer"]:' in card
    assert "st.caption(_sec_state[\"pointer\"])" in card
    assert "Weakest names in this sector" not in _SRC


# ── 📒 Trade Journal ─────────────────────────────────────────────────────────

def test_journal_concentration_check_uses_the_journal_lines():
    start = _SRC.index("_pb_cc = assess_add_concentration(")
    seg = _SRC[start:_SRC.index("elif _pb_cc_pdf is None:", start)]
    assert re.search(r"_pb_j = sector_no_trim\.journal_lines\(\s*_pb_cc, _pb_ticker, _pb_cc_sector, _pb_cc_pdf\)", seg)
    assert ('_pb_cc_msgs = [x for x in (_pb_j["name"], _pb_cap_msg, _pb_j["sector"]) if x]') in seg
    assert '_pb_cc["capital_breach"]' in seg                     # the net-capital line is kept
    assert "net-capital cap" in seg
    assert '"\\n\\nNot blocked (this is a record of a real trade)."' in seg
    for gone in ('_pb_cc["sector_elevated"]', "approaching the", "(warn {SECTOR_ELEVATED",
                 "above the {SECTOR_CEILING:.0f}% sector cap", "single-name ceiling {SINGLE_NAME_CEILING",
                 "concentrated position amplifies", "knowingly accept", "trim ~**"):
        assert gone not in seg, gone


# ── 🏆 Health ────────────────────────────────────────────────────────────────

def test_health_gauge_notes_state_the_grade_sells_or_holds_nothing():
    seg = _between("_ph_gauge_notes = {", "_ph_gauge_note = _ph_gauge_notes.get(")
    assert '"B": "Solid foundation. The lowest-scoring dimensions are listed below.",' in seg
    assert '"C": "Structural gaps present. The grade itself sells or holds nothing.",' in seg
    assert ('"D": "Significant concerns across multiple dimensions. The grade itself sells or holds '
            'nothing.",') in seg
    assert '"F": "Construction is weak across most dimensions. The grade itself sells or holds nothing.",' in seg
    for gone in ("Address the priority dimensions", "before adding new positions",
                 "prioritise the improvements", "needs immediate attention"):
        assert gone not in seg, gone


def test_health_concentration_note_states_the_trim_levels_from_constants():
    seg = _between('"concentration": (', '"sector_balance": (')
    # implicit concatenation across lines: strip the joins, then the sentence reads whole
    flat = re.sub(r'"\s*\n\s*f?"', "", seg)
    assert ("The score sells or holds nothing: at the caps new buys are held, and 🏠 Act Today "
            "trims a name above {SINGLE_NAME_TRIM_TRIGGER:.0f}% and your largest sector from "
            "{SECTOR_TRIM_TRIGGER:.0f}%.") in flat
    assert 'f" The score sells' in seg                                 # an f-string, so the numbers come from constants


def test_health_context_reads_the_raw_sector_text_and_the_action_is_escaped():
    assert "{_ph_d.get('sector_raw_text', '—')}%" in _SRC
    assert "_ph_d.get('max_sector_wt'" not in _SRC
    assert "{_safe_html(_ph_imp['action'])}" in _SRC
    assert "{_ph_imp['action']}" not in _SRC


# ── 📈 Analysis ──────────────────────────────────────────────────────────────

def test_analysis_sector_tile_prints_the_floored_raw_share():
    assert 'f"{concentration_band.pct_text(_gc_sw)}% in sector" if _gc_sw is not None' in _SRC
    assert '{_gc_sw:.1f}% in sector' not in _SRC


# ── Recs-outcomes readout ────────────────────────────────────────────────────

def test_readout_label_regime_caption_and_schedule_anchor():
    assert ('"sector_concentration":      "Act Today Sector Trim (largest sector at or above the '
            'trim trigger)",') in _SRC
    assert "Sector Concentration (worst sector over threshold)" not in _SRC
    start = _SRC.index("for _rt, _label in _ro_type_labels.items():")
    seg = _SRC[start:_SRC.index("_ro_sched = rec_events_readout.schedule_disclosure", start)]
    assert "_rt_regime = rec_events_readout.regime_caption(_rt, _ro_rows)" in seg
    assert 'st.caption(f"ℹ️ {_rt_regime}")' in seg
    assert seg.index("_rt_retired") < seg.index("_rt_regime") < seg.index('for _arm in ("acted", "skipped"):')
    # the schedule anchor is the earliest row ever recorded, not the earliest in-regime row
    assert "_ro_min_fired = rec_events_readout.earliest_fired_date(_ro_rows)" in seg
    assert "earliest_fired_date(_ro_collapsed)" not in _SRC


# ── Brief memo version ───────────────────────────────────────────────────────

def test_synth_schema_is_bumped_for_the_advisor_sector_rec_change():
    m = re.search(r"_SYNTH_SCHEMA_VER = (\d+)  # bumped: [^;]*; was 92: [^;]*; was 91: [^;]*; was 90: [^;]*; was 89: [^;]*; was 88: [^;]*; was 87: [^;]*; was 86: [^;]*; was 85: [^;]*; was 84: [^;]*; was 83: [^;]*; was 82: [^;]*; was 81: ([^;]*); was 80: A6 C2, ", _SRC)
    assert m and int(m.group(1)) == 93   # 92 -> 93 by D1 C6 (D2); 91 -> 92 by WatchlistHeldSetIgnoresBroker A1; 90 -> 91 by B-W1, 89 -> 90 by DisputeGraceRepeats (S2b day 2), 88 -> 89 by CondClauseNotRebased (B-F), 87 -> 88 by XcheckStraddleStop (S2b), 81 -> 82 by XcheckGrowTodaySize C3b, 82 -> 83 by WatchlistFitBlockHedge + GroupCapUnnamedBehindHold C3, 83 -> 84 by BreachBuildMarginSplit (S2a), 84 -> 85 by MacroTrimRepeatsAfterLog (S3), 85 -> 86 by WithheldCompositeSellUnchecked (S1), 86 -> 87 by FallingNameEnterNow D1 C3+C4: this entry is now "was 81:"
    assert "RiskAdvisorElevatedVsRoom" in m.group(2)


# ── User Guide ───────────────────────────────────────────────────────────────

def _guide() -> str:
    i = _SRC.index("When your largest sector reaches the **38% sector trim trigger**")
    return _SRC[i:_SRC.index('"""', i)]


def test_user_guide_states_the_sector_trim_trigger_and_the_no_trim_band():
    g = _guide()
    assert ("raises a **Sector Trim Trigger Reached** card in **🔴 Act Today** — and, rather than a "
            'bare "trim your sector" nudge') in g
    assert "brings the sector back to 25% of what stays invested **even if you keep the proceeds as cash**" in g
    assert "the trim above already brings the sector to 25% of what stays invested if you keep the cash" in g
    assert "**Between 35% and 38% there is no sector trim.**" in g
    assert 'shows a "Buys Held, No Trim" card for your largest sector; under 35% it shows a "No Sector Trim" card.' in g
    assert ("Any size 🏠 Grow Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email gives a stock keeps its sector at or under 35% at the "
            "price it was sized at. After the trim to 25%, Grow Today's room for that sector reopens up "
            "to 35%.") in g
    for gone in ("hard cap**", "25% warn", "Hard Cap Breach", "under the warn line",
                 "sector already elevated", "approaching"):
        assert gone not in g, gone


def test_user_guide_other_sector_sentences():
    assert ("(the 35% sector cap with its 38% trim trigger, 15% single name) still run" in _SRC)
    assert "The sector trim card (an Act Today card) says when its sector holds a name with no score yet" in _SRC
    assert "25% sector warning" not in _SRC
    assert ("No sector is trimmed below 38%: at or above the 35% cap new buys in it are held, and 🏠 "
            "Act Today trims your largest sector back to 25% of what stays invested only from 38%.") in _SRC
    assert ("a card for each sector above 20% of your holdings stating the sector cap's decision (no "
            "trim below 38%, new buys held from 35%), add-for-diversification recommendations") in _SRC
    assert "sector reduce/rebalance" not in _SRC
    assert ("The score sells or holds nothing: the caps hold buys at 15% / 35%, and 🏠 Act Today trims a "
            "name above 18% and your largest sector from 38%") in _SRC
    assert "a C or below marks a structural gap. The grade itself sells or holds nothing." in _SRC
    assert "worth acting on at your next rebalance" not in _SRC


# ── the antipattern rule: no new comparison against a constant in app.py ─────

def test_no_new_sector_band_comparison_in_app():
    # the decision lives in concentration_band / sector_no_trim; app.py only prints their text
    for bad in ("SECTOR_TRIM_TRIGGER <", "SECTOR_TRIM_TRIGGER >", ">= SECTOR_TRIM_TRIGGER",
                "< SECTOR_TRIM_TRIGGER", "> SECTOR_TRIM_TRIGGER", "<= SECTOR_TRIM_TRIGGER"):
        assert bad not in _SRC, bad

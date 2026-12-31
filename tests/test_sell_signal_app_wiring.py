"""SellSignalEitherOr phase B: app.py wiring pins, source / AST level (no test imports app.py).

Both ends are pinned: the producer key in `stock_analyzer/daily_briefing.py` and the consumer
read in `app.py`, for the three Brief keys the Sell-signal trim adds (`sell_signal_done`,
`sell_signal_subshare`, `sell_signal_view_states`); the memo schema 79 and the memo term; the
Playbook relay; the log button's share count; the User Guide's constant-built figures.
The engine is tests/test_sell_signal_trim.py; the Brief and Playbook wiring are
tests/test_sell_signal_wiring.py and tests/test_sell_signal_playbook.py."""
import ast
import re
from pathlib import Path

from stock_analyzer import sell_signal_trim as sst

_ROOT = Path(__file__).resolve().parents[1]
_APP = (_ROOT / "app.py").read_text(encoding="utf-8")
_BRIEF = (_ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")


def _tree(path):
    from tests._ast_cache import parse_file_cached
    return parse_file_cached(path)


def _dict_keys(tree):
    """Every string key of every dict literal in the tree."""
    keys = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Dict):
            keys.update(k.value for k in n.keys
                        if isinstance(k, ast.Constant) and isinstance(k.value, str))
    return keys


def _schema_line():
    return next(ln for ln in _APP.splitlines()
                if "_SYNTH_SCHEMA_VER = " in ln and "bumped:" in ln)


# -- both ends of the three Brief keys ---------------------------------------------------

def test_the_three_brief_keys_are_produced_by_the_briefing():
    produced = _dict_keys(_tree(_ROOT / "stock_analyzer" / "daily_briefing.py"))
    for key in ("sell_signal_done", "sell_signal_subshare", "sell_signal_view_states"):
        assert key in produced, key


def test_the_key_constants_match_the_producer_keys():
    assert sst.DONE_KEY == "sell_signal_done"
    assert sst.SUBSHARE_KEY == "sell_signal_subshare"


def test_act_today_captions_both_line_lists_with_the_scissors_prefix():
    i = _APP.index("for _ss_key in (sell_signal_trim.DONE_KEY, sell_signal_trim.SUBSHARE_KEY):")
    seg = _APP[i:i + 900]
    assert "_get_or_offline(_daily_brief, _ss_key)" in seg
    assert "isinstance(_ss_lines, list)" in seg
    assert "isinstance(_ss_line, str) and _ss_line" in seg
    assert 'st.caption("✂️ " + _ss_line)' in seg
    cap_at = seg.index('st.caption("✂️ " + _ss_line)')
    assert "unsafe_allow_html" not in seg[cap_at:cap_at + 120]       # plain text, no HTML
    # beside the fixed-trim done caption, and the one consumer of each key
    assert i > _APP.index('st.caption("✂️ " + _ft_done)')
    assert _APP.count("sell_signal_trim.DONE_KEY") == 1


def test_a_none_line_list_renders_nothing_new():
    # None (the Brief couldn't build the lines) is not a list: no caption, no fabricated all-clear
    i = _APP.index("for _ss_key in (sell_signal_trim.DONE_KEY")
    seg = _APP[i:i + 900]
    assert "_ss_lines if isinstance(_ss_lines, list) else []" in seg


def test_the_playbook_reads_the_view_states_from_the_verified_brief():
    i = _APP.index("_pb_read = _verified_act_today_read()")
    seg = _APP[i:i + 1500]
    assert '_pb_view_states = _get_or_offline(_pb_brief, "sell_signal_view_states")' in seg
    # A6 C8a: the cover map comes from `stale_withhold.playbook_card` over the same verified read
    assert "stale_withhold.playbook_card(" in seg
    # the states map is a dict or nothing: None / a non-dict reads no MAYBE tail, never a crash
    assert "isinstance(_pb_view_states, dict)" in seg
    assert "sell_signal_trim.playbook_relay(" in seg
    assert _APP.count('"sell_signal_view_states"') == 1


def test_the_playbook_passes_the_sell_signal_outcomes_into_the_relay():
    # fix round 1 B1: both ends. The producer key is in the briefing; the Playbook reads it from the
    # verified Brief (None-safe, like the view states) and hands the whole map to the relay.
    produced = _dict_keys(_tree(_ROOT / "stock_analyzer" / "daily_briefing.py"))
    assert "sell_signal_outcomes" in produced
    i = _APP.index("_pb_read = _verified_act_today_read()")
    seg = _APP[i:i + 2000]
    assert '_pb_outcomes = _get_or_offline(_pb_brief, "sell_signal_outcomes")' in seg
    j = seg.index("sell_signal_trim.playbook_relay(")
    call = seg[j:j + 400]
    assert "_pb_outcomes" in call
    assert _APP.count('"sell_signal_outcomes"') == 1


# -- the Playbook -------------------------------------------------------------------------

def test_the_playbook_relays_act_today_and_words_no_sale_of_its_own():
    assert '"ACT_TODAY":  "🏠",' in _APP
    assert '_pb_k3.metric("Sells on Act Today", _pb_exit,' in _APP
    assert '"Sold on Act Today"' not in _APP
    assert '"EXIT signals"' not in _APP
    assert ('_pb_exit     = sum(1 for r in _pb_relay.values()\n'
            '                        if r["kind"] in ("exit", "trim", "conditional"))') in _APP
    # the card text is the relay for an ACT_TODAY row, the row's own detail otherwise
    assert '_pb_detail = (_pb_relay[_pb["ticker"]]["text"]' in _APP
    # (A6 C8a: a withheld card's own text sits between the relay and the playbook's detail)
    assert 'if _pb["ticker"] in _pb_relay else' in _APP
    assert '_pbc["detail"] if _pbc["detail"] is not None else _pb["detail"]' in _APP


def test_the_playbook_broker_line_has_an_act_today_branch_without_a_size():
    i = _APP.index('_action == "ACT_TODAY"\n                        and _pb_relay.get(')
    seg = _APP[i:i + 1100]
    assert '.get("kind") in ("exit", "trim")' in seg
    assert "broker_qty_check.standing_line(" in seg
    assert 'has_size=(_action == "REDUCE")' in seg        # False for ACT_TODAY: no size of its own
    assert 'if _action in ("REDUCE", "ACT_TODAY") else' in seg


def test_the_catalyst_line_is_still_read_for_the_row_and_returns_nothing_for_act_today():
    from stock_analyzer import act_sell_mention as asm
    assert "act_sell_mention.catalyst_line(\n                    _pb[\"ticker\"], _action, _pbc[\"line_sells\"])" in _APP
    assert asm.catalyst_line("AAA", "ACT_TODAY", {"AAA": {"exit": False, "shares": 3}}) is None


# -- the memo signature --------------------------------------------------------------------

def test_the_schema_is_80_with_a6_c2_first_and_the_sell_signal_reason_linked():
    line = _schema_line()
    # 79 -> 80 by A6 C2: its reason is first, SellSignalEitherOr's is now the "was 79:" link
    assert line.strip().startswith("_SYNTH_SCHEMA_VER = 93  # bumped: D1 C6 (D2), ") and "; was 92: WatchlistHeldSetIgnoresBroker A1: " in line.strip() and "; was 91: B-W1 (DeRiskUnreadYourself and CheckBeforeActingEngineLines), " in line.strip()
    assert "; was 90: DisputeGraceRepeats (S2b day 2), " in line
    assert "; was 79: SellSignalEitherOr: " in line
    assert "; was 78: FixedPct C2, fixed trims count sales since the last high" in line
    reason = line.split("; was 79: ")[1].split("; was 78:")[0]
    assert ";" not in reason
    for key in ("sell_signal_done", "sell_signal_subshare", "sell_signal_view_states",
                "sell_signal_outcomes"):
        assert key in reason
    # fix round 2: the conditional leg folded onto a deterioration trim card is part of the bump
    assert "folds onto the deterioration trim" in reason


def test_the_memo_signature_carries_the_sell_signal_term():
    i = _APP.index("_synth_sig = (")
    j = _APP.index('_synth_cache = st.session_state.get("_home_synth_cache")', i)
    seg = _APP[i:j]
    assert "sell_signal_trim.memo_term(held_data, port_df)," in seg
    assert seg.index("fixed_trim_pace.memo_term(") < seg.index("sell_signal_trim.memo_term(")
    assert "from stock_analyzer import sell_signal_trim" in _APP


# -- the log button ------------------------------------------------------------------------

def test_the_log_button_takes_a_sell_signal_card_count_from_card_sale_shares():
    i = _APP.index('_db_mt_sh = int(_db_min_trim["trim_shares"]) if _db_min_trim else 0')
    seg = _APP[i:i + 700]
    assert "if _db_sell_kind == sell_signal_trim.KIND_TRIM:" in seg
    assert "_db_mt_sh = sell_signal_trim.card_sale_shares(_db_item) or 0" in seg
    assert "if _db_mt_sh >= 1:" in seg


def test_the_full_exit_log_has_its_own_reason_label():
    i = _APP.index("_db_sell_reason = (")
    seg = _APP[i:i + 400]
    assert '"Sell signal before earnings"' in seg and "sell_signal_trim.KIND_EXIT" in seg
    assert '"Stop breached" if _db_sell_kind == "stop_breach"' in seg
    from stock_analyzer import conditional_exit
    offer = conditional_exit.sell_log_offer(
        {"kind": "sell_signal_exit", "ticker": "AAA", "shares": 40})
    assert offer == {"shares": 40.0, "caption": None}


def test_the_challenge_exit_and_red_team_stay_deterioration_only():
    gates = []
    for n in ast.walk(_tree(_ROOT / "app.py")):
        if (isinstance(n, ast.Compare) and len(n.ops) == 1 and isinstance(n.ops[0], ast.In)
                and isinstance(n.comparators[0], ast.Tuple)):
            vals = tuple(e.value for e in n.comparators[0].elts if isinstance(e, ast.Constant))
            if "deterioration_exit" in vals and "deterioration_trim" in vals:
                gates.append(vals)
    assert len(gates) >= 2
    assert all(set(v) == {"deterioration_trim", "deterioration_exit"} for v in gates)


# -- the User Guide ------------------------------------------------------------------------

def test_the_guide_figures_come_from_the_constants_never_literals():
    tree = _tree(_ROOT / "app.py")
    chains = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "replace":
            keys, cur = [], n
            while (isinstance(cur, ast.Call) and isinstance(cur.func, ast.Attribute)
                   and cur.func.attr == "replace"):
                if cur.args and isinstance(cur.args[0], ast.Constant):
                    keys.append(cur.args[0].value)
                cur = cur.func.value
            if isinstance(cur, ast.Constant) and "{SELL_SIGNAL_TRIM_PCT}" in str(cur.value):
                chains.append((keys, cur.value))
    assert chains, "the Act Today bullet is not built from the constants"
    keys, text = chains[0]
    for k in ("{SELL_SIGNAL_TRIM_PCT}", "{EARNINGS_WEAK_TRIM_PCT}", "{EARNINGS_IMMINENT_DAYS}"):
        assert k in text and k in keys, k
    assert 'f"{SELL_SIGNAL_TRIM_PCT:g}"' in _APP
    assert 'f"{EARNINGS_WEAK_TRIM_PCT:g}"' in _APP
    assert "str(int(EARNINGS_IMMINENT_DAYS))" in _APP


def test_the_stale_guide_wording_is_gone():
    for stale in ("Reduce Aggressively", "Reduce or exit", "exit fully",
                  "a hard stop breach or a full Sell signal"):
        assert stale not in _APP, stale
    assert "📉 Sell all" in _APP
    assert "then a Sell signal's trim, then a deterioration trim" in _APP


def test_the_guide_constants_are_imported_from_the_constants_module():
    head = _APP[:_APP.index("from stock_analyzer import fixed_trim_pace")]
    assert re.search(r"\n    SELL_SIGNAL_TRIM_PCT,\n", head)
    assert re.search(r"\n    EARNINGS_WEAK_TRIM_PCT,\n", head)


def test_n7_the_home_holdings_state_reads_the_sell_signal_not_a_hardcoded_false():
    # fix round 1 N7: a Sell-signal name is never "settling" on Home's holdings table
    i = _APP.index("_hstate = classify_position_state(")
    call = _APP[i:i + 400]
    # a composite Sell is a sized trim (`has_trim_signal`, like daily_briefing's own calls), never
    # a full-exit call (`has_exit_signal`)
    assert "has_trim_signal=sell_card_owner.is_sell_signal(_hr.get(\"Signal\"))" in call
    assert "has_exit_signal=sell_card_owner" not in call
    from stock_analyzer.position_lifecycle import classify_position_state as _cps
    assert _cps(3, 1.0, 20.0, has_trim_signal=True) == "trim"       # not "settling"

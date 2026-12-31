"""WithheldCompositeSellUnchecked (S1): a held name whose composite score is withheld has no
Sell-signal decision, and 🏠 Act Today says so by name.

Pins `stock_analyzer.withheld_sell_check` (cause, the line per stop state, the outage item, the
render lines, the memo term), its K7 hook in `sell_check_notice` (an outage steps the Act Today header
down, a young name does not) and the `app.py` wiring (read as source, never imported).

No network, no DB, no clock.
"""
from __future__ import annotations

import pathlib
import re

import pytest

from stock_analyzer import sell_check_notice as scn
from stock_analyzer import withheld_sell_check as wsc
from stock_analyzer.constants import HELD_STOP_MIN_BARS, TECHNICAL_MIN_BARS

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")


def _e(ticker="ANT", missing=("Technical",), t_bars=27, stop_state="auto", **kw):
    row = {"ticker": ticker, "missing": list(missing), "t_bars": t_bars, "stop_state": stop_state}
    row.update(kw)
    return row


_BANNED = ("**", "trim", "sell some", "consider", "watch")


def _clean(text):
    assert "**" not in text
    assert "$" not in text.replace("\\$", ""), text          # a dollar sign only as `\$`
    low = text.lower()
    for word in _BANNED[1:]:
        assert word not in low, (word, text)


# -- 6. the live case --------------------------------------------------------------------------------

def test_the_ant_live_case_says_the_exact_young_auto_sentence():
    assert wsc.line(_e()) == (
        "No decision on ANT's Sell signal: its composite score is withheld until its price history "
        "reaches 50 sessions (it has 27), and the trend-break exit can't assess it until then "
        "either. Its stop and concentration limits still run.")
    assert TECHNICAL_MIN_BARS == 50                           # the sentence above names the floor


# -- 1. the lines per cause and stop state -----------------------------------------------------------

def test_young_manual_names_the_price_escaped_and_without_a_price():
    with_price = wsc.line(_e(stop_state="manual", manual_stop=12.5))
    assert with_price.endswith("Your manual stop (\\$12.50) and concentration limits still run.")
    no_price = wsc.line(_e(stop_state="manual", manual_stop=None))
    assert no_price.endswith("Your manual stop and concentration limits still run.")
    assert "(\\$" not in no_price
    for bad in ("x", float("nan"), float("inf"), 0, -3):
        assert wsc.line(_e(stop_state="manual", manual_stop=bad)).endswith(
            "Your manual stop and concentration limits still run.")
    _clean(with_price)
    _clean(no_price)


def test_young_none_says_no_stop_can_be_built_yet_for_a_short_history_only():
    short = wsc.line(_e(stop_state="none", stop_reason="short_history"))
    assert (f"No stop can be built yet ({HELD_STOP_MIN_BARS} sessions needed), so only concentration "
            "limits run: set your own stop under the stop warning on 🏠 Home, or place one at your "
            "broker.") in short
    assert "Its stop" not in short
    other = wsc.line(_e(stop_state="none", stop_reason="no_history"))
    assert "No stop could be built for it, so only concentration limits run:" in other
    assert "yet" not in other.split("No stop could be built")[1]
    missing_reason = wsc.line(_e(stop_state="none"))
    assert "No stop could be built for it" in missing_reason
    _clean(short)
    _clean(other)


def test_a_legacy_or_odd_stop_state_reads_as_auto():
    base = wsc.line(_e())
    assert wsc.line(_e(stop_state=None)) == base
    assert wsc.line(_e(stop_state="weird")) == base
    row = _e()
    del row["stop_state"]
    assert wsc.line(row) == base


def test_young_with_unreadable_bars_names_the_floor_not_a_count():
    for bad in (None, "x", -4, True):
        text = wsc.line(_e(t_bars=bad))
        assert f"({TECHNICAL_MIN_BARS} sessions needed)" in text
        assert "it has" not in text and "None" not in text


def test_outage_claims_the_deterioration_exit_only_at_or_above_the_history_floor():
    row = lambda b: _e(ticker="XYZ", missing=("Business Quality", "Valuation"), t_bars=b)
    at_60, at_30, at_none = (wsc.line(row(b)) for b in (60, 30, None))
    assert "Its stop, the deterioration exit and concentration limits still run." in at_60
    for text in (at_30, at_none):
        assert "deterioration exit" not in text
        assert "Its stop and concentration limits still run." in text
    for text in (at_60, at_30, at_none):
        assert text.startswith("No decision on XYZ's Sell signal: its composite score is withheld "
                               "(the Business Quality and Valuation pillars couldn't be measured today).")
        assert "This clears when its fundamentals read again (🔄 Refresh All Data)." in text
        _clean(text)


def test_outage_manual_stop_names_the_owners_stop_not_an_auto_stop():
    row = lambda b, **k: _e(ticker="XYZ", missing=("Valuation",), t_bars=b, stop_state="manual", **k)
    at_60 = wsc.line(row(60, manual_stop=12.5))
    at_30 = wsc.line(row(30, manual_stop=12.5))
    assert ("Your manual stop (\\$12.50), the deterioration exit and concentration limits still run."
            in at_60)
    assert "Your manual stop (\\$12.50) and concentration limits still run." in at_30
    assert "deterioration exit" not in at_30
    for text in (at_60, at_30):
        assert "Its stop" not in text
        _clean(text)
    assert "Your manual stop, the deterioration exit and concentration limits still run." in wsc.line(
        row(60, manual_stop=None))
    assert "Your manual stop and concentration limits still run." in wsc.line(row(30, manual_stop="x"))


def test_outage_no_stop_says_none_could_be_built_and_what_the_owner_can_do():
    row = lambda b, **k: _e(ticker="XYZ", missing=("Valuation",), t_bars=b, stop_state="none", **k)
    tail = ": set your own stop under the stop warning on 🏠 Home, or place one at your broker."
    at_60 = wsc.line(row(60))
    at_30 = wsc.line(row(30))
    assert ("No stop could be built for it, so only the deterioration exit and concentration limits "
            "run" + tail) in at_60
    assert "No stop could be built for it, so only concentration limits run" + tail in at_30
    assert "deterioration exit" not in at_30
    for text in (at_60, at_30):
        assert "Its stop" not in text and "still run" not in text
        _clean(text)
    short = wsc.line(row(30, stop_reason="short_history"))
    assert (f"No stop can be built yet ({HELD_STOP_MIN_BARS} sessions needed), so only concentration "
            "limits run" + tail) in short
    short_60 = wsc.line(row(60, stop_reason="short_history"))
    assert (f"No stop can be built yet ({HELD_STOP_MIN_BARS} sessions needed), so only the "
            "deterioration exit and concentration limits run" + tail) in short_60


def test_an_etf_expense_ratio_outage_says_the_expense_ratio_clears_it():
    text = wsc.line(_e(ticker="SPYX", missing=("Expense ratio",), t_bars=90))
    assert "This clears when its expense ratio can be read (🔄 Refresh All Data)." in text
    assert "fundamentals" not in text
    both = wsc.line(_e(ticker="SPYX", missing=("Expense ratio", "Technical"), t_bars=90))
    assert "its fundamentals read again" in both               # only the exact one-label case changes


def test_outage_never_claims_the_weak_large_trim():
    for b in (60, 30, None):
        assert "weak" not in wsc.line(_e(missing=("Valuation",), t_bars=b)).lower()


def test_a_legacy_entry_with_no_missing_labels_is_an_outage_with_the_original_wording():
    row = {"ticker": "FND", "t_bars": 200}
    assert wsc.cause(row) == "outage"
    text = wsc.line(row)
    assert "its company fundamentals couldn't be measured today" in text
    _clean(text)


def test_a_technical_only_outage_at_a_long_history_says_what_clears_it():
    row = _e(missing=("Technical",), t_bars=80)
    assert wsc.cause(row) == "outage"
    text = wsc.line(row)
    assert "the Technical pillar couldn't be measured today" in text
    assert "its price readings compute again" in text and "fundamentals" not in text


# -- 2. the history boundary -------------------------------------------------------------------------

def test_young_is_below_the_floor_and_fifty_is_not_young():
    assert wsc.cause(_e(t_bars=TECHNICAL_MIN_BARS - 1)) == "young"
    assert wsc.cause(_e(t_bars=TECHNICAL_MIN_BARS)) == "outage"    # 50 is not young
    assert wsc.cause(_e(t_bars=None)) == "young"                   # unknown keeps the "too short" read
    assert wsc.cause(_e(t_bars="junk")) == "young"
    assert "(it has 49)" in wsc.line(_e(t_bars=49))
    assert "trend-break exit" not in wsc.line(_e(t_bars=50))       # an outage line, not the young one


def test_the_cause_split_mirrors_the_banner():
    assert wsc.cause(_e(missing=("Technical", "Valuation"), t_bars=10)) == "young"
    assert wsc.cause(_e(missing=("Valuation",), t_bars=10)) == "outage"
    assert wsc.cause(_e(missing=())) == "outage"
    assert wsc.cause("garbage") == "outage"
    assert wsc.cause(None) == "outage"


# -- 3. entries, the outage item, the unread line ----------------------------------------------------

def test_entries_none_for_a_non_list_empty_for_an_empty_list_and_drops_tickerless_rows():
    assert wsc.entries(None) is None
    assert wsc.entries("x") is None
    assert wsc.entries({"ticker": "A"}) is None
    assert wsc.entries([]) == []
    kept = wsc.entries([_e("AAA"), {"missing": ["Technical"]}, "junk", None, _e("  ")])
    assert [r["ticker"] for r in kept] == ["AAA"]


def test_the_outage_item_names_only_the_outage_names():
    rows = [_e("ANT"), _e("ZZZ", missing=("Valuation",), t_bars=90),
            _e("YYY", missing=(), t_bars=90)]
    item = wsc.outage_item(rows)
    assert item["kind"] == wsc.KIND
    assert item["short"] == "Sell-signal check couldn't run on YYY, ZZZ"
    assert "ANT" not in item["short"] and "ANT" not in item["text"]
    assert "YYY and ZZZ" in item["text"]
    assert "Each name's stop where it has one, and concentration limits, still run." in item["text"]
    assert "Stops and concentration limits" not in item["text"]
    _clean(item["text"])
    one = wsc.outage_item([_e("ZZZ", missing=("Valuation",), t_bars=90)])
    assert one["short"] == "Sell-signal check couldn't run on ZZZ"
    assert "Its stop where it has one, and concentration limits, still run." in one["text"]


def test_no_outage_name_no_item():
    assert wsc.outage_item([_e("ANT")]) is None                    # young only
    assert wsc.outage_item([]) is None


def test_an_unreadable_read_is_a_failed_check_item_not_silence():
    # F-334: a check that couldn't run is never an all-clear, so None / a non-list gives the unread item
    for bad in (None, "x", {"ticker": "A"}):
        item = wsc.outage_item(bad)
        assert item["kind"] == wsc.KIND
        assert item["short"] == "withheld-score read couldn't be checked"
        assert item["text"].startswith("No decision on Sell signals")
        _clean(item["text"])


def test_an_unreadable_read_prints_no_line_here_because_the_k7_item_owns_that_voice():
    assert wsc.entries(None) is None
    assert wsc.render_lines({"composite_withheld": None}) == []
    assert wsc.render_lines({"composite_withheld": "x"}) == []
    assert wsc.outage_item(None)["kind"] == wsc.KIND          # the one voice: header plus warning
    assert wsc.render_lines({}) == []
    assert wsc.render_lines(None) == []
    assert wsc.render_lines("x") == []
    assert wsc.render_lines({"composite_withheld": []}) == []
    lines = wsc.render_lines({"composite_withheld": [_e("ANT"), _e("BBB", stop_state="none")]})
    assert len(lines) == 2 and lines[0].startswith("No decision on ANT's")
    assert lines[1].startswith("No decision on BBB's")


# -- one name, one voice: a name that owns an active Act card prints no line ---------------------------

def _si_with(rows):
    return {"composite_withheld": rows}


def test_a_young_name_that_owns_an_active_card_prints_no_line():
    si = _si_with([_e("ANT"), _e("BBB")])
    lines = wsc.render_lines(si, owned=["ANT"])
    assert len(lines) == 1 and lines[0].startswith("No decision on BBB's")
    assert wsc.render_lines(si, owned={"ANT", "BBB"}) == []
    assert wsc.render_lines(_si_with([_e("ANT")]), owned=("ant",)) == []   # compared case-free


def test_a_name_with_only_a_resolved_breach_is_not_owned_and_keeps_its_line():
    si = _si_with([_e("ANT")])
    # the resolved (demoted) breach is not in the active bucket, so the caller passes no owner for it
    lines = wsc.render_lines(si, owned=["OTHER"])
    assert len(lines) == 1 and lines[0].startswith("No decision on ANT's")


def test_a_macro_item_with_no_ticker_owns_its_trim_ticker():
    macro = {"ticker": None, "action": {"trim_ticker": "ant"}, "kind": "macro_trim"}
    assert wsc.subject_ticker(macro) == "ANT"
    assert wsc.render_lines(_si_with([_e("ANT")]), owned=[wsc.subject_ticker(macro)]) == []


def test_subject_ticker_mirrors_decision_bucket_and_never_raises():
    from stock_analyzer.decision_bucket import _ticker
    for item in ({"ticker": "ant"}, {"ticker": None, "action": {"trim_ticker": "zz"}},
                 {"ticker": "", "action": "a string action"}, {"action": None}, {}):
        assert wsc.subject_ticker(item) == _ticker(item)
    for junk in (None, "x", 3, [], {"ticker": object()}):
        assert isinstance(wsc.subject_ticker(junk), str)


def test_owned_none_keeps_every_line():
    si = _si_with([_e("ANT"), _e("BBB")])
    assert wsc.render_lines(si, owned=None) == wsc.render_lines(si)
    assert len(wsc.render_lines(si)) == 2
    assert len(wsc.render_lines(si, owned=[])) == 2
    assert len(wsc.render_lines(si, owned=[""])) == 2          # a blank owner name drops nothing
    assert isinstance(wsc.render_lines(si, owned=5), list)       # a non-iterable never raises


def test_a_markup_ticker_is_cleaned_in_the_line_and_the_item():
    text = wsc.line(_e("$an*t<b>"))
    assert text.startswith("No decision on ANTB's Sell signal")
    _clean(text)
    item = wsc.outage_item([_e("$zz*", missing=("Valuation",), t_bars=70)])
    assert item["short"] == "Sell-signal check couldn't run on ZZ"


# -- the header: an outage steps it down, a young name does not ----------------------------------------

def _si(withheld):
    return {"manual_stops_unread": False, "stopless": [], "unpriced": {}, "spy_6mo_stale": None,
            "composite_withheld": withheld}


def test_an_outage_steps_the_act_today_header_down_through_the_notice_count_path():
    its = scn.items({"sell_inputs": _si([_e("ZZZ", missing=("Valuation",), t_bars=90)])})
    assert [i["kind"] for i in its] == [wsc.KIND]
    assert scn.header_short(its) == "Sell-signal check couldn't run on ZZZ"
    assert scn.heading(its) == "Sell-signal check couldn't run on ZZZ"
    assert scn.warning_lines(its)[0].startswith("⚠️ No decision on the Sell signal for ZZZ")
    _clean(its[0]["text"])


def test_a_young_only_day_does_not_step_the_header_down():
    assert scn.items({"sell_inputs": _si([_e("ANT")])}) == []
    assert scn.header_short(scn.items({"sell_inputs": _si([_e("ANT")])})) is None


def test_an_outage_counts_once_beside_another_sell_check_that_could_not_run():
    si = _si([_e("ZZZ", missing=("Valuation",), t_bars=90)])
    si["manual_stops_unread"] = True
    its = scn.items({"sell_inputs": si})
    assert [i["kind"] for i in its] == [scn.KIND_MANUAL_STOPS, wsc.KIND]
    assert scn.header_short(its) == "2 sell checks couldn't fully run"


def test_a_brief_without_the_key_or_with_an_empty_list_says_nothing_from_the_notice():
    base = _si([])
    del base["composite_withheld"]
    assert scn.items({"sell_inputs": base}) == []
    assert scn.items({"sell_inputs": _si([])}) == []


def test_an_unread_withheld_read_steps_the_header_down():
    its = scn.items({"sell_inputs": _si(None)})
    assert [i["kind"] for i in its] == [wsc.KIND]
    assert scn.header_short(its) == "withheld-score read couldn't be checked"
    assert scn.heading(its) == "Withheld-score read couldn't be checked"      # the sentence-start form


def _two_outage():
    return [_e("ZZZ", missing=("Valuation",), t_bars=90), _e("YYY", missing=("Valuation",), t_bars=90)]


def test_an_owned_outage_name_is_left_out_of_the_item():
    item = wsc.outage_item(_two_outage(), owned=["ZZZ"])
    assert item["short"] == "Sell-signal check couldn't run on YYY"
    assert "ZZZ" not in item["text"] and "YYY" in item["text"]
    both = wsc.outage_item(_two_outage())
    assert both["short"] == "Sell-signal check couldn't run on YYY, ZZZ"
    # a lower-case / padded owner name still matches (same cleaning as the row tickers)
    assert wsc.outage_item(_two_outage(), owned=[" zzz "])["short"] == item["short"]


def test_every_outage_name_owned_leaves_no_item():
    assert wsc.outage_item(_two_outage(), owned=["ZZZ", "YYY"]) is None
    assert wsc.outage_item(_two_outage(), owned={"ZZZ", "YYY", "OTHER"}) is None


def test_an_unreadable_read_is_still_the_unread_item_when_owned_is_set():
    for bad in (None, "x", 5):
        item = wsc.outage_item(bad, owned=["ZZZ"])
        assert item == wsc.outage_item(bad)
        assert item["short"] == "withheld-score read couldn't be checked"


def test_a_blank_or_non_iterable_owned_drops_nothing_and_never_raises():
    base = wsc.outage_item(_two_outage())
    assert wsc.outage_item(_two_outage(), owned=[]) == base
    assert wsc.outage_item(_two_outage(), owned=[""]) == base
    assert wsc.outage_item(_two_outage(), owned=5) == base
    assert wsc.outage_item(_two_outage(), owned=[None]) == base


def test_the_notice_items_drop_an_owned_name_and_the_header_does_not_step_down_on_it():
    brief = {"sell_inputs": _si([_e("ZZZ", missing=("Valuation",), t_bars=90)])}
    assert scn.header_short(scn.items(brief)) == "Sell-signal check couldn't run on ZZZ"
    assert scn.items(brief, owned=["ZZZ"]) == []
    assert scn.header_short(scn.items(brief, owned=["ZZZ"])) is None
    assert scn.warning_lines(scn.items(brief, owned=["ZZZ"])) == []
    # two outage names, one owned: the item names only the other
    two = {"sell_inputs": _si(_two_outage())}
    assert scn.header_short(scn.items(two, owned=["ZZZ"])) == "Sell-signal check couldn't run on YYY"
    # an unreadable read keeps its item whatever is owned
    unread = {"sell_inputs": _si(None)}
    assert scn.items(unread, owned=["ZZZ"]) == scn.items(unread)


def test_an_empty_owned_gives_the_same_header_as_no_owned():
    for brief in ({"sell_inputs": _si(_two_outage())},
                  {"sell_inputs": _si([_e("ANT")])},
                  {"sell_inputs": _si(None)}):
        assert scn.header_short(scn.items(brief, owned=[])) == scn.header_short(scn.items(brief))
        assert scn.items(brief, owned=[]) == scn.items(brief)
    assert scn.items(None, owned=["ZZZ"]) is None


# -- 4. markdown-safe and no sale hint ----------------------------------------------------------------

def test_no_line_has_bold_a_bare_dollar_or_a_sale_hint():
    rows = [
        _e(), _e(t_bars=49), _e(t_bars=None), _e(stop_state="manual", manual_stop=33.0),
        _e(stop_state="manual"), _e(stop_state="none", stop_reason="short_history"),
        _e(stop_state="none", stop_reason="other"),
        _e(missing=("Valuation",), t_bars=60), _e(missing=("Valuation",), t_bars=30),
        _e(missing=("Business Quality", "Valuation"), t_bars=None), _e(missing=("Expense ratio",), t_bars=70),
        _e(missing=("Technical",), t_bars=90), {"ticker": "LEG"},
    ]
    for row in rows:
        text = wsc.line(row)
        _clean(text)
        assert text.startswith("No decision on ")
    item = wsc.outage_item(rows)
    _clean(item["text"])
    assert not hasattr(wsc, "UNREAD_LINE")                    # one voice: the K7 item owns an unread read
    for fallback in (wsc.line(None), wsc.line({}), wsc.line("x")):
        _clean(fallback)


# -- 5. the memo term ----------------------------------------------------------------------------------

def test_the_memo_term_moves_when_the_history_crosses_the_floor_or_the_stop_state_changes():
    t49 = wsc.memo_term([_e(t_bars=49)])
    t50 = wsc.memo_term([_e(t_bars=50)])
    assert t49 != t50
    assert wsc.memo_term([_e(t_bars=49)]) == t49
    assert wsc.memo_term([_e(stop_state="auto")]) != wsc.memo_term([_e(stop_state="none")])
    assert wsc.memo_term([_e(stop_state="auto")]) != wsc.memo_term([_e(stop_state="manual")])
    assert wsc.memo_term([_e("A"), _e("B")]) != wsc.memo_term([_e("A")])
    assert wsc.memo_term([_e("A"), _e("B")]) == wsc.memo_term([_e("B"), _e("A")])   # order-free
    assert wsc.memo_term([]) == ()
    assert wsc.memo_term([_e(t_bars=None)]) != wsc.memo_term([_e(t_bars=27)])
    # a change in an outage name's missing labels rebuilds the Brief (its line names them)
    a = wsc.memo_term([_e(missing=("Valuation",), t_bars=90)])
    b = wsc.memo_term([_e(missing=("Valuation", "Business Quality"), t_bars=90)])
    assert a != b


def test_the_memo_term_is_unread_for_a_non_list_and_never_raises():
    assert wsc.memo_term(None) == ("unread",)
    assert wsc.memo_term("x") == ("unread",)
    assert isinstance(wsc.memo_term([None, 3, {"ticker": object()}, _e(t_bars="?")]), tuple)
    assert wsc.memo_term(wsc.entries([_e()])) == wsc.memo_term([_e()])


# -- 7. app.py wiring (source pins; app.py is never imported) ---------------------------------------

def test_sell_inputs_carries_composite_withheld_read_from_the_banners_attr():
    assert '"composite_withheld": withheld_sell_check.entries(' in _APP
    i = _APP.index('"composite_withheld": withheld_sell_check.entries(')
    assert 'attrs", {}).get("score_withheld")' in _APP[i:i + 200]
    assert "or []" not in _APP[i:i + 200]
    assert "from stock_analyzer import withheld_sell_check" in _APP


def test_the_memo_signature_carries_the_term_before_the_sell_signal_term_which_stays_last():
    i = _APP.index("_synth_sig = (")
    j = _APP.index('_synth_cache = st.session_state.get("_home_synth_cache")', i)
    seg = _APP[i:j]
    assert 'withheld_sell_check.memo_term(_sell_inputs["composite_withheld"]),' in seg
    assert seg.index("macro_trim_pace.memo_term(") < seg.index("withheld_sell_check.memo_term(")
    assert seg.index("withheld_sell_check.memo_term(") < seg.index("sell_signal_trim.memo_term(")
    # XcheckStraddleStop (S2b) appends its own term after it, so the sell-signal term is the
    # second to last and the dispute term is last
    assert re.search(r"sell_signal_trim\.memo_term\(held_data, port_df\),\s*(#[^\n]*\n\s*)*"
                     r"stop_price_dispute\.memo_term\(_stop_disputes\),\s*\)\s*\n", seg)


def test_the_schema_is_87_with_d1_c3_c4_first_and_this_reason_kept_as_was_86():
    line = next(ln for ln in _APP.splitlines() if "_SYNTH_SCHEMA_VER = " in ln and "bumped:" in ln)
    assert line.strip().startswith("_SYNTH_SCHEMA_VER = 93  # bumped: D1 C6 (D2), ") and "; was 92: WatchlistHeldSetIgnoresBroker A1: " in line.strip() and "; was 91: B-W1 (DeRiskUnreadYourself and CheckBeforeActingEngineLines), " in line.strip()
    assert "; was 90: DisputeGraceRepeats (S2b day 2), " in line
    assert "; was 86: WithheldCompositeSellUnchecked (S1), " in line   # 86 -> 87 by FallingNameEnterNow D1 C3+C4
    assert "; was 85: MacroTrimRepeatsAfterLog (S3), " in line
    assert "; was 84: BreachBuildMarginSplit (S2a), " in line
    assert ";" not in line.split("; was 86:")[1].split("; was 85:")[0]     # its link has no ";"


def test_act_today_prints_the_lines_as_captions_from_the_briefs_sell_inputs():
    i = _APP.index("for _wh_line in withheld_sell_check.render_lines(")
    seg = _APP[i:i + 400]
    assert '_get_or_offline(_daily_brief, "sell_inputs")' in seg
    assert "owned=_wh_owned" in seg
    assert 'st.caption("ℹ️ " + _wh_line)' in seg
    # one name, one voice: the owned set is built from the ACTIVE bucket (never the resolved breaches)
    j = _APP.index("_wh_owned = [withheld_sell_check.subject_ticker(")
    own = _APP[j:j + 250]
    assert "_active_act_bucket" in own and "_resolved_breaches" not in own
    assert "isinstance(_active_act_bucket, list)" in own
    # beside the other Act Today Sell-signal captions, before the offline / calm branches
    assert _APP.index("for _ss_key in (sell_signal_trim.DONE_KEY") < i
    assert i < _APP.index("The offline branch MUST be checked before")


def test_home_hands_the_owned_set_to_the_notice_items_before_that_call():
    assert _APP.count("_wh_owned = [") == 1
    call = _APP.index("_sc_items = sell_check_notice.items(_daily_brief, owned=_wh_owned)")
    assert _APP.index("_wh_owned = [") < call                 # assigned before the call that reads it
    # the caption loop keeps reading the same set, after it
    assert call < _APP.index("for _wh_line in withheld_sell_check.render_lines(")


def test_summary_and_the_ai_snapshot_hand_their_act_calls_to_the_notice_items():
    i = _APP.index("_sm_sc_items = sell_check_notice.items(")
    seg = _APP[i:i + 350]
    assert "owned=[withheld_sell_check.subject_ticker(_it)" in seg
    assert "isinstance(_sm_act_bucket, list)" in seg
    assert _APP.index('_sm_act_bucket = _sm_act_view["active"]') < i       # defined before the call
    k = _APP.index("_snap_unchecked = sell_check_notice.items(")
    snap = _APP[k:k + 350]
    assert "owned=[withheld_sell_check.subject_ticker(_it)" in snap
    assert "_snap_act_active" in snap
    assert _APP.index('_snap_act_active = _act_view.get("active")') < k


def test_the_chip_and_the_dock_stay_unfiltered():
    assert "sell_check_notice.items(_daily_brief)," in _APP         # the chip call, no owned=
    assert "unchecked_short=sell_check_notice.header_short(sell_check_notice.items(_daily_brief))" in _APP


def test_the_module_holds_no_constant_literal_of_its_own():
    src = (ROOT / "stock_analyzer" / "withheld_sell_check.py").read_text(encoding="utf-8")
    assert "from stock_analyzer.constants import HELD_STOP_MIN_BARS, TECHNICAL_MIN_BARS" in src
    assert not re.search(r"\b(?:50|15)\b", re.sub(r'"[^"\n]*"|#[^\n]*', "", src.split('"""', 2)[2]))

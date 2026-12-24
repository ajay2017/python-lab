"""AnalysisHoldVsActTrim + AnalysisHeldWordClash (docs/plans/2026-11-30-fix-specs.md §2;
docs/bug-register.md).

2026-11-30 (owner, CRWD): 🏠 Act Today said "Trim 10.4% → 8.0% (1 share)" while 📈 Analysis
→ Trade Plan said "Hold your 5 shares … Add to position if score ≥ 65". The Hold box
never read Act Today; the held Buy branch read only the raw `_reduce_calls` (the verified
Act Today set is OR'd onto it: it adds only a card whose `trim_ticker`, the sold name,
differs from its own `ticker`); the held Sell branch said
"Exit full position" beside a smaller Act trim. One pure decision now serves the three branches:
`act_sell_mention.analysis_plan_note`, read from the same verified Act Today sell set
📡 Signals / 🔔 Catalyst Watch use (U6b).

AnalysisHeldWordClash: the Scorecard's Shares column read "5 held" for an owned name and
"— (held)" for a not-owned Buy whose size a check holds back. The second now names the
hold ("— (on hold: earnings date unconfirmed)") and never uses the bare word "held".
"""
from __future__ import annotations

from pathlib import Path

import pytest

from stock_analyzer import act_sell_mention as asm
from stock_analyzer import entry_eligibility as ee

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
APP = (ROOT / "app.py").read_text(encoding="utf-8")

_KEYS = {"line", "caption", "act_sell", "show_add", "hold_subject"}


def _note(ticker="CRWD", verdict="hold", sells=frozenset({"CRWD"}), **kw):
    kw.setdefault("held", True)
    return asm.analysis_plan_note(ticker, verdict, sells, **kw)


def _plain(text):
    assert "$" not in text and "**" not in text and "<" not in text and ">" not in text


# ═══ analysis_plan_note ══════════════════════════════════════════════════════

def test_shape_is_always_the_same_five_keys():
    for sells in (None, set(), {"CRWD"}, {"SNOW"}):
        for held in (True, False):
            assert set(_note(sells=sells, held=held)) == _KEYS


@pytest.mark.parametrize("verdict, must", [
    ("hold", ["hold only the shares you keep", "not a reason to add to CRWD today"]),
    ("buy", ["not a reason to add to CRWD today", "no add-on size"]),
    ("sell", ["exit plan applies to any shares you keep"]),
])
def test_a_name_act_today_sells_gets_a_line_and_no_add(verdict, must):
    n = _note(verdict=verdict)
    assert n["act_sell"] is True and n["show_add"] is False and n["caption"] is None
    line = n["line"]
    assert line.startswith("🏠 CRWD has a sell in today's Act Today call (see 🏠 Home for the size).")
    assert "Follow that call first" in line
    for m in must:
        assert m in line
    _plain(line)


def test_the_hold_box_subject_changes_only_for_a_sold_hold():
    assert _note(verdict="hold")["hold_subject"] == (
        "the shares you keep after today's Act Today sell")
    for v in ("buy", "sell"):
        assert _note(verdict=v)["hold_subject"] is None
    assert _note(sells=set())["hold_subject"] is None
    assert _note(sells=None)["hold_subject"] is None


@pytest.mark.parametrize("verdict", ["withheld", "strong buy", None, 5])
def test_an_other_verdict_gets_the_neutral_line(verdict):
    n = _note(verdict=verdict)
    assert n["act_sell"] is True and n["show_add"] is False
    assert n["line"] == ("🏠 CRWD has a sell in today's Act Today call (see 🏠 Home for "
                         "the size). Follow that call first.")


def test_ticker_match_is_case_and_space_insensitive():
    assert _note(ticker=" crwd ", sells={"CRWD"})["act_sell"] is True
    assert _note(ticker="CRWD", sells=["crwd"])["act_sell"] is True
    assert "🏠 CRWD has" in _note(ticker="crwd", sells={"CRWD"})["line"]


@pytest.mark.parametrize("sells", [set(), {"SNOW"}, ["NVDA", "SNOW"]])
def test_checked_and_not_sold_is_silent_and_keeps_the_add(sells):
    n = _note(sells=sells)
    assert n == {"line": None, "caption": None, "act_sell": False, "show_add": True,
                 "hold_subject": None}


@pytest.mark.parametrize("sells", [None, "CRWD", {"CRWD": 1}, 42])
def test_couldnt_check_shows_the_caption_never_a_sell(sells):
    n = _note(sells=sells)
    assert n["act_sell"] is False and n["show_add"] is True and n["line"] is None
    assert n["caption"] == asm.unverified_caption("analysis", "CRWD")


def test_the_analysis_caption_text():
    cap = asm.unverified_caption("analysis", "crwd")
    assert cap == ("⚪ Couldn't check today's Act Today call for CRWD (🏠 Home's Act Today "
                   "isn't available for the current book: not built yet, failed, out of "
                   "date, or built on an earlier day); open 🏠 Home before acting on the "
                   "plan below.")
    _plain(cap)
    # the other surfaces are unchanged
    assert asm.unverified_caption("signals") == asm.unverified_caption("catalyst")
    assert "Rebalancer" not in asm.unverified_caption("analysis", "X")


def test_a_name_you_dont_hold_gets_nothing_whatever_the_check():
    for sells in (None, set(), {"CRWD"}):
        n = _note(sells=sells, held=False)
        assert n == {"line": None, "caption": None, "act_sell": False, "show_add": True,
                     "hold_subject": None}


def test_covered_hides_the_text_but_keeps_the_decision():
    # A stronger banner on the page (stop breach, the Reduce/Exit box, or the page's own
    # "cross-check unavailable" caption) already speaks for the name: no second line or
    # caption, but the add stays suppressed for a sold name.
    n = _note(covered=True)
    assert n["line"] is None and n["caption"] is None
    assert n["act_sell"] is True and n["show_add"] is False
    n = _note(sells=None, covered=True)
    assert n["caption"] is None and n["show_add"] is True and n["act_sell"] is False


def test_inputs_are_never_mutated():
    s = {"crwd"}
    _note(sells=s)
    assert s == {"crwd"}


def test_never_raises_on_garbage():
    for t in (None, "", 3, object()):
        n = asm.analysis_plan_note(t, "hold", {"CRWD"}, held=True)
        assert set(n) == _KEYS and n["act_sell"] is False


# ═══ analysis_shares_label (AnalysisHeldWordClash) ═══════════════════════════

@pytest.mark.parametrize("check, want", [
    ("earnings_unknown", "— (on hold: earnings date unconfirmed)"),
    ("news", "— (on hold: negative news)"),
    ("macro", "— (on hold: macro event)"),
    ("trades_unread", "— (on hold: trade journal couldn't be read)"),
    ("check_failed", "— (on hold: entry check couldn't run)"),
    ("sold_today", "— (on hold: sold today)"),
    ("fit_check_failed", "— (on hold: portfolio fit couldn't be checked)"),
    ("fit_unknown", "— (on hold: portfolio fit couldn't be checked)"),
    ("fit_sector_cap", "— (on hold: portfolio fit)"),
    ("fit_unpriced", "— (on hold: portfolio fit)"),
    ("tone", "— (deferred)"),
    ("not_a_known_check", "— (on hold)"),
])
def test_shares_label_names_the_hold(check, want):
    assert ee.analysis_shares_label({"hold": {"kind": "hold", "check": check}}) == want


@pytest.mark.parametrize("decision", [None, {}, {"hold": None}, {"hold": "x"}, "garbage"])
def test_shares_label_without_a_readable_hold(decision):
    # No binding hold on a checked, unsized decision = the entry check couldn't run
    # (the banner above the Trade Plan says the same).
    assert ee.analysis_shares_label(decision) == "— (on hold: entry check couldn't run)"


def test_shares_label_never_says_held():
    for chk in list(ee.HELD_KIND_LABELS) + ["tone", "zzz", None]:
        assert "held" not in ee.analysis_shares_label({"hold": {"check": chk}})


# ═══ app.py wiring (render only; the decisions above) ════════════════════════

def _block(start, end_marker=None, n=9000):
    i = APP.index(start)
    j = APP.index(end_marker, i) if end_marker else i + n
    return APP[i:j]


def test_one_verified_sell_read_per_name_on_the_analysis_plan():
    i = APP.index('            _sa_is_hold = rec["label"] == "Hold"\n')
    near = APP[i:i + 3000]
    # A6 C7: the name's sells come through `stale_withhold.analysis_read` (`_an_ar`)
    assert '_an_act_sells = _an_ar["sells"] if _sa_holding else None' in near


def test_the_hold_branch_reads_the_note_and_the_et_date():
    blk = _block("                elif _sa_is_hold:\n", "                    else:\n"
                 "                        c3.metric(\"Entry Zone\"")
    assert 'act_sell_mention.analysis_plan_note(' in blk and '"hold"' in blk
    assert "_an_act_sells" in blk
    assert '["show_add"]' in blk and '["hold_subject"]' in blk
    assert "st.warning(" in blk and "st.caption(" in blk
    assert "date.today()" not in blk
    # Option B C2 (TradePlanRecheckWeekend): the re-check date rolls to the next session
    assert "session_dates.recheck_date(_today_et())" in blk
    assert "timedelta(days=7)" not in blk


def test_the_sell_branch_reads_the_note():
    blk = _block("                elif _sa_is_sell:\n                    # ── EXIT PLAN", n=4000)
    assert 'act_sell_mention.analysis_plan_note(' in blk and '"sell"' in blk
    assert "_an_act_sells" in blk


def test_the_held_buy_protection_reads_the_note_and_widens_the_add_suppression():
    blk = _block("            def _sa_held_protection(withheld):",
                 "                return _stop_breached, _under_reduce, _rc")
    assert 'act_sell_mention.analysis_plan_note(' in blk and "_an_act_sells" in blk
    assert '["act_sell"]' in blk
    # tightening only: the returned flag is the raw reduce call OR the Act Today sell
    assert "_under_reduce = _under_reduce or" in blk


# ═══ review round: the raw Reduce/Exit check also drops the add clause ═══════

@pytest.mark.parametrize("sells", [None, set(), {"SNOW"}, {"CRWD"}])
def test_a_raw_reduce_call_drops_the_add_whatever_the_verified_set(sells):
    n = _note(sells=sells, reduce_call=True)
    assert n["show_add"] is False
    # the rest of the decision is unchanged by the raw leg
    base = _note(sells=sells)
    assert {k: v for k, v in n.items() if k != "show_add"} == {
        k: v for k, v in base.items() if k != "show_add"}


def test_reduce_call_on_a_name_you_dont_hold_is_silent():
    assert _note(sells={"CRWD"}, held=False, reduce_call=True)["show_add"] is True


def test_the_hold_branch_reads_the_raw_reduce_check_before_the_box():
    blk = _block("                elif _sa_is_hold:\n", "                    else:\n"
                 "                        c3.metric(\"Entry Zone\"")
    i_rc = blk.index('_hold_rc = _an_ar["rc"]')
    i_note = blk.index("_an_note_h = act_sell_mention.analysis_plan_note(")
    i_box = blk.index("st.markdown(")
    assert i_rc < i_note < i_box
    assert "reduce_call=bool(_hold_rc)" in blk
    assert 'covered=_an_ar["withheld"]' in blk

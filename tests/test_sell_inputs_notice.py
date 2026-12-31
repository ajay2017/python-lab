"""(1b) SellInputsNotice, chunks C1 + C2 (spec docs/plans/sell-inputs-notice.md).

C1, the pure decisions: `sell_check_notice` gains the kinds K1-K5 (holding_unpriced,
manual_stops_unread, no_stop, deterioration_benchmark_stale, premortem_unread), the
one-input-one-count folding, STALE_KINDS, the mixed / all-stale header, the stale
variants of the snapshot heading, the snapshot phrase and the Signals no-alerts line;
`benchmark_age` gains `frame_age`, `exit_note` and the `trims_armed=False` note;
`young_holding_stop.stopless`; `home_risk_synthesis.chip_after_sell_checks`.

C2, `daily_briefing`: the `sell_inputs` kwarg (echoed as the result key) and the
always-present `premortem_unread` key.

app.py / cron are not touched here (C3 / C4). No network, no DB, no clock.
"""
from __future__ import annotations

import re
from datetime import date

import pandas as pd
import pytest

from stock_analyzer import benchmark_age as ba
from stock_analyzer import daily_briefing as dbr
from stock_analyzer import home_risk_synthesis as hrs
from stock_analyzer import sell_check_notice as scn
from stock_analyzer import snapshot_context as sc
from stock_analyzer import young_holding_stop as y
from tests.conftest import make_port_df

pytestmark = pytest.mark.fast


# ───────────────────────────── helpers ──────────────────────────────────────────────
def _si(**kw):
    """A sell_inputs dict with every input quiet unless overridden."""
    base = {"manual_stops_unread": False, "stopless": [], "unpriced": {}, "spy_6mo_stale": None}
    base.update(kw)
    return base


def _brief(sell_inputs=None, **kw):
    b = {} if sell_inputs is None else {"sell_inputs": sell_inputs}
    b.update(kw)
    return b


def _stopless_row(t, reason="short_history", bars=3, need=15):
    return {"ticker": t, "reason": reason, "bars": bars, "need": need}


def _stale6(n=1, last=date(2026, 12, 2)):
    return {"last_bar": last, "sessions_old": n}


def _kinds(its):
    return [i["kind"] for i in its]


def _of(its, kind):
    return next(i for i in its if i["kind"] == kind)


_ALL_BRIEFS = {
    "unpriced_one": _brief(_si(unpriced={"ANT": "Tech"})),
    "unpriced_many": _brief(_si(unpriced={"ANT": "Tech", "BBB": "x", "CCC": "y"})),
    "unpriced_none": _brief(_si(unpriced=None)),
    "manual": _brief(_si(manual_stops_unread=True)),
    "manual_fold": _brief(_si(manual_stops_unread=True, stopless=[_stopless_row("ANT")])),
    "no_stop_one": _brief(_si(stopless=[_stopless_row("ANT")])),
    "no_stop_other": _brief(_si(stopless=[_stopless_row("ANT", reason="other", bars=None, need=None)])),
    "no_stop_many": _brief(_si(stopless=[_stopless_row("ANT"), _stopless_row("BBB", "other", None, None)])),
    "det_stale": _brief(_si(spy_6mo_stale=_stale6(2)), deterioration_basis="full"),
    "premortem": {"premortem_unread": True},
}


# ═════════════════ K1 holding_unpriced ══════════════════════════════════════════════
def test_k1_one_name():
    its = scn.items(_ALL_BRIEFS["unpriced_one"])
    assert _kinds(its) == ["holding_unpriced"]
    assert its[0]["short"] == "ANT couldn't be checked"
    assert its[0]["text"] == (
        "ANT was left out of today's portfolio figures (no price from any provider, or its "
        "shares or cost on record can't be used), so its stop, exit and de-risk checks didn't "
        "run and the sector and single-name size limits and the portfolio beta were measured "
        "without it. No stop, exit or de-risk decision on it today; this clears when it "
        "prices again (refresh 🏠 Home).")


def test_k1_several_names_sorted_and_plural():
    its = scn.items(_ALL_BRIEFS["unpriced_many"])
    assert its[0]["short"] == "3 holdings couldn't be checked"
    assert its[0]["text"] == (
        "ANT, BBB and CCC were left out of today's portfolio figures (no price from any "
        "provider, or their shares or cost on record can't be used), so their stop, exit and "
        "de-risk checks didn't run and the sector and single-name size limits and the portfolio "
        "beta were measured without them. No stop, exit or de-risk decision on them today; "
        "this clears when they price again (refresh 🏠 Home).")


def test_k1_two_names_join_with_and():
    its = scn.items(_brief(_si(unpriced={"BBB": "x", "ANT": "y"})))
    assert its[0]["short"] == "2 holdings couldn't be checked"
    assert its[0]["text"].startswith("ANT and BBB were left out of")


def test_k1_three_state():
    assert scn.items(_brief(_si(unpriced={}))) == []            # checked, none unpriced
    its = scn.items(_ALL_BRIEFS["unpriced_none"])               # couldn't be confirmed (U5)
    assert its == [{
        "kind": "holding_unpriced", "short": "holding check couldn't be confirmed",
        "text": ("It couldn't be confirmed that every holding was priced this run, so a holding "
                 "may have had no stop, exit or de-risk check. Today's calls cover the holdings "
                 "that priced; this clears on a refresh that confirms every holding priced.")}]


def test_k1_missing_unpriced_key_is_not_wired():
    assert scn.items(_brief({"manual_stops_unread": False})) == []


# ═════════════════ K2 manual_stops_unread ═══════════════════════════════════════════
_K2_TEXT = ("Your manual stops couldn't be read, so stop breaches were checked against the "
            "automatic stops only. Every sale at a crossed automatic stop stands: the stop in "
            "force is never below the automatic one. No decision on a sale at or near a manual "
            "stop above the automatic one: if one has been crossed, no card shows. A raise-stop "
            "call is measured from the automatic stop: where your manual stop is already higher, "
            "keep yours. This clears when 🏠 Home reads your manual stops again (refresh 🏠 Home).")


def test_k2_text_has_no_broker_hand_off():
    assert scn._K2_TEXT == _K2_TEXT
    assert "broker" not in scn._K2_TEXT.lower()


def test_k2_alone():
    its = scn.items(_ALL_BRIEFS["manual"])
    assert its == [{"kind": "manual_stops_unread", "short": "stop check couldn't fully run",
                    "text": _K2_TEXT}]


def test_k2_folds_one_stopless_name_into_its_text():
    its = scn.items(_ALL_BRIEFS["manual_fold"])
    assert _kinds(its) == ["manual_stops_unread"]              # no separate no_stop item
    assert its[0]["text"] == _K2_TEXT + " ANT has no automatic stop, so it had no stop check at all."
    assert scn.header_short(its) == "stop check couldn't fully run"


def test_k2_folds_several_stopless_names():
    its = scn.items(_brief(_si(manual_stops_unread=True,
                               stopless=[_stopless_row("ANT"), _stopless_row("BBB"),
                                         _stopless_row("CCC")])))
    assert _kinds(its) == ["manual_stops_unread"]
    assert its[0]["text"] == _K2_TEXT + (" ANT, BBB and CCC have no automatic stop, so they had "
                                         "no stop check at all.")


def test_k2_flag_must_be_true_not_just_truthy():
    assert scn.items(_brief(_si(manual_stops_unread="yes"))) == []
    assert scn.items(_brief(_si(manual_stops_unread=None))) == []


# ═════════════════ K3 no_stop ═══════════════════════════════════════════════════════
def test_k3_one_name_short_history():
    its = scn.items(_ALL_BRIEFS["no_stop_one"])
    assert its[0]["kind"] == "no_stop" and its[0]["short"] == "ANT has no stop"
    assert its[0]["text"] == (
        "ANT has no stop: only 3 completed sessions of price history (15 needed), so no stop "
        "breach can be flagged for it. Set your own stop on 🏠 Home or at your broker.")


def test_k3_one_completed_session_is_singular():
    its = scn.items(_brief(_si(stopless=[_stopless_row("ANT", bars=1, need=15)])))
    assert "only 1 completed session of price history (15 needed)" in its[0]["text"]
    assert "1 completed sessions" not in its[0]["text"]


def test_k3_need_comes_from_the_row_not_a_literal():
    its = scn.items(_brief(_si(stopless=[_stopless_row("ANT", bars=2, need=7)])))
    assert "(7 needed)" in its[0]["text"]


def test_k3_other_reason():
    its = scn.items(_ALL_BRIEFS["no_stop_other"])
    assert its[0]["text"] == (
        "ANT has no stop: no automatic stop could be built, so no stop breach can be flagged "
        "for it. Set your own stop on 🏠 Home or at your broker.")


def test_k3_short_history_without_counts_reads_as_other():
    its = scn.items(_brief(_si(stopless=[_stopless_row("ANT", "short_history", None, None)])))
    assert "no automatic stop could be built" in its[0]["text"]


def test_k3_several():
    its = scn.items(_ALL_BRIEFS["no_stop_many"])
    assert its[0]["short"] == "2 holdings have no stop"
    assert its[0]["text"] == (
        "ANT (3 of 15 sessions) and BBB (no automatic stop could be built) have no stop, so no "
        "stop breach can be flagged for them. Set your own stops on 🏠 Home or at your broker.")


def test_k3_leaves_out_every_unpriced_ticker():
    # a ticker both unpriced and stopless is named only in K1
    its = scn.items(_brief(_si(unpriced={"ANT": "Tech"},
                               stopless=[_stopless_row("ANT"), _stopless_row("BBB")])))
    assert _kinds(its) == ["holding_unpriced", "no_stop"]
    assert "ANT" not in _of(its, "no_stop")["text"]
    assert _of(its, "no_stop")["short"] == "BBB has no stop"


def test_k3_vanishes_when_its_only_ticker_is_unpriced():
    its = scn.items(_brief(_si(unpriced={"ANT": "Tech"}, stopless=[_stopless_row("ANT")])))
    assert _kinds(its) == ["holding_unpriced"]


def test_k3_unpriced_exclusion_also_applies_to_the_k2_fold():
    its = scn.items(_brief(_si(manual_stops_unread=True, unpriced={"ANT": "Tech"},
                               stopless=[_stopless_row("ANT"), _stopless_row("BBB")])))
    k2 = _of(its, "manual_stops_unread")
    assert "BBB has no automatic stop" in k2["text"] and "ANT" not in k2["text"]


def test_k3_unpriced_none_excludes_nothing():
    its = scn.items(_brief(_si(unpriced=None, stopless=[_stopless_row("ANT")])))
    assert _kinds(its) == ["holding_unpriced", "no_stop"]


def test_k3_tickers_deduplicated_and_blank_rows_dropped():
    its = scn.items(_brief(_si(stopless=[_stopless_row("ant"), _stopless_row("ANT"),
                                         _stopless_row(""), {"reason": "other"}, "junk", None])))
    assert [i["short"] for i in its] == ["ANT has no stop"]


# ═════════════════ K4 premortem_unread ══════════════════════════════════════════════
def test_k4_item():
    its = scn.items(_ALL_BRIEFS["premortem"])
    assert its == [{
        "kind": "premortem_unread", "short": "pre-commitment check couldn't run",
        "text": ("The trade journal couldn't be read, so the exit commitments you wrote at each "
                 "buy (the Pre-Mortem triggers) weren't checked today: one that fired would show "
                 "no card. The automatic stops couldn't be checked against your buys either: "
                 "each holding's stop stays at or above yesterday's saved stop where that still "
                 "applies, otherwise a simpler stop from the last close; one with no usable "
                 "price history has none (listed separately). No decision on your Pre-Mortem exit "
                 "commitments today; refresh the page to re-read the journal.")}]


def test_k4_needs_true_exactly():
    assert scn.items({"premortem_unread": False}) == []
    assert scn.items({"premortem_unread": None}) == []
    assert scn.items({"premortem_unread": "yes"}) == []


def test_k4_works_without_sell_inputs():
    # premortem_unread is its own Brief key, independent of the sell_inputs kwarg
    assert _kinds(scn.items({"premortem_unread": True})) == ["premortem_unread"]


# ═════════════════ K5 deterioration_benchmark_stale ═════════════════════════════════
def test_k5_item_text_comes_from_benchmark_age_exit_note():
    its = scn.items(_ALL_BRIEFS["det_stale"])
    assert its == [{"kind": "deterioration_benchmark_stale",
                    "short": "exit check read old S&P 500 data",
                    "text": ba.exit_note(_stale6(2))}]
    assert ba.exit_note(_stale6(2)) == (
        "The S&P 500's last close in the exit check's 6-month history is from Wed Dec 2 "
        "(2 trading sessions old), so the lagging-the-market exits compared today's prices "
        "with an old S&P 500 close. Today's deterioration calls are made on that close; "
        "this clears when the history reads a current close.")


def test_k5_one_session_is_singular():
    assert "(1 trading session old)" in ba.exit_note(_stale6(1))


def test_k5_only_when_the_basis_is_full():
    si = _si(spy_6mo_stale=_stale6(1))
    assert scn.items(_brief(si, deterioration_basis="depth_only")) == [
        {"kind": "deterioration_depth_only", "short": scn.DEPTH_ONLY_SHORT,
         "text": scn.items({"deterioration_basis": "depth_only"})[0]["text"]}]
    assert scn.items(_brief(si)) == []                         # basis key missing: not full


def test_k5_depth_only_plus_stale_frame_is_depth_only_only():
    its = scn.items(_brief(_si(spy_6mo_stale=_stale6(3)), deterioration_basis="depth_only"))
    assert _kinds(its) == ["deterioration_depth_only"]


def test_exit_note_none_for_bad_input():
    for bad in (None, {}, "x", 3, {"last_bar": "2026-12-02", "sessions_old": 1},
                {"last_bar": date(2026, 12, 2), "sessions_old": 0},
                {"last_bar": date(2026, 12, 2), "sessions_old": True},
                {"last_bar": date(2026, 12, 2), "sessions_old": "1"}):
        assert ba.exit_note(bad) is None


# ═════════════════ ordering, one-count, legacy ══════════════════════════════════════
def test_full_order():
    brief = {
        "sell_inputs": _si(manual_stops_unread=False, unpriced={"ZZZ": "x"},
                           stopless=[_stopless_row("ANT")], spy_6mo_stale=_stale6(1)),
        "deterioration_basis": "full",
        "risk_off_unchecked": {"text": "Risk-off de-risk check couldn't run: x.", "short": "s"},
        "premortem_unread": True,
    }
    assert _kinds(scn.items(brief)) == [
        "holding_unpriced", "no_stop", "deterioration_benchmark_stale", "risk_off",
        "premortem_unread"]
    brief["sell_inputs"]["manual_stops_unread"] = True
    assert _kinds(scn.items(brief)) == [
        "holding_unpriced", "manual_stops_unread", "deterioration_benchmark_stale", "risk_off",
        "premortem_unread"]


def test_benchmark_stale_sits_between_risk_off_and_premortem():
    brief = {"benchmark_stale": [{"leg": "spy", "last_bar": date(2026, 11, 30),
                                  "sessions_old": 2, "kept": True}],
             "risk_off_armed": True, "premortem_unread": True}
    assert _kinds(scn.items(brief)) == ["benchmark_stale", "premortem_unread"]


def test_manual_unread_plus_stopless_ant_is_one_item_and_header():
    its = scn.items(_ALL_BRIEFS["manual_fold"])
    assert len(its) == 1
    assert scn.header_short(its) == "stop check couldn't fully run"


def test_legacy_brief_adds_nothing():
    assert scn.items({}) == []
    assert scn.items({"deterioration_basis": "full"}) == []
    assert scn.items({"sell_inputs": None}) == []
    assert scn.items({"sell_inputs": "junk"}) == []
    assert scn.items({"sell_inputs": []}) == []
    assert scn.items({"sell_inputs": {}}) == []


def test_items_none_for_a_non_dict_brief():
    assert scn.items(None) is None and scn.items([]) is None and scn.items("x") is None


JUNK = [None, "", "x", 3, 2.5, True, [], {}, [None], [{}], {"a": 1}, object()]


@pytest.mark.parametrize("junk", JUNK)
def test_items_never_raises_on_junk_inside_every_input(junk):
    for key in ("manual_stops_unread", "stopless", "unpriced", "spy_6mo_stale"):
        out = scn.items({"sell_inputs": {key: junk}, "deterioration_basis": "full",
                         "premortem_unread": junk})
        assert out is None or isinstance(out, list)
    out = scn.items({"sell_inputs": junk, "premortem_unread": junk, "benchmark_stale": junk,
                     "risk_off_unchecked": junk, "deterioration_basis": junk})
    assert out is None or isinstance(out, list)


def test_items_never_raises_when_a_getter_explodes():
    class Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("x")
    assert scn.items(Boom()) is None


def test_every_kind_is_plain_text():
    seen = set()
    for brief in list(_ALL_BRIEFS.values()) + [
            _brief(_si(manual_stops_unread=True, unpriced={"A$B": "x", "<C>": "y", "D**": "z"},
                       stopless=[_stopless_row("E$"), _stopless_row("<F>", "other", None, None)]),
                   deterioration_basis="full", premortem_unread=True,
                   risk_off_unchecked={"text": "t", "short": "s"})]:
        for it in scn.items(brief):
            seen.add(it["kind"])
            for field in ("short", "text"):
                assert "$" not in it[field] and "**" not in it[field] and "<" not in it[field], it
    assert {"holding_unpriced", "manual_stops_unread", "no_stop",
            "deterioration_benchmark_stale", "premortem_unread"} <= seen
    for t in (ba.exit_note(_stale6(1)),
              ba.note([{"leg": "vix", "last_bar": date(2026, 12, 2), "sessions_old": 1,
                        "kept": True}], icon=False, trims_armed=False)):
        assert "$" not in t and "**" not in t and "<" not in t


def test_items_do_not_mutate_the_brief():
    brief = _brief(_si(manual_stops_unread=True, stopless=[_stopless_row("ANT")],
                       unpriced={"B": "x"}, spy_6mo_stale=_stale6(1)),
                   deterioration_basis="full")
    import copy
    before = copy.deepcopy(brief)
    scn.items(brief)
    assert brief == before


# ═════════════════ STALE_KINDS and the header ═══════════════════════════════════════
def test_stale_kinds():
    assert scn.STALE_KINDS == frozenset({"benchmark_stale", "deterioration_benchmark_stale"})
    assert scn.KIND_DET_BENCHMARK == "deterioration_benchmark_stale"


def _it(kind, short="s"):
    return {"kind": kind, "short": short, "text": "t"}


def test_header_one_item_is_its_own_short():
    assert scn.header_short([_it("benchmark_stale", "de-risk check read old VIX data")]) == (
        "de-risk check read old VIX data")


def test_header_all_could_not_run_is_unchanged():
    assert scn.header_short([_it("risk_off"), _it("no_stop")]) == "2 sell checks couldn't fully run"
    assert scn.header_short([_it("risk_off"), _it("no_stop"), _it("premortem_unread")]) == (
        "3 sell checks couldn't fully run")


def test_header_all_stale():
    assert scn.header_short([_it("benchmark_stale"), _it("deterioration_benchmark_stale")]) == (
        "2 sell checks read old data")


def test_header_mixed_wording():
    one_one = [_it("deterioration_depth_only"), _it("benchmark_stale")]
    assert scn.header_short(one_one) == "1 sell check couldn't fully run, 1 read old data"
    assert scn.heading(one_one) == "1 sell check couldn't fully run, 1 read old data"
    two_one = [_it("risk_off"), _it("no_stop"), _it("deterioration_benchmark_stale")]
    assert scn.header_short(two_one) == "2 sell checks couldn't fully run, 1 read old data"
    one_two = [_it("risk_off"), _it("benchmark_stale"), _it("deterioration_benchmark_stale")]
    assert scn.header_short(one_two) == "1 sell check couldn't fully run, 2 read old data"


def test_header_none_without_items():
    assert scn.header_short([]) is None and scn.header_short(None) is None


def test_mixed_header_reaches_the_signals_and_caption_lines():
    its = [_it("deterioration_depth_only"), _it("benchmark_stale")]
    cap = scn.no_trade_caption(its)
    assert cap == ("No trade calls today, but this is not an all-clear: 1 sell check couldn't "
                   "fully run, 1 read old data (see above).")
    head = scn.signals_head({"kind": "clear", "text": "ok", "note": None}, its, "ok")
    assert "today's Brief says 1 sell check couldn't fully run, 1 read old data (see" in head["text"]


# ═════════════════ stale variants: snapshot + no-alerts ═════════════════════════════
def test_snapshot_heading_unchanged_without_a_stale_item():
    its = [_it("risk_off")]
    assert scn.snapshot_lines(its)[0] == (
        "Sell checks that couldn't run today (say this in the narrative; today is not an "
        "all-clear):")


def test_snapshot_heading_stale_variant():
    its = [_it("risk_off"), _it("benchmark_stale")]
    assert scn.snapshot_lines(its)[0] == (
        "Sell checks that couldn't fully run or read old data today (say this in the "
        "narrative; today is not an all-clear):")
    assert scn.snapshot_lines(its)[1:] == ["- t", "- t"]


def test_snapshot_phrase():
    assert scn.snapshot_phrase([_it("risk_off")]) == "couldn't run"
    assert scn.snapshot_phrase(None) == "couldn't run"
    assert scn.snapshot_phrase([]) == "couldn't run"
    assert scn.snapshot_phrase([_it("risk_off"), _it("deterioration_benchmark_stale")]) == (
        "couldn't run or read old data")
    assert scn.snapshot_phrase([_it("benchmark_stale")]) == "couldn't run or read old data"
    assert scn.snapshot_phrase("junk") == "couldn't run"


def test_snapshot_context_empty_text_and_title_unchanged_without_stale():
    view = {"state": "ok", "rows": []}
    its = [_it("risk_off")]
    html = sc.section_html(view, its)
    assert ("No trades today per the Brief, but this is not an all-clear: some sell checks "
            "couldn&#x27;t run (listed below).") in html
    assert "<strong>Checks that couldn&#x27;t run</strong>" in html
    assert "read old data" not in html
    assert sc.NO_TRADES_UNCHECKED == ("No trades today per the Brief, but this is not an "
                                      "all-clear: some sell checks couldn't run (listed below).")
    assert sc.UNCHECKED_TITLE == "Checks that couldn't run"


def test_snapshot_context_stale_variant():
    view = {"state": "ok", "rows": []}
    html = sc.section_html(view, [_it("risk_off"), _it("benchmark_stale")])
    text = re.sub(r"&#x27;", "'", html)
    assert ("No trades today per the Brief, but this is not an all-clear: some sell checks "
            "couldn't run or read old data (listed below).") in text
    assert "<strong>Checks that couldn't run or read old data</strong>" in text


def test_snapshot_context_prompt_lines_use_the_stale_heading():
    lines = sc.brief_calls_lines({"state": "ok", "active": [], "aware": []}, {},
                                 lambda a: ("", "", ""),
                                 unchecked=[_it("benchmark_stale")])
    assert any("couldn't fully run or read old data today" in ln for ln in lines)


def test_no_alerts_note_stale_variant():
    its = [_it("risk_off"), _it("deterioration_benchmark_stale")]
    out = scn.no_alerts_note(("success", "ok"), its, "unchecked")
    assert out == {"text": ("No active alerts from today's signals; see the amber line above "
                            "for the sell checks that couldn't fully run or read old data."),
                   "tone": "neutral"}


def test_no_alerts_note_without_stale_is_byte_identical():
    out = scn.no_alerts_note(("success", "ok"), [_it("risk_off")], "unchecked")
    assert out == {"text": ("No active alerts from today's signals; see the amber line above "
                            "for the sell checks that couldn't run."), "tone": "neutral"}
    out = scn.no_alerts_note(("success", "ok"), [_it("risk_off")], "none")
    assert out["text"] == ("No active alerts from today's signals, but this is not an "
                           "all-clear: today's Brief says the s (see 🏠 Home).")


def test_no_alerts_note_self_contained_stale_uses_the_mixed_phrase():
    its = [_it("risk_off"), _it("benchmark_stale")]
    out = scn.no_alerts_note(("success", "ok"), its, "none")
    assert "1 sell check couldn't fully run, 1 read old data" in out["text"]


# ═════════════════ benchmark_age.note(trims_armed=False) ════════════════════════════
def _kept(leg="vix", n=1, last=date(2026, 12, 2)):
    return {"leg": leg, "last_bar": last, "sessions_old": n, "kept": True}


def test_note_default_says_only_that_the_reading_counts():
    # B-W1 review: the default is the sentence true on every surface (the email footer and the
    # posture captions print it on days with no de-risk trim); only trims_armed=True says trims.
    assert ba.note([_kept()], icon=False) == (
        "VIX's last close is from Wed Dec 2 (1 trading session old) and reads risk-off; "
        "that reading counts today.")
    assert ba.note([_kept()], icon=False) == ba.note([_kept()], icon=False, trims_armed=False)
    assert ba.note([_kept()], icon=False, trims_armed=True) == (
        "VIX's last close is from Wed Dec 2 (1 trading session old) and reads risk-off: "
        "today's de-risk trims are decided on that reading.")


def test_note_trims_not_armed_variant():
    assert ba.note([_kept()], icon=False, trims_armed=False) == (
        "VIX's last close is from Wed Dec 2 (1 trading session old) and reads risk-off; "
        "that reading counts today.")
    assert ba.note([_kept("spy", 2, date(2026, 11, 30))], trims_armed=False).endswith(
        "and reads risk-off; that reading counts today.")


def test_note_trims_not_armed_leaves_a_dropped_leg_alone():
    dropped = {"leg": "vix", "last_bar": date(2026, 12, 2), "sessions_old": 1, "kept": False}
    assert ba.note([dropped], trims_armed=False) == ba.note([dropped])


def test_kept_note_joins_a_risk_off_item_with_the_no_trim_wording():
    ro = {"text": "Risk-off de-risk check couldn't run: x.", "short": "de-risk check couldn't fully run"}
    its = scn.items({"risk_off_unchecked": ro, "benchmark_stale": [_kept()]})
    assert its[0]["text"] == ro["text"] + " " + ba.note([_kept()], icon=False, trims_armed=False)
    assert its[0]["text"].endswith("and reads risk-off; that reading counts today.")


def test_standalone_benchmark_item_says_the_trims_are_decided_on_that_reading():
    its = scn.items({"benchmark_stale": [_kept()], "risk_off_armed": True})
    assert its[0]["text"].endswith("today's de-risk trims are decided on that reading.")


# ═════════════════ benchmark_age.frame_age: the time-context matrix ═════════════════
def _frame(last, n=30, tz=None, nan_last=False):
    idx = pd.bdate_range(end=last, periods=n)
    if tz:
        idx = (idx + pd.Timedelta(days=1, hours=2)).tz_localize(tz)   # 02:00Z: next UTC date
    close = [100.0] * n
    if nan_last:
        close[-1] = float("nan")
    return pd.DataFrame({"Close": close}, index=idx)


@pytest.mark.parametrize("today,last_bar,expected", [
    (date(2026, 12, 5), date(2026, 12, 4), None),     # Sat / Fri: fresh
    (date(2026, 12, 6), date(2026, 12, 3), 1),        # Sun / Thu: 1
    (date(2026, 11, 30), date(2026, 11, 27), None),   # Mon / Fri half day: fresh
    (date(2026, 12, 24), date(2026, 12, 23), None),   # Thu half day / Wed: fresh
    (date(2026, 12, 25), date(2026, 12, 24), None),   # Fri holiday / Thu: fresh
    (date(2027, 1, 19), date(2027, 1, 15), None),     # Tue after MLK / Fri: fresh
    (date(2026, 12, 4), date(2026, 12, 3), None),     # Fri premarket / Thu close: fresh
    (date(2026, 12, 4), date(2026, 12, 4), None),     # after close with today's bar: fresh
    (date(2026, 12, 4), date(2026, 11, 30), 3),       # three sessions behind
])
def test_frame_age_matrix(today, last_bar, expected):
    out = ba.frame_age(_frame(last_bar), today=today)
    if expected is None:
        assert out is None
    else:
        assert out == {"last_bar": last_bar, "sessions_old": expected}


def test_frame_age_skips_a_trailing_nan_close():
    f = _frame(date(2026, 12, 3), nan_last=True)
    out = ba.frame_age(f, today=date(2026, 12, 4))
    assert out == {"last_bar": date(2026, 12, 2), "sessions_old": 1}
    assert f.index[-2].date() == date(2026, 12, 2)
    f2 = _frame(date(2026, 12, 2), nan_last=True)       # last clean close is Tue 12-01
    assert ba.frame_age(f2, today=date(2026, 12, 4)) == {
        "last_bar": f2.index[-2].date(), "sessions_old": 2}


def test_frame_age_dst_change_uses_et_dates():
    # 2027-03-14 spring forward. A bar stamped 02:00Z is the previous ET evening.
    after = _frame(date(2027, 3, 15), tz="UTC")
    assert ba.frame_age(after, today=date(2027, 3, 17)) == {
        "last_bar": date(2027, 3, 15), "sessions_old": 1}
    assert ba.frame_age(after, today=date(2027, 3, 16)) is None


def test_frame_age_range_index_is_undated():
    flat = pd.DataFrame({"Close": [100.0] * 30})
    assert ba.frame_age(flat, today=date(2026, 12, 4)) is None


@pytest.mark.parametrize("bad", [None, "x", 3, pd.DataFrame(), pd.DataFrame({"Open": [1.0]}), object()])
def test_frame_age_none_for_junk_frames(bad):
    assert ba.frame_age(bad, today=date(2026, 12, 4)) is None


def test_frame_age_none_for_a_bad_today():
    assert ba.frame_age(_frame(date(2026, 12, 2)), today=None) is None
    assert ba.frame_age(_frame(date(2026, 12, 2)), today="garbage") is None


def test_frame_age_is_not_a_regime_leg():
    assert "spy_6mo" not in ba._LEGS and ba._LEGS == ("spy", "vix")


# ═════════════════ young_holding_stop.stopless ══════════════════════════════════════
def _unavail(ticker, bars=3, need=15):
    from stock_analyzer import held_stop_wiring as hw
    r = hw.unavailable_result(
        ticker, f"No stop could be built: only {bars} completed bars (need {need}).")
    return {**r, "bars": bars, "need": need}


def _auto(stop=100.0):
    return {"ticker": "X", "stop": stop, "basis": "full", "label": "Trailing Stop", "note": "",
            "bars": None, "need": None}


def test_stopless_short_history_row():
    out = y.stopless({"ANT": _unavail("ANT", 3, 15)}, {})
    assert out == [{"ticker": "ANT", "reason": "short_history", "bars": 3, "need": 15}]


def test_stopless_skips_auto_and_manual_rows():
    held = {"ANT": _unavail("ANT"), "AUTO": _auto(), "MAN": _unavail("MAN")}
    out = y.stopless(held, {"MAN": {"stop_price": 50.0}})
    assert [r["ticker"] for r in out] == ["ANT"]


def test_stopless_manual_none_treats_every_no_auto_stop_row_as_stopless():
    held = {"ANT": _unavail("ANT"), "MAN": _unavail("MAN")}
    assert [r["ticker"] for r in y.stopless(held, None)] == ["ANT", "MAN"]


def test_stopless_other_reason_has_no_counts_when_the_result_carries_none():
    from stock_analyzer import held_stop_wiring as hw
    out = y.stopless({"ZZZ": hw.unavailable_result("ZZZ", "No price history.")}, {})
    assert out == [{"ticker": "ZZZ", "reason": "other", "bars": None, "need": None}]


def test_stopless_sorted_by_ticker_and_same_rows_as_the_home_warning():
    held = {"BBB": _unavail("BBB"), "AAA": _unavail("AAA")}
    out = y.stopless(held, {})
    assert [r["ticker"] for r in out] == ["AAA", "BBB"]
    assert [r["ticker"] for r in out] == [r["ticker"] for r in y.split_stop_rows(held, {})["none"]]


@pytest.mark.parametrize("junk", [None, "x", 3, [], [None], {"A": None}, {"": {}}, object()])
def test_stopless_never_raises_on_junk(junk):
    out = y.stopless(junk, junk)
    assert isinstance(out, list)


def test_stopless_failure_returns_empty_list(monkeypatch):
    monkeypatch.setattr(y, "split_stop_rows", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    assert y.stopless({"A": {}}, {}) == []


# ═════════════════ home_risk_synthesis.chip_after_sell_checks ═══════════════════════
_LABELS = [("All Clear", "#00C851"), ("Monitor", "#ffbb33"), ("Action Required", "#ff4444"),
           ("Check Incomplete", "#9ca3af"), ("Something Else", "#123456")]
_ITS = [_it("risk_off")]


@pytest.mark.parametrize("label,color", _LABELS)
@pytest.mark.parametrize("its,offline", [([], False), (_ITS, False), (None, False), ([], True),
                                         (_ITS, True), (None, True)])
def test_chip_only_all_clear_changes(label, color, its, offline):
    out = hrs.chip_after_sell_checks(label, color, its, brief_offline=offline)
    if label == "All Clear" and (offline or its is None or its):
        assert out == (hrs.RISK_BANNER_INCOMPLETE_LABEL, hrs.RISK_BANNER_INCOMPLETE_COLOR)
        assert out == ("Check Incomplete", "#9ca3af")
    else:
        assert out == (label, color)


def test_chip_all_clear_stays_when_the_brief_is_online_and_clean():
    assert hrs.chip_after_sell_checks("All Clear", "#00C851", [], brief_offline=False) == (
        "All Clear", "#00C851")


def test_chip_junk_items_that_header_short_ignores_do_not_step_down():
    assert hrs.chip_after_sell_checks("All Clear", "#00C851", [{"x": 1}, "j"],
                                      brief_offline=False) == ("All Clear", "#00C851")


def test_chip_never_raises():
    assert hrs.chip_after_sell_checks(None, None, _ITS, brief_offline=False) == (None, None)
    out = hrs.chip_after_sell_checks("All Clear", "#00C851", object(), brief_offline=False)
    assert isinstance(out, tuple) and len(out) == 2


def test_chip_brief_offline_is_keyword_only():
    with pytest.raises(TypeError):
        hrs.chip_after_sell_checks("All Clear", "#00C851", [], False)


def test_chip_leaves_the_record_label_and_classifier_alone():
    # classify_risk_banner / risk_banner_record_label are untouched: a verified clean book is
    # still "All Clear" there; only the render-time step-down changes the chip.
    sig = hrs.classify_risk_banner.__code__.co_varnames
    assert "its" not in sig and "brief_offline" not in sig


# ═════════════════ C2: daily_briefing ═══════════════════════════════════════════════
def _bdb(**kw):
    args = dict(port_df=make_port_df([{"ticker": "AAA", "weight": 10.0, "sector": "Tech",
                                        "shares": 10, "price": 100.0, "score": 70.0}]),
                alert_list=[], risk_recs=[], news_items=[], macro_events=[], held_data={},
                scanner_results=None, portfolio_value=100_000.0, today=date(2026, 12, 3),
                market_context={"tone": "bull"})
    args.update(kw)
    return dbr.build_daily_briefing(**args)


def test_brief_sell_inputs_none_by_default():
    assert _bdb()["sell_inputs"] is None


def test_brief_echoes_sell_inputs_unchanged():
    si = _si(manual_stops_unread=True, stopless=[_stopless_row("ANT")])
    out = _bdb(sell_inputs=si)
    assert out["sell_inputs"] is si


def test_brief_sell_inputs_changes_no_card():
    base = _bdb()
    withs = _bdb(sell_inputs=_si(manual_stops_unread=True, unpriced=None,
                                 stopless=[_stopless_row("ANT")], spy_6mo_stale=_stale6(1)))
    for k in base:
        if k != "sell_inputs":
            assert withs[k] == base[k], k


def test_brief_premortem_unread_app_shape():
    # app shape: trades_df None, strict read failed
    assert _bdb(trades_df=None, trades_unread=True)["premortem_unread"] is True


def test_brief_premortem_unread_cron_shape():
    # cron shape: an empty frame handed over with trades_unread=True
    assert _bdb(trades_df=pd.DataFrame(), trades_unread=True)["premortem_unread"] is True


def test_brief_premortem_unread_false_for_the_legacy_shape():
    assert _bdb(trades_df=None, trades_unread=False)["premortem_unread"] is False
    assert _bdb()["premortem_unread"] is False


def test_brief_premortem_unread_false_for_an_empty_book():
    empty = make_port_df([])
    assert _bdb(port_df=empty, trades_df=None, trades_unread=True)["premortem_unread"] is False


def test_brief_premortem_unread_false_when_the_journal_read_fine():
    trades = pd.DataFrame({"ticker": ["AAA"], "action": ["BUY"],
                           "traded_at": ["2026-11-01T15:00:00+00:00"],
                           "shares": [10], "price": [90.0]})
    assert _bdb(trades_df=trades)["premortem_unread"] is False
    assert _bdb(trades_df=pd.DataFrame())["premortem_unread"] is False   # a real empty log


def test_brief_premortem_unread_true_for_a_frame_that_cannot_be_parsed():
    junk = pd.DataFrame({"ticker": ["AAA"], "shares": [10]})            # no traded_at / action
    assert _bdb(trades_df=junk)["premortem_unread"] is True


def test_brief_premortem_unread_feeds_the_notice():
    out = _bdb(trades_df=None, trades_unread=True)
    assert "premortem_unread" in _kinds(scn.items(out))
    assert "premortem_unread" not in _kinds(scn.items(_bdb()))


def test_docstring_names_the_new_kwarg_and_key():
    doc = dbr.build_daily_briefing.__doc__
    assert "sell_inputs" in doc and "premortem_unread" in doc

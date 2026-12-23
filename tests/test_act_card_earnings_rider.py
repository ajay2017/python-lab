"""R4 C7 (docs/plans/r4-sell-cards.md §1 #6 EarnCardDroppedUnderCover, #12 Tidy 2-3, §3 C7):

* the earnings-week card an Act reduce covers is dropped, but its Trigger and its
  rating-change line ride on the Act card as `earnings_rider` (`act_trim_fold`);
* a folded deterioration trim states ONE size (the "is a reasonable floor" head goes);
* the Q7 floor's `trim_dollars` is None, not 0.0, at a Price of 0;
* the Tune-up same-name settle carries a dropped ceiling card's `earnings_note` onto the
  kept beta card, once.
"""
import ast
import copy
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

import stock_analyzer.daily_briefing as db
from stock_analyzer import act_trim_fold as fold_mod
from stock_analyzer import brief_trim_merge
from stock_analyzer import standing_trim_settle as sts
from stock_analyzer.constants import DETERIORATION_TRIM_SUGGESTED_PCT, WEAK_CONVICTION_SCORE
from tests._ast_cache import shared_tree, source_segment
from tests.conftest import make_port_df
from tests.test_act_trim_fold import (
    _DET, _TODAY, _act, _book, _earn, _run, _stop, _weak,
)

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_TRIG = "Beat → re-enter post-print if composite holds; Miss → the stop (12.0% below) sits beyond the ±6.0% expected move on the rest."
_TRIG_NRE = "Miss → the stop (12.0% below) sits beyond the ±6.0% expected move on the rest."
_FLAG = "Analyst ratings: net -2 (flagged to watch)."


def _carriers(it, label="in 3d", trig=_TRIG, nre=_TRIG_NRE, flag=_FLAG):
    """The earnings card as `_review_list` builds it: Trigger carriers + flag line."""
    if trig is not None:
        it["_u6_trigger_trimmed"] = trig
    if nre is not None:
        it["_u6_trigger_trimmed_no_reentry"] = nre
    if flag is not None:
        it["revision_flag_line"] = flag
    it["_fold_label"] = label
    return it


def _earn_trim(shares, **kw):
    return _carriers(_earn(shares), **kw)


def _earn_watch(**kw):
    it = {"priority": "low", "icon": "📅", "ticker": "AAA", "headline": "earnings in 3d",
          "action": {"type": "WATCH"}, "why": "w", "trigger": "own watch trigger",
          "weight": 11.0, "_u6_kind": "earnings", fold_mod.FOLD_KEY: "AAA"}
    return _carriers(it, **kw)


def _fold(items, act, extra=None):
    return fold_mod.fold_with_riders(items, act, extra)


# ------------------------------------------------------------------ the rider

def test_unsized_sell_and_an_earnings_watch_leave_the_rider_and_drop_the_watch():
    items = [_stop(False), _earn_watch()]
    out, payloads, riders = _fold(items, [_act("sell_signal")])
    assert payloads == {}
    assert riders == {"AAA": {"label": "in 3d", "trigger": _TRIG_NRE, "revision_flag_line": _FLAG}}
    assert [i for i in out if (i.get("action") or {}).get("type") == "WATCH"] == []


def test_a_deterioration_trim_whose_own_count_wins_leaves_the_rider():
    items = [_stop(False), _earn_trim(25)]
    out, payloads, riders = _fold(items, [_act("deterioration_trim", 40)])
    assert payloads == {}
    assert riders["AAA"]["trigger"] == _TRIG_NRE and riders["AAA"]["label"] == "in 3d"
    assert [i for i in out if (i.get("action") or {}).get("reason_key") == "earnings"] == []


def test_when_the_earnings_trim_wins_it_is_min_trim_and_the_rider_still_rides():
    items = [_stop(False), _earn_trim(30)]
    out, payloads, riders = _fold(items, [_act("deterioration_trim", 10)])
    # the sizing text is exactly what it was before C7
    assert payloads["AAA"]["directive_tail"] == (
        " At minimum, trim 14.0% → 10.0% before the earnings report (30 shares).")
    assert payloads["AAA"]["why_tail"].startswith(" Earnings in 3d: the earnings-week rule trims")
    assert riders["AAA"]["trigger"] == _TRIG_NRE


def test_fold_keeps_its_two_value_return():
    res = fold_mod.fold([_stop(False), _earn_trim(25)], [_act("sell_signal")])
    assert isinstance(res, tuple) and len(res) == 2
    assert res[1] == {} or "AAA" in res[1]


@pytest.mark.parametrize("drop,keys", [
    (("_u6_trigger_trimmed", "_u6_trigger_trimmed_no_reentry"), {"label", "revision_flag_line"}),
    (("revision_flag_line",), {"label", "trigger"}),
    (("_fold_label",), {"trigger", "revision_flag_line"}),
])
def test_a_missing_part_is_left_out_never_none_or_nan(drop, keys):
    it = _earn_watch()
    for k in drop:
        it.pop(k)
    _, _, riders = _fold([it], [_act("sell_signal")])
    assert set(riders["AAA"]) == keys
    for v in riders["AAA"].values():
        assert v.strip() and v not in ("None", "nan")


def test_a_blank_label_is_left_out():
    it = _earn_watch(label="  ")
    _, _, riders = _fold([it], [_act("sell_signal")])
    assert set(riders["AAA"]) == {"trigger", "revision_flag_line"}


def test_nothing_to_say_means_no_rider():
    it = _earn_watch(trig=None, nre=None, flag=None)
    _, _, riders = _fold([it], [_act("sell_signal")])
    assert riders == {}


def test_a_watch_trigger_is_never_carried_when_the_covered_carrier_is_missing():
    it = _earn_watch(trig=None, nre=None)          # has only its own (Watch-variant) trigger
    _, _, riders = _fold([it], [_act("sell_signal")])
    assert "trigger" not in riders["AAA"]
    assert "own watch trigger" not in str(riders)


def test_the_rider_trigger_never_offers_a_re_entry_with_or_without_a_weak_large_card():
    # The kept card is always a sale, so the "re-enter post-print" variant is never read.
    for items in ([_stop(False), _earn_trim(25)], [_stop(False), _earn_trim(25), _weak(25)],
                  [_stop(False), _earn_watch()]):
        for act in (_act("deterioration_trim", 40), _act("sell_signal")):
            _, _, riders = _fold(items, [act])
            assert riders["AAA"]["trigger"] == _TRIG_NRE
            assert "re-enter" not in str(riders)


def test_a_missing_no_reentry_carrier_leaves_the_trigger_out_never_the_re_entry_one():
    it = _earn_watch(nre=None)                       # only the re-entry carrier is present
    _, _, riders = _fold([it], [_act("sell_signal")])
    assert "trigger" not in riders["AAA"]
    assert "re-enter" not in str(riders)


@pytest.mark.parametrize("kind", ["sell_signal", "deterioration_trim"])
def test_built_rider_text_never_says_re_enter_for_either_kind(kind):
    act, _, _ = _run(kind, 11.0, days=3, n_trim=(25 if kind == "deterioration_trim" else None))
    rider = act[0][fold_mod.RIDER_KEY]
    assert rider["trigger"]
    assert "re-enter" not in " ".join(str(v) for v in rider.values()).lower()
    line, flag = fold_mod.rider_lines(act[0])
    assert "re-enter" not in (line or "").lower() and "re-enter" not in (flag or "").lower()


def test_a_full_exit_or_no_partial_act_card_folds_nothing_and_gets_no_rider():
    for kind in ("stop_breach", "deterioration_exit"):
        items = [_stop(False), _earn_trim(25)]
        out, payloads, riders = _fold(items, [_act(kind)])
        assert payloads == {} and riders == {}
        assert any((i.get("action") or {}).get("reason_key") == "earnings" for i in out)
    _, _, riders = _fold([_earn_trim(25)], [])
    assert riders == {}


def test_inputs_are_never_mutated_and_the_label_is_the_dropped_cards_own_string():
    # Friday build for a Monday report: the label is whatever the dropped card showed.
    items = [_stop(False), _earn_watch(label="Mon Dec 8")]
    before = copy.deepcopy(items)
    _, _, riders = _fold(items, [_act("sell_signal")])
    assert items == before
    assert riders["AAA"]["label"] == "Mon Dec 8"
    line, flag = fold_mod.rider_lines({fold_mod.RIDER_KEY: riders["AAA"]})
    assert line == f"Earnings Mon Dec 8: {_TRIG_NRE}" and flag == _FLAG


def test_apply_rider_writes_clean_text_only_and_rejects_empty():
    act = _act("sell_signal")
    assert fold_mod.apply_rider(act, {"label": "in 3d", "trigger": " t ", "revision_flag_line": ""})
    assert act[fold_mod.RIDER_KEY] == {"label": "in 3d", "trigger": "t"}
    bare = _act("sell_signal")
    assert not fold_mod.apply_rider(bare, {"label": "in 3d"})
    assert fold_mod.RIDER_KEY not in bare
    assert not fold_mod.apply_rider(None, {"trigger": "t"})
    assert not fold_mod.apply_rider(bare, None)


def test_rider_lines_never_print_none_or_nan():
    assert fold_mod.rider_lines({}) == (None, None)
    assert fold_mod.rider_lines({fold_mod.RIDER_KEY: "bad"}) == (None, None)
    assert fold_mod.rider_lines({fold_mod.RIDER_KEY: {"trigger": "t"}}) == ("Earnings: t", None)
    assert fold_mod.rider_lines({fold_mod.RIDER_KEY: {"revision_flag_line": "f"}}) == (None, "f")
    e, f = fold_mod.rider_lines({fold_mod.RIDER_KEY: {"label": None, "trigger": float("nan")}})
    assert e is None and f is None


# ------------------------------------------------------------------ the wiring

def test_review_list_puts_the_rider_on_the_act_card_and_drops_the_earnings_watch():
    act, rev, _ = _run("sell_signal", 11.0, days=3)
    assert [i for i in rev if i.get("ticker") == "AAA"
            and (i.get("headline") or "").startswith("earnings")] == []
    rider = act[0][fold_mod.RIDER_KEY]
    assert rider["label"] == "in 3d" and rider["trigger"]
    assert "None" not in str(rider) and "nan" not in str(rider)


def test_a_full_exit_card_gets_no_rider_end_to_end():
    act, _, _ = _run("stop_breach", 11.0, days=3)
    assert fold_mod.RIDER_KEY not in act[0]


# ------------------------------------------------------------------ Tidy (3): Price 0

def test_a_price_of_zero_gives_the_floor_no_dollar_figure():
    rows = [{"ticker": "AAA", "weight": 11.0, "score": 70.0, "price": 0.0, "shares": 100,
             "pnl_pct": 0.0, "gap_to_stop": None, "stop": 90.0}]
    rows += [{"ticker": f"F{i}", "weight": 2.0} for i in range(14)]
    act = [_act("sell_signal")]
    db._review_list(make_port_df(rows), [], [], {}, _TODAY, portfolio_value=100_000.0,
                    act_today=act, deterioration=[{**_DET, "price": 0.0}])
    mt = act[0]["min_trim"]
    assert mt["reason_key"] == "deterioration_floor" and mt["trim_dollars"] is None


def test_a_real_price_still_gives_the_floor_its_dollars():
    act, _, _ = _run("sell_signal", 11.0, days=None, det=[_DET])
    assert act[0]["min_trim"]["trim_dollars"] is not None
    assert act[0]["min_trim"]["trim_dollars"] > 0


# ------------------------------------------------------------------ Tidy (2): one size

def _det_card(shares=100):
    port_df = make_port_df([{"ticker": "ZZZ"}])
    item = {"tier": "TRIM", "ticker": "ABC", "shares": shares,
            "dd_from_peak_pct": -12.0, "peak": 10.0, "trend_ma": 50, "below_ma_count": 3,
            "rel_strength": -2.0, "trim_floor": 10.0, "exit_floor": 20.0, "pnl_pct": -5.0,
            "weight_pct": 2.0, "price": 95.5}
    return db._act_today(port_df, [], [], [], [], _TODAY, deterioration=[item])[0]


def test_the_built_deterioration_trim_keeps_todays_directive_and_carries_a_size_free_twin():
    card = _det_card()
    assert "an approximate" in card["directive"] and "is a reasonable floor" in card["directive"]
    twin = card[fold_mod.FOLDED_DIRECTIVE_KEY]
    assert "reasonable floor" not in twin and "approximate" not in twin
    assert f"{DETERIORATION_TRIM_SUGGESTED_PCT:.0f}%" not in twin
    assert " of 100 shares" not in twin and twin.startswith("Trim into the weakness.")
    assert "$10.00 peak" in twin and twin.endswith("lagging the market.")


def test_the_size_free_twin_shares_its_tail_with_the_built_directive():
    card = _det_card()
    head, built_tail = card["directive"].split(" is a reasonable floor.", 1)
    twin_head, twin_tail = card[fold_mod.FOLDED_DIRECTIVE_KEY].split("Trim into the weakness.", 1)
    assert head.startswith("Trim into the weakness") and twin_head == ""
    assert built_tail.startswith(" Down ") and built_tail == twin_tail
    # a sub-share or unknown-quantity clause variant keeps the same shared tail
    for sh in (0, 3, 0.5):
        c = _det_card(shares=sh)
        assert c[fold_mod.FOLDED_DIRECTIVE_KEY].split("Trim into the weakness.", 1)[1] ==             c["directive"].split(" is a reasonable floor.", 1)[1]


def test_a_folded_deterioration_trim_states_one_size():
    card = _det_card()
    n_own = card["trim_shares"]
    payload = {"trim_shares": 50, "trim_dollars": None, "from_weight": 20.0,
               "target_weight": 10.0, "reason_key": "earnings",
               "directive_tail": " At minimum, trim 20.0% → 10.0% before the earnings report (50 shares).",
               "why_tail": ""}
    assert fold_mod.apply_payload(card, payload)
    assert "reasonable floor" not in card["directive"] and "approximate" not in card["directive"]
    assert card["directive"].endswith("(50 shares).")
    assert len(re.findall(r"\(\d+ (?:of \d+ )?shares?\)", card["directive"])) == 1
    assert card["trim_shares"] == n_own                      # the cover count is untouched
    assert card["reason"] == f"{card['directive']} {card['why']}".strip()


def test_an_unfolded_deterioration_trim_keeps_todays_text_and_a_sell_is_unchanged():
    card = _det_card()
    before = card["directive"]
    # no payload applied -> nothing rewrites it
    assert card["directive"] == before and "reasonable floor" in before
    # SellSignalEitherOr: a Sell-signal trim is sized now, so a fold starts from its size-free twin
    # like a deterioration trim (it used to ignore the twin: the old Sell directive had no size)
    sell = _act("sell_signal")
    sell["directive"] = "Trim 5 of 20 shares of AAA: its composite score is in the Sell zone."
    sell[fold_mod.FOLDED_DIRECTIVE_KEY] = "Trim AAA: its composite score is in the Sell zone."
    fold_mod.apply_payload(sell, {"trim_shares": 5, "directive_tail": " Tail.", "why_tail": ""})
    assert sell["directive"] == "Trim AAA: its composite score is in the Sell zone. Tail."


def test_a_blank_twin_falls_back_to_the_built_directive():
    card = _act("deterioration_trim", 25)
    card["directive"] = "Built."
    card[fold_mod.FOLDED_DIRECTIVE_KEY] = "  "
    fold_mod.apply_payload(card, {"trim_shares": 40, "directive_tail": " Tail.", "why_tail": ""})
    assert card["directive"] == "Built. Tail."


# ------------------------------------------------------------------ the C2 sibling

def _beta(n, subject="AAA"):
    return {"type": "beta", "subject": subject, "trim_shares": n, "title": "Beta"}


def _ceiling(n, note, subject="AAA"):
    c = {"type": "single_name_concentration", "subject": subject, "trim_shares": n,
         "title": "Concentration", "root_tickers": [{"ticker": subject}]}
    if note is not None:
        c["earnings_note"] = note
    return c


def test_a_dropped_ceiling_cards_earnings_note_rides_on_the_kept_beta_card_once():
    res = sts.settle_same_name([_ceiling(10, "Earnings in 3d: the standing trim applies."),
                                _beta(40)])
    assert [c["type"] for c in res["cards"]] == ["beta"]
    assert res["cards"][0]["earnings_note"] == "AAA: Earnings in 3d: the standing trim applies."
    assert len(res["notes"]) == 1
    assert "Earnings in 3d" not in res["notes"][0]            # not repeated in the drop note
    flat = str(res["cards"]) + str(res["notes"])
    assert flat.count("the standing trim applies") == 1


def test_the_carried_note_is_prefixed_with_its_subject_only_on_the_copy():
    ceil = _ceiling(10, "note", subject="MSFT")
    res = sts.settle_same_name([ceil, _beta(40, subject="MSFT")])
    assert res["cards"][0]["earnings_note"] == "MSFT: note"
    assert ceil["earnings_note"] == "note"                   # the ceiling card's own note is as built


def test_the_kept_cards_own_earnings_note_is_never_overwritten():
    beta = {**_beta(40), "earnings_note": "own note"}
    res = sts.settle_same_name([_ceiling(10, "dropped note"), beta])
    assert res["cards"][0]["earnings_note"] == "own note"


@pytest.mark.parametrize("note", [None, "", "  ", 5])
def test_no_note_no_carry(note):
    res = sts.settle_same_name([_ceiling(10, note), _beta(40)])
    assert "earnings_note" not in res["cards"][0]


def test_a_kept_ceiling_card_and_a_dropped_beta_card_are_unchanged():
    ceil = _ceiling(40, "note stays on its own card")
    res = sts.settle_same_name([_beta(10), ceil])
    assert res["cards"] == [ceil]
    both = sts.settle_same_name([_ceiling(None, "n"), _beta(None)])   # sizes unknown: both stay
    assert len(both["cards"]) == 2
    assert "earnings_note" not in both["cards"][1]
    assert "same_name_note" in both["cards"][0] and "same_name_note" in both["cards"][1]


def test_the_settle_does_not_mutate_its_input():
    cards = [_ceiling(10, "n1"), _beta(40)]
    before = copy.deepcopy(cards)
    sts.settle_same_name(cards)
    assert cards == before


# ------------------------------------------------------------------ app.py pins

def _app_src():
    return (ROOT / "app.py").read_text(encoding="utf-8")


def _render_act_card_src():
    tree = shared_tree(ROOT / "app.py")
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_render_act_card":
            return source_segment(_app_src(), node)
    raise AssertionError("_render_act_card not found")


def test_render_act_card_reads_the_rider_through_the_pure_helper_and_escapes_it():
    src = _render_act_card_src()
    assert "act_trim_fold.rider_lines(_db_item)" in src
    assert "_safe_html(_db_er_line)" in src and "_safe_html(_db_er_flag)" in src
    assert "📅 {_safe_html(_db_er_line)}" in src and "⚑ {_safe_html(_db_er_flag)}" in src


def test_the_summary_act_rows_render_the_rider_as_their_own_escaped_lines():
    src = _app_src()
    i = src.index("act_trim_fold.rider_lines(_it)")
    seg = src[i - 200:i + 900]
    assert "📅 {_safe_html(_sm_er_line)}" in seg and "⚑ {_safe_html(_sm_er_flag)}" in seg
    assert "+ _sm_er_html" in src[i:i + 4000]


def test_the_helper_reads_the_rider_key():
    src = (ROOT / "stock_analyzer" / "act_trim_fold.py").read_text(encoding="utf-8")
    assert 'RIDER_KEY = "earnings_rider"' in src
    m = re.search(r"def rider_lines\(.*?\n\n\n", src, re.S)
    assert m and "act_item.get(RIDER_KEY)" in m.group(0)


def test_schema_version_keeps_the_c7_reason_in_its_history():
    # 57 by R4 C7; R4 C8 bumped it to 58 and prepended its own reason, so C7's now follows "was 57:".
    src = _app_src()
    line = next(l for l in src.splitlines() if "_SYNTH_SCHEMA_VER = " in l and "bumped:" in l)
    assert line.strip().startswith("_SYNTH_SCHEMA_VER = 79  # bumped: ")
    assert "; was 57: a folded Act card carries earnings_rider" in line
    assert "; was 56: a Brief item that took a negative-news fold carries news_fold_note" in line
    assert "R4 C7" in line

"""ClusterWeightUncapped C4a: the correlated-group line and the pair lines state the group cap's call.

`cluster_watch.group_line` renders the group cap's own read (the dict `group_cap.read` returns) as
plain text for 🏠 Home's Notices and the 🕸 Correlation Clusters tab; `cluster_watch.pair_line` states
"no trim on this pair" on the Signals and Risk Analysis pair cards (docs/plans/cluster-weight-b-c.md
section 9 strings, section 10 C4, section 11 test 14). The thresholds in the text come from constants.

No app.py import: AST / text only, parsed through `tests._ast_cache.shared_tree` inside the tests.
"""
from __future__ import annotations

import ast
import pathlib
import re

import pytest

from stock_analyzer import cluster_watch as cw
from stock_analyzer.constants import (
    CORR_DANGER_PAIRS_THRESHOLD,
    CORR_HIGH_PAIRS_THRESHOLD,
    CORR_MIN_OBS_TRUSTED,
    GROUP_CEILING,
)
from stock_analyzer.pair_add_gate import describe_reason
from tests._ast_cache import shared_tree

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP_PY = _ROOT / "app.py"

HEAD = "🕸 Correlated-group cap:"
TAIL = (" No group trim: the app sells on stops, Sell calls and the sector and single-name caps, "
        "not on group weight.")
CAP = 35.0


def _comp(tickers, lo):
    return {"tickers": list(tickers), "lo": lo}


def _read(components, *, unmeasured=(), as_of="2026-12-18", cap=CAP, need=CORR_MIN_OBS_TRUSTED):
    """A hand-built `group_cap.read` ok-dict (components already sorted lo desc, None last)."""
    comps = list(components)
    out = {
        "state": "ok",
        "as_of": as_of,
        "need": need,
        "components": comps,
        "groups": [i for i, c in enumerate(comps) if len(c["tickers"]) >= 2],
        "unmeasured": list(unmeasured),
    }
    if cap is not None:
        out["cap"] = cap
    return out


def _um(ticker, reason="short_history", n=14):
    return {"ticker": ticker, "reason": reason, "n_returns": n, "weight": 2.0}


GROUP3 = ["ANT", "CRWD", "OKTA"]
UNDER = ("🕸 Correlated-group cap: ANT, CRWD, OKTA move together and are 31.8% of your holdings "
         "(linked as of the Fri Dec 18 close; weights at today's prices), under your 35% group cap. "
         "No add to these three is held for group weight today; any size Grow Today gives one of "
         "them, and any size Grow Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email gives a new buy that moves with them, keeps "
         "the group at or under 35% after the trade; a new buy is held when the "
         "holdings it moves with together reach 35%, or when its link to them can't be measured."
         + TAIL)
OVER = ("🕸 Correlated-group cap: ANT, CRWD, OKTA move together and are 36.2% of your holdings "
        "(linked as of the Fri Dec 18 close; weights at today's prices), at or above your 35% group "
        "cap. No adds to these three and no new buy that moves with them today; buys reopen when "
        "the group is under 35%." + TAIL)


# -- states 6 / 7: a firm group ----------------------------------------------------------------
def test_under_cap_example_exact():
    assert cw.group_line(_read([_comp(GROUP3, 31.8), _comp(["SPY"], 5.0)])) == UNDER


def test_over_cap_example_exact():
    assert cw.group_line(_read([_comp(GROUP3, 36.2)])) == OVER


def test_boundary_exactly_at_cap_is_over_and_just_under_is_under():
    at = cw.group_line(_read([_comp(GROUP3, CAP)]))
    assert "at or above your 35% group cap. No adds to these three" in at
    just_under = cw.group_line(_read([_comp(GROUP3, CAP - 0.05)]))
    assert "under your 35% group cap. No add to these three is held" in just_under
    assert "No adds to these" not in just_under


def test_cap_comes_from_the_read_and_falls_back_to_the_constant():
    t40 = cw.group_line(_read([_comp(GROUP3, 41.0)], cap=40.0))
    assert "at or above your 40% group cap" in t40 and "under 40%" in t40
    missing = cw.group_line(_read([_comp(GROUP3, 31.8)], cap=None))
    assert f"under your {GROUP_CEILING:g}% group cap" in missing


def test_member_count_words():
    words = {2: "two", 3: "three", 4: "four", 5: "five", 9: "nine", 10: "ten", 11: "11"}
    for n, w in words.items():
        names = [f"T{i:02d}" for i in range(n)]
        assert f"No adds to these {w} and" in cw.group_line(_read([_comp(names, 40.0)]))


def test_missing_as_of_drops_the_link_date():
    t = cw.group_line(_read([_comp(GROUP3, 31.8)], as_of=None))
    assert "(weights at today's prices), under your 35%" in t
    assert "linked as of" not in t


def test_one_other_group_appended_before_the_tail():
    t = cw.group_line(_read([_comp(GROUP3, 36.2), _comp(["A", "B"], 9.04)]))
    assert t.endswith(" Another group: A, B (9.0%)." + TAIL)
    assert t.count("Another group") == 1


def test_other_groups_carry_their_own_decision():
    comps = [_comp(["ANT", "CRWD"], 36.2), _comp(["A", "B"], 9.04), _comp(["C", "D"], None)]
    t = cw.group_line(_read(comps))
    assert t.endswith(" Other groups: A, B (9.0%); C, D (no add decision: weight couldn't be read)." + TAIL)
    # an over-cap group beside the top group (here the top is over too) says adds are held
    comps = [_comp(["ANT", "CRWD"], 40.0), _comp(["A", "B"], 35.0)]
    t = cw.group_line(_read(comps))
    assert t.endswith(" Another group: A, B (35.0%, at or above your 35% cap: adds held)." + TAIL)


def test_several_other_groups_and_an_unreadable_weight():
    comps = [_comp(GROUP3, 31.8), _comp(["A", "B"], 9.04), _comp(["C", "D"], None)]
    t = cw.group_line(_read(comps))
    assert t.endswith(" Other groups: A, B (9.0%); C, D (no add decision: weight couldn't be read)." + TAIL)


@pytest.mark.parametrize("as_of,expected", [
    ("2027-03-12", "the Fri Mar 12 close"),     # the day before the spring DST change
    ("2026-12-24", "the Thu Dec 24 close"),
    ("2026-12-18", "the Fri Dec 18 close"),
])
def test_as_of_is_printed_as_a_weekday_close(as_of, expected):
    assert expected in cw.group_line(_read([_comp(GROUP3, 31.8)], as_of=as_of))
    assert f"(as of {expected})" in cw.group_line(_read([], as_of=as_of))


# -- state 5: top group weight unreadable -------------------------------------------------------
def test_top_group_weight_unreadable():
    assert cw.group_line(_read([_comp(["ANT", "CRWD"], None)])) == (
        f"{HEAD} no buy or add decision for ANT, CRWD today: they move together, but their "
        "combined weight couldn't be read.")


NO_GROUP_TAIL = (", so no add is held for group weight today; a new buy is held when the holdings it "
                 "moves with together reach 35%, or when its links can't be measured. Any size "
                 "Grow Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email gives a new buy keeps the holdings it moves with at or under "
                 "35% after the trade.")


# -- state 4: no group ---------------------------------------------------------------------------
def test_no_group_with_and_without_as_of():
    base = f"{HEAD} no two holdings have a correlation of {CORR_HIGH_PAIRS_THRESHOLD:.2f} or more"
    assert cw.group_line(_read([_comp(["ANT"], 10.0)])) == (
        base + " (as of the Fri Dec 18 close)" + NO_GROUP_TAIL)
    assert cw.group_line(_read([_comp(["ANT"], 10.0)], as_of=None)) == (
        base + NO_GROUP_TAIL)
    assert cw.group_line(_read([_comp(["ANT"], 10.0)], as_of="not a date")) == (
        base + NO_GROUP_TAIL)


# -- state 3: a holding that can't be measured ---------------------------------------------------
def test_one_short_history_holding_clears_when_it_has_the_returns():
    t = cw.group_line(_read([_comp(["ANT"], 10.0)], unmeasured=[_um("SPCX")]))
    assert t == (f"{HEAD} no buy or add decision today. SPCX can't be measured yet (14 daily returns, "
                 f"{CORR_MIN_OBS_TRUSTED} needed), and until it can, it could belong to any group."
                 f" Clears when SPCX has {CORR_MIN_OBS_TRUSTED} daily returns.")


def test_several_unmeasured_holdings_each_with_its_clause():
    um = [_um("SPCX"), _um("NEWCO", n=3)]
    t = cw.group_line(_read([_comp(["ANT"], 10.0)], unmeasured=um))
    assert (f"{HEAD} no buy or add decision today. SPCX and NEWCO can't be measured yet "
            f"(SPCX: 14 daily returns, {CORR_MIN_OBS_TRUSTED} needed; NEWCO: 3 daily returns, "
            f"{CORR_MIN_OBS_TRUSTED} needed), and until they can, they could belong to any group.") in t
    assert t.endswith(f" Clears when SPCX and NEWCO have {CORR_MIN_OBS_TRUSTED} daily returns.")


def test_three_unmeasured_holdings_use_a_serial_and():
    um = [_um("AAA"), _um("BBB"), _um("CCC")]
    t = cw.group_line(_read([], unmeasured=um))
    assert "AAA, BBB and CCC can't be measured yet" in t
    assert t.endswith(f" Clears when AAA, BBB and CCC have {CORR_MIN_OBS_TRUSTED} daily returns.")


def test_a_flat_holding_clears_when_the_check_can_measure_it():
    t = cw.group_line(_read([_comp(["ANT"], 10.0)], unmeasured=[_um("HALT", "flat", 30)]))
    assert ("HALT can't be measured yet (its price didn't move, so its correlation can't be "
            "measured), and until it can, it could belong to any group.") in t
    assert t.endswith(" Clears when the group check can measure HALT.")


def test_a_mix_of_short_history_and_flat_uses_the_measure_clause():
    t = cw.group_line(_read([], unmeasured=[_um("SPCX"), _um("HALT", "flat", 30)]))
    assert t.endswith(" Clears when the group check can measure SPCX and HALT.")


def test_unmeasured_beside_a_firm_group_says_it_stays_held_either_way():
    t = cw.group_line(_read([_comp(GROUP3, 36.2)], unmeasured=[_um("SPCX")]))
    assert (" ANT, CRWD, OKTA are at 36.2% of your holdings, at or above your 35% group cap, and "
            "stay held either way.") in t
    assert t.index("stay held either way") < t.index("Clears when")
    assert t.endswith(f" Clears when SPCX has {CORR_MIN_OBS_TRUSTED} daily returns.")


def test_unmeasured_beside_several_firm_groups_names_every_one():
    t = cw.group_line(_read([_comp(GROUP3, 40.0), _comp(["A", "B"], 36.0), _comp(["C", "D"], 9.0)],
                            unmeasured=[_um("SPCX")]))
    assert (" ANT, CRWD, OKTA (40.0%) and A, B (36.0%) are at or above your 35% group cap and stay "
            "held either way.") in t
    assert "C, D" not in t
    t3 = cw.group_line(_read([_comp(["A", "B"], 40.0), _comp(["C", "D"], 38.0), _comp(["E", "F"], 36.0)],
                             unmeasured=[_um("SPCX")]))
    assert "A, B (40.0%), C, D (38.0%) and E, F (36.0%) are at or above your 35% group cap" in t3


def test_unmeasured_beside_an_under_cap_group_has_no_held_either_way_sentence():
    t = cw.group_line(_read([_comp(GROUP3, 31.8)], unmeasured=[_um("SPCX")]))
    assert "stay held either way" not in t


# -- state 1 / 2 ---------------------------------------------------------------------------------
def test_unread_with_a_reason_strips_one_trailing_period():
    want = (f"{HEAD} no buy or add decision today: the group check couldn't run (only 4 shared daily "
            "returns, 20 needed). Every buy and add waits until it can.")
    assert cw.group_line({"state": "unread", "reason": "only 4 shared daily returns, 20 needed."}) == want
    assert cw.group_line({"state": "unread", "reason": "only 4 shared daily returns, 20 needed"}) == want


def test_unread_without_a_reason_and_malformed_reads_use_the_default_reason():
    default = (f"{HEAD} no buy or add decision today: the group check couldn't run (the group check "
               "didn't complete). Every buy and add waits until it can.")
    bad_ok = {"state": "ok", "components": "nope", "groups": [], "unmeasured": [], "cap": 35.0}
    bad_idx = _read([_comp(GROUP3, 31.8)])
    bad_idx["groups"] = [7]
    for bad in ({"state": "unread"}, {"state": "unread", "reason": ""}, {"state": "unread", "reason": 5},
                None, "garbage", 5, {}, {"state": "nope"}, {"state": "ok"}, bad_ok, bad_idx):
        assert cw.group_line(bad) == default, bad


def test_not_applicable():
    assert cw.group_line({"state": "not_applicable"}) == f"{HEAD} not applicable: no holdings."


# -- pair_line -----------------------------------------------------------------------------------
def test_pair_line_exact_strings():
    # C4c replaced the rule text with the per-name add decision (tests/test_group_cap_c4c.py has the
    # full matrix); the verdict sentence and the group tail stay
    d = CORR_DANGER_PAIRS_THRESHOLD
    view = {"state": "ok", "cluster": {}, "pair": {
        "AAA": {"partners": [{"partner": "BBB", "corr": 0.9}], "sample": "trusted"},
        "BBB": {"partners": [{"partner": "AAA", "corr": 0.9}], "sample": "trusted"}}}
    assert cw.pair_line("AAA", "BBB", view) == (
        "No trim on this pair: the app sells on stops, Sell calls and caps, not on correlation alone. "
        f"Adds on AAA and BBB are paused while the pair stays at or above {d:.2f} and you hold both. "
        "Buys into their group follow the group cap on 🏠 Home.")
    clean = {"state": "ok", "cluster": {}, "pair": {}}
    assert cw.pair_line("AAA", "BBB", clean) == (
        "No trim on this pair: the app sells on stops, Sell calls and caps, not on correlation alone. "
        "Adds on AAA and BBB aren't paused by correlation today. "
        "Buys into their group follow the group cap on 🏠 Home.")


def test_pair_line_threshold_comes_from_the_constant(monkeypatch):
    monkeypatch.setattr(cw, "CORR_DANGER_PAIRS_THRESHOLD", 0.85)
    view = {"state": "ok", "cluster": {}, "pair": {
        "AAA": {"partners": [{"partner": "BBB", "corr": 0.9}], "sample": "trusted"}}}
    assert "at or above 0.85 " in cw.pair_line("AAA", "BBB", view)


# -- golden rule scan (plan test 14) -------------------------------------------------------------
def _all_group_texts():
    reads = [
        _read([_comp(GROUP3, 31.8), _comp(["SPY"], 5.0)]),
        _read([_comp(GROUP3, 36.2)]),
        _read([_comp(GROUP3, CAP)]),
        _read([_comp(GROUP3, 36.2), _comp(["A", "B"], 9.04), _comp(["C", "D"], None)]),
        _read([_comp(["ANT", "CRWD"], None)]),
        _read([_comp(["ANT"], 10.0)]),
        _read([_comp(["ANT"], 10.0)], as_of=None),
        _read([_comp(["ANT"], 10.0)], unmeasured=[_um("SPCX")]),
        _read([_comp(["ANT"], 10.0)], unmeasured=[_um("SPCX"), _um("HALT", "flat", 30)]),
        _read([_comp(GROUP3, 36.2)], unmeasured=[_um("SPCX")]),
        _read([_comp(GROUP3, 31.8)], unmeasured=[_um("SPCX", "no_prices", 0)]),
        _read([_comp(GROUP3, 40.0), _comp(["A", "B"], 36.0), _comp(["C", "D"], None)]),
        _read([_comp(GROUP3, 40.0), _comp(["A", "B"], 36.0)], unmeasured=[_um("SPCX")]),
        {"state": "unread", "reason": "price data didn't load for SPCX."},
        {"state": "unread"}, {"state": "not_applicable"}, None, "garbage",
    ]
    return [cw.group_line(r) for r in reads]


_ALL = _all_group_texts()
_BANNED = ("awareness", "informational", "consider", "no limit on groups", "judgment", "may ", "your call",
           "$", "**")


@pytest.mark.parametrize("text", _ALL)
def test_group_texts_are_golden_rule_clean(text):
    low = text.lower()
    for word in _BANNED:
        assert word not in low, (word, text)
    assert text.startswith("🕸")
    rest = text[:-len(TAIL)] if text.endswith(TAIL) else text
    assert not re.search(r"\b(sell\w*|trim\w*)\b", rest, re.IGNORECASE), text
    assert "nan" not in low.split()


# -- the 🕸 tab's "no cluster" line yields to the cap ---------------------------------------------
def test_tab_no_cluster_text_only_when_the_cap_names_a_group():
    from stock_analyzer.constants import GROUP_LINK_LOOKBACK_SESSIONS as K
    want = (f"No cluster in today's correlation window; the group cap above keeps links from the last "
            f"{K} sessions.")
    assert cw.tab_no_cluster_text(_read([_comp(GROUP3, 31.8)])) == want
    assert cw.tab_no_cluster_text(_read([_comp(GROUP3, None)])) == want
    for none in (_read([_comp(["ANT"], 10.0)]), {"state": "unread", "reason": "x"},
                 {"state": "not_applicable"}, None, "garbage", 5, {"state": "ok", "groups": "x"},
                 {"state": "ok", "groups": []}):
        assert cw.tab_no_cluster_text(none) is None, none
    text = want.lower()
    for word in _BANNED:
        assert word not in text


def test_pair_lines_are_golden_rule_clean():
    for text in (cw.pair_line("AAA", "BBB", {"state": "ok", "cluster": {}, "pair": {}}),
                 cw.pair_line("AAA", "BBB", {"state": "unread", "reason": "x"})):
        low = text.lower()
        for word in _BANNED:
            assert word not in low, (word, text)
        assert text.startswith("No trim")


def test_the_module_never_raises_on_garbage():
    for bad in (None, [], {"state": "ok", "components": [None], "groups": [0], "unmeasured": []},
                {"state": "ok", "components": [{"tickers": None, "lo": 1}], "groups": [0], "unmeasured": []},
                {"state": "ok", "components": [], "groups": [], "unmeasured": [None]},
                {"state": "ok", "components": [], "groups": [], "unmeasured": [{"ticker": None}],
                 "cap": "x", "need": "y"}):
        assert isinstance(cw.group_line(bad), str)
    assert isinstance(cw.pair_line(object(), object(), object()), str)


# -- retired -------------------------------------------------------------------------------------
def test_the_old_read_and_text_builders_are_gone():
    assert not hasattr(cw, "largest_cluster_read")
    assert not hasattr(cw, "cluster_read_text")


# -- app.py wiring (text / AST) ------------------------------------------------------------------
def _app():
    return shared_tree(_APP_PY), _APP_PY.read_text(encoding="utf-8-sig")


def _attr_calls(tree, owner, attr):
    return [n for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == attr and isinstance(n.func.value, ast.Name)
            and n.func.value.id == owner]


def test_group_line_is_called_twice_each_fed_by_the_cache_read():
    tree, src = _app()
    calls = _attr_calls(tree, "cluster_watch", "group_line")
    assert len(calls) == 2
    args = sorted(ast.unparse(c.args[0]) for c in calls)
    assert args[0] == "_pi_group_read"                      # the 🕸 tab passes its one local read
    home = args[1]
    assert home.startswith("group_cap_surfaces.read_from_cache(")
    assert "'_group_cap_cache'" in home and "_today_et()" in home and "_coord_epoch()" in home
    # the tab reads the cache exactly once, into the local both of its consumers use
    assigns = [n for n in ast.walk(tree) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_pi_group_read" for t in n.targets)]
    assert len(assigns) == 1
    rhs = ast.unparse(assigns[0].value)
    assert rhs.startswith("group_cap_surfaces.read_from_cache(") and "'_group_cap_cache'" in rhs


def test_the_tab_success_line_yields_to_the_group_cap_when_it_names_a_group():
    tree, src = _app()
    calls = _attr_calls(tree, "cluster_watch", "tab_no_cluster_text")
    assert len(calls) == 1 and ast.unparse(calls[0].args[0]) == "_pi_group_read"
    i = src.index("cluster_watch.tab_no_cluster_text(_pi_group_read)")
    seg = src[i:i + 700]
    assert "st.info(" in seg and 'st.success("No correlated clusters detected' in seg
    assert src.count('st.success("No correlated clusters detected') == 1


def test_retired_names_and_old_sentences_are_gone_from_app_py():
    _, src = _app()
    assert "largest_cluster_read" not in src and "cluster_read_text" not in src
    assert "Consider trimming **{rec['weaker']}**" not in src
    assert "No group decision: the app has no cap on correlated groups yet." not in src
    assert "standing correlated-pair trim call" not in src
    assert "correlated-pair trim call" not in src


def test_pair_line_is_used_on_the_signals_pair_card_and_the_risk_pairs():
    tree, src = _app()
    calls = _attr_calls(tree, "cluster_watch", "pair_line")
    assert len(calls) == 2
    # C4c: (t1, t2, view) at both callers
    assert sorted(ast.unparse(c.args[0]) for c in calls) == ["rec['t1']", "rp['t1']"]
    # the Signals card: the PAIR_RISK branch holds the call, no trim sentence
    start = src.index("elif rec[\"type\"] == \"PAIR_RISK\":")
    end = src.index("if withheld_recs:", start)
    branch = src[start:end]
    assert 'cluster_watch.pair_line(rec["t1"], rec["t2"], _sg_add_view)' in branch
    assert "Consider trimming" not in branch and "While this pair stays" not in branch


def test_the_jump_hint_no_longer_promises_a_trim_call():
    _, src = _app()
    assert ('"👆 Click the **🧩 Diversification** tab below to see the standing "\n'
            '            "correlated pair (no trim on it)."') in src


def test_the_user_guide_sentence_is_inside_the_user_guide_block():
    _, src = _app()
    guide = src[src.index('elif page == "📖 User Guide":'):]
    want = ("**Groups that move together are capped at 35% for buys:** 🏠 Home's ⚠️ Notices tab shows, "
            "under the 📐 Leveraged line, the group cap's decision for the largest group of your "
            "holdings whose prices move closely together (linked by a correlation of 0.65 or more in "
            "any correlation window ending on one of the last 5 completed sessions): its members, their combined weight and whether it "
            "is at or above your 35% group cap. At or above the cap, the app holds every add to the "
            "group and every new buy that moves with it; under it, no add is held for group weight, a new buy is held only when the "
            "holdings it moves with together reach 35% or its links can't be measured, and any size "
            "🏠 Grow Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email gives keeps the group at or under 35% after the trade. "
            "When today's buys already reach the group, the line also states how much of your "
            "holdings a further buy into it can be, or that no further buy into it is sized today. "
            "On the 🕸 Correlation Clusters tab and 🏆 Health that figure is left out, with the reason, "
            "when a buy email came after 🏠 Home's last check (it may have used some of the room) or "
            "today's buy emails couldn't be read; 🏠 Home's own line always counts them. "   # C5c-3
            "There is no group trim. While a holding can't be measured yet, or the check can't run, "
            "the line says no buy or add decision is made today and why. 📡 Signals and 🔗 Risk "
            "Analysis state \"No trim on this pair\" on each correlated pair.")
    assert want in guide
    assert "aren't capped yet" not in guide
    assert "under it, no buy is held for group weight" not in guide


def test_the_user_guide_signals_bullet_states_the_pair_card_has_no_trim():
    _, src = _app()
    guide = src[src.index('elif page == "📖 User Guide":'):]
    assert ("plus a card for each danger-tier correlated pair you hold (when both names are scored) "
            "stating no trim on the pair and the add pause on both names") in guide
    assert "plus a trim card for a danger-tier correlated pair you hold" not in guide


# -- G-26 reason ---------------------------------------------------------------------------------
def test_the_g26_named_clause_says_no_trim_on_this_pair():
    entry = {"partners": [{"partner": "BBB", "corr": 0.9, "trim_call": "named", "weaker": "AAA"}]}
    text = describe_reason(entry)
    assert "no trim on this pair (see 📡 Signals & Advice)" in text
    assert "trim call is on" not in text


def test_the_g26_reason_with_three_named_partners_still_fits_the_cap():
    entry = {"partners": [{"partner": p, "corr": 0.9, "trim_call": "named", "weaker": "AAA"}
                          for p in ("BBB", "CCC", "DDD")]}
    text = describe_reason(entry)
    assert len(text) <= 300
    assert text.endswith("This pause adds no recommendation of its own.")

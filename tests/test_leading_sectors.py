"""YfBatchDropsTicker C1 (owner D1, 2026-12-19): leading status only for CONFIRMED leaders.

`stock_analyzer/leading_sectors.py` decides which sector funds lead when some funds could
not be read: with m funds unread only the top (N - m) READ funds lead, and none when
m >= N (N = `LEADING_SECTORS_TOP_N`). The proof: at most m unread funds can rank above a
read fund, so read rank k <= N - m implies true rank <= N.

app.py is never imported by a test, so the wiring is pinned by AST at both ends (the
producer that builds the market context and writes the caches; the consumers that read them).
"""
from __future__ import annotations

import ast
import itertools
import random
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import leading_sectors as ls
from stock_analyzer.constants import LEADING_SECTORS_TOP_N
from stock_analyzer.portfolio import SECTOR_ETF
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

_REPO = Path(__file__).resolve().parent.parent
_APP = _REPO / "app.py"
FUNDS = list(dict.fromkeys(SECTOR_ETF.values()))
N = LEADING_SECTORS_TOP_N
PINNED_UNAVAILABLE = (" · Leading sectors not checked "
                      "(sector prices unavailable; the Brief's next refresh retries)")


def _frame(returns: dict, missing_funds=None) -> pd.DataFrame:
    df = pd.DataFrame({"ETF": list(returns), "1W": list(returns.values())})
    if missing_funds is not None:
        df.attrs["missing_funds"] = list(missing_funds)
    return df


def _distinct_returns(seed: int = 7) -> dict:
    rng = random.Random(seed)
    vals = rng.sample(range(-900, 900), len(FUNDS))
    return {f: v / 100.0 for f, v in zip(FUNDS, vals)}


def test_there_are_seventeen_distinct_funds_and_n_is_three():
    assert len(FUNDS) == 17
    assert N == 3


# -- the invariant -----------------------------------------------------------------

def test_every_confirmed_leader_is_in_the_true_top_n():
    rng = random.Random(20261219)
    for _ in range(6):
        full = {f: round(rng.uniform(-9, 9), 3) for f in FUNDS}
        assert len(set(full.values())) == len(FUNDS)
        true_top = set(sorted(full, key=lambda f: -full[f])[:N])
        subsets = [list(c) for k in (1, 2) for c in itertools.combinations(FUNDS, k)]
        for k in (3, 4, 5):
            subsets += [rng.sample(FUNDS, k) for _ in range(120)]
        for missing in subsets:
            read = {f: r for f, r in full.items() if f not in missing}
            res = ls.confirmed_leaders(read, FUNDS)
            assert set(res["confirmed"]) <= true_top, (missing, res)
            m = len(missing)
            assert set(res["unread_funds"]) == set(missing)
            if m >= N:
                assert res["confirmed"] == [] and res["state"] == ls.UNREAD
            else:
                assert len(res["confirmed"]) == N - m
                assert res["state"] == (ls.PARTIAL if m else ls.COMPLETE)


def test_the_frame_path_keeps_the_same_invariant():
    full = _distinct_returns()
    true_top = set(sorted(full, key=lambda f: -full[f])[:N])
    for missing in ([], [FUNDS[0]], [FUNDS[3], FUNDS[9]], FUNDS[:3], FUNDS[:16]):
        read = {f: r for f, r in full.items() if f not in missing}
        out = ls.decide(_frame(read))
        assert {x["etf"] for x in out["leading"]} <= true_top
        assert set(out["unread_funds"]) == set(missing)


# -- boundaries ---------------------------------------------------------------------

def test_m_boundaries_zero_one_two_three_and_sixteen():
    full = _distinct_returns(3)
    ranked = sorted(full, key=lambda f: -full[f])        # true order, best first
    top3, rest = ranked[:3], ranked[3:]
    # m = 0: complete, top 3.
    r0 = ls.confirmed_leaders(full, FUNDS)
    assert r0["state"] == ls.COMPLETE and r0["confirmed"] == top3 and r0["unconfirmed"] == []
    # m = 1 (a low fund unread): partial, the top 2 only; the 3rd read fund is unconfirmed.
    low = {f: r for f, r in full.items() if f != rest[-1]}
    r1 = ls.confirmed_leaders(low, FUNDS)
    assert r1["state"] == ls.PARTIAL and r1["confirmed"] == top3[:2]
    assert r1["unconfirmed"] == [top3[2]]
    assert r1["unread_funds"] == [rest[-1]]
    # m = 2: partial, only the single best read fund.
    low2 = {f: r for f, r in full.items() if f not in rest[-2:]}
    r2 = ls.confirmed_leaders(low2, FUNDS)
    assert r2["state"] == ls.PARTIAL and r2["confirmed"] == top3[:1]
    # m = 3 = N: no leader is confirmed.
    low3 = {f: r for f, r in full.items() if f not in rest[-3:]}
    r3 = ls.confirmed_leaders(low3, FUNDS)
    assert r3["state"] == ls.UNREAD and r3["confirmed"] == [] and len(r3["unread_funds"]) == 3
    # m = 16: one fund read, still no leader.
    one = {ranked[0]: full[ranked[0]]}
    r16 = ls.confirmed_leaders(one, FUNDS)
    assert r16["state"] == ls.UNREAD and r16["confirmed"] == [] and len(r16["unread_funds"]) == 16


def test_ties_keep_sector_etf_order():
    rets = {f: 1.0 for f in FUNDS}
    assert ls.confirmed_leaders(rets, FUNDS)["confirmed"] == FUNDS[:N]
    out = ls.decide(_frame(rets))
    assert [x["etf"] for x in out["leading"]] == FUNDS[:N]
    # the frame's row order does not matter, SECTOR_ETF order does
    shuffled = dict(reversed(list(rets.items())))
    assert [x["etf"] for x in ls.decide(_frame(shuffled))["leading"]] == FUNDS[:N]


def test_nan_and_inf_count_as_unread():
    full = _distinct_returns(5)
    for bad in (float("nan"), float("inf"), float("-inf"), None):
        rets = dict(full)
        rets[FUNDS[4]] = bad
        res = ls.confirmed_leaders(rets, FUNDS)
        assert res["unread_funds"] == [FUNDS[4]], bad
        assert res["state"] == ls.PARTIAL
        out = ls.decide(pd.DataFrame({"ETF": list(rets), "1W": list(rets.values())}))
        assert out["unread_funds"] == [FUNDS[4]], bad


# -- the frame: missing funds are found without trusting the attrs --------------------

def test_a_fund_missing_from_the_frame_is_detected_without_attrs():
    full = _distinct_returns(9)
    read = {f: r for f, r in full.items() if f != FUNDS[6]}
    df = _frame(read)                      # no attrs at all (e.g. lost through a cache)
    assert "missing_funds" not in df.attrs
    out = ls.decide(df)
    assert out["unread_funds"] == [FUNDS[6]] and out["state"] == ls.PARTIAL
    assert len(out["leading"]) == N - 1


def test_attrs_naming_a_fund_the_frame_has_is_unioned_fail_closed():
    full = _distinct_returns(13)
    best = max(full, key=lambda f: full[f])
    out = ls.decide(_frame(full, missing_funds=[best]))
    assert out["unread_funds"] == [best] and out["state"] == ls.PARTIAL
    assert best not in {x["etf"] for x in out["leading"]}
    assert len(out["leading"]) == N - 1
    # a name that is not a sector fund is ignored, not counted as unread
    assert ls.decide(_frame(full, missing_funds=["ZZZZ"]))["state"] == ls.COMPLETE


def test_attrs_that_are_not_a_list_do_not_raise():
    df = _frame(_distinct_returns())
    df.attrs["missing_funds"] = "XLV"
    assert ls.decide(df)["state"] == ls.COMPLETE
    df.attrs["missing_funds"] = None
    assert ls.decide(df)["state"] == ls.COMPLETE


def test_igv_aliases_all_get_the_bonus_and_the_label_uses_the_first():
    rets = {f: float(-i) for i, f in enumerate(FUNDS)}
    rets["IGV"] = 50.0
    out = ls.decide(_frame(rets))
    entry = next(x for x in out["leading"] if x["etf"] == "IGV")
    assert entry["aliases"] == ["AI & Cloud", "AI & Data", "Enterprise Tech"]
    assert entry["sector"] == "AI & Cloud"
    assert set(entry) == {"etf", "sector", "aliases", "return_1w"}
    assert entry["return_1w"] == 50.0
    assert ls.unread_label("IGV") == "AI & Cloud (IGV)"
    assert ls.unread_label("XLV") == "Healthcare (XLV)"
    assert ls.unread_label("ZZZ") == "ZZZ"


@pytest.mark.parametrize("bad", [
    None,
    pd.DataFrame(),
    pd.DataFrame({"ETF": ["XLV"], "Other": [1.0]}),
    pd.DataFrame({"1W": [1.0]}),
    "not a frame",
])
def test_unusable_frames_are_unread_and_name_no_funds(bad):
    assert ls.decide(bad) == {"state": ls.UNREAD, "leading": [], "unread_funds": []}


def test_an_exception_fails_closed():
    out = ls.decide(_frame(_distinct_returns()), sector_etf=None)
    assert out == {"state": ls.UNREAD, "leading": [], "unread_funds": []}
    assert ls.confirmed_leaders(None, None)["state"] == ls.UNREAD


# -- the texts -----------------------------------------------------------------------

def _mc(state, leading=None, unread=None, **extra):
    d = {"leading_state": state, "leading_sectors": leading if leading is not None else [],
         "leading_unread_funds": unread if unread is not None else []}
    d.update(extra)
    return d


LEAD2 = [{"sector": "Semiconductors", "return_1w": 4.26, "aliases": ["Semiconductors"]},
         {"sector": "Energy", "return_1w": -1.0, "aliases": ["Energy"]},
         {"sector": "Defense", "return_1w": -2.0, "aliases": ["Defense"]}]


def test_lead_text_complete_matches_todays_format():
    assert ls.lead_text(_mc(ls.COMPLETE, LEAD2)) == (
        " · Leading: Semiconductors (+4.3% 1W), Energy (-1.0% 1W)")
    assert ls.lead_text(_mc(ls.COMPLETE, [])) == ""


def test_lead_text_partial_names_the_unread_funds():
    txt = ls.lead_text(_mc(ls.PARTIAL, LEAD2[:2], ["XLV"]))
    assert txt == (" · Leading: Semiconductors (+4.3% 1W), Energy (-1.0% 1W)"
                   " (Healthcare (XLV) not read, so another sector may also be leading)")
    two = ls.lead_text(_mc(ls.PARTIAL, LEAD2[:1], ["XLV", "XLE"]))
    assert two.endswith(" (Healthcare (XLV), Energy (XLE) not read, so another sector may also be leading)")
    assert ls.lead_text(_mc(ls.PARTIAL, [], ["XLV"])) == (
        " · Leading sectors not confirmed (Healthcare (XLV) not read)")


def test_lead_text_unread_with_no_named_funds_is_the_pinned_string():
    assert ls.lead_text(_mc(ls.UNREAD)) == PINNED_UNAVAILABLE
    assert ls.lead_text({"leading_checked": False}) == PINNED_UNAVAILABLE
    assert ls.lead_text({"leading_checked": False, "leading_sectors": LEAD2}) == PINNED_UNAVAILABLE


def test_lead_text_unread_with_funds_counts_them():
    txt = ls.lead_text(_mc(ls.UNREAD, [], FUNDS[:3]))
    assert txt == (" · Leading sectors not checked (3 of 17 sector fund prices couldn't be "
                   "read; the Brief's next refresh reads them again)")


def test_lead_text_reads_an_old_bundle_as_checked_and_never_raises():
    assert ls.lead_text({}) == ""
    assert ls.lead_text({"leading_sectors": LEAD2[:1]}) == " · Leading: Semiconductors (+4.3% 1W)"
    # an unknown state is derived from leading_checked, never trusted
    assert ls.lead_text({"leading_state": "weird", "leading_checked": False}) == PINNED_UNAVAILABLE
    assert ls.lead_text(None) == PINNED_UNAVAILABLE
    assert ls.lead_text(_mc(ls.COMPLETE, [{"sector": "X"}])) == PINNED_UNAVAILABLE   # malformed entry


def test_texts_carry_no_markdown_or_latex_markers():
    texts = [
        ls.lead_text(_mc(ls.COMPLETE, LEAD2)),
        ls.lead_text(_mc(ls.PARTIAL, LEAD2[:2], ["XLV", "XLE"])),
        ls.lead_text(_mc(ls.PARTIAL, [], ["XLV"])),
        ls.lead_text(_mc(ls.UNREAD)),
        ls.lead_text(_mc(ls.UNREAD, [], FUNDS[:5])),
        ls.catalyst_note(None, None),
        ls.catalyst_note([], ["XLV", "XLE"]),
    ]
    for t in texts:
        assert "**" not in t and "$" not in t and "<" not in t, t


def test_catalyst_note_states():
    assert ls.catalyst_note(None, None) == " · ⚪ 🔥 leading-sector flag unavailable this session"
    assert ls.catalyst_note(None, ["XLV"]) == " · ⚪ 🔥 leading-sector flag unavailable this session"
    assert ls.catalyst_note([], []) == ""
    assert ls.catalyst_note(["Energy"], None) == ""
    assert ls.catalyst_note(["Energy"], ["XLV"]) == (
        " · 🔥 marks confirmed leading sectors only: Healthcare (XLV) not read, "
        "so a leading sector may be unmarked")
    assert "Healthcare (XLV), Energy (XLE) not read" in ls.catalyst_note([], ["XLV", "XLE"])


def test_cache_values_per_state():
    assert ls.unread_cache_value(_mc(ls.UNREAD)) is None
    assert ls.unread_cache_value(_mc(ls.COMPLETE)) == []
    assert ls.unread_cache_value(_mc(ls.PARTIAL, LEAD2[:2], ["XLV"])) == ["XLV"]
    assert ls.unread_cache_value({"leading_checked": False}) is None
    assert ls.unread_cache_value({}) == []                    # an old bundle reads as checked
    assert ls.leading_cache_value(_mc(ls.UNREAD)) is None
    assert ls.leading_cache_value(_mc(ls.COMPLETE, [])) == []
    assert ls.leading_cache_value(_mc(ls.PARTIAL, [
        {"sector": "AI & Cloud", "aliases": ["AI & Cloud", "AI & Data", "Enterprise Tech"]},
        {"sector": "Energy"},
    ], ["XLV"])) == ["AI & Cloud", "AI & Data", "Energy", "Enterprise Tech"]


def test_the_module_has_no_offline_collapsing_or_clock():
    src = (_REPO / "stock_analyzer" / "leading_sectors.py").read_text(encoding="utf-8")
    assert "or []" not in src and "or {}" not in src
    assert "datetime" not in src and "import time" not in src


# -- AST pins, both ends --------------------------------------------------------------

_TREE = shared_tree(_APP)


def _subscript_key(t):
    if (isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)
            and isinstance(t.slice.value, str)):
        return t.slice.value
    return None


def _stmt_lists():
    for n in ast.walk(_TREE):
        for field in ("body", "orelse", "finalbody"):
            v = getattr(n, field, None)
            if isinstance(v, list) and v and isinstance(v[0], ast.stmt):
                yield v


def _str_keys(d: ast.Dict) -> set:
    return {k.value for k in d.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}


def _ctx_dicts():
    # IndexReadMissingSession C3 split the Brief's market-context build into two independent
    # reads (index / leading), so the leading keys now sit in the success `_lead_ctx`, its
    # except fallback and the brief-crash sibling's full dict (still carrying tone_available).
    return [n for n in ast.walk(_TREE) if isinstance(n, ast.Dict)
            and {"leading_sectors", "leading_checked"} <= _str_keys(n)]


def test_producer_builds_the_context_from_the_pure_decision_and_no_head_is_left():
    decide_assigns = [n for n in ast.walk(_TREE) if isinstance(n, ast.Assign)
                      and isinstance(n.value, ast.Call)
                      and ast.unparse(n.value.func) == "leading_sectors.decide"]
    assert len(decide_assigns) == 1
    tries = [n for n in ast.walk(_TREE) if isinstance(n, ast.Try)
             and any(decide_assigns[0] is x for b in n.body for x in ast.walk(b))]
    assert tries, "the decision runs inside the market-context try block"
    block = min(tries, key=lambda t: len(list(ast.walk(t))))      # the innermost try
    heads = [c for b in block.body for c in ast.walk(b)
             if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
             and c.func.attr == "head"]
    assert heads == [], "no hand-rolled .head(N) ranking is left in the market-context block"
    ctxs = _ctx_dicts()
    assert len(ctxs) == 3
    success = [d for d in ctxs
               if any(isinstance(v, ast.Name) and v.id == "_lead_sectors" for v in d.values)]
    assert len(success) == 1
    lead_src = ast.unparse(success[0])
    assert "_lead['state']" in lead_src and "_lead['unread_funds']" in lead_src
    # IndexReadMissingSession C3: the leading read is its OWN try, apart from the index read, so
    # a failed index read never marks the sector funds unread and a leading crash never wipes a
    # good tone
    assert not any(isinstance(c, ast.Call) and ast.unparse(c.func) == "fetch_market_indices"
                   for b in block.body for c in ast.walk(b))
    idx_tries = [n for n in ast.walk(_TREE) if isinstance(n, ast.Try)
                 and any(isinstance(c, ast.Call) and ast.unparse(c.func) == "fetch_market_indices"
                         for b in n.body for c in ast.walk(b))
                 and any(isinstance(c, ast.Call) and ast.unparse(c.func) == "_classify_tone"
                         for b in n.body for c in ast.walk(b))]
    assert len(idx_tries) == 1
    assert not any(isinstance(c, ast.Call) and ast.unparse(c.func) == "leading_sectors.decide"
                   for b in idx_tries[0].body for c in ast.walk(b))


def test_every_market_context_dict_carries_leading_state():
    for d in _ctx_dicts():
        assert {"leading_state", "leading_unread_funds"} <= _str_keys(d), ast.unparse(d)[:90]
    fallbacks = [d for d in _ctx_dicts()
                 if any(isinstance(v, ast.Constant) and v.value is False
                        for k, v in zip(d.keys, d.values)
                        if isinstance(k, ast.Constant) and k.value == "leading_checked")]
    assert len(fallbacks) == 2
    for d in fallbacks:
        vals = {k.value: v for k, v in zip(d.keys, d.values) if isinstance(k, ast.Constant)}
        assert vals["leading_state"].value == "unread"
        assert isinstance(vals["leading_unread_funds"], ast.List) and not vals["leading_unread_funds"].elts


def test_every_leading_cache_write_has_a_sibling_unread_cache_write():
    n_writers = 0
    for stmts in _stmt_lists():
        keys = set()
        for s in stmts:
            if isinstance(s, ast.Assign):
                keys |= {_subscript_key(t) for t in s.targets}
        if "_leading_sectors_cache" in keys:
            n_writers += 1
            assert "_leading_funds_unread_cache" in keys, "a writer lost its sibling"
    assert n_writers == 3, "memo-hit restore, brief-crash reset and success publish"


def test_the_three_writers_publish_the_right_values():
    vals = {}
    for n in ast.walk(_TREE):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if _subscript_key(t) == "_leading_funds_unread_cache":
                    vals.setdefault("all", []).append(ast.unparse(n.value))
    assert sorted(vals["all"]) == sorted([
        "_b.get('_leading_funds_unread_cache')",
        "None",
        "leading_sectors.unread_cache_value(_market_context)",
    ])


def test_bundle_and_restore_carry_both_caches_and_no_default_list():
    bundles = [n for n in ast.walk(_TREE) if isinstance(n, ast.Dict)
               and "_leading_sectors_cache" in _str_keys(n)]
    assert len(bundles) == 1
    d = bundles[0]
    assert {"_leading_sectors_cache", "_leading_funds_unread_cache"} <= _str_keys(d)
    vals = {k.value: ast.unparse(v) for k, v in zip(d.keys, d.values)
            if isinstance(k, ast.Constant)}
    # a missing producer is None ("couldn't check"), never a fabricated []
    assert vals["_leading_sectors_cache"] == "st.session_state.get('_leading_sectors_cache')"
    assert vals["_leading_funds_unread_cache"] == (
        "st.session_state.get('_leading_funds_unread_cache')")


def test_tone_card_text_goes_through_the_pure_view_and_the_html_sink_escapes():
    src = _APP.read_text(encoding="utf-8")
    assert "_lead_str   = leading_sectors.lead_text(_market_context)" in src
    assert "{_safe_html(_lead_str)}" in src
    assert "{_lead_str}</div>" not in src


def test_catalyst_watch_uses_catalyst_note_with_get_or_offline():
    calls = [n for n in ast.walk(_TREE) if isinstance(n, ast.Call)
             and ast.unparse(n.func) == "leading_sectors.catalyst_note"]
    assert len(calls) == 1
    a0, a1 = calls[0].args
    assert ast.unparse(a0) == "_cw_lead_raw"
    assert ast.unparse(a1) == "_get_or_offline(st.session_state, '_leading_funds_unread_cache')"
    # the flag-unavailable literal is no longer in app.py (it lives in the pure module)
    assert "leading-sector flag unavailable" not in _APP.read_text(encoding="utf-8")


def test_the_new_cache_is_registered_where_its_sibling_is():
    from stock_analyzer import home_currency
    assert "_leading_funds_unread_cache" in home_currency.EXPIRY_EXTRA_KEYS
    for rel in ("scripts/check_antipatterns.py", "scripts/sweep_coordination_reads.py"):
        text = (_REPO / rel).read_text(encoding="utf-8")
        assert '"_leading_funds_unread_cache"' in text, rel


def test_sector_bonus_text_is_unchanged():
    briefing = (_REPO / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    assert "alias in str(sector)" in briefing
    assert 'for alias in (ls.get("aliases") or [ls.get("sector", "")])' in briefing
    assert "for ls in lead_secs" in briefing

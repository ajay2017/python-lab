"""Brief consolidation C1b (row SectorCapCardMerged, line + netting; spec
docs/plans/brief-consolidation-spec.md section 1b / section 4 Row 1).

`sector_cap_cover.decide(flag, cover)` reads the post-demotion Act Today view's sell cover
against the sector Hard Cap card's member holdings: full exits are netted out of the
Rebalance plan's target (owner Q2), a partial seller is named but never netted, and when the
exits alone reach SECTOR_ELEVATED the card says no other trim is needed (owner Q3).

SectorTrimCashDenom: the target is sized on a CASH basis (`sector_trim_size`): the flag carries
`sector_value` / `trim_basis`, netting is exact (X(S - Ev, d - Ev) = X - Ev), and a flag without
them (legacy) is never netted.
"""
import copy
import math
import re
from pathlib import Path

import pytest

from stock_analyzer import act_sell_cover as asc
from stock_analyzer import sector_cap_cover as scc
from stock_analyzer import sector_trim_size as sts
from stock_analyzer.constants import SECTOR_ELEVATED
from stock_analyzer.portfolio import trim_allocation
from tests._ast_cache import shared_tree, source_segment

pytestmark = pytest.mark.fast

_APP = Path(__file__).resolve().parent.parent / "app.py"


def _flag(**kw):
    """A cash-basis sector card flag: S = 40,000 of a 100,000 book (X = 20,000 at E = 25%).
    `sector_value` / `trim_basis` / `trim_target_denom` overrides re-derive the target."""
    sv = kw.pop("sector_value", 40_000.0)
    basis = kw.pop("trim_basis", "cash_equity")
    denom = kw.pop("trim_target_denom", 100_000.0)
    x = sts.cash_trim_dollars(sv, 100_000.0, SECTOR_ELEVATED,
                              denom_shrinks=(basis != "cash_net_capital"))
    f = {
        "title": "Tech 40.0% — Hard Cap Breach", "recommendation": "Trim Tech.",
        "problem": "Tech 40%", "rec_type": "sector_concentration", "sector": "Tech",
        "sector_members": [
            {"ticker": "AAA", "market_value": 20_000.0},
            {"ticker": "BBB", "market_value": 10_000.0},
            {"ticker": "CCC", "market_value": 5_000.0},
        ],
        "trim_candidates": [
            {"ticker": "AAA", "score": 40.0, "weight": 20.0, "pnl_pct": 1.0,
             "market_value": 20_000.0, "price": 100.0},
            {"ticker": "BBB", "score": 50.0, "weight": 10.0, "pnl_pct": -2.0,
             "market_value": 10_000.0, "price": 50.0},
        ],
        "trim_excluded_recent": [{"ticker": "CCC", "score": 60.0, "weight": 5.0,
                                  "market_value": 5_000.0}],
        "redeploy_sectors": [{"sector": "Energy", "weight": 3.0}],
        "trim_target_pp": round(x / 100_000.0 * 100.0, 1), "trim_target_dollar": math.ceil(x),
        "trim_target_denom": denom, "sector_value": sv, "trim_basis": basis,
    }
    f.update(kw)
    return f


def _exit(t):
    return {t: {"exit": True, "shares": None}}


def _sell(t, shares=None):
    return {t: {"exit": False, "shares": shares}}


def _cov(*maps):
    out = {}
    for m in maps:
        out.update(m)
    return out


# ── no line, plan unchanged ───────────────────────────────────────────────────

def test_cover_none_is_no_line_and_plan_unchanged():
    f = _flag()
    r = scc.decide(f, None)
    assert r["line"] is None and not r["netted"] and not r["covered"]
    assert r["exited"] == [] and r["also_selling"] == []
    assert r["candidates"] == f["trim_candidates"]
    assert r["net_target_dollar"] == 20_000 and r["net_target_pp"] == 20.0


def test_non_dict_cover_is_offline_like_none():
    assert scc.decide(_flag(), ["AAA"])["line"] is None


def test_missing_flag_is_inert():
    for fl in (None, {}, "x"):
        r = scc.decide(fl, _exit("AAA"))
        assert r["line"] is None and r["candidates"] == [] and not r["netted"]


def test_no_sold_members_no_line():
    f = _flag()
    r = scc.decide(f, {})
    assert r["line"] is None and r["candidates"] == f["trim_candidates"]
    assert r["net_target_dollar"] == 20_000


def test_sold_non_member_is_never_netted_and_gets_only_the_other_sales_line():
    # Owner U2: a sale outside the sector is disclosed, never netted or named as a member.
    r = scc.decide(_flag(), _cov(_exit("ZZZ"), _sell("YYY", 3)))
    assert r["exited"] == [] and r["also_selling"] == []
    assert not r["netted"] and not r["covered"]
    assert r["net_target_dollar"] == 20_000
    assert r["line"] == "🏠 " + _U2


def test_recovered_breach_has_no_cover_entry_so_no_line():
    # act_sell_cover.view_sell_cover reads the post-demotion `active` bucket only: a stop
    # breach that recovered sits in `resolved`, so AAA has no entry and nothing is netted.
    view = {"state": "ok", "active": [], "resolved": [
        {"kind": "stop_breach", "ticker": "AAA"}]}
    cover = asc.view_sell_cover(view)
    assert cover == {}
    r = scc.decide(_flag(), cover)
    assert r["line"] is None and not r["netted"]
    assert r["net_target_dollar"] == 20_000


def test_view_offline_cover_none_end_to_end():
    assert asc.view_sell_cover({"state": "offline"}) is None
    assert scc.decide(_flag(), asc.view_sell_cover({"state": "offline"}))["line"] is None


# ── netting a full exit (cash basis, exact) ───────────────────────────────────

def test_exit_with_known_value_nets_target():
    r = scc.decide(_flag(), _exit("BBB"))                 # X = 20,000, BBB 10,000
    assert r["exited"] == ["BBB"] and r["also_selling"] == []
    assert r["netted"] and not r["covered"]
    assert r["net_target_dollar"] == 10_000
    assert r["net_target_pp"] == pytest.approx(10.0)
    assert [c["ticker"] for c in r["candidates"]] == ["AAA"]
    assert r["post_pct"] == pytest.approx(30_000 / 90_000 * 100)
    assert r["line"] == (
        "🏠 Today's Act Today call already sells all of BBB (Tech). That sale counts toward "
        "this sector trim; the 🔎 Rebalance plan below sizes only the rest.")


def test_net_target_is_rounded_up_never_down():
    f = _flag(sector_value=50_000.0)                      # X = 33,333.33...
    r = scc.decide(f, _cov(_exit("AAA"), _exit("BBB")))   # 30,000 sold
    assert r["netted"] and not r["covered"]
    assert r["net_target_dollar"] == 3_334 and isinstance(r["net_target_dollar"], int)


@pytest.mark.parametrize("s_val,d", [(30_000.0, 100_000.0), (40_000.0, 100_000.0),
                                     (50_000.0, 100_000.0), (35_000.0, 80_000.0)])
@pytest.mark.parametrize("basis", ["cash_equity", "cash_net_capital"])
def test_netting_is_linear_x_of_s_minus_ev_is_x_minus_ev(s_val, d, basis):
    shrinks = basis == "cash_equity"
    f = _flag(sector_value=s_val, trim_basis=basis)
    f["trim_target_denom"] = d
    x = sts.cash_trim_dollars(s_val, d, SECTOR_ELEVATED, denom_shrinks=shrinks)
    ev = 5_000.0                                          # CCC, a member
    r = scc.decide(f, _exit("CCC"))
    assert r["netted"]
    x_after = sts.cash_trim_dollars(s_val - ev, d - ev if shrinks else d, SECTOR_ELEVATED,
                                    denom_shrinks=shrinks)
    assert x_after == pytest.approx(x - ev)
    assert r["net_target_dollar"] == math.ceil(max(0.0, x - ev))
    assert r["net_target_pp"] == pytest.approx(max(0.0, x - ev) / d * 100.0)
    assert r["post_pct"] == pytest.approx(
        sts.post_sale_pct(s_val, d, ev, denom_shrinks=shrinks))


@pytest.mark.parametrize("s_val", [30_000.0, 40_000.0, 50_000.0, 70_000.0])
@pytest.mark.parametrize("basis", ["cash_equity", "cash_net_capital"])
def test_covered_iff_the_post_exit_weight_is_at_or_under_the_warn_level(s_val, basis):
    shrinks = basis == "cash_equity"
    x = sts.cash_trim_dollars(s_val, 100_000.0, SECTOR_ELEVATED, denom_shrinks=shrinks)
    for ev, want_covered in ((x, True), (x + 500.0, True), (x - 0.01, False)):
        f = _flag(sector_value=s_val, trim_basis=basis)
        f["sector_members"] = [{"ticker": "AAA", "market_value": ev},
                               {"ticker": "BBB", "market_value": 1.0}]
        r = scc.decide(f, _exit("AAA"))
        assert r["netted"]
        assert r["covered"] is want_covered, (s_val, basis, ev)
        assert (r["post_pct"] <= SECTOR_ELEVATED + 1e-9) is want_covered
        if not want_covered:
            assert r["post_pct"] > SECTOR_ELEVATED


def test_exit_equal_to_target_is_covered_with_the_cash_wording():
    f = _flag()
    f["sector_members"][0]["market_value"] = 20_000.0     # AAA = X exactly
    r = scc.decide(f, _exit("AAA"))
    assert r["netted"] and r["covered"]
    assert r["net_target_dollar"] == 0 and r["net_target_pp"] == 0.0
    assert r["post_pct"] == pytest.approx(SECTOR_ELEVATED)
    assert r["line"] == (
        f"🏠 Today's Act Today call already sells all of AAA, which by itself brings Tech "
        f"down to the {SECTOR_ELEVATED:.0f}% level even if the proceeds stay as cash. No other "
        f"Tech trim is needed today.")


def test_the_reinvest_size_is_no_longer_enough_to_cover():
    # The OLD target was 15,000; selling 15,000 kept as cash leaves 25,000 / 85,000 = 29.4%.
    f = _flag()
    f["sector_members"][1]["market_value"] = 15_000.0     # BBB 15,000
    r = scc.decide(f, _exit("BBB"))
    assert r["netted"] and not r["covered"]
    assert r["net_target_dollar"] == 5_000
    assert r["post_pct"] == pytest.approx(25_000 / 85_000 * 100)
    assert r["post_pct"] > SECTOR_ELEVATED


def test_the_reinvest_kept_as_cash_branch_is_gone():
    for cover in (_exit("AAA"), _exit("BBB"), _cov(_exit("AAA"), _exit("BBB"))):
        for sv in (30_000.0, 40_000.0, 55_000.0):
            line = scc.decide(_flag(sector_value=sv), cover)["line"]
            assert "would still be about" not in line
            assert "assumes the sale" not in line and "Redeploy in" not in line
            assert "covers this card's whole" not in line
    import inspect
    src = inspect.getsource(scc)
    assert "would still be about" not in src and "_post_pct" not in src


@pytest.mark.parametrize("denom", [None, float("nan"), 0, -1.0, 10_000.0, 5_000.0])
def test_unusable_denominator_is_not_netted_and_keeps_the_sized_before_line(denom):
    # denom <= S (40,000) or unusable: X can't be recomputed -> not netted, the flag's own plan.
    f = _flag()
    f["trim_target_denom"] = denom
    r = scc.decide(f, _exit("AAA"))
    assert r["exited"] == ["AAA"] and not r["netted"] and not r["covered"]
    assert r["post_pct"] is None
    assert r["net_target_dollar"] == f["trim_target_dollar"]
    assert [c["ticker"] for c in r["candidates"]] == ["AAA", "BBB"]
    assert r["redeploy_line"] is None
    assert r["line"] == (
        "🏠 Today's Act Today call already sells all of AAA (Tech). The 🔎 Rebalance plan "
        "below was sized before that sale; re-check it once the sale is logged.")


def test_legacy_flag_without_sector_value_or_basis_is_not_netted():
    legacy = _flag()
    del legacy["sector_value"], legacy["trim_basis"]      # a memoized pre-cash-basis flag
    r = scc.decide(legacy, _exit("BBB"))
    assert r["exited"] == ["BBB"] and not r["netted"] and not r["covered"]
    assert r["net_target_dollar"] == legacy["trim_target_dollar"]
    assert r["net_target_pp"] == legacy["trim_target_pp"]
    assert [c["ticker"] for c in r["candidates"]] == ["AAA", "BBB"]
    assert r["post_pct"] is None and r["redeploy_line"] is None
    assert "sized before that sale" in r["line"]
    only_value = _flag()
    del only_value["trim_basis"]
    assert not scc.decide(only_value, _exit("BBB"))["netted"]
    only_basis = _flag()
    del only_basis["sector_value"]
    assert not scc.decide(only_basis, _exit("BBB"))["netted"]


@pytest.mark.parametrize("bad", [None, float("nan"), float("inf"), "40000", True, -1.0,
                                 100_001.0])
def test_unusable_sector_value_is_not_netted(bad):
    f = _flag()
    f["sector_value"] = bad
    r = scc.decide(f, _exit("BBB"))
    assert not r["netted"] and "sized before that sale" in r["line"]


@pytest.mark.parametrize("basis", [None, "", "reinvest", "cash", 5])
def test_unknown_basis_is_not_netted(basis):
    f = _flag()
    f["trim_basis"] = basis
    assert not scc.decide(f, _exit("BBB"))["netted"]


def test_net_capital_basis_nets_without_shrinking_the_denominator():
    f = _flag(trim_basis="cash_net_capital")              # X = 40,000 - 25,000 = 15,000
    assert f["trim_target_dollar"] == 15_000
    r = scc.decide(f, _exit("BBB"))                       # 10,000 sold
    assert r["netted"] and r["net_target_dollar"] == 5_000
    assert r["post_pct"] == pytest.approx(30.0)           # 30,000 / 100,000


def test_covered_decision_follows_the_cash_size():
    assert scc.decide(_flag(), _exit("AAA"))["covered"]                 # 20,000 >= 20,000
    assert not scc.decide(_flag(), _exit("BBB"))["covered"]
    assert scc.decide(_flag(sector_value=30_000.0), _exit("BBB"))["covered"]   # X = 6,667


def test_redeploy_line_is_optional_wording_with_the_redeployed_weight():
    r = scc.decide(_flag(), None)                          # needs no cover at all
    assert r["redeploy_line"] == (
        f"Optional. The trim above already brings Tech to {SECTOR_ELEVATED:.0f}% if you keep "
        "the cash. Putting all of it into other sectors would take Tech to about 20.0%.")
    assert "$" not in r["redeploy_line"] and "**" not in r["redeploy_line"]
    assert scc.decide({}, None)["redeploy_line"] is None


def test_redeploy_line_omits_the_figure_when_it_cannot_be_computed(monkeypatch):
    monkeypatch.setattr(sts, "redeployed_pct", lambda *a, **k: None)
    r = scc.decide(_flag(), None)
    assert r["redeploy_line"] == (
        f"Optional. The trim above already brings Tech to {SECTOR_ELEVATED:.0f}% if you keep "
        "the cash.")


# ── owner U2: other same-day sales outside the sector ─────────────────────────

_U2 = ("This trim was sized before today's other Act Today sales outside Tech; kept as cash "
       "they raise Tech's share, so re-check once they're logged.")
_U2_COVERED = ("Today's other Act Today sales outside Tech, kept as cash, raise Tech's share "
               "again; re-check once they're logged.")


def test_other_sale_outside_the_sector_adds_the_disclosure_line():
    r = scc.decide(_flag(), _cov(_exit("BBB"), _sell("ZZZ", 3)))
    assert r["netted"] and r["net_target_dollar"] == 10_000       # ZZZ is never netted
    assert r["line"].endswith(" " + _U2) and r["line"].count("🏠") == 1


def test_the_disclosure_follows_a_covered_line_too():
    r = scc.decide(_flag(), _cov(_exit("AAA"), _exit("ZZZ")))
    assert r["covered"]
    assert r["line"].endswith("No other Tech trim is needed today. " + _U2_COVERED)
    assert _U2 not in r["line"]                          # the not-covered wording would contradict it


def test_the_disclosure_follows_a_partial_seller_sentence():
    r = scc.decide(_flag(), _cov(_sell("BBB", 2), _exit("ZZZ")))
    assert r["also_selling"] == ["BBB"] and not r["netted"]
    assert r["line"].endswith("not the two added together. " + _U2)


def test_no_disclosure_when_every_sale_is_a_member():
    for cover in (_exit("BBB"), _cov(_exit("AAA"), _sell("BBB", 1)), _sell("CCC", 2)):
        line = scc.decide(_flag(), cover)["line"]
        assert _U2 not in line and _U2_COVERED not in line


def test_no_disclosure_when_members_are_unknown():
    f = _flag()
    del f["sector_members"], f["trim_candidates"], f["trim_excluded_recent"]
    assert scc.decide(f, _exit("ZZZ"))["line"] is None


def test_disclosure_is_case_insensitive_on_members():
    r = scc.decide(_flag(), {"aaa": {"exit": False, "shares": 1}})
    assert _U2 not in r["line"] and _U2_COVERED not in r["line"]


def test_post_pct_none_when_not_netted():
    assert scc.decide(_flag(), None)["post_pct"] is None
    assert scc.decide(_flag(), _sell("BBB", 2))["post_pct"] is None


def test_held_back_drops_an_exited_member_case_insensitively():
    f = _flag()
    f["trim_excluded_recent"] = [{"ticker": "ccc", "market_value": 5_000.0},
                                 {"ticker": "DDD", "market_value": 1_000.0}]
    r = scc.decide(f, _exit("CCC"))
    assert [x["ticker"] for x in r["held_back"]] == ["DDD"]
    r2 = scc.decide(f, _sell("CCC", 2))                 # a partial seller stays listed
    assert [x["ticker"] for x in r2["held_back"]] == ["ccc", "DDD"]
    assert [x["ticker"] for x in scc.decide(f, None)["held_back"]] == ["ccc", "DDD"]
    assert f["trim_excluded_recent"][0]["ticker"] == "ccc"   # input not mutated


def test_held_back_missing_key_is_empty():
    f = _flag()
    del f["trim_excluded_recent"]
    assert scc.decide(f, _exit("BBB"))["held_back"] == []


def test_exit_value_above_target_floors_at_zero():
    f = _flag()
    f["sector_members"][0]["market_value"] = 25_000.0      # 25,000 exit vs X = 20,000
    r = scc.decide(f, _exit("AAA"))
    assert r["netted"] and r["covered"]
    assert r["net_target_dollar"] == 0 and r["net_target_pp"] == 0.0


def test_two_exits_sum_their_values():
    r = scc.decide(_flag(), _cov(_exit("AAA"), _exit("BBB")))    # 30,000 vs X = 20,000
    assert r["exited"] == ["AAA", "BBB"]
    assert r["netted"] and r["covered"]
    f2 = _flag(sector_value=50_000.0)                            # X = 33,333.33
    r2 = scc.decide(f2, _cov(_exit("AAA"), _exit("BBB")))
    assert r2["netted"] and not r2["covered"] and r2["net_target_dollar"] == 3_334
    assert "all of AAA and BBB (Tech)" in r2["line"]


def test_three_exits_name_list_format():
    f = _flag(sector_value=60_000.0)                             # X = 46,666.67 > 35,000
    r = scc.decide(f, _cov(_exit("AAA"), _exit("BBB"), _exit("CCC")))
    assert "all of AAA, BBB and CCC (Tech)" in r["line"]


def test_net_pp_is_the_net_dollars_over_the_denominator():
    r = scc.decide(_flag(), _exit("BBB"))
    assert r["net_target_pp"] == pytest.approx(r["net_target_dollar"] / 100_000.0 * 100.0)
    f = _flag()
    f["trim_target_denom"] = 0
    assert scc.decide(f, _exit("BBB"))["net_target_pp"] == f["trim_target_pp"]   # not netted


@pytest.mark.parametrize("bad", [None, float("nan"), float("inf"), 0, 0.0, -1.0, "10000", True])
def test_exited_value_unknown_or_nonpositive_does_not_net(bad):
    f = _flag()
    f["sector_members"][1]["market_value"] = bad
    r = scc.decide(f, _exit("BBB"))
    assert r["exited"] == ["BBB"]
    assert not r["netted"] and not r["covered"]
    assert r["candidates"] == f["trim_candidates"]          # exited name NOT removed
    assert r["net_target_dollar"] == 20_000 and r["net_target_pp"] == 20.0
    assert r["line"] == (
        "🏠 Today's Act Today call already sells all of BBB (Tech). The 🔎 Rebalance plan "
        "below was sized before that sale; re-check it once the sale is logged.")


def test_one_exited_value_unknown_blocks_netting_of_all():
    f = _flag(sector_value=60_000.0)
    f["sector_members"][0]["market_value"] = float("nan")
    r = scc.decide(f, _cov(_exit("AAA"), _exit("BBB")))
    assert not r["netted"] and r["net_target_dollar"] == f["trim_target_dollar"]
    assert [c["ticker"] for c in r["candidates"]] == ["AAA", "BBB"]


# ── partial seller ────────────────────────────────────────────────────────────

def test_partial_seller_named_not_netted():
    f = _flag()
    r = scc.decide(f, _sell("BBB", 3))
    assert r["exited"] == [] and r["also_selling"] == ["BBB"]
    assert not r["netted"] and not r["covered"]
    assert r["candidates"] == f["trim_candidates"]
    assert r["net_target_dollar"] == 20_000 and r["net_target_pp"] == 20.0
    assert r["line"] == (
        "🏠 BBB also has its own sell in today's Act Today call; the 🔎 Rebalance plan was "
        "sized before that sale and shrinks once it is logged; for that name, sell the larger "
        "of the two amounts, not the two added together.")


def test_two_partial_sellers_plural():
    r = scc.decide(_flag(), _cov(_sell("AAA", 1), _sell("BBB")))
    assert r["also_selling"] == ["AAA", "BBB"]
    assert r["line"] == (
        "🏠 AAA and BBB also have their own sell in today's Act Today call; the 🔎 Rebalance "
        "plan was sized before those sales and shrinks once they are logged; for those names, "
        "sell the larger of the two amounts, not the two added together.")


def test_exit_plus_partial_one_line_second_sentence_without_house():
    f = _flag()
    r = scc.decide(f, _cov(_exit("BBB"), _sell("CCC", 2)))
    assert r["exited"] == ["BBB"] and r["also_selling"] == ["CCC"]
    assert r["netted"] and r["net_target_dollar"] == 10_000
    assert r["line"].count("🏠") == 1 and r["line"].startswith("🏠 ")
    assert r["line"].endswith(
        "CCC also has its own sell in today's Act Today call; the 🔎 Rebalance plan was "
        "sized before that sale and shrinks once it is logged; for that name, sell the larger "
        "of the two amounts, not the two added together.")
    assert "\n" not in r["line"]


def test_malformed_cover_entry_reads_as_partial_unknown_size():
    r = scc.decide(_flag(), {"BBB": "weird"})
    assert r["also_selling"] == ["BBB"] and not r["netted"]


# ── membership / case / legacy ────────────────────────────────────────────────

def test_case_insensitive_members_and_cover():
    f = _flag()
    f["sector_members"] = [{"ticker": "bbb", "market_value": 10_000.0},
                           {"ticker": " aaa ", "market_value": 20_000.0}]
    r = scc.decide(f, {"BbB": {"exit": True, "shares": None}})
    assert r["exited"] == ["BBB"] and r["netted"]
    assert r["net_target_dollar"] == 10_000
    assert [c["ticker"] for c in r["candidates"]] == ["AAA"]


def test_candidate_removal_is_case_insensitive():
    f = _flag()
    f["trim_candidates"][1]["ticker"] = "bbb"
    r = scc.decide(f, _exit("BBB"))
    assert [c["ticker"] for c in r["candidates"]] == ["AAA"]


def test_legacy_flag_without_sector_members_falls_back_to_candidates_and_recent():
    f = _flag()
    del f["sector_members"]
    r = scc.decide(f, _exit("BBB"))                     # BBB is a trim candidate
    assert r["exited"] == ["BBB"] and r["netted"] and r["net_target_dollar"] == 10_000
    r2 = scc.decide(f, _exit("CCC"))                    # CCC is only in trim_excluded_recent
    assert r2["exited"] == ["CCC"] and r2["netted"] and r2["net_target_dollar"] == 15_000
    assert r2["candidates"] == f["trim_candidates"]     # CCC was never a candidate
    r3 = scc.decide(f, _exit("ZZZ"))                    # a sale outside the known members
    assert r3["exited"] == [] and r3["line"] == "🏠 " + _U2


def test_legacy_flag_without_either_list_is_inert():
    f = _flag()
    del f["sector_members"], f["trim_candidates"], f["trim_excluded_recent"]
    r = scc.decide(f, _exit("AAA"))
    assert r["line"] is None and r["candidates"] == []


def test_members_dedup_and_skip_junk_entries():
    f = _flag()
    f["sector_members"] = [{"ticker": "AAA", "market_value": 20_000.0}, "junk", None,
                           {"ticker": "aaa", "market_value": 1.0}, {"ticker": ""},
                           {"ticker": None}]
    r = scc.decide(f, _exit("AAA"))
    assert r["exited"] == ["AAA"] and r["net_target_dollar"] == 0


def test_missing_sector_name_has_a_neutral_fallback():
    f = _flag()
    del f["sector"]
    r = scc.decide(f, _exit("BBB"))
    assert "(sector)" in r["line"] and "None" not in r["line"]


# ── text rules ────────────────────────────────────────────────────────────────

def _all_lines():
    outs = []
    for sv in (30_000.0, 40_000.0, 55_000.0):
        for cover in (_exit("BBB"), _sell("BBB", 12), _cov(_exit("BBB"), _sell("CCC", 7)),
                      _cov(_exit("AAA"), _exit("BBB"), _exit("CCC")),
                      _cov(_sell("AAA", 5), _sell("BBB", 5)),
                      _cov(_exit("AAA"), _sell("ZZZ", 3))):
            outs.append(scc.decide(_flag(sector_value=sv), cover)["line"])
    f = _flag()
    f["sector_members"][1]["market_value"] = None
    outs.append(scc.decide(f, _exit("BBB"))["line"])
    return [o for o in outs if o]


def test_line_has_no_dollar_no_bold_no_share_count_digits():
    lines = _all_lines()
    assert len(lines) >= 10
    for ln in lines:
        assert "$" not in ln and "**" not in ln
        # only percentages (the SECTOR_ELEVATED level)
        assert not re.search(r"\d", re.sub(r"\d+(?:\.\d)?%", "", ln)), ln
        assert "shares" not in ln


def test_covered_line_reads_constant_not_literal():
    r = scc.decide(_flag(), _exit("AAA"))               # post-sale weight at the warn level
    assert f"{SECTOR_ELEVATED:.0f}%" in r["line"]


# ── plan arithmetic ───────────────────────────────────────────────────────────

def test_trim_allocation_on_net_totals_the_net():
    f = _flag()
    r = scc.decide(f, _exit("BBB"))
    alloc = trim_allocation(r["candidates"], r["net_target_dollar"], f["trim_target_denom"])
    assert alloc["target"] == pytest.approx(10_000.0)
    assert alloc["total_allocated"] == pytest.approx(10_000.0)
    assert alloc["shortfall"] == 0
    assert [row["ticker"] for row in alloc["rows"]] == ["AAA"]
    assert sum(row["cut_pp"] for row in alloc["rows"]) == pytest.approx(r["net_target_pp"])


def test_net_zero_allocates_nothing_so_app_must_not_fall_to_legacy_list():
    r = scc.decide(_flag(), _exit("AAA"))
    assert r["covered"]
    alloc = trim_allocation(r["candidates"], r["net_target_dollar"], 100_000.0)
    assert alloc["rows"] == [] and alloc["total_allocated"] == 0.0


def test_net_shortfall_when_remaining_candidates_cannot_cover():
    f = _flag(sector_value=55_000.0)                   # X = 40,000
    r = scc.decide(f, _exit("AAA"))                    # net 20,000; only BBB (10,000) left
    alloc = trim_allocation(r["candidates"], r["net_target_dollar"], 100_000.0)
    assert alloc["total_allocated"] == pytest.approx(10_000.0)
    assert alloc["shortfall"] == pytest.approx(10_000.0)


# ── purity ────────────────────────────────────────────────────────────────────

def test_inputs_never_mutated():
    f = _flag()
    c = _cov(_exit("BBB"), _sell("CCC", 2))
    f0, c0 = copy.deepcopy(f), copy.deepcopy(c)
    scc.decide(f, c)
    assert f == f0 and c == c0


def test_returned_candidates_is_a_copy_of_the_list():
    f = _flag()
    r = scc.decide(f, {})
    r["candidates"].append({"ticker": "X"})
    assert len(f["trim_candidates"]) == 2


def test_result_keys_are_the_spec_shape():
    assert set(scc.decide(_flag(), None)) == {
        "exited", "also_selling", "netted", "covered", "candidates",
        "net_target_dollar", "net_target_pp", "post_pct", "held_back", "redeploy_line", "line"}


def test_net_value_is_a_whole_dollar_ceil():
    r = scc.decide(_flag(), _exit("BBB"))
    assert isinstance(r["net_target_dollar"], int) and r["net_target_dollar"] == 10_000


# ── app.py wiring pins (AST via the shared cache; the suite bans ast.parse on app.py) ─────

def _render_act_card_node():
    import ast
    tree = shared_tree(_APP)
    for n in ast.walk(tree):
        if isinstance(n, ast.FunctionDef) and n.name == "_render_act_card":
            return n
    raise AssertionError("_render_act_card not found")


def test_render_act_card_calls_sector_cap_cover_decide_with_the_view_cover():
    import ast
    fn = _render_act_card_node()
    calls = [n for n in ast.walk(fn)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "decide"
             and isinstance(n.func.value, ast.Name) and n.func.value.id == "sector_cap_cover"]
    assert len(calls) == 1
    args = calls[0].args
    assert [type(a).__name__ for a in args] == ["Name", "Name"]
    assert args[0].id == "_rebal_flag" and args[1].id == "_db_view_cover"


def test_render_act_card_reads_the_netted_plan_fields_not_the_flag_target():
    import ast
    fn = _render_act_card_node()
    keys = {n.slice.value for n in ast.walk(fn)
            if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name)
            and n.value.id == "_sc" and isinstance(n.slice, ast.Constant)}
    assert {"line", "candidates", "net_target_dollar", "net_target_pp", "covered"} <= keys
    # the plan no longer reads the flag's own target / candidates
    flag_gets = {n.args[0].value for n in ast.walk(fn)
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                 and n.func.attr == "get" and isinstance(n.func.value, ast.Name)
                 and n.func.value.id == "_rebal_flag" and n.args
                 and isinstance(n.args[0], ast.Constant)}
    assert "trim_target_dollar" not in flag_gets
    assert "trim_target_pp" not in flag_gets
    assert "trim_candidates" not in flag_gets


def test_render_act_card_line_goes_through_md_bold_and_covered_skips_trim_block():
    import ast
    fn = _render_act_card_node()
    src = source_segment(_APP.read_text(encoding="utf-8"), fn)
    assert "_md_bold(_sc['line'])" in src
    assert 'if _sc["covered"]:' in src and 'elif _trim:' in src
    # the covered branch precedes the trim branch (an empty allocation never reaches the
    # legacy priority list)
    assert src.index('if _sc["covered"]:') < src.index("elif _trim:")


def test_app_imports_the_module_and_synth_schema_untouched_by_name():
    text = _APP.read_text(encoding="utf-8")
    assert "from stock_analyzer import sector_cap_cover" in text


def test_render_act_card_held_back_reads_the_decided_list_in_both_branches():
    fn = _render_act_card_node()
    src = source_segment(_APP.read_text(encoding="utf-8"), fn)
    assert '_sc["held_back"]' in src
    assert 'trim_excluded_recent' not in src
    # one def + one call in the "Trim first" branch + one in the nothing-left branch
    assert src.count("def _held_back_caption():") == 1
    assert src.count("_held_back_caption()") == 3


# ── SectorTrimCashDenom C4: app.py wording (numbers come from the pure module) ──────────

def test_plan_header_says_share_of_invested_holdings_and_drops_pp():
    fn = _render_act_card_node()
    src = source_segment(_APP.read_text(encoding="utf-8"), fn)
    assert "of today's invested holdings)" in src
    assert "({_tt_pp:.1f}% of today's invested holdings)" in src
    assert "{_tt_pp:.0f}pp" not in src
    assert 'f" → {SECTOR_ELEVATED:.0f}%):**"' in src


def test_plan_caption_says_what_stays_invested_even_kept_as_cash():
    fn = _render_act_card_node()
    src = source_segment(_APP.read_text(encoding="utf-8"), fn)
    assert "of what stays invested, " in src and '"even kept as cash"' in src


def test_redeploy_block_renders_the_optional_line_from_decide_under_its_heading():
    fn = _render_act_card_node()
    src = source_segment(_APP.read_text(encoding="utf-8"), fn)
    head = src.index("**Redeploy into — engine-vetted candidates:**")
    cap = src.index('st.caption(_sc["redeploy_line"])')
    assert head < cap < head + 600
    assert 'if _sc["redeploy_line"]:' in src


def test_user_guide_describes_the_cash_basis_without_a_new_literal():
    text = _APP.read_text(encoding="utf-8")
    i = text.index("When your largest sector reaches the **38% sector trim trigger**")   # RiskAdvisorElevatedVsRoom C3
    guide = text[i:text.index('"""', i)]
    assert "even if you keep the proceeds as cash" in guide
    assert "Where to redeploy — optional" in guide
    assert "sum to exactly the reduction needed" not in guide
    assert "other 🔴 Act Today calls sell names outside the sector" in guide


def test_synth_schema_is_bumped_for_the_cash_basis_flag_keys():
    text = _APP.read_text(encoding="utf-8")
    m = re.search(r"_SYNTH_SCHEMA_VER = (\d+)  # bumped: (.*?); was 45:", text)
    assert m and int(m.group(1)) >= 46
    assert "sector_value" in m.group(2) and "trim_basis" in m.group(2)
    assert "SectorTrimCashDenom" in m.group(2)


# ── float hygiene on a full-sector exit / a ~zero remainder (Opus review item 1) ──────────

def test_full_sector_exit_with_float_noise_is_still_netted_and_covered():
    # Members are summed in ticker order (Ev), the sector in book order (S): 1 ulp apart.
    vals = {"AAA": 4896.56, "BBB": 25575.58, "CCC": 23149.46}
    ev = vals["AAA"] + vals["BBB"] + vals["CCC"]
    s_val = vals["CCC"] + vals["BBB"] + vals["AAA"]
    assert ev > s_val and ev - s_val < 1e-9                       # the premise
    f = _flag(sector_value=s_val)
    f["sector_members"] = [{"ticker": t, "market_value": v} for t, v in vals.items()]
    r = scc.decide(f, _cov(_exit("AAA"), _exit("BBB"), _exit("CCC")))
    assert r["netted"] and r["covered"]
    assert r["post_pct"] == pytest.approx(0.0, abs=1e-6)
    assert "which by itself brings Tech down to" in r["line"] and "re-check" not in r["line"]


def test_a_real_excess_of_the_exits_over_the_sector_still_fails_safe():
    f = _flag(sector_value=35_000.0)                              # members sum 35,000 ...
    f["sector_members"][0]["market_value"] = 20_001.0            # ... now 35,001: real, not noise
    r = scc.decide(f, _cov(_exit("AAA"), _exit("BBB"), _exit("CCC")))
    assert not r["netted"] and not r["covered"] and "sized before that sale" in r["line"]


def test_a_noise_sized_remainder_is_zero_not_one_dollar():
    f = _flag()
    f["sector_members"][0]["market_value"] = 20_000.0 - 3.7e-12   # X - Ev ~ 3.6e-12
    assert f["sector_members"][0]["market_value"] < 20_000.0
    r = scc.decide(f, _exit("AAA"))
    assert r["netted"] and r["covered"] and r["net_target_dollar"] == 0
    # a genuine one-dollar remainder still shows as one dollar
    g = _flag()
    g["sector_members"][0]["market_value"] = 19_999.0
    r2 = scc.decide(g, _exit("AAA"))
    assert r2["netted"] and not r2["covered"] and r2["net_target_dollar"] == 1


# ── covered redeploy wording (item 4) and app row / caption wording (item 3) ──────────────

def test_redeploy_line_when_covered_credits_the_sales_not_a_trim_above():
    f = _flag()
    f["sector_members"][0]["market_value"] = 20_000.0
    r = scc.decide(f, _exit("AAA"))
    assert r["covered"]
    assert r["redeploy_line"].startswith(
        f"Optional. Today's Act Today sales already bring Tech to {SECTOR_ELEVATED:.0f}% if you "
        "keep the cash.")
    assert "The trim above" not in r["redeploy_line"]
    # not covered / no cover: the trim above is real
    assert scc.decide(_flag(), _exit("BBB"))["redeploy_line"].startswith(
        "Optional. The trim above already brings")
    assert scc.decide(_flag(), None)["redeploy_line"].startswith(
        "Optional. The trim above already brings")


def test_plan_rows_and_caption_use_percent_of_invested_not_pp():
    src = source_segment(_APP.read_text(encoding="utf-8"), _render_act_card_node())
    assert "{_row['cut_pp']:.1f}% of invested" in src
    assert "{_row['cut_pp']:.0f}pp" not in src
    assert "the $ and % of invested holdings are the target" in src
    assert "the $/pp are the target" not in src


# ── plan_rows: the names Home's 🔎 Rebalance plan renders (HealthOtherDimensionCopy) ───────────

def _legacy_flag():
    """A flag with no size fields at all (a legacy memoized one)."""
    return dict(_flag(), trim_target_dollar=None, trim_target_pp=None, sector_value=None,
                trim_basis=None)


def _rows_of(flag, cover):
    d = scc.decide(flag, cover)
    return [r["ticker"] for r in trim_allocation(d["candidates"], d["net_target_dollar"],
                                                 flag.get("trim_target_denom"))["rows"]]


def test_plan_rows_sized_stops_at_the_target_so_the_second_candidate_is_not_in_the_plan():
    f = _flag()                                   # X = 20,000: the first name (20,000) meets it
    r = scc.plan_rows(f, {})
    assert r == {"names": ["AAA"], "sized": True, "readable": True,
                 "members": ["AAA", "BBB", "CCC"]}


def test_plan_rows_sized_spans_names_until_the_target_is_met():
    f = _flag(sector_value=50_000.0)              # X > 20,000 + 10,000: both candidates, with a shortfall
    r = scc.plan_rows(f, {})
    assert r["names"] == ["AAA", "BBB"] and r["sized"] is True


def test_plan_rows_covered_by_exits_is_no_plan():
    r = scc.plan_rows(_flag(), _exit("AAA"))
    assert scc.decide(_flag(), _exit("AAA"))["covered"] is True
    assert r["names"] == [] and r["readable"] is True


def test_plan_rows_netted_target_uses_the_netted_candidates():
    f = _flag()
    r = scc.plan_rows(f, _exit("BBB"))            # 10,000 left to trim; BBB is dropped as an exit
    assert r["names"] == ["AAA"] == _rows_of(f, _exit("BBB")) and r["sized"] is True


def test_plan_rows_legacy_flag_with_no_target_is_the_unsized_display_top():
    f = _legacy_flag()
    r = scc.plan_rows(f, {})
    assert r["names"] == ["AAA", "BBB"] and r["sized"] is False and r["readable"] is True
    many = dict(f, trim_candidates=[{"ticker": t, "score": 40.0, "market_value": 1.0}
                                    for t in ("A1", "B1", "C1", "D1", "E1")])
    from stock_analyzer.constants import DIVERSIFY_DISPLAY_TOP
    assert scc.plan_rows(many, {})["names"] == ["A1", "B1", "C1"][:DIVERSIFY_DISPLAY_TOP]


def test_plan_rows_legacy_flag_exited_member_is_not_netted_and_is_a_plain_candidate_still():
    f = _legacy_flag()
    r = scc.plan_rows(f, _exit("AAA"))            # not netted: the card's candidates are unchanged
    assert r["names"] == ["AAA", "BBB"] and r["sized"] is False


@pytest.mark.parametrize("sector_value", [20_000.0, 33_000.0, 40_000.0, 50_000.0, 70_000.0])
@pytest.mark.parametrize("cover", [{}, _exit("AAA"), _exit("BBB"), _sell("AAA", 3), _sell("BBB")])
def test_plan_rows_names_equal_the_trim_allocation_rows_home_renders(sector_value, cover):
    f = _flag(sector_value=sector_value)
    d = scc.decide(f, cover)
    r = scc.plan_rows(f, cover)
    if d["covered"] or not d["candidates"]:
        assert r["names"] == []
    elif d["net_target_dollar"] and _rows_of(f, cover):
        assert r["names"] == _rows_of(f, cover) and r["sized"] is True


@pytest.mark.parametrize("flag", [None, 5, "x", [], {}, {"trim_candidates": "x"},
                                  {"trim_candidates": [1, 2]}, {"trim_candidates": None}])
def test_plan_rows_unreadable_flag_is_not_readable_and_names_nothing(flag):
    assert scc.plan_rows(flag, {}) == {"names": [], "sized": False, "readable": False,
                                       "members": None}


@pytest.mark.parametrize("cover", [None, 5, "x", []])
def test_plan_rows_without_a_cover_dict_is_not_readable(cover):
    assert scc.plan_rows(_flag(), cover)["readable"] is False


def test_plan_rows_never_raises_on_junk_fields():
    f = dict(_flag(), trim_target_dollar="x", trim_target_denom=object(), sector_value=object())
    r = scc.plan_rows(f, {})
    assert set(r) == {"names", "sized", "readable", "members"}
    bad = dict(_flag(), trim_candidates=[{"ticker": None, "market_value": "x"},
                                         {"ticker": "ok", "market_value": float("nan")}])
    assert scc.plan_rows(bad, {})["readable"] in (True, False)

"""BetaTrimOvershoot (owner decision 2026-12-04, option i): the Tune-up beta card sells the
smaller of `BETA_TRIM_MAX_FRACTION` and the target-reaching amount, rounded UP to whole shares
so it still reaches the target. `trim_shares` / `beta_levers` / the 10%-correction saving are
all recomputed from that size.

Every book here has a $100,000 portfolio at beta 1.36 with one 2.0-beta name, so the dollars
to reach the 1.3 target are `dollars_to_target_trim(...)` = $8,571.43. The boundary pair
(1714.3 / 1714.2 a share, 10 sh) straddles exactly 5 sh = 50% of the position.
"""
import math
from pathlib import Path

import pytest

from stock_analyzer import act_sell_cover as asc
from stock_analyzer import risk_advisor
from stock_analyzer import tuneup_cover as tc
from stock_analyzer.beta_repair import dollars_to_target_trim
from stock_analyzer.constants import BETA_TRIM_MAX_FRACTION, PORTFOLIO_BETA_ELEVATED
from tests.conftest import find_rec, make_risk_advisor_inputs

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_PV = 100_000.0
_BETA = 1.36
_POS_BETA = 2.0


def _row(px, sh, beta=_POS_BETA, **over):
    row = {"ticker": "HIGH", "weight": px * sh / _PV * 100, "market_value": px * sh,
           "beta": beta, "price": px, "shares": sh}
    row.update(over)
    return row


def _rec(rows, beta=_BETA):
    rows = rows if isinstance(rows, list) else [rows]
    recs = risk_advisor.build_risk_advisor_recommendations(
        *make_risk_advisor_inputs(rows, beta=beta, portfolio_value=_PV))
    return find_rec(recs, "beta")


def _dollars():
    return dollars_to_target_trim(current_beta=_BETA, current_value=_PV,
                                  target=PORTFOLIO_BETA_ELEVATED, position_beta=_POS_BETA)


def _true_beta(weight_frac, f, pos_beta=_POS_BETA, beta=_BETA):
    """The unrounded book beta after selling fraction f of a name of the given weight."""
    return (beta - weight_frac * f * pos_beta) / (1 - weight_frac * f)


def test_the_cap_constant_and_the_dollars_the_book_is_built_on():
    assert BETA_TRIM_MAX_FRACTION == 0.50
    assert PORTFOLIO_BETA_ELEVATED == 1.3
    assert _dollars() == 8571.43


# -- the DELL-like replay: 50% overshoots, the card sells to the target ----------

def test_dell_like_replay_sells_to_the_target_not_half():
    rec = _rec(_row(50.0, 400))
    n = math.ceil(_dollars() / 50.0)                    # 172
    assert n == 172 and rec["trim_shares"] == n
    lv = rec["beta_levers"]["trim"]
    assert lv["reaches_target"] is True
    assert lv["sell_fraction"] == n / 400
    assert lv["trim_dollars"] == round(20_000 * n / 400) == 8_600
    assert lv["new_beta_after"] == 1.30
    assert rec["recommendation"].startswith(
        "Sell ≈43% of **HIGH** (172 sh, ≈$8,600): portfolio beta drops **1.36 → 1.30**, "
        "reaching the 1.3 target (saving ≈$600 in a 10% correction). ")
    assert "Trimming further" not in rec["recommendation"]
    assert "Sell 50%" not in rec["recommendation"]
    assert "needs more than" not in rec["recommendation"]
    assert "A cash-funded add of a defensive name" in rec["recommendation"]
    assert rec["expected_outcome"].startswith(
        "Trimming ≈43% of **HIGH** reduces portfolio beta from 1.36 to **1.30** (the 1.3 target) — "
        "saving ≈$600 in a 10% correction and ≈$1,200 in a 20% bear market. ")
    assert "Full reduction to target 1.3 eliminates" in rec["expected_outcome"]


def test_the_sold_size_really_reaches_the_target_on_the_whole_share_count():
    rec = _rec(_row(50.0, 400))
    f = rec["beta_levers"]["trim"]["sell_fraction"]
    assert _true_beta(0.20, f) <= PORTFOLIO_BETA_ELEVATED
    assert _true_beta(0.20, (rec["trim_shares"] - 1) / 400) > PORTFOLIO_BETA_ELEVATED


def test_the_saving_is_recomputed_from_the_smaller_trim():
    rec = _rec(_row(50.0, 400))
    new = rec["beta_levers"]["trim"]["new_beta_after"]
    saved_10 = round(round(_BETA - new, 2) * _PV * 0.10)
    assert saved_10 == 600 and f"saving ≈${saved_10:,.0f} in a 10% correction" in rec["recommendation"]
    # the old fixed-50% figure for the same book was far larger
    half_new = round(max(_true_beta(0.20, 0.5), 0.3), 2)
    assert round((_BETA - half_new) * _PV * 0.10) > saved_10


# -- round UP: floor shares would stop short of the target -----------------------

def test_whole_shares_round_up_so_the_target_is_actually_reached():
    # 10 sh @ $2,000: D / px = 4.29. Four shares leave the book at 1.304 (still over 1.3)
    # even though it would display as 1.30; five reach it.
    rec = _rec(_row(2000.0, 10))
    assert rec["trim_shares"] == 5
    assert _true_beta(0.20, 4 / 10) > PORTFOLIO_BETA_ELEVATED
    assert _true_beta(0.20, 5 / 10) <= PORTFOLIO_BETA_ELEVATED
    lv = rec["beta_levers"]["trim"]
    assert lv["reaches_target"] is True and lv["sell_fraction"] == 0.5


# -- the cap boundary: inclusive, decided on whole shares ------------------------

def test_target_needing_exactly_the_cap_in_shares_is_to_target_inclusive():
    rec = _rec(_row(1714.3, 10))                      # D / px = 4.99996 -> 5 sh = n_cap
    assert rec["trim_shares"] == 5
    lv = rec["beta_levers"]["trim"]
    assert lv["reaches_target"] is True and lv["sell_fraction"] == 0.5
    assert rec["recommendation"].startswith("Sell ≈50% of **HIGH** (5 sh, ")
    assert "reaching the 1.3 target" in rec["recommendation"]
    assert "Trimming further" not in rec["recommendation"]
    assert "needs more than" not in rec["recommendation"]


def test_target_needing_one_share_more_than_the_cap_is_capped():
    rec = _rec(_row(1714.2, 10))                      # D / px = 5.00025 -> 6 sh > n_cap 5
    assert rec["trim_shares"] == 5
    lv = rec["beta_levers"]["trim"]
    assert lv["reaches_target"] is False and lv["sell_fraction"] == 0.5
    assert lv["within_position"] is True
    # round 2b: the label is the fraction actually sold (5 of 10 sh = exactly 50%) and names
    # the shares, like the to-target form
    assert rec["recommendation"].startswith("Sell ≈50% of **HIGH** (5 sh, ≈$8,571): ")
    assert "reaching the 1.3 target" not in rec["recommendation"]
    assert "Trimming further into **HIGH**" in rec["recommendation"]
    assert "would reach the full 1.3 target on its own" in rec["recommendation"]
    assert rec["expected_outcome"].startswith("Trimming ≈50% of **HIGH** reduces portfolio beta")


def test_the_cap_is_judged_on_whole_shares_not_on_dollars():
    # 11 sh: n_cap = floor(5.5) = 5. D / px = 5.2 -> 6 sh. The DOLLARS (8,571) are under half
    # the position (9,065) but the floored 5 sh cannot reach the target: capped, not to-target.
    px = 8571.43 / 5.2
    rec = _rec(_row(px, 11))
    assert 8571.43 < 0.5 * px * 11
    assert rec["trim_shares"] == 5
    lv = rec["beta_levers"]["trim"]
    assert lv["reaches_target"] is False
    # round 2 (Opus FIX-FIRST): the headline prices the 5 whole shares it names ($8,242), reads
    # "just above" the target (its true beta is 1.3025, not 1.30), and the "further" total (6 sh)
    # is larger than the headline sale
    assert lv["trim_dollars"] == round(5 * px) == 8_242
    # round 2b: 5 of 11 sh is 45%, not the flat cap, and sell_fraction is the real fraction
    assert lv["sell_fraction"] == 5 / 11
    assert rec["expected_outcome"].startswith("Trimming ≈45% of **HIGH** reduces portfolio beta")
    assert rec["recommendation"].startswith(
        "Sell ≈45% of **HIGH** (5 sh, ≈$8,242): portfolio beta drops **1.36 → just above 1.3** "
        "(saving ≈$600 in a 10% correction). Trimming further into **HIGH** — selling "
        "6 sh (≈$9,890, ≈55% of the position) in total — would reach the full 1.3 target "
        "on its own. ")
    assert 6 * px > 5 * px
    assert "to **just above 1.3**" in rec["expected_outcome"]
    assert "1.30" not in rec["recommendation"] and "1.30" not in rec["expected_outcome"]


# -- the target is out of reach / has no solution --------------------------------

def test_target_unreachable_within_the_position_is_capped_with_the_needs_more_sentence():
    # B2 C2: a position too small to show a change (10 sh) is no trim any more, so this one is
    # sized to show 1.36 -> 1.33
    rec = _rec(_row(100.0, 80))                       # D 8,571 > position 8,000
    lv = rec["beta_levers"]["trim"]
    assert lv["within_position"] is False and lv["reaches_target"] is False
    assert lv["dollars_to_target"] > lv["market_value"]
    assert rec["trim_shares"] == 40
    assert rec["recommendation"].startswith("Sell ≈50% of **HIGH** (40 sh, ≈$4,000): ")
    assert "needs more than HIGH alone can supply" in rec["recommendation"]
    assert "Trimming further" not in rec["recommendation"]


def test_position_beta_below_the_book_is_not_trimmed_at_all():
    # R4 C1 (BetaTrimTopBelowBook, owner Q1 (a) 2026-12-06): a top contributor whose beta is
    # below the book's is never sold (it used to "drop" the beta to a HIGHER number); with no
    # name above the book's beta the card sells nothing and says so.
    rec = _rec(_row(50.0, 400, beta=1.2))
    assert rec["beta_levers"]["trim"] is None and rec["trim_shares"] is None
    assert rec["recommendation"].startswith(
        "No holding with a measured beta is above your portfolio's beta (1.36), so trimming "
        "any single one wouldn't lower it. ")
    assert "Sell " not in rec["recommendation"].split("A cash-funded")[0]
    assert "Trimming further" not in rec["recommendation"]
    assert "needs more than" not in rec["recommendation"]


# -- no usable price / unknown share count ---------------------------------------

def test_no_usable_price_sizes_to_target_by_dollars_with_unknown_shares():
    rec = _rec(_row(50.0, 400, price=0.0))
    assert rec["trim_shares"] is None
    lv = rec["beta_levers"]["trim"]
    assert lv["reaches_target"] is True
    assert lv["sell_fraction"] == pytest.approx(_dollars() / 20_000)
    assert rec["recommendation"].startswith(
        "Sell ≈43% of **HIGH** (≈$8,571): portfolio beta drops **1.36 → 1.30**, ")
    assert " sh," not in rec["recommendation"] and " sh)" not in rec["recommendation"]


def test_no_usable_price_and_target_beyond_the_cap_is_capped_with_unknown_shares():
    rec = _rec(_row(50.0, 200, price=0.0))             # position 10,000: D 8,571 > 5,000
    assert rec["trim_shares"] is None
    assert rec["beta_levers"]["trim"]["reaches_target"] is False
    assert rec["recommendation"].startswith("Sell 50% of **HIGH** (≈$5,000): ")


@pytest.mark.parametrize("shares", [None, 0])
def test_unknown_share_count_sizes_shares_from_the_ceiling_of_the_dollars(shares):
    row = _row(50.0, 400)
    if shares is None:
        del row["shares"]
    else:
        row["shares"] = shares
    rec = _rec(row)
    assert rec["trim_shares"] == math.ceil(_dollars() / 50.0) == 172
    lv = rec["beta_levers"]["trim"]
    # the whole-share amount (172 sh x $50) is what the card names and sells
    assert lv["reaches_target"] is True and lv["sell_fraction"] == pytest.approx(8_600 / 20_000)
    assert lv["trim_dollars"] == 8_600
    assert rec["recommendation"].startswith(
        "Sell ≈43% of **HIGH** (172 sh, ≈$8,600): portfolio beta drops **1.36 → 1.30**, ")


def test_the_dollar_cap_is_inclusive_when_the_share_count_or_price_is_unknown():
    # a position of exactly 2 x the target dollars: the target needs exactly the cap (50%)
    mv = 2 * _dollars()
    base = {"ticker": "HIGH", "weight": mv / _PV * 100, "market_value": mv, "beta": _POS_BETA}
    px = _dollars() / 5                                             # exactly 5 whole shares
    no_shares = _rec({**base, "price": px})                         # share count unknown
    assert no_shares["beta_levers"]["trim"]["reaches_target"] is True
    assert no_shares["trim_shares"] == 5
    no_price = _rec({**base, "price": 0.0, "shares": 100})          # no usable price
    assert no_price["beta_levers"]["trim"]["reaches_target"] is True
    assert no_price["trim_shares"] is None
    assert no_price["recommendation"].startswith("Sell ≈50% of **HIGH** (≈$8,571): ")


def test_unknown_share_count_whole_share_amount_over_the_cap_falls_to_the_capped_trim():
    # position $20,000, $6,000 a share, share count unknown: the target's $8,571 is under half
    # the position ($10,000), but 2 whole shares ($12,000) are not -> capped (floor 1 sh), never a
    # to-target sale of more than the cap
    rec = _rec({"ticker": "HIGH", "weight": 20.0, "market_value": 20_000.0, "beta": _POS_BETA,
                "price": 6_000.0})
    lv = rec["beta_levers"]["trim"]
    assert lv["reaches_target"] is False and lv["within_position"] is True
    assert rec["trim_shares"] == 1 and lv["sell_fraction"] == 0.3     # $6,000 of $20,000
    # the headline prices the 1 whole share it names ($6,000); the further total (2 sh) is larger
    assert lv["trim_dollars"] == rec["trim_shares"] * 6_000 == 6_000
    assert rec["recommendation"].startswith(
        "Sell ≈30% of **HIGH** (1 sh, ≈$6,000): portfolio beta drops **1.36 → 1.32** "
        "(saving ≈$400 in a 10% correction). Trimming further into **HIGH** — selling "
        "2 sh (≈$12,000, ≈60% of the position) in total — would reach the full 1.3 target "
        "on its own. ")
    assert lv["new_beta_after"] > PORTFOLIO_BETA_ELEVATED


def test_price_above_the_position_with_unknown_shares_never_sizes_a_share_it_cannot_sell():
    rec = _rec({"ticker": "HIGH", "weight": 20.0, "market_value": 20_000.0, "beta": _POS_BETA,
                "price": 25_000.0})
    assert rec["beta_levers"]["trim"]["reaches_target"] is False
    assert rec["trim_shares"] == 0


def test_unknown_share_count_beyond_the_cap_keeps_todays_floor():
    rec = _rec({"ticker": "HIGH", "weight": 10.0, "market_value": 10_000.0, "beta": _POS_BETA,
                "price": 33.0})                       # D 8,571 > 5,000: capped; floor(5000/33)
    assert rec["trim_shares"] == math.floor(5_000 / 33.0 + 1e-9) == 151
    assert rec["beta_levers"]["trim"]["reaches_target"] is False


def test_a_sub_share_position_capped_still_sizes_no_trade():
    # half a share at $50,000 (25% of the book): the cap floors to 0 whole shares (B2 C2: a
    # sub-share position too small to show a change is no trim, so this one is large enough to)
    rec = _rec(_row(50_000.0, 0.5))
    assert rec["trim_shares"] == 0 and isinstance(rec["trim_shares"], int)
    assert rec["beta_levers"]["trim"]["reaches_target"] is False
    # sub-share: no shares to price, so the old flat text from the constant; W1 C2 says the sale
    # is under one whole share, and drops "Trimming further" because 1.27 is already below the target
    assert rec["recommendation"].startswith(
        "Sell 50% of **HIGH** (≈$12,500, under one whole share): ")
    assert "Trimming further" not in rec["recommendation"]
    assert rec["expected_outcome"].startswith("Trimming 50% of **HIGH** reduces")


# -- the to-target book fraction is sold dollars / pv, not the rounded weight column -------

_POS3 = 3.0


def _pv_basis_beta(sold_dollars, pos_beta):
    frac = sold_dollars / _PV
    return (_BETA - frac * pos_beta) / (1 - frac)


def _weighted_row(weight):
    """236 sh @ $50 = $11,800 (11.8% of the book) with a deliberately different Weight (%)."""
    return {"ticker": "HIGH", "weight": weight, "market_value": 11_800.0, "beta": _POS3,
            "price": 50.0, "shares": 236}


@pytest.mark.parametrize("weight", [14.0, 9.0, 11.8])
def test_to_target_beta_is_on_the_pv_basis_whatever_the_weight_column_says(weight):
    D = dollars_to_target_trim(current_beta=_BETA, current_value=_PV,
                               target=PORTFOLIO_BETA_ELEVATED, position_beta=_POS3)
    n = math.ceil(D / 50.0)                                   # 71 sh = $3,550
    rec = _rec(_weighted_row(weight))
    lv = rec["beta_levers"]["trim"]
    assert lv["reaches_target"] is True and rec["trim_shares"] == n == 71
    true_beta = _pv_basis_beta(n * 50.0, _POS3)
    assert true_beta <= PORTFOLIO_BETA_ELEVATED + 1e-9        # reaches the target without the clamp
    assert lv["new_beta_after"] == min(round(true_beta, 2), PORTFOLIO_BETA_ELEVATED) == 1.30
    assert "drops **1.36 → 1.30**, reaching the 1.3 target" in rec["recommendation"]


def test_to_target_trim_dollars_is_the_whole_share_amount_not_market_value_times_fraction():
    # a stale market value ($20,000) against 600 sh @ $33.3 ($19,980): the card names 258 sh x
    # $33.3 = $8,591, not mv x fraction ($8,600)
    row = {"ticker": "HIGH", "weight": 20.0, "market_value": 20_000.0, "beta": _POS_BETA,
           "price": 33.3, "shares": 600}
    rec = _rec(row)
    lv = rec["beta_levers"]["trim"]
    assert rec["trim_shares"] == 258 and lv["reaches_target"] is True
    assert lv["trim_dollars"] == round(258 * 33.3) == 8_591
    assert "(258 sh, ≈$8,591)" in rec["recommendation"]
    assert lv["sell_fraction"] == 258 / 600


# -- round 2: helpers, "<1%", unrounded position beta ---------------------------------

def test_just_above_helper_boundaries():
    f = risk_advisor.capped_beta_reads_just_above_target
    # true 1.3025 shown as 1.30 against a 1.3 target: just above
    assert f(1.36, 0.0824176, 2.0, 1.30, 1.3) is True
    # a shown figure above the target says itself; a true figure at or under it is not "above"
    assert f(1.36, 0.05, 2.0, 1.33, 1.3) is False          # shown 1.33 > 1.3
    assert f(1.36, 0.0857143, 2.0, 1.30, 1.3) is False     # true 1.3 exactly: not above
    assert f(1.36, 0.10, 2.0, 1.29, 1.3) is False          # true < target
    for bad in (None, float("nan"), "x"):
        assert f(bad, 0.08, 2.0, 1.30, 1.3) is False
        assert f(1.36, bad, 2.0, 1.30, 1.3) is False
        assert f(1.36, 0.08, bad, 1.30, 1.3) is False
    assert f(1.36, -0.1, 2.0, 1.30, 1.3) is False
    assert f(1.36, 0.9991, 2.0, 1.30, 1.3) is False


def test_sell_pct_label_never_reads_zero():
    assert risk_advisor.sell_pct_label(0.43) == "≈43%"
    assert risk_advisor.sell_pct_label(0.0051) == "≈1%"
    assert risk_advisor.sell_pct_label(0.0049) == "<1%"
    assert risk_advisor.sell_pct_label(0.00375) == "<1%"
    assert risk_advisor.sell_pct_label(0.005) == "<1%"          # round(0.5) is 0


def test_a_to_target_sale_under_half_a_percent_reads_less_than_one_percent():
    # book beta 1.31, a beta-4.0 position of $80,000: the target needs $370.37 -> 8 sh of 1,600
    # (0.5%); B2 C2: the card must show a change (1.31 -> 1.30), so the book sits 0.01 above it
    rec = _rec(_row(50.0, 1600, beta=4.0), beta=1.31)
    assert rec["trim_shares"] == 8 and rec["beta_levers"]["trim"]["reaches_target"] is True
    assert rec["recommendation"].startswith("Sell <1% of **HIGH** (8 sh, ≈$400): ")
    assert rec["expected_outcome"].startswith("Trimming <1% of **HIGH** reduces")
    assert "≈0%" not in rec["recommendation"] and "≈0%" not in rec["expected_outcome"]


def test_the_math_uses_the_unrounded_position_beta_and_the_label_the_rounded_one():
    # position beta 1.6049 (labelled 1.60): the dollars to target are solved from 1.6049
    rec = _rec(_row(50.0, 1200, beta=1.6049))
    lv = rec["beta_levers"]["trim"]
    d_raw = dollars_to_target_trim(current_beta=_BETA, current_value=_PV,
                                   target=PORTFOLIO_BETA_ELEVATED, position_beta=1.6049)
    d_rounded = dollars_to_target_trim(current_beta=_BETA, current_value=_PV,
                                       target=PORTFOLIO_BETA_ELEVATED, position_beta=1.6)
    assert d_raw != d_rounded
    assert lv["dollars_to_target"] == d_raw and lv["position_beta"] == 1.6
    assert rec["trim_shares"] == math.ceil(d_raw / 50.0) == 394
    assert _pv_basis_beta(394 * 50.0, 1.6049) <= PORTFOLIO_BETA_ELEVATED + 1e-9
    assert "β 1.60" in rec["root_tickers"][0]["label"]
    # the capped trim uses it too: 116 sh ($5,800) off a 1.6049 name reads 1.34, where the
    # rounded 1.60 would read 1.35
    capped = _rec(_row(50.0, 233, beta=1.6049))
    assert capped["trim_shares"] == 116 and capped["beta_levers"]["trim"]["reaches_target"] is False
    assert capped["beta_levers"]["trim"]["new_beta_after"] == round(_pv_basis_beta(5_800.0, 1.6049), 2) == 1.34
    assert "drops **1.36 → 1.34**" in capped["recommendation"]


# -- structured payload ----------------------------------------------------------

def test_levers_carry_the_renamed_keys_and_the_new_ones():
    lv = _rec(_row(50.0, 400))["beta_levers"]["trim"]
    assert set(lv) == {"ticker", "position_beta", "trim_dollars", "new_beta_after", "sell_fraction",
                       "reaches_target", "market_value", "dollars_to_target", "within_position"}
    assert "dollars_50pct" not in lv and "new_beta_50pct" not in lv


# -- the constant is the cap, no literal left ------------------------------------

def test_the_cap_comes_from_the_constant(monkeypatch):
    monkeypatch.setattr(risk_advisor, "BETA_TRIM_MAX_FRACTION", 0.25)
    rec = _rec(_row(2000.0, 10))                      # target needs 5 sh; 25% caps at 2
    assert rec["trim_shares"] == 2
    lv = rec["beta_levers"]["trim"]
    assert lv["reaches_target"] is False and lv["sell_fraction"] == 0.2     # 2 of 10 sh
    assert lv["trim_dollars"] == 4_000                 # 2 whole shares x $2,000
    assert rec["recommendation"].startswith("Sell ≈20% of **HIGH** (2 sh, ≈$4,000): ")
    assert rec["expected_outcome"].startswith("Trimming ≈20% of **HIGH** reduces portfolio beta")
    # no usable price: the flat label comes from the constant
    monkeypatch.setattr(risk_advisor, "BETA_TRIM_MAX_FRACTION", 0.25)
    flat = _rec(_row(50.0, 200, price=0.0))
    assert flat["recommendation"].startswith("Sell 25% of **HIGH** (≈$2,500): ")
    assert flat["expected_outcome"].startswith("Trimming 25% of **HIGH** reduces")
    monkeypatch.setattr(risk_advisor, "BETA_TRIM_MAX_FRACTION", 0.90)
    assert _rec(_row(2000.0, 10))["beta_levers"]["trim"]["reaches_target"] is True


def test_no_fifty_percent_literal_is_left_in_the_trim_sizing():
    src = (ROOT / "stock_analyzer" / "risk_advisor.py").read_text(encoding="utf-8")
    assert "_tf   = 0.50" not in src and "_tf = 0.50" not in src
    assert "BETA_TRIM_MAX_FRACTION" in src
    assert "Sell 50%" not in src and "Trimming 50%" not in src


def test_the_displayed_beta_never_reads_above_the_target(monkeypatch):
    # A target that is not on the 2-decimal grid (1.256): 280 sh @ $100 sells 140 sh, which
    # leaves the book at 1.2558 (at or under the target) but the 2-decimal rounding reads 1.26,
    # above it. The clamp keeps the shown figure at the target.
    monkeypatch.setattr(risk_advisor, "PORTFOLIO_BETA_ELEVATED", 1.256)
    rec = _rec(_row(100.0, 280))
    lv = rec["beta_levers"]["trim"]
    assert lv["reaches_target"] is True and rec["trim_shares"] == 140
    assert _true_beta(0.28, lv["sell_fraction"]) <= 1.256
    assert round(_true_beta(0.28, lv["sell_fraction"]), 2) > 1.256      # the unclamped reading
    assert lv["new_beta_after"] == 1.256


# -- Act-sell comparison ---------------------------------------------------------

def test_an_act_sell_of_the_target_reaching_shares_now_covers_the_beta_card():
    rec = _rec(_row(50.0, 400))
    n = rec["trim_shares"]
    card = {"type": "beta", "priority": "MEDIUM", "title": "t", "problem": "p",
            "recommendation": rec["recommendation"], "tickers": ["HIGH"],
            "subject": rec["beta_levers"]["trim"]["ticker"], "trim_shares": n}
    covered = tc.reconcile_trim_drivers([card], {"HIGH": {"exit": False, "shares": n}})
    assert covered["cards"] == [] and len(covered["notes"]) == 1
    short = tc.reconcile_trim_drivers([card], {"HIGH": {"exit": False, "shares": n - 1}})
    assert [c["type"] for c in short["cards"]] == ["beta"] and "act_cover_note" in short["cards"][0]
    # the old 50% count (200 sh) was larger than a 172-share Act sell: that sale used to leave it
    assert asc.cover_state({"exit": False, "shares": n}, 200) == asc.STATE_PARTIAL
    assert asc.cover_state({"exit": False, "shares": n}, n) == asc.STATE_COVERED


# -- app.py wiring ---------------------------------------------------------------

def test_app_reads_the_renamed_lever_keys():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    # A4 C1: the Risk Analysis leverage block that read `_bl_trim["trim_dollars"]` /
    # `new_beta_after` is gone (Tune-up never sells), so the lever keys are no longer read there.
    assert '_bl_trim["trim_dollars"]' not in src
    assert '_bl_trim.get("new_beta_after")' not in src
    assert "dollars_50pct" not in src and "new_beta_50pct" not in src

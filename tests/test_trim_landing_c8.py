"""R4 C8 (docs/plans/r4-sell-cards.md §1 #10 WeakTrimTargetPct, #11 LargestWeakTwice).

A weak-large / earnings-week trim is sized in whole shares, FLOORED, so it lands at or above
the target weight. The cards used to print the target as the landing. `trim_landing` works out
the landing and decides the text (one decision, used by app.py's `_fmt_action`, the Act Today
fold and the Signals trim). The weak-large rule fires for every large weak holding, so the
wording no longer calls any one of them "the largest".

Every threshold is read from `constants.py`. app.py is never imported: its `_fmt_action` is
cut out of the source and run against stubs."""
import re
from datetime import date
from pathlib import Path

import pytest

import stock_analyzer.daily_briefing as db
from stock_analyzer import act_trim_fold as fold_mod
from stock_analyzer import trim_landing as tl
from stock_analyzer import trim_sizing as ts
from stock_analyzer.constants import (
    EARNINGS_OVERWEIGHT_TRIM_TO_PCT,
    LARGE_POSITION_WEIGHT_PCT,
    WEAK_CONVICTION_SCORE,
    WEAK_LARGE_TRIM_TO_PCT,
)
from tests.conftest import make_port_df

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")
_TODAY = date(2026, 7, 27)
_PV = 100_000.0


# ------------------------------------------------------------------ landing_weight

def test_landing_weight_snow_example_lands_at_9_3_not_the_target():
    # 4 shares at 12.4%, 8.0% target: floor(4 * 4.4 / 12.4) = 1 share sold, 3 kept.
    assert ts.shares_to_trim(4, 12.4, 8.0) == 1
    assert tl.landing_weight(4, 12.4, 1) == pytest.approx(9.3)
    assert f"{tl.landing_weight(4, 12.4, 1):.1f}" == "9.3"


def test_landing_weight_exact_case_equals_the_target():
    assert ts.shares_to_trim(10, 10.0, 8.0) == 2
    assert tl.landing_weight(10, 10.0, 2) == pytest.approx(8.0)


def test_landing_weight_is_the_inverse_of_shares_to_trim_for_a_grid():
    for shares in (1, 2, 3, 4, 5, 7, 10, 33, 100):
        for w in (10.4, 12.0, 14.7, 21.3):
            for target in (8.0, 10.0):
                n = ts.shares_to_trim(shares, w, target)
                land = tl.landing_weight(shares, w, n)
                assert land is not None and land >= target - 1e-9     # floored: never below target
                if n < shares:
                    assert land < w + 1e-9


def test_landing_weight_selling_every_share_is_zero():
    assert tl.landing_weight(5, 12.0, 5) == 0.0


@pytest.mark.parametrize("shares,w,n", [
    (float("nan"), 12.0, 1), (4, float("nan"), 1), (4, 12.0, float("nan")),
    (float("inf"), 12.0, 1), (4, float("inf"), 1),
    (0, 12.0, 0), (-3, 12.0, 1), (4, -1.0, 1),
    (4, 12.0, -1), (4, 12.0, 5),
    (None, 12.0, 1), (4, None, 1), (4, 12.0, None), ("x", 12.0, 1),
    (True, 12.0, 1), (4, 12.0, True),
])
def test_landing_weight_bad_input_is_none(shares, w, n):
    assert tl.landing_weight(shares, w, n) is None


# ------------------------------------------------------------------ move_parts / move_text

def test_move_text_landing_above_target_names_the_landing_and_the_target():
    assert tl.move_text(12.4, 8.0, 9.3) == "12.4% → ≈9.3% (target 8.0%)"
    assert tl.move_parts(12.4, 8.0, 9.3) == ("12.4% → ≈9.3%", "target 8.0%")


def test_move_text_landing_equal_to_target_at_a_tenth_has_no_target_clause():
    assert tl.move_text(10.0, 8.0, 8.0) == "10.0% → 8.0%"
    assert tl.move_text(12.0, 8.0, 8.04) == "12.0% → 8.0%"          # 8.04 shows as 8.0
    assert tl.move_parts(12.0, 8.0, 8.04) == ("12.0% → 8.0%", None)


@pytest.mark.parametrize("landing", [None, float("nan"), float("inf"), "x", -1.0, 50.0])
def test_move_text_without_a_usable_landing_is_the_legacy_text(landing):
    assert tl.move_text(12.4, 8.0, landing) == "12.4% → 8.0%"
    assert tl.move_parts(12.4, 8.0, landing) == ("12.4% → 8.0%", None)
    assert tl.move_text(12.4, 8.0) == "12.4% → 8.0%"


# ------------------------------------------------------------------ the builders stamp it

def _wl_df(shares, extra_weight=2.0, price=100.0):
    return make_port_df([{
        "ticker": "AAA", "weight": LARGE_POSITION_WEIGHT_PCT + extra_weight,
        "score": WEAK_CONVICTION_SCORE - 10, "price": price, "shares": shares,
    }])


def _find(items, ticker, reason_key):
    return next(i for i in items if str(i.get("ticker")).upper() == ticker
                and (i.get("action") or {}).get("reason_key") == reason_key)


def test_weak_large_builder_stamps_landing_weight_from_the_sizing_inputs():
    w = LARGE_POSITION_WEIGHT_PCT + 2.4
    items = db._review_list(_wl_df(4, 2.4), [], [], {}, _TODAY, portfolio_value=_PV)
    a = _find(items, "AAA", "weak_large")["action"]
    n = ts.shares_to_trim(4, w, WEAK_LARGE_TRIM_TO_PCT)
    assert a["trim_shares"] == n >= 1
    assert a["landing_weight"] == pytest.approx(w * (4 - n) / 4)
    assert a["landing_weight"] > WEAK_LARGE_TRIM_TO_PCT          # the floored trade lands above the target
    assert a["target_weight"] == WEAK_LARGE_TRIM_TO_PCT


def test_earnings_week_builder_stamps_landing_weight_from_the_sizing_inputs():
    n_pos = 8
    floor = db._dynamic_overweight_floor(n_pos)
    w = floor + 3.0
    strong = WEAK_CONVICTION_SCORE + 20
    rows = [{"ticker": "AAA", "weight": w, "score": strong, "shares": 7, "price": 100.0}] + [
        {"ticker": f"FILL{i}", "weight": 5.0, "score": strong} for i in range(n_pos - 1)]
    items = db._review_list(make_port_df(rows), [], [], {"AAA": {"earnings": "2026-07-29"}},
                            _TODAY, portfolio_value=_PV)
    a = _find(items, "AAA", "earnings")["action"]
    dec = ts.earnings_week_decision(w, n_pos, 7)
    assert a["type"] == "TRIM_TO_TARGET" and a["trim_shares"] == dec["trim_shares"] >= 1
    assert a["target_weight"] == EARNINGS_OVERWEIGHT_TRIM_TO_PCT
    assert a["landing_weight"] == pytest.approx(w * (7 - dec["trim_shares"]) / 7)
    assert a["landing_weight"] > a["target_weight"]


# ------------------------------------------------------------------ the fold prints it

def _weak_item(shares, w, landing, score=40.0):
    a = {"type": "TRIM_TO_TARGET", "trim_shares": shares, "trim_dollars": shares * 100.0,
         "from_weight": w, "target_weight": WEAK_LARGE_TRIM_TO_PCT, "reason_key": "weak_large"}
    if landing is not None:
        a["landing_weight"] = landing
    return {"priority": "medium", "icon": "🔍", "ticker": "AAA", "headline": "large weak holding",
            "action": a, "why": "weak why", "trigger": "t", "weight": w,
            "_u6_kind": "weak_large", "_u6_score": score, fold_mod.FOLD_KEY: "AAA"}


def _earn_item(shares, w, target, landing):
    a = {"type": "TRIM_TO_TARGET", "trim_shares": shares, "trim_dollars": shares * 100.0,
         "from_weight": w, "target_weight": target, "reason_key": "earnings"}
    if landing is not None:
        a["landing_weight"] = landing
    return {"priority": "medium", "icon": "📅", "ticker": "AAA", "headline": "earnings in 3d",
            "action": a, "why": "e", "trigger": "t", "weight": w, "_u6_kind": "earnings",
            fold_mod.FOLD_KEY: "AAA", "_fold_label": "in 3d"}


_SELL = {"ticker": "AAA", "kind": "sell_signal", "priority": "high", "directive": "D.",
         "why": "W.", "reason": "D. W."}


def _tail(item):
    out, payloads = fold_mod.fold([item], [dict(_SELL)])
    return payloads["AAA"]


def test_fold_weak_large_tail_prints_the_landing_and_the_target():
    p = _tail(_weak_item(1, 12.4, 9.3))
    assert p["directive_tail"] == (
        f" At minimum, trim 12.4% → ≈9.3% (target {WEAK_LARGE_TRIM_TO_PCT:.1f}%) (1 share).")
    assert p["why_tail"].startswith(" Also a large weak holding: weight 12.4%")


def test_fold_weak_large_tail_exact_landing_has_no_target_clause():
    p = _tail(_weak_item(2, 10.0, WEAK_LARGE_TRIM_TO_PCT))
    assert p["directive_tail"] == f" At minimum, trim 10.0% → {WEAK_LARGE_TRIM_TO_PCT:.1f}% (2 shares)."


def test_fold_earnings_tail_and_first_sentence_print_the_landing():
    t = EARNINGS_OVERWEIGHT_TRIM_TO_PCT
    p = _tail(_earn_item(3, 20.0, t, 14.0))
    assert p["directive_tail"] == (
        f" At minimum, trim 20.0% → ≈14.0% (target {t:.1f}%) before the earnings report (3 shares).")
    assert f"trims 20.0% → ≈14.0% (target {t:.1f}%) before the report." in p["why_tail"]


def test_fold_legacy_action_without_landing_prints_todays_text():
    t = EARNINGS_OVERWEIGHT_TRIM_TO_PCT
    pw = _tail(_weak_item(40, 14.0, None))
    assert pw["directive_tail"] == f" At minimum, trim 14.0% → {WEAK_LARGE_TRIM_TO_PCT:.1f}% (40 shares)."
    pe = _tail(_earn_item(30, 14.0, t, None))
    assert pe["directive_tail"] == f" At minimum, trim 14.0% → {t:.1f}% before the earnings report (30 shares)."
    assert pe["why_tail"] == (
        f" Earnings in 3d: the earnings-week rule trims 14.0% → {t:.1f}% before the report.")


def test_fold_candidate_carries_landing_weight_from_the_action():
    c = fold_mod._candidate_from_item(_weak_item(1, 12.4, 9.3))
    assert c["landing_weight"] == 9.3
    c2 = fold_mod._candidate_from_item(_weak_item(1, 12.4, None))
    assert c2["landing_weight"] is None


# ------------------------------------------------------------------ app.py _fmt_action

def _fmt_action_fn():
    start = _APP.index("def _fmt_action(")
    end = _APP.index("\ndef _render_holdings_table", start)
    ns = {
        "trim_landing": tl, "brief_trim_merge": None,
        "_share_word": lambda n: "share" if n == 1 else "shares",
        "_HOME_ELEVATED": "E", "_HOME_CALM": "C",
    }
    exec(_APP[start:end], ns)       # noqa: S102 - the function's own source, stubs for its globals
    return ns["_fmt_action"]


def _action(landing="absent", **kw):
    a = {"type": "TRIM_TO_TARGET", "trim_shares": 1, "trim_dollars": 295.0,
         "from_weight": 12.4, "target_weight": 8.0, "reason_key": "weak_large"}
    a.update(kw)
    if landing != "absent":
        a["landing_weight"] = landing
    return a


def test_home_card_prints_the_landing_and_names_the_target():
    assert _fmt_action_fn()(_action(9.3)) == (
        "E", "ACT", "Trim 12.4% → ≈9.3% (1 share ≈ $295; target 8.0%).")


def test_home_card_exact_landing_prints_the_target_as_before():
    assert _fmt_action_fn()(_action(8.0, trim_shares=2, trim_dollars=590.0)) == (
        "E", "ACT", "Trim 12.4% → 8.0% (2 shares ≈ $590).")


@pytest.mark.parametrize("landing", ["absent", None])
def test_home_card_legacy_action_is_byte_identical_to_the_old_text(landing):
    assert _fmt_action_fn()(_action(landing, trim_shares=2, trim_dollars=590.0)) == (
        "E", "ACT", "Trim 12.4% → 8.0% (2 shares ≈ $590).")


def test_signals_trim_card_sizes_no_landing_of_its_own():
    # A4 C3a-ii (2026-12-22): the 📡 Signals trim card relays 🏠 Act Today's decision
    # (`signals_card_decision`) and prints no sale size, so it no longer computes a landing
    # weight; Act Today's own trim (the Brief) keeps the landing decision tested above.
    start = _APP.index('st.subheader("💡 Signal-Driven Actions")')
    block = _APP[start:_APP.index("with _sa_tab2:", start)]
    assert "signals_card_decision.decide_read(" in block
    assert "trim_landing." not in block
    assert "→ ≈{_tw:.0f}%" not in block


def test_synth_schema_is_bumped_for_landing_weight():
    line = next(ln for ln in _APP.splitlines() if ln.lstrip().startswith("_SYNTH_SCHEMA_VER = "))
    m = re.match(r"\s*_SYNTH_SCHEMA_VER = (\d+)  # bumped: (.*)$", line)
    assert m and int(m.group(1)) >= 58
    assert "landing_weight" in m.group(2).split("; was 57:")[0]
    assert "; was 57: a folded Act card carries earnings_rider" in line


# ------------------------------------------------------------------ the wording

@pytest.mark.parametrize("name", ["stock_analyzer/daily_briefing.py", "stock_analyzer/act_trim_fold.py"])
def test_no_largest_weak_wording_left_in_the_sources(name):
    src = (ROOT / name).read_text(encoding="utf-8")
    assert "largest weak" not in src
    assert "largest position with weakest" not in src


def test_two_weak_large_cards_in_one_brief_neither_claims_largest():
    df = make_port_df([
        {"ticker": "AAA", "weight": LARGE_POSITION_WEIGHT_PCT + 2, "score": WEAK_CONVICTION_SCORE - 10,
         "shares": 40},
        {"ticker": "BBB", "weight": LARGE_POSITION_WEIGHT_PCT + 3, "score": WEAK_CONVICTION_SCORE - 12,
         "shares": 40},
    ])
    items = db._review_list(df, [], [], {}, _TODAY, portfolio_value=_PV)
    cards = [i for i in items if (i.get("action") or {}).get("reason_key") == "weak_large"]
    assert sorted(i["ticker"] for i in cards) == ["AAA", "BBB"]
    for c in cards:
        assert c["headline"].startswith("large weak holding — ")
        assert "a large position with weak conviction" in c["why"]
        assert "largest" not in (c["headline"] + c["why"]).lower()


def test_weak_large_watch_variant_gets_the_same_wording():
    items = db._review_list(_wl_df(2, 2.0, price=6000.0), [], [], {}, _TODAY, portfolio_value=_PV)
    w = next(i for i in items if i["ticker"] == "AAA")
    assert w["action"] == {"type": "WATCH"}
    assert w["headline"].startswith("large weak holding — ")
    assert "a large position with weak conviction" in w["why"]
    assert "largest" not in (w["headline"] + w["why"]).lower()


def test_fold_first_sentence_says_a_large_weak_holding():
    p = _tail(_weak_item(40, 14.0, None))
    assert p["why_tail"].startswith(" Also a large weak holding: weight 14.0%")

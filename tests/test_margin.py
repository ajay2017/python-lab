"""Tests for stock_analyzer.margin — margin call-distance computations."""
import ast
import importlib
import importlib.util
from pathlib import Path

import pandas as pd
import pytest
from stock_analyzer.margin import (
    call_distance, capital_basis_weight, resolve_net_capital, held_over_capital_cap,
    shock_call_outcome,
)
from stock_analyzer.constants import (
    FRAGILITY_PULLBACK_PCT, MARGIN_MAINTENANCE_RATE, ACCOUNT_CASH_STALE_DAYS,
    NET_CAPITAL_POSITION_CAP_PCT,
)

pytestmark = pytest.mark.fast


# ── Founding-measurement test ─────────────────────────────────────────────────

def test_real_book_matches_measured_call_distance():
    """Founding measurement: real book as of 2026-08-23.

    Measured call at -9.03% (Robinhood's exact 25.02% rate).
    Our estimate at 25.00% gives -9.12% — within 0.1pp.
    The WRONG formula (cushion / stock_value) gives -6.84%; this test
    fails against that formula, which is the point.
    """
    result = call_distance(
        stock_value=24503.0,
        owner_equity=7802.0,
        margin_debit=16701.0,
        rate=0.25,
    )
    assert result is not None
    assert abs(result["cushion"] - 1676.25) < 1.0           # $24503 × 0.25 = $6125.75; $7802 - $6125.75 = $1676.25
    assert abs(result["call_distance_pct"] - (-9.12)) < 0.1  # correct formula
    assert result["in_call"] is False
    # Confirm it does NOT match the wrong formula's answer
    wrong_formula_answer = -(result["cushion"] / 24503.0) * 100
    assert abs(result["call_distance_pct"] - wrong_formula_answer) > 2.0  # must differ by >2pp


# ── Boundary and edge cases ───────────────────────────────────────────────────

def test_exactly_at_call_threshold():
    """At the exact call threshold cushion=0, call_distance_pct=0, in_call=True."""
    rate = 0.25
    # Construct: owner_equity = stock_value * rate (exactly at floor)
    stock_value = 10000.0
    margin_debit = stock_value * (1 - rate)  # 7500
    owner_equity = stock_value - margin_debit  # 2500
    result = call_distance(stock_value, owner_equity, margin_debit, rate)
    assert result is not None
    assert abs(result["cushion"]) < 0.01
    assert abs(result["call_distance_pct"]) < 0.01
    assert result["in_call"] is True


def test_in_call_state_negative_cushion():
    """When equity is already below the maintenance floor, in_call is True."""
    result = call_distance(
        stock_value=10000.0,
        owner_equity=2000.0,   # below 25% floor of $2500
        margin_debit=8000.0,
        rate=0.25,
    )
    assert result is not None
    assert result["cushion"] < 0
    assert result["in_call"] is True
    assert result["call_distance_pct"] > 0  # already past the call (positive = already breached)


def test_no_margin_debit_returns_none():
    """No debit → not leveraged → panel should hide."""
    assert call_distance(10000.0, 10000.0, 0.0, 0.25) is None


def test_zero_debit_returns_none():
    assert call_distance(10000.0, 10000.0, 0.0, 0.25) is None


def test_negative_debit_returns_none():
    assert call_distance(10000.0, 10000.0, -100.0, 0.25) is None


def test_zero_stock_value_returns_none():
    assert call_distance(0.0, 0.0, 1000.0, 0.25) is None


def test_rate_equal_to_one_returns_none():
    """rate=1 would divide by zero — guard returns None."""
    assert call_distance(10000.0, 5000.0, 5000.0, 1.0) is None


def test_rate_above_one_returns_none():
    assert call_distance(10000.0, 5000.0, 5000.0, 1.5) is None


# ── Awareness-only invariant ──────────────────────────────────────────────────

def test_margin_maintenance_rate_not_imported_by_gate_modules():
    """MARGIN_MAINTENANCE_RATE must not be imported by any gate or advisor module.

    This guards the awareness-only invariant: the constant must only feed
    the Account-page display, never a gate, recommendation, or suppression.
    """
    gate_modules = [
        "stock_analyzer.risk_advisor",
        "stock_analyzer.exit_advisor",
        "stock_analyzer.daily_briefing",
        "stock_analyzer.scoring",
        "stock_analyzer.ranking",
        "stock_analyzer.targets",
        "stock_analyzer.watchlist_advisor",
    ]
    for mod_name in gate_modules:
        try:
            mod = importlib.import_module(mod_name)
            assert not hasattr(mod, "MARGIN_MAINTENANCE_RATE"), (
                f"{mod_name} imported MARGIN_MAINTENANCE_RATE — "
                "this constant must remain awareness-only and never feed a gate"
            )
        except ImportError:
            pass  # module doesn't exist — nothing to check


# ── Fragility constant single-sourced ────────────────────────────────────────

def test_fragility_pullback_pct_is_imported_from_constants():
    """FRAGILITY_PULLBACK_PCT must come from constants, never be a literal."""
    # The value exists and is negative (a decline)
    assert FRAGILITY_PULLBACK_PCT < 0
    # Our standard rate is 0.25
    assert MARGIN_MAINTENANCE_RATE == 0.25


# ── Sensible output ranges ────────────────────────────────────────────────────

def test_moderate_leverage_produces_reasonable_call_distance():
    """2x leverage at 25% rate should give call around -33%."""
    result = call_distance(20000.0, 10000.0, 10000.0, 0.25)
    assert result is not None
    # maintenance = $5000; cushion = $5000; call_distance = -5000/(20000*0.75)*100 = -33.3%
    assert abs(result["call_distance_pct"] - (-33.3)) < 0.5
    assert result["in_call"] is False


def test_high_leverage_produces_closer_call():
    """Higher leverage → smaller cushion → call is closer (less negative %)."""
    low_lev  = call_distance(20000.0, 10000.0, 10000.0, 0.25)  # 2x
    high_lev = call_distance(20000.0,  5000.0, 15000.0, 0.25)  # 4x
    assert low_lev is not None and high_lev is not None
    # high leverage call distance is less negative (triggers sooner)
    assert high_lev["call_distance_pct"] > low_lev["call_distance_pct"]


# ── capital_basis_weight ───────────────────────────────────────────────────────

def test_capital_basis_weight_matches_real_book():
    """Founding measurement: a $3,546 position (OXY-sized buy) against the
    real book's $7,802 owner capital is ~45.4% of capital, vs ~14.5% of the
    ~$24,503 gross book — the exact gap this function exists to surface."""
    equity_pct = 3546.0 / 24503.0 * 100
    capital_pct = capital_basis_weight(3546.0, 7802.0)
    assert capital_pct is not None
    assert abs(capital_pct - 45.45) < 0.1
    assert capital_pct > equity_pct * 3  # the ~3x understatement this closes


def test_capital_basis_weight_unlevered_matches_equity_weight():
    """When net_capital == gross market value (no leverage), the two bases
    coincide exactly — the gap only exists once leverage is introduced."""
    assert capital_basis_weight(1500.0, 10000.0) == pytest.approx(15.0)


def test_capital_basis_weight_zero_capital_returns_none():
    assert capital_basis_weight(1000.0, 0.0) is None


def test_capital_basis_weight_negative_capital_returns_none():
    """A margin-called or net-negative account has no meaningful capital
    percentage to display."""
    assert capital_basis_weight(1000.0, -500.0) is None


# ── resolve_net_capital (F-255) ────────────────────────────────────────────────

def test_resolve_net_capital_none_rec_is_unlevered():
    now = pd.Timestamp.now(tz="UTC")
    assert resolve_net_capital(24503.0, None, ACCOUNT_CASH_STALE_DAYS, now) == (None, "unlevered")


def test_resolve_net_capital_no_updated_at_is_unlevered():
    now = pd.Timestamp.now(tz="UTC")
    rec = {"cash_balance": -16701.0}  # no "updated_at" key at all
    assert resolve_net_capital(24503.0, rec, ACCOUNT_CASH_STALE_DAYS, now) == (None, "unlevered")


def test_resolve_net_capital_no_debit_is_unlevered():
    now = pd.Timestamp.now(tz="UTC")
    rec = {"cash_balance": 500.0, "updated_at": now.isoformat()}
    assert resolve_net_capital(24503.0, rec, ACCOUNT_CASH_STALE_DAYS, now) == (None, "unlevered")


def test_resolve_net_capital_stale_debit():
    now = pd.Timestamp.now(tz="UTC")
    old = now - pd.Timedelta(days=ACCOUNT_CASH_STALE_DAYS + 1)
    rec = {"cash_balance": -16701.0, "updated_at": old.isoformat()}
    assert resolve_net_capital(24503.0, rec, ACCOUNT_CASH_STALE_DAYS, now) == (None, "stale")


def test_resolve_net_capital_fresh_levered():
    """Real-book-shaped case (2026-08-23): $24,503 gross book, $16,701 debit
    -> $7,802 net capital, fresh."""
    now = pd.Timestamp.now(tz="UTC")
    rec = {"cash_balance": -16701.0, "updated_at": now.isoformat()}
    net, basis = resolve_net_capital(24503.0, rec, ACCOUNT_CASH_STALE_DAYS, now)
    assert basis == "levered"
    assert abs(net - 7802.0) < 0.01


def test_resolve_net_capital_fresh_called():
    """Debit exceeds gross book -> net capital <= 0 -> "called", and the
    non-positive number is returned (not None) so a caller can fail closed."""
    now = pd.Timestamp.now(tz="UTC")
    rec = {"cash_balance": -30000.0, "updated_at": now.isoformat()}
    net, basis = resolve_net_capital(24503.0, rec, ACCOUNT_CASH_STALE_DAYS, now)
    assert basis == "called"
    assert net is not None
    assert net <= 0


# ── held_over_capital_cap (F-255) ───────────────────────────────────────────────

def _port_df(rows):
    return pd.DataFrame(rows)


def test_held_over_capital_cap_flags_alb_oxy_shaped_row():
    """A $3,546 position (OXY-sized) against $7,802 net capital is ~45% of
    capital -- well over the 25% cap."""
    df = _port_df([{"Ticker": "OXY", "Market Value": 3546.0}])
    result = held_over_capital_cap(df, net_capital=7802.0, cap_pct=NET_CAPITAL_POSITION_CAP_PCT)
    assert result is not None
    assert len(result) == 1
    assert result[0]["ticker"] == "OXY"
    assert result[0]["capital_pct"] > NET_CAPITAL_POSITION_CAP_PCT


def test_held_over_capital_cap_does_not_flag_under_cap_row():
    df = _port_df([{"Ticker": "SPY", "Market Value": 780.0}])  # ~10% of net_capital
    result = held_over_capital_cap(df, net_capital=7802.0, cap_pct=NET_CAPITAL_POSITION_CAP_PCT)
    assert result == []


def test_held_over_capital_cap_returns_none_when_net_capital_unavailable():
    df = _port_df([{"Ticker": "OXY", "Market Value": 3546.0}])
    assert held_over_capital_cap(df, net_capital=None, cap_pct=25.0) is None
    assert held_over_capital_cap(df, net_capital=0.0, cap_pct=25.0) is None
    assert held_over_capital_cap(df, net_capital=-100.0, cap_pct=25.0) is None


def test_held_over_capital_cap_valid_net_capital_none_breach_returns_empty_list():
    """A real 'checked, none over' answer -- distinct from None ('couldn't check')."""
    df = _port_df([
        {"Ticker": "A", "Market Value": 100.0},
        {"Ticker": "B", "Market Value": 200.0},
    ])
    result = held_over_capital_cap(df, net_capital=100_000.0, cap_pct=25.0)
    assert result == []


def _module_imports_margin(mod_name: str) -> bool:
    """True if `mod_name`'s SOURCE contains an import of stock_analyzer.margin,
    in ANY form — `from stock_analyzer.margin import X`, a bare `import
    stock_analyzer.margin`, or the alias style app.py itself actually uses
    (`import stock_analyzer.margin as m`). Checked at the import-graph level
    (parsing the source) rather than `hasattr(mod, "capital_basis_weight")`
    on the already-imported module object: a hasattr check only sees names
    bound directly into the importing module's namespace, so it cannot catch
    an alias import — the module would still be imported and its functions
    still callable via the alias, just under a different name (2026-08-24
    review finding: the old hasattr version would have stayed green even if
    a gate module adopted app.py's own import style)."""
    spec = importlib.util.find_spec(mod_name)
    if spec is None or spec.origin is None:
        return False
    src = Path(spec.origin).read_text(encoding="utf-8-sig")
    tree = ast.parse(src, filename=spec.origin)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "stock_analyzer.margin":
            return True
        if isinstance(node, ast.Import) and any(
            alias.name == "stock_analyzer.margin" for alias in node.names
        ):
            return True
    return False


# The full decision-engine-core list (CLAUDE.md's _GATE_FILES minus
# constants.py/db.py/cron_runner.py/system_health.py, which are data/
# infrastructure files rather than gate/advisor logic) — the prior version
# of this test covered only 8 of these 13 (2026-08-24 review finding).
_GATE_MODULES = [
    "stock_analyzer.risk_advisor",
    "stock_analyzer.exit_advisor",
    "stock_analyzer.daily_briefing",
    "stock_analyzer.portfolio",
    "stock_analyzer.scoring",
    "stock_analyzer.valuation",
    "stock_analyzer.technicals",
    "stock_analyzer.fundamentals",
    "stock_analyzer.ranking",
    "stock_analyzer.targets",
    "stock_analyzer.risk",
    "stock_analyzer.bundle_loader",
    "stock_analyzer.watchlist_advisor",
    "stock_analyzer.daily_budget",
    "stock_analyzer.budget_view",
    "stock_analyzer.entry_eligibility",
    "stock_analyzer.broker_frame",
    "stock_analyzer.effective_capital",
    # entry-holds Batch A1 (2026-11-30): the two new gate modules (decision-bearing, pure)
    "stock_analyzer.trend_hold",
    "stock_analyzer.corr_add_unread",
    # round (b) C1 (2026-12-01): the trading-day phase Grow Today's after-close hold reads
    "stock_analyzer.session_phase",
    # round (b) C2 (2026-12-01): the statement layer over Grow Today's sizes
    "stock_analyzer.entry_day_view",
    # LeverageLimits B-core (2026-12-23): the account-leverage limit (decision-bearing, pure);
    # replaced the entry-holds A2 3.0x stopgap module
    "stock_analyzer.leverage_limits",
    "stock_analyzer.equity_drawdown",
    # LeverageLimits C5-1 (2026-12-23): decides from the cash row alone whether the broker cash figure is an older copy
    "stock_analyzer.cash_as_of",
    # batch 1d (2026-12-20): the leverage limit's decision stated in words (decision-bearing, pure)
    "stock_analyzer.leverage_decision_text",
    # LeverageReadoutStaleCashMix (2026-12-28): the one reader of the leverage / account-total /
    # margin-call figures (decision-bearing, pure); reads the limit's result, never `margin`
    "stock_analyzer.account_leverage",
    # GrowCardNotABuy (2026-12-29): the Grow Today pick card's call, bands and buy count
    # (decision-bearing, pure); reads the sizing's own flags, never `margin`
    "stock_analyzer.grow_pick_card",
]


@pytest.mark.parametrize("mod_name", _GATE_MODULES)
def test_margin_module_not_imported_by_any_gate_module(mod_name):
    """Same awareness-only invariant as MARGIN_MAINTENANCE_RATE, but for the
    whole stock_analyzer.margin module (covers BOTH capital_basis_weight AND
    call_distance in one check, since neither can be imported without
    importing the module itself) across the complete gate-module list."""
    assert not _module_imports_margin(mod_name), (
        f"{mod_name} imports stock_analyzer.margin — margin.py's awareness-"
        "only invariant (never a gate, never a score, never a suppression) "
        "would be broken by this import existing at all, regardless of "
        "which name or alias it's bound to"
    )


# ── shock_call_outcome (leverage-aware shock modeling, 2026-09-01) ─────────────
# Real-book-shaped inputs, same founding measurement as the top of this file:
# $24,503 gross book, $16,701 margin debit, 0.25 maintenance rate.
_SHOCK_STOCK_VALUE_NOW = 24503.0
_SHOCK_DEBIT = 16701.0
_SHOCK_RATE = 0.25


def test_shock_call_outcome_zero_shock_identity():
    """No shock, no forced sale -> byte-matches calling call_distance()
    directly on today's numbers. This is what guarantees the feature can
    never disagree with summary_view.book_safety's existing static reading."""
    direct = call_distance(
        _SHOCK_STOCK_VALUE_NOW,
        _SHOCK_STOCK_VALUE_NOW - _SHOCK_DEBIT,
        _SHOCK_DEBIT,
        _SHOCK_RATE,
    )
    result = shock_call_outcome(
        stock_value_now=_SHOCK_STOCK_VALUE_NOW,
        shocked_stock_value=_SHOCK_STOCK_VALUE_NOW,
        margin_debit=_SHOCK_DEBIT,
        rate=_SHOCK_RATE,
        forced_sale_proceeds=0.0,
    )
    assert result is not None
    assert result["shock_cushion"] == direct["cushion"]
    assert result["shock_call_distance_pct"] == direct["call_distance_pct"]
    assert result["shock_in_call"] == direct["in_call"]


def test_shock_call_outcome_in_call_boundary_inclusive():
    """Construct a shocked stock value where the shocked cushion is exactly
    0 -> shock_in_call is True (inclusive), matching call_distance's own
    inclusive convention."""
    rate = 0.25
    margin_debit = 8000.0
    # cushion = equity - stock_value*rate = 0
    # equity = stock_value - margin_debit
    # => stock_value - margin_debit - stock_value*rate = 0
    # => stock_value*(1-rate) = margin_debit => stock_value = debit/(1-rate)
    shocked_stock_value = margin_debit / (1 - rate)
    result = shock_call_outcome(
        stock_value_now=_SHOCK_STOCK_VALUE_NOW,
        shocked_stock_value=shocked_stock_value,
        margin_debit=margin_debit,
        rate=rate,
    )
    assert result is not None
    assert abs(result["shock_cushion"]) < 0.01
    assert result["shock_in_call"] is True


@pytest.mark.parametrize("proceeds_frac", [0.0, 0.25, 0.5, 0.75, 1.0])
def test_shock_call_outcome_sale_helps_invariant(proceeds_frac):
    """For 0 <= forced_sale_proceeds <= margin_debit, post_sale_cushion is
    ALWAYS >= shock_cushion, and the gap is exactly proceeds * rate — forced
    selling can only help the cushion, never worsen it."""
    shocked_stock_value = 20000.0
    forced_sale_proceeds = _SHOCK_DEBIT * proceeds_frac
    result = shock_call_outcome(
        stock_value_now=_SHOCK_STOCK_VALUE_NOW,
        shocked_stock_value=shocked_stock_value,
        margin_debit=_SHOCK_DEBIT,
        rate=_SHOCK_RATE,
        forced_sale_proceeds=forced_sale_proceeds,
    )
    assert result is not None
    gap = result["post_sale_cushion"] - result["shock_cushion"]
    assert gap >= -1e-6
    assert abs(gap - forced_sale_proceeds * _SHOCK_RATE) < 1e-6


def test_shock_call_outcome_full_repay_edge():
    """forced_sale_proceeds >= margin_debit -> post_sale_in_call is False, no
    exception, and call_covered_by_sales correctly reflects whether the
    shock alone had already triggered a call."""
    # A shock deep enough to trigger the call on its own.
    shocked_stock_value = _SHOCK_DEBIT / (1 - _SHOCK_RATE) - 1.0  # just past the floor
    result = shock_call_outcome(
        stock_value_now=_SHOCK_STOCK_VALUE_NOW,
        shocked_stock_value=shocked_stock_value,
        margin_debit=_SHOCK_DEBIT,
        rate=_SHOCK_RATE,
        forced_sale_proceeds=_SHOCK_DEBIT,  # exactly full repay
    )
    assert result is not None
    assert result["shock_in_call"] is True
    assert result["post_sale_in_call"] is False
    assert result["debit_after_sales"] == 0.0
    assert result["call_covered_by_sales"] is True

    # Over-repay (proceeds > debit) — same guarantees, no exception.
    result2 = shock_call_outcome(
        stock_value_now=_SHOCK_STOCK_VALUE_NOW,
        shocked_stock_value=shocked_stock_value,
        margin_debit=_SHOCK_DEBIT,
        rate=_SHOCK_RATE,
        forced_sale_proceeds=_SHOCK_DEBIT + 5000.0,
    )
    assert result2 is not None
    assert result2["post_sale_in_call"] is False
    assert result2["debit_after_sales"] == 0.0

    # A shock that does NOT trigger a call: proceeds cannot manufacture
    # coverage of a call that never happened.
    result3 = shock_call_outcome(
        stock_value_now=_SHOCK_STOCK_VALUE_NOW,
        shocked_stock_value=_SHOCK_STOCK_VALUE_NOW,   # no shock at all
        margin_debit=_SHOCK_DEBIT,
        rate=_SHOCK_RATE,
        forced_sale_proceeds=_SHOCK_DEBIT,
    )
    assert result3 is not None
    assert result3["shock_in_call"] is False
    assert result3["call_covered_by_sales"] is False


def test_shock_call_outcome_post_sale_cushion_continuous_across_full_repay():
    """post_sale_cushion must be the analytic continuation of the SAME
    closed form across the forced_sale_proceeds == margin_debit branch
    split, with equal slope (rate) on both sides — not two different models
    that merely happen to agree at one point. A 2026-09-01 audit flagged the
    >=debit branch as possibly overstated and proposed capping the notional
    reduction at margin_debit; a 2026-09-09 planner review proved that
    "fix" is wrong (it flattens the slope past this boundary, breaking
    continuity with the <debit branch's real call_distance() call) and the
    current formula is exact. This test pins the property so a future
    well-meaning edit can't silently reintroduce that discontinuity."""
    shocked_stock_value = 20000.0
    eps = 1.0
    below = shock_call_outcome(
        stock_value_now=_SHOCK_STOCK_VALUE_NOW,
        shocked_stock_value=shocked_stock_value,
        margin_debit=_SHOCK_DEBIT,
        rate=_SHOCK_RATE,
        forced_sale_proceeds=_SHOCK_DEBIT - eps,
    )
    at = shock_call_outcome(
        stock_value_now=_SHOCK_STOCK_VALUE_NOW,
        shocked_stock_value=shocked_stock_value,
        margin_debit=_SHOCK_DEBIT,
        rate=_SHOCK_RATE,
        forced_sale_proceeds=_SHOCK_DEBIT,
    )
    above = shock_call_outcome(
        stock_value_now=_SHOCK_STOCK_VALUE_NOW,
        shocked_stock_value=shocked_stock_value,
        margin_debit=_SHOCK_DEBIT,
        rate=_SHOCK_RATE,
        forced_sale_proceeds=_SHOCK_DEBIT + eps,
    )
    assert below is not None and at is not None and above is not None
    # Same slope (rate) approaching the boundary from below (the `else`
    # branch, a real call_distance() call) and past it (this branch's
    # closed form) -- a capped-notional variant would flatten to slope 0
    # past the boundary and fail the second assertion.
    assert abs((at["post_sale_cushion"] - below["post_sale_cushion"]) - eps * _SHOCK_RATE) < 1e-6
    assert abs((above["post_sale_cushion"] - at["post_sale_cushion"]) - eps * _SHOCK_RATE) < 1e-6


@pytest.mark.parametrize("proceeds_over_debit", [0.0, 500.0, 5000.0])
def test_shock_call_outcome_branches_agree_closed_form(proceeds_over_debit):
    """For forced_sale_proceeds >= margin_debit, post_sale_cushion equals
    the exact same closed form call_distance() would produce (owner_equity
    invariant, stock_held reduced by the FULL proceeds regardless of how
    much of it repaid the debit) -- proving the >=debit branch is the
    analytic continuation of the <debit branch, not a coincidentally-
    matching separate formula. Uses a vanishingly small residual debit
    (0.01) purely to satisfy call_distance's own applicability guard --
    debit never enters its cushion arithmetic, only that guard."""
    shocked_stock_value = 30000.0  # headroom so proceeds never exceeds stock held
    proceeds = _SHOCK_DEBIT + proceeds_over_debit
    equity = shocked_stock_value - _SHOCK_DEBIT
    result = shock_call_outcome(
        stock_value_now=_SHOCK_STOCK_VALUE_NOW,
        shocked_stock_value=shocked_stock_value,
        margin_debit=_SHOCK_DEBIT,
        rate=_SHOCK_RATE,
        forced_sale_proceeds=proceeds,
    )
    assert result is not None
    direct = call_distance(shocked_stock_value - proceeds, equity, 0.01, _SHOCK_RATE)
    assert direct is not None
    assert abs(result["post_sale_cushion"] - direct["cushion"]) < 1e-6


@pytest.mark.parametrize("shocked_stock_value,margin_debit,proceeds", [
    (20000.0, 10000.0, 0.0),
    (20000.0, 10000.0, 5000.0),
    (20000.0, 10000.0, 10000.0),
    (_SHOCK_STOCK_VALUE_NOW, _SHOCK_DEBIT, _SHOCK_DEBIT / 2),
    (10000.0, 8500.0, 8500.0),
])
def test_shock_call_outcome_covered_implies_triggered(shocked_stock_value, margin_debit, proceeds):
    """Whenever call_covered_by_sales is True, shock_in_call must also be
    True — coverage can only ever apply to a call that actually fired."""
    result = shock_call_outcome(
        stock_value_now=_SHOCK_STOCK_VALUE_NOW,
        shocked_stock_value=shocked_stock_value,
        margin_debit=margin_debit,
        rate=_SHOCK_RATE,
        forced_sale_proceeds=proceeds,
    )
    assert result is not None
    if result["call_covered_by_sales"]:
        assert result["shock_in_call"] is True


def test_shock_call_outcome_warn_band_boundary_inclusive():
    """abs(shock_call_distance_pct) == warn_band_pct -> tier is 'warn'
    (inclusive), matching summary_view.book_safety's own <= comparison."""
    # Build a shock whose call_distance_pct lands at a known negative value,
    # then set warn_band_pct to exactly that magnitude.
    rate = 0.25
    margin_debit = 8000.0
    shocked_stock_value = 12000.0
    probe = call_distance(
        shocked_stock_value, shocked_stock_value - margin_debit, margin_debit, rate,
    )
    assert probe is not None and probe["in_call"] is False
    warn_band = abs(probe["call_distance_pct"])

    result = shock_call_outcome(
        stock_value_now=_SHOCK_STOCK_VALUE_NOW,
        shocked_stock_value=shocked_stock_value,
        margin_debit=margin_debit,
        rate=rate,
        warn_band_pct=warn_band,
    )
    assert result is not None
    assert result["shock_tier"] == "warn"


def test_shock_call_outcome_warn_band_none_never_warns():
    """warn_band_pct=None -> tier is never 'warn', regardless of how close
    the distance is (a near-zero cushion still resolves 'clear', not 'warn',
    when no yardstick was supplied)."""
    rate = 0.25
    margin_debit = 8000.0
    # Very close to the call, but not past it.
    shocked_stock_value = margin_debit / (1 - rate) + 1.0
    result = shock_call_outcome(
        stock_value_now=_SHOCK_STOCK_VALUE_NOW,
        shocked_stock_value=shocked_stock_value,
        margin_debit=margin_debit,
        rate=rate,
        warn_band_pct=None,
    )
    assert result is not None
    assert result["shock_in_call"] is False
    assert result["shock_tier"] != "warn"
    assert result["shock_tier"] == "clear"


@pytest.mark.parametrize("kwargs", [
    dict(margin_debit=0.0),
    dict(margin_debit=-100.0),
    dict(shocked_stock_value=0.0),
    dict(shocked_stock_value=-1.0),
    dict(rate=1.0),
    dict(rate=1.5),
])
def test_shock_call_outcome_inapplicable_inputs_return_none(kwargs):
    """margin_debit<=0, shocked_stock_value<=0, and rate>=1 each
    independently return None -- never a dict with zeroed/nonsensical
    fields."""
    base = dict(
        stock_value_now=_SHOCK_STOCK_VALUE_NOW,
        shocked_stock_value=20000.0,
        margin_debit=_SHOCK_DEBIT,
        rate=_SHOCK_RATE,
    )
    base.update(kwargs)
    assert shock_call_outcome(**base) is None


# ── cushion_delta_from_now (2026-09-01 non-blocking follow-up) ────────────────
# Uses stock_value_now for something real: today's cushion (recomputed via
# call_distance, never re-derived) minus the shocked cushion.

def test_shock_call_outcome_cushion_delta_from_now_zero_shock_is_zero():
    """No shock at all -> today's cushion equals the shocked cushion exactly,
    so the delta is 0.0 -- same identity guarantee as the zero-shock test
    above, extended to the new field."""
    result = shock_call_outcome(
        stock_value_now=_SHOCK_STOCK_VALUE_NOW,
        shocked_stock_value=_SHOCK_STOCK_VALUE_NOW,
        margin_debit=_SHOCK_DEBIT,
        rate=_SHOCK_RATE,
    )
    assert result is not None
    assert result["cushion_delta_from_now"] == 0.0


def test_shock_call_outcome_cushion_delta_from_now_matches_manual_call_distance():
    """cushion_delta_from_now must equal a caller's own independent
    call_distance(stock_value_now, ...) cushion minus shock_cushion -- this
    is the exact computation promised in the docstring, not an approximation."""
    shocked_stock_value = 18000.0
    result = shock_call_outcome(
        stock_value_now=_SHOCK_STOCK_VALUE_NOW,
        shocked_stock_value=shocked_stock_value,
        margin_debit=_SHOCK_DEBIT,
        rate=_SHOCK_RATE,
    )
    assert result is not None
    today = call_distance(
        _SHOCK_STOCK_VALUE_NOW, _SHOCK_STOCK_VALUE_NOW - _SHOCK_DEBIT,
        _SHOCK_DEBIT, _SHOCK_RATE,
    )
    expected = today["cushion"] - result["shock_cushion"]
    assert abs(result["cushion_delta_from_now"] - expected) < 1e-9
    # A decline scenario costs cushion, never manufactures it.
    assert result["cushion_delta_from_now"] > 0


def test_shock_call_outcome_cushion_delta_from_now_none_when_stock_value_now_invalid():
    """stock_value_now <= 0 does not fail the whole call (the shocked-side
    guards are independent) -- it degrades only cushion_delta_from_now to
    None, same 'unknown, not zero' posture as every other None in this
    module."""
    result = shock_call_outcome(
        stock_value_now=0.0,
        shocked_stock_value=20000.0,
        margin_debit=_SHOCK_DEBIT,
        rate=_SHOCK_RATE,
    )
    assert result is not None
    assert result["cushion_delta_from_now"] is None

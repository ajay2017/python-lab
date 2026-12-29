"""The sizing-state grid shared by the Watchlist card-call tests (EmailUnsizedReadyOpenNow).

No `stock_analyzer` import: the grid is plain data, so the HEAD goldens in
`test_watchlist_card_call.py` could be captured before the new module existed. Each case is
`(case_id, card, called)`; `card` is a Watchlist entry as `headless_alert_engine.compute_watchlist_entries`
builds it (only the keys the decision reads), `called` the budget cache's margin-called state.
"""
import copy

BASE_SZ = {"shares": 6, "total_cost": 63.0, "stop": 9.2, "stop_pct": 8.0, "port_pct": 1.2,
           "entry_lo": 10.0, "entry_hi": 10.5}
BAND = {"entry_lo": 10.0, "entry_hi": 10.5, "stop": 9.2}


def sz(**kw):
    s = copy.deepcopy(BASE_SZ)
    s.update(kw)
    return s


def unsized(**flags):
    """A sizing with no share count and the given flags (a held / infeasible state)."""
    s = {**BAND, "port_pct": None}
    s.update(flags)
    return s


def card(sizing="__default__", **kw):
    c = {"ticker": "LIN", "action": "ENTER_NOW", "score": 72.0, "price": 10.4, "stop": 9.2,
         "rr": 2.4, "emailed": False}
    if sizing != "__absent__":
        c["sizing"] = sz() if sizing == "__default__" else sizing
    c.update(kw)
    return c


_WHY = "account leverage is 2.42x (Robinhood's positions / net capital), at or above your 2.25x limit"

# (case_id, card, called)
GRID = [
    # sized buys
    ("sized", card(), False),
    ("sized_called", card(), True),
    ("sized_reserved_emailed", card(sz(budget_reserved=True), emailed=True), False),
    ("sized_reserved_unemailed", card(sz(budget_reserved=True)), False),
    ("sized_partial", card(sz(budget_capped=True, budget_uncapped_shares=9)), False),
    ("sized_float_whole", card(sz(shares=6.0)), False),
    ("sized_one_share", card(sz(shares=1, total_cost=10.4)), False),
    ("sized_unchecked_note", card(entry_unchecked=[{"why": "News couldn't be read"}]), False),
    # shares, but no honest order line
    ("shares_no_band", card(sz(entry_lo=None, entry_hi=None)), False),
    ("shares_band_inverted", card(sz(entry_lo=11.0, entry_hi=10.0)), False),
    ("shares_no_total_cost", card(sz(total_cost=None)), False),
    ("shares_price_above_band", card(sz(total_cost=6 * 10.6)), False),
    ("shares_price_below_band", card(sz(total_cost=6 * 9.9)), False),
    # a share count that is not a positive number
    ("shares_zero", card(unsized(shares=0)), False),
    ("shares_half", card(unsized(shares=0.5)), False),
    ("shares_none", card(unsized(shares=None)), False),
    ("shares_negative", card(unsized(shares=-3)), False),
    ("shares_bool", card(unsized(shares=True)), False),
    ("shares_nan", card(unsized(shares=float("nan"))), False),
    ("shares_inf", card(unsized(shares=float("inf"))), False),
    ("shares_numeric_str", card(sz(shares="6")), False),
    ("shares_junk_str", card(unsized(shares="six")), False),
    # no usable sizing
    ("sizing_empty", card({}), False),
    ("sizing_absent", card("__absent__"), False),
    ("sizing_none", card(None), False),
    ("sizing_not_dict", card("x"), False),
    ("sizing_failed", card(sz(), sizing_failed=True), False),
    ("sizing_failed_false", card(sz(), sizing_failed=False), False),
    # the day budget's holds (card_note causes)
    ("leverage_held_limit", card(unsized(budget_exhausted=True, budget_leverage_held=True,
                                         budget_leverage_by="limit", budget_leverage_max=2.25,
                                         budget_reason=_WHY)), False),
    ("leverage_held_called", card(unsized(budget_exhausted=True, budget_leverage_held=True,
                                          budget_leverage_by="limit", budget_leverage_max=2.25,
                                          budget_reason=_WHY)), True),
    ("leverage_held_room", card(unsized(budget_exhausted=True, budget_leverage_held=True,
                                        budget_leverage_by="room", budget_leverage_max=2.25)), False),
    ("leverage_held_floor", card(unsized(budget_exhausted=True, budget_leverage_held=True,
                                         budget_leverage_by="floor", budget_leverage_max=2.25,
                                         budget_floor_shares=1, budget_full_shares=9)), False),
    ("budget_unknown", card(unsized(budget_unknown=True, budget_reason="trades unreadable")), False),
    ("budget_unknown_no_reason", card(unsized(budget_unknown=True)), False),
    ("released", card(unsized(budget_exhausted=True, budget_released=True,
                              budget_released_at="10:12 AM")), False),
    ("room_held_sector", card(unsized(budget_exhausted=True, budget_room_held=True,
                                      budget_room_kind="sector", budget_room_by="room",
                                      budget_room_cap=35.0, budget_room_label="Technology")), False),
    ("room_held_group_floor", card(unsized(budget_exhausted=True, budget_room_held=True,
                                           budget_room_kind="group", budget_room_by="floor",
                                           budget_room_cap=20.0, budget_room_label="Semis",
                                           budget_floor_shares=1, budget_full_shares=9)), False),
    ("floor_held", card(unsized(budget_exhausted=True, budget_floor_held=True,
                                budget_floor_shares=1, budget_full_shares=9)), False),
    ("floor_held_called", card(unsized(budget_exhausted=True, budget_floor_held=True,
                                       budget_floor_shares=1, budget_full_shares=9)), True),
    ("exhausted", card(unsized(budget_exhausted=True)), False),
    ("exhausted_called", card(unsized(budget_exhausted=True)), True),
    ("reserved_only_no_shares", card(unsized(budget_reserved=True)), False),
    ("capped_note_no_shares", card(unsized(budget_capped=True, budget_uncapped_shares=9)), False),
    # the F-255 no-size causes
    ("holding_unknown", card(unsized(holding_unknown=True)), False),
    ("room_infeasible", card(unsized(room_infeasible=True)), False),
    ("ceiling_infeasible", card(unsized(ceiling_infeasible=True, one_share_pct=14.0)), False),
    ("capital_infeasible", card(unsized(capital_infeasible=True, one_share_capital_pct=22.0)), False),
    ("capital_infeasible_no_net", card(unsized(capital_infeasible=True,
                                               one_share_capital_pct=None)), False),
    ("stop_infeasible", card(unsized(stop_infeasible=True)), False),
    ("portfolio_unknown", card(unsized(portfolio_unknown=True)), False),
    ("nothing_flagged", card(unsized()), False),
    ("holding_unknown_and_ceiling", card(unsized(holding_unknown=True, ceiling_infeasible=True)), False),
]

# a hostile reason string, through the three notes that print the budget's own reason
HOSTILE = "<b>x</b> & <script>alert(1)</script>"
HOSTILE_CASES = [
    ("hostile_leverage", card(unsized(budget_exhausted=True, budget_leverage_held=True,
                                      budget_leverage_by="limit", budget_leverage_max=2.25,
                                      budget_reason=HOSTILE)), False),
    ("hostile_unknown", card(unsized(budget_unknown=True, budget_reason=HOSTILE)), False),
    ("hostile_room", card(unsized(budget_exhausted=True, budget_room_held=True,
                                  budget_room_kind="sector", budget_room_by="room",
                                  budget_room_cap=35.0, budget_room_label=HOSTILE)), False),
]

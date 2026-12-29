"""Plain-data Watchlist email-card fixtures (EmailUnsizedReadyOpenNow): sized buy entries and
their non-buy twins. No `stock_analyzer` import, so the HEAD goldens in `_email_card_goldens.py`
could be captured before the card-call module existed."""
import copy

SENTINEL = "SENTINEL-SUMMARY"

BUY_SIZING = {"entry_lo": 99.0, "entry_hi": 101.0, "shares": 4, "total_cost": 400.0,
              "stop": 94.0, "port_pct": 4.0, "portfolio_value": 10000.0}

FULL_BUY = {
    "ticker": "WLB", "score": 70.0, "price": 100.0, "rr": 2.5, "stop": 94.0,
    "entry_lo": 99.0, "entry_hi": 101.0, "summary": "**bold** <i>s</i> Every entry check passes: "
    "open the position today.",
    "sizing": dict(BUY_SIZING),
    "economics": {"risk_per_share": 6.0, "risk_pct": 6.0, "target": 115.0,
                  "gain_per_share": 15.0, "breakeven_pct": 28.4},
    "net_capital": 10000.0, "capital_basis": "levered",
    "deterioration_warning": "Caution <x>", "held_yesterday": "macro event",
    "rr_target_note": "Base target",
    "entry_unchecked": [{"why": "News feed was down"}],
    "entry_passed": [{"check": "news", "detail": "no negative headlines"}],
}
CLEAN_BUY = {
    "ticker": "RRR", "score": 81.0, "rr": 3.0, "summary": SENTINEL,
    "sizing": dict(BUY_SIZING, shares=2, total_cost=200.0, port_pct=2.0),
    "economics": {"risk_per_share": 4.0, "risk_pct": 4.0, "breakeven_pct": 25.0},
    "capital_basis": "unknown",
}
RESERVED_BUY = {
    "ticker": "RSV", "score": 66.0, "rr": 2.2, "summary": "reserved name",
    "sizing": dict(BUY_SIZING, budget_reserved=True),
}
PARTIAL_BUY = {
    "ticker": "PRT", "score": 66.0, "rr": 2.2, "summary": "partial name",
    "sizing": dict(BUY_SIZING, shares=3, total_cost=300.0, budget_capped=True,
                   budget_uncapped_shares=9),
}
BUDGET_OK = {"state": "ok", "pct_used": 10.0, "used_logged": 0, "used_allocated": 0,
             "used_list": 1020, "left": 2980}
BUDGET_CALLED = {"state": "called", "called_by": "leverage", "leverage": 2.42,
                 "leverage_max": 2.25}
WASH = {"WLB": "Wash sale: WLB sold at a loss 10 days ago"}
BUILT = "2026-12-28T09:45:00"

# (name, entry, budget, wash_notes, new_tag, built_at)
BUY_RENDERS = [
    ("full", FULL_BUY, None, None, None, None),
    ("full_dated_tagged_wash", FULL_BUY, BUDGET_OK, WASH, "NEW SINCE 9:45 AM", BUILT),
    ("clean", CLEAN_BUY, None, None, None, BUILT),
    ("clean_called_budget", CLEAN_BUY, BUDGET_CALLED, None, None, BUILT),
    ("reserved", RESERVED_BUY, BUDGET_OK, None, None, BUILT),
    ("partial", PARTIAL_BUY, BUDGET_OK, None, None, BUILT),
]


def buy(**kw):
    e = copy.deepcopy(FULL_BUY)
    e.update(kw)
    return e

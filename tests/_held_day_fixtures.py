"""Plain-data fixtures for the held-day morning email (HeldDayEmailBuyWords). No `stock_analyzer`
import, so the HEAD goldens in `fixtures/held_day_email/head_renders.json` could be captured before the
new module existed (`capture_head_renders()` is the documented way they were made; the file is never
regenerated, the same rule as `fixtures/one_morning_email/head_renders.json`)."""
import copy

T = "2026-12-28 09:45:00"
THESIS = "THESIS-SENTINEL strong momentum"
SLOT = "9:45 AM"

BAND = {"entry_lo": 100.0, "entry_hi": 105.0, "stop": 95.0}
BUY_SZ = {"entry_lo": 100.0, "entry_hi": 105.0, "shares": 10, "total_cost": 1020.0,
          "stop": 95.0, "port_pct": 2.0}


def pick(tk="AAA", sizing=None, **kw):
    p = {"ticker": tk, "composite_score": 75.0, "score": 80.0, "sector": "Tech",
         "conviction": "High", "day_change": 4.5, "thesis": THESIS,
         "sizing": copy.deepcopy(BUY_SZ) if sizing is None else sizing,
         "entry_rr": {"state": "ok", "rr": 2.5}}
    p.update(kw)
    return p


def other(tk, sizing=None, comp=70.0, sector="Energy", **kw):
    return pick(tk, sizing, composite_score=comp, sector=sector, **kw)


def unsized(**flags):
    s = {**BAND, "port_pct": None}
    s.update(flags)
    return s


LEV_WHY = ("account leverage is 2.42x (Robinhood's positions / net capital), at or above your "
           "2.25x limit")
LEVERAGE_HELD = unsized(budget_exhausted=True, budget_leverage_held=True, budget_leverage_by="limit",
                        budget_leverage_max=2.25, budget_reason=LEV_WHY)
EXHAUSTED = unsized(budget_exhausted=True)
BUDGET_UNKNOWN = unsized(budget_unknown=True, budget_reason="trades unreadable")
CEILING = unsized(ceiling_infeasible=True, one_share_pct=14.0)
CAPITAL = unsized(capital_infeasible=True, one_share_capital_pct=22.0)
ROOM_AT_CAP = unsized(budget_exhausted=True, budget_room_held=True, budget_room_kind="sector",
                      budget_room_by="room", budget_room_cap=35.0, budget_room_label="Technology",
                      budget_room_at_cap=True, budget_room_used=False)
ROOM_USED = dict(ROOM_AT_CAP, budget_room_at_cap=False, budget_room_used=True)

BUDGET_OK = {"state": "ok", "pct_used": 10.0, "used_logged": 0, "used_allocated": 0,
             "used_list": 1020, "left": 2980}
BUDGET_CALLED_LEV = {"state": "called", "called_by": "leverage", "leverage": 2.42,
                     "leverage_max": 2.25, "reason": LEV_WHY}
BUDGET_CALLED_NET = {"state": "called", "called_by": None}
BUDGET_UNKNOWN_STATE = {"state": "unknown", "reason": "the trade log couldn't be read"}


def ok_budget(left, leverage_left=None, **kw):
    b = dict(BUDGET_OK, left=left, leverage_max=2.25)
    if leverage_left is not None:
        b["leverage_left"] = leverage_left
    b.update(kw)
    return b


def entry(tk="WLB", sizing=None, **kw):
    e = {"ticker": tk, "score": 70.0, "price": 100.0, "rr": 2.5, "stop": 94.0,
         "entry_lo": 99.0, "entry_hi": 101.0, "summary": "advisor summary",
         "sizing": {"entry_lo": 99.0, "entry_hi": 101.0, "shares": 4, "total_cost": 400.0,
                    "stop": 94.0, "port_pct": 4.0, "portfolio_value": 10000.0}
                   if sizing is None else sizing,
         "economics": {"risk_per_share": 6.0, "risk_pct": 6.0, "target": 115.0,
                       "gain_per_share": 15.0, "breakeven_pct": 28.4},
         "net_capital": 10000.0, "capital_basis": "levered"}
    e.update(kw)
    return e


def normal_day_args():
    """A normal all-buy day: a sized pick, one sized Watchlist buy, two sized OTHER picks and a
    Still Ready line, with room left. Kwargs for `notify.render_daily_action_email`."""
    return dict(top_pick=pick(), exit_alerts=[], other_picks=[other("CCC"), other("DDD", comp=68.0)],
                built_at=T, budget=dict(BUDGET_OK), watchlist_entries=[entry()],
                still_ready=[{"ticker": "ETN", "score": 70.0}, {"ticker": "MU", "score": 69.0}],
                watchlist_state="ok", list_label="this email", slot_time=SLOT,
                wash_notes={"AAA": "Wash sale: AAA sold at a loss"})


PICK_VARIANTS = {
    "sized": dict(),
    "partial": dict(sizing=dict(BUY_SZ, shares=7, total_cost=714.0, budget_capped=True,
                                budget_uncapped_shares=10)),
    "leverage_capped": dict(sizing=dict(BUY_SZ, shares=7, total_cost=714.0, budget_capped=True,
                                        budget_leverage_capped=True, budget_leverage_max=2.25,
                                        budget_uncapped_shares=10)),
    "ceiling_capped": dict(sizing=dict(BUY_SZ, ceiling_capped=True, uncapped_shares=14)),
    "reserved": dict(sizing=dict(BUY_SZ, budget_reserved=True)),
    "moderate": dict(composite_score=66.0),
}


def pick_card_renders(render):
    """{name: the top-pick card's HTML} for the sized-pick variants, from `render(**kwargs)`."""
    out = {}
    for name, kw in PICK_VARIANTS.items():
        p = pick(**kw)
        _s, html = render(top_pick=p, exit_alerts=[], other_picks=[], built_at=T,
                          budget=dict(BUDGET_OK), watchlist_entries=[], still_ready=[],
                          watchlist_state="ok", list_label="this email", slot_time=SLOT)
        out[name] = pick_card_of(html)
    return out


def pick_card_of(html):
    """The top scan pick's card block (the one holding the "TOP SCAN PICK" header; the budget banner
    before it opens with the same border style, so the block is found from the header back)."""
    i = html.rindex('<div style="border-left:4px solid', 0, html.index("TOP SCAN PICK"))
    end = "\n    </div>"
    return html[i:html.index(end, i) + len(end)]


def capture_head_renders(render):
    """The JSON-able HEAD goldens: the normal-day email and the sized pick-card variants."""
    s, html = render(**normal_day_args())
    return {"normal_day_subject": s, "normal_day_html": html,
            "pick_cards": pick_card_renders(render)}

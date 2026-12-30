"""The card grid behind `tests/fixtures/held_list/head_decide_grid.json` (D1 C5).

The goldens were captured at HEAD d27cc624 BEFORE the held branch was added to
`watchlist_card_call.decide`; this module only rebuilds the same inputs (plain data, no
`stock_analyzer` import). Never regenerate the JSON: every card that is not a held card must keep
its HEAD decision byte for byte."""
import copy

from tests import _card_call_grid as G


def decide_cases() -> dict:
    """{case key: (card, called)}: every `_card_call_grid` card as an ENTER_NOW entry, as a Grow pick
    dict (no `action`), under each non-held action, as a natural NEAR_ENTRY (no suppression kind,
    and no `suppression_kind` key), as the `{"sizing": ...}` synthetic `email_day_call` builds, plus
    junk inputs."""
    cases = {}
    for cid, card, called in list(G.GRID) + list(G.HOSTILE_CASES):
        cases[f"enter_now:{cid}:{int(called)}"] = (copy.deepcopy(card), called)
        nc = copy.deepcopy(card)
        nc.pop("action", None)
        cases[f"pick_dict:{cid}:{int(called)}"] = (nc, called)
        for act in ("WATCH", "DATA_UNAVAILABLE", "WAIT_PULLBACK", "REMOVE", "HOLD_OFF_EARNINGS"):
            c2 = copy.deepcopy(card)
            c2["action"] = act
            cases[f"{act.lower()}:{cid}:{int(called)}"] = (c2, called)
        c3 = copy.deepcopy(card)
        c3["action"] = "NEAR_ENTRY"
        c3["suppression_kind"] = None
        cases[f"natural_near:{cid}:{int(called)}"] = (c3, called)
        c4 = copy.deepcopy(card)
        c4["action"] = "NEAR_ENTRY"
        cases[f"near_nokey:{cid}:{int(called)}"] = (c4, called)
        c5 = {"sizing": copy.deepcopy(card.get("sizing"))} if "sizing" in card else {}
        cases[f"synthetic:{cid}:{int(called)}"] = (c5, called)
    for junk in (None, "x", 5, [], [1]):
        cases[f"junk:{type(junk).__name__}"] = (junk, False)
    return cases


def render_variants() -> dict:
    """{name: kwargs} for `notify.render_daily_action_email`: the twelve renders captured at HEAD into
    `tests/fixtures/held_list/head_renders.json` (D1 C5), rebuilt from plain data."""
    from tests import _held_day_fixtures as F

    lev_entry = F.entry("LIN", F.LEVERAGE_HELD)
    base = dict(top_pick=F.pick(), exit_alerts=[], other_picks=[], built_at=F.T,
                budget=dict(F.BUDGET_OK), watchlist_entries=[], still_ready=[],
                watchlist_state="ok", list_label="this email", slot_time=F.SLOT)

    def mk(**kw):
        d = dict(base)
        d.update(kw)
        return d

    return {
        "normal_day": F.normal_day_args(),
        "held_day": mk(top_pick=F.pick("AAA", F.LEVERAGE_HELD),
                       other_picks=[F.other(t, F.LEVERAGE_HELD) for t in ("CCC", "DDD")],
                       budget=dict(F.BUDGET_CALLED_LEV), watchlist_entries=[lev_entry],
                       still_ready=[{"ticker": "BBB", "score": 70.0}]),
        "wl_only": mk(top_pick=None, watchlist_entries=[F.entry("WLB"), F.entry("WLC", score=65.0)],
                      still_ready=[{"ticker": "ETN", "score": 70.0}],
                      new_tags={"WLC": "NEW SINCE 9:45 AM"},
                      wash_notes={"WLB": "Wash sale: WLB sold at a loss"}),
        "wl_nonbuy_mix": mk(top_pick=None, watchlist_entries=[F.entry("WLB"), lev_entry],
                            budget=dict(F.BUDGET_OK)),
        "pick_only_ok_empty": mk(),
        "legacy_none": mk(watchlist_state=None, watchlist_entries=None, still_ready=None),
        "grow_unread": mk(watchlist_state="grow_unread", still_ready=None),
        "trans_unchecked": mk(watchlist_state="transitions_unchecked", still_ready=None),
        "crashed": mk(watchlist_state="crashed", still_ready=None),
        "render_crashed": mk(watchlist_state="render_crashed", still_ready=None,
                             unchecked_names=["HUBB", "LIN"], unchecked_budget_counts=True),
        "no_slot": mk(top_pick=None, watchlist_entries=[lev_entry], slot_time=None,
                      budget=dict(F.BUDGET_CALLED_LEV)),
        "entry_run_footer": mk(
            top_pick=None, watchlist_entries=[F.entry("WLB")],
            entry_run={"tone_state": {"available": True, "tone": "bull", "sp500_pct": 0.4,
                                      "as_of": "09:40"},
                       "macro_available": True, "trades_available": True,
                       "trend_state": {"state": "clear"}},
            gate_degraded=True, fit_read=True, beta_read=False),
    }

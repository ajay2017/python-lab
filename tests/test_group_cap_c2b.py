"""ClusterWeightUncapped C2b: the group cap on 📋 Watchlist, 📈 Analysis / 🏠 Research a Stock and
the redeploy headlines, plus the C2a reviewer's carried fixes (docs/plans/cluster-weight-b-c.md).

The decision is `group_cap` (C1); `group_cap_surfaces` adapts shapes. Here: the Watchlist step runs
LAST in the ENTER_NOW branch (a name an earlier gate held never reaches it), `analysis_fit_hold.
apply_group` withholds a not-held Buy's size, `buy_decision.decide` runs it after the fit hold, the
redeploy check gets a direct leg plus the `group_held_other` relay, and Home publishes the read the
DISPLAYED Brief was built with. app.py is never imported: its wiring is pinned by AST, both ends.
No network, no DB.
"""
from __future__ import annotations

import ast
import pathlib
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import (
    analysis_fit_hold as afh,
    buy_decision as bd,
    coord_freshness,
    entry_call_action as eca,
    entry_eligibility as ee,
    entry_posture as ep,
    evening_debrief,
    gate_ledger,
    group_cap as gc,
    redeploy_buy_check as rbc,
)
from stock_analyzer import group_cap_surfaces as gcs
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.constants import GROUP_CEILING
from stock_analyzer.watchlist_advisor import build_watchlist_recommendation
from tests._ast_cache import shared_tree
from tests.test_buy_decision import (
    EPOCH, FLAT, NOW, TICKER, TODAY as BD_TODAY, _ADD, _book as _bd_book, _bundle as _bd_bundle,
    _decide as _bd_decide, _etf_bundle, _memo, _run,
)
from tests.test_group_cap import FORBIDDEN, _cand_book, _cand_like, _fill
from tests.test_group_cap import _read as _gc_read
from tests.test_group_cap_c2a import _firm_read, _free_df
from tests.test_redeploy_buy_check import T as RB_T, _bundle as _rb_bundle, _decide as _rb_decide
from tests.test_trend_hold_a1 import CLEAR_S, HOLD_S, UNKNOWN_S, _ctx, _data

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
CAP = GROUP_CEILING
ET = ZoneInfo("America/New_York")
_APP_PATH = ROOT / "app.py"
_APP = _APP_PATH.read_text(encoding="utf-8")
_TREE = shared_tree(_APP_PATH)

_UNREAD = {"state": "unread", "reason": "price data didn't load for GHOST"}


def _linked_df():
    """A close frame linked to the ANT / CRWD family (the firm group of `_firm_read`)."""
    return _cand_like([0])["df"]


def _nodecision_read():
    """A read where SNDK's weight is unknown, so a name linked to SNDK has no decision."""
    data = _cand_book()
    w = _fill(data, {"ANT": 10.0, "CRWD": 10.0})
    w["SNDK"] = None
    return _gc_read(data, w)


def _nd_candidate():
    return _cand_like([1])               # linked to SNDK


def _wl(group_read=..., df=None, ctx=None, **data_over):
    data = _data(**data_over)
    if df is not None:
        data["df"] = df
    kw = {} if group_read is ... else {"group_read": group_read}
    return build_watchlist_recommendation("XYZ", data, entry_ctx=ctx or _ctx(trend_state=CLEAR_S),
                                          **kw)


def _rows(cards, **kw):
    return gate_ledger.build_watchlist_suppression_rows(
        cards, rec_date=date(2026, 12, 21), source="app", **kw)


# ═════════════ 0. one read for every surface (C2a reviewer note 1) ═══════════════════════
def test_read_for_publish_prefers_the_bundles_read_else_the_fresh_one():
    bundle_read, fresh = {"state": "ok", "n": 1}, {"state": "ok", "n": 2}
    assert gcs.read_for_publish(bundle_read, fresh) is bundle_read      # a plain memo HIT
    assert gcs.read_for_publish(None, fresh) is fresh                   # a bundle memoised before the key
    assert gcs.read_for_publish("x", fresh) is fresh
    assert gcs.read_for_publish([], fresh) is fresh


def _home_publish_assigns():
    return [n for n in ast.walk(_TREE) if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Subscript) and ast.unparse(t) == "st.session_state['_group_cap_cache']"
                    for t in n.targets)]


def test_home_publishes_the_read_the_displayed_brief_used():
    pubs = [a for a in _home_publish_assigns()
            if isinstance(a.value, ast.Call) and ast.unparse(a.value.func).endswith("cache_entry")
            and a.value.args and ast.unparse(a.value.args[0]) == "_gc_pub_read"]
    assert len(pubs) == 1
    memo_assign = next(n for n in ast.walk(_TREE) if isinstance(n, ast.Assign)
                       and ast.unparse(n.targets[0]) == "st.session_state['_home_synth_cache']"
                       and isinstance(n.value, ast.Dict))
    assert pubs[0].lineno > memo_assign.lineno            # after the hit / miss decision
    # MISS: the bundle carries the read the Brief was built with
    bundle_dict = next(v for k, v in zip(memo_assign.value.keys, memo_assign.value.values)
                       if isinstance(k, ast.Constant) and k.value == "bundle")
    assert any(isinstance(k, ast.Constant) and k.value == "_group_read" for k in bundle_dict.keys)
    # HIT: the memo's own read through the helper, the fresh one as the fallback
    calls = [n for n in ast.walk(_TREE) if isinstance(n, ast.Call)
             and ast.unparse(n.func) == "group_cap_surfaces.read_for_publish"]
    assert len(calls) == 1
    assert [ast.unparse(a) for a in calls[0].args] == ["_b.get('_group_read')", "_gc_read"]


def test_home_memo_signature_still_uses_the_fresh_read():
    i = _APP.index("_synth_sig = (")
    j = _APP.index('_synth_cache = st.session_state.get("_home_synth_cache")', i)
    assert "group_cap_surfaces.memo_signature(_gc_read)" in _APP[i:j]


def test_home_stale_composite_rebuild_stores_the_fresh_read_in_the_bundle():
    # the rebuilt Brief used `_gc_read`; the bundle and the publish must say so
    assert 'st.session_state["_home_synth_cache"]["bundle"]["_group_read"] = _gc_read' in _APP
    i = _APP.index('st.session_state["_home_synth_cache"]["bundle"]["_group_read"] = _gc_read')
    assert "_gc_pub_read = _gc_read" in _APP[i - 400:i + 400]


# ═════════════ 1. 📋 Watchlist: the group step runs LAST ═════════════════════════════════
def test_watchlist_not_wired_is_byte_identical():
    base = _wl()
    assert _wl(group_read=None) == base
    assert base["action"] == "ENTER_NOW"


def test_watchlist_firm_hold_is_a_near_entry_with_a_g39_row():
    r, _ = _firm_read()
    card = _wl(group_read=r, df=_linked_df())
    assert card["action"] == "NEAR_ENTRY" and card["suppression_kind"] == "group"
    assert card["gate_value"] == CAP and card["gate_threshold"] == CAP
    assert "Portfolio Fit" not in card["title"]
    assert "Not buying today" in card["portfolio_caution"]
    assert card["portfolio_caution"].rstrip().endswith(".")
    assert " Clears when the group is under " in card["portfolio_caution"]
    rows = _rows([card])
    assert [x["gate_id"] for x in rows] == ["G-39"]
    assert rows[0]["lane"] == "downgrade" and rows[0]["counterfactual"] is True
    assert rows[0]["gate_value"] == CAP and rows[0]["gate_threshold"] == CAP


def test_watchlist_unread_and_unmeasured_are_near_entry_holds_with_no_row():
    unread = _wl(group_read=_UNREAD, df=_linked_df())
    assert unread["action"] == "NEAR_ENTRY" and unread["suppression_kind"] == "group_unread"
    assert unread["gate_value"] is None and unread["gate_threshold"] is None
    assert "No buy decision on correlated groups today" in unread["portfolio_caution"]
    nd = _wl(group_read=_nodecision_read(), df=_nd_candidate()["df"])
    assert nd["action"] == "NEAR_ENTRY" and nd["suppression_kind"] == "group_unmeasured"
    assert _rows([unread, nd]) == []


def test_watchlist_clear_stays_enter_now_unchanged():
    r, _ = _firm_read()
    base = _wl(df=_free_df())
    got = _wl(group_read=r, df=_free_df())
    assert got["action"] == "ENTER_NOW"
    assert got == base


def test_watchlist_group_named_not_binding_behind_a_trend_hold():
    """Plan test 12 on the Watchlist: the group step never runs when an earlier gate held."""
    r, _ = _firm_read()
    ctx = _ctx(trend_state=HOLD_S)
    plain = _wl(df=_linked_df(), ctx=ctx)
    assert plain["action"] == "ENTRY_HELD" and plain["suppression_kind"] == "entry_trend"
    # GroupCapUnnamedBehindHold C3 (2026-12-28): the trend still binds and the card is the same in
    # every field but `group_also_held`, which now names the group (None without a read).
    assert plain["group_also_held"] is None
    for gr, named in ((r, True), (_UNREAD, True), (_nodecision_read(), False)):   # the last: a CLEAR name
        card = _wl(group_read=gr, df=_linked_df(), ctx=ctx)
        assert bool(card["group_also_held"]) is named
        assert {k: v for k, v in card.items() if k != "group_also_held"} == \
               {k: v for k, v in plain.items() if k != "group_also_held"}
    rows = _rows([_wl(group_read=r, df=_linked_df(), ctx=ctx)])
    assert [x["gate_id"] for x in rows] == ["G-37"]


def test_watchlist_group_named_not_binding_behind_a_portfolio_fit_hold():
    r, _ = _firm_read()
    pctx = {"fit_state": {"state": "ready", "unpriced_sectors": set()}, "portfolio_beta": 1.0,
            "sector_weight_pct": 99.0, "sector_of_ticker": "Technology"}

    def _fit(gr=...):
        kw = {} if gr is ... else {"group_read": gr}
        d = _data()
        d["df"] = _linked_df()
        return build_watchlist_recommendation("XYZ", d, portfolio_ctx=pctx,
                                              entry_ctx=_ctx(trend_state=CLEAR_S), **kw)
    plain = _fit()
    assert plain["action"] == "NEAR_ENTRY" and plain["suppression_kind"] == "sector"
    # GroupCapUnnamedBehindHold C3 (2026-12-28): the fit hold still binds and its card is the
    # same in every field but one: `conditions_missing` gains a trailing line naming the group
    # (display only; the unread read names itself as "No group decision").
    for gr, lead in ((r, "Correlated-group cap: "), (_UNREAD, "No group decision: ")):
        card = _fit(gr)
        assert card["conditions_missing"][:-1] == plain["conditions_missing"]
        assert card["conditions_missing"][-1].startswith(lead)
        assert {k: v for k, v in card.items() if k != "conditions_missing"} == \
               {k: v for k, v in plain.items() if k != "conditions_missing"}


def test_watchlist_group_step_after_an_unwired_entry_check():
    """entry_ctx None (the legacy path) still meets the group step when a read is passed."""
    r, _ = _firm_read()
    d = _data()
    d["df"] = _linked_df()
    card = build_watchlist_recommendation("XYZ", d, group_read=r)
    assert card["action"] == "NEAR_ENTRY" and card["suppression_kind"] == "group"


def test_watchlist_group_step_fails_closed_on_a_bad_bundle():
    r, _ = _firm_read()
    d = _data()
    d["df"] = "not a frame"
    card = build_watchlist_recommendation("XYZ", d, entry_ctx=_ctx(trend_state=CLEAR_S),
                                          group_read=r)
    assert card["action"] == "NEAR_ENTRY"
    assert card["suppression_kind"] in ("group", "group_unmeasured", "group_unread")


def test_watchlist_group_cards_state_the_call_and_what_clears_it():
    r, _ = _firm_read()
    cards = [_wl(group_read=r, df=_linked_df()), _wl(group_read=_UNREAD, df=_linked_df()),
             _wl(group_read=_nodecision_read(), df=_nd_candidate()["df"])]
    banned = tuple(w for w in FORBIDDEN if w not in ("sell", "trim", "$", "**"))
    for c in cards:
        assert "Clears when" in c["portfolio_caution"] or "clears" in c["detail"].lower()
        for key in ("title", "summary", "detail", "institutional_lens", "portfolio_caution"):
            low = c[key].lower()
            for w in banned + ("awareness",):
                assert w not in low, (w, key, c[key])
            assert "$" not in c[key] and "**" not in c[key]
        for m in c["conditions_missing"]:
            assert "may " not in m.lower()


def test_watchlist_group_kinds_ride_the_held_cache_and_have_labels():
    kinds = (gc.CHECK_GROUP, gc.CHECK_GROUP_UNMEASURED, gc.CHECK_GROUP_UNREAD)
    for k in kinds:
        assert k in ee._FIT_HELD_KINDS
        assert k in ee.HELD_KIND_LABELS
        lab = ee.HELD_KIND_LABELS[k]
        assert "held" not in lab and "$" not in lab and "**" not in lab
    r, _ = _firm_read()
    card = _wl(group_read=r, df=_linked_df())
    cache = ee.watchlist_held_cache([card], "2026-12-21")
    assert "XYZ" in cache["held"] and "Not buying today" in cache["held"]["XYZ"]


def test_watchlist_caution_label_per_kind():
    assert gcs.watchlist_caution_label("group") == "⛔ Correlated-group cap"
    assert gcs.watchlist_caution_label("group_unmeasured") == "⏸ No group decision"
    assert gcs.watchlist_caution_label("group_unread") == "⏸ No group decision"
    for other in ("sector", "beta", "rr", None, "", 3):
        assert gcs.watchlist_caution_label(other) is None


def test_a_g39_downgrade_withdraws_a_same_day_enter_now_call():
    assert "downgrade" in eca.WITHDRAWAL_LANES
    r, _ = _firm_read()
    row = _rows([_wl(group_read=r, df=_linked_df())])[0]
    row = {**row, "suppressed_at": "2026-12-21T15:00:00+00:00"}
    prepared = eca.prepare_withdrawals([row])
    assert prepared is not None and ("XYZ", date(2026, 12, 21)) in prepared
    call_at = pd.Timestamp("2026-12-21 09:45", tz=ET)           # the 09:45 email; the row is 10:00
    assert eca._withdrawn_same_day(prepared, "XYZ", date(2026, 12, 21), call_at) is True
    early = pd.Timestamp("2026-12-21 10:30", tz=ET)             # a call AFTER the hold: not taken back
    assert eca._withdrawn_same_day(prepared, "XYZ", date(2026, 12, 21), early) is False
    # a G-39 row for another day withdraws nothing
    assert eca._withdrawn_same_day(prepared, "XYZ", date(2026, 12, 22), call_at) is False


# ═════════════ 2. 📈 Analysis / 🏠 Research: apply_group ═════════════════════════════════
def _offering(**over):
    d = {"offer_size": True, "hold": None, "holds": [], "unchecked": [], "passed": [],
         "reason_if_no_size": None, "entry_checked": True}
    d.update(over)
    return d


def test_apply_group_withholds_a_firm_hold_with_the_banner_shape():
    r, _ = _firm_read()
    d = _offering()
    out = afh.apply_group(d, ticker="XYZ", candidate={"df": _linked_df()}, group_read=r)
    assert out is not d and d["offer_size"] is True                     # the input is untouched
    assert out["offer_size"] is False
    hold = out["hold"]
    assert hold["check"] == "group" and out["holds"] == [hold]
    assert hold["gate_value"] == CAP
    assert out["reason_if_no_size"] == hold["reason"]
    assert not hold["reason"].endswith(".") and "$" not in hold["reason"] and "**" not in hold["reason"]
    banner = ee.analysis_hold_banner(out)
    assert banner["title"] == f"Not an entry today — held: {hold['reason']}"
    assert banner["title"].startswith("Not an entry today — held: XYZ moves with ")
    assert "Clears when: the group is under " in banner["body"]
    assert banner["body"].endswith(" of your book.")
    assert ee.analysis_shares_label(out) == "— (on hold: correlated-group cap)"


@pytest.mark.parametrize("read,cand,kind", [
    (_UNREAD, {"df": None}, "group_unread"),
])
def test_apply_group_no_decision_kinds_withhold_too(read, cand, kind):
    out = afh.apply_group(_offering(), ticker="XYZ", candidate=cand, group_read=read)
    assert out["offer_size"] is False and out["hold"]["check"] == kind
    assert ee.analysis_hold_banner(out)["title"].startswith("Not an entry today — held: ")


def test_apply_group_unmeasured_decision_withholds():
    out = afh.apply_group(_offering(), ticker="XYZ", candidate=_nd_candidate(),
                          group_read=_nodecision_read())
    assert out["offer_size"] is False and out["hold"]["check"] == "group_unmeasured"
    assert ee.analysis_shares_label(out).startswith("— (on hold: ")


def test_apply_group_is_a_no_op_unless_a_size_is_on_offer_and_a_read_is_wired():
    r, _ = _firm_read()
    cand = {"df": _linked_df()}
    held_off = _offering(offer_size=False, hold={"check": "news", "reason": "x"},
                         holds=[{"check": "news", "reason": "x"}])
    assert afh.apply_group(held_off, ticker="XYZ", candidate=cand, group_read=r) == held_off
    on = _offering()
    assert afh.apply_group(on, ticker="XYZ", candidate=cand, group_read=None) == on
    clear = afh.apply_group(on, ticker="XYZ", candidate={"df": _free_df()}, group_read=r)
    # C5c-1: a CLEAR decision only gains the group stamp the post-trade room reads
    assert clear is not on and clear["offer_size"] is True
    # A8 C1-a: and the decision itself (`group_decision`), for the research report
    assert "group_room" not in on and set(clear) - set(on) == {"group_room", "group_decision"}
    assert {k: v for k, v in clear.items() if k not in ("group_room", "group_decision")} == on
    for bad in (None, "x", 3):
        assert afh.apply_group(bad, ticker="XYZ", candidate=cand, group_read=r) == bad


def test_apply_group_a_fund_binds_with_the_grow_today_source_line():
    r, _ = _firm_read()
    etf = {"asset_type": ASSET_TYPE_ETF, "df": _linked_df()}
    out = afh.apply_group(_offering(), ticker="QQQX", candidate=etf, group_read=r)
    assert out["offer_size"] is False and out["hold"]["check"] == "group"
    assert "Grow Today" in out["hold"]["same_check"]
    stock = afh.apply_group(_offering(), ticker="XYZ", candidate={"df": _linked_df()}, group_read=r)
    assert "Watchlist" in stock["hold"]["same_check"]


def test_apply_group_never_raises_and_fails_closed(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(gcs, "decide_for", boom)
    r, _ = _firm_read()
    out = afh.apply_group(_offering(), ticker="XYZ", candidate={"df": _linked_df()}, group_read=r)
    assert out["offer_size"] is False and out["hold"]["check"] == afh.CHECK_FIT_FAILED
    assert out["hold"]["reason"] and out["hold"]["clears_when"]


# ── buy_decision.decide ────────────────────────────────────────────────────────────────
def _bd_group_book(read, **over):
    return _bd_book(group_read=read, **over)


def test_decide_holds_a_not_held_buy_the_group_cap_holds():
    r, _ = _firm_read()
    bundle = _bd_bundle(df=_linked_df())
    out = _bd_decide(bundle=bundle, book=_bd_group_book(r))
    assert out["offer_size"] is False and out["hold"]["check"] == "group"
    assert out["entry_checked"] is True and "decide_crashed" not in out
    clear = _bd_decide(bundle=_bd_bundle(df=_free_df()), book=_bd_group_book(r))
    assert clear["offer_size"] is True


def test_decide_group_read_absent_from_the_book_is_a_no_op():
    bundle = _bd_bundle(df=_linked_df())
    with_key_none = _bd_decide(bundle=bundle, book=_bd_group_book(None))
    without = _bd_decide(bundle=bundle, book=_bd_book())
    assert with_key_none == without and without["offer_size"] is True


def test_decide_group_bundle_overrides_the_page_bundle_for_the_candidate():
    r, _ = _firm_read()
    page = _bd_bundle(df=_free_df())                      # a 3-month bundle that links nothing
    longer = {"df": _linked_df()}                         # the 6-month one that does
    out = _bd_decide(bundle=page, book=_bd_group_book(r, group_bundle=longer))
    assert out["hold"]["check"] == "group"
    out2 = _bd_decide(bundle=page, book=_bd_group_book(r))
    assert out2["offer_size"] is True


def test_decide_a_held_names_add_is_untouched_by_the_group_pass():
    r, _ = _firm_read()
    held_book = {"held_set": {TICKER}}
    bundle = _bd_bundle(df=_linked_df())
    plain = _bd_decide(bundle=bundle, book=_bd_book(**held_book))
    withg = _bd_decide(bundle=bundle, book=_bd_group_book(r, **held_book))
    assert withg == plain
    assert withg["held_add"]["state"] == "add"


def test_decide_a_fund_meets_the_group_pass_too():
    r, _ = _firm_read()
    etf = _etf_bundle()
    etf["df"] = _linked_df()
    out = _bd_decide(bundle=etf, book=_bd_group_book(r))
    assert out["offer_size"] is False and out["hold"]["check"] == "group"


def test_decide_runs_the_group_pass_after_the_fit_hold():
    src = (ROOT / "stock_analyzer" / "buy_decision.py").read_text(encoding="utf-8")
    assert src.index("analysis_fit_hold.apply(") < src.index("analysis_fit_hold.apply_group(")
    tree = ast.parse(src)
    call = next(n for n in ast.walk(tree) if isinstance(n, ast.Call)
                and ast.unparse(n.func) == "analysis_fit_hold.apply_group")
    kws = {k.arg: ast.unparse(k.value) for k in call.keywords}
    assert kws["group_read"] == "book.get('group_read')"
    assert kws["candidate"] == "book.get('group_bundle') or bundle"


# ═════════════ 3. redeploy ═════════════════════════════════════════════════════════════
def _rb(group_read, df=None, **over):
    b = _rb_bundle(df=df if df is not None else _linked_df())
    return _rb_decide(bundle=b, group_read=group_read, **over)


def test_redeploy_firm_hold_binds_with_the_clause():
    r, _ = _firm_read()
    res = _rb(r)
    assert res["state"] == "held" and res["binding"]["check"] == "group"
    assert "Not buying today" in res["binding"]["sentence"]
    assert res["clears_when"].startswith("when the group is under ")
    assert "$" not in res["sentence"] and "**" not in res["sentence"]


def test_redeploy_clear_and_not_wired_pass():
    r, _ = _firm_read()
    assert _rb(r, df=_free_df())["state"] == "pass"
    assert _rb(None)["state"] == "pass"
    assert rbc.decide.__kwdefaults__["group_read"] is None


@pytest.mark.parametrize("name", ["unread", "unmeasured"])
def test_redeploy_no_decision_is_an_abstention_never_a_pass(name):
    if name == "unread":
        res = _rb(_UNREAD)
        kind = "group_unread"
    else:
        res = _rb(_nodecision_read(), df=_nd_candidate()["df"])
        kind = "group_unmeasured"
    assert res["state"] == "held" and res["binding"]["check"] == kind
    assert kind in rbc._ABSTENTIONS
    call = ep.redeploy_call({"state": "entry", "ticker": RB_T, "score": 80.0, "rr": 3.0},
                            ep.new_entry_posture(ee.resolve_tone_state(None, False, None, 1.0, True)),
                            buy_check=res)
    assert call["entry_called"] is False


def test_redeploy_a_real_hold_outranks_a_group_abstention():
    res = _rb(_UNREAD, sold_today={RB_T})
    assert res["binding"]["check"] == "sold_today"
    assert "group_unread" in [h["check"] for h in res["holds"]]


def test_redeploy_trend_binds_before_the_group_leg():
    r, _ = _firm_read()
    res = _rb(r, trend_state=HOLD_S)
    checks = [h["check"] for h in res["holds"]]
    assert checks.index("trend") < checks.index("group")
    assert res["binding"]["check"] == "trend"
    unk = _rb(r, trend_state=UNKNOWN_S)                   # an abstention: the firm group binds
    assert unk["binding"]["check"] == "group"


def test_redeploy_relays_group_held_other():
    assert "group_held_other" in rbc._GROW_PICK_HOLD_BUCKETS
    grow = {"group_held_other": [{"ticker": "OVR", "reason": "Not buying today: OVR moves with ANT.",
                                  "clears_when": "the group is under 35% of your book",
                                  "gate_id": None, "check": "group"}]}
    hold = rbc.grow_ticker_hold(grow, "OVR", brief_date=BD_TODAY, today=BD_TODAY, brief_epoch=1,
                                epoch=1)
    assert hold["bucket"] == "group_held_other" and "Not buying today" in hold["reason"]
    res = _rb_decide(bundle=_rb_bundle(), grow_item=hold)
    assert res["binding"]["check"] == "grow_held"


# ═════════════ 4. carried fixes ════════════════════════════════════════════════════════
def test_debrief_label_says_cleared_every_other_check():
    labels = dict(evening_debrief._HELD_BACK_OTHER)
    assert labels["group_held_other"] == "correlated-group cap (cleared every other check)"


def test_pick_hold_groups_label_firm_and_no_decision_apart():
    grow = {"group_held_picks": [{"ticker": "A", "check": "group"},
                                 {"ticker": "B", "check": "group_unmeasured"}],
            "group_held_other": [{"ticker": "C", "check": "group_unread"},
                                 {"ticker": "D", "check": "group"}]}
    got = gcs.pick_hold_groups(grow)
    assert [lbl for lbl, _ in got] == ["⛔ correlated-group cap", "⏸ no group decision"]
    assert [i["ticker"] for i in got[0][1]] == ["A", "D"]
    assert [i["ticker"] for i in got[1][1]] == ["B", "C"]
    assert [lbl for lbl, items in gcs.pick_hold_groups(None)] == [
        "⛔ correlated-group cap", "⏸ no group decision"]
    assert all(items == [] for _l, items in gcs.pick_hold_groups({"group_held_picks": "x"}))


def test_coord_freshness_names_exactly_the_surfaces_that_read_the_cache():
    key = "_group_cap_cache"
    readers = {s for s, keys in coord_freshness.SURFACE_KEYS.items() if key in keys}
    assert readers == {"wl", "an", "aa", "sc", "cw", "rp"}  # Watchlist, Analysis, Signals (redeploy check), Market Scanner (buy-call relay, 1b C3c-3), Catalyst Watch (1b C3d), 📄 Full report (A8 C2-3)


def test_gate_registry_scan_covers_group_cap():
    src = (ROOT / "tests" / "test_gate_registry.py").read_text(encoding="utf-8")
    assert '"group_cap.py"' in src


# ═════════════ 5. app.py wiring, both ends ═════════════════════════════════════════════
def _calls(tree, callee):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and getattr(n.func, "id", getattr(n.func, "attr", None)) == callee]


def _func(tree, name):
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def test_app_watchlist_passes_group_read_to_the_advisor():
    # C4c-0: the page builds its cards through `_watchlist_card_for`, which hands the inputs' group
    # read to `watchlist_card.build_checked` (the advisor call is `build_card`'s, with the same read)
    assert _calls(_TREE, "build_watchlist_recommendation") == []
    fn = _func(_TREE, "_watchlist_card_for")
    (checked,) = _calls(fn, "build_checked")
    kws = {k.arg: ast.unparse(k.value) for k in checked.keywords}
    assert kws["group_read"] == "inp['group_read']"


def test_app_watchlist_reads_home_flat_and_self_sources():
    # C4c-0: the page's inputs (`_watchlist_card_inputs`) own the read; the page and Home's lane
    # (which passes its own run's read) hand it to the card builder
    inputs_fn = _func(_TREE, "_watchlist_card_inputs")
    assigns = [n for n in ast.walk(inputs_fn) if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "_group_read" for t in n.targets)]
    texts = [ast.unparse(a.value) for a in assigns]
    assert any("read_from_cache" in t and "_group_cap_cache" in t and "_coord_epoch()" in t
               for t in texts)
    assert any("not_applicable" in t for t in texts)
    # the self path builds its own read, inside a try, from the bundles / holdings it built
    ifs = [n for n in ast.walk(inputs_fn) if isinstance(n, ast.If)
           and "SOURCE_SELF" in ast.unparse(n.test)]
    own = [c for i in ifs for c in _calls(i, "read")
           if ast.unparse(c.func) == "group_cap.read"]
    assert len(own) == 1
    assert [ast.unparse(a) for a in own[0].args][:3] == [
        "_fit_bundles", "_fit_held",
        "group_cap_surfaces.strict_weights(_port_df)"]


def test_every_group_cap_read_call_in_app_is_accounted_for():
    reads = [c for c in _calls(_TREE, "read") if ast.unparse(c.func) == "group_cap.read"]
    assert len(reads) == 3        # Home, the post-trade republisher, the Watchlist self path


def test_app_buy_book_inputs_carries_the_group_read_from_the_cache():
    fn = _func(_TREE, "_buy_book_inputs")
    rets = [n for n in ast.walk(fn) if isinstance(n, ast.Return)]
    d = rets[-1].value
    keys = {k.value: ast.unparse(v) for k, v in zip(d.keys, d.values)}
    assert "group_read" in keys
    assert "read_from_cache" in keys["group_read"] or any(
        "read_from_cache" in ast.unparse(n.value) for n in ast.walk(fn)
        if isinstance(n, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == keys["group_read"] for t in n.targets))


def test_app_redeploy_buy_check_passes_the_group_read():
    fn = _func(_TREE, "_redeploy_buy_check")
    dec = next(c for c in _calls(fn, "decide") if ast.unparse(c.func) == "redeploy_buy_check.decide")
    kws = {k.arg: ast.unparse(k.value) for k in dec.keywords}
    assert "group_read" in kws
    seg = ast.unparse(fn)
    assert "read_from_cache" in seg and "_group_cap_cache" in seg


def test_app_grow_held_lists_draw_the_group_blocks_and_label_the_two_kinds():
    fn = _func(_TREE, "_render_grow_held_lists")
    assert any(ast.unparse(c.func) == "group_cap_surfaces.held_blocks" for c in _calls(fn, "held_blocks"))
    assert "group_cap_surfaces.pick_hold_groups(grow)" in _APP


def test_app_watchlist_caution_label_comes_from_the_pure_helper():
    assert "group_cap_surfaces.watchlist_caution_label(" in _APP


def test_the_cron_passes_group_read_since_c3():
    # C3 (ClusterWeightUncapped): the engine's two calls pass the run's read (was: "still passes
    # no group_read until C3"); cron_runner.py makes neither call.
    tree = shared_tree(ROOT / "stock_analyzer/headless_alert_engine.py")
    # BuyWindowSplit Part 2 C1a: the Watchlist call moved behind `watchlist_card.build_card`,
    # which passes the read on to `build_watchlist_recommendation`.
    for name in ("build_card", "build_daily_briefing"):
        calls = [c for c in _calls(tree, name)
                 if name != "build_card" or ast.unparse(c.func) == "watchlist_card.build_card"]
        assert calls, name
        for c in calls:
            assert "group_read" in {k.arg for k in c.keywords}, name
    card_calls = _calls(shared_tree(ROOT / "stock_analyzer/watchlist_card.py"),
                        "build_watchlist_recommendation")
    assert len(card_calls) == 1
    assert "group_read" in {k.arg for k in card_calls[0].keywords}
    for name in ("build_watchlist_recommendation", "build_card", "build_daily_briefing"):
        assert not _calls(shared_tree(ROOT / "cron_runner.py"), name), name


# ═════════════ 6. wording of every new string ══════════════════════════════════════════
def test_no_forbidden_word_in_any_c2b_string():
    r, _ = _firm_read()
    texts = []
    for gr, df in ((r, _linked_df()), (_UNREAD, _linked_df()),
                   (_nodecision_read(), _nd_candidate()["df"])):
        out = afh.apply_group(_offering(), ticker="XYZ", candidate={"df": df}, group_read=gr)
        h = out["hold"]
        banner = ee.analysis_hold_banner(out)
        texts += [h["reason"], h["clears_when"], banner["title"], banner["body"],
                  ee.analysis_shares_label(out)]
        res = _rb(gr, df=df)
        texts += [res["sentence"], res["clears_when"]]
    texts += [gcs.watchlist_caution_label(k) for k in ("group", "group_unmeasured", "group_unread")]
    texts += [lbl for lbl, _ in gcs.pick_hold_groups({})]
    texts += [ee.HELD_KIND_LABELS[k] for k in ("group", "group_unmeasured", "group_unread")]
    banned = tuple(w for w in FORBIDDEN if w not in ("sell", "trim", "$", "**"))
    for t in texts:
        assert t, t
        low = t.lower()
        for w in banned + ("awareness",):
            assert w not in low, (w, t)
        assert "$" not in t and "**" not in t

"""A6 StaleAfterTradeShowsDecisions C1: `stale_withhold` book-state core.

Written before the module (tests first). Covers the parts the owner's open questions
(OQ1 glyph, OQ2 R-SIBLING, OQ3 buy side, OQ4 no-"none" rule) do not change:
`book_state`, touched / sold, `frame_current`, `CALL_SCOPE` / `call_scope`, `precedence`
and `home_currency.memo_state(..., live_sig=)`. Text pins, `decide_call`,
`filtered_brief`, `name_sell` and `reduce_read` are added once the answers are in.
"""
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import stale_withhold as sw
from stock_analyzer import home_currency as hc
from stock_analyzer.coord_freshness import FRESH, STALE, ABSENT

ET = ZoneInfo("America/New_York")


# ── fixtures ────────────────────────────────────────────────────────────────
def _row(t, shares, cost=100.0, kind="Stock"):
    return {"Ticker": t, "Shares": shares, "Avg Cost ($)": cost, "Asset Type": kind}


def _sig(*rows):
    return hc.holdings_signature(list(rows))


BOOK = (_row("AAA", 10), _row("BBB", 5), _row("CCC", 2.5))


def _memo(date_iso="2026-12-22", epoch=3, book_sig=None, built_at="10:05",
          brief=None, bundle_offline=False, drop_book_sig=False):
    m = {
        "date": date_iso, "epoch": epoch, "built_at": built_at,
        "bundle": {"_daily_brief": {"act_today": [], "review_list": []} if brief is None else brief,
                   "_daily_brief_offline": bundle_offline},
    }
    if not drop_book_sig:
        m["book_sig"] = _sig(*BOOK) if book_sig is None else book_sig
    return m


def _bs(memo=None, today=date(2026, 12, 22), epoch=3, live_sig=None,
        reduce_state="ready", reduce_freshness=FRESH, brief_offline=False):
    return sw.book_state(
        memo=_memo() if memo is None else memo, today=today, epoch=epoch,
        live_sig=_sig(*BOOK) if live_sig is None else live_sig,
        reduce_state=reduce_state, reduce_freshness=reduce_freshness,
        brief_offline=brief_offline)


# ── state constants ────────────────────────────────────────────────────────
def test_state_names():
    assert (sw.CURRENT, sw.CHANGED, sw.UNREAD, sw.OFFLINE) == (
        "current", "changed", "unread", "offline")


def test_result_keys():
    assert set(_bs()) == {"state", "touched", "sold", "built_at"}


# ── book_state: CURRENT ────────────────────────────────────────────────────
def test_current_when_everything_matches():
    r = _bs()
    assert r["state"] == sw.CURRENT
    assert r["touched"] == frozenset() and r["sold"] == frozenset()
    assert r["built_at"] == "10:05"


def test_current_needs_fresh_reduce_calls():
    assert _bs(reduce_freshness=STALE)["state"] == sw.CHANGED
    assert _bs(reduce_freshness=ABSENT)["state"] == sw.CHANGED


@pytest.mark.parametrize("bad_epoch", [True, False, "3", 3.0, None])
def test_epoch_must_be_a_real_int(bad_epoch):
    assert _bs(memo=_memo(epoch=bad_epoch))["state"] == sw.CHANGED


def test_epoch_mismatch_is_changed():
    assert _bs(epoch=4)["state"] == sw.CHANGED


# ── book_state: OFFLINE (checked first) ─────────────────────────────────────
def test_session_brief_offline_is_offline():
    assert _bs(brief_offline=True)["state"] == sw.OFFLINE


def test_memo_bundle_offline_flag_is_offline():
    assert _bs(memo=_memo(bundle_offline=True))["state"] == sw.OFFLINE


def test_none_brief_in_memo_is_offline():
    m = _memo()
    m["bundle"]["_daily_brief"] = None
    assert _bs(memo=m)["state"] == sw.OFFLINE


def test_offline_stub_brief_is_offline():
    from stock_analyzer.act_today_view import offline_brief_stub
    assert _bs(memo=_memo(brief=offline_brief_stub()))["state"] == sw.OFFLINE


def test_an_earlier_days_offline_memo_reads_unread_not_offline():
    # The memo's own offline flags describe a past build; today's book was never checked,
    # so the page offers Refresh (UNREAD), not "couldn't be checked" (OFFLINE).
    m = _memo(date_iso="2026-12-18", bundle_offline=True)
    assert _bs(memo=m, today=date(2026, 12, 21))["state"] == sw.UNREAD
    m2 = _memo(date_iso="2026-12-18")
    m2["bundle"]["_daily_brief"] = None
    assert _bs(memo=m2, today=date(2026, 12, 21))["state"] == sw.UNREAD


def test_session_offline_flag_beats_an_earlier_days_memo():
    m = _memo(date_iso="2026-12-18")
    assert _bs(memo=m, today=date(2026, 12, 21), brief_offline=True)["state"] == sw.OFFLINE


def test_todays_offline_memo_beats_a_missing_reduce_cache():
    # Review C1a #2: today's memo whose Brief is offline reads OFFLINE (no Refresh loop),
    # even when `_reduce_calls` was never published.
    assert _bs(memo=_memo(bundle_offline=True), reduce_state="missing")["state"] == sw.OFFLINE


@pytest.mark.parametrize("bad", [None, "", "weird", 0])
def test_unknown_reduce_state_is_offline(bad):
    assert _bs(reduce_state=bad)["state"] == sw.OFFLINE


def test_reduce_cache_offline_is_offline():
    assert _bs(reduce_state="offline")["state"] == sw.OFFLINE


def test_offline_beats_a_changed_book():
    r = _bs(brief_offline=True, live_sig=_sig(_row("AAA", 10)))
    assert r["state"] == sw.OFFLINE


def test_offline_has_no_touched_names():
    r = _bs(brief_offline=True)
    assert r["touched"] is None and r["sold"] is None


# ── book_state: UNREAD ─────────────────────────────────────────────────────
@pytest.mark.parametrize("memo", [None, "x", [], 0])
def test_no_memo_is_unread(memo):
    r = sw.book_state(memo=memo, today=date(2026, 12, 22), epoch=3,
                      live_sig=_sig(*BOOK), reduce_state="ready",
                      reduce_freshness=FRESH, brief_offline=False)
    assert r["state"] == sw.UNREAD


def test_reduce_cache_missing_is_unread():
    assert _bs(reduce_state="missing")["state"] == sw.UNREAD


def test_other_day_memo_is_unread():
    assert _bs(memo=_memo(date_iso="2026-12-21"))["state"] == sw.UNREAD


def test_missing_memo_date_is_unread():
    m = _memo()
    del m["date"]
    assert _bs(memo=m)["state"] == sw.UNREAD


def test_unloaded_holdings_are_unread():
    r = sw.book_state(memo=_memo(), today=date(2026, 12, 22), epoch=3, live_sig=None,
                      reduce_state="ready", reduce_freshness=FRESH, brief_offline=False)
    assert r["state"] == sw.UNREAD


def test_unread_has_no_touched_names():
    r = _bs(memo=_memo(date_iso="2026-12-21"))
    assert r["touched"] is None and r["sold"] is None


# ── time-context matrix ─────────────────────────────────────────────────────
def test_weekend_visit_after_friday_memo_is_unread():
    fri = _memo(date_iso="2026-12-18")
    assert _bs(memo=fri, today=date(2026, 12, 19))["state"] == sw.UNREAD   # Sat
    assert _bs(memo=fri, today=date(2026, 12, 21))["state"] == sw.UNREAD   # Mon


def test_holiday_visit_after_eve_memo_is_unread():
    assert _bs(memo=_memo(date_iso="2026-12-24"),
               today=date(2026, 12, 25))["state"] == sw.UNREAD


@pytest.mark.parametrize("utc_now, et_date", [
    # 2027-03-14 (spring forward): 04:30 UTC is 23:30 EST on 03-13; 05:30 UTC is 00:30 EST 03-14.
    (datetime(2027, 3, 14, 4, 30, tzinfo=timezone.utc), "2027-03-13"),
    (datetime(2027, 3, 14, 5, 30, tzinfo=timezone.utc), "2027-03-14"),
    # 2026-11-01 (fall back): 03:30 UTC is 23:30 EDT on 10-31; 04:30 UTC is 00:30 EDT 11-01.
    (datetime(2026, 11, 1, 3, 30, tzinfo=timezone.utc), "2026-10-31"),
    (datetime(2026, 11, 1, 4, 30, tzinfo=timezone.utc), "2026-11-01"),
])
def test_aware_now_is_read_as_an_et_date(utc_now, et_date):
    assert _bs(memo=_memo(date_iso=et_date), today=utc_now)["state"] == sw.CURRENT
    other = "2000-01-01"
    assert _bs(memo=_memo(date_iso=other), today=utc_now)["state"] == sw.UNREAD


def test_naive_datetime_today_fails_closed_not_current():
    # A naive clock has no safe zone: reads OFFLINE (no Refresh offered).
    r = _bs(today=datetime(2026, 12, 22, 12, 0))
    assert r["state"] == sw.OFFLINE


def test_after_hours_trade_same_date_is_changed_not_unread():
    # Memo built 15:00, trade at 17:00, visit 20:00 the same ET date.
    live = _sig(_row("AAA", 12), _row("BBB", 5), _row("CCC", 2.5))
    r = _bs(memo=_memo(built_at="15:00"), epoch=4, live_sig=live,
            today=datetime(2026, 12, 22, 20, 0, tzinfo=ET), reduce_freshness=STALE)
    assert r["state"] == sw.CHANGED
    assert r["touched"] == frozenset({"AAA"})


@pytest.mark.parametrize("live_rows, touched, sold", [
    # Backdated BUY (trade dated yesterday, logged today): only the sig moves.
    ((_row("AAA", 15), _row("BBB", 5), _row("CCC", 2.5)), {"AAA"}, set()),
    # Backdated SELL.
    ((_row("AAA", 10), _row("BBB", 2), _row("CCC", 2.5)), {"BBB"}, {"BBB"}),
])
def test_trade_logged_a_day_late_touches_by_sig_only(live_rows, touched, sold):
    r = _bs(epoch=4, live_sig=_sig(*live_rows), reduce_freshness=STALE)
    assert r["state"] == sw.CHANGED
    assert r["touched"] == frozenset(touched) and r["sold"] == frozenset(sold)


def test_sector_epoch_bump_with_equal_sig_touches_nobody():
    r = _bs(epoch=4, reduce_freshness=STALE)
    assert r["state"] == sw.CHANGED
    assert r["touched"] == frozenset() and r["sold"] == frozenset()


def test_split_or_reload_with_equal_epoch_touches_the_name():
    live = _sig(_row("AAA", 20, cost=50.0), _row("BBB", 5), _row("CCC", 2.5))
    r = _bs(live_sig=live)
    assert r["state"] == sw.CHANGED
    assert r["touched"] == frozenset({"AAA"})
    assert r["sold"] == frozenset()


def test_missing_book_sig_is_changed_with_all_names_touched():
    r = _bs(memo=_memo(drop_book_sig=True))
    assert r["state"] == sw.CHANGED
    assert r["touched"] is None and r["sold"] is None


@pytest.mark.parametrize("bad", [set(), ["AAA"], "sig", 3])
def test_book_sig_must_be_a_frozenset(bad):
    m = _memo()
    m["book_sig"] = bad
    r = _bs(memo=m)
    assert r["state"] == sw.CHANGED
    assert r["touched"] is None


def test_equal_sig_and_epoch_but_unfresh_reduce_is_inconsistent():
    r = _bs(reduce_freshness=STALE)
    assert r["state"] == sw.CHANGED
    assert r["touched"] is None and r["sold"] is None


# ── touched / sold ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("live_rows, touched, sold", [
    # buy
    ((_row("AAA", 11), _row("BBB", 5), _row("CCC", 2.5)), {"AAA"}, set()),
    # partial sell
    ((_row("AAA", 4), _row("BBB", 5), _row("CCC", 2.5)), {"AAA"}, {"AAA"}),
    # full sell (row gone)
    ((_row("BBB", 5), _row("CCC", 2.5)), {"AAA"}, {"AAA"}),
    # new name bought
    ((*BOOK, _row("DDD", 1)), {"DDD"}, set()),
    # cost-only change
    ((_row("AAA", 10, cost=101.0), _row("BBB", 5), _row("CCC", 2.5)), {"AAA"}, set()),
    # asset-type change
    ((_row("AAA", 10, kind="ETF"), _row("BBB", 5), _row("CCC", 2.5)), {"AAA"}, set()),
    # unread share count: touched, never sold
    ((_row("AAA", None), _row("BBB", 5), _row("CCC", 2.5)), {"AAA"}, set()),
    # two names at once
    ((_row("AAA", 9), _row("BBB", 6), _row("CCC", 2.5)), {"AAA", "BBB"}, {"AAA"}),
])
def test_touched_and_sold(live_rows, touched, sold):
    r = _bs(epoch=4, live_sig=_sig(*live_rows), reduce_freshness=STALE)
    assert r["state"] == sw.CHANGED
    assert r["touched"] == frozenset(touched)
    assert r["sold"] == frozenset(sold)


def test_duplicate_rows_sum_by_ticker():
    # Memo: AAA held in two lots (6 + 4). Live: one lot of 10 at a new cost row → touched,
    # but total shares are equal, so not sold.
    memo_sig = _sig(_row("AAA", 6, cost=90.0), _row("AAA", 4, cost=110.0),
                    _row("BBB", 5), _row("CCC", 2.5))
    live = _sig(_row("AAA", 10, cost=98.0), _row("BBB", 5), _row("CCC", 2.5))
    r = _bs(memo=_memo(book_sig=memo_sig), live_sig=live)
    assert r["touched"] == frozenset({"AAA"})
    assert r["sold"] == frozenset()
    # One lot closed: 6 + 4 → 6 is a sale.
    live2 = _sig(_row("AAA", 6, cost=90.0), _row("BBB", 5), _row("CCC", 2.5))
    r2 = _bs(memo=_memo(book_sig=memo_sig), live_sig=live2)
    assert r2["sold"] == frozenset({"AAA"})


def test_ticker_case_is_normalised():
    live = _sig(_row("aaa ", 10), _row("BBB", 5), _row("CCC", 2.5))
    assert _bs(live_sig=live)["state"] == sw.CURRENT


def test_memo_unread_shares_then_real_shares_is_touched_not_sold():
    memo_sig = _sig(_row("AAA", None), _row("BBB", 5), _row("CCC", 2.5))
    r = _bs(memo=_memo(book_sig=memo_sig))
    assert r["touched"] == frozenset({"AAA"}) and r["sold"] == frozenset()


def test_book_state_never_raises():
    class Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("boom")
    r = sw.book_state(memo=Boom(), today=date(2026, 12, 22), epoch=3,
                      live_sig=_sig(*BOOK), reduce_state="ready",
                      reduce_freshness=FRESH, brief_offline=False)
    assert r["state"] == sw.OFFLINE


def test_book_state_does_not_mutate_its_inputs():
    m = _memo()
    live = _sig(_row("AAA", 4), _row("BBB", 5), _row("CCC", 2.5))
    before = repr(m)
    _bs(memo=m, live_sig=live)
    assert repr(m) == before


# ── frame_current ──────────────────────────────────────────────────────────
_PAIRS = frozenset({("AAA", 10.0), ("BBB", 5.0)})


def _fc(**kw):
    base = dict(built_sig=_PAIRS, live_pairs_sig=_PAIRS, refresh_error=None,
                outage_at=None, frame_ok=True)
    base.update(kw)
    return sw.frame_current(**base)


def test_frame_current_when_all_legs_pass():
    assert _fc() is True


@pytest.mark.parametrize("kw", [
    {"built_sig": None},                       # no build recorded: NOT the snapshot fail-open
    {"live_pairs_sig": frozenset({("AAA", 9.0), ("BBB", 5.0)})},
    {"refresh_error": "rebuild failed"},
    {"outage_at": "10:15"},
    {"frame_ok": False},
])
def test_frame_not_current(kw):
    assert _fc(**kw) is False


def test_frame_ok_must_be_exactly_true():
    assert _fc(frame_ok=1) is False
    assert _fc(frame_ok="yes") is False


def test_frame_current_never_raises():
    assert sw.frame_current(built_sig=object(), live_pairs_sig=None, refresh_error=None,
                            outage_at=None, frame_ok=True) is False


# ── CALL_SCOPE / call_scope ────────────────────────────────────────────────
@pytest.mark.parametrize("kind", [
    "stop_breach", "deterioration_exit", "deterioration_trim", "sell_signal",
    "sell_signal_exit", "critical_news", "premortem_triggered"])
def test_act_name_level_kinds(kind):
    assert sw.call_scope({"kind": kind, "ticker": "AAA"}, "act") == sw.NAME


def test_macro_is_kept():
    assert sw.call_scope({"kind": "macro", "ticker": None}, "act") == sw.KEEP


@pytest.mark.parametrize("kind", ["risk", "risk_off_derisk"])
def test_act_book_level_kinds(kind):
    assert sw.call_scope({"kind": kind, "ticker": "AAA"}, "act") == sw.BOOK


@pytest.mark.parametrize("typ", ["TIGHTEN_ONLY", "TRIM_AND_TIGHTEN", "DETERIORATION_WATCH"])
def test_review_name_level_types(typ):
    assert sw.call_scope({"ticker": "AAA", "action": {"type": typ}}, "review") == sw.NAME


@pytest.mark.parametrize("typ", ["TRIM_TO_TARGET", "PROTECTIVE_TRIM", "REDUCE"])
def test_review_book_level_types(typ):
    assert sw.call_scope({"ticker": "AAA", "action": {"type": typ}}, "review") == sw.BOOK


def test_hold_kinds():
    assert sw.call_scope({"kind": "fixed_trim_done", "ticker": "AAA"}, "hold") == sw.NAME
    assert sw.call_scope({"kind": "risk_off_done", "ticker": "AAA"}, "hold") == sw.BOOK


@pytest.mark.parametrize("item, lane", [
    ({"kind": "brand_new_kind", "ticker": "AAA"}, "act"),
    ({"ticker": "AAA"}, "act"),
    ({"ticker": "AAA", "action": {"type": "NEW_TYPE"}}, "review"),
    ({"ticker": "AAA", "action": "a string"}, "review"),
    ({"ticker": "AAA"}, "review"),
    ({"kind": "stop_breach", "ticker": "AAA"}, "no_such_lane"),
    ("not a dict", "act"),
    (None, "act"),
])
def test_unknown_or_missing_reads_book_level(item, lane):
    assert sw.call_scope(item, lane) == sw.BOOK


@pytest.mark.parametrize("reason_key, scope", [
    ("lock", "name"), ("deterioration_floor", "name"),
    ("weak_large", "book"), ("earnings", "book"), ("concentration", "book"),
    (None, "book"), ("", "book"), ("new_reason", "book"),
])
def test_min_trim_reason_key_decides_a_name_level_card(reason_key, scope):
    item = {"kind": "deterioration_trim", "ticker": "AAA",
            "min_trim": {"reason_key": reason_key}}
    assert sw.call_scope(item, "act") == {"name": sw.NAME, "book": sw.BOOK}[scope]


def test_min_trim_not_a_dict_reads_book_level():
    item = {"kind": "sell_signal", "ticker": "AAA", "min_trim": "x"}
    assert sw.call_scope(item, "act") == sw.BOOK


def test_no_min_trim_key_leaves_the_kind_scope():
    assert sw.call_scope({"kind": "sell_signal", "ticker": "AAA"}, "act") == sw.NAME


def test_every_produced_act_kind_has_an_explicit_scope():
    # Drift guard: a new Act kind must be placed on purpose, not by the book-level default.
    from stock_analyzer.decision_bucket import _ACT_KINDS
    for kind in set(_ACT_KINDS) | {"critical_news", "macro"}:
        assert kind in sw.CALL_SCOPE["act"], kind


def test_every_act_review_type_has_an_explicit_scope():
    from stock_analyzer.decision_bucket import _ACT_REVIEW_TYPES
    for typ in _ACT_REVIEW_TYPES:
        assert typ in sw.CALL_SCOPE["review"], typ


def test_every_review_type_literal_in_the_producers_has_an_explicit_scope():
    # Drift guard over the modules that build Brief / review cards: any `"type": "X"`
    # literal there must be placed in CALL_SCOPE["review"] on purpose.
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "stock_analyzer"
    pat = re.compile(r"""["']type["']\s*:\s*["']([A-Z_]{4,})["']""")
    found = set()
    for name in ("daily_briefing.py", "portfolio.py", "brief_trim_merge.py",
                 "concentration_trim.py", "act_trim_fold.py", "stop_proximity.py"):
        found |= set(pat.findall((root / name).read_text(encoding="utf-8")))
    assert found, "scan found no type literals; the pattern drifted"
    missing = sorted(found - set(sw.CALL_SCOPE["review"]))
    assert not missing, missing


def test_scope_values_are_the_three_constants():
    for lane in sw.CALL_SCOPE.values():
        assert set(lane.values()) <= {sw.NAME, sw.BOOK, sw.KEEP}


def test_subject_ticker_follows_decision_bucket():
    from stock_analyzer.decision_bucket import _ticker
    item = {"ticker": None, "action": {"type": "PROTECTIVE_TRIM", "trim_ticker": "aaa"}}
    assert sw.subject(item) == _ticker(item) == "AAA"


# ── precedence ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("offline, state, aged, want", [
    (True,  sw.CHANGED, True,  "offline"),
    (False, sw.UNREAD,  True,  "unread"),
    (False, sw.CHANGED, True,  "changed"),
    (False, sw.CURRENT, True,  "aged"),
    (False, sw.CURRENT, False, None),
    (False, sw.OFFLINE, False, "offline"),
])
def test_precedence(offline, state, aged, want):
    assert sw.precedence(offline=offline, book_state=state, aged=aged) == want


@pytest.mark.parametrize("state", [None, "", "weird", 3])
def test_precedence_unknown_state_reads_offline(state):
    assert sw.precedence(offline=False, book_state=state, aged=False) == "offline"


def test_precedence_accepts_a_book_state_dict():
    assert sw.precedence(offline=False, book_state=_bs(epoch=4, reduce_freshness=STALE),
                         aged=True) == "changed"


# ── home_currency.memo_state(live_sig=) ────────────────────────────────────
def test_memo_state_default_is_unchanged():
    m = _memo()
    assert hc.memo_state(m, "2026-12-22", 3) == "current"
    assert hc.memo_state(m, "2026-12-22", 4) == "book_changed"
    assert hc.memo_state(None, "2026-12-22", 3) == "absent"
    assert hc.memo_state(m, "2026-12-21", 3) == "other_day"


def test_memo_state_sig_leg():
    m = _memo()
    assert hc.memo_state(m, "2026-12-22", 3, live_sig=_sig(*BOOK)) == "current"
    moved = _sig(_row("AAA", 4), _row("BBB", 5), _row("CCC", 2.5))
    assert hc.memo_state(m, "2026-12-22", 3, live_sig=moved) == "book_changed"


def test_memo_state_sig_leg_missing_book_sig_is_changed():
    m = _memo(drop_book_sig=True)
    assert hc.memo_state(m, "2026-12-22", 3, live_sig=_sig(*BOOK)) == "book_changed"


def test_memo_state_other_day_still_wins_over_sig():
    m = _memo(date_iso="2026-12-21")
    moved = _sig(_row("AAA", 4))
    assert hc.memo_state(m, "2026-12-22", 3, live_sig=moved) == "other_day"


# ── text (OQ1 decided 2026-12-23: 🔄, one wording source, "Open 🏠 Home." with no button) ──
_CHANGED = ("No decision: your holdings or sectors changed after 🏠 Home's last check. "
            "🔄 Refresh from Home.")
_UNREAD = "No decision: 🏠 Home hasn't checked today's holdings yet. 🔄 Refresh from Home."


def test_text_changed():
    assert sw.text("changed") == _CHANGED


def test_text_changed_noun_and_name():
    assert sw.text("changed", noun="beta") == (
        "No beta decision: your holdings or sectors changed after 🏠 Home's last check. "
        "🔄 Refresh from Home.")
    assert sw.text("changed", ticker=" aaa ") == (
        "No decision on AAA: your holdings or sectors changed after 🏠 Home's last check. "
        "🔄 Refresh from Home.")


def test_text_ticker_wins_over_noun():
    assert sw.text("changed", noun="add", ticker="AAA").startswith("No decision on AAA:")


def test_text_sold():
    assert sw.text("changed", ticker="AAA", sold=True) == (
        "No decision on AAA: AAA sold since 🏠 Home's last check. 🔄 Refresh from Home.")


def test_text_sold_without_a_ticker_is_the_changed_line():
    assert sw.text("changed", sold=True) == _CHANGED


def test_text_unread():
    assert sw.text("unread") == _UNREAD
    assert sw.text("unread", noun="buy") == (
        "No buy decision: 🏠 Home hasn't checked today's holdings yet. 🔄 Refresh from Home.")
    assert sw.text("unread", ticker="AAA") == (
        "No decision on AAA: 🏠 Home hasn't checked today's holdings yet. "
        "🔄 Refresh from Home.")


def test_text_offline_offers_no_refresh():
    assert sw.text("offline", noun="beta") == (
        "No beta decision today: 🏠 Act Today couldn't be built, so today's sales couldn't "
        "be checked.")
    assert sw.text("offline") == (
        "No decision today: 🏠 Act Today couldn't be built, so today's sales couldn't be "
        "checked.")


@pytest.mark.parametrize("reason", ["", None, "aged", "stale", 3])
def test_text_unknown_reason_reads_offline(reason):
    assert sw.text(reason) == sw.text("offline")


def test_text_home_surface_tail():
    assert sw.text("changed", surface="home") == (
        "No decision: your holdings or sectors changed after 🏠 Home's last check. "
        "It is re-checked on Home's next build.")
    assert sw.text("unread", surface="home").endswith("It is re-checked on Home's next build.")


@pytest.mark.parametrize("surface", ["no_button", "dock", "", None])
def test_text_surface_with_no_button_never_names_the_button(surface):
    t = sw.text("changed", surface=surface)
    assert t.endswith("Open 🏠 Home.")
    assert "Refresh from Home" not in t


def test_text_non_home_producer():
    t = sw.text("changed", producer="🎯 My Edge")
    assert t == ("No decision: your holdings or sectors changed after 🎯 My Edge's last check. "
                 "Open 🎯 My Edge to re-check.")
    assert "Refresh from Home" not in t


def test_text_intelligence_producer():
    t = sw.text("changed", producer="🧩 Intelligence")
    assert t == ("No decision: your holdings or sectors changed after 🧩 Intelligence's last "
                 "factor read. Reload factor exposure on 🧩 Intelligence to re-check.")


@pytest.mark.parametrize("kw", [
    {"reason": "changed"}, {"reason": "unread"}, {"reason": "offline"},
    {"reason": "changed", "ticker": "AAA", "sold": True},
    {"reason": "changed", "noun": "add", "surface": "home"},
    {"reason": "changed", "producer": "🎯 My Edge"},
    {"reason": "changed", "producer": "🧩 Intelligence"},
])
def test_text_has_no_markup_characters(kw):
    t = sw.text(**kw)
    for ch in ("$", "**", "<", ">"):
        assert ch not in t, (ch, t)


def test_text_never_raises():
    assert isinstance(sw.text("changed", ticker=object()), str)


# ── WATCH is book-level by default (review C1a #1, FIX-FIRST) ──────────────────
# One action.type, many producers: a weight / exposure "no trim" WATCH depends on the whole
# book; only the WATCHes decided from the name's own data are allow-listed by watch_kind.
def _watch(**extra):
    it = {"ticker": "AAA", "action": {"type": "WATCH"}}
    it.update(extra)
    return it


def test_a_plain_watch_is_book_level():
    assert sw.call_scope(_watch(), "review") == sw.BOOK


def test_the_negative_news_watch_is_name_level():
    assert sw.call_scope(_watch(watch_kind="news"), "review") == sw.NAME


def test_the_stop_proximity_watch_is_name_level():
    from stock_analyzer import stop_proximity as sp
    it = sp.awareness_item("AAA", 2.5, 97.5, "Trailing Stop", 5.0, 1.0, reason=sp.REASON_MEETS)
    assert it["watch_kind"] == sp.WATCH_KIND == "stop_proximity"
    assert sw.call_scope(it, "review") == sw.NAME


@pytest.mark.parametrize("extra", [
    {"watch_kind": "earnings"},                                      # not allow-listed
    {"report_window": "out"},                                        # earnings-week rule (weight)
    {"from_exposure": 30.0},                                         # macro exposure WATCH
    {"_u6_kind": "concentration"},
])
def test_book_level_watch_producers(extra):
    assert sw.call_scope(_watch(**extra), "review") == sw.BOOK


@pytest.mark.parametrize("wk", ["news", "stop_proximity"])
def test_an_allow_listed_watch_with_a_book_marker_is_still_book_level(wk):
    assert sw.call_scope(_watch(watch_kind=wk, from_exposure=30.0), "review") == sw.BOOK
    assert sw.call_scope(_watch(watch_kind=wk, _u6_kind="weak_large"), "review") == sw.BOOK
    it = _watch(watch_kind=wk)
    it["action"] = {"type": "WATCH", "covered_by": "AAA"}
    assert sw.call_scope(it, "review") == sw.BOOK


def test_the_concentration_subshare_watch_is_book_level():
    from stock_analyzer import concentration_trim as ct
    import inspect
    src = inspect.getsource(ct)
    assert '"WATCH"' in src          # the producer still builds a WATCH...
    assert 'watch_kind' not in src   # ...with no allow-listed discriminator, so it stays BOOK


@pytest.mark.parametrize("item, lane", [
    ({"kind": "stop_breach", "ticker": None}, "act"),
    ({"kind": "sell_signal", "ticker": "  "}, "act"),
    ({"ticker": None, "watch_kind": "news", "action": {"type": "WATCH"}}, "review"),
    ({"ticker": "", "action": {"type": "TIGHTEN_ONLY"}}, "review"),
])
def test_a_name_level_call_with_no_subject_is_book_level(item, lane):
    # Its subject can never be in `touched`, so it must not stand on its own scope.
    assert sw.call_scope(item, lane) == sw.BOOK


def test_macro_keep_needs_no_subject():
    assert sw.call_scope({"kind": "macro", "ticker": None}, "act") == sw.KEEP

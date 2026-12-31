"""GrowHeldNotNewNextDay (D-B reader) and its capture-time source, the `lane_call` / `email_call`
columns on the Enter Now rows (docs: c:/tmp/enter_now_build/spec.md, Opus lane B 2026-12-28).

The D-B diff ("is this Ready name NEW today?") used to read every enter_now row of the prior trading
day as "seen". A name Grow Today held (C5a) was captured but never emailed, so the next day it fell
into the unsized "Still Ready since yesterday" line instead of arriving as a sized NEW entry. The
diff now reads what the email CALLED (`email_call`, falling back to `lane_call`), plus a hard guard:
a name the morning email SIZED yesterday (a `scan:watchlist` allocation) is never new today.

This file reuses the engine harness of tests/test_watchlist_entries_headless.py
(`_run_watchlist_entries`, extended with `today`, `grow_lane`, `prior_allocs`, call logs).
"""
from datetime import date, timedelta

import pandas as pd
import pytest

from stock_analyzer import watchlist_lane, watchlist_lane_call
from tests.test_watchlist_entries_headless import (
    PRIOR_DAY, TODAY, _run_watchlist_entries, _today_signals_df, _wl_card,
)

pytestmark = pytest.mark.fast


def _prior_df(rows):
    """A prior-day recs frame. rows: (ticker, tag) or (ticker, tag, already_held); the cron writes the
    same tag to both columns."""
    out = []
    for r in rows:
        tk, tag = r[0], r[1]
        held = r[2] if len(r) > 2 else False
        out.append({"ticker": tk, "rec_type": "enter_now", "rec_date": PRIOR_DAY.isoformat(),
                    "already_held": held, "lane_call": tag, "email_call": tag})
    return pd.DataFrame(out)


def _grow(vetoes=None, **extra):
    """A readable Grow Today dict (every always-present VETO / PACING key a list) with `vetoes`
    {key: [tickers]} filled in."""
    g = {k: [] for k in watchlist_lane._ALWAYS_KEYS}
    g.update({"new_picks": [], "add_positions": [], "tone": "flat"})
    for key, tks in (vetoes or {}).items():
        g[key] = [{"ticker": t} for t in tks]
    g.update(extra)
    return g


def _tickers(items):
    return [c["ticker"] for c in items]


# ── T1: the bug (fails at HEAD on its assertion) ─────────────────────────────

@pytest.mark.parametrize("tag", ["grow_vetoed", "grow_abstained", "grow_day_held",
                                 "grow_unread", "unchecked"])
def test_T1_a_name_the_email_did_not_call_yesterday_is_new_today(tag):
    """Captured yesterday but never emailed (Grow held it, or a check couldn't run), clear today: it
    is a NEW sized entry, not "Still Ready since yesterday". HEAD gave entries [] / still_ready [NVDA]."""
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=_prior_df([("NVDA", tag)]),
                               prior_allocs={})
    assert _tickers(r["entries"]) == ["NVDA"]
    assert r["still_ready"] == []


# ── T10: a page row written first (09:35) must not hide the cron's call ──────

def _store_harness():
    """An in-memory `recommendations` table: ON CONFLICT DO NOTHING save, and the upgrade-only,
    column-scoped email_call UPDATE (spec 1b + amendment 2), written with literals so this test needs
    nothing from the new module to run."""
    store: dict = {}
    seen_values = {"buy", "held", "scanner_go", "protective", "sold_today"}
    upgrade_to = {"buy", "scanner_go"}

    def save(rows):
        for r in rows:
            row = dict(r)
            row["rec_date"] = str(r["rec_date"])[:10]
            store.setdefault((str(r["ticker"]).upper(), row["rec_date"], r["rec_type"]), row)
        return {"attempted": len(rows), "saved": len(rows), "error": None, "stripped": []}

    def update(rec_date, calls):
        n = 0
        for tk, val in calls.items():
            row = store.get((tk.upper(), str(rec_date)[:10], "enter_now"))
            if row is None:
                continue
            old = row.get("email_call")
            if old is None or (old not in seen_values and val in upgrade_to):
                row["email_call"] = val
                n += 1
        return {"updated": n, "error": None}

    return store, save, update


def _store_prior(store):
    """`load_recommendations_or_none` over the in-memory table: the rows dated `start_date`."""
    def prior(start_date, end_date):
        return pd.DataFrame([r for r in store.values() if r["rec_date"] == start_date.isoformat()])
    return prior


def test_T10_page_row_first_then_cron_capture_sets_email_call_and_next_day_reads_it():
    store, save, update = _store_harness()
    # 09:35: the Watchlist PAGE wrote NVDA first (lane_call NULL, email_call NULL: pre-A1 page).
    store[("NVDA", TODAY.isoformat(), "enter_now")] = {
        "ticker": "NVDA", "rec_date": TODAY.isoformat(), "rec_type": "enter_now",
        "already_held": False, "lane_call": None, "email_call": None}
    # 09:45: the cron scan. Grow Today firmly vetoes NVDA, so the email leaves it out.
    day1 = _run_watchlist_entries(
        watchlist=["NVDA"], prior_df=pd.DataFrame(), today=TODAY, prior_allocs={},
        grow_lane={"grow": _grow({"flat_day_held": ["NVDA"]}), "allocs": {}},
        save_side_effect=save, update_side_effect=update)
    assert _tickers(day1["entries"]) == ["NVDA"]            # the engine's own set is unfiltered (C5a is the cron's)
    assert store[("NVDA", TODAY.isoformat(), "enter_now")]["email_call"] == "grow_vetoed"
    # D+1: Grow is clear. The cron's call (grow_vetoed) is what the diff reads: NVDA is NEW.
    nxt = TODAY + timedelta(days=1)

    day2 = _run_watchlist_entries(
        watchlist=["NVDA"], prior_df=_store_prior(store), today=nxt, prior_allocs={},
        grow_lane={"grow": _grow(), "allocs": {}},
        save_side_effect=save, update_side_effect=update)
    assert _tickers(day2["entries"]) == ["NVDA"]
    assert day2["still_ready"] == []


def test_T10_a_page_only_row_with_a_page_tag_and_no_cron_capture_reads_not_called():
    """The page wrote `page_not_buy` and the cron never captured the name that day (email_call NULL):
    the cron never saw it, so the next day it is NEW, not Still Ready."""
    prior = pd.DataFrame([{"ticker": "NVDA", "rec_type": "enter_now", "rec_date": PRIOR_DAY.isoformat(),
                           "already_held": False, "lane_call": "page_not_buy", "email_call": None}])
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=prior, prior_allocs={})
    assert _tickers(r["entries"]) == ["NVDA"] and r["still_ready"] == []


def test_T10_a_page_buy_row_the_cron_never_updated_also_reads_not_called():
    """Named residual (amendment 6): after A1 ships, a page-first row whose email_call UPDATE failed
    reads not called; only the red lane (`email_call_update_error`) flags it."""
    prior = pd.DataFrame([{"ticker": "NVDA", "rec_type": "enter_now", "rec_date": PRIOR_DAY.isoformat(),
                           "already_held": False, "lane_call": "page_buy", "email_call": None}])
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=prior, prior_allocs={})
    assert _tickers(r["entries"]) == ["NVDA"]


# ── T2: seen (regression pins) ───────────────────────────────────────────────

@pytest.mark.parametrize("tag", ["held", "scanner_go", "protective", "sold_today", None,
                                 float("nan"), pd.NA, "nan", "zzz-unknown"])
def test_T2_seen_tags_stay_still_ready(tag):
    # `buy` is not in this list since CaptureBuyUnsizedSeen: it is seen only with an allocation (see below)
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=_prior_df([("NVDA", tag)]), prior_allocs={})
    assert r["entries"] == []
    assert _tickers(r["still_ready"]) == ["NVDA"]


def test_T2_a_frame_without_the_columns_is_legacy_seen():
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_allocs={},
                               prior_df=pd.DataFrame([{"ticker": "NVDA", "rec_type": "enter_now",
                                                       "rec_date": PRIOR_DAY.isoformat()}]))
    assert r["entries"] == [] and _tickers(r["still_ready"]) == ["NVDA"]


def test_T2_already_held_with_a_grow_vetoed_tag_is_seen():
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_allocs={},
                               prior_df=_prior_df([("NVDA", "grow_vetoed", True)]))
    assert r["entries"] == [] and _tickers(r["still_ready"]) == ["NVDA"]


# ── T3: the hard invariant (a sized name is never new) ───────────────────────

@pytest.mark.parametrize("tag", sorted(watchlist_lane_call.CLASSES))
@pytest.mark.parametrize("alloc", [
    {"source": "scan:watchlist"},
    {"source": "scan:watchlist", "released_at": "2026-09-09T15:00:00+00:00"},
    {"source": None},
])
def test_T3_a_prior_day_watchlist_allocation_means_never_new(tag, alloc):
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=_prior_df([("NVDA", tag)]),
                               prior_allocs={"NVDA": alloc})
    assert r["entries"] == []
    assert _tickers(r["still_ready"]) == ["NVDA"]


def test_T3_a_scan_morning_allocation_alone_leaves_the_name_new():
    """Scope pin, as at HEAD: a Grow pick sized yesterday that turns Watchlist-Ready today is new."""
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=pd.DataFrame(),
                               prior_allocs={"NVDA": {"source": "scan:morning"}})
    assert _tickers(r["entries"]) == ["NVDA"]


def test_T3_a_capture_save_failure_yesterday_does_not_resize_a_sized_name():
    """No enter_now row at all, but the allocation proves the email sized it (latent HEAD bug)."""
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=pd.DataFrame(),
                               prior_allocs={"NVDA": {"source": "scan:watchlist"}})
    assert r["entries"] == [] and _tickers(r["still_ready"]) == ["NVDA"]


# ── T4 / T18: the failure modes ──────────────────────────────────────────────

def _boom(day):
    raise RuntimeError("alloc read raised")


@pytest.mark.parametrize("allocs", [None, _boom])
def test_T4_an_allocations_failure_degrades_to_the_old_seen_set_not_suppress_all(allocs):
    r = _run_watchlist_entries(watchlist=["NVDA", "AMD"], prior_allocs=allocs,
                               prior_df=_prior_df([("NVDA", "grow_vetoed")]))
    assert _tickers(r["entries"]) == ["AMD"]                  # AMD was never captured: still new
    assert _tickers(r["still_ready"]) == ["NVDA"]             # HEAD's seen set
    assert r["entries_unchecked"] == []                       # NOT "prior_ready_list": Home keeps deciding
    assert r["prior_allocs_unread"] is True
    assert r["prior_not_called"] == []
    assert r["_save_mock"].called


def test_T18_the_degrade_reddens_the_lane_without_touching_the_run_state():
    from stock_analyzer import watchlist_lane, watchlist_lane_checks
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_allocs=None,
                               prior_df=_prior_df([("NVDA", "grow_vetoed")]))
    lines = watchlist_lane_checks.lane_failures(r, False)
    assert any("allocations unreadable" in ln for ln in lines)
    assert watchlist_lane.run_state(r, False) == "ok"


def test_T4_a_readable_allocations_map_is_not_flagged():
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_allocs={}, prior_df=pd.DataFrame())
    assert r["prior_allocs_unread"] is False and r["prior_not_called"] == []


def test_T4_the_recs_read_failing_still_suppresses_every_entry():
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=None)
    assert r["entries"] == [] and r["still_ready"] is None
    assert r["entries_unchecked"] == ["prior_ready_list"]
    assert r["prior_not_called"] is None
    assert any("prior-day enter_now lookup unavailable" in e for e in r["errors"])
    assert r["_save_mock"].called                                # the capture still ran


def test_T4_a_raising_recs_read_suppresses_every_entry():
    def raising(start_date, end_date):
        raise RuntimeError("recs read raised")
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=raising)
    assert r["entries"] == [] and r["still_ready"] is None
    assert any("prior enter_now lookup failed" in e for e in r["errors"])
    assert r["_save_mock"].called


def test_T4_prior_not_called_lists_the_names_with_their_tag():
    r = _run_watchlist_entries(watchlist=["NVDA", "AMD"], prior_allocs={"AMD": {"source": "scan:watchlist"}},
                               prior_df=_prior_df([("NVDA", "grow_vetoed"), ("AMD", "buy")]))
    assert r["prior_not_called"] == [{"ticker": "NVDA", "lane_call": "grow_vetoed"}]
    assert r["prior_unknown_calls"] == []


def test_T4_unknown_values_are_listed_for_the_log():
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_allocs={}, prior_df=_prior_df([("NVDA", "zzz")]))
    assert r["prior_unknown_calls"] == [{"ticker": "NVDA", "value": "zzz"}]


# ── T5 / T15: the time-context matrix ────────────────────────────────────────

def _prior_dates(today):
    recs, allocs = [], []
    _run_watchlist_entries(watchlist=["NVDA"], today=today, trading_day=None, prior_df=pd.DataFrame(),
                           prior_allocs={}, recs_log=recs, allocs_log=allocs)
    return recs, allocs


@pytest.mark.parametrize("today,prior", [
    (date(2026, 9, 14), date(2026, 9, 11)),     # Monday -> Friday
    (date(2026, 9, 8), date(2026, 9, 4)),       # Tuesday after Labor Day (Mon 09-07) -> Friday
    (date(2026, 9, 12), date(2026, 9, 11)),     # a Saturday --force -> Friday
    (date(2026, 11, 27), date(2026, 11, 25)),   # the half day after Thanksgiving -> Wednesday
    (date(2027, 3, 15), date(2027, 3, 12)),     # the first EDT trading day -> Friday
])
def test_T5_both_loaders_are_called_with_the_same_prior_trading_day(today, prior):
    recs, allocs = _prior_dates(today)
    assert recs == [(prior, prior)]
    assert set(allocs) == {prior}


def test_T5_the_same_day_second_run_never_reads_todays_own_allocation():
    """The EDT 10:45 run: today's own allocation for NVDA exists. D-B reads only the prior day, so NVDA
    (grow_vetoed yesterday) is still a NEW entry in the second run, and the loader got the prior date only."""
    today, prior = date(2027, 3, 15), date(2027, 3, 12)
    allocs = []

    def by_day(day):
        return {"NVDA": {"source": "scan:watchlist"}} if day == today else {}

    prior_df = pd.DataFrame([{"ticker": "NVDA", "rec_type": "enter_now", "rec_date": prior.isoformat(),
                              "already_held": False, "lane_call": "grow_vetoed",
                              "email_call": "grow_vetoed"}])
    r = _run_watchlist_entries(watchlist=["NVDA"], today=today, trading_day=None, prior_df=prior_df,
                               prior_allocs=by_day, allocs_log=allocs)
    assert _tickers(r["entries"]) == ["NVDA"]
    assert set(allocs) == {prior}


def test_T15_first_edt_day_both_slots_give_the_same_entries_and_the_second_only_upgrades_tags():
    """Mon 2027-03-15 (DST began Sun 03-14): the 09:45 and 10:45 runs diff against the same prior-day
    set; the second run's save is a no-op and its email_call UPDATE only upgrades."""
    today = date(2027, 3, 15)
    prior_df = pd.DataFrame([{"ticker": "NVDA", "rec_type": "enter_now", "rec_date": "2027-03-12",
                              "already_held": False, "lane_call": "grow_vetoed",
                              "email_call": "grow_vetoed"}])
    store, save, update = _store_harness()
    first = _run_watchlist_entries(
        watchlist=["NVDA"], today=today, trading_day=None, prior_df=prior_df, prior_allocs={},
        grow_lane={"grow": _grow({"flat_day_held": ["NVDA"]}), "allocs": {}},
        save_side_effect=save, update_side_effect=update)
    second = _run_watchlist_entries(
        watchlist=["NVDA"], today=today, trading_day=None, prior_df=prior_df, prior_allocs={},
        grow_lane={"grow": _grow(), "allocs": {}},
        save_side_effect=save, update_side_effect=update)
    assert _tickers(first["entries"]) == _tickers(second["entries"]) == ["NVDA"]
    row = store[("NVDA", "2027-03-15", "enter_now")]
    assert row["lane_call"] == "grow_vetoed"                # the first writer's grading tag stands
    assert row["email_call"] == "buy"                       # the cron's call, upgraded at 10:45


def test_T15_a_saturday_force_run_writes_no_rows_and_monday_diffs_against_friday(monkeypatch):
    from stock_analyzer import db
    calls = []

    class _C:
        def table(self, name):
            calls.append(name)
            return self

    monkeypatch.setattr(db, "_CLIENT", _C())
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    res = db.save_recommendations([{"ticker": "NVDA", "rec_date": date(2026, 9, 12),
                                    "rec_type": "enter_now", "lane_call": "buy", "email_call": "buy"}])
    assert res["attempted"] == 0 and calls == []
    recs, _ = _prior_dates(date(2026, 9, 14))
    assert recs == [(date(2026, 9, 11), date(2026, 9, 11))]


# ── T6: capture order and scope ──────────────────────────────────────────────

def _saved(result):
    return result["_save_mock"].call_args[0][0]


def test_T6_a_failed_prior_read_tags_todays_rows_unchecked_and_the_capture_still_runs():
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=None)
    assert [x["lane_call"] for x in _saved(r)] == ["unchecked"]
    assert [x["email_call"] for x in _saved(r)] == ["unchecked"]


def test_T6_a_failed_allocations_read_never_tags_todays_capture_unchecked():
    """Amendment 1: `unchecked` is the RECS read only; the allocations read degrades the diff instead."""
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=pd.DataFrame(), prior_allocs=None,
                               grow_lane={"grow": _grow(), "allocs": {}})
    assert [x["lane_call"] for x in _saved(r)] == ["buy"]


def test_T6_capture_scope_is_identical_with_and_without_vetoes():
    wl = ["AAPL", "NVDA", "AMD"]
    held = [{"Ticker": "AAPL", "Shares": 10, "Avg Cost ($)": 50.0}]
    plain = _run_watchlist_entries(watchlist=wl, held_rows=held, prior_df=pd.DataFrame())
    vetoed = _run_watchlist_entries(
        watchlist=wl, held_rows=held, prior_df=pd.DataFrame(),
        grow_lane={"grow": _grow({"flat_day_held": ["NVDA", "AMD"]}), "allocs": {}})
    assert [x["ticker"] for x in _saved(plain)] == [x["ticker"] for x in _saved(vetoed)]
    assert len(_saved(vetoed)) == 3
    assert _tickers(plain["entries"]) == _tickers(vetoed["entries"])      # the engine's set is unfiltered


def test_T6_entries_and_still_ready_partition_the_eligible_set():
    r = _run_watchlist_entries(
        watchlist=["A", "B", "C", "D"], prior_allocs={"A": {"source": "scan:watchlist"}},
        prior_df=_prior_df([("A", "buy"), ("B", "grow_vetoed"), ("C", "held")]))
    new, still = set(_tickers(r["entries"])), set(_tickers(r["still_ready"]))
    assert new == {"B", "D"} and still == {"A", "C"} and not (new & still)


def test_T6_readers_pinned_the_run_record_ready_set_does_not_move():
    from stock_analyzer import watchlist_lane
    r = _run_watchlist_entries(watchlist=["A", "B"], prior_allocs={"A": {"source": "scan:watchlist"}},
                               prior_df=_prior_df([("A", "buy"), ("B", "grow_vetoed")]))
    r.setdefault("trend_held", [])
    rec = watchlist_lane.build_run(r, False, day=TODAY, at_iso="2026-09-10T09:45:00-04:00")
    assert [x["ticker"] for x in rec["ready"]] == ["A", "B"]          # entries U still_ready, as at HEAD
    assert r["n_ready_new"] == 2


# ── capture tags through the engine ──────────────────────────────────────────

def _tags(result):
    return {x["ticker"]: x["lane_call"] for x in _saved(result)}


def test_the_engine_tags_every_eligibility_class():
    held = [{"Ticker": "HELD", "Shares": 10, "Avg Cost ($)": 50.0}]
    names = ["HELD", "GO", "PROT", "SOLD", "VETO", "ABST", "CLEAR"]
    sold = pd.DataFrame([{"ticker": "SOLD", "action": "SELL", "shares": 1, "price": 10.0,
                          "traded_at": f"{TODAY.isoformat()}T15:00:00+00:00"}])
    r = _run_watchlist_entries(
        watchlist=names, held_rows=held, scanner_go_tickers={"GO"},
        exit_signals_df=_today_signals_df(["PROT"], "EXIT"), trades_df=sold,
        prior_df=pd.DataFrame(), prior_allocs={},
        grow_lane={"grow": _grow({"flat_day_held": ["VETO"], "fit_unpriced_picks": ["ABST"]}),
                   "allocs": {}})
    assert _tags(r) == {"HELD": "held", "GO": "scanner_go", "PROT": "protective", "SOLD": "sold_today",
                        "VETO": "grow_vetoed", "ABST": "grow_abstained", "CLEAR": "buy"}
    assert {x["ticker"]: x["email_call"] for x in _saved(r)} == _tags(r)


def test_the_engine_tags_a_grow_day_hold_and_an_unread_grow():
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=pd.DataFrame(), prior_allocs={},
                               grow_lane={"grow": _grow(entry_hold={"reason": "tone"}), "allocs": {}})
    assert _tags(r) == {"NVDA": "grow_day_held"}
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=pd.DataFrame(), prior_allocs={})
    assert _tags(r) == {"NVDA": "grow_unread"}                       # no grow_lane: unread, never NULL
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=pd.DataFrame(), prior_allocs={},
                               grow_lane={"grow": None, "allocs": {}})
    assert _tags(r) == {"NVDA": "grow_unread"}


def test_a_failed_read_makes_a_clear_name_unchecked_and_a_vetoed_name_stay_vetoed():
    g = {"grow": _grow({"flat_day_held": ["VETO"]}), "allocs": {}}
    r = _run_watchlist_entries(watchlist=["VETO", "CLEAR"], prior_df=pd.DataFrame(), prior_allocs={},
                               exit_signals_df=None, grow_lane=g)
    assert _tags(r) == {"VETO": "grow_vetoed", "CLEAR": "unchecked"}


def test_engine_tag_parity_with_the_cron_email_filter():
    from stock_analyzer import morning_email, watchlist_lane
    for g in (_grow(), _grow({"flat_day_held": ["NVDA"]}), _grow({"sector_unknown_picks": ["NVDA"]}),
              _grow(entry_hold={"reason": "x"}), _grow(tone="bear"), None):
        r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=pd.DataFrame(), prior_allocs={},
                                   grow_lane={"grow": g, "allocs": {}})
        kept, _ = morning_email.leave_out_grow_held(r["entries"], watchlist_lane.email_gate(g))
        assert (_tags(r)["NVDA"] == "buy") == bool(kept), g


def test_the_engine_updates_the_email_call_of_every_captured_ticker():
    r = _run_watchlist_entries(
        watchlist=["VETO", "CLEAR"], prior_df=pd.DataFrame(), prior_allocs={},
        grow_lane={"grow": _grow({"flat_day_held": ["VETO"]}), "allocs": {}})
    r["_update_mock"].assert_called_once()
    day, calls = r["_update_mock"].call_args[0]
    assert day == TODAY and calls == {"VETO": "grow_vetoed", "CLEAR": "buy"}
    assert r["email_call_update_error"] is None and r["lane_call_stripped"] is False


def test_payload_keys_report_a_stripped_save_and_a_failed_update():
    r = _run_watchlist_entries(
        watchlist=["NVDA"], prior_df=pd.DataFrame(), prior_allocs={},
        save_side_effect=lambda rows: {"attempted": 1, "saved": 1, "error": None,
                                       "stripped": ["email_call", "lane_call"]},
        update_side_effect=lambda d, c: {"updated": 0, "error": "column missing"})
    assert r["lane_call_stripped"] is True
    assert r["email_call_update_error"] == "column missing"
    from stock_analyzer import watchlist_lane_checks
    lines = watchlist_lane_checks.lane_failures(r, False)
    assert any("lane_call column stripped" in ln for ln in lines)
    assert any("email_call update failed" in ln for ln in lines)


def test_an_unrelated_stripped_column_does_not_flag_lane_call():
    r = _run_watchlist_entries(
        watchlist=["NVDA"], prior_df=pd.DataFrame(), prior_allocs={},
        save_side_effect=lambda rows: {"attempted": 1, "saved": 1, "error": None,
                                       "stripped": ["t_score"]})
    assert r["lane_call_stripped"] is False


def test_a_raising_update_is_reported_not_raised():
    def boom(d, c):
        raise RuntimeError("update raised")
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=pd.DataFrame(), prior_allocs={},
                               update_side_effect=boom)
    assert "update raised" in r["email_call_update_error"]
    assert _tickers(r["entries"]) == ["NVDA"]


def test_no_qualifying_names_means_no_save_and_no_update():
    r = _run_watchlist_entries(watchlist=["NVDA"], cards={"NVDA": _wl_card("NVDA", action="NEAR_ENTRY")},
                               prior_df=pd.DataFrame(), prior_allocs={})
    assert not r["_save_mock"].called and not r["_update_mock"].called


# ── T11 - T14, T16, T17, T20 ─────────────────────────────────────────────────

def test_T11_an_entry_shown_unsized_on_a_leverage_day_is_new_next_day():
    """Tagged `buy`, no allocation (the budget withheld every size): the email did NOT call it a buy, so
    when the hold lifts it arrives as a sized NEW entry. This pin FLIPPED on purpose (CaptureBuyUnsizedSeen,
    2026-12-29): it used to read seen and fell onto the unsized Still Ready line."""
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=_prior_df([("NVDA", "buy")]), prior_allocs={})
    assert _tickers(r["entries"]) == ["NVDA"] and r["still_ready"] == []
    assert r["prior_not_called"] == [{"ticker": "NVDA", "lane_call": "buy", "why": "no size"}]


def test_T12_veto_flip_flop_new_on_the_clear_days_and_still_on_the_next_veto_day():
    store, save, update = _store_harness()
    days = [date(2026, 9, 8), date(2026, 9, 9), date(2026, 9, 10), date(2026, 9, 11)]
    veto = [True, False, True, False]
    seen = []

    def sized_on_the_clear_day(day):        # day 2 (09-09) was a clear day: the email sized NVDA then
        return {"NVDA": {"source": "scan:watchlist"}} if day == days[1] else {}

    for d, v in zip(days, veto):
        r = _run_watchlist_entries(
            watchlist=["NVDA"], today=d, prior_df=_store_prior(store), prior_allocs=sized_on_the_clear_day,
            grow_lane={"grow": _grow({"flat_day_held": ["NVDA"]} if v else None), "allocs": {}},
            save_side_effect=save, update_side_effect=update)
        seen.append(("new" if r["entries"] else "still" if r["still_ready"] else "none"))
    # day 1 has no yesterday; days 2 and 4 follow a vetoed day (new); day 3 follows a `buy` (still)
    assert seen == ["new", "new", "still", "new"]


def test_T13_unchecked_chain_a_name_sized_on_d_minus_2_and_unchecked_on_d_minus_1_is_new_on_d():
    d2 = PRIOR_DAY - timedelta(days=1)

    def by_day(day):
        return {"NVDA": {"source": "scan:watchlist"}} if day == d2 else {}

    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=_prior_df([("NVDA", "unchecked")]),
                               prior_allocs=by_day)
    assert _tickers(r["entries"]) == ["NVDA"]


def test_T14_a_buy_dated_d_minus_1_and_logged_before_the_scan_is_held_and_excluded():
    r = _run_watchlist_entries(
        watchlist=["NVDA"], held_rows=[{"Ticker": "NVDA", "Shares": 5, "Avg Cost ($)": 100.0}],
        prior_df=_prior_df([("NVDA", "grow_vetoed")]), prior_allocs={})
    assert r["entries"] == [] and r["still_ready"] == []
    assert _tags(r) == {"NVDA": "held"}


def test_T14_a_buy_dated_d_minus_1_but_logged_after_the_scan_is_new_and_sized():
    """Named residual (risk 2): not yet in the holdings at 09:45, so the name is a new entry."""
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=_prior_df([("NVDA", "grow_vetoed")]),
                               prior_allocs={})
    assert _tickers(r["entries"]) == ["NVDA"]


def test_T14_a_sell_dated_d_minus_1_and_logged_on_d_before_the_scan_stays_seen():
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_allocs={},
                               prior_df=_prior_df([("NVDA", "held", True)]))
    assert r["entries"] == [] and _tickers(r["still_ready"]) == ["NVDA"]


def test_T14_a_sell_on_d_before_the_scan_is_sold_today():
    sold = pd.DataFrame([{"ticker": "NVDA", "action": "SELL", "shares": 1, "price": 10.0,
                          "traded_at": f"{TODAY.isoformat()}T13:00:00+00:00"}])
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=pd.DataFrame(), prior_allocs={},
                               trades_df=sold)
    assert r["entries"] == [] and r["still_ready"] == []
    assert _tags(r) == {"NVDA": "sold_today"}


def test_T16_an_after_close_run_leaves_the_first_writers_row_and_only_upgrades_email_call():
    store, save, update = _store_harness()
    _run_watchlist_entries(watchlist=["NVDA"], prior_df=pd.DataFrame(), prior_allocs={},
                           grow_lane={"grow": _grow({"flat_day_held": ["NVDA"]}), "allocs": {}},
                           save_side_effect=save, update_side_effect=update)
    after = _run_watchlist_entries(watchlist=["NVDA"], prior_df=pd.DataFrame(), prior_allocs={},
                                   grow_lane={"grow": _grow(), "allocs": {}},
                                   save_side_effect=save, update_side_effect=update)
    row = store[("NVDA", TODAY.isoformat(), "enter_now")]
    assert row["lane_call"] == "grow_vetoed"                  # the capture was a no-op
    assert row["email_call"] == "buy"                         # upgrade-only (named residual)
    day, calls = after["_update_mock"].call_args[0]
    assert day == TODAY and calls == {"NVDA": "buy"}


def test_T17_lower_case_and_padded_tickers_match_between_rows_and_allocations():
    prior = pd.DataFrame([{"ticker": " nvda ", "rec_type": "enter_now", "rec_date": PRIOR_DAY.isoformat(),
                           "already_held": False, "lane_call": " Grow_Vetoed ",
                           "email_call": " Grow_Vetoed "}])
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=prior, prior_allocs={})
    assert _tickers(r["entries"]) == ["NVDA"]
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=prior,
                               prior_allocs={" nvda": {"source": "scan:watchlist"}})
    assert r["entries"] == [] and _tickers(r["still_ready"]) == ["NVDA"]


def test_T20_a_released_name_tagged_buy_is_covered_by_the_guard():
    r = _run_watchlist_entries(
        watchlist=["NVDA"], prior_df=_prior_df([("NVDA", "buy")]),
        prior_allocs={"NVDA": {"source": "scan:watchlist", "released_at": "2026-09-09T15:00:00+00:00"}})
    assert r["entries"] == [] and _tickers(r["still_ready"]) == ["NVDA"]


# ── CaptureBuyUnsizedSeen (2026-12-29): a `buy` tag is called only when the day's allocations sized it ─────

def _day_aware_allocs(prior, *, sized=True, source="scan:watchlist"):
    """The allocation read for ONE day: NVDA sized that day when `sized`, nothing any other day (so a read of
    the wrong day, e.g. the calendar D-1 or today, would not find it)."""
    def by_day(day):
        return {"NVDA": {"source": source}} if (sized and day == prior) else {}
    return by_day


@pytest.mark.parametrize("today,prior", [
    (date(2026, 9, 14), date(2026, 9, 11)),    # D = Friday, D+1 = Monday
    (date(2026, 9, 8), date(2026, 9, 4)),      # D = the Friday before Labor Day, D+1 = Tuesday
    (date(2026, 9, 10), date(2026, 9, 9)),     # a plain Wed -> Thu
])
def test_CBUS_a_buy_captured_with_no_allocation_on_d_is_a_sized_new_entry_on_d_plus_1(today, prior):
    r = _run_watchlist_entries(watchlist=["NVDA"], today=today, trading_day=None,
                               prior_df=_prior_df([("NVDA", "buy")]),
                               prior_allocs=_day_aware_allocs(prior, sized=False))
    assert _tickers(r["entries"]) == ["NVDA"] and r["still_ready"] == []
    assert r["prior_not_called"] == [{"ticker": "NVDA", "lane_call": "buy", "why": "no size"}]
    assert r["prior_allocs_unread"] is False


@pytest.mark.parametrize("source", ["scan:watchlist", "scan:morning", "intraday"])
@pytest.mark.parametrize("today,prior", [
    (date(2026, 9, 14), date(2026, 9, 11)),
    (date(2026, 9, 8), date(2026, 9, 4)),
    (date(2026, 9, 10), date(2026, 9, 9)),
])
def test_CBUS_a_buy_captured_with_an_allocation_on_d_stays_still_ready_on_d_plus_1(today, prior, source):
    r = _run_watchlist_entries(watchlist=["NVDA"], today=today, trading_day=None,
                               prior_df=_prior_df([("NVDA", "buy")]),
                               prior_allocs=_day_aware_allocs(prior, source=source))
    assert r["entries"] == [] and _tickers(r["still_ready"]) == ["NVDA"]
    assert r["prior_not_called"] == []


def test_CBUS_an_allocation_on_another_day_does_not_make_the_buy_seen():
    """The sized name's allocation is D's, not D-2's and not today's: a stray one leaves the name new."""
    stray = date(2026, 9, 10)

    def by_day(day):
        return {"NVDA": {"source": "scan:watchlist"}} if day == stray else {}

    r = _run_watchlist_entries(watchlist=["NVDA"], today=date(2026, 9, 14), trading_day=None,
                               prior_df=_prior_df([("NVDA", "buy")]), prior_allocs=by_day)
    assert _tickers(r["entries"]) == ["NVDA"]


def test_CBUS_a_name_that_is_not_called_and_not_new_today_is_not_listed_on_the_d_b_line(monkeypatch):
    """Today's Ready set decides what the line names: a no-size buy that is no longer Ready is silent."""
    import cron_runner
    lines = []
    monkeypatch.setattr(cron_runner, "_log", lines.append)
    new = _run_watchlist_entries(watchlist=["NVDA"], prior_df=_prior_df([("NVDA", "buy")]), prior_allocs={})
    cron_runner._log_watchlist_d_b(new)
    assert lines == ["watchlist D-B: new today because yesterday's email did not call them: "
                     "NVDA (buy, no size)"]
    lines.clear()
    cron_runner._log_watchlist_d_b({**new, "entries": []})
    assert lines == []


def _run_days(days, *, sized_when_new):
    """Run the lane over consecutive trading `days` for a name that is Ready and clear every day, with an
    in-memory recommendations table. The allocations are day-aware and built the way the cron builds them:
    a name is allocated on a day only when it is in that day's `entries` (the cron sizes only the pick and
    the new entries, never Still Ready names), and only when `sized_when_new` (False = a leverage hold that
    withholds every size). Returns the per-day verdicts and the per-day lane_call tags."""
    store, save, update = _store_harness()
    allocs: dict = {}
    verdicts, tags = [], []
    for d in days:
        r = _run_watchlist_entries(
            watchlist=["NVDA"], today=d, prior_df=_store_prior(store),
            prior_allocs=lambda day: dict(allocs.get(day, {})),
            grow_lane={"grow": _grow(), "allocs": {}}, save_side_effect=save, update_side_effect=update)
        verdicts.append("new" if r["entries"] else "still" if r["still_ready"] else "none")
        tags.append(store[("NVDA", d.isoformat(), "enter_now")]["lane_call"])
        if r["entries"] and sized_when_new:
            allocs[d] = {"NVDA": {"source": "scan:watchlist"}}
    return verdicts, tags


_FOUR_DAYS = [date(2026, 9, 8), date(2026, 9, 9), date(2026, 9, 10), date(2026, 9, 11)]


def test_CBUS_a_name_ready_every_day_is_sized_once_then_stays_still_ready():
    """The reviewer's blocking case: allocations exist only on the days the name is in `entries`, so a
    `buy` tag written on a Still Ready day has no allocation. Without the `still_ready` tag the name flipped
    new, still, new, still (re-sized every other day)."""
    verdicts, tags = _run_days(_FOUR_DAYS, sized_when_new=True)
    assert verdicts == ["new", "still", "still", "still"]
    assert tags == ["buy", "still_ready", "still_ready", "still_ready"]


def test_CBUS_a_leverage_hold_that_withholds_every_size_keeps_the_name_new_each_day():
    """Allocations always empty (no size was ever recorded): the name is announced as a new entry every day
    the hold lasts, and each day's capture is tagged `buy` (it is never in `prior_tickers`)."""
    verdicts, tags = _run_days(_FOUR_DAYS, sized_when_new=False)
    assert verdicts == ["new", "new", "new", "new"]
    assert tags == ["buy", "buy", "buy", "buy"]


def test_CBUS_the_hold_lifting_sizes_the_name_once_and_then_it_is_still_ready():
    store, save, update = _store_harness()
    allocs: dict = {}
    out = []
    for i, d in enumerate(_FOUR_DAYS):
        r = _run_watchlist_entries(
            watchlist=["NVDA"], today=d, prior_df=_store_prior(store),
            prior_allocs=lambda day: dict(allocs.get(day, {})), grow_lane={"grow": _grow(), "allocs": {}},
            save_side_effect=save, update_side_effect=update)
        out.append("new" if r["entries"] else "still")
        if r["entries"] and i >= 1:                     # the hold lifts on day 2: day 1 had no size
            allocs[d] = {"NVDA": {"source": "scan:watchlist"}}
    assert out == ["new", "new", "still", "still"]


def test_CBUS_the_engine_tags_a_still_ready_name_still_ready_and_a_new_entry_buy():
    r = _run_watchlist_entries(
        watchlist=["OLD", "NEW"], prior_allocs={"OLD": {"source": "scan:watchlist"}},
        prior_df=_prior_df([("OLD", "buy")]), grow_lane={"grow": _grow(), "allocs": {}})
    assert _tags(r) == {"OLD": "still_ready", "NEW": "buy"}
    assert _tickers(r["entries"]) == ["NEW"] and _tickers(r["still_ready"]) == ["OLD"]
    saved = {x["ticker"]: (x["lane_call"], x["email_call"]) for x in _saved(r)}
    assert saved == {"OLD": ("still_ready", "still_ready"), "NEW": ("buy", "buy")}
    day, calls = r["_update_mock"].call_args[0]
    assert calls == {"OLD": "still_ready", "NEW": "buy"}


def test_CBUS_entries_and_still_ready_still_partition_the_eligible_set_with_the_new_tag():
    r = _run_watchlist_entries(
        # A's prior `buy` row reads seen ONLY because A has a prior allocation (a `buy` alone is not seen)
        watchlist=["A", "B", "C", "D"], prior_allocs={"A": {"source": "scan:watchlist"}},
        prior_df=_prior_df([("A", "buy"), ("B", "grow_vetoed"), ("C", "still_ready")]),
        grow_lane={"grow": _grow(), "allocs": {}})
    new, still = set(_tickers(r["entries"])), set(_tickers(r["still_ready"]))
    assert new == {"B", "D"} and still == {"A", "C"} and not (new & still)
    assert _tags(r) == {"A": "still_ready", "B": "buy", "C": "still_ready", "D": "buy"}


def test_CBUS_a_failed_prior_read_tags_unchecked_not_still_ready():
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=None)
    assert _tags(r) == {"NVDA": "unchecked"}


def test_CBUS_a_degraded_allocations_read_tags_a_seen_name_still_ready():
    """prior_tickers is every prior enter_now name when the allocations read failed: those names are Still
    Ready today, so they carry the Still Ready tag (and read seen tomorrow with no allocation)."""
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_allocs=None,
                               prior_df=_prior_df([("NVDA", "buy")]), grow_lane={"grow": _grow(), "allocs": {}})
    assert _tags(r) == {"NVDA": "still_ready"}


def test_CBUS_the_d_b_log_line_is_unaffected_by_still_ready_rows(monkeypatch):
    import cron_runner
    lines = []
    monkeypatch.setattr(cron_runner, "_log", lines.append)
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_allocs={},
                               prior_df=_prior_df([("NVDA", "still_ready")]))
    assert r["entries"] == [] and r["prior_not_called"] == []
    cron_runner._log_watchlist_d_b(r)
    assert lines == []


# ── T9: the cron, two days ───────────────────────────────────────────────────

def test_T9_day_two_the_name_arrives_new_and_the_cron_logs_the_d_b_line(monkeypatch):
    """Day 1: Grow vetoes X, the email's C5a filter leaves it out. Day 2: Grow is clear, prior_df carries
    X tagged grow_vetoed: X is a NEW entry (the cron sizes and allocates it) and the cron logs the
    D-B line naming it; the Still Ready line does not."""
    import cron_runner
    from stock_analyzer import morning_email, watchlist_lane
    store, save, update = _store_harness()
    veto = _grow({"flat_day_held": ["XYZ"]})
    d1 = _run_watchlist_entries(
        watchlist=["XYZ"], today=date(2026, 9, 9), prior_df=_store_prior(store), prior_allocs={},
        grow_lane={"grow": veto, "allocs": {}}, save_side_effect=save, update_side_effect=update)
    kept, left = morning_email.leave_out_grow_held(d1["entries"], watchlist_lane.email_gate(veto))
    assert kept == [] and left == ["XYZ"]
    assert d1["prior_not_called"] == []                          # day 1: no D-B line
    d2 = _run_watchlist_entries(
        watchlist=["XYZ"], today=date(2026, 9, 10), prior_df=_store_prior(store), prior_allocs={},
        grow_lane={"grow": _grow(), "allocs": {}}, save_side_effect=save, update_side_effect=update)
    kept2, _ = morning_email.leave_out_grow_held(d2["entries"], watchlist_lane.email_gate(_grow()))
    assert _tickers(kept2) == ["XYZ"] and d2["still_ready"] == []
    lines = []
    monkeypatch.setattr(cron_runner, "_log", lines.append)
    cron_runner._log_watchlist_d_b(d2)
    assert lines == ["watchlist D-B: new today because yesterday's email did not call them: "
                     "XYZ (grow_vetoed)"]
    lines.clear()
    cron_runner._log_watchlist_d_b(d1)
    cron_runner._log_watchlist_d_b(None)
    cron_runner._log_watchlist_d_b({"prior_not_called": None})
    assert lines == []


# ── harness pins ─────────────────────────────────────────────────────────────

def test_existing_d_b_pins_are_the_old_rule_for_untagged_rows():
    """tests/test_watchlist_entries_headless.py :348 / :362 / :387 stay green because a row with no tag
    is legacy-seen, a failed recs read still suppresses, and an unreadable allocations map degrades."""
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_df=pd.DataFrame([
        {"ticker": "NVDA", "rec_type": "enter_now", "rec_date": PRIOR_DAY.isoformat()}]),
        prior_allocs=None)
    assert r["entries"] == []
    assert r["prior_allocs_unread"] is True


# ── fix round 1: F3 (untagged capture is flagged) and F5 (unusable prior frame suppresses) ──────────

def test_F3_a_failing_tagger_flags_the_payload_and_rows_still_tag_grow_unread(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("tagger exploded")
    monkeypatch.setattr(watchlist_lane_call, "capture_lane_call", boom)
    r = _run_watchlist_entries(watchlist=["NVDA", "AMD"], prior_allocs={})
    assert r["lane_call_untagged"] is True
    rows = r["_save_mock"].call_args[0][0]
    assert {x["ticker"] for x in rows} == {"NVDA", "AMD"}
    assert all(x["lane_call"] == "grow_unread" and x["email_call"] == "grow_unread" for x in rows)
    assert r["errors"] == [] and r["entries_unchecked"] == []        # not an error, not an unchecked read
    from stock_analyzer import watchlist_lane_checks
    lines = watchlist_lane_checks.lane_failures(r, False)
    assert any(ln.startswith("watchlist_lane_call_untagged -- ") for ln in lines)
    assert watchlist_lane.run_state(r, False) == "ok"


def test_F3_a_working_tagger_leaves_the_flag_false_and_adds_no_line():
    from stock_analyzer import watchlist_lane_checks
    r = _run_watchlist_entries(watchlist=["NVDA"], prior_allocs={})
    assert r["lane_call_untagged"] is False
    assert not any("untagged" in ln for ln in watchlist_lane_checks.lane_failures(r, False))


@pytest.mark.parametrize("frame", [pd.DataFrame([{"ticker": "NVDA"}]),
                                   pd.DataFrame([{"rec_type": "enter_now"}]),
                                   "junk"])
def test_F5_an_unusable_prior_frame_suppresses_every_entry(frame):
    r = _run_watchlist_entries(watchlist=["NVDA", "AMD"], prior_df=frame, prior_allocs={})
    assert r["entries"] == [] and r["still_ready"] is None
    assert r["entries_unchecked"] == ["prior_ready_list"]
    assert r["prior_not_called"] is None
    assert any("prior-day enter_now rows unreadable" in e and "suppressing all entries" in e
               for e in r["errors"])
    assert r["_save_mock"].called                       # today's capture still runs

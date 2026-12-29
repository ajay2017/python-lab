"""EnterNowCapturesGrowVetoed (B1 + B2): the `lane_call` / `email_call` tags on the Enter Now rows, the
module that owns their vocabulary, the DB write path, and the grading readers that consume them.
Spec: c:/tmp/enter_now_build/spec.md (Opus lane B, 2026-12-28; amendments win).

A buy is graded by what Grow Today did at capture: a firm Grow veto or a Grow day hold is "Bought while
held" (even with no gate-ledger row); an abstention, an unread Grow, or an unchecked day is shown apart,
never graded (coverage); the LATEST enter_now capture on or before the buy's ET day decides (E6).
"""
import ast
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from stock_analyzer import db
from stock_analyzer import entry_call_action as eca
from stock_analyzer import gate_held_buys as ghb
from stock_analyzer import monthly_entry_calls as mec
from stock_analyzer import recommendations_history as rh
from stock_analyzer import self_track_record as stv
from stock_analyzer import watchlist_lane
from stock_analyzer import watchlist_lane_call as wlc
from stock_analyzer import watchlist_lane_checks
from stock_analyzer.constants import (
    BEHAVIORAL_MIN_SAMPLE_N,
    SELF_TRACK_MATCH_LOOKBACK_DAYS,
    SELF_TRACK_RELIABLE_LOG_START,
)

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
LB = SELF_TRACK_MATCH_LOOKBACK_DAYS


def _grow(vetoes=None, **extra):
    g = {k: [] for k in watchlist_lane._ALWAYS_KEYS}
    g.update({"new_picks": [], "add_positions": [], "tone": "flat"})
    for key, tks in (vetoes or {}).items():
        g[key] = [{"ticker": t} for t in tks]
    g.update(extra)
    return g


def _cap(ticker="NVDA", grow=None, **kw):
    """capture_lane_call over a healthy engine: nothing held / Go / protective / sold, all reads ok."""
    grow = _grow() if grow is None else grow
    args = dict(held=set(), scanner_go=set(), protective_ok=True, protective=set(), sold_ok=True,
                sold=set(), prior_ok=True, gate=watchlist_lane.email_gate(grow), grow=grow)
    args.update(kw)
    return wlc.capture_lane_call(ticker, **args)


# ══ the vocabulary: two projections per value ════════════════════════════════

def test_every_value_has_both_classes():
    for v, (d, g) in wlc.CLASSES.items():
        assert d in (wlc.DB_SEEN, wlc.DB_NOT_CALLED, wlc.DB_PAGE), v
        assert g in (wlc.GRADE_CALL, wlc.GRADE_NOT_CALL, wlc.GRADE_HELD, wlc.GRADE_COVERAGE), v
    assert set(wlc.CLASSES) == {
        "buy", "still_ready", "scanner_go", "held", "protective", "sold_today", "grow_day_held", "grow_vetoed",
        "grow_abstained", "grow_unread", "unchecked", "page_buy", "page_not_buy", "page_no_decision"}


def test_held_protective_sold_today_are_seen_but_not_calls():
    for v in ("held", "protective", "sold_today"):
        assert wlc.db_class(v) == wlc.DB_SEEN
        assert wlc.grade_class(v) == wlc.GRADE_NOT_CALL


def test_scanner_go_and_buy_are_seen_and_calls():
    for v in ("buy", "scanner_go"):
        assert (wlc.db_class(v), wlc.grade_class(v)) == (wlc.DB_SEEN, wlc.GRADE_CALL)


def test_still_ready_is_seen_and_a_call_but_not_an_upgrade_target():
    """CaptureBuyUnsizedSeen fix round: a name already Ready yesterday is tagged `still_ready` (never sized
    today, so the no-size rule must not apply to it). It is NOT an upgrade target: a name vetoed at 09:45 and
    Still Ready-clear at 10:45 was carried by no email, so it stays not called."""
    assert wlc.STILL_READY == "still_ready"
    assert (wlc.db_class("still_ready"), wlc.grade_class("still_ready")) == (wlc.DB_SEEN, wlc.GRADE_CALL)
    assert "still_ready" in wlc.CRON_VALUES and "still_ready" in wlc.SEEN_VALUES
    assert "still_ready" not in wlc.PAGE_VALUES and "still_ready" not in wlc.NOT_CALLED_VALUES
    assert "still_ready" not in wlc.UPGRADE_TARGET_VALUES
    assert wlc.email_call_for(" Still_Ready ") == "still_ready"


def test_the_two_axes_for_every_grow_value():
    assert [wlc.grade_class(v) for v in ("grow_day_held", "grow_vetoed")] == ["held", "held"]
    assert [wlc.grade_class(v) for v in ("grow_abstained", "grow_unread", "unchecked")] == ["coverage"] * 3
    assert all(wlc.db_class(v) == wlc.DB_NOT_CALLED
               for v in ("grow_day_held", "grow_vetoed", "grow_abstained", "grow_unread", "unchecked"))


def test_page_values_are_a_third_db_class_and_never_cron_values():
    assert wlc.PAGE_VALUES == {"page_buy", "page_not_buy", "page_no_decision"}
    assert wlc.PAGE_VALUES.isdisjoint(wlc.CRON_VALUES)
    assert [wlc.grade_class(v) for v in ("page_buy", "page_not_buy", "page_no_decision")] == [
        "call", "not_call", "coverage"]


def test_unknown_value_has_no_class():
    assert wlc.db_class("zzz") is None and wlc.grade_class("zzz") is None
    assert wlc.db_class(None) is None


def test_upgrade_targets_are_only_seen_calls():
    assert wlc.UPGRADE_TARGET_VALUES == {"buy", "scanner_go"}


def test_every_veto_key_is_classified_firm_or_abstain():
    assert set(wlc.GROW_ABSTAIN_KEYS) <= set(watchlist_lane.VETO_KEYS)
    firm = [k for k in watchlist_lane.VETO_KEYS if k not in wlc.GROW_ABSTAIN_KEYS]
    assert firm and set(firm) | set(wlc.GROW_ABSTAIN_KEYS) == set(watchlist_lane.VETO_KEYS)


def test_the_module_does_not_come_back_through_watchlist_lane():
    assert "watchlist_lane_call" not in (ROOT / "stock_analyzer" / "watchlist_lane.py").read_text(
        encoding="utf-8")


# ══ normalization ════════════════════════════════════════════════════════════

@pytest.mark.parametrize("raw,want", [
    (None, None), (float("nan"), None), (pd.NA, None), (3, None), ("", None), ("   ", None),
    (" Grow_Vetoed ", "grow_vetoed"), ("BUY", "buy"),
    ("nan", "nan"), ("None", "none"),          # the text is not a tag: it stays a (unknown) literal
])
def test_normalize_tag(raw, want):
    assert wlc.normalize_tag(raw) == want


def test_nan_text_and_none_text_read_as_unknown_not_blank():
    assert wlc.db_class("nan") is None and wlc.grade_class("none") is None


# ══ capture_lane_call: precedence ════════════════════════════════════════════

def test_a_plain_clear_name_is_buy():
    assert _cap() == "buy"


def test_precedence_chain_first_match_wins():
    grow = _grow({"flat_day_held": ["NVDA"]})
    everything = dict(held={"NVDA"}, scanner_go={"NVDA"}, protective={"NVDA"}, sold={"NVDA"})
    assert _cap(grow=grow, **everything) == "held"
    assert _cap(grow=grow, **{**everything, "held": set()}) == "scanner_go"
    assert _cap(grow=grow, **{**everything, "held": set(), "scanner_go": set()}) == "protective"
    assert _cap(grow=grow, **{**everything, "held": set(), "scanner_go": set(),
                              "protective": set()}) == "sold_today"
    assert _cap(grow=grow) == "grow_vetoed"


def test_protective_and_sold_need_their_read_to_have_worked():
    assert _cap(protective={"NVDA"}, protective_ok=False) == "unchecked"
    assert _cap(sold={"NVDA"}, sold_ok=False) == "unchecked"


def test_a_failed_read_makes_a_clear_name_unchecked_but_not_a_held_or_go_name():
    assert _cap(prior_ok=False) == "unchecked"
    assert _cap(protective_ok=False) == "unchecked"
    assert _cap(sold_ok=False) == "unchecked"
    assert _cap(prior_ok=False, held={"NVDA"}) == "held"
    assert _cap(prior_ok=False, scanner_go={"NVDA"}) == "scanner_go"


def test_a_grow_veto_outranks_unchecked():
    """A firm Grow veto on a day a read failed is still a Grow hold for grading (E1)."""
    grow = _grow({"flat_day_held": ["NVDA"]})
    assert _cap(grow=grow, prior_ok=False) == "grow_vetoed"
    assert _cap(grow=_grow({"sector_unknown_picks": ["NVDA"]}), prior_ok=False) == "grow_abstained"
    held_day = _grow(entry_hold={"reason": "tone not read"})
    assert _cap(grow=held_day, prior_ok=False) == "grow_day_held"


def test_gate_states():
    assert _cap(grow=_grow(entry_hold={"reason": "x"})) == "grow_day_held"
    assert _cap(grow=_grow(tone="bear")) == "grow_day_held"
    assert _cap(grow=_grow({"flat_day_held": ["AMD"]})) == "buy"          # ok, not vetoed
    unread = _grow()
    del unread["earnings_waiting"]                                         # an always-present list missing
    assert _cap(grow=unread) == "grow_unread"
    assert _cap(grow=None, gate=watchlist_lane.email_gate(None)) == "grow_unread"


def test_grow_unread_comes_after_unchecked():
    assert _cap(grow=None, gate=watchlist_lane.email_gate(None), prior_ok=False) == "unchecked"


def test_a_malformed_gate_is_unread_and_never_raises():
    for bad in (None, "x", 3, {}, {"state": "ok", "vetoes": 5}, {"state": "mystery"}):
        assert _cap(gate=bad) == "grow_unread"
    assert wlc.capture_lane_call(object(), held=object(), scanner_go=None, protective_ok=True,
                                 protective=None, sold_ok=True, sold=None, prior_ok=True,
                                 gate=None, grow=None) == "grow_unread"


def test_ticker_and_collections_are_case_and_space_insensitive():
    assert _cap(ticker=" nvda ", held={"NVDA"}) == "held"
    assert _cap(ticker="NVDA", held=[" nvda"]) == "held"
    assert _cap(ticker="NVDA", grow=_grow({"flat_day_held": [" nvda "]})) == "grow_vetoed"


@pytest.mark.parametrize("key", list(watchlist_lane.VETO_KEYS))
def test_every_veto_key_parity_with_grow_vetoes_and_its_class(key):
    """A ticker in a VETO list is in `grow_vetoes` (so the email leaves it out) and gets its class:
    an abstention key -> grow_abstained, every other -> grow_vetoed (amendment 10)."""
    grow = _grow({key: ["NVDA"]})
    if key in watchlist_lane._GROUP_VETO_KEYS:
        grow["group_cap"] = {"state": "ok"}
        for gk in watchlist_lane._GROUP_VETO_KEYS:
            grow.setdefault(gk, [])
    assert "NVDA" in watchlist_lane.grow_vetoes(grow)
    want = "grow_abstained" if key in wlc.GROW_ABSTAIN_KEYS else "grow_vetoed"
    assert _cap(grow=grow) == want


def test_an_unlisted_group_key_is_just_skipped_like_grow_vetoes_does():
    grow = _grow()                                  # no group keys, no group_cap marker
    assert watchlist_lane.grow_vetoes(grow) == set()
    assert _cap(grow=grow) == "buy"


def test_firm_beats_abstention_when_both_list_the_name():
    grow = _grow({"sector_unknown_picks": ["NVDA"], "earnings_waiting": ["NVDA"]})
    assert _cap(grow=grow) == "grow_vetoed"


def test_engine_tag_equals_the_cron_email_filter_on_the_same_grow():
    """Parity with `morning_email.leave_out_grow_held`: `buy` exactly when the email keeps the name."""
    from stock_analyzer import morning_email
    fixtures = [
        _grow(), _grow({"flat_day_held": ["NVDA"]}), _grow({"fit_unpriced_picks": ["NVDA"]}),
        _grow({"flat_day_held": ["AMD"]}), _grow(entry_hold={"reason": "x"}), _grow(tone="bear"),
        None,
    ]
    for g in fixtures:
        gate = watchlist_lane.email_gate(g)
        kept, _left = morning_email.leave_out_grow_held([{"ticker": "NVDA"}], gate)
        tag = wlc.capture_lane_call("NVDA", held=set(), scanner_go=set(), protective_ok=True,
                                    protective=set(), sold_ok=True, sold=set(), prior_ok=True,
                                    gate=gate, grow=g)
        assert (tag == "buy") == bool(kept), (g, tag)


def test_email_call_for_is_the_same_value_and_never_null():
    for v in wlc.CRON_VALUES:
        assert wlc.email_call_for(v) == v
    assert wlc.email_call_for(None) == "grow_unread"
    assert wlc.email_call_for(" BUY ") == "buy"


def test_d_b_log_line():
    assert wlc.d_b_log_line([], []) is None
    assert wlc.d_b_log_line(None, None) is None
    line = wlc.d_b_log_line([{"ticker": "X", "lane_call": "grow_vetoed"},
                             {"ticker": "Y", "lane_call": "unchecked"}], [])
    assert line == ("watchlist D-B: new today because yesterday's email did not call them: "
                    "X (grow_vetoed), Y (unchecked)")
    assert "unknown call values read as seen: Z (zzz)" in wlc.d_b_log_line(
        [], [{"ticker": "Z", "value": "zzz"}])


def test_d_b_log_line_lists_only_names_that_are_new_today():
    """F2: a name yesterday's email did not call but that is NOT Ready/new today is not "new today"."""
    nc = [{"ticker": "X", "lane_call": "grow_vetoed"}, {"ticker": "Y", "lane_call": "unchecked"}]
    # absent from today_new -> not printed; present -> printed (case-insensitive)
    assert wlc.d_b_log_line(nc, [], today_new=["x"]) == (
        "watchlist D-B: new today because yesterday's email did not call them: X (grow_vetoed)")
    assert wlc.d_b_log_line(nc, [], today_new=set()) is None
    assert wlc.d_b_log_line(nc, [], today_new=[]) is None
    # None keeps the unfiltered output (back-compat)
    assert wlc.d_b_log_line(nc, [], today_new=None) == wlc.d_b_log_line(nc, [])
    # the unknown-tag part is not filtered
    assert wlc.d_b_log_line(nc, [{"ticker": "Z", "value": "zzz"}], today_new=[]) == (
        "unknown call values read as seen: Z (zzz)")


def test_cron_d_b_line_passes_the_runs_new_entries_as_today_new(monkeypatch):
    import cron_runner
    lines = []
    monkeypatch.setattr(cron_runner, "_log", lines.append)
    payload = {"prior_not_called": [{"ticker": "X", "lane_call": "grow_vetoed"},
                                    {"ticker": "Y", "lane_call": "grow_vetoed"}],
               "prior_unknown_calls": [], "entries": [{"ticker": "x"}]}
    cron_runner._log_watchlist_d_b(payload)
    assert lines == ["watchlist D-B: new today because yesterday's email did not call them: "
                     "X (grow_vetoed)"]
    lines.clear()
    cron_runner._log_watchlist_d_b({**payload, "entries": []})     # nothing new today -> no line
    assert lines == []


# ══ prior_called ═════════════════════════════════════════════════════════════

def _df(rows):
    return pd.DataFrame([{"rec_type": "enter_now", "already_held": False, **r} for r in rows])


def _pc(rows, allocs=None, **kw):
    return wlc.prior_called(_df(rows), {} if allocs is None else allocs, **kw)


def test_prior_called_none_when_the_recs_read_failed():
    assert wlc.prior_called(None, {}) is None
    assert wlc.prior_called(None, None) is None


@pytest.mark.parametrize("tag", ["buy", "scanner_go", "held", "protective", "sold_today"])
def test_seen_tags_are_seen(tag):
    # `buy` is seen only with an allocation since CaptureBuyUnsizedSeen (flipped on purpose, 2026-12-29)
    allocs = {"NVDA": {"source": "scan:watchlist"}} if tag == "buy" else {}
    r = _pc([{"ticker": "NVDA", "email_call": tag, "lane_call": tag}], allocs=allocs)
    assert r["tickers"] == {"NVDA"} and r["not_called"] == []


@pytest.mark.parametrize("tag", ["grow_day_held", "grow_vetoed", "grow_abstained", "grow_unread",
                                 "unchecked"])
def test_not_called_tags_are_not_seen(tag):
    r = _pc([{"ticker": "NVDA", "email_call": tag, "lane_call": tag}])
    assert r["tickers"] == set()
    assert r["not_called"] == [{"ticker": "NVDA", "lane_call": tag}]


@pytest.mark.parametrize("blank", [None, float("nan"), pd.NA, "", "  "])
def test_a_legacy_row_is_seen(blank):
    r = _pc([{"ticker": "NVDA", "email_call": blank, "lane_call": blank}])
    assert r["tickers"] == {"NVDA"} and r["unknown"] == []


def test_a_frame_without_the_columns_is_legacy_and_seen():
    df = pd.DataFrame([{"ticker": "NVDA", "rec_type": "enter_now"}])
    assert wlc.prior_called(df, {})["tickers"] == {"NVDA"}


def test_unknown_values_are_seen_and_listed():
    for v in ("zzz", "nan", "none"):
        r = _pc([{"ticker": "NVDA", "email_call": v, "lane_call": v}])
        assert r["tickers"] == {"NVDA"}
        assert r["unknown"] == [{"ticker": "NVDA", "value": v}]


def test_tags_are_normalized_before_lookup():
    r = _pc([{"ticker": " nvda ", "email_call": " Grow_Vetoed ", "lane_call": "GROW_VETOED"}])
    assert r["tickers"] == set()
    assert r["not_called"] == [{"ticker": "NVDA", "lane_call": "grow_vetoed"}]


def test_already_held_is_seen_whatever_the_tag():
    for held in (True, 1, float("nan"), "true"):
        r = _pc([{"ticker": "NVDA", "email_call": "grow_vetoed", "lane_call": "grow_vetoed",
                  "already_held": held}])
        assert r["tickers"] == {"NVDA"}, held


def test_a_page_only_row_reads_not_called_and_other_lane_values_read_seen():
    """Amendment 6: email_call blank + a PAGE lane_call -> the cron never saw the name: not called.
    email_call blank + any other lane_call -> seen (unknown)."""
    for page in sorted(wlc.PAGE_VALUES):
        r = _pc([{"ticker": "NVDA", "email_call": None, "lane_call": page}])
        assert r["tickers"] == set()
        assert r["not_called"] == [{"ticker": "NVDA", "lane_call": page}]
    r = _pc([{"ticker": "NVDA", "email_call": None, "lane_call": "grow_vetoed"}])
    assert r["tickers"] == {"NVDA"} and r["unknown"] == [{"ticker": "NVDA", "value": "grow_vetoed"}]
    r = _pc([{"ticker": "NVDA", "email_call": None, "lane_call": "weird"}])
    assert r["tickers"] == {"NVDA"}


def test_the_crons_email_call_wins_over_a_page_lane_call():
    # (a `buy` is seen only with an allocation since CaptureBuyUnsizedSeen: flipped on purpose, 2026-12-29)
    r = _pc([{"ticker": "NVDA", "email_call": "buy", "lane_call": "page_not_buy"}],
            allocs={"NVDA": {"source": "scan:morning"}})
    assert r["tickers"] == {"NVDA"}
    r = _pc([{"ticker": "NVDA", "email_call": "grow_vetoed", "lane_call": "page_buy"}])
    assert r["tickers"] == set()


def test_an_unusable_prior_frame_is_a_failed_read_not_nothing_seen():
    """F5: a NON-EMPTY frame lacking rec_type or ticker, or a non-frame, is a read that failed (None:
    the caller suppresses every entry, as at HEAD where it raised KeyError). An EMPTY frame (the
    column-less one a clean empty read returns) stays "nothing seen"."""
    assert wlc.prior_called(pd.DataFrame([{"ticker": "NVDA"}]), {}) is None            # no rec_type
    assert wlc.prior_called(pd.DataFrame([{"rec_type": "enter_now"}]), {}) is None      # no ticker
    assert wlc.prior_called("junk", {}) is None
    assert wlc.prior_called(["NVDA"], {"NVDA": {"source": "scan:watchlist"}}) is None
    r = wlc.prior_called(pd.DataFrame(), {})
    assert r is not None and r["tickers"] == set() and r["not_called"] == []


def test_only_enter_now_rows_count():
    df = pd.DataFrame([{"ticker": "NVDA", "rec_type": "new_pick", "email_call": "grow_vetoed",
                        "lane_call": "grow_vetoed", "already_held": False}])
    r = wlc.prior_called(df, {})
    assert r["tickers"] == set() and r["not_called"] == []


@pytest.mark.parametrize("tag", sorted(wlc.CLASSES))
@pytest.mark.parametrize("alloc", [
    {"source": "scan:watchlist", "released_at": None},
    {"source": "scan:watchlist", "released_at": "2026-09-09T15:00:00+00:00"},
    {"source": None},
    {"source": "  "},
])
def test_allocation_guard_every_tag(tag, alloc):
    """The hard invariant: a name the morning email SIZED yesterday is never new today."""
    r = _pc([{"ticker": "NVDA", "email_call": tag, "lane_call": tag}], allocs={"NVDA": alloc})
    assert "NVDA" in r["tickers"]
    assert r["not_called"] == []


def test_allocation_guard_with_no_enter_now_row_at_all():
    """A D-1 capture-save failure: the sized name has an allocation but no row."""
    r = wlc.prior_called(pd.DataFrame(), {"NVDA": {"source": "scan:watchlist"}})
    assert r["tickers"] == {"NVDA"}


def test_other_allocation_sources_are_not_unioned():
    r = _pc([], allocs={"NVDA": {"source": "scan:morning"}, "AMD": {"source": "intraday"}})
    assert r["tickers"] == set()


def test_allocation_keys_are_normalized_like_row_tickers():
    r = _pc([{"ticker": "nvda", "email_call": "grow_vetoed", "lane_call": "grow_vetoed"}],
            allocs={" NVDA ": {"source": "scan:watchlist"}})
    assert r["tickers"] == {"NVDA"}


def test_allocations_unread_degrades_to_every_enter_now_name_seen():
    rows = [{"ticker": "NVDA", "email_call": "grow_vetoed", "lane_call": "grow_vetoed"},
            {"ticker": "AMD", "email_call": "unchecked", "lane_call": "unchecked"}]
    for allocs, kw in ((None, {}), ({}, {"allocs_ok": False}), ("junk", {})):
        r = wlc.prior_called(_df(rows), allocs, **kw)
        assert r == {"tickers": {"NVDA", "AMD"}, "not_called": [], "unknown": [], "degraded": True}


def test_a_readable_empty_allocations_map_is_not_degraded():
    assert _pc([{"ticker": "NVDA", "email_call": "buy", "lane_call": "buy"}])["degraded"] is False


# ── CaptureBuyUnsizedSeen (2026-12-29): a `buy` tag counts as called only when that day's allocations
# sized the name. The capture tags a name `buy` before the budget runs, so a name shown without a size
# (leverage hold, day budget used up, budget unreadable, sizing failed) was not called.

_BUY = {"email_call": "buy", "lane_call": "buy"}


@pytest.mark.parametrize("alloc", [
    {"source": "scan:watchlist", "released_at": None},
    {"source": "scan:watchlist", "released_at": "2026-09-09T15:00:00+00:00"},
    {"source": "scan:morning"},
    {"source": "intraday"},
    {"source": None},
])
def test_a_buy_row_with_an_allocation_under_any_source_is_seen(alloc):
    r = _pc([{"ticker": "NVDA", **_BUY}], allocs={"NVDA": alloc})
    assert r["tickers"] == {"NVDA"} and r["not_called"] == [] and r["degraded"] is False


def test_a_buy_row_with_no_allocation_is_not_called_with_why_no_size():
    r = _pc([{"ticker": "NVDA", **_BUY}], allocs={"AMD": {"source": "scan:morning"}})
    assert r["tickers"] == set()
    assert r["not_called"] == [{"ticker": "NVDA", "lane_call": "buy", "why": "no size"}]


def test_an_empty_allocations_map_makes_every_buy_row_not_called():
    r = _pc([{"ticker": "NVDA", **_BUY}, {"ticker": "AMD", **_BUY}], allocs={})
    assert r["tickers"] == set() and r["degraded"] is False
    assert r["not_called"] == [{"ticker": "AMD", "lane_call": "buy", "why": "no size"},
                               {"ticker": "NVDA", "lane_call": "buy", "why": "no size"}]


@pytest.mark.parametrize("tag", ["scanner_go", "held", "protective", "sold_today"])
def test_the_other_seen_tags_stay_seen_with_no_allocation(tag):
    r = _pc([{"ticker": "NVDA", "email_call": tag, "lane_call": tag}], allocs={})
    assert r["tickers"] == {"NVDA"} and r["not_called"] == []


def test_other_not_called_entries_carry_no_why_key():
    r = _pc([{"ticker": "NVDA", "email_call": "grow_vetoed", "lane_call": "grow_vetoed"}], allocs={})
    assert r["not_called"] == [{"ticker": "NVDA", "lane_call": "grow_vetoed"}]


def test_a_buy_row_that_is_already_held_is_seen_with_no_allocation():
    r = _pc([{"ticker": "NVDA", **_BUY, "already_held": True}], allocs={})
    assert r["tickers"] == {"NVDA"} and r["not_called"] == []


def test_an_untagged_legacy_row_is_still_seen_with_no_allocation():
    r = _pc([{"ticker": "NVDA", "email_call": None, "lane_call": None}], allocs={})
    assert r["tickers"] == {"NVDA"} and r["not_called"] == []


def test_a_buy_row_on_an_unread_allocations_map_is_seen_degraded():
    for allocs, kw in ((None, {}), ({}, {"allocs_ok": False}), ("junk", {})):
        r = wlc.prior_called(_df([{"ticker": "NVDA", **_BUY}]), allocs, **kw)
        assert r == {"tickers": {"NVDA"}, "not_called": [], "unknown": [], "degraded": True}


def test_the_buy_allocation_match_normalizes_case_and_space_like_the_guard():
    r = _pc([{"ticker": " nvda ", **_BUY}], allocs={"NVDA": {"source": "scan:morning"}})
    assert r["tickers"] == {"NVDA"} and r["not_called"] == []
    r = _pc([{"ticker": "NVDA", **_BUY}], allocs={" nvda ": {"source": "intraday"}})
    assert r["tickers"] == {"NVDA"} and r["not_called"] == []


def test_a_name_with_a_buy_row_and_a_watchlist_allocation_stays_seen_via_the_guard():
    # a malformed allocation value (not a dict) still counts as a present key: the name was sized
    r = _pc([{"ticker": "NVDA", **_BUY}], allocs={"NVDA": None})
    assert r["tickers"] == {"NVDA"} and r["not_called"] == []


def test_d_b_log_line_marks_a_no_size_buy():
    nc = [{"ticker": "X", "lane_call": "buy", "why": "no size"},
          {"ticker": "Y", "lane_call": "grow_vetoed"}]
    assert wlc.d_b_log_line(nc, []) == (
        "watchlist D-B: new today because yesterday's email did not call them: "
        "X (buy, no size), Y (grow_vetoed)")
    assert wlc.d_b_log_line(nc, [], today_new=["x"]) == (
        "watchlist D-B: new today because yesterday's email did not call them: X (buy, no size)")
    assert wlc.d_b_log_line(nc, [], today_new=["z"]) is None


def test_a_still_ready_row_reads_seen_with_no_allocation_and_with_any():
    for allocs in ({}, {"NVDA": {"source": "scan:morning"}}, {"AMD": {"source": "scan:morning"}}):
        r = _pc([{"ticker": "NVDA", "email_call": "still_ready", "lane_call": "still_ready"}], allocs=allocs)
        assert r["tickers"] == {"NVDA"} and r["not_called"] == [] and r["unknown"] == []


def test_a_still_ready_row_on_an_unread_allocations_map_is_seen_degraded():
    r = wlc.prior_called(_df([{"ticker": "NVDA", "email_call": "still_ready", "lane_call": "still_ready"}]),
                         None)
    assert r["tickers"] == {"NVDA"} and r["degraded"] is True


# ── capture_lane_call(prior_seen=...) ──

def test_a_clear_name_already_seen_yesterday_is_still_ready_and_a_new_one_is_buy():
    assert _cap(prior_seen={"NVDA"}) == "still_ready"
    assert _cap(prior_seen={"AMD"}) == "buy"
    assert _cap(prior_seen=set()) == "buy"
    assert _cap(prior_seen=None) == "buy"                       # unknown: leave the tag as it was
    assert _cap() == "buy"                                      # keyword omitted
    assert _cap(ticker=" nvda ", prior_seen={"NVDA"}) == "still_ready"   # the ticker is normalized
    assert _cap(prior_seen=[" nvda"]) == "still_ready"          # any collection of tickers, normalized


def test_every_earlier_match_still_wins_over_still_ready():
    seen = {"NVDA"}
    assert _cap(held={"NVDA"}, prior_seen=seen) == "held"
    assert _cap(scanner_go={"NVDA"}, prior_seen=seen) == "scanner_go"
    assert _cap(protective={"NVDA"}, prior_seen=seen) == "protective"
    assert _cap(sold={"NVDA"}, prior_seen=seen) == "sold_today"
    assert _cap(protective_ok=False, prior_seen=seen) == "unchecked"
    assert _cap(prior_ok=False, prior_seen=seen) == "unchecked"
    assert _cap(grow=None, gate=watchlist_lane.email_gate(None), prior_seen=seen) == "grow_unread"


def test_a_grow_hold_still_wins_over_still_ready():
    seen = {"NVDA"}
    assert _cap(grow=_grow({"flat_day_held": ["NVDA"]}), prior_seen=seen) == "grow_vetoed"
    assert _cap(grow=_grow({"sector_unknown_picks": ["NVDA"]}), prior_seen=seen) == "grow_abstained"
    assert _cap(grow=_grow(entry_hold={"reason": "x"}), prior_seen=seen) == "grow_day_held"


def test_the_update_never_upgrades_a_not_called_value_to_still_ready(live_db):
    rows = [_row("NVDA", "grow_vetoed"), _row("AMD", "unchecked"), _row("MSFT"), _row("AAPL", "buy")]
    res = _upd(rows, {"NVDA": "still_ready", "AMD": "still_ready", "MSFT": "still_ready",
                      "AAPL": "still_ready"})
    assert {r["ticker"]: r["email_call"] for r in rows} == {
        "NVDA": "grow_vetoed", "AMD": "unchecked", "MSFT": "still_ready", "AAPL": "buy"}   # only a NULL fills
    assert res == {"updated": 1, "error": None}


def test_a_still_ready_row_grades_as_a_call_like_buy():
    from stock_analyzer import entry_call_action as eca
    assert eca.entry_call_grade({"email_call": "still_ready", "lane_call": "still_ready"}) == "call"
    assert eca.entry_call_grade({"email_call": "still_ready"}) == eca.entry_call_grade({"email_call": "buy"})
    assert eca.not_entry_call_reason({"email_call": "still_ready", "lane_call": "still_ready"}) is None


# ══ build_enter_now_rows ═════════════════════════════════════════════════════

def _cards():
    return [{"ticker": "NVDA", "action": "ENTER_NOW", "price": 100.0, "score": 70.0},
            {"ticker": "AMD", "action": "ENTER_NOW", "price": 50.0, "score": 66.0},
            {"ticker": "XYZ", "action": "NEAR_ENTRY", "price": 5.0, "score": 60.0}]


def test_rows_without_lane_calls_carry_no_new_keys_and_are_byte_identical():
    a = rh.build_enter_now_rows(_cards(), set(), date(2026, 9, 10), {})
    b = rh.build_enter_now_rows(_cards(), set(), date(2026, 9, 10), {}, lane_calls=None)
    assert a == b
    assert all("lane_call" not in r and "email_call" not in r for r in a)


def test_rows_with_lane_calls_carry_both_columns():
    rows = rh.build_enter_now_rows(_cards(), set(), date(2026, 9, 10), {},
                                   lane_calls={"NVDA": "grow_vetoed", "AMD": "buy"})
    by = {r["ticker"]: r for r in rows}
    assert (by["NVDA"]["lane_call"], by["NVDA"]["email_call"]) == ("grow_vetoed", "grow_vetoed")
    assert (by["AMD"]["lane_call"], by["AMD"]["email_call"]) == ("buy", "buy")


def test_a_ticker_missing_from_lane_calls_is_grow_unread_never_null():
    rows = rh.build_enter_now_rows(_cards(), set(), date(2026, 9, 10), {}, lane_calls={"NVDA": "buy"})
    by = {r["ticker"]: r for r in rows}
    assert by["AMD"]["lane_call"] == by["AMD"]["email_call"] == "grow_unread"
    assert len(rows) == 2                                        # scope unchanged


def test_lane_calls_keys_are_upper_case_matched():
    rows = rh.build_enter_now_rows([{"ticker": "nvda", "action": "ENTER_NOW", "price": 1.0}],
                                   set(), date(2026, 9, 10), {}, lane_calls={"NVDA": "buy"})
    assert rows[0]["lane_call"] == "buy"


# ══ db: save_recommendations ═════════════════════════════════════════════════

class _FakeUpsert:
    def __init__(self, client):
        self._c = client

    def upsert(self, rows, on_conflict=None, ignore_duplicates=None):
        self._c.calls.append([dict(r) for r in rows])
        return self

    def execute(self):
        n = len(self._c.calls)
        err = self._c.errors.get(n)
        if err is not None:
            raise err
        return None


class _FakeClient:
    def __init__(self, errors=None):
        self.calls = []
        self.errors = errors or {}

    def table(self, name):
        return _FakeUpsert(self)


def _rec_row(ticker="NVDA", **extra):
    r = {"ticker": ticker, "rec_date": "2026-09-10", "rec_type": "enter_now", "price_at_surface": 100.0,
         "composite_score": 70, "sector": "Tech", "t_score": 60, "bq_score": 55, "val_score": 50,
         "s_score": 50, "avg_sent": 0.1, "already_held": False}
    r.update(extra)
    return r


def _pgrst204(col):
    return Exception("{'message': \"Could not find the '%s' column of 'recommendations' in the "
                     "schema cache\", 'code': 'PGRST204', 'hint': None, 'details': None}" % col)


@pytest.fixture
def fake_db(monkeypatch):
    holder = {}

    def install(client):
        holder["c"] = client
        monkeypatch.setattr(db, "_CLIENT", client)
        monkeypatch.setattr(db, "has_db", lambda: True)
        monkeypatch.setattr(db, "is_readonly", lambda: False)
        return client

    yield install


def test_save_sends_lane_call_batch_uniformly(fake_db):
    c = fake_db(_FakeClient())
    res = db.save_recommendations([_rec_row("NVDA", lane_call="grow_vetoed", email_call="grow_vetoed"),
                                   _rec_row("AMD")])
    assert res["error"] is None and res["stripped"] == []
    sent = c.calls[0]
    assert all("lane_call" in r and "email_call" in r for r in sent)
    by = {r["ticker"]: r for r in sent}
    assert by["NVDA"]["lane_call"] == "grow_vetoed" and by["AMD"]["lane_call"] is None


def test_the_early_returns_also_carry_an_empty_stripped_list(fake_db):
    """F6: a caller reading res["stripped"] never needs a .get on the all-dropped / nothing-to-send paths."""
    fake_db(_FakeClient())
    all_unusable = db.save_recommendations([_rec_row("", lane_call="buy", email_call="buy")])   # no ticker
    assert all_unusable["attempted"] == 0 and all_unusable["stripped"] == []
    saturday = db.save_recommendations([_rec_row("NVDA", rec_date="2026-09-12")])
    assert saturday["attempted"] == 0 and saturday["stripped"] == []


def test_save_without_any_lane_call_sends_no_such_keys(fake_db):
    c = fake_db(_FakeClient())
    res = db.save_recommendations([_rec_row("NVDA")])
    assert all("lane_call" not in r and "email_call" not in r for r in c.calls[0])
    assert res["stripped"] == []


def test_a_pgrst204_naming_lane_call_strips_only_that_generation(fake_db):
    c = fake_db(_FakeClient(errors={1: _pgrst204("lane_call")}))
    res = db.save_recommendations([_rec_row("NVDA", lane_call="buy", email_call="buy")])
    assert res["saved"] == 1 and res["error"] is None
    assert sorted(res["stripped"]) == ["email_call", "lane_call"]
    retry = c.calls[1][0]
    assert "lane_call" not in retry and "email_call" not in retry
    # the other, working generations survived
    assert "already_held" in retry and "t_score" in retry and "weights_version" in retry


def test_an_email_call_only_pgrst204_strips_the_whole_generation(fake_db):
    c = fake_db(_FakeClient(errors={1: _pgrst204("email_call")}))
    res = db.save_recommendations([_rec_row("NVDA", lane_call="buy", email_call="buy")])
    assert sorted(res["stripped"]) == ["email_call", "lane_call"]
    assert "lane_call" not in c.calls[-1][0] and "already_held" in c.calls[-1][0]


def test_an_unrelated_strip_does_not_report_lane_call(fake_db):
    c = fake_db(_FakeClient(errors={1: _pgrst204("bq_score")}))
    res = db.save_recommendations([_rec_row("NVDA", lane_call="buy", email_call="buy")])
    assert "lane_call" not in res["stripped"] and "bq_score" in res["stripped"]
    assert "lane_call" in c.calls[-1][0]


def test_lane_call_generation_is_at_the_front_and_optional():
    src = (ROOT / "stock_analyzer" / "db.py").read_text(encoding="utf-8")
    assert '_LANE_CALL_COLS = frozenset(("lane_call", "email_call"))' in src
    assert "_COL_GENERATIONS = (_LANE_CALL_COLS, _HOLD_COLS" in src
    assert "_OPTIONAL_COLS  = (_LANE_CALL_COLS | _HOLD_COLS" in src


def test_the_ddl_is_documented_in_the_db_header():
    src = (ROOT / "stock_analyzer" / "db.py").read_text(encoding="utf-8")
    assert "ALTER TABLE public.recommendations ADD COLUMN IF NOT EXISTS lane_call text;" in src
    assert "ALTER TABLE public.recommendations ADD COLUMN IF NOT EXISTS email_call text;" in src


def test_no_reader_selects_lane_call_explicitly():
    """The loaders read `select("*")`, so a missing column can never null a read (and so suppress
    every email entry through the D-B diff). Text scan, not an AST walk: app.py is far too large to parse."""
    import re
    pat = re.compile(r"""\.select\(\s*["'][^"']*(lane_call|email_call)""")
    for path in list((ROOT / "stock_analyzer").glob("*.py")) + [ROOT / "app.py", ROOT / "cron_runner.py"]:
        assert not pat.search(path.read_text(encoding="utf-8")), path


# ══ db: update_enter_now_email_call ══════════════════════════════════════════

class _FakeTable:
    """An in-memory `recommendations` table with the PostgREST filters the UPDATE uses."""

    def __init__(self, rows, error=None):
        self.rows = rows
        self.error = error
        self.log = []

    def table(self, name):
        assert name == "recommendations"
        return self

    def update(self, vals):
        return _Q(self, vals)


class _Q:
    def __init__(self, t, vals):
        self.t, self.vals, self.f = t, vals, []
        t.log.append(vals)

    def eq(self, c, v):
        self.f.append(lambda r: r.get(c) == v)
        return self

    def in_(self, c, vs):
        vs = list(vs)
        self.f.append(lambda r: r.get(c) in vs)
        return self

    def is_(self, c, v):
        assert v == "null"
        self.f.append(lambda r: r.get(c) is None)
        return self

    def execute(self):
        if self.t.error is not None:
            raise self.t.error
        hit = [r for r in self.t.rows if all(f(r) for f in self.f)]
        for r in hit:
            r.update(self.vals)
        return SimpleNamespace(data=[dict(r) for r in hit])


def _row(tk, email_call=None, rec_date="2026-09-10", rec_type="enter_now", lane_call=None):
    return {"ticker": tk, "rec_date": rec_date, "rec_type": rec_type, "email_call": email_call,
            "lane_call": lane_call}


def _upd(rows, calls, rec_date=date(2026, 9, 10), monkeypatch=None, error=None):
    t = _FakeTable(rows, error=error)
    db._CLIENT = t
    try:
        return db.update_enter_now_email_call(rec_date, calls)
    finally:
        db._CLIENT = None


@pytest.fixture(autouse=False)
def live_db(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: False)


def test_update_sets_a_null_email_call(live_db):
    rows = [_row("NVDA"), _row("AMD")]
    res = _upd(rows, {"NVDA": "grow_vetoed", "AMD": "buy"})
    assert res == {"updated": 2, "error": None}
    assert {r["ticker"]: r["email_call"] for r in rows} == {"NVDA": "grow_vetoed", "AMD": "buy"}


def test_update_touches_only_email_call_of_enter_now_rows_of_that_day(live_db):
    rows = [_row("NVDA"), _row("NVDA", rec_date="2026-09-09"), _row("NVDA", rec_type="new_pick"),
            _row("ZZZ")]
    t = _FakeTable(rows)
    db._CLIENT = t
    try:
        db.update_enter_now_email_call(date(2026, 9, 10), {"NVDA": "buy"})
    finally:
        db._CLIENT = None
    assert [r["email_call"] for r in rows] == ["buy", None, None, None]
    assert all(set(v) == {"email_call"} for v in t.log)           # column-scoped
    assert all(r["lane_call"] is None for r in rows)              # lane_call never touched


def test_update_never_downgrades(live_db):
    rows = [_row("NVDA", "buy"), _row("AMD", "scanner_go"), _row("MSFT", "held")]
    res = _upd(rows, {"NVDA": "grow_vetoed", "AMD": "unchecked", "MSFT": "buy"})
    assert res["updated"] == 0
    assert [r["email_call"] for r in rows] == ["buy", "scanner_go", "held"]


def test_update_upgrades_a_not_called_value_to_a_call_only(live_db):
    rows = [_row("NVDA", "grow_vetoed"), _row("AMD", "unchecked"), _row("MSFT", "grow_unread")]
    res = _upd(rows, {"NVDA": "buy", "AMD": "scanner_go", "MSFT": "buy"})
    assert res["updated"] == 3
    assert [r["email_call"] for r in rows] == ["buy", "scanner_go", "buy"]


def test_update_never_upgrades_a_not_called_value_to_held_protective_or_sold(live_db):
    """Amendment 2: 09:45 grow_vetoed, the owner buys at 10:10, the 10:45 run tags `held`: email_call
    stays grow_vetoed (the owner's later buy must not look like an email call)."""
    for later in ("held", "protective", "sold_today"):
        rows = [_row("NVDA", "grow_vetoed")]
        res = _upd(rows, {"NVDA": later})
        assert res["updated"] == 0 and rows[0]["email_call"] == "grow_vetoed", later


def test_buy_never_becomes_grow_vetoed_and_grow_vetoed_becomes_buy_at_the_1045_run(live_db):
    rows = [_row("NVDA", "buy"), _row("AMD", "grow_vetoed")]
    _upd(rows, {"NVDA": "grow_vetoed", "AMD": "buy"})
    assert [r["email_call"] for r in rows] == ["buy", "buy"]


def test_update_tickers_are_upper_cased_and_values_normalized(live_db):
    rows = [_row("NVDA")]
    res = _upd(rows, {" nvda ": " BUY "})
    assert res["updated"] == 1 and rows[0]["email_call"] == "buy"


def test_update_skips_values_outside_the_cron_vocabulary(live_db):
    rows = [_row("NVDA"), _row("AMD"), _row("MSFT")]
    res = _upd(rows, {"NVDA": "zzz", "AMD": "page_buy", "MSFT": None})
    assert res == {"updated": 0, "error": None}
    assert all(r["email_call"] is None for r in rows)


def test_update_with_no_matching_row_or_a_saturday_is_zero_without_error(live_db):
    assert _upd([_row("NVDA")], {"AMD": "buy"}) == {"updated": 0, "error": None}
    assert _upd([_row("NVDA")], {"NVDA": "buy"}, rec_date=date(2026, 9, 12)) == {"updated": 0, "error": None}
    assert _upd([_row("NVDA")], {}) == {"updated": 0, "error": None}


def test_update_missing_column_is_a_clean_error(live_db):
    res = _upd([_row("NVDA")], {"NVDA": "buy"}, error=_pgrst204("email_call"))
    assert res == {"updated": 0, "error": "column missing"}


def test_update_other_failures_never_raise(live_db):
    res = _upd([_row("NVDA")], {"NVDA": "buy"}, error=RuntimeError("boom"))
    assert res["updated"] == 0 and "boom" in res["error"]


def test_update_is_a_noop_read_only_or_without_a_database(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "is_readonly", lambda: True)
    rows = [_row("NVDA")]
    assert _upd(rows, {"NVDA": "buy"}) == {"updated": 0, "error": None}
    assert rows[0]["email_call"] is None
    monkeypatch.setattr(db, "is_readonly", lambda: False)
    monkeypatch.setattr(db, "has_db", lambda: False)
    assert _upd(rows, {"NVDA": "buy"}) == {"updated": 0, "error": None}
    assert rows[0]["email_call"] is None


# ══ db: loaders backfill ═════════════════════════════════════════════════════

def test_loaders_backfill_none_when_the_columns_are_missing(monkeypatch):
    rows = [{"id": 1, "ticker": "NVDA", "rec_type": "enter_now", "rec_date": "2026-09-10"}]
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_load_recommendations_all_pages", lambda s, e: rows)
    for fn in (db.load_recommendations, db.load_recommendations_or_none):
        df = fn()
        assert "lane_call" in df.columns and "email_call" in df.columns
        assert df["lane_call"].isna().all() and df["email_call"].isna().all()


def test_loaders_keep_stored_values(monkeypatch):
    rows = [{"id": 1, "ticker": "NVDA", "rec_type": "enter_now", "rec_date": "2026-09-10",
             "lane_call": "grow_vetoed", "email_call": "grow_vetoed"}]
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_load_recommendations_all_pages", lambda s, e: rows)
    assert db.load_recommendations_or_none()["lane_call"].tolist() == ["grow_vetoed"]


def test_a_failed_read_is_none_not_an_empty_frame(monkeypatch):
    monkeypatch.setattr(db, "has_db", lambda: True)

    def boom(s, e):
        raise RuntimeError("x")
    monkeypatch.setattr(db, "_load_recommendations_all_pages", boom)
    assert db.load_recommendations_or_none() is None


# ══ grading: the one rule ════════════════════════════════════════════════════

R = eca.REASON_ALREADY_HELD


@pytest.mark.parametrize("row,want", [
    ({}, None),
    ({"already_held": None, "email_call": None, "lane_call": None}, None),
    ({"already_held": True}, eca.REASON_ALREADY_HELD),
    ({"email_call": "buy"}, None),
    ({"email_call": "scanner_go"}, None),
    ({"lane_call": "page_buy"}, None),
    ({"email_call": "held"}, eca.REASON_NOT_ENTRY_CALL_LANE),
    ({"email_call": "protective"}, eca.REASON_NOT_ENTRY_CALL_LANE),
    ({"email_call": "sold_today"}, eca.REASON_NOT_ENTRY_CALL_LANE),
    ({"lane_call": "page_not_buy"}, eca.REASON_NOT_ENTRY_CALL_LANE),
    ({"email_call": "grow_vetoed"}, eca.REASON_GROW_HELD),
    ({"email_call": "grow_day_held"}, eca.REASON_GROW_HELD),
    ({"lane_call": "grow_vetoed"}, eca.REASON_GROW_HELD),
    ({"email_call": "grow_abstained"}, eca.REASON_GROW_UNREAD_OR_UNCHECKED),
    ({"email_call": "grow_unread"}, eca.REASON_GROW_UNREAD_OR_UNCHECKED),
    ({"email_call": "unchecked"}, eca.REASON_GROW_UNREAD_OR_UNCHECKED),
    ({"lane_call": "page_no_decision"}, eca.REASON_GROW_UNREAD_OR_UNCHECKED),
    # amendment 4: an unknown non-None tag is coverage; only None stays a call
    ({"email_call": "zzz"}, eca.REASON_GROW_UNREAD_OR_UNCHECKED),
    ({"lane_call": "nan"}, eca.REASON_GROW_UNREAD_OR_UNCHECKED),
    # the cron's email_call wins over the page's lane_call
    ({"email_call": "grow_vetoed", "lane_call": "page_buy"}, eca.REASON_GROW_HELD),
    ({"email_call": "buy", "lane_call": "page_not_buy"}, None),
    # NaN / pd.NA / blank tags are NULL
    ({"email_call": float("nan"), "lane_call": pd.NA}, None),
    ({"email_call": " ", "lane_call": "grow_vetoed"}, eca.REASON_GROW_HELD),
    # already held wins
    ({"already_held": True, "email_call": "grow_vetoed"}, eca.REASON_ALREADY_HELD),
])
def test_not_entry_call_reason(row, want):
    assert eca.not_entry_call_reason(row) == want


def test_reasons_are_distinct_strings():
    rs = {eca.REASON_ALREADY_HELD, eca.REASON_NOT_ENTRY_CALL_LANE, eca.REASON_GROW_HELD,
          eca.REASON_GROW_UNREAD_OR_UNCHECKED}
    assert len(rs) == 4 and rs >= {"already_held", "not_entry_call_lane", "grow_held",
                                   "grow_unread_or_unchecked"}


@pytest.mark.parametrize("row,want", [
    ({}, "call"), ({"email_call": "buy"}, "call"), ({"already_held": True}, "not_call"),
    ({"email_call": "held"}, "not_call"), ({"email_call": "grow_vetoed"}, "held"),
    ({"email_call": "unchecked"}, "coverage"), ({"email_call": "zzz"}, "coverage"),
])
def test_entry_call_grade(row, want):
    assert eca.entry_call_grade(row) == want


def _call(tag_col=None, tag=None, held=False, rec_type="enter_now", rd="2026-09-10"):
    c = {"id": 1, "ticker": "NVDA", "rec_type": rec_type, "rec_date": rd, "already_held": held}
    if tag_col:
        c[tag_col] = tag
    return c


def _trades(rows):
    return pd.DataFrame(rows, columns=["id", "ticker", "action", "traded_at", "shares", "price",
                                       "trigger_type"])


NO_TRADES = _trades([])
CUT = date(2026, 9, 30)


def test_classify_call_excludes_held_and_not_call_lanes_with_their_reasons():
    for tag, reason in (("grow_vetoed", "grow_held"), ("grow_day_held", "grow_held"),
                        ("held", "not_entry_call_lane"), ("protective", "not_entry_call_lane"),
                        ("sold_today", "not_entry_call_lane")):
        r = eca.classify_call(_call("lane_call", tag), NO_TRADES, cutoff=CUT)
        assert (r["status"], r["reason"]) == (eca.STATUS_EXCLUDED, reason), tag


def test_classify_call_coverage_is_unknown_not_excluded():
    for tag in ("grow_abstained", "grow_unread", "unchecked", "zzz"):
        r = eca.classify_call(_call("email_call", tag), NO_TRADES, cutoff=CUT)
        assert (r["status"], r["reason"]) == (eca.STATUS_UNKNOWN, "grow_unread_or_unchecked"), tag


def test_classify_call_buy_and_legacy_are_judged_as_before():
    for tag in ("buy", None):
        r = eca.classify_call(_call("lane_call", tag), NO_TRADES, cutoff=CUT)
        assert r["status"] == eca.STATUS_NOT_ACTED
    assert eca.classify_call(_call(held=True), NO_TRADES, cutoff=CUT)["reason"] == "already_held"


def test_another_rec_type_is_unaffected_by_a_stray_tag():
    r = eca.classify_call(_call("lane_call", "grow_vetoed", rec_type="new_pick"), NO_TRADES, cutoff=CUT)
    assert r["status"] == eca.STATUS_NOT_ACTED


def _matched_and_recs(tag_col, tag, rec_id=7):
    recs = pd.DataFrame([{"id": rec_id, "ticker": "NVDA", "rec_type": "enter_now",
                          "rec_date": "2026-09-10", "already_held": False, tag_col: tag,
                          "surfaced_at": "2026-09-10T13:45:00+00:00", "price_at_surface": 100.0,
                          "composite_score": 70.0}])
    matched = rh.match_recs_to_trades(recs, NO_TRADES)
    return matched, recs


def test_apply_to_matched_reads_the_tags_by_id():
    for col in ("lane_call", "email_call"):
        matched, recs = _matched_and_recs(col, "grow_vetoed")
        out = eca.apply_to_matched(matched, recs, NO_TRADES, cutoff=CUT)
        assert out[0]["entry_call_status"] == eca.STATUS_EXCLUDED
        assert out[0]["entry_call_reason"] == "grow_held"
        matched, recs = _matched_and_recs(col, "unchecked")
        out = eca.apply_to_matched(matched, recs, NO_TRADES, cutoff=CUT)
        assert out[0]["entry_call_status"] == eca.STATUS_UNKNOWN
        matched, recs = _matched_and_recs(col, "buy")
        out = eca.apply_to_matched(matched, recs, NO_TRADES, cutoff=CUT)
        assert out[0]["entry_call_status"] == eca.STATUS_NOT_ACTED


def test_apply_to_matched_without_the_columns_is_unchanged():
    recs = pd.DataFrame([{"id": 7, "ticker": "NVDA", "rec_type": "enter_now", "rec_date": "2026-09-10",
                          "already_held": False, "surfaced_at": "2026-09-10T13:45:00+00:00",
                          "price_at_surface": 100.0, "composite_score": 70.0}])
    out = eca.apply_to_matched(rh.match_recs_to_trades(recs, NO_TRADES), recs, NO_TRADES, cutoff=CUT)
    assert out[0]["entry_call_status"] == eca.STATUS_NOT_ACTED


# ══ claim sites: a coverage row still counts as a call ═══════════════════════

def _recs_for_claims(rows):
    return pd.DataFrame([{"ticker": "NVDA", "rec_type": "enter_now", "rec_date": "2026-09-10",
                          "already_held": False, **r} for r in rows])


@pytest.mark.parametrize("tag,is_call", [
    (None, True), ("buy", True), ("scanner_go", True),
    ("held", False), ("protective", False), ("sold_today", False),
    ("grow_vetoed", False), ("grow_day_held", False),
    ("grow_abstained", True), ("grow_unread", True), ("unchecked", True), ("zzz", True),
])
def test_buy_call_tickers_routes_through_the_one_rule(tag, is_call):
    got = ghb.buy_call_tickers(_recs_for_claims([{"email_call": tag, "lane_call": tag}]))
    assert got == ({"NVDA"} if is_call else set())


def test_buy_call_tickers_already_held_is_still_not_a_call():
    assert ghb.buy_call_tickers(_recs_for_claims([{"already_held": True}])) == set()


def test_a_not_a_call_buy_says_the_app_held_it_and_a_call_stays_quiet():
    held_rows = [{"ticker": "NVDA", "gate_id": "G-37g", "lane": "new_pick", "rec_date": "2026-09-10",
                  "counterfactual": True, "composite_score": None, "source": "app"}]
    veto = ghb.buy_call_tickers(_recs_for_claims([{"email_call": "grow_vetoed"}]))
    assert ghb.log_trade_caption(held_rows, "NVDA", date(2026, 9, 10), call_tickers=veto)
    call = ghb.buy_call_tickers(_recs_for_claims([{"email_call": "buy"}]))
    assert ghb.log_trade_caption(held_rows, "NVDA", date(2026, 9, 10), call_tickers=call) is None


@pytest.mark.parametrize("tag,counts", [(None, True), ("buy", True), ("grow_unread", True),
                                        ("unchecked", True), ("grow_vetoed", False), ("held", False)])
def test_monthly_call_windows_use_the_same_rule(tag, counts):
    w = mec._call_windows(_recs_for_claims([{"email_call": tag}]), 3)
    assert ("NVDA" in w) is counts


def test_monthly_call_windows_already_held_still_excluded():
    assert mec._call_windows(_recs_for_claims([{"already_held": True}]), 3) == {}


def test_no_inline_already_held_enter_now_check_outside_the_one_rule():
    """The routed modules decide through `entry_call_action.not_entry_call_reason` only; a new inline
    `already_held` check for enter_now would fork the rule. Allowlisted: the rule itself, the
    unprompted-trade debrief (owner E5), the Enter Now readout, the D-B module, the rec-log writer."""
    routed = ["self_track_record.py", "gate_held_buys.py", "monthly_entry_calls.py",
              "debrief_entry_calls.py", "evening_debrief.py", "investigator.py"]
    for name in routed:
        src = (ROOT / "stock_analyzer" / name).read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Constant) and node.value == "already_held":
                raise AssertionError(f"{name}: inline already_held read")


# ══ self_track_record.classify_buys ══════════════════════════════════════════

D = date(2026, 12, 29)          # a Tuesday, after the log start


def _trade(day=D, ticker="NVDA", id_=1, traded_at=None):
    return {"id": id_, "ticker": ticker, "traded_at": traded_at or day.isoformat(), "action": "BUY",
            "shares": 5.0, "price": 100.0, "user_thesis": "", "trigger_type": "MANUAL"}


def _en(day, tag=None, held=False, ticker="NVDA", col="email_call"):
    r = {"ticker": ticker, "rec_date": day.isoformat(), "rec_type": "enter_now", "already_held": held}
    if tag is not None:
        r[col] = tag
        r["lane_call" if col == "email_call" else "email_call"] = tag
    return r


def _other(day, rec_type="new_pick", ticker="NVDA"):
    return {"ticker": ticker, "rec_date": day.isoformat(), "rec_type": rec_type}


def _hold(day, gate="G-16", ticker="NVDA", lane="new_pick"):
    return {"ticker": ticker, "gate_id": gate, "lane": lane, "rec_date": day.isoformat(),
            "counterfactual": True, "composite_score": 80.0, "source": "app"}


def _cls(trades, recs, hold_rows=None, universe=("NVDA",)):
    cols = ["ticker", "rec_date", "rec_type", "already_held", "email_call", "lane_call"]
    recs_df = pd.DataFrame(recs, columns=cols) if recs else pd.DataFrame(columns=cols)
    return stv.classify_buys(pd.DataFrame(trades), recs_df, set(universe), set(),
                             SELF_TRACK_RELIABLE_LOG_START, LB, suppressions=hold_rows)


def test_E1_a_grow_veto_with_no_ledger_row_is_bought_while_held():
    c = _cls([_trade()], [_en(D, "grow_vetoed")], hold_rows=[])
    assert c[0]["bucket"] == "gate_held"
    assert c[0]["hold_basis"] == "capture"
    assert c[0]["held_by"] == []                     # the ledger result, unchanged in meaning
    assert c[0]["bucket_without_hold"] == "self_in_scope"
    assert c[0]["matched_call"] is None


def test_E1_a_grow_day_hold_is_bought_while_held():
    c = _cls([_trade()], [_en(D, "grow_day_held")], hold_rows=[])
    assert (c[0]["bucket"], c[0]["hold_basis"]) == ("gate_held", "capture")


def test_E1_with_the_ledger_unreadable_a_capture_hold_is_still_separated_out():
    c = _cls([_trade()], [_en(D, "grow_vetoed")], hold_rows=None)
    assert (c[0]["bucket"], c[0]["hold_basis"], c[0]["held_by"]) == ("gate_held", "capture", None)


def test_ledger_hold_with_a_not_called_row_is_ledger_basis():
    c = _cls([_trade()], [_en(D, "grow_vetoed")], hold_rows=[_hold(D)])
    assert (c[0]["bucket"], c[0]["hold_basis"], c[0]["held_by"]) == ("gate_held", "ledger", ["G-16"])


def test_a_plain_ledger_hold_is_ledger_basis_and_others_have_no_basis():
    c = _cls([_trade()], [], hold_rows=[_hold(D)])
    assert (c[0]["bucket"], c[0]["hold_basis"]) == ("gate_held", "ledger")
    c = _cls([_trade()], [], hold_rows=[])
    assert (c[0]["bucket"], c[0]["hold_basis"]) == ("self_in_scope", None)


def test_E2_abstained_unread_unchecked_are_coverage_limited_not_graded():
    for tag in ("grow_abstained", "grow_unread", "unchecked", "zzz"):
        c = _cls([_trade()], [_en(D, tag)], hold_rows=[])
        assert c[0]["bucket"] == "coverage_limited", tag
        assert c[0]["coverage_basis"] == "capture", tag


def test_a_buy_tagged_row_is_app_aligned_as_before_and_names_enter_now():
    for tag in ("buy", "scanner_go", None):
        c = _cls([_trade()], [_en(D, tag)])
        assert (c[0]["bucket"], c[0]["matched_call"]) == ("app_aligned", "enter_now"), tag


def test_not_call_lanes_are_neither_a_match_nor_a_hold():
    for tag in ("held", "protective", "sold_today", "page_not_buy"):
        c = _cls([_trade()], [_en(D, tag)], hold_rows=[])
        assert c[0]["bucket"] == "self_in_scope", tag
    c = _cls([_trade()], [_en(D, held=True)], hold_rows=[])
    assert c[0]["bucket"] == "self_in_scope"


def test_another_call_type_in_the_window_still_wins():
    for other in ("new_pick", "overflow_pick", "add_winner"):
        c = _cls([_trade()], [_en(D, "grow_vetoed"), _other(D - timedelta(days=1), other)], hold_rows=[])
        assert (c[0]["bucket"], c[0]["matched_call"]) == ("app_aligned", other)


def test_a_ledger_hold_beats_a_capture_hold_and_coverage_in_basis():
    c = _cls([_trade()], [_en(D, "unchecked")], hold_rows=[_hold(D)])
    assert (c[0]["bucket"], c[0]["hold_basis"]) == ("gate_held", "ledger")


def test_E6_the_latest_capture_decides():
    """A buy on D-call, D-1 buy-called but D grow_vetoed: the latest (D) capture decides -> held."""
    c = _cls([_trade()], [_en(D - timedelta(days=1), "buy"), _en(D, "grow_vetoed")], hold_rows=[])
    assert (c[0]["bucket"], c[0]["hold_basis"]) == ("gate_held", "capture")


def test_E6_an_earlier_veto_does_not_override_a_later_call():
    c = _cls([_trade()], [_en(D - timedelta(days=1), "grow_vetoed"), _en(D, "buy")], hold_rows=[])
    assert (c[0]["bucket"], c[0]["matched_call"]) == ("app_aligned", "enter_now")


def test_E6_other_rec_types_keep_any_call_wins_asymmetry():
    """A D-2 new_pick still wins over a D grow_vetoed capture (named residual)."""
    c = _cls([_trade()], [_other(D - timedelta(days=2)), _en(D, "grow_vetoed")], hold_rows=[])
    assert c[0]["bucket"] == "app_aligned"


def test_E6_an_add_on_a_day_whose_capture_is_already_held_no_longer_matches_the_prior_call():
    """Behaviour change (amendment 8): D-1 was a call, D's capture says already held (the add): D decides."""
    c = _cls([_trade()], [_en(D - timedelta(days=1), "buy"), _en(D, "held", held=True)], hold_rows=[])
    assert c[0]["bucket"] == "self_in_scope"


def test_known_limit_a_0935_buy_on_d_is_graded_by_ds_capture_not_d_minus_1s_email():
    """A buy made at 09:35 on D from D-1's email is graded by D's 09:45 capture (named limit)."""
    c = _cls([_trade(traded_at=f"{D.isoformat()}T09:35:00-05:00")],
             [_en(D - timedelta(days=1), "buy"), _en(D, "grow_vetoed")], hold_rows=[])
    assert c[0]["bucket"] == "gate_held"


def test_lookback_boundary():
    inside = D - timedelta(days=LB)
    outside = D - timedelta(days=LB + 1)
    assert _cls([_trade()], [_en(inside, "buy")])[0]["bucket"] == "app_aligned"
    assert _cls([_trade()], [_en(outside, "buy")], hold_rows=[])[0]["bucket"] == "self_in_scope"


def test_a_row_dated_after_the_buy_never_matches():
    assert _cls([_trade()], [_en(D + timedelta(days=1), "grow_vetoed")], hold_rows=[])[0]["bucket"] \
        == "self_in_scope"


def test_et_day_rule_a_2000_et_buy_on_d_is_graded_on_d():
    """20:00 ET on D is already D+1 in UTC: graded on ET day D (the D capture), not D+1."""
    t = _trade(traded_at=f"{D.isoformat()}T20:00:00-05:00")
    c = _cls([t], [_en(D, "grow_vetoed")], hold_rows=[])
    assert c[0]["trade_date"] == D and c[0]["bucket"] == "gate_held"
    c = _cls([{**t, "traded_at": f"{(D + timedelta(days=1)).isoformat()}T01:00:00+00:00"}],
             [_en(D, "grow_vetoed")], hold_rows=[])
    assert c[0]["trade_date"] == D


def test_a_buy_logged_a_day_late_is_graded_on_its_own_traded_at_day():
    """`traded_at` D, journal entry made D+1: the capture of D (not D+1) is what grades it."""
    c = _cls([_trade(traded_at=D.isoformat())],
             [_en(D, "grow_vetoed"), _en(D + timedelta(days=1), "buy")], hold_rows=[])
    assert c[0]["bucket"] == "gate_held"
    c = _cls([_trade(day=D + timedelta(days=1))],
             [_en(D, "grow_vetoed"), _en(D + timedelta(days=1), "buy")], hold_rows=[])
    assert c[0]["bucket"] == "app_aligned"


def test_a_buy_before_the_capture_day_is_unaffected():
    c = _cls([_trade(day=D - timedelta(days=1))], [_en(D, "grow_vetoed")], hold_rows=[])
    assert c[0]["bucket"] == "self_in_scope"


def test_sunday_buy_looks_back_to_friday_capture():
    friday, sunday = date(2026, 12, 25), date(2026, 12, 27)
    c = _cls([_trade(day=sunday)], [_en(friday, "grow_vetoed")], hold_rows=[])
    assert c[0]["bucket"] == "gate_held"


def test_a_pre_log_start_buy_is_log_start_coverage_not_capture():
    early = SELF_TRACK_RELIABLE_LOG_START - timedelta(days=1)
    c = _cls([_trade(day=early)], [], hold_rows=[])
    assert (c[0]["bucket"], c[0]["coverage_basis"]) == ("coverage_limited", "log_start")


def test_enter_now_rows_with_missing_columns_behave_as_legacy():
    recs = pd.DataFrame([{"ticker": "NVDA", "rec_date": D.isoformat(), "rec_type": "enter_now"}])
    c = stv.classify_buys(pd.DataFrame([_trade()]), recs, {"NVDA"}, set(),
                          SELF_TRACK_RELIABLE_LOG_START, LB)
    assert c[0]["bucket"] == "app_aligned"


def _flat_spy(today):
    out, d = {}, today - timedelta(days=200)
    while d <= today:
        out[d] = 400.0
        d += timedelta(days=1)
    return out


def test_summary_splits_add_up_to_the_bucket_totals():
    trades = [_trade(day=D, ticker="AAA", id_=1), _trade(day=D, ticker="BBB", id_=2),
              _trade(day=D, ticker="CCC", id_=3), _trade(day=D, ticker="DDD", id_=4),
              _trade(day=SELF_TRACK_RELIABLE_LOG_START - timedelta(days=2), ticker="EEE", id_=5)]
    recs = [_en(D, "grow_vetoed", ticker="AAA"), _en(D, "unchecked", ticker="BBB"),
            _en(D, "buy", ticker="CCC")]
    c = _cls(trades, recs, hold_rows=[_hold(D, ticker="DDD")], universe=("AAA", "BBB", "CCC", "DDD", "EEE"))
    s = stv.self_vs_engine_summary(c, {}, _flat_spy(D + timedelta(days=30)), D + timedelta(days=30),
                                   BEHAVIORAL_MIN_SAMPLE_N)
    by_bucket = {}
    for r in c:
        by_bucket[r["bucket"]] = by_bucket.get(r["bucket"], 0) + 1
    assert s["n_gate_held"] == by_bucket["gate_held"] == 2
    assert s["n_gate_held_capture"] == 1
    assert s["n_coverage_limited"] + s["n_coverage_capture"] == by_bucket["coverage_limited"] == 2
    assert s["n_coverage_limited"] == 1 and s["n_coverage_capture"] == 1
    assert s["n_app_aligned"] == 1


def test_gate_holds_checked_is_still_the_ledger_read():
    c = _cls([_trade()], [_en(D, "grow_vetoed")], hold_rows=None)
    s = stv.self_vs_engine_summary(c, {}, {}, D, BEHAVIORAL_MIN_SAMPLE_N)
    assert s["gate_holds_checked"] is False


# ══ captions ═════════════════════════════════════════════════════════════════

def test_capture_coverage_caption():
    assert stv.capture_coverage_caption(0) is None
    assert stv.capture_coverage_caption(None) is None
    assert stv.capture_coverage_caption("x") is None
    line = stv.capture_coverage_caption(2)
    assert "2" in line and "not graded" in line.lower()


def test_gate_held_caption_states_the_capture_basis_and_lists_flat_day_among_unrecorded_holds():
    cap = stv.gate_held_caption(3)
    assert "3 days" in cap
    # the Elsewhere list names the flat-day check (HEAD's phrase "flat-day names") as an unrecorded hold
    assert "(unread data, pacing, flat-day names)" in cap
    assert "capture" in cap.lower()


def test_ledger_none_line_says_capture_holds_are_still_separated_out():
    assert "capture" in stv.GATE_HELD_LEDGER_NONE_LINE.lower() or \
        "scan" in stv.GATE_HELD_LEDGER_NONE_LINE.lower()
    assert "still" in stv.GATE_HELD_LEDGER_NONE_LINE


def _cov_cap(recs):
    return stv.matched_call_coverage_caption(recs, pd.DataFrame())


def test_matched_call_coverage_caption_capture_sentence_dated_from_the_first_tagged_row():
    recs = pd.DataFrame([
        {"rec_type": "enter_now", "ticker": "AAA", "rec_date": "2026-12-01", "email_call": None, "lane_call": None},
        {"rec_type": "enter_now", "ticker": "BBB", "rec_date": "2026-12-29", "email_call": "buy", "lane_call": "buy"},
        {"rec_type": "enter_now", "ticker": "CCC", "rec_date": "2026-12-30", "email_call": "buy", "lane_call": "buy"},
        # a non-enter_now row with a tag never dates the sentence
        {"rec_type": "new_pick", "ticker": "DDD", "rec_date": "2026-12-02", "email_call": "buy", "lane_call": "buy"},
        # a blank tag ("nan" is a tag, " " is not)
        {"rec_type": "enter_now", "ticker": "EEE", "rec_date": "2026-12-03", "email_call": " ", "lane_call": float("nan")},
    ])
    cap = _cov_cap(recs)
    assert "<" not in cap
    assert "from 2026-12-29 on are graded by the lane's own capture call" in cap
    assert "a name 🏠 Grow Today held that morning is not a call." in cap


def test_matched_call_coverage_caption_dates_from_a_lane_call_only_row():
    recs = pd.DataFrame([{"rec_type": "enter_now", "ticker": "AAA", "rec_date": "2026-12-29",
                          "email_call": None, "lane_call": "page_buy"}])
    assert "from 2026-12-29 on" in _cov_cap(recs)


def test_matched_call_coverage_caption_no_tagged_row_and_unreadable_states():
    none_yet = ("Watchlist ready-to-enter rows are graded by the lane's own capture call from its first "
                "tagged capture (none yet): a name 🏠 Grow Today held that morning is not a call.")
    for recs in (pd.DataFrame(),
                 pd.DataFrame([{"rec_type": "enter_now", "ticker": "A", "rec_date": "2026-12-01"}]),  # no tag cols
                 pd.DataFrame([{"rec_type": "enter_now", "ticker": "A", "rec_date": "2026-12-01",
                                "email_call": None, "lane_call": None}]),
                 "not a frame"):
        cap = _cov_cap(recs)
        assert none_yet in cap and "<" not in cap
    unread = ("Watchlist ready-to-enter rows are graded by the lane's own capture call (its start date "
              "couldn't be read): a name 🏠 Grow Today held that morning is not a call.")
    cap = _cov_cap(None)
    assert unread in cap and "<" not in cap


# ══ lane failures (pure, in watchlist_lane_checks) ═══════════════════════════

def test_lane_failures_new_lines():
    out = watchlist_lane_checks.lane_failures({"lane_call_stripped": True}, False)
    assert len(out) == 1 and "lane_call" in out[0] and "DDL" in out[0]
    out = watchlist_lane_checks.lane_failures({"email_call_update_error": "column missing"}, False)
    assert len(out) == 1 and "email_call update failed" in out[0] and "column missing" in out[0]
    out = watchlist_lane_checks.lane_failures({"prior_allocs_unread": True}, False)
    assert len(out) == 1 and "allocations unreadable" in out[0] and "seen" in out[0]
    # F4: the wording says what the degrade does to a Grow-held name (it is NOT re-announced)
    assert out[0] == ("watchlist_prior_allocs_unread -- prior-day Watchlist allocations unreadable; every "
                      "Watchlist name captured yesterday read as seen, so a name 🏠 Grow Today held "
                      "yesterday is not re-announced today")
    assert "judged as seen" not in out[0]


def test_lane_failures_untagged_capture_line():
    """F3: the tagging failed (rows tagged grow_unread): its own lane failure, not `errors`."""
    out = watchlist_lane_checks.lane_failures({"lane_call_untagged": True}, False)
    assert out == ["watchlist_lane_call_untagged -- today's capture couldn't build the lane calls; every "
                   "Watchlist name captured today reads as not called, so tomorrow may re-announce them"]
    assert watchlist_lane_checks.lane_failures({"lane_call_untagged": False}, False) == []
    assert watchlist_lane_checks.lane_failures({}, False) == []
    assert watchlist_lane_checks.lane_failures({"lane_call_untagged": True}, True) == []     # crashed lane
    payload = {"entries": [], "entries_unchecked": [], "still_ready": [], "trend_held": [],
               "scanner_go_ready": [], "n_ready_new": 0, "lane_call_untagged": True}
    assert watchlist_lane.run_state(payload, False) == "ok"


def test_lane_failures_new_lines_are_silent_when_clean_or_crashed():
    clean = {"lane_call_stripped": False, "email_call_update_error": None, "prior_allocs_unread": False,
             "entries_unchecked": [], "n_ready_new": 0}
    assert watchlist_lane_checks.lane_failures(clean, False) == []
    assert watchlist_lane_checks.lane_failures({"lane_call_stripped": True}, True) == []
    assert watchlist_lane_checks.lane_failures(None, False) == []


def test_none_of_the_new_failures_marks_the_entries_unchecked_or_changes_the_run_state():
    """They redden the lane through `failures`; they never change `entries_unchecked` or the run
    record's state (Home keeps deciding)."""
    src = (ROOT / "stock_analyzer" / "watchlist_lane_checks.py").read_text(encoding="utf-8")
    new_block = src.split("WatchlistLaneCall (2026-12-28)")[1].split("# B3 / entry timing C1")[0]
    code = "\n".join(ln for ln in new_block.splitlines() if not ln.strip().startswith("#"))
    assert "entries_unchecked" not in code
    payload = {"entries": [], "entries_unchecked": [], "still_ready": [], "trend_held": [],
               "scanner_go_ready": [], "n_ready_new": 0, "lane_call_stripped": True,
               "email_call_update_error": "x", "prior_allocs_unread": True}
    assert watchlist_lane.run_state(payload, False) == "ok"
    rec = watchlist_lane.build_run(payload, False, day=date(2026, 9, 10),
                                   at_iso="2026-09-10T09:45:00-04:00")
    assert rec["state"] == "ok"


# ══ wiring (source pins: nothing imports app.py, so the cron is read as text) ══

def test_cron_logs_the_d_b_line_and_the_lane_failures_come_from_the_pure_module():
    src = (ROOT / "cron_runner.py").read_text(encoding="utf-8")
    assert "watchlist_lane_call.d_b_log_line" in src
    assert "watchlist_lane_checks.lane_failures(_wle_payload, _wle_crashed)" in src


# ══ F8: the debrief words for the capture-coverage reason ═════════════════════

def test_the_debrief_has_plain_words_for_the_grow_unread_or_unchecked_reason():
    from stock_analyzer import debrief_entry_calls as dec
    assert dec.unknown_reason_text(eca.REASON_GROW_UNREAD_OR_UNCHECKED) == (
        "🏠 Grow Today had no decision on it when the scan captured it")
    assert dec.unknown_reason_text(eca.REASON_GROW_UNREAD_OR_UNCHECKED) != "the call couldn't be judged"

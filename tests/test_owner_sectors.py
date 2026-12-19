"""SectorSetInApp C1 (docs/plans/sector-set-in-app.md section 2): the pure
`owner_sectors` module -- snapshot transitions, the process holder + per-run pin,
`lookup`, `status`, `fingerprint`, `validate_set`, `is_fund`.

T-S1..S4, T-R3, T-R4 (lookup half), T-V1, and the pin semantics."""
import hashlib
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import owner_sectors as os_
from stock_analyzer.asset_type import ASSET_TYPE_ETF, ASSET_TYPE_STOCK
from stock_analyzer.sector_vocab import CURATED_SECTORS

ET = ZoneInfo("America/New_York")
T1 = datetime(2026, 12, 18, 15, 58, tzinfo=ET)      # a Friday, before the close
T2 = datetime(2026, 12, 19, 9, 0, tzinfo=ET)        # the Saturday after
T3 = datetime(2026, 12, 21, 9, 31, tzinfo=ET)       # the Monday after


def _row(sector, **kw):
    return {"sector": sector, "set_via": "system_trust", **kw}


# ── DDL-facing constants ─────────────────────────────────────────────────────

def test_set_via_is_the_two_ddl_values():
    assert os_.SET_VIA == frozenset({"system_trust", "log_trade"})


def test_current_is_a_distinct_sentinel():
    assert os_.CURRENT is not None
    assert os_.CURRENT is os_.CURRENT
    assert os_.CURRENT != "CURRENT"


def test_initial_snapshot_is_all_none():
    s = os_.EMPTY
    assert (s.owner_map, s.rows, s.last_read_ok, s.good_read_at, s.attempted_at) == (
        None, None, None, None, None)


def test_snapshot_is_frozen():
    with pytest.raises(Exception):
        os_.EMPTY.owner_map = {}


# ── T-S1: next_snapshot transitions ──────────────────────────────────────────

def test_populated_read_replaces_the_map_and_stamps_both_times():
    s = os_.next_snapshot(os_.EMPTY, {"SNDK": _row("Semiconductors", note="x"),
                                      "ABC": _row("Healthcare")}, T1)
    assert s.owner_map == {"SNDK": "Semiconductors", "ABC": "Healthcare"}
    assert s.rows["SNDK"]["note"] == "x"
    assert s.last_read_ok is True
    assert s.good_read_at == T1 and s.attempted_at == T1


def test_populated_read_replaces_not_merges():
    s1 = os_.next_snapshot(os_.EMPTY, {"AAA": _row("Healthcare")}, T1)
    s2 = os_.next_snapshot(s1, {"BBB": _row("Energy")}, T2)
    assert s2.owner_map == {"BBB": "Energy"}
    assert set(s2.rows) == {"BBB"}


def test_failed_read_keeps_the_copy_and_moves_only_the_attempt():
    s1 = os_.next_snapshot(os_.EMPTY, {"AAA": _row("Healthcare")}, T1)
    s2 = os_.next_snapshot(s1, None, T2)
    assert s2.owner_map == {"AAA": "Healthcare"}
    assert s2.rows == s1.rows
    assert s2.last_read_ok is False
    assert s2.attempted_at == T2
    assert s2.good_read_at == T1                    # moves only on success


def test_failed_first_read_leaves_no_copy():
    s = os_.next_snapshot(os_.EMPTY, None, T1)
    assert s.owner_map is None and s.rows is None
    assert s.last_read_ok is False
    assert s.good_read_at is None and s.attempted_at == T1


def test_empty_read_clears_the_copy_it_does_not_keep_it():
    s1 = os_.next_snapshot(os_.EMPTY, {"AAA": _row("Healthcare")}, T1)
    s2 = os_.next_snapshot(s1, {}, T2)
    assert s2.owner_map == {} and s2.rows == {}
    assert s2.owner_map is not None                 # checked and clean, not offline
    assert s2.last_read_ok is True and s2.good_read_at == T2


def test_good_read_after_a_failure_heals():
    s = os_.next_snapshot(os_.EMPTY, {"AAA": _row("Healthcare")}, T1)
    s = os_.next_snapshot(s, None, T2)
    s = os_.next_snapshot(s, {"AAA": _row("Healthcare"), "BBB": _row("Energy")}, T3)
    assert s.last_read_ok is True
    assert s.good_read_at == T3
    assert s.owner_map == {"AAA": "Healthcare", "BBB": "Energy"}


def test_next_snapshot_never_mutates_prev_or_the_read_result():
    read = {"AAA": _row("Healthcare")}
    prev = os_.next_snapshot(os_.EMPTY, read, T1)
    before = dict(prev.owner_map)
    os_.next_snapshot(prev, {"ZZZ": _row("Energy")}, T2)
    os_.next_snapshot(prev, None, T2)
    assert prev.owner_map == before
    assert read == {"AAA": _row("Healthcare")}


def test_read_result_tickers_are_normalised():
    s = os_.next_snapshot(os_.EMPTY, {" sndk ": _row("Semiconductors")}, T1)
    assert s.owner_map == {"SNDK": "Semiconductors"}


def test_a_row_with_no_usable_sector_is_skipped_not_fatal():
    s = os_.next_snapshot(os_.EMPTY, {"AAA": _row("Healthcare"), "BAD": {"sector": None},
                                      "BAD2": "not a dict", "BAD3": {}}, T1)
    assert s.owner_map == {"AAA": "Healthcare"}


def test_a_stale_non_curated_label_is_kept_in_the_map_but_never_resolves():
    # kept so 7 can warn "ignored"; lookup() is what refuses it
    s = os_.next_snapshot(os_.EMPTY, {"OLD": _row("Retired Label")}, T1)
    assert s.owner_map == {"OLD": "Retired Label"}
    assert os_.lookup("OLD", s.owner_map) is None


# ── T-S2: apply_write ────────────────────────────────────────────────────────

def test_apply_write_set_adds_the_row_on_a_usable_map():
    prev = os_.next_snapshot(os_.EMPTY, {"AAA": _row("Healthcare")}, T1)
    s = os_.apply_write(prev, "set", "bbb", _row("Energy", suggested_sector="Energy"), T2)
    assert s.owner_map == {"AAA": "Healthcare", "BBB": "Energy"}
    assert s.rows["BBB"]["suggested_sector"] == "Energy"
    assert prev.owner_map == {"AAA": "Healthcare"}  # prev untouched


def test_apply_write_set_on_an_empty_but_usable_map():
    prev = os_.next_snapshot(os_.EMPTY, {}, T1)
    s = os_.apply_write(prev, "set", "AAA", _row("Healthcare"), T2)
    assert s.owner_map == {"AAA": "Healthcare"}


def test_apply_write_remove_drops_the_row():
    prev = os_.next_snapshot(os_.EMPTY, {"AAA": _row("Healthcare"), "BBB": _row("Energy")}, T1)
    s = os_.apply_write(prev, "remove", " aaa ", None, T2)
    assert s.owner_map == {"BBB": "Energy"}
    assert set(s.rows) == {"BBB"}


def test_apply_write_remove_of_an_absent_ticker_is_a_no_change_not_an_error():
    prev = os_.next_snapshot(os_.EMPTY, {"AAA": _row("Healthcare")}, T1)
    s = os_.apply_write(prev, "remove", "ZZZ", None, T2)
    assert s.owner_map == {"AAA": "Healthcare"}


@pytest.mark.parametrize("op", ["set", "remove"])
def test_apply_write_on_a_none_map_returns_prev_unchanged(op):
    # no usable copy: a delta on nothing would invent a one-row map and hide the
    # outage; the next read heals it
    prev = os_.next_snapshot(os_.EMPTY, None, T1)
    s = os_.apply_write(prev, op, "AAA", _row("Healthcare"), T2)
    assert s is prev
    assert s.owner_map is None


def test_apply_write_does_not_touch_the_read_status_stamps():
    prev = os_.next_snapshot(os_.next_snapshot(os_.EMPTY, {}, T1), None, T2)
    s = os_.apply_write(prev, "set", "AAA", _row("Healthcare"), T3)
    assert s.last_read_ok is False
    assert s.good_read_at == T1 and s.attempted_at == T2


def test_apply_write_rejects_an_unknown_op():
    prev = os_.next_snapshot(os_.EMPTY, {}, T1)
    with pytest.raises(ValueError):
        os_.apply_write(prev, "upsert", "AAA", _row("Healthcare"), T2)


def test_apply_write_blank_ticker_is_a_no_op():
    prev = os_.next_snapshot(os_.EMPTY, {}, T1)
    assert os_.apply_write(prev, "set", "  ", _row("Healthcare"), T2) is prev


# ── status ───────────────────────────────────────────────────────────────────

def test_status_all_four_values():
    assert os_.status(os_.EMPTY) == "not_loaded"
    ok = os_.next_snapshot(os_.EMPTY, {}, T1)
    assert os_.status(ok) == "ok"
    assert os_.status(os_.next_snapshot(ok, None, T2)) == "stale_copy"
    assert os_.status(os_.next_snapshot(os_.EMPTY, None, T1)) == "no_copy"


def test_status_ok_with_a_populated_map():
    assert os_.status(os_.next_snapshot(os_.EMPTY, {"A": _row("Energy")}, T1)) == "ok"


# ── fingerprint ──────────────────────────────────────────────────────────────

def test_fingerprint_offline_when_no_map():
    assert os_.fingerprint(os_.EMPTY) == "offline"
    assert os_.fingerprint(os_.next_snapshot(os_.EMPTY, None, T1)) == "offline"


def test_fingerprint_is_content_only_never_timestamps():
    a = os_.next_snapshot(os_.EMPTY, {"A": _row("Energy"), "B": _row("Healthcare")}, T1)
    b = os_.next_snapshot(a, {"B": _row("Healthcare"), "A": _row("Energy")}, T3)
    assert a.good_read_at != b.good_read_at
    assert os_.fingerprint(a) == os_.fingerprint(b)


def test_fingerprint_survives_a_failed_read_that_keeps_the_copy():
    a = os_.next_snapshot(os_.EMPTY, {"A": _row("Energy")}, T1)
    assert os_.fingerprint(os_.next_snapshot(a, None, T2)) == os_.fingerprint(a)


def test_fingerprint_changes_with_content_and_differs_from_offline():
    a = os_.next_snapshot(os_.EMPTY, {"A": _row("Energy")}, T1)
    b = os_.next_snapshot(os_.EMPTY, {"A": _row("Healthcare")}, T1)
    empty = os_.next_snapshot(os_.EMPTY, {}, T1)
    assert len({os_.fingerprint(a), os_.fingerprint(b), os_.fingerprint(empty), "offline"}) == 4


def test_fingerprint_is_a_sha1_hex_digest():
    fp = os_.fingerprint(os_.next_snapshot(os_.EMPTY, {"A": _row("Energy")}, T1))
    assert len(fp) == 40 and int(fp, 16) >= 0
    assert fp == hashlib.sha1(repr([("A", "Energy")]).encode("utf-8")).hexdigest()


# ── lookup (T-R3, T-R4) ──────────────────────────────────────────────────────

@pytest.mark.parametrize("typed,key", [
    (" sndk ", "SNDK"),
    ("brk-b", "BRK-B"),
    ("000660.ks", "000660.KS"),
    ("SNDK", "SNDK"),
])
def test_lookup_normalises_case_and_whitespace_only(typed, key):
    assert os_.lookup(typed, {key: "Semiconductors"}) == "Semiconductors"


def test_lookup_does_not_rewrite_share_class_or_exchange_suffix():
    assert os_.lookup("BRK.B", {"BRK-B": "Financials"}) is None
    assert os_.lookup("000660", {"000660.KS": "Semiconductors"}) is None


@pytest.mark.parametrize("label", ["Other", "Technology", "Financial Services",
                                   "semiconductors", "", None, 5])
def test_lookup_ignores_a_value_that_is_not_a_curated_label(label):
    assert os_.lookup("AAA", {"AAA": label}) is None


def test_lookup_none_map_and_blank_ticker():
    assert os_.lookup("AAA", None) is None
    assert os_.lookup("AAA", {}) is None
    for blank in (None, "", "   "):
        assert os_.lookup(blank, {"": "Energy", "AAA": "Energy"}) is None


def test_lookup_returns_every_curated_label():
    for lab in CURATED_SECTORS:
        assert os_.lookup("AAA", {"AAA": lab}) == lab


# ── holder, pin, current_map, mapped_sector ──────────────────────────────────

def test_current_map_is_none_with_nothing_installed():
    assert os_.snapshot() is os_.EMPTY or os_.snapshot().owner_map is None
    assert os_.current_map() is None


def test_install_then_current_map_reads_the_installed_snapshot():
    snap = os_.next_snapshot(os_.EMPTY, {"AAA": _row("Energy")}, T1)
    os_.install(snap)
    assert os_.snapshot() is snap
    assert os_.current_map() == {"AAA": "Energy"}


def test_failed_install_with_no_copy_reads_none():
    os_.install(os_.next_snapshot(os_.EMPTY, None, T1))
    assert os_.current_map() is None


def test_pin_overrides_the_installed_snapshot():
    installed = os_.next_snapshot(os_.EMPTY, {"AAA": _row("Energy")}, T1)
    pinned = os_.next_snapshot(os_.EMPTY, {"AAA": _row("Healthcare")}, T1)
    os_.install(installed)
    os_.pin_for_run(pinned)
    assert os_.current_map() == {"AAA": "Healthcare"}
    assert os_.snapshot() is installed              # the holder itself is untouched


def test_pin_of_a_no_copy_snapshot_reads_none_even_if_something_is_installed():
    os_.install(os_.next_snapshot(os_.EMPTY, {"AAA": _row("Energy")}, T1))
    os_.pin_for_run(os_.next_snapshot(os_.EMPTY, None, T1))
    assert os_.current_map() is None


def test_reset_for_tests_clears_the_holder_and_the_pin():
    os_.install(os_.next_snapshot(os_.EMPTY, {"AAA": _row("Energy")}, T1))
    os_.pin_for_run(os_.next_snapshot(os_.EMPTY, {"AAA": _row("Healthcare")}, T1))
    os_.reset_for_tests()
    assert os_.current_map() is None
    assert os_.snapshot().owner_map is None and os_.snapshot().last_read_ok is None


def test_the_autouse_fixture_starts_every_test_clean():
    # conftest resets the holder before each test; a leak from an earlier test
    # in this file would show here
    assert os_.current_map() is None


def test_mapped_sector_curated_first_then_owner_then_none():
    snap = os_.next_snapshot(os_.EMPTY, {"AAA": _row("Energy"), "NVDA": _row("Healthcare")}, T1)
    os_.install(snap)
    curated = {"NVDA": "Semiconductors"}
    assert os_.mapped_sector("NVDA", curated) == "Semiconductors"    # curated beats owner
    assert os_.mapped_sector("aaa", curated) == "Energy"             # CURRENT default
    assert os_.mapped_sector("ZZZ", curated) is None


def test_mapped_sector_explicit_map_overrides_current():
    os_.install(os_.next_snapshot(os_.EMPTY, {"AAA": _row("Energy")}, T1))
    assert os_.mapped_sector("AAA", {}, owner_map={"AAA": "Healthcare"}) == "Healthcare"
    assert os_.mapped_sector("AAA", {}, owner_map=None) is None


# ── T-V1: validate_set ───────────────────────────────────────────────────────

CURATED = {"NVDA": "Semiconductors"}


def _ok_kwargs(**over):
    kw = dict(curated=CURATED, is_fund=False, held_or_buying=True, set_via="system_trust")
    kw.update(over)
    return kw


def test_validate_set_ok():
    assert os_.validate_set("SNDK2", "Semiconductors", **_ok_kwargs()) == (True, "ok")
    assert os_.validate_set(" sndk2 ", "Energy", **_ok_kwargs(set_via="log_trade")) == (True, "ok")


@pytest.mark.parametrize("blank", [None, "", "  "])
def test_validate_set_refuses_a_blank_ticker(blank):
    ok, why = os_.validate_set(blank, "Energy", **_ok_kwargs())
    assert ok is False and why == "blank_ticker"


def test_validate_set_refuses_a_curated_ticker_whatever_the_case():
    for tk in ("NVDA", "nvda", " Nvda "):
        ok, why = os_.validate_set(tk, "Energy", **_ok_kwargs())
        assert (ok, why) == (False, "curated")


@pytest.mark.parametrize("label", ["Other", "Technology", "Financial Services", "", None, "energy"])
def test_validate_set_refuses_a_label_that_is_not_curated(label):
    ok, why = os_.validate_set("AAA", label, **_ok_kwargs())
    assert (ok, why) == (False, "not_curated_label")


def test_validate_set_refuses_a_fund():
    assert os_.validate_set("QQQ", "Energy", **_ok_kwargs(is_fund=True)) == (False, "fund")


def test_validate_set_refuses_a_name_neither_held_nor_being_bought():
    assert os_.validate_set("AAA", "Energy", **_ok_kwargs(held_or_buying=False)) == (False, "not_held")


@pytest.mark.parametrize("via", ["", None, "scanner", "SYSTEM_TRUST", "cron"])
def test_validate_set_refuses_a_bad_set_via(via):
    assert os_.validate_set("AAA", "Energy", **_ok_kwargs(set_via=via)) == (False, "bad_set_via")


def test_validate_set_reason_codes_are_distinct():
    reasons = {
        os_.validate_set("", "Energy", **_ok_kwargs())[1],
        os_.validate_set("NVDA", "Energy", **_ok_kwargs())[1],
        os_.validate_set("AAA", "Other", **_ok_kwargs())[1],
        os_.validate_set("AAA", "Energy", **_ok_kwargs(is_fund=True))[1],
        os_.validate_set("AAA", "Energy", **_ok_kwargs(held_or_buying=False))[1],
        os_.validate_set("AAA", "Energy", **_ok_kwargs(set_via="x"))[1],
    }
    assert len(reasons) == 6


# ── is_fund ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("holding,bundle,expected", [
    (ASSET_TYPE_ETF, ASSET_TYPE_STOCK, True),
    (ASSET_TYPE_STOCK, ASSET_TYPE_ETF, True),
    (ASSET_TYPE_ETF, ASSET_TYPE_ETF, True),
    (ASSET_TYPE_STOCK, ASSET_TYPE_STOCK, False),
    (None, None, False),
    (None, ASSET_TYPE_ETF, True),
    (" ETF ", None, True),
    ("", "", False),
])
def test_is_fund(holding, bundle, expected):
    assert os_.is_fund(holding, bundle) is expected


# ── should_read (C5: when a Streamlit run reads the table) ──────────────────

@pytest.mark.parametrize("view,page,refresh,expected", [
    (None, "🏠 Home", False, True),                 # the session's first run, any page
    (None, "📋 Watchlist", False, True),
    (None, "📖 User Guide", False, True),
    (True, "🏠 Home", False, False),                # read fine: never again by itself
    (True, "🩺 System Trust", False, False),
    (True, "📋 Watchlist", False, False),
    (False, "🏠 Home", False, True),                # last attempt failed: retry on these two
    (False, "🩺 System Trust", False, True),
    (False, "📋 Watchlist", False, False),          # ...and only these two
    (False, "📈 Analysis", False, False),
    (True, "🩺 System Trust", True, True),          # the Refresh checks press
    (False, "📋 Watchlist", True, True),
    (True, "🏠 Home", True, True),
])
def test_should_read(view, page, refresh, expected):
    assert os_.should_read(view, page, refresh) is expected


def test_should_read_has_no_timer_input():
    import inspect
    assert list(inspect.signature(os_.should_read).parameters) == ["view", "page", "refresh_pressed"]

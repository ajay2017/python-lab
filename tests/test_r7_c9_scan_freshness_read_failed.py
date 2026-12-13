"""R7 C9 (ScannerHydrateFailSilent): `scan_freshness.decide(read_failed=True)`
and every `why`-switching function reading "read_failed" as unknown, never as
"no saved scan yet"."""
from datetime import datetime
from zoneinfo import ZoneInfo

from stock_analyzer import scan_freshness as sf

ET = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 11, 11, 0, tzinfo=ET)          # Fri, post-open
GOOD = {"scanned_at": datetime(2026, 12, 11, 10, 0, tzinfo=ET).isoformat()}

BANNER = ("⏸ No new-position sizes: the saved scan couldn't be read. New picks "
          "return after a successful read, the next scan or a 🔄 Refresh Signals "
          "once the market is open.")


def test_read_failed_with_none_meta():
    d = sf.decide(None, NOW, read_failed=True)
    assert d["state"] == sf.STATE_UNKNOWN and d["why"] == "read_failed"
    assert d["scanned_at_et"] is None and d["scan_session"] is None


def test_read_failed_with_meta_lacking_scanned_at():
    assert sf.decide({}, NOW, read_failed=True)["why"] == "read_failed"
    assert sf.decide({"scanned_at": None}, NOW, read_failed=True)["why"] == "read_failed"
    assert sf.decide("junk", NOW, read_failed=True)["why"] == "read_failed"


def test_default_still_no_meta():
    assert sf.decide(None, NOW)["why"] == "no_meta"
    assert sf.decide(None, NOW, read_failed=False)["why"] == "no_meta"


def test_usable_meta_wins_over_read_failed():
    d = sf.decide(GOOD, NOW, read_failed=True)
    assert d == sf.decide(GOOD, NOW)
    assert d["state"] == sf.STATE_FRESH and d["why"] == "ok"


def test_unreadable_meta_stays_unreadable_with_read_failed():
    for meta in ({"scanned_at": "garbage"}, {"scanned_at": "2026-12-11"}):
        d = sf.decide(meta, NOW, read_failed=True)
        assert d["state"] == sf.STATE_UNKNOWN and d["why"] == "unreadable"


def test_hold_banner_read_failed_exact():
    d = sf.decide(None, NOW, read_failed=True)
    assert sf.hold_banner(d, NOW) == BANNER
    # same text before the slot / on a weekend: it never promises "today's scan"
    assert sf.hold_banner(d, datetime(2026, 12, 11, 8, 0, tzinfo=ET)) == BANNER
    assert sf.hold_banner(d, datetime(2026, 12, 12, 11, 0, tzinfo=ET)) == BANNER
    assert sf.hold_banner(d) == BANNER


def test_hold_banner_read_failed_distinct_from_no_meta_and_unreadable():
    nm = sf.hold_banner(sf.decide(None, NOW), NOW)
    un = sf.hold_banner(sf.decide({"scanned_at": "x"}, NOW), NOW)
    assert "no saved scan" in nm and "no saved scan" not in BANNER
    assert nm != BANNER and un != BANNER
    assert "couldn't be read" in BANNER


def test_hold_banner_read_failed_with_a_stray_scan_time_still_read_failed():
    d = dict(sf.decide(None, NOW, read_failed=True))
    d["scanned_at_et"] = datetime(2026, 12, 10, 10, 0, tzinfo=ET)
    assert sf.hold_banner(d, NOW) == BANNER


def test_priced_at_label_none_for_read_failed():
    assert sf.priced_at_label(sf.decide(None, NOW, read_failed=True)) is None


def test_signals_tooltip_none_for_read_failed():
    # no readable scan time: the caller's generic line, not a "no scan" claim
    assert sf.signals_tooltip(sf.decide(None, NOW, read_failed=True)) is None
    assert sf.signals_tooltip(sf.decide(None, NOW, read_failed=True), "cron") is None


def test_leads_wording_for_read_failed_never_claims_no_saved_scan():
    d = sf.decide(None, NOW, read_failed=True)
    assert sf.leads_heading(d, 3) == "Momentum leads — from the saved scan, not checked (3)"
    note = sf.leads_note(d)
    assert "no saved scan" not in note and "from the saved scan" in note


def test_should_replace_unaffected():
    assert sf.should_replace(None, GOOD) is True
    assert sf.should_replace(GOOD, None) is False

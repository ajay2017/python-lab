"""SectorSetInApp C0: the Yahoo-industry suggestion table (T-G1).

Pins every suggestion to the curated vocabulary and to the mapped names that
back it, so a re-curation that breaks a row fails here instead of leaving a
stale pre-fill (docs/plans/sector-set-in-app.md)."""
from stock_analyzer import industry_suggest as s
from stock_analyzer.portfolio import TICKER_SECTORS
from stock_analyzer.sector_vocab import CURATED_SECTORS


def test_table_size_owner_signed_2026_12_19():
    # 63 single-sector industries in the 2026-12-19 probe, minus the 5
    # owner-exception single names = 58 (owner 2026-12-19).
    assert len(s.INDUSTRY_TO_SECTOR) == 58


def test_every_suggestion_is_a_curated_sector():
    assert set(s.INDUSTRY_TO_SECTOR.values()) <= CURATED_SECTORS
    assert "Other" not in s.INDUSTRY_TO_SECTOR.values()


def test_every_evidence_ticker_is_still_curated_to_that_sector():
    for industry, sector in s.INDUSTRY_TO_SECTOR.items():
        tickers = s.EVIDENCE[industry]
        assert tickers, industry
        for t in tickers:
            assert TICKER_SECTORS.get(t) == sector, (industry, t, sector)


def test_keys_are_lower_case_and_stripped():
    for k in s.INDUSTRY_TO_SECTOR:
        assert k == k.strip().lower()


def test_no_suggestion_industries_stay_out():
    assert not (s.NO_SUGGESTION & set(s.INDUSTRY_TO_SECTOR))
    for ind in ("Software - Infrastructure", "Computer Hardware", "Uranium",
                "Gambling", "Auto Parts", "Advertising Agencies",
                "Electrical Equipment & Parts", "Aerospace & Defense",
                "Utilities - Regulated Electric",
                "Internet Content & Information", "Software - Application"):
        assert s.suggest(ind) is None, ind


def test_suggest_boundaries():
    assert s.suggest("Airlines") == "Industrials"
    assert s.suggest("  aIRLINES ") == "Industrials"
    assert s.suggest("Lodging") == "Consumer Tech"   # kept single-name, owner 2026-12-19
    assert s.suggest("Auto Manufacturers") == "EV & Auto"
    assert s.suggest(None) is None
    assert s.suggest("") is None
    assert s.suggest("   ") is None
    assert s.suggest("Some Industry Yahoo Adds Later") is None

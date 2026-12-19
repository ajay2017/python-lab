"""SectorSetInApp C1 (docs/plans/sector-set-in-app.md sections 2 and 5): the owner
step in the one sector resolver and in the readers that classify without it.

T-R1..R4 (`resolve_sector`), T-L1 (`sector_gate_context` label_source), the
`canonical_sector` and `investigator` readers, T-I1 (`build_portfolio_df` /
`sector_exposure`), T-D2 (the loosening proof: Grow Today), T-U1 / T-U2 (an
unpriced holding)."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import owner_sectors as os_
from stock_analyzer import portfolio as pf
from stock_analyzer.buy_check_state import UNPRICED_ALL, fit_state, unpriced_holdings
from stock_analyzer.constants import SECTOR_CEILING, UNCLASSIFIED_SECTOR
from stock_analyzer.portfolio import TICKER_SECTORS, resolve_sector
from stock_analyzer.sector_fit import gate_sector, sector_gate_context
from stock_analyzer.sector_labels import canonical_sector
from tests._held_stops import hs_for
from tests.conftest import find_item

UNCURATED = "ZZZUNCUR"          # a ticker guaranteed absent from TICKER_SECTORS
T1 = datetime(2026, 12, 18, 15, 58, tzinfo=ZoneInfo("America/New_York"))


def _install(mapping):
    """Install a successful read of `mapping` ({TICKER: sector}) as the process copy."""
    os_.install(os_.next_snapshot(
        os_.EMPTY, {k: {"sector": v, "set_via": "system_trust"} for k, v in mapping.items()}, T1))


def test_uncurated_test_ticker_really_is_uncurated():
    assert UNCURATED not in TICKER_SECTORS
    assert "NEW" not in TICKER_SECTORS


# ── T-R1 / T-R2 ──────────────────────────────────────────────────────────────

def test_curated_beats_owner():
    # an owner row can never move a curated name (code curation wins)
    assert resolve_sector("JPM", "Technology", owner_map={"JPM": "Energy"}) == TICKER_SECTORS["JPM"]
    _install({"JPM": "Energy"})
    assert resolve_sector("jpm") == TICKER_SECTORS["JPM"]


def test_owner_applies_to_an_uncurated_ticker():
    assert resolve_sector(UNCURATED, "Technology",
                          owner_map={UNCURATED: "Semiconductors"}) == "Semiconductors"


def test_owner_applies_through_the_installed_snapshot_by_default():
    _install({UNCURATED: "Semiconductors"})
    assert resolve_sector(UNCURATED, "Technology") == "Semiconductors"


def test_owner_beats_the_translated_and_the_raw_provider_label():
    _install({UNCURATED: "Healthcare"})
    assert resolve_sector(UNCURATED, "Financial Services") == "Healthcare"
    assert resolve_sector(UNCURATED, "Technology") == "Healthcare"
    assert resolve_sector(UNCURATED, "") == "Healthcare"
    assert resolve_sector(UNCURATED, None) == "Healthcare"


def test_owner_applies_with_no_provider_label_at_all():
    assert resolve_sector(UNCURATED, owner_map={UNCURATED: "Energy"}) == "Energy"


def test_another_ticker_is_untouched_by_an_owner_row():
    _install({UNCURATED: "Healthcare"})
    assert resolve_sector("ZZZOTHER", "Technology") == "Technology"


def test_explicit_owner_map_overrides_the_installed_one():
    _install({UNCURATED: "Healthcare"})
    assert resolve_sector(UNCURATED, "Technology", owner_map={UNCURATED: "Energy"}) == "Energy"
    assert resolve_sector(UNCURATED, "Technology", owner_map=None) == "Technology"


def test_a_pinned_snapshot_is_what_resolve_sector_sees():
    _install({UNCURATED: "Healthcare"})
    os_.pin_for_run(os_.next_snapshot(
        os_.EMPTY, {UNCURATED: {"sector": "Energy"}}, T1))
    assert resolve_sector(UNCURATED, "Technology") == "Energy"


# ── None and {} give exactly today's chain (vectors of test_sector_resolution_c3) ──

_C3_VECTORS = [
    ("Financial Services", "Financials"),
    ("  financial services ", "Financials"),
    ("Healthcare & Biotech", "Healthcare"),
    ("Basic Materials", "Materials"),
    ("Consumer Defensive", "Consumer Staples & Retail"),
    ("Technology", "Technology"),
    ("Communication Services", "Communication Services"),
    ("  Technology ", "Technology"),
    (None, UNCLASSIFIED_SECTOR),
    ("", UNCLASSIFIED_SECTOR),
    ("   ", UNCLASSIFIED_SECTOR),
    ("Watchlist", UNCLASSIFIED_SECTOR),
    ("nan", UNCLASSIFIED_SECTOR),
    ("Unknown", UNCLASSIFIED_SECTOR),
    ("Other", UNCLASSIFIED_SECTOR),
]


@pytest.mark.parametrize("raw,expected", _C3_VECTORS)
@pytest.mark.parametrize("owner_map", [None, {}], ids=["none-map", "empty-map"])
def test_none_and_empty_map_give_todays_chain(raw, expected, owner_map):
    assert resolve_sector(UNCURATED, raw, owner_map=owner_map) == expected


@pytest.mark.parametrize("raw,expected", _C3_VECTORS)
def test_nothing_installed_gives_todays_chain(raw, expected):
    assert os_.current_map() is None
    assert resolve_sector(UNCURATED, raw) == expected


@pytest.mark.parametrize("raw,expected", _C3_VECTORS)
def test_an_installed_empty_copy_gives_todays_chain(raw, expected):
    _install({})
    assert os_.current_map() == {}
    assert resolve_sector(UNCURATED, raw) == expected


def test_curated_ticker_still_wins_over_any_fallback_with_an_empty_copy():
    _install({})
    assert resolve_sector("JPM", "Technology") == TICKER_SECTORS["JPM"]
    assert resolve_sector("jpm", "Healthcare & Biotech") == TICKER_SECTORS["JPM"]


def test_resolve_sector_never_returns_literal_none_with_an_owner_map():
    assert resolve_sector(UNCURATED, None, owner_map={"OTHER": "Energy"}) != "None"


# ── T-R3: normalisation ──────────────────────────────────────────────────────

@pytest.mark.parametrize("typed,key", [
    (" zzzsndk ", "ZZZSNDK"),          # whitespace + case (SNDK itself is curated now)
    ("zzzbrk-b", "ZZZBRK-B"),          # share-class hyphen kept
    ("zzz660.ks", "ZZZ660.KS"),        # exchange suffix kept
])
def test_ticker_normalisation_is_strip_and_upper_only(typed, key):
    assert key not in TICKER_SECTORS
    assert resolve_sector(typed, "Technology", owner_map={key: "Energy"}) == "Energy"


def test_share_class_spelling_is_not_rewritten():
    assert resolve_sector("BRK.B", "Technology", owner_map={"BRK-B": "Financials"}) == "Technology"


# ── T-R4: a non-curated owner value is ignored ───────────────────────────────

@pytest.mark.parametrize("label", ["Other", "Technology", "Financial Services", "Retired Label"])
def test_a_non_curated_owner_value_is_ignored(label):
    assert resolve_sector(UNCURATED, "Financial Services",
                          owner_map={UNCURATED: label}) == "Financials"      # today's chain
    assert resolve_sector(UNCURATED, "Technology",
                          owner_map={UNCURATED: label}) == "Technology"
    assert resolve_sector(UNCURATED, None, owner_map={UNCURATED: label}) == UNCLASSIFIED_SECTOR


# ── T-L1: sector_gate_context label_source ───────────────────────────────────

def test_label_source_owner_for_an_owner_set_uncurated_ticker():
    _install({UNCURATED: "Semiconductors"})
    ctx = sector_gate_context(UNCURATED, "Technology", None)
    assert ctx["label_source"] == "owner"
    assert ctx["sector"] == "Semiconductors"
    assert ctx["classified"] is True
    assert ctx["provider_label"] == "Technology"          # still reported, never used for the sector


def test_label_source_owner_with_no_provider_label():
    _install({UNCURATED: "Energy"})
    ctx = sector_gate_context(UNCURATED, None, None)
    assert ctx["label_source"] == "owner" and ctx["classified"] is True
    assert ctx["sector"] == "Energy" and ctx["provider_label"] is None


def test_label_source_owner_beats_translated_when_both_would_apply():
    _install({UNCURATED: "Healthcare"})
    ctx = sector_gate_context(UNCURATED, "Financial Services", None)
    assert ctx["label_source"] == "owner" and ctx["sector"] == "Healthcare"


def test_label_source_owner_weight_sums_the_owner_sector():
    _install({UNCURATED: "Semiconductors"})
    port_df = pd.DataFrame([{"Ticker": "NVDA", "Sector": "Semiconductors", "Weight (%)": 12.0},
                            {"Ticker": "JPM", "Sector": "Financials", "Weight (%)": 30.0}])
    ctx = sector_gate_context(UNCURATED, "Technology", port_df)
    assert ctx["weight_pct"] == pytest.approx(12.0)


def test_label_source_curated_translated_provider_none_are_unchanged_with_a_copy_installed():
    _install({UNCURATED: "Healthcare"})                    # a row for some OTHER ticker is irrelevant
    assert sector_gate_context("JPM", "Technology", None)["label_source"] == "curated"
    assert sector_gate_context("ZZZOTHER", " Financial Services ", None)["label_source"] == "translated"
    assert sector_gate_context("ZZZOTHER", "Technology", None)["label_source"] == "provider"
    assert sector_gate_context("ZZZOTHER", "Watchlist", None)["label_source"] == "none"


@pytest.mark.parametrize("owner_map", [None, {}])
def test_label_source_is_todays_with_no_usable_owner_row(owner_map):
    if owner_map is not None:
        _install(owner_map)
    assert sector_gate_context("JPM", "Technology", None)["label_source"] == "curated"
    assert sector_gate_context(UNCURATED, "Financial Services", None)["label_source"] == "translated"
    assert sector_gate_context(UNCURATED, "Technology", None)["label_source"] == "provider"
    assert sector_gate_context(UNCURATED, None, None)["label_source"] == "none"


def test_a_stale_owner_label_does_not_claim_the_owner_source():
    _install({UNCURATED: "Retired Label"})
    ctx = sector_gate_context(UNCURATED, "Technology", None)
    assert ctx["label_source"] == "provider" and ctx["sector"] == "Technology"


def test_gate_sector_follows_the_owner_step():
    _install({UNCURATED: "Energy"})
    assert gate_sector(UNCURATED, row_label="Watchlist", provider_sector="Technology") == "Energy"
    assert gate_sector("JPM", provider_sector="Technology") == TICKER_SECTORS["JPM"]


# ── canonical_sector: curated -> owner -> alias -> placeholder -> raw ─────────

def test_canonical_sector_owner_step():
    _install({UNCURATED: "Energy"})
    assert canonical_sector(UNCURATED, "Technology") == "Energy"
    assert canonical_sector(" " + UNCURATED.lower() + " ", "Watchlist") == "Energy"
    assert canonical_sector(UNCURATED, None) == "Energy"
    assert canonical_sector("JPM", "Technology") == TICKER_SECTORS["JPM"]   # curated first


def test_canonical_sector_ignores_a_stale_owner_label():
    _install({UNCURATED: "Retired Label"})
    assert canonical_sector(UNCURATED, "Financial Services") == "Financials"
    assert canonical_sector(UNCURATED, "Watchlist") == UNCLASSIFIED_SECTOR


@pytest.mark.parametrize("copy", [None, {}])
@pytest.mark.parametrize("stored,expected", [
    ("Financial Services", "Financials"), ("Technology", "Technology"),
    ("Watchlist", UNCLASSIFIED_SECTOR), (None, UNCLASSIFIED_SECTOR), ("  Foo ", "Foo"),
])
def test_canonical_sector_is_todays_chain_without_an_owner_row(copy, stored, expected):
    if copy is not None:
        _install(copy)
    assert canonical_sector(UNCURATED, stored) == expected


# ── investigator ticker_sectors adapter ──────────────────────────────────────

def test_investigator_adapter_merges_owner_under_curated_and_lists_owner_set():
    from stock_analyzer.investigator import _adapt_ticker_sectors
    _install({UNCURATED: "Energy", "JPM": "Healthcare"})
    out = _adapt_ticker_sectors({})
    sectors = out["ticker_sectors"]
    assert sectors[UNCURATED] == "Energy"
    assert sectors["JPM"] == TICKER_SECTORS["JPM"]          # curated wins
    assert set(TICKER_SECTORS) <= set(sectors)
    assert out["owner_set"] == [UNCURATED]                  # owner-ONLY tickers, sorted
    assert out["owner_sectors_read"] is True


def test_investigator_adapter_owner_set_is_sorted_and_skips_stale_labels():
    from stock_analyzer.investigator import _adapt_ticker_sectors
    _install({"ZZZB": "Energy", "ZZZA": "Healthcare", "ZZZC": "Retired Label"})
    out = _adapt_ticker_sectors({})
    assert out["owner_set"] == ["ZZZA", "ZZZB"]
    assert "ZZZC" not in out["ticker_sectors"]


def test_investigator_adapter_with_no_map_is_todays_curated_dict_and_flags_the_read():
    from stock_analyzer.investigator import _adapt_ticker_sectors
    out = _adapt_ticker_sectors({})
    assert out["ticker_sectors"] == dict(TICKER_SECTORS)
    assert out["owner_set"] == []
    assert out["owner_sectors_read"] is False


def test_investigator_adapter_with_an_empty_copy_reads_true_and_adds_nothing():
    from stock_analyzer.investigator import _adapt_ticker_sectors
    _install({})
    out = _adapt_ticker_sectors({})
    assert out["ticker_sectors"] == dict(TICKER_SECTORS)
    assert out["owner_set"] == [] and out["owner_sectors_read"] is True


# ── T-I1: the book classifies an owner-set holding into the owner sector ─────

def _book(extra_loaded_sector="Technology"):
    holdings = [{"Ticker": "NVDA", "Shares": 10, "Avg Cost ($)": 80.0},
                {"Ticker": UNCURATED, "Shares": 10, "Avg Cost ($)": 80.0},
                {"Ticker": "JPM", "Shares": 10, "Avg Cost ($)": 80.0}]
    loaded = {t: {"current_price": 100.0, "stop": 90.0, "atr": 3.0,
                  "sector": extra_loaded_sector, "rec": {"icon": "G", "label": "Buy"},
                  "total": 70}
              for t in ("NVDA", UNCURATED, "JPM")}
    return pf.build_portfolio_df(holdings, loaded, held_stops=hs_for(loaded))


def test_i1_owner_set_holding_weight_lands_in_the_owner_sector():
    _install({UNCURATED: "Semiconductors"})
    df = _book()
    sec = dict(zip(df["Ticker"], df["Sector"]))
    assert sec == {"NVDA": "Semiconductors", UNCURATED: "Semiconductors", "JPM": "Financials"}
    exp = pf.sector_exposure(df).set_index("Sector")
    assert exp.loc["Semiconductors", "Pct"] == pytest.approx(66.7)
    assert exp.loc["Financials", "Pct"] == pytest.approx(33.3)
    assert "Technology" not in exp.index


@pytest.mark.parametrize("copy", [None, {}])
def test_i1_with_no_owner_row_the_holding_keeps_its_provider_label(copy):
    if copy is not None:
        _install(copy)
    df = _book()
    sec = dict(zip(df["Ticker"], df["Sector"]))
    assert sec[UNCURATED] == "Technology"
    assert pf.sector_exposure(df).set_index("Sector").loc["Technology", "Pct"] == pytest.approx(33.3)


def test_i1_owner_sector_can_trip_the_cap_the_provider_label_never_could():
    # the point of the feature: the same book reads over the ceiling once classified
    _install({UNCURATED: "Semiconductors"})
    over = pf.sector_exposure(_book()).set_index("Sector").loc["Semiconductors", "Pct"]
    _install({})
    assert pf.sector_exposure(_book()).set_index("Sector").loc["Technology", "Pct"] < over
    assert over >= SECTOR_CEILING


# ── T-D2: the loosening proof (Grow Today, macro unknown-sector hold) ─────────

def _grow(sector_label, events=("Employment",)):
    from tests.test_macro_sector_gate import _grow as _g
    return _g(sector_label, list(events))


def test_d2_provider_technology_is_held_as_macro_unknown_with_no_owner_map():
    assert os_.current_map() is None
    grow = _grow("Technology")
    item = find_item(grow["sector_unknown_picks"], "NEW")
    assert item is not None and item["basis"] == "macro_unknown"
    assert find_item(grow["new_picks"], "NEW") is None


def test_d2_provider_technology_is_held_the_same_with_an_empty_owner_map():
    _install({})
    item = find_item(_grow("Technology")["sector_unknown_picks"], "NEW")
    assert item is not None and item["basis"] == "macro_unknown"


def test_d2_owner_sector_ends_the_unknown_hold_and_the_real_gate_runs():
    # Financials has an Employment (NFP) block: the pick is now a G-07 block, a
    # decided answer, NOT "the macro check couldn't run"
    _install({"NEW": "Financials"})
    grow = _grow("Technology")
    assert find_item(grow["sector_unknown_picks"], "NEW") is None
    item = find_item(grow["macro_blocked_picks"], "NEW")
    assert item is not None and item["gate_id"] == "G-07" and item["sector"] == "Financials"
    assert find_item(grow["new_picks"], "NEW") is None


def test_d2_owner_sector_with_no_block_lets_the_pick_through_the_macro_check():
    _install({"NEW": "Healthcare"})                       # Employment impact 1: not blocked
    grow = _grow("Technology")
    assert find_item(grow["sector_unknown_picks"], "NEW") is None
    assert find_item(grow["macro_blocked_picks"], "NEW") is None
    assert find_item(grow["new_picks"], "NEW") is not None


def test_d2_a_stale_owner_label_does_not_loosen_the_hold():
    _install({"NEW": "Retired Label"})
    item = find_item(_grow("Technology")["sector_unknown_picks"], "NEW")
    assert item is not None and item["basis"] == "macro_unknown"


def test_d2_decide_level_equivalent():
    # the narrowest form of the same proof: macro_sector_gate.decide on the label
    # gate_sector returns
    from datetime import date
    from stock_analyzer import macro_sector_gate as msg
    from stock_analyzer.entry_eligibility import macro_block_map
    from stock_analyzer.macro_calendar import HIGH
    ev = [{"impact": HIGH, "date": "2026-11-06", "category": "Employment",
           "event": "Non-Farm Payrolls"}]
    bm = macro_block_map(ev, date(2026, 11, 3), datetime(2026, 11, 3, 11, 0))
    assert msg.decide(gate_sector("NEW", provider_sector="Technology"), bm)["state"] == "unknown"
    _install({"NEW": "Financials"})
    assert msg.decide(gate_sector("NEW", provider_sector="Technology"), bm)["state"] == "blocked"


# ── T-U1 / T-U2: an unpriced holding counts toward its own sector ────────────

_PRICED = pd.DataFrame([{"Ticker": "NVDA", "Price": 100.0}])
_UNPRICED_ROWS = [{"Ticker": "NVDA", "Shares": 5}, {"Ticker": UNCURATED, "Shares": 5}]


def test_u1_an_owner_set_unpriced_holding_counts_toward_its_own_sector_only():
    _install({UNCURATED: "Energy"})
    assert unpriced_holdings(_UNPRICED_ROWS, _PRICED) == {UNCURATED: "Energy"}
    fit = fit_state(_UNPRICED_ROWS, _PRICED)
    assert fit["state"] == "ready" and fit["unpriced_sectors"] == {"Energy"}


@pytest.mark.parametrize("copy", [None, {}])
def test_u2_with_no_owner_row_an_unpriced_uncurated_holding_is_unpriced_all(copy):
    if copy is not None:
        _install(copy)
    assert unpriced_holdings(_UNPRICED_ROWS, _PRICED) == {UNCURATED: UNPRICED_ALL}
    assert fit_state(_UNPRICED_ROWS, _PRICED)["unpriced_sectors"] == {UNPRICED_ALL}


def test_u2_a_stale_owner_label_leaves_an_unpriced_holding_unpriced_all():
    _install({UNCURATED: "Retired Label"})
    assert unpriced_holdings(_UNPRICED_ROWS, _PRICED) == {UNCURATED: UNPRICED_ALL}

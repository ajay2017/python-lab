"""SectorSetInApp C3: the pure decisions behind 🩺 System Trust ⑦, the failed-read
notice, the Remove confirm, the Log Trade prompt and the weight preview
(stock_analyzer/sector_coverage.py; docs/plans/sector-set-in-app.md sections 3-6).

Every test passes its own `curated` map, so none depends on the real
`portfolio.TICKER_SECTORS` contents.
"""
from __future__ import annotations

from datetime import datetime

import pandas as pd
import pytest

from stock_analyzer import constants, data_maintenance as dm, owner_sectors, sector_coverage as sc
from stock_analyzer.market_time import ET
from stock_analyzer.sector_vocab import CURATED_SECTORS

CURATED = {"MSFT": "AI & Cloud", "NVDA": "Semiconductors"}
NOW = ET.localize(datetime(2026, 12, 19, 10, 30))          # Sat Dec 19 2026, 10:30 ET


def _ok_snap(rows=None, at=NOW):
    rows = rows or {}
    return owner_sectors.next_snapshot(
        owner_sectors.EMPTY,
        {tk: {"sector": s, "set_via": "system_trust", "created_at": "2026-12-19T15:12:00+00:00"}
         for tk, s in rows.items()}, at)


def _stale_snap(rows=None, at=NOW):
    return owner_sectors.next_snapshot(_ok_snap(rows, at), None, at)


def _no_copy_snap():
    return owner_sectors.next_snapshot(owner_sectors.EMPTY, None, NOW)


def _classify(held, *, owner=None, labels=None, assets=None, snap=None):
    return sc.classify_held(
        held, asset_types=assets or {}, provider_labels=labels or {},
        owner_snap=snap if snap is not None else _ok_snap(owner), curated=CURATED)


def _by(entries):
    return {e["ticker"]: e for e in entries}


# ── T-C1: categories ─────────────────────────────────────────────────────────
def test_curated_name():
    e = _by(_classify({"MSFT"}))["MSFT"]
    assert e["category"] == "curated" and e["resolved_sector"] == "AI & Cloud"
    assert e["held"] is True and e["suggestion"] is None and e["owner_sector"] is None


def test_curated_and_owner_agree():
    e = _by(_classify({"MSFT"}, owner={"MSFT": "AI & Cloud"}))["MSFT"]
    assert e["category"] == "curated_owner_agree" and e["resolved_sector"] == "AI & Cloud"
    assert e["owner_sector"] == "AI & Cloud"


def test_curated_and_owner_disagree_curated_wins():
    e = _by(_classify({"MSFT"}, owner={"MSFT": "Enterprise Tech"}))["MSFT"]
    assert e["category"] == "curated_owner_disagree"
    assert e["resolved_sector"] == "AI & Cloud" and e["owner_sector"] == "Enterprise Tech"


def test_owner_set_name_has_no_suggestion():
    e = _by(_classify({"DAL"}, owner={"DAL": "Industrials"},
                      labels={"DAL": {"sector": "Industrials", "industry": "Airlines"}}))["DAL"]
    assert e["category"] == "owner" and e["resolved_sector"] == "Industrials"
    assert e["suggestion"] is None


def test_translated_provider_label_and_suggestion():
    e = _by(_classify({"DAL"}, labels={"DAL": {"sector": "Industrials", "industry": "Airlines"}}))["DAL"]
    assert e["category"] == "translated" and e["resolved_sector"] == "Industrials"
    assert e["provider_sector"] == "Industrials" and e["provider_industry"] == "Airlines"
    assert e["suggestion"] == "Industrials"


def test_translated_through_the_vocab_table():
    e = _by(_classify({"ENVA"}, labels={"ENVA": {"sector": "Financial Services", "industry": None}}))["ENVA"]
    assert e["category"] == "translated" and e["resolved_sector"] == "Financials"
    assert e["suggestion"] is None                     # no industry -> no suggestion


def test_raw_provider_label_with_no_suggestion_for_a_split_industry():
    e = _by(_classify({"WDC"}, labels={"WDC": {"sector": "Technology", "industry": "Computer Hardware"}}))["WDC"]
    assert e["category"] == "raw" and e["resolved_sector"] == "Technology"
    assert e["suggestion"] is None


def test_raw_label_with_a_suggestion():
    e = _by(_classify({"LCID"}, labels={"LCID": {"sector": "Consumer Cyclical",
                                                  "industry": "Auto Manufacturers"}}))["LCID"]
    assert e["category"] == "raw" and e["suggestion"] == "EV & Auto"


@pytest.mark.parametrize("label", [None, "", "nan", "Unknown", "Watchlist", "Other"])
def test_other_when_there_is_no_usable_label(label):
    e = _by(_classify({"ZZZ"}, labels={"ZZZ": {"sector": label, "industry": None}}))["ZZZ"]
    assert e["category"] == "other" and e["resolved_sector"] == constants.UNCLASSIFIED_SECTOR
    assert e["provider_sector"] is None


def test_other_when_no_provider_entry_at_all():
    assert _by(_classify({"ZZZ"}))["ZZZ"]["category"] == "other"


def test_fund_from_the_holdings_asset_type_gets_no_suggestion():
    e = _by(_classify({"QQQM"}, assets={"QQQM": "etf"},
                      labels={"QQQM": {"sector": None, "industry": "Asset Management"}}))["QQQM"]
    assert e["category"] == "fund" and e["suggestion"] is None


def test_fund_from_the_bundle_asset_type():
    e = _by(_classify({"QQQM"}, labels={"QQQM": {"sector": None, "industry": None,
                                                 "asset_type": "etf"}}))["QQQM"]
    assert e["category"] == "fund"


def test_absent_asset_type_reads_stock_not_fund():
    assert _by(_classify({"ZZZ"}, assets={}))["ZZZ"]["category"] == "other"


def test_owner_row_with_a_label_that_is_not_curated_is_invalid():
    e = _by(_classify({"DAL"}, owner={"DAL": "Aviation"},
                      labels={"DAL": {"sector": "Industrials", "industry": "Airlines"}}))["DAL"]
    assert e["category"] == "owner_invalid" and e["owner_sector"] == "Aviation"
    assert e["resolved_sector"] == "Industrials" and e["suggestion"] is None


def test_not_held_owner_rows_get_an_entry_each():
    out = _by(_classify({"MSFT"}, owner={"DAL": "Industrials", "NVDA": "Energy", "OLD": "Aviation",
                                         "MSFT": "AI & Cloud"}))
    assert out["DAL"]["category"] == "owner" and out["DAL"]["held"] is False
    assert out["NVDA"]["category"] == "curated_owner_disagree" and out["NVDA"]["held"] is False
    assert out["OLD"]["category"] == "owner_invalid" and out["OLD"]["held"] is False
    assert out["MSFT"]["held"] is True
    assert out["DAL"]["provider_sector"] is None and out["DAL"]["suggestion"] is None


def test_tickers_are_normalised_and_one_entry_per_name():
    out = sc.classify_held([" msft ", "MSFT", "", None], asset_types={}, provider_labels={},
                           owner_snap=_ok_snap(), curated=CURATED)
    assert [e["ticker"] for e in out] == ["MSFT"]


def test_no_copy_means_owner_rows_are_not_applied():
    e = _by(_classify({"DAL"}, snap=_no_copy_snap(),
                      labels={"DAL": {"sector": "Industrials", "industry": "Airlines"}}))["DAL"]
    assert e["category"] == "translated" and e["owner_sector"] is None


def test_entry_keys():
    e = _classify({"MSFT"})[0]
    assert set(e) == {"ticker", "category", "resolved_sector", "provider_sector",
                      "provider_industry", "owner_sector", "suggestion", "held"}


# ── T-C2..C7: the ⑦ row ──────────────────────────────────────────────────────
def _row(held, *, owner=None, labels=None, assets=None, snap=None, held_known=True):
    snap = snap if snap is not None else _ok_snap(owner)
    entries = sc.classify_held(held, asset_types=assets or {}, provider_labels=labels or {},
                               owner_snap=snap, curated=CURATED)
    return sc.check_row(entries, snap, held_known)


def test_row_shape_and_key():
    r = _row({"MSFT"})
    assert r["key"] == "unmapped_sectors" and r["label"] == "Held tickers with no curated sector"
    assert set(r) == {"key", "label", "severity", "detail", "count"}


def test_held_unknown_is_unknown_with_the_old_text():
    r = _row(set(), held_known=False)
    assert r["severity"] == "unknown" and "wasn't checked" in r["detail"]
    assert r["key"] == "unmapped_sectors"


def test_held_unknown_beats_everything_else():
    assert _row({"MSFT"}, snap=_no_copy_snap(), held_known=False)["severity"] == "unknown"


@pytest.mark.parametrize("snap_factory", [_stale_snap, lambda: _no_copy_snap(),
                                          lambda: owner_sectors.EMPTY])
def test_a_status_that_is_not_ok_is_never_ok(snap_factory):
    # every name curated, nothing to warn about: still "unknown", never "ok"
    r = _row({"MSFT", "NVDA"}, snap=snap_factory())
    assert r["severity"] == "unknown"


def test_unknown_stale_copy_text_names_the_read_time():
    r = _row({"MSFT"}, snap=_stale_snap(at=ET.localize(datetime(2026, 12, 18, 15, 58))))
    assert "Fri Dec 18, 3:58 PM ET" in r["detail"] and "couldn't be read" in r["detail"]


def test_unknown_no_copy_and_not_loaded_text():
    assert "no earlier copy" in _row({"MSFT"}, snap=_no_copy_snap())["detail"]
    assert "haven't been read" in _row({"MSFT"}, snap=owner_sectors.EMPTY)["detail"]


def test_unknown_row_still_counts_the_warn_names():
    r = _row({"MSFT", "ZZZ"}, snap=_no_copy_snap())
    assert r["severity"] == "unknown" and r["count"] == 1 and "ZZZ" in r["detail"]


def test_all_curated_is_ok_and_counts_zero():
    r = _row({"MSFT", "NVDA"})
    assert r["severity"] == "ok" and r["count"] == 0
    assert "all 2 held ticker(s) have a sector" in r["detail"] and "2 on the app's map" in r["detail"]


def test_empty_book_is_ok():
    assert _row(set())["severity"] == "ok"


@pytest.mark.parametrize("held,owner,labels", [
    ({"DAL"}, None, {"DAL": {"sector": "Industrials", "industry": "Airlines"}}),       # translated
    ({"WDC"}, None, {"WDC": {"sector": "Technology", "industry": None}}),              # raw
    ({"ZZZ"}, None, {}),                                                               # other
    ({"MSFT"}, {"MSFT": "Energy"}, None),                                              # disagree
    ({"DAL"}, {"DAL": "Aviation"}, None),                                              # invalid
    (set(), {"NVDA": "Energy"}, None),                                                 # not-held disagree
    (set(), {"OLD": "Aviation"}, None),                                                # not-held invalid
])
def test_each_warn_category_warns(held, owner, labels):
    r = _row(held, owner=owner, labels=labels)
    assert r["severity"] == "warn" and r["count"] == 1


@pytest.mark.parametrize("held,owner,assets", [
    ({"MSFT"}, None, None),
    ({"MSFT"}, {"MSFT": "AI & Cloud"}, None),         # agree
    ({"DAL"}, {"DAL": "Industrials"}, None),          # owner-set
    ({"QQQM"}, None, {"QQQM": "etf"}),                # fund
    (set(), {"OLD": "Industrials"}, None),            # not-held owner row, valid
])
def test_ok_categories_stay_ok(held, owner, assets):
    r = _row(held, owner=owner, assets=assets)
    assert r["severity"] == "ok" and r["count"] == 0


def test_a_fund_never_makes_the_row_warn_but_is_listed():
    r = _row({"MSFT", "QQQM"}, assets={"QQQM": "etf"})
    assert r["severity"] == "ok" and r["count"] == 0
    assert "QQQM" in r["detail"] and "fund" in r["detail"]


def test_ok_detail_lists_what_the_owner_set_and_the_agreeing_names():
    r = _row({"MSFT", "NVDA", "DAL", "LCID"}, owner={"DAL": "Industrials", "LCID": "EV & Auto",
                                                      "MSFT": "AI & Cloud", "OLD": "Energy"})
    d = r["detail"]
    assert r["severity"] == "ok"
    assert "all 4 held ticker(s) have a sector" in d
    assert "2 set by you (DAL, LCID)" in d
    assert "MSFT is now on the app's map" in d
    assert "OLD" in d and "not held" in d


def test_warn_detail_follows_the_mockup():
    r = _row({"DAL", "LCID", "WDC", "MSFT"}, labels={
        "DAL": {"sector": "Industrials", "industry": "Airlines"},
        "LCID": {"sector": "Consumer Cyclical", "industry": "Auto Manufacturers"},
        "WDC": {"sector": "Technology", "industry": "Computer Hardware"}})
    d = r["detail"]
    assert r["severity"] == "warn" and r["count"] == 3
    assert "3 held ticker(s) are not on the app's sector map: DAL, LCID, WDC" in d
    assert "DAL counts as Industrials from Yahoo's label" in d
    assert "Setting it keeps it there if Yahoo's label changes" in d
    assert 'LCID ("Consumer Cyclical") and WDC ("Technology")' in d
    assert "one-name bucket" in d and "sector-keyed macro event" in d
    assert "35%" in d                                   # the real constant, formatted


def test_warn_detail_other_and_disagree_and_invalid_text():
    d = _row({"ZZZ", "MSFT", "DAL"}, owner={"MSFT": "Enterprise Tech", "DAL": "Aviation"},
             labels={"DAL": {"sector": "Industrials", "industry": None}})["detail"]
    assert 'ZZZ' in d and '"Other"' in d
    assert "MSFT: the app's map now says AI & Cloud; you set Enterprise Tech" in d
    assert "Your entry is kept until you remove it" in d
    assert 'DAL: your saved sector "Aviation" is no longer one of the app\'s sectors' in d


def test_warn_detail_caps_the_name_list():
    held = {f"ZZZ{i:02d}" for i in range(20)}
    r = _row(held)
    assert r["count"] == 20 and "+5 more" in r["detail"]


def test_warn_detail_singular_raw_wording():
    d = _row({"WDC"}, labels={"WDC": {"sector": "Technology", "industry": None}})["detail"]
    assert "1 held ticker(s)" in d and "it is a one-name bucket" in d


def test_row_detail_text_has_no_html():
    d = _row({"A&B"}, labels={"A&B": {"sector": "<b>Tech</b>", "industry": None}})["detail"]
    assert "&amp;" not in d and "&lt;" not in d          # escaping is the sink's job


# ── constants are never written as literals ──────────────────────────────────
def _patched(monkeypatch):
    monkeypatch.setattr(constants, "SECTOR_CEILING", 41.0)
    monkeypatch.setattr(constants, "MACRO_BROAD_EXPOSURE_PCT", 73.0)


def _no_literals(text):
    assert "35%" not in text and "60%" not in text, text


def test_no_literal_percentages_anywhere_in_the_text(monkeypatch):
    _patched(monkeypatch)
    labels = {"DAL": {"sector": "Industrials", "industry": "Airlines"},
              "WDC": {"sector": "Technology", "industry": None},
              "LCID": {"sector": "Consumer Cyclical", "industry": None}}
    assert "41%" in _row({"WDC"}, labels=labels)["detail"]
    for held in ({"DAL", "WDC", "LCID", "ZZZ"}, {"MSFT"}):
        for snap in (_ok_snap(), _stale_snap({"DAL": "Industrials"}), _no_copy_snap(), owner_sectors.EMPTY):
            _no_literals(_row(held, labels=labels, snap=snap)["detail"])
    entries = {e["ticker"]: e for e in _classify({"DAL", "WDC", "ZZZ"}, snap=_no_copy_snap(), labels=labels)}
    _no_literals(sc.failed_read_notice(_no_copy_snap(), ["DAL", "WDC", "ZZZ"], entries, NOW))
    for cat, fb in (("raw", "Technology"), ("other", None), ("translated", "Industrials"),
                    ("translated", "Semiconductors"), ("curated", None), ("weird", None)):
        _no_literals(sc.remove_confirm_text("WDC", "Semiconductors", cat, fb))
    for lab in ({"sector": "Technology", "industry": None}, {"sector": None, "industry": None},
                {"sector": "Industrials", "industry": "Airlines"}, None):
        p = sc.log_trade_prompt("BUY", "WDC", curated=CURATED, owner_snap=_ok_snap(), fund=False, provider=lab)
        _no_literals(p["text"] + p.get("suggest_note", ""))
    cap = sc.loosening_caption()
    _no_literals(cap)
    assert "41%" in cap and "73%" in cap
    df = pd.DataFrame({"Ticker": ["A", "B"], "Sector": ["Energy", "Utilities"], "Market Value": [60.0, 40.0]})
    txt = sc.weight_preview("B", "Energy", df)
    assert "41% sector cap" in txt
    _no_literals(txt)


# ── T-N1..N4: the failed-read notice ─────────────────────────────────────────
def _fb(entries):
    return {e["ticker"]: e for e in entries}


def test_notice_none_when_ok_or_not_loaded_or_nothing_in_scope():
    assert sc.failed_read_notice(_ok_snap(), ["DAL"], {}, NOW) is None
    assert sc.failed_read_notice(owner_sectors.EMPTY, ["DAL"], {}, NOW) is None
    assert sc.failed_read_notice(_stale_snap({"DAL": "Industrials"}), [], {}, NOW) is None
    assert sc.failed_read_notice(_no_copy_snap(), [], {}, NOW) is None
    assert sc.failed_read_notice(_no_copy_snap(), None, {}, NOW) is None


def test_stale_copy_read_today_shows_the_clock_only():
    snap = _stale_snap({"DAL": "Industrials", "LCID": "EV & Auto", "ZZZ": "Energy"},
                       at=ET.localize(datetime(2026, 12, 19, 9, 41)))
    t = sc.failed_read_notice(snap, ["LCID", "DAL"], {}, NOW)
    assert "Your own sector settings couldn't be read just now." in t
    assert "the copy it read at 9:41 AM ET" in t
    assert "(DAL Industrials, LCID EV & Auto)" in t and "ZZZ" not in t
    assert "Dec 19" not in t


def test_t_t1_a_copy_read_friday_viewed_saturday_shows_the_date():
    snap = _stale_snap({"DAL": "Industrials"}, at=ET.localize(datetime(2026, 12, 18, 15, 58)))
    t = sc.failed_read_notice(snap, ["DAL"], {}, NOW)            # NOW is Saturday
    assert "the copy it read at Fri Dec 18, 3:58 PM ET" in t


def test_stale_copy_day_is_compared_in_eastern_time():
    # 2026-12-19 00:30 ET is still Dec 19 in ET (05:30 UTC); viewed at 23:50 ET Dec 18 it is "tomorrow"
    snap = _stale_snap({"DAL": "Industrials"}, at=ET.localize(datetime(2026, 12, 19, 0, 30)))
    late_fri = ET.localize(datetime(2026, 12, 18, 23, 50))
    assert "Sat Dec 19, 12:30 AM ET" in sc.failed_read_notice(snap, ["DAL"], {}, late_fri)


def test_stale_copy_with_no_in_scope_name_in_it_omits_the_list():
    t = sc.failed_read_notice(_stale_snap({"OTHER": "Energy"}), ["DAL"], {}, NOW)
    assert t is not None and "(" not in t and t.endswith(".")


def test_no_copy_names_each_names_fallback():
    labels = {"DAL": {"sector": "Industrials", "industry": None},
              "LCID": {"sector": "Consumer Cyclical", "industry": None},
              "WDC": {"sector": "Technology", "industry": None}}
    snap = _no_copy_snap()
    fb = _fb(_classify({"DAL", "LCID", "WDC", "ZZZ"}, snap=snap, labels=labels))
    t = sc.failed_read_notice(snap, ["DAL", "LCID", "WDC", "ZZZ"], fb, NOW)
    assert "and there is no earlier copy" in t
    assert "DAL counts as Industrials from Yahoo's label" in t
    assert 'LCID ("Consumer Cyclical") and WDC ("Technology") are one-name buckets' in t
    assert "held back before a sector-keyed macro event" in t
    assert "ZZZ" in t and "held back from new buys" in t


def test_no_copy_single_raw_name_is_singular():
    snap = _no_copy_snap()
    fb = _fb(_classify({"WDC"}, snap=snap, labels={"WDC": {"sector": "Technology", "industry": None}}))
    t = sc.failed_read_notice(snap, ["WDC"], fb, NOW)
    assert 'WDC ("Technology") is a one-name bucket' in t


def test_no_copy_without_fallback_info_still_says_something():
    t = sc.failed_read_notice(_no_copy_snap(), ["DAL"], {}, NOW)
    assert t is not None and "no earlier copy" in t and "Yahoo's label" in t


# ── T-X1..X5: the Remove confirm ─────────────────────────────────────────────
def test_x1_fallback_to_the_same_sector_changes_nothing_today():
    t = sc.remove_confirm_text("DAL", "Industrials", "translated", "Industrials")
    assert t.startswith("Remove DAL's sector (Industrials)?")
    assert "DAL goes back to Industrials from Yahoo's label; nothing else changes today." in t


def test_x2_fallback_to_a_different_sector_names_both_and_says_the_share_drops():
    t = sc.remove_confirm_text("WDC", "Semiconductors", "translated", "Industrials")
    assert "WDC goes back to Industrials from Yahoo's label" in t
    assert "Semiconductors' share drops by WDC's weight" in t and "Industrials" in t


def test_x3_raw_fallback_is_the_mockup_text():
    t = sc.remove_confirm_text("WDC", "Semiconductors", "raw", "Technology")
    assert t == (
        "Remove WDC's sector (Semiconductors)? WDC goes back to Yahoo's label \"Technology\": a one-name "
        "bucket for the 35% sector cap, held back from new buys before a sector-keyed macro event. "
        "Semiconductors' share drops by WDC's weight, so a cap or macro check on Semiconductors can loosen.")


def test_x4_other_fallback():
    t = sc.remove_confirm_text("ZZZ", "Energy", "other", None)
    assert '"Other"' in t and "held back from new buys" in t
    assert "Energy' share drops by ZZZ's weight" in t or "Energy's share drops by ZZZ's weight" in t


def test_x5_curated_now_the_entry_no_longer_changes_anything():
    t = sc.remove_confirm_text("WDC", "Semiconductors", "curated", "Enterprise Tech")
    assert "the app's map decides" in t and "no longer changes anything" in t
    assert "share drops" not in t


def test_x_unknown_category_is_still_honest_about_the_drop():
    t = sc.remove_confirm_text("WDC", "Semiconductors", "weird", None)
    assert "Semiconductors' share drops by WDC's weight" in t


def test_x_ticker_is_normalised():
    assert sc.remove_confirm_text(" dal ", "Industrials", "translated", "Industrials").startswith(
        "Remove DAL's sector")


# ── T-P1..P3: the Log Trade prompt ───────────────────────────────────────────
def _prompt(action="BUY", ticker="WDC", *, curated=CURATED, snap=None, fund=False, provider=None):
    return sc.log_trade_prompt(action, ticker, curated=curated,
                               owner_snap=snap if snap is not None else _ok_snap(),
                               fund=fund, provider=provider)


RAW = {"sector": "Technology", "industry": "Computer Hardware"}


@pytest.mark.parametrize("kwargs", [
    {"action": "SELL", "provider": RAW},
    {"action": "sell", "provider": RAW},
    {"action": "BUY", "ticker": "MSFT", "provider": RAW},                      # curated
    {"action": "BUY", "snap": _ok_snap({"WDC": "Semiconductors"}), "provider": RAW},   # owner-set
    {"action": "BUY", "snap": _ok_snap({"WDC": "Aviation"}), "provider": RAW},         # owner row, any label
    {"action": "BUY", "fund": True, "provider": RAW},
    {"action": "", "provider": RAW},
])
def test_p1_no_prompt(kwargs):
    assert _prompt(**kwargs) is None


def test_p2_no_usable_bundle_means_set_it_later_with_no_setter():
    p = _prompt(provider=None)
    assert p["setter"] is False and "System Trust ⑦" in p["text"] and "WDC" in p["text"]
    assert set(p) == {"text", "setter"}


def test_p2_no_copy_of_the_settings_means_no_setter_either():
    p = _prompt(provider=RAW, snap=_no_copy_snap())
    assert p["setter"] is False and "System Trust ⑦" in p["text"]


def test_p3_raw_label_with_setter():
    p = _prompt(provider=RAW)
    assert p["setter"] is True and p["suggestion"] is None
    assert p["text"].startswith("WDC is not on the app's sector map.")
    assert 'Yahoo calls it "Technology", which isn\'t one of the app\'s sectors' in p["text"]
    assert "one-name bucket" in p["text"] and "35%" in p["text"]
    assert "You can set its sector now, or later on 🩺 System Trust ⑦." in p["text"]
    assert "No suggestion" in p["suggest_note"] and "Computer Hardware" in p["suggest_note"]


def test_p3_translated_label_wording():
    p = _prompt(ticker="DAL", provider={"sector": "Industrials", "industry": "Airlines"})
    assert p["text"].startswith("DAL is not on the app's sector map; it counts as Industrials from Yahoo's label.")
    assert "Set it to keep it there." in p["text"]
    assert p["suggestion"] == "Industrials"
    assert 'Suggested from Yahoo\'s industry "Airlines"' in p["suggest_note"]
    assert "Nothing is saved until you press Set sector." in p["suggest_note"]


def test_p3_no_label_counts_as_other():
    p = _prompt(provider={"sector": None, "industry": None})
    assert p["setter"] is True and '"Other"' in p["text"] and "held back from new buys" in p["text"]
    assert "No suggestion" in p["suggest_note"]


def test_p3_suggestion_for_a_raw_label():
    p = _prompt(ticker="LCID", provider={"sector": "Consumer Cyclical", "industry": "Auto Manufacturers"})
    assert p["suggestion"] == "EV & Auto" and "EV & Auto" in p["suggest_note"]


def test_p3_ticker_normalised():
    assert _prompt(ticker=" wdc ", provider=RAW)["text"].startswith("WDC is not")


# ── suggestion note, caption, fund text, set label ───────────────────────────
def test_suggest_note_variants():
    assert 'Suggested from Yahoo\'s industry "Airlines"' in sc.suggest_note("DAL", "Airlines", "Industrials")
    n = sc.suggest_note("WDC", "Computer Hardware", None)
    assert n.startswith("No suggestion") and "Computer Hardware" in n and "WDC" in n
    assert "gave no industry" in sc.suggest_note("WDC", None, None)
    assert "has a rule for" in sc.suggest_note("WDC", "Some New Industry", None)


def test_loosening_caption_uses_the_constants():
    cap = sc.loosening_caption()
    assert f"{constants.SECTOR_CEILING:g}%" in cap and f"{constants.MACRO_BROAD_EXPOSURE_PCT:g}%" in cap
    assert "loosen" in cap


def test_fund_info_text():
    assert sc.fund_info_text("qqqm") == (
        "QQQM is a fund. A fund's sectors come from its holdings, so it can't be given one sector here.")


def test_t_t2_utc_created_at_formats_as_the_eastern_evening_before():
    assert sc.set_when_label({"created_at": "2026-12-19T03:30:00+00:00", "set_via": "system_trust"}) == \
        "Fri Dec 18, 10:30 PM ET · System Trust"
    assert sc.set_when_label({"created_at": "2026-12-19T15:15:00+00:00", "set_via": "log_trade"}) == \
        "Sat Dec 19, 10:15 AM ET · Log Trade"


def test_set_when_label_survives_bad_rows():
    assert sc.set_when_label({"created_at": None, "set_via": "system_trust"}) == "an unknown time · System Trust"
    assert sc.set_when_label({}) == "an unknown time"
    assert sc.set_when_label(None) == "an unknown time"


def test_set_when_label_across_a_dst_change():
    # 2026-03-08 is the spring-forward day: 07:30 UTC is 03:30 EDT, not 02:30
    assert sc.set_when_label({"created_at": "2026-03-08T07:30:00+00:00", "set_via": "log_trade"}) == \
        "Sun Mar 8, 3:30 AM ET · Log Trade"


# ── write_error_text ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("result,needle", [
    ({"ok": False, "error": "exists", "reason": None}, "already saved"),
    ({"ok": False, "error": "changed"}, "changed"),
    ({"ok": False, "error": "readonly"}, "read-only"),
    ({"ok": False, "error": "failed", "reason": "no_db"}, "didn't confirm"),
    ({"ok": False, "error": "weird"}, "didn't confirm"),
    ({"ok": False}, "didn't confirm"),
    (None, "didn't confirm"),
])
def test_write_error_text(result, needle):
    assert needle in sc.write_error_text(result)


@pytest.mark.parametrize("reason,needle", [
    ("curated", "already on the app's sector map"),
    ("not_curated_label", "one of the app's sectors"),
    ("fund", "fund"),
    ("not_held", "held"),
    ("blank_ticker", "ticker"),
    ("bad_set_via", "isn't valid"),
    ("something_new", "refused"),
    (None, "refused"),
])
def test_write_error_text_invalid_reasons(reason, needle):
    t = sc.write_error_text({"ok": False, "error": "invalid", "reason": reason})
    assert needle in t


def test_write_error_text_for_a_success_is_empty():
    assert sc.write_error_text({"ok": True, "error": None}) == ""


# ── weight preview (U4) ──────────────────────────────────────────────────────
def _book():
    return pd.DataFrame({
        "Ticker": ["NVDA", "AMD", "DAL", "WDC", "MSFT"],
        "Sector": ["Semiconductors", "Semiconductors", "Industrials", "Technology", "AI & Cloud"],
        "Market Value": [15.0, 5.0, 30.0, 8.0, 42.0],         # total 100
    })


def test_preview_before_after_sums():
    # Semiconductors: 20 -> 28 of 100
    assert sc.weight_preview("WDC", "Semiconductors", _book()) == \
        "Semiconductors would go from 20.0% to 28.0% of the book"


def test_preview_cap_boundary_equal_to_the_ceiling():
    # a 100-total book: Energy 30, the name 5 (from Technology), the rest 65 -> b == 35.0 exactly
    df = pd.DataFrame({"Ticker": ["A", "C", "D"], "Sector": ["Energy", "Technology", "Utilities"],
                       "Market Value": [30.0, 5.0, 65.0]})
    t = sc.weight_preview("C", "Energy", df)
    assert t == "Energy would go from 30.0% to 35.0% of the book, at the 35% sector cap"


def test_preview_just_below_the_ceiling_has_no_cap_clause():
    df = pd.DataFrame({"Ticker": ["A", "C", "D"], "Sector": ["Energy", "Technology", "Utilities"],
                       "Market Value": [30.0, 4.9, 65.1]})
    t = sc.weight_preview("C", "Energy", df)
    assert t == "Energy would go from 30.0% to 34.9% of the book"


def test_preview_above_the_ceiling():
    t = sc.weight_preview("DAL", "Semiconductors", _book())
    assert t == "Semiconductors would go from 20.0% to 50.0% of the book, above the 35% sector cap"


def test_preview_into_an_empty_bucket_starts_at_zero():
    assert sc.weight_preview("WDC", "Energy", _book()) == "Energy would go from 0.0% to 8.0% of the book"


def test_preview_same_sector_is_none():
    assert sc.weight_preview("NVDA", "Semiconductors", _book()) is None


def test_preview_not_held_or_unpriced_is_none():
    assert sc.weight_preview("ZZZ", "Energy", _book()) is None
    # an unpriced holding is dropped from port_df by build_portfolio_df, so "not in it" is the case;
    # a NaN / zero value is also "no usable weight"
    df = _book()
    df.loc[df["Ticker"] == "WDC", "Market Value"] = float("nan")
    assert sc.weight_preview("WDC", "Energy", df) is None
    df.loc[df["Ticker"] == "WDC", "Market Value"] = 0.0
    assert sc.weight_preview("WDC", "Energy", df) is None


def test_preview_none_for_a_missing_or_empty_frame():
    assert sc.weight_preview("WDC", "Energy", None) is None
    assert sc.weight_preview("WDC", "Energy", pd.DataFrame()) is None
    assert sc.weight_preview("WDC", "Energy", pd.DataFrame({"Ticker": ["A"]})) is None
    assert sc.weight_preview("WDC", "", _book()) is None


def test_preview_ticker_is_normalised_and_uses_sector_exposure_basis():
    from stock_analyzer.portfolio import sector_exposure
    df = _book()
    exp = sector_exposure(df).set_index("Sector")["Pct"]
    assert exp["Semiconductors"] == 20.0                         # the "before" is sector_exposure's Pct
    assert sc.weight_preview(" wdc ", "Semiconductors", df).startswith("Semiconductors would go from 20.0%")


# ── provider_labels_for / asset_types_from_df ────────────────────────────────
def test_provider_labels_for_prefers_the_bundle_then_the_cache_and_skips_curated():
    held_data = {"WDC": {"sector": "Technology", "industry": "Computer Hardware", "asset_type": "stock"},
                 "MSFT": {"sector": "Technology", "industry": "x"},
                 "THIN": {"sector": "", "industry": "Airlines"}}
    seen = []

    def loader(tk):
        seen.append(tk)
        return {"THIN": "Industrials", "ONLYCACHE": "Energy"}.get(tk)

    out = sc.provider_labels_for({"WDC", "MSFT", "THIN", "ONLYCACHE", "NONE"}, curated=CURATED,
                                 held_data=held_data, cache_loader=loader)
    assert "MSFT" not in out and "MSFT" not in seen
    assert out["WDC"] == {"sector": "Technology", "industry": "Computer Hardware", "asset_type": "stock"}
    assert out["THIN"]["sector"] == "Industrials" and out["THIN"]["industry"] == "Airlines"
    assert out["ONLYCACHE"] == {"sector": "Energy", "industry": None}
    assert out["NONE"] == {"sector": None, "industry": None}
    assert "WDC" not in seen


def test_provider_labels_for_survives_a_raising_loader_and_no_held_data():
    def boom(_t):
        raise RuntimeError("x")
    assert sc.provider_labels_for({"ZZZ"}, curated=CURATED, held_data=None, cache_loader=boom) == {
        "ZZZ": {"sector": None, "industry": None}}


def test_asset_types_from_df():
    df = pd.DataFrame({"Ticker": ["qqqm", "WDC"], "Asset Type": ["etf", "stock"]})
    assert sc.asset_types_from_df(df) == {"QQQM": "etf", "WDC": "stock"}
    assert sc.asset_types_from_df(None) == {}
    assert sc.asset_types_from_df(pd.DataFrame({"Ticker": ["A"]})) == {}


# ── data_maintenance wrapper + callers ───────────────────────────────────────
def test_dm_wrapper_none_held_is_unknown():
    out = dm.check_unmapped_sectors(None, asset_types={}, provider_labels={}, owner_snap=_ok_snap())
    assert [r["severity"] for r in out] == ["unknown"] and "wasn't checked" in out[0]["detail"]


def test_dm_wrapper_uses_the_real_curated_map_and_owner_snapshot(monkeypatch):
    from stock_analyzer import portfolio
    monkeypatch.delitem(portfolio.TICKER_SECTORS, "WK", raising=False)
    out = dm.check_unmapped_sectors({" wk ", "msft"}, asset_types={}, provider_labels={},
                                    owner_snap=_ok_snap())
    assert out[0]["severity"] == "warn" and out[0]["count"] == 1 and "WK" in out[0]["detail"]
    out2 = dm.check_unmapped_sectors({"wk"}, asset_types={}, provider_labels={},
                                     owner_snap=_ok_snap({"WK": "Enterprise Tech"}))
    assert out2[0]["severity"] == "ok"


def test_dm_run_all_checks_requires_the_keyword_arguments():
    with pytest.raises(TypeError):
        dm.run_all_checks(set(), set(), set())


def test_dm_run_all_checks_forwards_the_arguments(monkeypatch):
    for name in ("check_orphan_cache_rows", "check_account_flows_duplicates",
                 "check_analyst_coverage_duplicates", "check_thesis_reviews_duplicates",
                 "check_pending_import_anomalies", "check_impossible_states"):
        monkeypatch.setattr(dm, name, lambda *_a, **_k: [])
    got = {}

    def _spy(held, *, asset_types, provider_labels, owner_snap):
        got.update(held=held, asset_types=asset_types, provider_labels=provider_labels, owner_snap=owner_snap)
        return []
    monkeypatch.setattr(dm, "check_unmapped_sectors", _spy)
    snap = _ok_snap()
    dm.run_all_checks({"A"}, set(), set(), asset_types={"A": "etf"}, provider_labels={"A": {}}, owner_snap=snap)
    assert got == {"held": {"A"}, "asset_types": {"A": "etf"}, "provider_labels": {"A": {}}, "owner_snap": snap}


def test_system_health_passes_labels_asset_types_and_snapshot(monkeypatch):
    from stock_analyzer import db as real_db, reference_data as real_rd, system_health as sh
    held_df = pd.DataFrame({"Ticker": ["WDC", "QQQM", "MSFT"], "Shares": [1, 1, 1],
                            "Avg Cost ($)": [1.0, 1.0, 1.0], "Asset Type": ["stock", "etf", "stock"]})
    monkeypatch.setattr(real_db, "load_holdings_or_none", lambda: held_df)
    monkeypatch.setattr(real_db, "load_watchlist_or_none", lambda: set())
    monkeypatch.setattr(real_rd, "resolve_universe_or_none", lambda name: ({}, "fresh", None))
    cache_calls = []
    monkeypatch.setattr(real_db, "load_sector_cache", lambda t: cache_calls.append(t) or "Energy")
    snap = _ok_snap()
    monkeypatch.setattr(owner_sectors, "snapshot", lambda: snap)
    got = {}

    def _spy(held, watchlist, discovery, **kw):
        got.update(held=held, **kw)
        return []
    monkeypatch.setattr("stock_analyzer.data_maintenance.run_all_checks", _spy)
    session = {"_last_held_data": {"WDC": {"sector": "Technology", "industry": "Computer Hardware"}}}
    sh.check_data_quality(session)
    assert got["held"] == {"WDC", "QQQM", "MSFT"}
    assert got["asset_types"] == {"WDC": "stock", "QQQM": "etf", "MSFT": "stock"}
    assert got["provider_labels"]["WDC"]["industry"] == "Computer Hardware"
    assert got["provider_labels"]["QQQM"] == {"sector": "Energy", "industry": None}   # cache fallback
    assert "MSFT" not in got["provider_labels"]                                          # curated: not asked
    assert "WDC" not in cache_calls and "MSFT" not in cache_calls
    assert got["owner_snap"] is snap


def test_system_health_failed_holdings_read_passes_empty_labels(monkeypatch):
    from stock_analyzer import db as real_db, reference_data as real_rd, system_health as sh
    monkeypatch.setattr(real_db, "load_holdings_or_none", lambda: None)
    monkeypatch.setattr(real_db, "load_watchlist_or_none", lambda: set())
    monkeypatch.setattr(real_rd, "resolve_universe_or_none", lambda name: ({}, "fresh", None))
    got = {}
    monkeypatch.setattr("stock_analyzer.data_maintenance.run_all_checks",
                        lambda held, wl, dis, **kw: got.update(held=held, **kw) or [])
    sh.check_data_quality(None)
    assert got["held"] is None and got["provider_labels"] == {} and got["asset_types"] == {}


# ── the ② store row ──────────────────────────────────────────────────────────
def test_owner_sectors_store_row():
    from stock_analyzer import system_health as sh
    rows = [s for s in sh._INVENTORY if s.table == "owner_sectors"]
    assert len(rows) == 1
    s = rows[0]
    assert (s.label, s.lane, s.cadence, s.unconditional) == (
        "Your sector settings", "interactive", "daily", False)
    assert s.date_col is None and s.expected_hour_et is None      # existence-only: an empty table is fine


# ── module hygiene ───────────────────────────────────────────────────────────
def test_every_category_is_accounted_for():
    assert sc.WARN_CATEGORIES <= sc.ALL_CATEGORIES
    assert sc.ALL_CATEGORIES == {"curated", "curated_owner_agree", "curated_owner_disagree", "owner",
                                 "translated", "raw", "other", "fund", "owner_invalid"}


def test_suggestions_in_entries_are_curated_labels():
    for ind in ("Airlines", "Auto Manufacturers", "Semiconductors"):
        e = _by(_classify({"ZZZ"}, labels={"ZZZ": {"sector": None, "industry": ind}}))["ZZZ"]
        assert e["suggestion"] in CURATED_SECTORS

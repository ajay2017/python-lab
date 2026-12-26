"""Buy-check C3c (docs/plans/entry-fail-closed-c3-spec.md): the DISPLAY of the resolved /
unconfirmed earnings date.

Pure helpers in `earnings_date` (`held_view`, `table_label`, `bundle_note`,
`unconfirmed_card_line`, `card_note`, `disagree_note`, `resolve_raw_bundles`), the Debrief's
`earnings_unconfirmed` list, `util.catalyst_watch_mini_state`'s `n_unconfirmed`, the Market
Scanner's `reconcile_signals(..., earnings_known=...)`, and source pins on the app.py
wiring no test imports (parsed through `tests._ast_cache`, never `ast.parse` of app.py).

Every stamp comes from the real resolver (`earnings_date.resolve`) with an injected `today`
(never the clock). Boundaries read `constants.py`, never a literal.
"""
import ast
from datetime import date, timedelta
from pathlib import Path

import pytest

from stock_analyzer import constants as C
from stock_analyzer import earnings_date as ed
from stock_analyzer import evening_debrief
from stock_analyzer.signal_reconciliation import reconcile_signals
from stock_analyzer.util import catalyst_watch_mini_state
from tests._ast_cache import shared_tree, source_segment

ROOT = Path(__file__).resolve().parent.parent
APP_PATH = ROOT / "app.py"
APP = APP_PATH.read_text(encoding="utf-8")

TODAY = date(2026, 11, 27)  # a Friday
_XC_OK = {"state": "ok", "upcoming": [], "reported": None}


def _res(yahoo=(), xc=_XC_OK, status=None, today=TODAY, **kw):
    return ed.resolve(
        is_fund=kw.get("is_fund", False), stale_copy=kw.get("stale_copy", False),
        yahoo_dates=list(yahoo), yahoo_status=status, xcheck=xc, today=today)


def _failed_past(days_ago=4):
    """The CRWD case: Yahoo's date is a few days old, FMP shows nothing."""
    return _res(yahoo=[(TODAY - timedelta(days=days_ago)).isoformat()])


def _date_state(days_ahead=3, fmp=None):
    y = (TODAY + timedelta(days=days_ahead)).isoformat()
    xc = _XC_OK if fmp is None else {"state": "ok", "upcoming": [fmp], "reported": None}
    return _res(yahoo=[y], xc=xc)


# ── held_view ────────────────────────────────────────────────────────────────────
class TestHeldView:
    def test_stamped_date_reads_through_display(self):
        v = ed.held_view({"earnings_resolved": _date_state(3)}, None, TODAY)
        assert v["days"] == 3 and v["date"] == TODAY + timedelta(days=3)
        assert v["urgency"] == "imminent"

    def test_urgency_windows_come_from_the_constants(self):
        for n, want in ((C.EARNINGS_IMMINENT_DAYS, "imminent"),
                        (C.EARNINGS_IMMINENT_DAYS + 1, "soon"),
                        (C.EARNINGS_URGENCY_SOON_DAYS, "soon"),
                        (C.EARNINGS_URGENCY_SOON_DAYS + 1, "ahead")):
            v = ed.held_view({"earnings_resolved": _date_state(n)}, None, TODAY)
            assert v["urgency"] == want, n

    def test_failed_read_is_unconfirmed_with_no_date_and_ignores_the_backfill(self):
        # The backfill (an FMP / yfinance date) only fills a name with NO stamp.
        b = {"earnings": None, "earnings_resolved": _failed_past()}
        v = ed.held_view(b, (TODAY + timedelta(days=5)).isoformat(), TODAY)
        assert v["urgency"] == "unconfirmed" and v["date"] is None and v["days"] is None
        assert "has passed" in v["note"]

    def test_unstamped_bundle_uses_its_earnings_then_the_backfill(self):
        soon = (TODAY + timedelta(days=9)).isoformat()
        assert ed.held_view({"earnings": soon}, None, TODAY)["days"] == 9
        assert ed.held_view({}, soon, TODAY)["days"] == 9
        assert ed.held_view(None, soon, TODAY)["days"] == 9
        # the bundle's own date wins over the backfill
        other = (TODAY + timedelta(days=20)).isoformat()
        assert ed.held_view({"earnings": soon}, other, TODAY)["days"] == 9

    def test_unstamped_past_date_is_unconfirmed_never_a_negative_days(self):
        v = ed.held_view({"earnings": (TODAY - timedelta(days=2)).isoformat()}, None, TODAY)
        assert v["urgency"] == "unconfirmed" and v["days"] is None and v["date"] is None

    def test_reported_no_date_and_fund_states(self):
        rep = _res(yahoo=[(TODAY - timedelta(days=C.EARNINGS_PAST_DATE_HOLD_DAYS + 1)).isoformat()])
        assert ed.held_view({"earnings_resolved": rep}, None, TODAY)["urgency"] == "reported"
        nd = _res(status="no_date")
        assert ed.held_view({"earnings_resolved": nd}, None, TODAY)["urgency"] == "none"
        fund = _res(is_fund=True)
        assert ed.held_view({"earnings_resolved": fund}, None, TODAY)["urgency"] == "n/a"

    @pytest.mark.parametrize("bad", [None, {}, {"earnings_resolved": "x"}, {"earnings": "junk"}])
    def test_bad_inputs_read_blank_not_a_date(self, bad):
        v = ed.held_view(bad, None, TODAY)
        assert v["date"] is None and v["days"] is None

    def test_a_date_that_passed_since_the_data_loaded_is_unconfirmed(self):
        stamped = _date_state(1)  # resolved yesterday-of-the-view
        v = ed.held_view({"earnings_resolved": stamped}, None, TODAY + timedelta(days=3))
        assert v["urgency"] == "unconfirmed" and v["days"] is None


# ── table_label / bundle_note ────────────────────────────────────────────────────
class TestTableLabelAndNote:
    def test_label_for_each_state(self):
        assert ed.table_label({"earnings_resolved": _date_state(3)}, TODAY) == \
            f"{(TODAY + timedelta(days=3)).isoformat()} (3d)"
        assert ed.table_label({"earnings_resolved": _failed_past()}, TODAY) == "Unconfirmed"
        old = _res(yahoo=[(TODAY - timedelta(days=C.EARNINGS_PAST_DATE_HOLD_DAYS + 1)).isoformat()])
        assert ed.table_label({"earnings_resolved": old}, TODAY) == "Reported (next not announced)"
        assert ed.table_label({"earnings_resolved": _res(is_fund=True)}, TODAY) == "n/a"
        assert ed.table_label({"earnings_resolved": _res(status="no_date")}, TODAY) == "—"
        assert ed.table_label({}, TODAY) == "—"
        assert ed.table_label(None, TODAY) == "—"

    def test_label_never_prints_a_past_date_as_upcoming(self):
        past = (TODAY - timedelta(days=4)).isoformat()
        lab = ed.table_label({"earnings": past}, TODAY)
        assert lab == "Unconfirmed" and "past" not in lab.lower() and past not in lab

    def test_note_unconfirmed_vs_info_vs_none(self):
        k, text = ed.bundle_note({"earnings_resolved": _failed_past()}, TODAY)
        assert k == "unconfirmed" and "unconfirmed" in text and "investor-relations" in text
        k2, text2 = ed.bundle_note({"earnings_resolved": _res(status="no_date")}, TODAY)
        assert k2 == "info" and "no earnings date announced yet" in text2
        assert ed.bundle_note({"earnings_resolved": _date_state(3)}, TODAY) is None
        assert ed.bundle_note({"earnings_resolved": _res(is_fund=True)}, TODAY) is None
        assert ed.bundle_note({"earnings": "2026-12-01"}, TODAY) is None  # no stamp
        assert ed.bundle_note(None, TODAY) is None

    def test_texts_carry_no_dollar_or_bold_markup(self):
        for b in ({"earnings_resolved": _failed_past()},
                  {"earnings_resolved": _res(status="no_date")}):
            _, t = ed.bundle_note(b, TODAY)
            assert "$" not in t and "**" not in t


# ── the plain unconfirmed line (Brief card note, a) ─────────────────────────────
class TestUnconfirmedCardLine:
    def test_names_the_date_on_file(self):
        r = _res(yahoo=["2026-11-23"])
        line = ed.unconfirmed_card_line("crwd", r)
        assert line == ("Next earnings date unconfirmed for CRWD (the date on file, Mon Nov 23, "
                        "has passed); check the company's investor-relations page.")

    def test_is_not_gated_on_the_earnings_week_floor(self):
        # held_unconfirmed_line is gated on weight > floor; this one fits a non-earnings card.
        r = _res(yahoo=["2026-11-23"])
        assert ed.held_unconfirmed_line("CRWD", r, 1.0, 50.0) is None
        assert ed.unconfirmed_card_line("CRWD", r) is not None

    def test_reasons(self):
        assert "saved copy" in ed.unconfirmed_card_line("X", _res(stale_copy=True))
        assert "couldn't be read" in ed.unconfirmed_card_line("X", _res())  # read_failed
        unchecked = _res(yahoo=["2026-11-23"], xc={"state": "failed", "upcoming": [], "reported": None})
        assert "has passed" in ed.unconfirmed_card_line("X", unchecked)

    @pytest.mark.parametrize("res", [None, {}, _res(is_fund=True), _res(status="no_date"),
                                     _date_state(3)])
    def test_none_unless_failed(self, res):
        assert ed.unconfirmed_card_line("X", res) is None

    def test_blank_ticker_and_plain_text(self):
        assert ed.unconfirmed_card_line("", _res()) is None
        line = ed.unconfirmed_card_line("CRWD", _res(yahoo=["2026-11-23"]))
        assert "$" not in line and "**" not in line


class TestCardNote:
    def test_reads_the_held_bundle_case_insensitively(self):
        hd = {"CRWD": {"earnings_resolved": _failed_past()}}
        assert ed.card_note("crwd", hd) is not None
        assert ed.card_note("AAPL", hd) is None

    @pytest.mark.parametrize("hd", [None, [], "x", {}])
    def test_bad_held_data_is_none(self, hd):
        assert ed.card_note("CRWD", hd) is None


_ITEMS = [{"ticker": "CRWD", "line": "Earnings date unconfirmed for CRWD: x. y."},
          {"ticker": "snow", "line": "Earnings date unconfirmed for SNOW: x. y."}]


class TestListedLineAndUncarded:
    """The C3b `earnings_unconfirmed` item rides on the card; its caption skips a carded name."""

    def test_listed_line_returns_the_c3b_items_own_line(self):
        assert ed.listed_line("crwd", _ITEMS) == _ITEMS[0]["line"]
        assert ed.listed_line("SNOW", _ITEMS) == _ITEMS[1]["line"]
        assert ed.listed_line("AAPL", _ITEMS) is None

    @pytest.mark.parametrize("bad", [None, "x", {}, [None, 3, {"ticker": "CRWD"}]])
    def test_listed_line_bad_inputs(self, bad):
        assert ed.listed_line("CRWD", bad) is None

    def test_uncarded_items_skips_only_carded_tickers(self):
        assert ed.uncarded_items(_ITEMS, {"CRWD"}) == [_ITEMS[1]]
        assert ed.uncarded_items(_ITEMS, {"crwd", "SNOW"}) == []
        # a listed ticker with no card still gets the caption
        assert ed.uncarded_items(_ITEMS, set()) == _ITEMS
        assert ed.uncarded_items(_ITEMS, None) == _ITEMS

    @pytest.mark.parametrize("bad", [None, "x", {}, 5])
    def test_uncarded_items_bad_input_is_empty(self, bad):
        assert ed.uncarded_items(bad, set()) == []


# ── the source-disagreement note (c) ─────────────────────────────────────────────
class TestDisagreeNote:
    def test_shown_when_yahoo_and_fmp_disagree(self):
        fmp = (TODAY + timedelta(days=4)).isoformat()
        b = {"earnings_resolved": _date_state(6, fmp=fmp)}
        note = ed.disagree_note(b, TODAY)
        assert note is not None and "Yahoo shows" in note and "the FMP calendar" in note
        assert "the earlier date is used" in note

    def test_none_when_they_agree_or_one_source(self):
        same = (TODAY + timedelta(days=4)).isoformat()
        assert ed.disagree_note({"earnings_resolved": _date_state(4, fmp=same)}, TODAY) is None
        assert ed.disagree_note({"earnings_resolved": _date_state(4)}, TODAY) is None

    def test_none_for_failed_unstamped_and_a_date_that_passed(self):
        assert ed.disagree_note({"earnings_resolved": _failed_past()}, TODAY) is None
        assert ed.disagree_note({"earnings": "2026-12-01"}, TODAY) is None
        fmp = (TODAY + timedelta(days=4)).isoformat()
        b = {"earnings_resolved": _date_state(6, fmp=fmp)}
        assert ed.disagree_note(b, TODAY + timedelta(days=10)) is None

    def test_matches_the_buy_side_wording(self):
        from stock_analyzer import buy_check_state as bcs
        fmp = (TODAY + timedelta(days=4)).isoformat()
        b = {"earnings_resolved": _date_state(6, fmp=fmp)}
        assert ed.disagree_note(b, TODAY) == bcs.earnings_pass_note(b)


# ── resolve_raw_bundles (Market Scanner evidence) ───────────────────────────────
class TestResolveRawBundles:
    def _idx(self, upcoming=None):
        by = {} if upcoming is None else {"CRWD": {"upcoming": upcoming, "reported": None}}
        return {"state": "ok", "by_ticker": by}

    def test_stamps_like_load_bundle_and_replaces_earnings(self):
        raw = {"CRWD": {"earnings": "2026-11-23", "earnings_dates": ["2026-11-23"],
                        "info": {"quoteType": "EQUITY"}}}
        out = ed.resolve_raw_bundles(raw, self._idx(), TODAY)
        b = out["CRWD"]
        assert b["earnings_resolved"]["state"] == "failed"
        assert b["earnings"] is None and b["earnings_yahoo"] == "2026-11-23"
        assert raw["CRWD"]["earnings"] == "2026-11-23"  # input never mutated
        assert "earnings_resolved" not in raw["CRWD"]

    def test_fmp_future_date_confirms_it(self):
        raw = {"CRWD": {"earnings": "2026-11-23", "info": {}}}
        out = ed.resolve_raw_bundles(raw, self._idx(["2026-12-01"]), TODAY)
        assert out["CRWD"]["earnings"] == "2026-12-01"
        assert out["CRWD"]["earnings_resolved"]["state"] == "date"

    def test_fund_is_not_applicable(self):
        raw = {"VOO": {"earnings": None, "info": {"quoteType": "ETF"}}}
        out = ed.resolve_raw_bundles(raw, self._idx(), TODAY)
        assert out["VOO"]["earnings_resolved"]["state"] == "not_applicable"

    def test_known_fund_with_no_quote_type_is_not_applicable(self):
        # the same roster load_bundle uses (bundle_loader._KNOWN_FUNDS), not a copy
        from stock_analyzer.bundle_loader import _KNOWN_FUNDS
        fund = sorted(_KNOWN_FUNDS)[0]
        raw = {fund: {"earnings": None, "info": {}}, "CRWD": {"earnings": None, "info": {}}}
        out = ed.resolve_raw_bundles(raw, self._idx(), TODAY)
        assert out[fund]["earnings_resolved"]["state"] == "not_applicable"
        assert out["CRWD"]["earnings_resolved"]["state"] == "failed"

    @pytest.mark.parametrize("bad", [{}, None, "x"])
    def test_an_empty_or_bad_bundle_is_a_failed_read_not_a_missing_key(self, bad):
        out = ed.resolve_raw_bundles({"ZZZ": bad}, self._idx(), TODAY)
        assert out["ZZZ"]["earnings_resolved"]["state"] == "failed"
        assert out["ZZZ"]["earnings"] is None

    def test_failed_index_reads_unchecked_for_a_past_date(self):
        raw = {"CRWD": {"earnings": "2026-11-23", "info": {}}}
        out = ed.resolve_raw_bundles(raw, {"state": "failed"}, TODAY)
        assert out["CRWD"]["earnings_resolved"]["reason"] == "past_unchecked"

    def test_never_raises_on_a_bad_container(self):
        assert ed.resolve_raw_bundles(None, None, TODAY) == {}
        assert ed.resolve_raw_bundles(5, None, TODAY) == {}


# ── Evening Debrief: Tomorrow's Setup (b) ───────────────────────────────────────
class TestDebriefUnconfirmed:
    def test_failed_held_name_is_listed_never_dropped(self):
        held = {
            "CRWD": {"earnings": None, "earnings_resolved": _failed_past()},
            "SNOW": {"earnings": (TODAY + timedelta(days=5)).isoformat(),
                     "earnings_resolved": _date_state(5)},
        }
        out = evening_debrief._tomorrow_setup([], held, TODAY)
        assert [e["ticker"] for e in out["earnings_imminent"]] == ["SNOW"]
        assert [e["ticker"] for e in out["earnings_unconfirmed"]] == ["CRWD"]
        item = out["earnings_unconfirmed"][0]
        assert item["line"] == "CRWD · date unconfirmed"
        assert "has passed" in item["note"]
        assert item["note"].endswith("Check the company's investor-relations page.")
        assert item["note"][0].isupper()
        assert "$" not in item["note"] and "**" not in item["note"]

    def test_a_date_that_passed_since_the_data_loaded_is_listed_not_dropped(self):
        stamped = _date_state(1)  # resolved for TODAY, 1 day out
        held = {"AAA": {"earnings": (TODAY + timedelta(days=1)).isoformat(),
                        "earnings_resolved": stamped}}
        later = TODAY + timedelta(days=3)
        out = evening_debrief._tomorrow_setup([], held, later)
        assert out["earnings_imminent"] == []
        assert [e["ticker"] for e in out["earnings_unconfirmed"]] == ["AAA"]
        assert out["earnings_unconfirmed"][0]["note"][0].isupper()

    def test_report_day_itself_is_a_real_date_not_unconfirmed(self):
        held = {"AAA": {"earnings": TODAY.isoformat(), "earnings_resolved": _date_state(0)}}
        assert evening_debrief._tomorrow_setup([], held, TODAY)["earnings_unconfirmed"] == []

    def test_sorted_by_ticker_and_each_reason_listed(self):
        held = {
            "ZED": {"earnings_resolved": _res(stale_copy=True)},
            "ABC": {"earnings_resolved": _res()},          # read_failed
            "MID": {"earnings_resolved": _failed_past()},
        }
        out = evening_debrief._tomorrow_setup([], held, TODAY)
        assert [e["ticker"] for e in out["earnings_unconfirmed"]] == ["ABC", "MID", "ZED"]

    def test_passing_states_and_unstamped_names_are_not_listed(self):
        held = {
            "FUND": {"earnings_resolved": _res(is_fund=True)},
            "NEW": {"earnings_resolved": _res(status="no_date")},
            "OLD": {"earnings_resolved": _res(yahoo=[(TODAY - timedelta(
                days=C.EARNINGS_PAST_DATE_HOLD_DAYS + 1)).isoformat()])},
            "LEGACY": {"earnings": None},
            "NONE": None,
        }
        out = evening_debrief._tomorrow_setup([], held, TODAY)
        assert out["earnings_unconfirmed"] == []
        assert out["earnings_imminent"] == []

    def test_existing_imminent_list_is_unchanged_for_unstamped_bundles(self):
        held = {"AAA": {"earnings": (TODAY + timedelta(days=C.EARNINGS_IMMINENT_DAYS)).isoformat()},
                "BBB": {"earnings": (TODAY + timedelta(days=C.EARNINGS_IMMINENT_DAYS + 1)).isoformat()}}
        out = evening_debrief._tomorrow_setup([], held, TODAY)
        assert [e["ticker"] for e in out["earnings_imminent"]] == ["AAA"]
        assert out["earnings_unconfirmed"] == []

    def test_none_and_empty_held_data(self):
        for h in (None, {}):
            assert evening_debrief._tomorrow_setup([], h, TODAY)["earnings_unconfirmed"] == []

    def test_the_built_debrief_carries_the_key(self):
        held = {"CRWD": {"earnings_resolved": _failed_past()}}
        d = evening_debrief.build_evening_debrief(
            brief=None, trades_df=None, port_df=None, held_data=held,
            macro_events=[], today=TODAY)
        assert d["tomorrow_setup"]["earnings_unconfirmed"][0]["ticker"] == "CRWD"

    def test_friday_visit_reads_the_same_on_a_weekend(self):
        held = {"CRWD": {"earnings_resolved": _failed_past()}}
        for d in (date(2026, 11, 28), date(2026, 11, 29)):  # Sat, Sun
            assert len(evening_debrief._tomorrow_setup([], held, d)["earnings_unconfirmed"]) == 1


# ── Summary mini-card ───────────────────────────────────────────────────────────
class TestMiniState:
    def test_default_is_unchanged(self):
        assert catalyst_watch_mini_state(0, False) == ("None soon", "#22c55e")
        assert catalyst_watch_mini_state(3, False) == ("3 reporting", "#f59e0b")
        assert catalyst_watch_mini_state(0, True) == ("Unknown", "#9ca3af")

    def test_unconfirmed_is_never_none_soon(self):
        line, color = catalyst_watch_mini_state(0, False, 2)
        assert line == "None confirmed soon · 2 unconfirmed" and color == "#f59e0b"
        line, color = catalyst_watch_mini_state(1, False, 1)
        assert line == "1 reporting · 1 unconfirmed" and color == "#f59e0b"

    def test_a_failed_lookup_still_wins(self):
        assert catalyst_watch_mini_state(0, True, 3) == ("Unknown", "#9ca3af")


# ── Market Scanner badge ────────────────────────────────────────────────────────
def _recon(**kw):
    base = dict(ticker="X", momentum_score=90.0, momentum_signal="Strong Buy",
                composite_score=80.0, composite_signal="Buy")
    base.update(kw)
    return reconcile_signals(**base)


class TestReconcileEarningsKnown:
    def test_default_none_and_true_leave_the_verdict_unchanged(self):
        base = _recon()
        assert base["verdict"] == "go"
        assert _recon(earnings_known=None) == base
        assert _recon(earnings_known=True) == base

    def test_unconfirmed_is_a_verify_with_the_spec_wording(self):
        r = _recon(earnings_known=False)
        assert r["verdict"] == "verify"
        assert r["label"] == "🔍 Verify — earnings date unconfirmed"
        assert "the next earnings date couldn't be confirmed. Check it before acting." in r["one_liner"]
        assert r["composite_available"] is True

    def test_imminent_earnings_caution_wins_over_unconfirmed(self):
        r = _recon(earnings_known=False, earnings_days=C.EARNINGS_IMMINENT_DAYS)
        assert r["verdict"] == "caution"

    def test_skip_verdicts_win_over_unconfirmed(self):
        r = _recon(earnings_known=False, composite_signal="Sell", composite_score=30.0)
        assert r["verdict"] == "skip"

    def test_unconfirmed_without_a_composite_and_without_momentum(self):
        r = _recon(earnings_known=False, composite_signal=None, composite_score=None)
        assert r["label"] == "🔍 Verify — earnings date unconfirmed"
        assert r["composite_available"] is False
        r2 = _recon(earnings_known=False, momentum_available=False)
        assert "Momentum" not in r2["one_liner"]
        assert "couldn't be confirmed" in r2["one_liner"]

    def test_bucket_reads_unverified(self):
        from stock_analyzer.signal_reconciliation import effective_verdict_bucket
        r = _recon(earnings_known=False)
        assert effective_verdict_bucket({"verdict_reconciled": r}) == "unverified"

    def test_plain_text(self):
        r = _recon(earnings_known=False)
        assert "$" not in r["one_liner"] and "**" not in r["one_liner"]


# ── app.py source pins (no test imports app.py) ─────────────────────────────────
def _func_src(name):
    tree = shared_tree(APP_PATH)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return source_segment(APP, node)
    raise AssertionError(f"{name} not found")


class TestAppWiring:
    def test_imports(self):
        assert "from stock_analyzer import earnings_date" in APP
        assert "from stock_analyzer import earnings_xcheck" in APP
        assert "EARNINGS_PAST_DATE_HOLD_DAYS," in APP

    def test_catalyst_holdings_reads_the_display_helper(self):
        src = _func_src("_render_holdings_earnings")
        assert "earnings_date.held_view(" in src
        assert "Recently passed" not in src
        assert '"Reported (next not announced)"' in src and '"Unconfirmed"' in src
        assert '"Reported recently"' not in src
        assert "st.columns(5)" in src
        # the caption is two adjacent string literals in app.py; check each half
        assert "Dates from Yahoo Finance, checked against the Financial Modeling Prep calendar; " in src
        assert "a date on file that has passed with no confirmed next date shows as Unconfirmed. " in src
        # the old direct bundle read (with the backfill winning over a failed read) is gone
        assert '.get("earnings") or _earn_dates' not in src
        # the trim card's disagreement note
        assert "earnings_date.disagree_note(held_data.get" in src

    def test_catalyst_has_no_new_policy_comparison_literals(self):
        src = _func_src("_render_holdings_earnings")
        # urgency comes from earnings_date.display (the constants), not a re-derivation
        assert "_ev[\"urgency\"]" in src
        assert "Days Until\"] <= 14" not in src

    def test_summary_counts_unconfirmed_as_a_disclosed_gap(self):
        assert "earnings_date.held_view(" in APP
        assert "_sm_earn_unconf" in APP
        assert "catalyst_watch_mini_state(\n                _sm_n_earnings_soon, _sm_earn_check_failed, len(_sm_earn_unconf)," in APP

    def test_analysis_label_and_note_use_the_helpers(self):
        assert "earn_label = earnings_date.table_label(r, _today_et())" in APP
        assert "earnings_date.bundle_note(r, _today_et())" in APP
        assert 'f"{earn} (past)"' not in APP
        assert 'st.info(f"📅 Last reported: {earn} (past)")' not in APP

    def test_scanner_badge_passes_earnings_known(self):
        # Batch 1b C3c: the Scanner's reconcile badge (and its `earnings_known=` leg) is gone;
        # the earnings decision is `buy_call_relay.earnings_line` (which reads check_earnings).
        assert "earnings_known=_t5_known," not in APP
        assert "buy_check_state.earnings_unknown_hold(_t5_bndl, _t5_ed_val) is None" not in APP
        assert "buy_call_relay.earnings_line(" in APP
        assert "earnings_date.resolve_raw_bundles(" in APP
        assert "earnings_xcheck.calendar_index(_today_et())" in APP

    def test_scanner_evidence_routes_through_the_helpers(self):
        # Batch 1b C3c: one earnings source per row (`_ev_esrc`: Home's bundle, else this one)
        assert '"earn_label": earnings_date.table_label(_ev_esrc, _today_et())' in APP
        assert '"earn_note":  earnings_date.bundle_note(_ev_esrc, _today_et())' in APP

    def test_brief_cards_carry_the_note_helper(self):
        src = _func_src("_brief_card_earnings_lines")
        assert "earnings_date.card_note(" in src and "earnings_date.disagree_note(" in src
        assert "earnings_unconfirmed" in src
        assert APP.count("_brief_card_earnings_lines(") == 3  # def + act card + review card
        assert "earnings_date.listed_line(" in src and "on_card.add(_tk)" in src
        assert '_db_item["min_trim"].get("reason_key") == "earnings"' in APP
        assert '_action.get("reason_key") == "earnings", _daily_brief, _eu_on_card)' in APP

    def test_the_caption_skips_a_carded_name_and_cards_render_first(self):
        # run-local set, never on the memoized Brief
        assert "_eu_on_card: set = set()" in APP
        assert "_daily_brief[\"_eu_on_card\"]" not in APP and "_eu_on_card\"]" not in APP
        assert "earnings_date.uncarded_items(_eu_items, _eu_on_card)" in APP
        # card renderers are defined / called before the caption loop reads the set
        i_set = APP.index("_eu_on_card: set = set()")
        i_cards = [APP.index("_render_defensive_card(_item, _ci, in_act=True)"),
                   APP.index("_render_defensive_card(_item, 1000 + _ci)")]
        i_caption = APP.index("earnings_date.uncarded_items(_eu_items, _eu_on_card)")
        assert i_set < min(i_cards) and max(i_cards) < i_caption

    def test_signals_checklist_says_unconfirmed_instead_of_nothing(self):
        assert "earnings_date.bundle_note(r_data, _today_et())" in APP
        assert "Last earnings {earn} (past)" not in APP

    def test_signals_trim_card_shows_the_disagreement(self):
        assert "earnings_date.disagree_note(r_data, _today_et())" in APP

    def test_debrief_renders_the_unconfirmed_list(self):
        assert '_ed_tom.get("earnings_unconfirmed")' in APP
        assert "if not _ed_earns and not _ed_unconf:" in APP
        assert "_safe_html(_eu['line'])" in APP

    def test_user_guide_reads_the_hold_window_from_the_constant(self):
        i = APP.index("**Dates are checked, and an unconfirmed date is said out loud")
        seg = APP[i:i + 2200]
        assert "{EARNINGS_PAST_DATE_HOLD_DAYS}" in seg
        assert "no more than {EARNINGS_PAST_DATE_HOLD_DAYS} days old" in seg
        assert "**Reported (next not announced)**" in seg and "Reported recently" not in seg
        # the sentence sits in an f-string (a literal number would be a hardcoded value)
        j = APP.rfind('st.markdown(', 0, i)
        assert 'f"""' in APP[j:i]
        assert "Earnings date unconfirmed" in APP[APP.index("**📋 Watchlist** — names you're tracking"):][:6000]
        assert "⏸ Earnings date unconfirmed" in APP[APP.index("When a name's next earnings date can't be confirmed (since 2026-11-28)"):][:900]

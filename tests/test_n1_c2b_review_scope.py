"""N1 C2b (ThesisRebuyOldThesis, rule C; planner 2026-12-18, owner approved): saved
thesis reviews are scoped to the CURRENT holding of a held name, so an old
position's verdict (live case: NVDA BROKEN on the 11-09 thesis, closed 11-12,
re-bought 12-02..12-07 with no thesis) never shows as the re-bought name's.

Pure side: held_stop.episode_from_journal `last_exit`, thesis_episode
(held_shares_map / review_scope / save_allowed / thesis_buy_row),
thesis_review_status.scope_to_holding / held_summary(raw_df=), thesis_card.
Wiring side: AST pins on both ends (parsed inside the tests)."""
import ast
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import held_stop as hs
from stock_analyzer import thesis_card as tc
from stock_analyzer import thesis_episode as te
from stock_analyzer import thesis_review_status as trs
from stock_analyzer import trade_time as tt
from tests._ast_cache import shared_tree

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
TOL = 1e-6


def _j(rows, ticker="NVDA"):
    out = []
    for i, r in enumerate(rows, 1):
        action, shares, ts, thesis = r[:4]
        out.append({"id": i, "ticker": ticker, "action": action, "shares": shares,
                    "price": 100.0 + i, "traded_at": ts, "user_thesis": thesis,
                    "premortem_commitment": None})
    return pd.DataFrame(out)


def _h(**shares):
    return pd.DataFrame({"Ticker": list(shares), "Shares": list(shares.values())})


NVDA = [
    ("BUY", 10, "2026-11-09T15:00:00+00:00", "old thesis"),
    ("SELL", 10, "2026-11-12T15:00:00+00:00", None),
    ("BUY", 5, "2026-12-02T15:00:00+00:00", None),
    ("BUY", 5, "2026-12-07T15:00:00+00:00", None),
]


def _rv(ticker, status, reviewed_at, trade_date=None, **extra):
    d = {"ticker": ticker, "status": status, "reviewed_at": reviewed_at,
         "trade_date": trade_date, "summary": "s"}
    d.update(extra)
    return d


def _frame(*rows):
    return pd.DataFrame(list(rows))


def _scope(start, x, has=False, t="NVDA"):
    return {t: {"start": start, "last_exit": x, "has_thesis": has}}


S, X = date(2026, 12, 2), date(2026, 11, 12)


# ── last_exit (held_stop, additive) ──────────────────────────────────────────
def test_last_exit_none_for_pyramid_and_partial_sells():
    rows = [("BUY", 10, "2026-11-01T15:00:00+00:00", "t"),
            ("BUY", 5, "2026-11-05T15:00:00+00:00", None),
            ("SELL", 4, "2026-11-06T15:00:00+00:00", None)]
    ep = hs.episode_from_journal("NVDA", _j(rows), 11, shares_tol=TOL)
    assert ep["status"] == "ok" and ep["last_exit"] is None


def test_last_exit_after_full_exit_and_rebuy_and_existing_keys_unchanged():
    ep = hs.episode_from_journal("NVDA", _j(NVDA), 10, shares_tol=TOL)
    assert ep["last_exit"] == X and ep["start"] == S
    assert ep["status"] == "ok" and ep["last_buy"] == date(2026, 12, 7)
    assert ep["journal_shares"] == 10 and ep["first_buy_price"] == 103.0
    assert set(ep) == {"status", "start", "first_buy_price", "split_ratio", "reason",
                       "last_buy", "journal_shares", "holdings_shares", "last_exit"}


def test_last_exit_on_mismatch_and_no_history():
    ep = hs.episode_from_journal("NVDA", _j(NVDA), 12, shares_tol=TOL)
    assert ep["status"] == "mismatch" and ep["last_exit"] == X
    assert ep["journal_start"] == S
    ep = hs.episode_from_journal("NVDA", _j(NVDA[:2]), 10, shares_tol=TOL)
    assert ep["status"] == "mismatch" and ep["last_exit"] == X
    ep = hs.episode_from_journal("NVDA", _j(NVDA[:2]), 0, shares_tol=TOL)
    assert ep["status"] == "no_history" and ep["last_exit"] == X
    ep = hs.episode_from_journal("ZZZ", _j(NVDA), 0, shares_tol=TOL)
    assert ep["last_exit"] is None


@pytest.mark.parametrize("sell_at,want", [
    ("2026-11-13T01:00:00+00:00", date(2026, 11, 12)),   # evening EST fill
    ("2026-11-02T00:30:00+00:00", date(2026, 11, 1)),    # DST end day (EDT)
    ("2026-03-09T00:30:00+00:00", date(2026, 3, 8)),     # DST start day
])
def test_last_exit_is_the_et_date_of_the_sell(sell_at, want):
    rows = [("BUY", 10, "2026-01-02T15:00:00+00:00", "t"),
            ("SELL", 10, sell_at, None),
            ("BUY", 3, "2026-12-02T15:00:00+00:00", None)]
    ep = hs.episode_from_journal("NVDA", _j(rows), 3, shares_tol=TOL)
    assert ep["last_exit"] == want


def test_last_exit_with_a_split_inside_and_a_split_seed():
    rows = [("BUY", 5, "2026-11-01T15:00:00+00:00", "t"),
            ("SPLIT", 50, "2026-11-20T15:00:00+00:00", None),
            ("SELL", 50, "2026-11-25T15:00:00+00:00", None),
            ("BUY", 2, "2026-12-02T15:00:00+00:00", None)]
    ep = hs.episode_from_journal("NVDA", _j(rows), 2, shares_tol=TOL)
    assert ep["last_exit"] == date(2026, 11, 25) and ep["start"] == S
    seeded = [("SPLIT", 20, "2026-11-20T15:00:00+00:00", None),
              ("SELL", 20, "2026-11-25T15:00:00+00:00", None),
              ("BUY", 2, "2026-12-02T15:00:00+00:00", None)]
    ep = hs.episode_from_journal("NVDA", _j(seeded), 2, shares_tol=TOL)
    assert ep["last_exit"] == date(2026, 11, 25)


# ── held_shares_map / review_scope ───────────────────────────────────────────
def test_held_shares_map():
    assert te.held_shares_map(None) is None
    assert te.held_shares_map(pd.DataFrame()) == {}
    df = pd.DataFrame({"Ticker": [" nvda", "NVDA", "AAPL", "BAD"],
                       "Shares": [4, "6", 3, "x"]})
    assert te.held_shares_map(df) == {"NVDA": 10.0, "AAPL": 3.0}


def test_review_scope_none_and_blank_inputs():
    assert te.review_scope(_j(NVDA), None) is None
    assert te.review_scope(_j(NVDA), pd.DataFrame()) == {}
    sc = te.review_scope(None, _h(NVDA=10))
    assert sc == {"NVDA": {"start": None, "last_exit": None, "has_thesis": None}}


def test_review_scope_rebuy_without_thesis_and_with_thesis():
    sc = te.review_scope(_j(NVDA), _h(NVDA=10))
    assert sc == {"NVDA": {"start": S, "last_exit": X, "has_thesis": False}}
    rows = list(NVDA)
    rows[2] = ("BUY", 5, "2026-12-02T15:00:00+00:00", "new thesis")
    assert te.review_scope(_j(rows), _h(NVDA=10))["NVDA"]["has_thesis"] is True


def test_review_scope_plain_pyramid_has_no_exit():
    rows = [("BUY", 6, "2026-12-01T15:00:00+00:00", "t"),
            ("BUY", 4, "2026-12-08T15:00:00+00:00", None)]
    assert te.review_scope(_j(rows), _h(NVDA=10))["NVDA"] == {
        "start": date(2026, 12, 1), "last_exit": None, "has_thesis": True}


def test_review_scope_closed_journal_but_held_and_unreadable_shares():
    sc = te.review_scope(_j(NVDA[:2]), _h(NVDA=10))
    assert sc["NVDA"]["start"] is None
    df = pd.DataFrame({"Ticker": ["NVDA"], "Shares": ["x"]})
    sc = te.review_scope(_j(NVDA), df)
    assert sc["NVDA"]["start"] is None and "NVDA" in sc


def test_review_scope_mismatch_is_unscoped_but_episode_thesis_keeps_journal_start():
    # N1 C2b review: scope ONLY on an "ok" episode (as held_stop does).
    sc = te.review_scope(_j(NVDA), _h(NVDA=12))["NVDA"]
    assert sc["start"] is None and sc["last_exit"] is None
    # episode_thesis (thesis_cluster / exit-debate callers) keeps its journal_start rule
    assert te.episode_thesis("NVDA", _j(NVDA), 12)["episode_start"] == S


def _fake_exit_mismatch():
    # BUY 10 (thesis) 06-01, an UNLOGGED 2:1 split (really 20), SELL 10 09-01 (the journal
    # reads a FAKE full exit), BUY 5 10-01 (no thesis); holdings 15 -> journal nets 5.
    j = pd.DataFrame([
        {"id": 1, "ticker": "AAA", "action": "BUY", "shares": 10, "price": 100,
         "traded_at": "2026-06-01T15:00:00+00:00", "user_thesis": "T1"},
        {"id": 2, "ticker": "AAA", "action": "SELL", "shares": 10, "price": 60,
         "traded_at": "2026-09-01T15:00:00+00:00", "user_thesis": None},
        {"id": 3, "ticker": "AAA", "action": "BUY", "shares": 5, "price": 55,
         "traded_at": "2026-10-01T15:00:00+00:00", "user_thesis": None}])
    raw = _frame(_rv("AAA", "BROKEN", "2026-12-13T23:00:00+00:00", "2026-06-01"))
    return j, _h(AAA=15), raw


def test_fake_exit_mismatch_keeps_the_broken_everywhere():
    j, h, raw = _fake_exit_mismatch()
    sc = te.review_scope(j, h)
    assert sc["AAA"]["start"] is None and sc["AAA"]["last_exit"] is None
    scoped = trs.scope_to_holding(raw, sc)
    assert scoped is raw
    assert trs.broken_tickers(scoped) == {"AAA"}
    assert trs.debrief_broken(scoped, {"AAA"}) == ["AAA"]
    hs_ = trs.held_summary(scoped, {"AAA"}, raw_df=raw)
    assert hs_["n_broken"] == 1 and hs_["no_review_this_holding"] == []


def test_mismatch_without_a_fake_exit_is_also_unscoped():
    raw = _frame(_rv("NVDA", "BROKEN", "2026-12-13T14:00:00+00:00", "2026-11-09"))
    sc = te.review_scope(_j(NVDA), _h(NVDA=12))      # journal nets 10, holdings 12
    scoped = trs.scope_to_holding(raw, sc)
    assert scoped is raw and trs.broken_tickers(scoped) == {"NVDA"}
    # a journal that agrees with the holdings still scopes
    sc_ok = te.review_scope(_j(NVDA), _h(NVDA=10.0))
    assert sc_ok["NVDA"]["start"] == S


def test_review_scope_duplicate_lots_summed():
    df = pd.DataFrame({"Ticker": ["NVDA", "NVDA"], "Shares": [4, 6]})
    assert te.review_scope(_j(NVDA), df)["NVDA"]["start"] == S


def test_review_scope_grouped_equals_per_ticker_on_the_full_frame():
    both = pd.concat([_j(NVDA, "NVDA"), _j(NVDA[:1], "AAPL").assign(id=[9])],
                     ignore_index=True)
    h = _h(NVDA=10, AAPL=10)
    sc = te.review_scope(both, h)
    for t in ("NVDA", "AAPL"):
        ep = te.current_episode_start(t, both, 10)
        st = te.episode_thesis(t, both, 10)["status"]
        assert sc[t]["start"] == ep["start"] and sc[t]["last_exit"] == ep["last_exit"]
        assert sc[t]["has_thesis"] == {"ok": True, "none_this_episode": False}.get(st)


def test_review_scope_never_raises_on_garbage_rows():
    bad = pd.DataFrame([{"ticker": "NVDA", "action": None, "shares": "?",
                         "price": "?", "traded_at": "zzz", "id": 1}])
    sc = te.review_scope(bad, _h(NVDA=1))
    assert "NVDA" in sc
    assert te.review_scope(pd.DataFrame({"x": [1]}), _h(NVDA=1))["NVDA"]["start"] is None


def test_closing_sell_date_skips_rows_held_stop_skips():
    # an unreadable-price SELL is skipped by held_stop's replay; so is it here
    rows = _j(NVDA)
    rows.loc[1, "price"] = "bad"
    ep = hs.episode_from_journal("NVDA", rows, 20, shares_tol=TOL)
    assert ep["status"] in ("ok", "mismatch")
    ex = te._ticker_rows("NVDA", rows)
    assert te._closing_sell_date(ex, 0) is None          # no closing SELL was counted
    assert ep["last_exit"] is None                       # ...and held_stop agrees


# ── scope_to_holding ─────────────────────────────────────────────────────────
def test_scope_to_holding_identity_cases():
    df = _frame(_rv("NVDA", "BROKEN", "2026-12-13T14:00:00+00:00", "2026-11-09"))
    assert trs.scope_to_holding(None, _scope(S, X)) is None
    assert trs.scope_to_holding(df, None) is df
    empty = df.iloc[0:0]
    assert trs.scope_to_holding(empty, _scope(S, X)) is empty
    assert trs.scope_to_holding(df, {"NVDA": {"start": S, "last_exit": None,
                                              "has_thesis": False}}) is df
    assert trs.scope_to_holding(df, {}) is df
    nocol = pd.DataFrame({"status": ["BROKEN"]})
    assert trs.scope_to_holding(nocol, _scope(S, X)) is nocol
    assert trs.debrief_broken(nocol, ["NVDA"]) is None


def test_has_thesis_false_with_exit_drops_that_ticker_only():
    df = _frame(_rv("NVDA", "BROKEN", "2026-12-13T14:00:00+00:00", "2026-12-05"),
                _rv("AAPL", "BROKEN", "2026-12-13T14:00:00+00:00", "2026-11-01"))
    out = trs.scope_to_holding(df, _scope(S, X, has=False))
    assert list(out["ticker"]) == ["AAPL"]
    assert list(out.columns) == list(df.columns)


def test_date_rule_boundaries_x_dropped_x_plus_one_kept():
    df = _frame(_rv("NVDA", "A", "2026-12-13T14:00:00+00:00", "2026-11-12"),
                _rv("NVDA", "B", "2026-12-13T14:00:00+00:00", "2026-11-13"))
    out = trs.scope_to_holding(df, _scope(S, X, has=True))
    assert list(out["status"]) == ["B"]


def test_same_day_exit_and_rebuy_keeps_start_day_drops_the_day_before():
    d = date(2026, 12, 2)
    df = _frame(_rv("NVDA", "A", "2026-12-13T14:00:00+00:00", "2026-12-01"),
                _rv("NVDA", "B", "2026-12-13T14:00:00+00:00", "2026-12-02"))
    out = trs.scope_to_holding(df, _scope(d, d, has=True))
    assert list(out["status"]) == ["B"]


def test_has_thesis_unknown_applies_the_date_rule():
    df = _frame(_rv("NVDA", "OLD", "2026-12-13T14:00:00+00:00", "2026-11-09"),
                _rv("NVDA", "NEW", "2026-12-13T14:00:00+00:00", "2026-12-02"))
    out = trs.scope_to_holding(df, _scope(S, X, has=None))
    assert list(out["status"]) == ["NEW"]


def test_start_none_and_not_held_are_kept():
    df = _frame(_rv("NVDA", "BROKEN", "2026-12-13T14:00:00+00:00", "2026-11-09"),
                _rv("AAPL", "BROKEN", "2026-12-13T14:00:00+00:00", "2026-11-09"))
    assert trs.scope_to_holding(df, _scope(None, X, has=False)) is df


def test_bug_guard_trade_date_is_read_literally_not_via_utc():
    # "2026-12-03" read as UTC midnight is 12-02 ET: a one-day-early read would be
    # <= X? Use X = 12-02 so the early read would DROP a row that is truly 12-03.
    df = _frame(_rv("NVDA", "KEEP", "2026-12-13T14:00:00+00:00", "2026-12-03"))
    out = trs.scope_to_holding(df, _scope(date(2026, 12, 3), date(2026, 12, 2), has=True))
    assert list(out["status"]) == ["KEEP"]


def test_reviewed_at_fallback_is_the_et_day():
    # 01:30 UTC on 12-03 is 20:30 ET on 12-02 -> dated 12-02 = X -> dropped
    df = _frame(_rv("NVDA", "DROP", "2026-12-03T01:30:00+00:00", None))
    out = trs.scope_to_holding(df, _scope(date(2026, 12, 4), date(2026, 12, 2), has=True))
    assert len(out) == 0


def test_both_dates_unreadable_keeps():
    df = _frame(_rv("NVDA", "KEEP", "garbage", "also garbage"))
    assert trs.scope_to_holding(df, _scope(S, X, has=True)) is df


def test_trade_date_types_and_missing_column():
    ts = pd.Timestamp("2026-11-09 23:30", tz="UTC")
    rows = [_rv("NVDA", "T", "2026-12-13T14:00:00+00:00", ts),
            _rv("NVDA", "D", "2026-12-13T14:00:00+00:00", date(2026, 12, 5)),
            _rv("NVDA", "G", "2026-12-13T14:00:00+00:00", 12345)]
    out = trs.scope_to_holding(_frame(*rows), _scope(S, X, has=True))
    # Timestamp keeps its own date (11-09 <= X dropped); a date after X kept;
    # garbage falls back to reviewed_at 12-13 (kept)
    assert list(out["status"]) == ["D", "G"]
    nodate = pd.DataFrame([{"ticker": "NVDA", "status": "X",
                            "reviewed_at": "2026-12-13T14:00:00+00:00"}])
    assert trs.scope_to_holding(nodate, _scope(S, X, has=True)) is nodate


def test_order_columns_and_ticker_case_whitespace_preserved():
    df = _frame(_rv(" nvda ", "N1", "2026-12-13T14:00:00+00:00", "2026-12-05"),
                _rv("AAPL", "A", "2026-12-12T14:00:00+00:00", "2026-01-01"),
                _rv("nvda", "OLD", "2026-12-11T14:00:00+00:00", "2026-11-09"))
    out = trs.scope_to_holding(df, _scope(S, X, has=True))
    assert list(out["status"]) == ["N1", "A"] and list(out.columns) == list(df.columns)


# ── held_summary / thesis card wording ───────────────────────────────────────
def test_held_summary_no_review_this_holding():
    raw = _frame(_rv("NVDA", "BROKEN", "2026-12-13T14:00:00+00:00", "2026-11-09"),
                 _rv("AAPL", "INTACT", "2026-12-13T14:00:00+00:00", "2026-11-01"))
    scoped = trs.scope_to_holding(raw, _scope(S, X, has=False))
    h = trs.held_summary(scoped, {"NVDA", "AAPL"}, raw_df=raw)
    assert h["no_review_this_holding"] == ["NVDA"] and h["n_reviewed"] == 1
    assert trs.held_summary(scoped, {"NVDA", "AAPL"})["no_review_this_holding"] == []
    only = trs.scope_to_holding(raw.iloc[:1], _scope(S, X, has=False))
    h = trs.held_summary(only, {"NVDA"}, raw_df=raw.iloc[:1])
    assert h["n_reviewed"] == 0 and h["no_review_this_holding"] == ["NVDA"]
    assert trs.held_summary(None, {"NVDA"}, raw_df=raw) is None


def test_plain_fixture_is_byte_identical_with_and_without_scope():
    rows = [("BUY", 6, "2026-12-01T15:00:00+00:00", "t"),
            ("BUY", 4, "2026-12-08T15:00:00+00:00", None)]
    sc = te.review_scope(_j(rows), _h(NVDA=10))
    df = _frame(_rv("NVDA", "BROKEN", "2026-12-13T14:00:00+00:00", "2026-12-01"),
                _rv("NVDA", "INTACT", "2026-12-06T14:00:00+00:00", "2026-12-01"),
                _rv("AAPL", "WEAKENING", "2026-12-06T14:00:00+00:00", "2026-01-01"))
    out = trs.scope_to_holding(df, sc)
    assert out is df
    held = {"NVDA", "AAPL"}
    assert trs.broken_tickers(out) == trs.broken_tickers(df)
    assert trs.broken_review_days(out) == trs.broken_review_days(df)
    assert trs.held_summary(out, held) == trs.held_summary(df, held)
    assert trs.debrief_broken(out, held) == trs.debrief_broken(df, held)
    assert trs.held_summary(out, held, raw_df=df)["no_review_this_holding"] == []


def test_thesis_card_reason_for_earlier_position_only():
    c = tc.assemble_thesis_card("NVDA", thesis_review_row={}, earlier_only=True)
    assert c["f1_review"]["reason"] == tc.REASON_NO_REVIEW_THIS_HOLDING
    c = tc.assemble_thesis_card("NVDA", thesis_review_row={})
    assert c["f1_review"]["reason"] == tc.REASON_NO_REVIEW
    assert tc.REASON_NO_REVIEW_THIS_HOLDING == (
        "No thesis review for this holding; the saved ones were for an earlier position.")


# ── invariants: the writers' own rows are never scoped out ───────────────────
def _written_rows(rows, shares):
    """The trade_date each writer would stamp on a review of the episode's thesis."""
    j = _j(rows)
    ep = te.episode_thesis("NVDA", j, shares)
    assert ep["status"] == "ok"
    lane = tt.et_trade_date(ep["traded_at"]).isoformat()   # cron_runner's expression
    app = ep["latest_buy_date"].isoformat()                # AI Insights' expression
    return j, lane, app


@pytest.mark.parametrize("rows,shares", [
    ([("BUY", 10, "2026-11-09T15:00:00+00:00", "old"),
      ("SELL", 10, "2026-11-12T15:00:00+00:00", None),
      ("BUY", 10, "2026-12-02T15:00:00+00:00", "new")], 10),                    # plain
    ([("BUY", 10, "2026-11-09T15:00:00+00:00", "old"),
      ("SELL", 10, "2026-11-12T15:00:00+00:00", None),
      ("BUY", 10, "2026-12-03T01:30:00+00:00", "new")], 10),                    # evening fill
    ([("BUY", 10, "2026-12-02T14:00:00+00:00", "old"),
      ("SELL", 10, "2026-12-02T15:00:00+00:00", None),
      ("BUY", 10, "2026-12-02T16:00:00+00:00", "new")], 10),                    # same-day re-buy
])
def test_writers_own_review_rows_are_never_scoped_out(rows, shares):
    j, lane, app = _written_rows(rows, shares)
    sc = te.review_scope(j, _h(NVDA=shares))
    for td in (lane, app):
        df = _frame(_rv("NVDA", "OK", "2026-12-13T14:00:00+00:00", td))
        assert trs.scope_to_holding(df, sc) is df, (td, sc)


def test_live_nvda_case_end_to_end():
    j = _j(NVDA)
    sc = te.review_scope(j, _h(NVDA=10))
    raw = _frame(
        _rv("NVDA", "BROKEN", "2026-11-11T14:00:00+00:00", "2026-11-09"),
        _rv("NVDA", "BROKEN", "2026-12-06T14:00:00+00:00", "2026-11-09"),
        _rv("NVDA", "BROKEN", "2026-12-13T14:00:00+00:00", "2026-11-09"),
        _rv("NVDA", "BROKEN", "2026-12-05T20:00:00+00:00", "2026-12-02"),
    ).sort_values("reviewed_at", ascending=False)
    scoped = trs.scope_to_holding(raw, sc)
    assert len(scoped) == 0
    assert trs.broken_tickers(scoped) == set()
    assert trs.broken_review_days(scoped) == {}
    assert trs.debrief_broken(scoped, {"NVDA"}) == []
    h = trs.held_summary(scoped, {"NVDA"}, raw_df=raw)
    assert h["no_review_this_holding"] == ["NVDA"]
    # thesis B written on the re-buy + a new review: B's verdict shows
    rows = list(NVDA)
    rows[2] = ("BUY", 5, "2026-12-02T15:00:00+00:00", "thesis B")
    sc2 = te.review_scope(_j(rows), _h(NVDA=10))
    raw2 = pd.concat([_frame(_rv("NVDA", "WEAKENING", "2026-12-14T14:00:00+00:00",
                                 "2026-12-02")), raw], ignore_index=True)
    scoped2 = trs.scope_to_holding(raw2, sc2)
    assert trs.latest_per_ticker(scoped2)["status"].tolist() == ["WEAKENING"]
    assert trs.broken_tickers(scoped2) == set()
    assert trs.held_summary(scoped2, {"NVDA"}, raw_df=raw2)["no_review_this_holding"] == []


def test_legacy_residual_is_pinned_a_prefix_app_row_shows_as_b():
    # KNOWN, ACCEPTED (owner 2026-12-18): a pre-fix app "Re-evaluate" row that
    # reviewed the OLD thesis but was stamped with the re-buy's date (the app wrote
    # the latest BUY date) cannot be told apart from B's review; it shows as B's
    # verdict until B's first review replaces it. Pinned so it stays visible.
    rows = list(NVDA)
    rows[2] = ("BUY", 5, "2026-12-02T15:00:00+00:00", "thesis B")
    sc = te.review_scope(_j(rows), _h(NVDA=10))
    legacy = _frame(_rv("NVDA", "BROKEN", "2026-12-05T20:00:00+00:00", "2026-12-07"))
    scoped = trs.scope_to_holding(legacy, sc)
    assert trs.broken_tickers(scoped) == {"NVDA"}


def test_fail_safe_start_none_keeps_a_broken_in_the_set():
    sc = te.review_scope(_j(NVDA[:2]), _h(NVDA=10))        # closed journal, held
    raw = _frame(_rv("NVDA", "BROKEN", "2026-12-13T14:00:00+00:00", "2026-11-09"))
    assert trs.broken_tickers(trs.scope_to_holding(raw, sc)) == {"NVDA"}


def test_save_block_decision():
    held = _h(NVDA=10)
    closed = te.episode_thesis("NVDA", _j(NVDA[:2]), 10)      # mismatch from zero
    assert closed["status"] == "unknown" and closed["unknown_reason"] == "no_open_position"
    assert te.save_allowed(closed) is False
    none_ep = te.episode_thesis("NVDA", _j(NVDA), 10)
    assert none_ep["status"] == "none_this_episode" and te.save_allowed(none_ep)
    rows = list(NVDA)
    rows[2] = ("BUY", 5, "2026-12-02T15:00:00+00:00", "B")
    assert te.save_allowed(te.episode_thesis("NVDA", _j(rows), 10))
    assert te.save_allowed(te.episode_thesis("NVDA", None, 10))          # unreadable
    assert te.save_allowed(te.episode_thesis("NVDA", _j(NVDA), None))    # shares unreadable
    assert te.save_allowed(None) and te.save_allowed({})
    assert held is not None


def test_thesis_buy_row_is_the_episode_thesis_buy():
    rows = [("BUY", 6, "2026-12-01T15:00:00+00:00", "first buy thesis"),
            ("BUY", 4, "2026-12-08T15:00:00+00:00", None)]
    j = _j(rows)
    r = te.thesis_buy_row("NVDA", j, te.episode_thesis("NVDA", j, 10))
    assert r is not None and r["user_thesis"] == "first buy thesis"
    j2 = _j(NVDA)
    assert te.thesis_buy_row("NVDA", j2, te.episode_thesis("NVDA", j2, 10)) is None


# ── AST pins (parsed INSIDE the tests) ───────────────────────────────────────
def _calls(tree, name):
    return [n for n in ast.walk(tree)
            if isinstance(n, ast.Call)
            and getattr(n.func, "attr", getattr(n.func, "id", None)) == name]


def _src(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_every_app_reader_scopes_its_loaded_frame():
    tree = shared_tree(ROOT / "app.py")
    # Brief, Summary, Signal Coherence, Thesis card, Weekly Debrief, AI Insights
    assert len(_calls(tree, "load_thesis_reviews_or_none")) == 6
    assert len(_calls(tree, "scope_to_holding")) == 6
    assert len(_calls(tree, "review_scope")) == 6
    src = _src("app.py")
    for marker in ("_bt_reviews = thesis_review_status.scope_to_holding(",
                   "thesis_review_status.scope_to_holding(_sm_raw, _sm_scope)",
                   "_sca_reviews_df = thesis_review_status.scope_to_holding(",
                   "_tc_review_df = thesis_review_status.scope_to_holding(",
                   "_wd_reviews_scoped = thesis_review_status.scope_to_holding(",
                   "_reviews_scoped_ai = thesis_review_status.scope_to_holding("):
        assert marker in src, marker


def test_brief_stamp_includes_the_scope_basis_and_one_scoped_frame_feeds_both():
    src = _src("app.py")
    assert '_bt_stamp = f"{_bt_today_iso}|{_bt_basis}"' in src
    assert 'st.session_state.get("_broken_thesis_tickers_date") != _bt_stamp' in src
    assert 'st.session_state["_broken_thesis_tickers_date"] = _bt_stamp' in src
    assert "_te_bt.scope_basis(_bt_scope)" in src
    tree = shared_tree(ROOT / "app.py")
    for fn in ("broken_tickers", "broken_review_days"):
        args = [ast.unparse(c.args[0]) for c in _calls(tree, fn)
                if c.args and ast.unparse(c.args[0]) == "_bt_reviews"]
        assert args == ["_bt_reviews"], fn
    # the pops elsewhere still clear the (renamed-value) stamp key
    assert src.count('st.session_state.pop("_broken_thesis_tickers_date", None)') == 2


def test_summary_renders_no_review_this_holding_and_passes_raw():
    src = _src("app.py")
    assert "raw_df=_sm_raw" in src
    assert '_sm_th_vals.get("no_review_this_holding", [])' in src
    assert "no review for this holding: " in src


def test_ai_insights_duplicate_guards_stay_on_the_raw_frame_and_unknown_shows_rv():
    src = _src("app.py")
    assert "_ta.same_review_today(_ticker, _h, _thesis_reviews_df, _today_et())" in src
    assert "_ticker, _ckpt_h, _thesis_reviews_df, _today_et()" in src
    assert "for _, _rv in _reviews_scoped_ai.iterrows():" in src
    assert "_te_ai.UNKNOWN_REVIEW_PREFIX" in src
    assert "if not _te_ai.save_allowed(_ep_ai):" in src
    assert "st.info(_te_ai.SAVE_BLOCKED_NOTE)" in src
    assert "_te_ai.held_shares_map(_hdf_ai)" in src


def test_thesis_card_uses_episode_thesis_for_held_names_and_scoped_diff():
    src = _src("app.py")
    assert "_te_tc.episode_thesis(" in src and "_te_tc.thesis_buy_row(" in src
    assert "earlier_only=_tc_earlier_only" in src
    tree = shared_tree(ROOT / "app.py")
    assert any("_tc_review_df" in ast.unparse(n) for n in _calls(tree, "len"))


def test_cron_debrief_scopes_before_debrief_broken_and_idempotency_stays_raw():
    tree = shared_tree(ROOT / "cron_runner.py")
    scope = _calls(tree, "scope_to_holding")
    broken = _calls(tree, "debrief_broken")
    assert len(scope) == 1 and len(broken) == 1
    assert scope[0].lineno < broken[0].lineno
    assert ast.unparse(broken[0].args[0]) == "_reviews_scoped"
    assert "_te_wd.review_scope(inputs[\"trades_df\"], _holdings_df)" in _src("cron_runner.py")
    src = _src("cron_runner.py")
    assert "_existing_reviews = db.load_thesis_reviews()" in src
    assert "_te.held_shares_map(_hd)" in src
    assert [ast.unparse(c.args[1]) for c in _calls(tree, "already_reviewed_today")] == [
        "_existing_reviews"]


def test_census_every_review_load_site_is_scoped_or_allowlisted():
    # Every call of load_thesis_reviews / load_thesis_reviews_or_none in app.py,
    # cron_runner.py and EVERY stock_analyzer/*.py, by (file, name) -> expected count.
    # The scoped readers are named in the AST tests above; the rest are allowlisted
    # with the reason. A NEW call site anywhere changes the map and fails here.
    expected = {
        ("app.py", "load_thesis_reviews_or_none"): 6,       # Brief, Summary, SCA, card,
        #                                       Weekly Debrief, AI Insights: all scoped
        ("cron_runner.py", "load_thesis_reviews_or_none"): 1,   # _run_debrief, scoped
        ("cron_runner.py", "load_thesis_reviews"): 1,           # idempotency, unscoped on purpose
        ("stock_analyzer/data_maintenance.py", "load_thesis_reviews"): 1,   # check 4
    }
    names = ("load_thesis_reviews", "load_thesis_reviews_or_none")
    found = {}
    files = ["app.py", "cron_runner.py"] + sorted(
        p.relative_to(ROOT).as_posix() for p in (ROOT / "stock_analyzer").glob("*.py"))
    for rel in files:
        src = _src(rel)
        if not any(n in src for n in names):
            continue
        tree = shared_tree(ROOT / rel) if rel in ("app.py", "cron_runner.py") \
            else ast.parse(src)
        for n in names:
            k = len(_calls(tree, n))
            if k:
                found[(rel, n)] = k
    # db.py only DEFINES the loaders (a call inside db.py would show up here too)
    assert found == expected, found


def test_writer_end_trade_date_expressions_are_pinned():
    app = _src("app.py")
    assert app.count("_trade_date = _trade_date_by_ticker.get(_ticker) or _today_et().isoformat()") == 2
    assert '"trade_date":  (trade_time.et_trade_date(row.get("traded_at")) or today).isoformat(),' in _src(
        "cron_runner.py")


# ── N1 C2b review fixes 4 and 10 ─────────────────────────────────────────────
def test_no_thesis_ever_but_closed_journal_is_unknown_and_blocks_the_save():
    rows = [("BUY", 10, "2026-11-09T15:00:00+00:00", None),
            ("SELL", 10, "2026-11-12T15:00:00+00:00", None)]
    r = te.episode_thesis("NVDA", _j(rows), 10)
    assert r["status"] == "unknown" and r["unknown_reason"] == "no_open_position"
    assert te.save_allowed(r) is False


def test_no_thesis_ever_with_an_open_position_stays_none_this_episode():
    rows = [("BUY", 10, "2026-12-01T15:00:00+00:00", None),
            ("BUY", 2, "2026-12-03T15:00:00+00:00", None)]
    r = te.episode_thesis("NVDA", _j(rows), 12)
    assert r["status"] == "none_this_episode" and r["prior"] is None
    assert r["unknown_reason"] is None and te.save_allowed(r)
    assert r["episode_start"] == date(2026, 12, 1)
    assert r["latest_buy_date"] == date(2026, 12, 3)
    # a name with no journal rows at all keeps reading "none_this_episode"
    assert te.episode_thesis("ZZZ", _j(rows), 10)["status"] == "none_this_episode"


def test_thesis_card_unknown_episode_says_couldnt_check_not_no_thesis():
    row = {"thesis_unchecked": True, "user_thesis": None, "trade_date": "2026-11-09"}
    c = tc.assemble_thesis_card("NVDA", trade_row=row)
    assert c["thesis"]["reason"] == tc.REASON_THESIS_UNCHECKED
    assert c["pre_mortem"]["reason"] == tc.REASON_THESIS_UNCHECKED
    assert "Couldn't check which thesis belongs to this holding" in tc.REASON_THESIS_UNCHECKED
    blank = {"user_thesis": None, "trade_date": "2026-11-09"}
    assert tc.assemble_thesis_card("NVDA", trade_row=blank)["thesis"]["reason"] == tc.REASON_NO_THESIS
    src = _src("app.py")
    assert '_tc_thesis_unchecked = _tc_ep.get("status") == "unknown"' in src
    assert '"thesis_unchecked":            _tc_thesis_unchecked,' in src


def test_cron_wording_for_candidates_that_all_dropped_out_is_pinned():
    src = _src("cron_runner.py")
    assert "_n_thesis_buys_held = len(_thesis_candidates)" in src
    assert "thesis: no held name has a thesis for its current holding — skip." in src
    assert "thesis: no open positions have a user thesis yet — skip." in src

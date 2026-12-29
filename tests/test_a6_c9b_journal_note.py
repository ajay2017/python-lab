"""A6 C9b (lead, failing first; spec c:/tmp/a6_handoff/a6_c9_spec.md "C9b" + the adversarial pass, owner
2026-12-24 OQ1/OQ2/OQ4 as recommended): the 📒 Trade Journal BUY confirm states which holds on the name
still stand after a trade.

- 📋 Watchlist's held-today cache: an ENTRY_HELD (market) hold always stands; a portfolio-fit hold stands
  only on a FRESH cache, else "No buy decision: … 📋 Watchlist's last check. Open 📋 Watchlist to re-check."
  ("hasn't checked" when the stamp is ABSENT, adversarial F6). No Home button: Home can't rebuild it.
- Grow Today's per-ticker hold: the market buckets stand on a same-day memo whatever the epoch (a RESTORE:
  HEAD's epoch gate silenced them after any trade); the book buckets stand only at the current epoch, else
  "No buy decision: … 🏠 Home's last check. 🔄 Refresh from Home."
- Grow Today's whole-day hold stands on a same-day memo, except a `pre_open` phase (time-expired after the
  open, adversarial F3: no line on a stale epoch) and `trades_unread` (it depends on the trades: withheld
  on a stale epoch, lead addition).
- With the current epoch and a FRESH cache the note is byte-identical to HEAD."""
import ast
import pathlib
import re
from datetime import date

import pytest

from stock_analyzer import coord_freshness as cf
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import redeploy_buy_check as rbc
from stock_analyzer import stale_withhold as sw
from tests._ast_cache import parse_file_cached

_APP = pathlib.Path(__file__).resolve().parent.parent / "app.py"
_SW = pathlib.Path(sw.__file__)
_TODAY = date(2026, 12, 24)
_TD = "2026-12-24"
_EPOCH = 7
_STALE_EPOCH = 6
_REFRESH = "🔄 Refresh from Home."

_MARKET = ("macro_blocked_picks", "earnings_unknown_picks", "earnings_waiting", "news_skipped",
           "flat_day_held", "price_held_picks",    # price_held_picks: XcheckGrowTodaySize C1
           # D1 C3: the own-chart lists are decided from the ticker's own chart (neither the holdings
           # nor its sector), so they stand after a trade on a same-day memo, like price_held_picks
           "deterioration_held_picks", "deterioration_unread_picks")
_BOOK = ("sector_blocked_picks", "sector_unknown_picks", "beta_blocked_picks", "beta_unknown_picks",
         "fit_unpriced_picks", "group_held_picks", "group_held_adds", "group_held_other")

_HOME_CHANGED = ("No buy decision: your holdings or sectors changed after 🏠 Home's last check. "
                 "🔄 Refresh from Home.")
_WL_CHANGED = ("No buy decision: your holdings or sectors changed after 📋 Watchlist's last check. "
               "Open 📋 Watchlist to re-check.")
_WL_UNREAD = ("No buy decision: 📋 Watchlist hasn't checked today's holdings yet. "
              "Open 📋 Watchlist to re-check.")
_FALLBACK = "No buy decision: the app's holds on this name couldn't be checked."


def _item(bucket, ticker="AAA"):
    if bucket in ("earnings_waiting", "news_skipped"):
        return {"ticker": ticker, "label": f"{bucket} label", "one_liner": f"{bucket} line"}
    return {"ticker": ticker, "reason": f"{bucket} reason", "clears_when": "later"}


def _grow(bucket=None, ticker="AAA", day_hold=None):
    g = {"new_picks": [], "entry_hold": day_hold}
    if bucket:
        g[bucket] = [_item(bucket, ticker)]
    return g


def _day_hold(check="trend", phase=None):
    h = {"check": check, "reason": f"{check} day reason", "clears_when": "later"}
    if phase is not None:
        h["phase"] = phase
    return h


def _wl(ticker="AAA", reason="held by the shared entry check", fit=None, day=_TD, with_fit=True):
    c = {"day": day, "held": {ticker: reason}}
    if with_fit:
        c["fit"] = list(fit or [])
    return c


def _note(ticker="AAA", *, held_cache=None, fresh=cf.FRESH, grow=None, brief_date=_TD, today=_TODAY,
          brief_epoch=_EPOCH, epoch=_EPOCH):
    return sw.journal_buy_note(ticker, held_cache=held_cache, held_cache_freshness=fresh, grow=grow,
                               brief_date=brief_date, today=today, brief_epoch=brief_epoch, epoch=epoch)


def _head(ticker="AAA", *, held_cache=None, grow=None, brief_date=_TD, today=_TODAY, brief_epoch=_EPOCH,
          epoch=_EPOCH):
    kw = {"brief_date": brief_date, "today": today, "brief_epoch": brief_epoch, "epoch": epoch}
    return ee.journal_hold_note(ticker, held_cache, today.isoformat(),
                                grow_hold=rbc.grow_ticker_hold(grow, ticker, **kw),
                                grow_entry_hold=rbc.grow_day_hold(grow, **kw))


def _ans(text, withheld=False, refresh=False):
    return {"text": text, "withheld": withheld, "refresh": refresh}


# ── (1) HEAD equality on the current epoch + a FRESH cache ──────────────────

_HEAD_CASES = (
    [("wl_entry", {"held_cache": _wl()}),
     ("wl_fit", {"held_cache": _wl(reason="sector over its cap", fit=["AAA"])}),
     ("nothing", {}),
     ("day_hold", {"grow": _grow(day_hold=_day_hold())}),
     ("day_hold_pre_open", {"grow": _grow(day_hold=_day_hold("tone_not_today", "pre_open"))}),
     ("day_hold_trades_unread", {"grow": _grow(day_hold=_day_hold("trades_unread"))})]
    + [(b, {"grow": _grow(b)}) for b in _MARKET + _BOOK])


@pytest.mark.parametrize("name,kw", _HEAD_CASES, ids=[c[0] for c in _HEAD_CASES])
def test_current_epoch_fresh_cache_is_byte_identical_to_head(name, kw):
    want = _head(**kw)
    got = _note(**kw)
    assert got == _ans(want)


# ── (2) Watchlist cache: market holds stand, fit holds need a FRESH cache ───

def test_stale_watchlist_fit_hold_is_withheld_with_watchlist_wording():
    got = _note(held_cache=_wl(reason="sector over its cap", fit=["AAA"]), fresh=cf.STALE)
    assert got == _ans(_WL_CHANGED, withheld=True, refresh=False)


def test_absent_stamp_watchlist_fit_hold_reads_unread_not_changed():
    got = _note(held_cache=_wl(reason="sector over its cap", fit=["AAA"]), fresh=cf.ABSENT)
    assert got == _ans(_WL_UNREAD, withheld=True, refresh=False)


@pytest.mark.parametrize("fresh", [cf.STALE, cf.ABSENT])
def test_watchlist_entry_held_hold_stands_on_a_stale_cache(fresh):
    got = _note(held_cache=_wl(reason="the macro event is today", fit=[]), fresh=fresh)
    assert got == _ans("Note: AAA is held today — the macro event is today.")


def test_cache_without_fit_key_fails_closed_as_fit():
    stale = _note(held_cache=_wl(with_fit=False), fresh=cf.STALE)
    assert stale == _ans(_WL_CHANGED, withheld=True, refresh=False)
    fresh = _note(held_cache=_wl(with_fit=False), fresh=cf.FRESH)
    assert fresh == _ans("Note: AAA is held today — held by the shared entry check.")


@pytest.mark.parametrize("bad_fit", ["AAA", 7, None, {"AAA": 1}])
def test_non_list_fit_counts_as_fit(bad_fit):
    c = _wl()
    c["fit"] = bad_fit
    assert _note(held_cache=c, fresh=cf.STALE)["withheld"] is True


def test_watchlist_cache_from_another_day_says_nothing():
    assert _note(held_cache=_wl(day="2026-12-23", fit=["AAA"]), fresh=cf.STALE) == _ans(None)


# ── (3) Grow per-ticker buckets and the whole-day hold on a stale epoch ─────

@pytest.mark.parametrize("bucket", _MARKET)
def test_market_bucket_stands_on_a_stale_epoch(bucket):
    g = _grow(bucket)
    got = _note(grow=g, epoch=_EPOCH, brief_epoch=_STALE_EPOCH)
    want = _head(grow=g, brief_epoch=_STALE_EPOCH, epoch=_STALE_EPOCH)
    assert want and got == _ans(want)


@pytest.mark.parametrize("bucket", _BOOK)
def test_book_bucket_is_withheld_on_a_stale_epoch(bucket):
    got = _note(grow=_grow(bucket), brief_epoch=_STALE_EPOCH)
    assert got == _ans(_HOME_CHANGED, withheld=True, refresh=True)


def test_sector_unknown_is_withheld_on_a_stale_epoch():
    # adversarial F4: a sector edit bumps the epoch and can classify the name
    assert _note(grow=_grow("sector_unknown_picks"), brief_epoch=_STALE_EPOCH)["withheld"] is True


@pytest.mark.parametrize("hold", [_day_hold("trend"), _day_hold("tone_unread"),
                                  _day_hold("macro_unread"),
                                  _day_hold("tone_not_today", "after_close"),
                                  _day_hold("tone_not_today", "closed_day")])
def test_whole_day_market_hold_stands_on_a_stale_epoch(hold):
    g = _grow(day_hold=hold)
    got = _note(grow=g, brief_epoch=_STALE_EPOCH)
    assert got == _ans(f"Note: 🏠 Grow Today is holding new buys today — {hold['reason']}.")


def _merged_trend_pre_open():
    h = _day_hold("tone_not_today", "pre_open")
    h["also_check"] = "trend"
    return h


@pytest.mark.parametrize("hold", [_day_hold("tone_not_today", "pre_open"),
                                  _day_hold("tone_unread", "pre_open"),
                                  _merged_trend_pre_open()])
def test_pre_open_whole_day_hold_is_withheld_on_a_stale_epoch(hold):
    # reviewer N1: a merged trend / unread hold rides inside a pre-open hold, so after a trade it
    # reads the Home sentence (🔄 re-decides it), never silence and never the possibly expired hold
    got = _note(grow=_grow(day_hold=hold), brief_epoch=_STALE_EPOCH)
    assert got == _ans(_HOME_CHANGED, withheld=True, refresh=True)


def test_trades_unread_whole_day_hold_is_withheld_on_a_stale_epoch():
    got = _note(grow=_grow(day_hold=_day_hold("trades_unread")), brief_epoch=_STALE_EPOCH)
    assert got == _ans(_HOME_CHANGED, withheld=True, refresh=True)


# ── (4) precedence ──────────────────────────────────────────────────────────

def test_withheld_book_bucket_plus_day_hold_states_the_day_hold():
    g = _grow("beta_blocked_picks", day_hold=_day_hold("trend"))
    got = _note(grow=g, brief_epoch=_STALE_EPOCH)
    assert got == _ans("Note: 🏠 Grow Today is holding new buys today — trend day reason.")


def test_stale_watchlist_fit_plus_current_grow_book_hold_states_the_grow_hold():
    g = _grow("beta_blocked_picks")
    got = _note(held_cache=_wl(fit=["AAA"]), fresh=cf.STALE, grow=g)
    assert got == _ans("Note: AAA is held in today's 🏠 Grow Today — beta_blocked_picks reason.")


def test_both_withheld_states_the_home_line():
    got = _note(held_cache=_wl(fit=["AAA"]), fresh=cf.STALE, grow=_grow("group_held_picks"),
                brief_epoch=_STALE_EPOCH)
    assert got == _ans(_HOME_CHANGED, withheld=True, refresh=True)


def test_withheld_watchlist_fit_plus_stale_market_bucket_states_the_market_hold():
    got = _note(held_cache=_wl(fit=["AAA"]), fresh=cf.STALE, grow=_grow("earnings_waiting"),
                brief_epoch=_STALE_EPOCH)
    assert got["text"].startswith("Note: AAA is held in today's 🏠 Grow Today — ")
    assert got["withheld"] is False


# ── (5) bucket sets ─────────────────────────────────────────────────────────

def test_bucket_sets_partition_grows_hold_buckets():
    assert sw._GROW_MARKET_BUCKETS == frozenset(_MARKET)
    assert sw._GROW_BOOK_BUCKETS == frozenset(_BOOK)
    assert not (sw._GROW_MARKET_BUCKETS & sw._GROW_BOOK_BUCKETS)
    assert set(rbc._GROW_PICK_HOLD_BUCKETS) == sw._GROW_MARKET_BUCKETS | sw._GROW_BOOK_BUCKETS


def test_unknown_bucket_counts_as_book(monkeypatch):
    monkeypatch.setattr(rbc, "_GROW_PICK_HOLD_BUCKETS", rbc._GROW_PICK_HOLD_BUCKETS + ("new_picks_held",))
    g = {"new_picks_held": [{"ticker": "AAA", "reason": "r"}]}
    assert _note(grow=g, brief_epoch=_STALE_EPOCH) == _ans(_HOME_CHANGED, withheld=True, refresh=True)


# ── (6) a market hold is never replaced by "No buy decision" ───────────────

@pytest.mark.parametrize("bucket", _MARKET)
def test_market_hold_never_reads_no_buy_decision(bucket):
    for fresh in (cf.FRESH, cf.STALE, cf.ABSENT):
        got = _note(held_cache=_wl(fit=["AAA"]), fresh=fresh, grow=_grow(bucket),
                    brief_epoch=_STALE_EPOCH)
        assert not got["text"].startswith("No buy decision")


# ── (7) dates and epochs ────────────────────────────────────────────────────

def test_saturday_with_friday_memo_and_cache_says_nothing():
    sat = date(2026, 12, 26)
    got = _note(held_cache=_wl(day="2026-12-25", fit=["AAA"]), fresh=cf.STALE,
                grow=_grow("beta_blocked_picks", day_hold=_day_hold()), brief_date="2026-12-25",
                today=sat, brief_epoch=_STALE_EPOCH)
    assert got == _ans(None)


@pytest.mark.parametrize("be", [None, True, False, "7"])
def test_unusable_memo_epoch_gives_no_grow_line(be):
    got = _note(grow=_grow("macro_blocked_picks", day_hold=_day_hold()), brief_epoch=be)
    assert got == _ans(None)


def test_backdated_buy_reads_todays_holds():
    # the confirm states today's holds; JournalNoteBackdatedBuyToday (L) is logged for the rest
    got = _note(grow=_grow("macro_blocked_picks"), brief_epoch=_STALE_EPOCH)
    assert got["text"] == "Note: AAA is held in today's 🏠 Grow Today — macro_blocked_picks reason."


def test_ticker_is_normalised():
    got = _note(" aaa ", held_cache=_wl(fit=["AAA"]), fresh=cf.STALE)
    assert got == _ans(_WL_CHANGED, withheld=True, refresh=False)


# ── (8) shape, never raises ─────────────────────────────────────────────────

_GARBAGE = [None, "x", 7, [], {"day": _TD, "held": "AAA"}, {"day": _TD, "held": {"AAA": None}, "fit": 3}]


@pytest.mark.parametrize("cache", _GARBAGE)
@pytest.mark.parametrize("grow", [None, "x", 7, [], {"entry_hold": "x"}, {"beta_blocked_picks": "AAA"}])
def test_never_raises_and_always_returns_all_keys(cache, grow):
    got = _note(held_cache=cache, fresh="weird", grow=grow, brief_epoch=_STALE_EPOCH)
    assert set(got) == {"text", "withheld", "refresh"}
    assert got["text"] is None or isinstance(got["text"], str)
    assert isinstance(got["withheld"], bool) and isinstance(got["refresh"], bool)


def test_internal_error_falls_back(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(ee, "journal_hold_note", boom)
    got = _note(held_cache=_wl())
    assert got == _ans(_FALLBACK, withheld=True, refresh=False)


@pytest.mark.parametrize("kw", [
    {"held_cache": _wl(fit=["AAA"]), "fresh": cf.STALE},
    {"held_cache": _wl(fit=["AAA"]), "fresh": cf.ABSENT},
    {"grow": _grow("beta_blocked_picks"), "brief_epoch": _STALE_EPOCH},
    {"grow": _grow(day_hold=_day_hold("trades_unread")), "brief_epoch": _STALE_EPOCH},
])
def test_refresh_iff_home_refresh_text_and_no_counts(kw):
    got = _note(**kw)
    assert got["refresh"] == (_REFRESH in got["text"])
    assert not re.search(r"\$|\*\*|\d|<|>", got["text"])


# ── (9) watchlist_held_cache gains `fit` ────────────────────────────────────

def test_watchlist_held_cache_fit_lists_fit_sourced_tickers():
    recs = [{"ticker": f"F{i}", "action": "NEAR_ENTRY", "suppression_kind": k, "portfolio_caution": "c"}
            for i, k in enumerate(sorted(ee._FIT_HELD_KINDS))]
    recs.append({"ticker": "eee", "action": "ENTRY_HELD", "hold_reason": "macro"})
    recs.append({"ticker": "rrr", "action": "NEAR_ENTRY", "suppression_kind": "rr"})
    c = ee.watchlist_held_cache(recs, _TD)
    assert c["fit"] == sorted(f"F{i}" for i in range(len(ee._FIT_HELD_KINDS)))
    assert "EEE" in c["held"] and "EEE" not in c["fit"]
    assert "RRR" not in c["held"] and "RRR" not in c["fit"]
    assert len(ee._FIT_HELD_KINDS) == 9


def test_watchlist_held_cache_duplicate_source_mirrors_held():
    # ENTRY_HELD overwrites a fit insert; a fit card after ENTRY_HELD does not insert
    a = ee.watchlist_held_cache([
        {"ticker": "AAA", "action": "NEAR_ENTRY", "suppression_kind": "beta", "portfolio_caution": "fit"},
        {"ticker": "AAA", "action": "ENTRY_HELD", "hold_reason": "entry"}], _TD)
    assert a["held"]["AAA"] == "entry" and a["fit"] == []
    b = ee.watchlist_held_cache([
        {"ticker": "AAA", "action": "ENTRY_HELD", "hold_reason": "entry"},
        {"ticker": "AAA", "action": "NEAR_ENTRY", "suppression_kind": "beta", "portfolio_caution": "fit"}], _TD)
    assert b["held"]["AAA"] == "entry" and b["fit"] == []
    c = ee.watchlist_held_cache([
        {"ticker": "AAA", "action": "NEAR_ENTRY", "suppression_kind": "beta", "portfolio_caution": "fit"},
        {"ticker": "AAA", "action": "NEAR_ENTRY", "suppression_kind": "sector", "portfolio_caution": "x"}], _TD)
    assert c["held"]["AAA"] == "fit" and c["fit"] == ["AAA"]
    assert ee.watchlist_held_cache(None, _TD) is None
    assert ee.watchlist_held_cache([], _TD) == {"day": _TD, "held": {}, "fit": []}


# ── (10) no top-level import cycle ──────────────────────────────────────────

def test_stale_withhold_has_no_top_level_import_of_the_entry_modules():
    tree = ast.parse(_SW.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] + [getattr(node, "module", "") or ""]
            assert not any("entry_eligibility" in n or "redeploy_buy_check" in n for n in names)


# ── (11) app.py wiring ──────────────────────────────────────────────────────

def _journal_block():
    src = _APP.read_text(encoding="utf-8")
    start = src.index('_pending_buy = st.session_state.get("_tj_pending_buy")')
    end = src.index('"✅ Confirm BUY"', start)
    return src, src[start:end + 200]


def test_journal_confirm_calls_journal_buy_note():
    src, seg = _journal_block()
    assert "stale_withhold.journal_buy_note(" in seg
    assert "**_memo_grow_kw(_pb_memo)" in seg
    assert '_get_or_offline(st.session_state, "_wl_held_cache")' in seg
    assert re.search(r'coord_freshness\.classify\([^)]*"_wl_held_cache"', seg, re.S)
    assert "_entry_elig.journal_hold_note(" not in src


def test_journal_confirm_order_and_refresh_gate():
    _, seg = _journal_block()
    i_prev = seg.index('_pb_prev["text"]')
    i_note = seg.index("stale_withhold.journal_buy_note(")
    i_btn = seg.index('"✅ Confirm BUY"')
    assert i_prev < i_note < i_btn
    m = re.search(r'if\s+_pb_jn\["refresh"\]:\s*\n\s*_render_stale_refresh\("tj_buy"\)', seg)
    assert m, "the tj_buy refresh button must be gated by _pb_jn['refresh']"
    assert seg.count('_render_stale_refresh("tj_buy")') == 1


def test_confirm_button_never_reads_the_note():
    tree = parse_file_cached(_APP)
    found = 0
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "button" and node.args
                and isinstance(node.args[0], ast.Constant) and node.args[0].value == "✅ Confirm BUY"):
            continue
        found += 1
        for kw in node.keywords:
            if kw.arg == "disabled":
                names = {n.id for n in ast.walk(kw.value) if isinstance(n, ast.Name)}
                assert "_pb_jn" not in names
    assert found == 1

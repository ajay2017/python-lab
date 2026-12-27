"""B3 / entry timing C1 (docs/plans/entry-timing.md; lane B spec T14-T16): the wiring of the
live price-stretch check.

* T14: the cron's Grow Today lane equals the app's (`_grow_lane_cache` vs `budget_view`'s
  `grow_tickers`; one `entry_rr_hold.in_lane` on both sides).
* T15: the cron for real, I/O mocked (the test_entry_holds_a1_wiring / test_watchlist_entry_cron
  style): `compute_watchlist_entries(grow_lane=...)`, the `stretch_unread` abstention, the
  `stretch_held` log list, `_run_scan` passing the lane, the log lines and the OQ1 failure line
  (owner OQ1 = yes: a `stretch_unread` that BINDS on a not-held name reddens the lane).
* T16: app.py is never imported; its wiring is pinned by AST / source (read-only).

No network, no DB, no live clock.
"""
from __future__ import annotations

import ast
import pathlib
from datetime import date

import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import budget_view, entry_eligibility as ee
from stock_analyzer import entry_rr_hold as erh
from stock_analyzer import headless_alert_engine as hae
from stock_analyzer import watchlist_lane_checks
from tests._ast_cache import shared_tree
from tests.test_entry_hold_c4b import _run_scan
from tests.test_entry_stretch_live import calm_df
from tests.test_watchlist_entry_cron import FLAT_CTX, SEMIS, TODAY as CRON_TODAY
from tests.test_watchlist_entry_cron import _bundle as _cron_bundle
from tests.test_watchlist_entry_cron import _wle as _cron_wle

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _no_group_read(monkeypatch):
    # this module's fake ctx has no held prices, so the real group read would be unread and hold
    # every buy; the group read is tested in test_group_cap_c3.py
    monkeypatch.setattr(hae.group_cap_surfaces, "read_for_ctx",
                        lambda ctx, today: {"state": "not_applicable"})


def _fn(tree, name):
    return next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == name)


def _calls(tree, callee):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and getattr(n.func, "id", getattr(n.func, "attr", None)) == callee]


def _kw(call):
    return {k.arg: k.value for k in call.keywords}


# ═════════════════════════ T14: the cron lane == the app lane ═══════════════════════
_GROW = {"new_picks": [{"ticker": "bbb", "composite_score": 80.0, "score": 70.0},
                       {"ticker": "AAA", "composite_score": 75.0, "score": 66.0}],
         "add_positions": [{"ticker": "AAA", "score": 82.0}, {"ticker": " ccc "}]}
_D = date(2026, 12, 23)


def _app_cache(grow, today):
    """The cache `budget_view.postpass` publishes (budget_view.py: `grow_tickers`, `day`,
    `per_ticker`), rebuilt from the same `collect_candidates` call."""
    cands = budget_view.collect_candidates(grow)
    return {"day": today.isoformat(), "per_ticker": {},
            "grow_tickers": (None if not isinstance(grow, dict)
                             else sorted({c["ticker"] for c in cands}))}


def test_t14_grow_lane_cache_shape_and_tickers():
    c = hae._grow_lane_cache(_GROW, _D)
    assert c["day"] == "2026-12-23" and c["per_ticker"] == {}
    assert c["grow_tickers"] == ["AAA", "BBB", "CCC"]          # upper-cased, de-duplicated, sorted
    assert hae._grow_lane_cache({}, _D)["grow_tickers"] == []   # a built brief with no picks
    for bad in (None, "junk", 5):
        assert hae._grow_lane_cache(bad, _D)["grow_tickers"] is None   # unknown, never "no picks"


def test_t14_the_cron_cache_equals_the_apps_grow_tickers_for_the_same_brief():
    assert hae._grow_lane_cache(_GROW, _D)["grow_tickers"] == _app_cache(_GROW, _D)["grow_tickers"]
    # the app side's one expression, pinned in its source (budget_view.postpass)
    src = (ROOT / "stock_analyzer" / "budget_view.py").read_text(encoding="utf-8")
    # C3a-2: the app's candidates also carry the Watchlist lane (`lane` True); Grow Today's own
    # tickers are the same set the cron's `collect_candidates(grow)` gives (a lane name never joins)
    assert 'sorted({c["ticker"] for c in cands if not c.get("lane")})' in src
    # C3b-2: a lane card for a name bought today is dropped before the offer (`offer`); Grow Today's
    # own candidates pass through unchanged, so `grow_tickers` is still the cron's set
    assert "offer = _without_logged_lane(grow, logged)" in src
    assert "collect_candidates(offer, price_map, include_lane=True, allocs=allocs)" in src


@pytest.mark.parametrize("allocs", [
    {}, None, {"CCC": {"released_at": None}}, {"CCC": {"released_at": "2026-12-23T10:00:00"}},
    {"CCC": {"released_at": None, "source": "scan:morning"}},
    {"CCC": {"released_at": None, "source": "scan:watchlist"}},
    {"DDD": "junk"}, "junk"])
def test_t14_in_lane_is_equal_per_ticker_on_both_sides(allocs):
    cron = hae._grow_lane_cache(_GROW, _D)
    app = _app_cache(_GROW, _D)
    for t in ("AAA", "BBB", "CCC", "DDD", "zzz"):
        assert erh.in_lane(t, cron, allocs, _D) == erh.in_lane(t, app, allocs, _D), (t, allocs)
    assert erh.in_lane("AAA", cron, {}, _D) is True
    assert erh.in_lane("ZZZ", cron, {}, _D) is False
    assert erh.in_lane("ZZZ", cron, None, _D) is None          # allocations unread: unknown


def test_t14_an_unknown_grow_list_leaves_the_lane_unknown_not_out():
    unknown = hae._grow_lane_cache(None, _D)
    assert erh.in_lane("AAA", unknown, {}, _D) is None
    # re-pinned (C3b-1, OQ2): the emailed-allocation leg needs a Grow source
    assert erh.in_lane("AAA", unknown, {"AAA": {"released_at": None, "source": "scan:morning"}},
                       _D) is True
    assert erh.in_lane("AAA", unknown, {"AAA": {"released_at": None, "source": "intraday"}},
                       _D) is True
    # an emailed Watchlist name, or a row whose source can't be read, leaves it unknown
    assert erh.in_lane("AAA", unknown, {"AAA": {"released_at": None, "source": "scan:watchlist"}},
                       _D) is None
    assert erh.in_lane("AAA", unknown, {"AAA": {"released_at": None}}, _D) is None


# ═════════════════════════ T15: the cron for real ═══════════════════════════════════
_CRON_END = date(2026, 9, 9)                       # the session before test_watchlist_entry_cron's TODAY


def _stretched(price=108.0, with_df=True):
    return _cron_bundle(current_price=price, entry_lo=price - 4.0, entry_hi=price + 2.0,
                        stop=price - 8.0, targets={"base": price + 32.0},
                        **({"df": calm_df(end=_CRON_END)} if with_df else {}))


_ORIG_CWE = hae.compute_watchlist_entries      # the unwrapped function, so two _wle calls in one
                                               # test never wrap a wrapper


def _wle(monkeypatch, grow_lane, bundle=None, held=()):
    orig = _ORIG_CWE
    seen = {}

    def _with_lane(*a, **k):
        seen["kw"] = k
        return orig(*a, grow_lane=grow_lane, **k)
    monkeypatch.setattr(hae, "compute_watchlist_entries", _with_lane)
    r, save, spy, _g, _l = _cron_wle(entry_context=FLAT_CTX, held=held,
                                     bundle=bundle if bundle is not None else _stretched())
    return r, save, spy


def _lane(*tickers, allocs=None):
    return {"grow": {"new_picks": [{"ticker": t, "composite_score": 80.0, "score": 70.0}
                                   for t in tickers], "add_positions": []},
            "allocs": {} if allocs is None else allocs}


def test_t15_compute_watchlist_entries_takes_a_grow_lane_kwarg_default_none():
    import inspect
    assert inspect.signature(hae.compute_watchlist_entries).parameters["grow_lane"].default is None


def test_t15_a_stretched_not_held_name_outside_the_lane_is_held_and_logged(monkeypatch):
    r, save, spy = _wle(monkeypatch, _lane())
    card = spy[0][3]
    assert card["action"] == "ENTRY_HELD" and card["hold_kind"] == "stretch"
    assert r["entries"] == [] and not save.called           # no Ready email, no Enter Now capture
    assert r["stretch_held"] == [{"ticker": SEMIS, "stretch": pytest.approx(4.0)}]
    assert r["checks_held"]["stretch_unread"] == []
    assert [x["gate_id"] for x in r["gate_ledger_rows"]] == ["G-40"]
    assert spy[0][2]["as_of"] == CRON_TODAY and spy[0][2]["grow_lane"] is False


def test_t15_a_grow_pick_on_the_watchlist_is_not_stretch_held(monkeypatch):
    r, save, spy = _wle(monkeypatch, _lane(SEMIS))
    assert spy[0][3]["action"] == "ENTER_NOW" and save.called
    assert spy[0][2]["grow_lane"] is True
    assert r["stretch_held"] == [] and r["gate_ledger_rows"] == []
    assert [c["ticker"] for c in r["entries"]] == [SEMIS]


def test_t15_an_emailed_allocation_for_the_name_is_in_lane(monkeypatch):
    # re-pinned (C3b-1, OQ2): in lane only when the allocation came from Grow Today's own emails
    for src in ("scan:morning", "intraday"):
        r, _save, spy = _wle(monkeypatch, _lane(allocs={SEMIS: {"released_at": None,
                                                                 "source": src}}))
        assert spy[0][2]["grow_lane"] is True and spy[0][3]["action"] == "ENTER_NOW", src
    r2, _s, spy2 = _wle(monkeypatch, _lane(allocs={SEMIS: {"released_at": "2026-09-10T10:00:00",
                                                           "source": "scan:morning"}}))
    assert spy2[0][2]["grow_lane"] is False and spy2[0][3]["hold_kind"] == "stretch"


def test_t15_an_emailed_watchlist_allocation_is_not_in_lane_and_g40_holds_it(monkeypatch):
    # C3b-1 (OQ2): a stretched name the Watchlist emailed at 09:45 (unreleased scan:watchlist
    # allocation) no longer escapes G-40: the real build_card path reads grow_lane False
    wl = {SEMIS: {"released_at": None, "source": "scan:watchlist"}}
    r, save, spy = _wle(monkeypatch, _lane(allocs=wl))
    card = spy[0][3]
    assert spy[0][2]["grow_lane"] is False
    assert card["action"] == "ENTRY_HELD" and card["hold_kind"] == "stretch"
    assert r["entries"] == [] and not save.called
    assert [x["gate_id"] for x in r["gate_ledger_rows"]] == ["G-40"]
    # Grow Today's own email for the same name stays exempt
    r2, save2, spy2 = _wle(monkeypatch, _lane(allocs={SEMIS: {"released_at": None,
                                                             "source": "scan:morning"}}))
    assert spy2[0][2]["grow_lane"] is True and spy2[0][3]["action"] == "ENTER_NOW"
    assert r2["stretch_held"] == [] and save2.called
    # a row whose source can't be read fails closed: unknown lane, the check applies
    r3, _s3, spy3 = _wle(monkeypatch, _lane(allocs={SEMIS: {"released_at": None}}))
    assert spy3[0][2]["grow_lane"] is None and spy3[0][3]["hold_kind"] == "stretch"


@pytest.mark.parametrize("lane", [None, {"grow": None, "allocs": None}, {"grow": {}, "allocs": None}])
def test_t15_an_unknown_or_absent_lane_applies_the_check(monkeypatch, lane):
    r, _save, spy = _wle(monkeypatch, lane)
    assert spy[0][3]["hold_kind"] == "stretch"
    assert spy[0][2]["grow_lane"] in (None, False)
    assert r["entries"] == []


def test_t15_an_unreadable_frame_is_the_abstention_counted_in_checks_held(monkeypatch):
    r, save, spy = _wle(monkeypatch, _lane(), bundle=_stretched(with_df=False))
    card = spy[0][3]
    assert card["action"] == "ENTRY_HELD" and card["hold_kind"] == "stretch_unread"
    assert r["checks_held"]["stretch_unread"] == [SEMIS]
    assert r["stretch_held"] == [] and r["gate_ledger_rows"] == [] and not save.called
    lines = watchlist_lane_checks.lane_failures(r, False)
    assert any(ln.startswith("watchlist_stretch_unread -- ") and SEMIS in ln for ln in lines)


def test_t15_a_held_in_portfolio_name_is_never_counted_or_ledgered(monkeypatch):
    r, _save, spy = _wle(monkeypatch, _lane(), held=(SEMIS,))
    assert r["stretch_held"] == []
    assert not [x for x in r["gate_ledger_rows"] if x["gate_id"] == "G-40"]
    assert r["checks_held"]["stretch_unread"] == []


def test_t15_stretch_unread_not_binding_is_not_counted(monkeypatch):
    # a trend hold binds first (the abstention never binds over a policy hold, and a trend hold is
    # a policy hold): the unread frame must not redden the lane on a day the trend holds the name
    from tests.test_trend_hold_a1 import HOLD_S
    ctx = {**FLAT_CTX, "trend_state": HOLD_S}
    orig = hae.compute_watchlist_entries
    monkeypatch.setattr(hae, "compute_watchlist_entries",
                        lambda *a, **k: orig(*a, grow_lane=_lane(), **k))
    r, _s, spy, _g, _l = _cron_wle(entry_context=ctx, bundle=_stretched(with_df=False))
    assert spy[0][3]["hold_kind"] == "trend"
    assert r["checks_held"]["stretch_unread"] == []
    assert not [ln for ln in watchlist_lane_checks.lane_failures(r, False)
                if "stretch" in ln]


class _SpyMP:
    """monkeypatch wrapper: `_run_scan` installs a canned `compute_watchlist_entries`; the
    spy replaces that one stub so the test sees the kwargs the cron passed."""

    def __init__(self, mp, replacement):
        self._mp, self._rep = mp, replacement

    def setattr(self, target, name, value=None, raising=True):
        if target is cr and name == "compute_watchlist_entries":
            value = self._rep
        return self._mp.setattr(target, name, value, raising)

    def __getattr__(self, name):
        return getattr(self._mp, name)


def _scan(monkeypatch, wle_payload):
    seen = {}

    def _fake(**kw):
        seen["kw"] = kw
        return wle_payload
    diag = {"tone": "flat", "sp500_pct": 0.1, "bar": 78, "entry_hold": None}
    rc, emails, notified = _run_scan(_SpyMP(monkeypatch, _fake), diag)
    return rc, emails, notified, seen


_WLE_BASE = {"entries": [], "built_at": "x", "errors": [], "reason": None,
             "gate_degraded": False, "news_feed": {"state": "ok"}}


def test_t15_run_scan_passes_the_grow_dict_and_todays_allocations(monkeypatch):
    rc, _e, _n, seen = _scan(monkeypatch, dict(_WLE_BASE))
    gl = seen["kw"]["grow_lane"]
    assert isinstance(gl, dict) and set(gl) == {"grow", "allocs"}
    assert gl["allocs"] == {}                          # db.load_budget_allocations_or_none(today)
    assert isinstance(gl["grow"], dict) and "entry_hold" in gl["grow"]   # the payload's brief
    assert rc == 0


def test_t15_run_scan_logs_the_stretch_lines_and_stays_green_on_a_firm_hold(monkeypatch, capsys):
    payload = {**_WLE_BASE, "checks_held": {}, "stretch_held": [
        {"ticker": "TTT", "stretch": 4.2}, {"ticker": "UUU", "stretch": 3.8}]}
    rc, _e, notified, _s = _scan(monkeypatch, payload)
    out = capsys.readouterr().out
    assert "watchlist: 2 held by the price-stretch check (" in out
    assert "TTT 4.2" in out and "UUU 3.8" in out
    assert rc == 0 and notified == []                   # a firm stretch hold is not a failure


def test_t15_run_scan_a_binding_stretch_unread_logs_and_reddens_the_lane(monkeypatch, capsys):
    payload = {**_WLE_BASE, "checks_held": {"stretch_unread": ["AAA", "BBB"]}}
    rc, _e, notified, _s = _scan(monkeypatch, payload)
    out = capsys.readouterr().out
    assert "watchlist: 2 held, a check couldn't run (stretch_unread: AAA, BBB)" in out
    assert rc == 1 and notified and notified[0][0] == "scan"
    assert any(f.startswith("watchlist_stretch_unread -- ") and "AAA" in f and "BBB" in f
               and "the price stretch couldn't be measured; these names were held" in f
               for f in notified[0][1])


def test_t15_the_log_helpers_are_pure_and_never_raise():
    line = cr._watchlist_checks_held_line({"checks_held": {"stretch_unread": ["AAA", "BBB"]}})
    assert line == "watchlist: 2 held, a check couldn't run (stretch_unread: AAA, BBB)"
    s = cr._watchlist_stretch_line({"stretch_held": [{"ticker": "TTT", "stretch": 4.2}]})
    assert s.startswith("watchlist: 1 held by the price-stretch check (") and "TTT 4.2" in s
    # C2 review N3: a stretch just past the limit never logs as the limit (fmt_over, not .1f)
    near = cr._watchlist_stretch_line({"stretch_held": [
        {"ticker": "TTT", "stretch": 3.52}, {"ticker": "UUU", "stretch": 3.56},
        {"ticker": "VVV", "stretch": 3.5001}]})
    assert "TTT 3.52" in near and "TTT 3.5," not in near and "TTT 3.5)" not in near
    assert "UUU 3.6" in near and "VVV just over 3.5" in near
    for bad in (None, {}, {"stretch_held": []}, {"stretch_held": None}, "junk",
                {"stretch_held": "junk"}):
        assert cr._watchlist_stretch_line(bad) is None


def test_t15_lane_failures_only_when_stretch_unread_bound_on_a_name():
    assert not [f for f in watchlist_lane_checks.lane_failures(
        {"checks_held": {"stretch_unread": []}}, False) if "stretch" in f]
    assert watchlist_lane_checks.lane_failures({"checks_held": {}}, False) == []
    lines = watchlist_lane_checks.lane_failures({"checks_held": {"stretch_unread": ["AAA"]}}, False)
    assert len(lines) == 1 and lines[0].startswith("watchlist_stretch_unread -- AAA")
    # a crashed run is covered by the crash line, never doubled
    assert watchlist_lane_checks.lane_failures(
        {"checks_held": {"stretch_unread": ["AAA"]}}, True) == []
    assert watchlist_lane_checks.lane_failures("junk", False) == []


def test_t15_pin_cron_scan_passes_the_lane_and_logs_the_line():
    tree = shared_tree(ROOT / "cron_runner.py")
    calls = _calls(_fn(tree, "_run_scan"), "compute_watchlist_entries")
    assert len(calls) == 1 and "grow_lane" in _kw(calls[0])
    src = (ROOT / "cron_runner.py").read_text(encoding="utf-8")
    assert src.count("_watchlist_stretch_line(") >= 2          # the def and a scan-lane call


def test_t15_pin_engine_passes_the_lane_to_the_ticker_context():
    tree = shared_tree(ROOT / "stock_analyzer" / "headless_alert_engine.py")
    # BuyWindowSplit Part 2 C1a: the engine hands the lane to the shared card builder, which
    # threads it to the ticker context (the one `watchlist_ticker_ctx` call in watchlist_card.py).
    calls = [c for c in _calls(_fn(tree, "compute_watchlist_entries"), "build_card")
             if ast.unparse(c.func) == "watchlist_card.build_card"]
    assert len(calls) == 1 and "grow_lane" in _kw(calls[0])
    inner = _calls(shared_tree(ROOT / "stock_analyzer" / "watchlist_card.py"),
                   "watchlist_ticker_ctx")
    assert len(inner) == 1 and "grow_lane" in _kw(inner[0])


# ═════════════════════════ T16: app.py AST pins (read-only) ═════════════════════════
def test_t16_the_watchlist_page_passes_a_grow_lane_to_the_ticker_context():
    # C4c-0: app.py makes no `watchlist_ticker_ctx` call (the page and Home's lane go through
    # `watchlist_card.build_checked` -> `build_card`); the ONE caller hands it the derived lane stamp.
    assert _calls(shared_tree(ROOT / "app.py"), "watchlist_ticker_ctx") == []
    tree = shared_tree(ROOT / "stock_analyzer" / "watchlist_card.py")
    calls = _calls(_fn(tree, "build_card"), "watchlist_ticker_ctx")
    assert len(calls) == 1
    lane = _kw(calls[0]).get("grow_lane")
    assert isinstance(lane, ast.Name) and lane.id == "grow_lane"
    # `build_checked` binds the lane from `in_lane` twice (before the price read, and again after it: an
    # own DISPUTED read takes a Grow Today lane name out of the lane, XcheckGrowTodaySize C3b) and
    # hands each to `build_card`
    checked = _fn(tree, "build_checked")
    binds = [n for n in ast.walk(checked) if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id in ("lane", "lane2") for t in n.targets)]
    assert sorted(b.targets[0].id for b in binds) == ["lane", "lane2"]
    assert all(isinstance(b.value, ast.Call) and getattr(b.value.func, "attr", None) == "in_lane"
               for b in binds)
    handed = {ast.unparse(_kw(c)["grow_lane"]) for c in _calls(checked, "build_card")}
    assert handed == {"lane", "lane2"}


def test_t16_the_redeploy_wrapper_passes_as_of_and_the_lane():
    tree = shared_tree(ROOT / "app.py")
    fn = _fn(tree, "_redeploy_buy_check")
    decide = [c for c in _calls(fn, "decide")]
    assert len(decide) == 1
    kw = _kw(decide[0])
    assert "as_of" in kw and "grow_lane" in kw
    assert isinstance(kw["grow_lane"], ast.Call) and getattr(kw["grow_lane"].func, "attr", None) == "in_lane"


def test_t16_every_production_run_context_is_stamped_with_as_of_by_one_helper():
    # the ONE production wiring point: watchlist_run_ctx stamps as_of (app Watchlist, cron,
    # Analysis and Research all build their run context through it)
    from datetime import datetime
    from zoneinfo import ZoneInfo
    rc = ee.watchlist_run_ctx({"tone": "flat", "available": True}, [], date(2026, 12, 23),
                              datetime(2026, 12, 23, 10, 0, tzinfo=ZoneInfo("America/New_York")))
    assert rc["as_of"] == date(2026, 12, 23)
    n = 0
    for path in ("stock_analyzer/headless_alert_engine.py", "app.py"):
        for c in _calls(shared_tree(ROOT / path), "watchlist_run_ctx"):
            n += 1
            assert "as_of" not in _kw(c), path                   # stamped inside, never by a caller
    assert n == 4                                                # analysis, watchlist, headless, Home's Watchlist lane (C3b-4)


def test_t16_every_production_entry_check_caller_that_runs_the_default_checks_is_wired():
    # an entry_check call with no explicit `checks` (or one naming check_stretch) must pass as_of
    for path in ("stock_analyzer/watchlist_advisor.py", "stock_analyzer/redeploy_buy_check.py",
                 "stock_analyzer/entry_eligibility.py"):
        for c in _calls(shared_tree(ROOT / path), "entry_check"):
            kw = _kw(c)
            dump = ast.dump(kw["checks"]) if "checks" in kw else ""
            if "checks" not in kw or "check_stretch" in dump:
                assert "as_of" in kw and "grow_lane" in kw, path


def test_t16_the_analysis_decision_threads_the_lane_to_the_ticker_context_and_the_check():
    tree = shared_tree(ROOT / "stock_analyzer" / "entry_eligibility.py")
    fn = _fn(tree, "analysis_entry_decision")
    assert "grow_lane" in [a.arg for a in fn.args.kwonlyargs]
    assert "grow_lane" in _kw(_calls(fn, "watchlist_ticker_ctx")[0])
    assert {"as_of", "grow_lane"} <= set(_kw(_calls(fn, "entry_check")[0]))

"""BuyWindowSplit Part 1b -- "Not buying today": the cron lanes leave a released name out
of the email (and ONLY out of the email), and app.py's release wiring is pinned
structurally (no test imports app.py).

The scan lane drives the REAL `cron_runner._run_scan` through the harness of
tests/test_one_morning_email_cron.py; the intraday lane through its own small harness.
"""
import ast
import datetime
import pathlib

import pandas as pd
import pytest

import cron_runner as cr
from tests._ast_cache import shared_tree
from tests.test_one_morning_email_cron import Run, _entry, _pick
from tests.test_cron_daily_budget import BUDGET_INPUTS as ID_BUDGET_INPUTS
from tests.test_cron_daily_budget import _FRAME, _TRADE_COLS, _ok_save
from tests.test_cron_daily_budget import _pick as _id_pick

pytestmark = pytest.mark.fast

REL = "2026-10-16T13:50:00+00:00"   # 09:50 ET


def _released(*tickers, dollars=1000.0):
    return {t: {"shares": 10.0, "dollars": dollars, "source": "scan:morning",
                "created_at": "2026-10-16T13:45:00+00:00", "released_at": REL}
            for t in tickers}


class _MP:
    """monkeypatch proxy for `Run`: swaps the allocations read for `allocs` and records
    what the harness would otherwise throw away."""

    def __init__(self, mp, allocs):
        self._mp, self._allocs = mp, allocs
        self.rec_rows, self.ledger_rows, self.wl_kwargs = [], [], []

    def setattr(self, obj, name, val, *a, **k):
        if name == "load_budget_allocations_or_none":
            allocs = self._allocs
            val = (lambda day: None) if allocs is None else (lambda day: dict(allocs))
        elif name == "save_recommendations":
            def val(rows, _self=self):
                _self.rec_rows.extend(dict(r) for r in rows)
                return {"attempted": len(rows), "saved": len(rows), "error": None}
        elif name == "save_gate_suppressions":
            def val(rows, _self=self):
                _self.ledger_rows.extend(dict(r) for r in rows)
                return {"attempted": len(rows), "saved": len(rows), "error": None}
        elif name == "compute_watchlist_entries":
            real = val

            def val(**kw):
                self.wl_kwargs.append(kw)
                return real(**kw)
        return self._mp.setattr(obj, name, val, *a, **k)


def _scan(mp, picks, entries=(), allocs=None, **kw):
    proxy = _MP(mp, {} if allocs is None else allocs)
    return Run(proxy, picks, entries, **kw), proxy


def _scan_unreadable(mp, picks, entries=(), **kw):
    proxy = _MP(mp, None)
    return Run(proxy, picks, entries, **kw), proxy


# ── _run_scan ────────────────────────────────────────────────────────────────

def test_released_top_pick_the_email_leads_with_the_next_go_pick(monkeypatch):
    picks = [_pick("AAA", 80.0), _pick("BBB", 72.0)]
    r, p = _scan(monkeypatch, picks, allocs=_released("AAA"))
    assert r.labels == ["morning-action"]
    assert r.subject == "DRISHTA · Buy BBB"
    assert "AAA" not in r.html
    # the emailed set (the only thing written) is BBB; AAA reaches the budget as an "other"
    today, _bi, emailed, others = r.budget_calls[0]
    assert emailed == [("pick", "BBB")] and ("pick", "AAA") in others
    assert sorted(a["ticker"] for a in r.alloc_saved) == ["BBB"]
    assert any("budget: left out of this email (marked Not buying today): AAA" in m
               for m in r.logs)


def test_control_without_a_release_the_top_pick_leads(monkeypatch):
    r, _ = _scan(monkeypatch, [_pick("AAA", 80.0), _pick("BBB", 72.0)], allocs={})
    assert r.subject == "DRISHTA · Buy AAA"
    assert r.budget_calls[0][2] == [("pick", "AAA")]
    assert not any("left out of this email" in m for m in r.logs)


def test_released_pick_still_gets_its_rec_log_row_with_no_size(monkeypatch):
    picks = [_pick("AAA", 80.0), _pick("BBB", 72.0)]
    r, p = _scan(monkeypatch, picks, allocs=_released("AAA"))
    rows = {x["ticker"]: x for x in p.rec_rows}
    assert set(rows) == {"AAA", "BBB"}                    # measurement unchanged
    assert rows["AAA"]["rec_shares"] is None              # allocate gave it no size
    assert rows["BBB"]["rec_shares"] == 10
    ctl, pc = _scan(monkeypatch, picks, allocs={})
    assert {x["ticker"] for x in pc.rec_rows} == {"AAA", "BBB"}


def test_released_watchlist_entry_is_left_out_of_the_email_but_not_the_payload(monkeypatch):
    ledger = [{"ticker": "HUBB", "gate": "G-05"}, {"ticker": "ROK", "gate": "G-06"}]
    entries = [_entry("HUBB", 75.0), _entry("ROK", 70.0)]
    r, p = _scan(monkeypatch, [], entries, allocs=_released("HUBB"),
                 wle_extra={"gate_ledger_rows": ledger})
    assert r.subject == "DRISHTA · Buy ROK"
    assert "HUBB" not in r.html
    assert r.budget_calls[0][2] == [("entry", "ROK")]
    assert [x["ticker"] for x in p.ledger_rows] == ["HUBB", "ROK"]    # ledger untouched
    assert r.entries == entries                                       # payload list untouched
    assert any("(marked Not buying today): HUBB" in m for m in r.logs)


def test_every_buy_released_sends_no_email_and_writes_no_state(monkeypatch):
    r, p = _scan(monkeypatch, [_pick("AAA", 80.0)], [_entry("HUBB")],
                 allocs=_released("AAA", "HUBB"))
    assert r.sent == [] and r.saved == [] and r.rc == 0
    assert r.alloc_saved == []
    assert any("every top pick and newly Ready Watchlist name was marked Not buying today"
               in m for m in r.logs)
    assert not any("no top pick and no newly Ready Watchlist name" in m for m in r.logs)
    assert {x["ticker"] for x in p.rec_rows} == {"AAA"}               # measurement unchanged


def test_control_no_names_at_all_keeps_the_plain_no_email_line(monkeypatch):
    r, _ = _scan(monkeypatch, [], [])
    assert r.sent == []
    assert any("no top pick and no newly Ready Watchlist name — no email." in m for m in r.logs)
    assert not any("marked Not buying today" in m for m in r.logs)


def test_scanner_go_set_and_zero_pick_diagnostics_read_the_unfiltered_picks(monkeypatch):
    r, p = _scan(monkeypatch, [_pick("AAA", 80.0)], [], allocs=_released("AAA"))
    assert p.wl_kwargs and p.wl_kwargs[0]["scanner_go_tickers"] == {"AAA"}
    # the "0 high-conviction picks" explainer must NOT fire for a released (not absent) pick
    assert not any("no high-conviction buy setups" in m for m in r.logs)
    assert any("1 high-conviction (Go): AAA" in m for m in r.logs)


def test_unreadable_released_read_leaves_nothing_out_and_withholds_sizes(monkeypatch):
    r, p = _scan_unreadable(monkeypatch, [_pick("AAA", 80.0)], [_entry("HUBB")])
    assert r.labels == ["morning-action"]
    assert "AAA" in r.html and "HUBB" in r.html          # nothing filtered
    assert any("budget: released read failed — nothing left out" in m for m in r.logs)
    assert "shares" not in r.payload["picks"][0]["sizing"]   # the budget's strict read failed too
    assert r.alloc_saved == []


# ── _run_intraday ────────────────────────────────────────────────────────────

def _intraday(monkeypatch, picks, allocs):
    import stock_analyzer.intraday_entry as ie
    emails, saved_states, logs = {}, [], []
    now = cr._ET.localize(datetime.datetime(2026, 10, 16, 11, 35))
    monkeypatch.setattr(cr, "is_trading_day", lambda _d: True)
    monkeypatch.setattr(cr.db, "load_scanner_cache",
                        lambda: {"df": pd.DataFrame({"Ticker": ["AAA"]}),
                                 "scan_date": "2026-10-16",
                                 "scanned_at": "2026-10-16T13:47:00+00:00"})
    payload = {"picks": picks, "errors": [], "built_at": "x", "book_drift": None,
               "macro_coverage": None, "budget_inputs": ID_BUDGET_INPUTS,
               "cap_room_frame": _FRAME}
    monkeypatch.setattr(cr, "compute_morning_picks", lambda **_k: payload)
    monkeypatch.setattr(ie, "fetch_intraday_prices",
                        lambda t: {x: {"current": 98.0, "open": 100.0} for x in t})
    monkeypatch.setattr(
        ie, "compute_intraday_entries",
        lambda ps, *_a: {"entries": [{**p, "intraday_drop_pct": -2.0, "current_price": 98.0,
                                      "open_price": 100.0} for p in ps],
                         "excluded": [], "spy_guard": None})
    monkeypatch.setattr(cr.db, "load_alert_state", lambda *_a, **_k: None)
    # the shadow Watchlist run record (row 13, C2) is pinned in test_watchlist_lane.py, not here
    monkeypatch.setattr(cr.db, "save_alert_state",
                        lambda date_str, fp, row=1: (row == cr._WATCHLIST_RUN_ROW
                                                     or saved_states.append(row) or True))
    monkeypatch.setattr(cr, "_send_email",
                        lambda label, subject, html: emails.__setitem__(label, html) or True)
    monkeypatch.setattr(cr, "_notify_failure", lambda lane, detail: None)
    monkeypatch.setattr(cr, "_log", lambda m, *a, **k: logs.append(m))
    monkeypatch.setattr(cr.db, "load_trades_or_none",
                        lambda: pd.DataFrame(columns=_TRADE_COLS))
    monkeypatch.setattr(cr.db, "load_budget_allocations_or_none",
                        lambda day: None if allocs is None else dict(allocs))
    written = []
    monkeypatch.setattr(cr.db, "save_budget_allocations",
                        lambda rows: written.extend(dict(r) for r in rows) or _ok_save(rows))
    rc = cr._run_intraday(now, force=False)
    return rc, emails, saved_states, logs, written


def test_intraday_only_entry_released_sends_no_email_and_writes_no_dedup_row(monkeypatch):
    rc, emails, states, logs, written = _intraday(
        monkeypatch, [_id_pick("AAA", 80, shares=10)], _released("AAA"))
    assert rc == 0 and emails == {} and states == [] and written == []
    assert any("intraday: every qualifying entry was marked Not buying today — no email."
               in m for m in logs)
    assert not any("no tickers qualify" in m for m in logs)


def test_intraday_two_entries_one_released_emails_the_other(monkeypatch):
    rc, emails, states, logs, written = _intraday(
        monkeypatch, [_id_pick("AAA", 80, shares=10), _id_pick("BBB", 70, shares=10)],
        _released("AAA"))
    html = emails["intraday-entry"]
    assert rc == 0 and "BBB" in html and "AAA" not in html
    assert [w["ticker"] for w in written] == ["BBB"]
    assert any("(marked Not buying today): AAA" in m for m in logs)
    assert cr._INTRADAY_ROW in states


def test_intraday_control_no_release_emails_both(monkeypatch):
    _, emails, _, logs, _ = _intraday(
        monkeypatch, [_id_pick("AAA", 80, shares=10), _id_pick("BBB", 70, shares=10)], {})
    html = emails["intraday-entry"]
    assert "AAA" in html and "BBB" in html
    assert not any("left out of this email" in m for m in logs)


def test_intraday_unreadable_released_read_filters_nothing(monkeypatch):
    _, emails, _, logs, written = _intraday(
        monkeypatch, [_id_pick("AAA", 80, shares=10)], None)
    assert "AAA" in emails["intraday-entry"] and written == []
    assert any("released read failed — nothing left out" in m for m in logs)


# ── app.py wiring (AST pins; no test imports app.py) ─────────────────────────

_APP = pathlib.Path(__file__).resolve().parent.parent / "app.py"
_SRC = _APP.read_text(encoding="utf-8")
_TREE = shared_tree(_APP)


def _func(name):
    for n in ast.walk(_TREE):
        if isinstance(n, ast.FunctionDef) and n.name == name:
            return n
    raise AssertionError(f"app.py has no {name}")


def _calls(node):
    """Call descriptors in source order: dotted name of each call."""
    out = []
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f = n.func
            parts = []
            while isinstance(f, ast.Attribute):
                parts.append(f.attr)
                f = f.value
            if isinstance(f, ast.Name):
                parts.append(f.id)
            out.append((n.lineno, n.col_offset, ".".join(reversed(parts)), n))
    return [c for c in sorted(out, key=lambda c: (c[0], c[1]))]


def _release_buttons():
    btns = []
    for n in ast.walk(_TREE):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == "button"):
            k = [kw for kw in n.keywords if kw.arg == "key"]
            if k and "release" in ast.unparse(k[0].value):
                btns.append(n)
    return btns


def test_three_release_buttons_exist_and_are_disabled_under_readonly():
    # Grow Today's popover, the Watchlist card, and (C3b-5) 🏠 Home's 📋 From your Watchlist block
    btns = _release_buttons()
    keys = sorted(ast.unparse([kw for kw in b.keywords if kw.arg == "key"][0].value)
                  for b in btns)
    assert len(btns) == 3, keys
    assert (any("_bud_release_" in k for k in keys) and any("_wl_release_" in k for k in keys)
            and any("_wl_lane_release_" in k for k in keys))
    for b in btns:
        dis = [kw for kw in b.keywords if kw.arg == "disabled"]
        assert dis, ast.unparse(b)
        assert ast.unparse(dis[0].value) == "st.session_state.get('_readonly', False)"


def test_handler_order_release_then_pop_then_republish_then_stamp_then_rerun():
    fn = _func("_release_budget_allocation_ui")
    names = [c[2] for c in _calls(fn)]

    def idx(suffix):
        hits = [i for i, n in enumerate(names) if n.endswith(suffix)]
        assert hits, (suffix, names)
        return hits[0]
    order = [idx("release_budget_allocation"), idx("session_state.pop"),
             idx("_publish_new_position_budget"), idx("_stamp_coord"), idx("st.rerun")]
    assert order == sorted(order), names
    body = ast.unparse(fn)
    assert "_budget_allocs_cache" in body
    assert '["_new_position_budget_cache"]' in body.replace("'", '"')


def test_handler_never_bumps_the_coord_epoch_or_assigns_nav_page():
    body = ast.unparse(_func("_release_budget_allocation_ui"))
    # GroupReReadAfterTrade B2: the handler READS the epoch (`_coord_epoch()`, to compare the memo's), never moves it
    assert "_bump_coord_epoch" not in body
    assert "_coord_epoch" not in body.replace("_coord_epoch()", "")
    assert "nav_page" not in body


def test_handler_shows_the_error_and_changes_no_state_on_a_failed_release():
    fn = _func("_release_budget_allocation_ui")
    # the first statement after the DB call is the not-ok guard: error, then return
    guards = [n for n in fn.body if isinstance(n, ast.If)]
    assert guards, "no not-ok guard"
    g = guards[0]
    assert "res" in ast.unparse(g.test) and "ok" in ast.unparse(g.test)
    kinds = [type(s).__name__ for s in g.body]
    assert kinds[-1] == "Return"
    assert "st.error" in ast.unparse(g)


def test_handler_is_defined_before_its_first_use():
    defs = [n.lineno for n in ast.walk(_TREE)
            if isinstance(n, ast.FunctionDef) and n.name == "_release_budget_allocation_ui"]
    uses = [c[0] for c in _calls(_TREE) if c[2] == "_release_budget_allocation_ui"]
    assert len(defs) == 1 and uses and min(uses) > defs[0]


def test_the_popover_is_offered_only_through_budget_room_releasable():
    # XcheckGrowTodaySize C3b factored the popover out of `_budget_status_captions` so a no-picks day
    # can draw it too: the releasable read and the popover are their own helpers
    caps = ast.unparse(_func("_budget_status_captions"))
    assert "_release_popover(_releasable_now())" in caps
    body = ast.unparse(_func("_releasable_now"))
    assert "budget_room.releasable(" in body
    assert "is_trading_day(" in body
    assert "Not buying these today?" in ast.unparse(_func("_release_popover"))


def test_the_watchlist_card_button_is_offered_only_through_watchlist_release_offered():
    assert "_budget_room.watchlist_release_offered(" in _SRC
    assert "_release_budget_allocation_ui(_ticker)" in _SRC


def test_the_popover_sits_under_the_releasable_guard():
    fn = _func("_release_popover")
    guards = [n for n in ast.walk(fn) if isinstance(n, ast.If)
              and isinstance(n.test, ast.Name) and n.test.id == "_rel_ok"]
    assert len(guards) == 1
    assert "st.popover(" in ast.unparse(guards[0])
    assert "_release_budget_allocation_ui(" in ast.unparse(guards[0])

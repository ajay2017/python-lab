"""BuyWindowSplit 1c (one morning email), C5 + C6: `cron_runner._run_scan` sends ONE email.

Drives the REAL `_run_scan` with only I/O mocked (the harness of tests/test_cron_daily_budget.py)
and pins: when the email goes out (a top pick OR a newly Ready Watchlist name; never Still
Ready alone, never a trend-hold day), its dedup / new-since rows (3 and 11; the retired row 7
never), the failure label, the Watchlist-state box in each failed state, the render-crash
fallback, the DB-outage order, the exit box on a Watchlist-only day, wash notes, and
measurement invariance (the allocation set and `run_daily_budget` inputs are what they were).
"""
import datetime
import html as _html

import pandas as pd
import pytest

import cron_runner as cr
from stock_analyzer import morning_email as me
from tests.test_cron_daily_budget import _FRAME, _STAMP, grow_ok

_ET = cr._ET
NOW = _ET.localize(datetime.datetime(2026, 10, 16, 9, 45))          # a Friday, EDT
TODAY = NOW.date().isoformat()
_TRADE_COLS = ["traded_at", "action", "ticker", "shares", "price"]
BUDGET_INPUTS = {"gross_book": 14000.0, "net_capital": 10000.0, "basis_state": "levered",
                 "cash_balance": -4000.0, "cash_as_of": "2026-10-15T20:00:00+00:00"}
# 3.5x account leverage: above the 3.0x stopgap -> sizes held (state "called", leverage)
HOT_INPUTS = {"gross_book": 35000.0, "net_capital": 10000.0, "basis_state": "levered",
              "cash_balance": -25000.0, "cash_as_of": "2026-10-15T20:00:00+00:00"}
BOX = "📋 Watchlist names couldn't be checked this run"
FAILED_BODY = ("The Watchlist check failed this run, so this email may be missing a Ready "
               "to Enter name. 🏠 Grow Today states today's call on each Ready Watchlist name, or that it can't decide, when you open it.")
TRANS_BODY = ("A check the Watchlist needs (yesterday's Ready list, today's sell calls or "
              "today's trades) couldn't be read, so no Watchlist name is listed this run. "
              "🏠 Grow Today states today's call on each Ready Watchlist name, or that it can't decide, when you open it.")


SHOWN_BOX = "📋 Watchlist names couldn't be shown this run"
RENDER_BODY = ("The 📋 Watchlist part of this email failed to build, so its names (HUBB) "
               "aren't shown here, although today's budget counts their sizes. "
               "🏠 Grow Today states today's call on each Ready Watchlist name, or that it can't decide, when you open it.")


def _esc(t):
    return _html.escape(t)


def _sizing(price=100.0, shares=10):
    return {"shares": shares, "total_cost": round(shares * price, 2),
            "stop": 94.0, "stop_pct": 6.0, "port_pct": 7.1, "risk_budget": 100.0,
            "entry_lo": 99.0, "entry_hi": 101.0, "ceiling_capped": False,
            "uncapped_shares": shares, "portfolio_value": 14000.0,
            "sizing_version": 3, "capital_capped": False, "capital_pct": 10.0}


def _pick(tk, comp=80.0, shares=10, price=100.0, verdict="go"):
    return {"ticker": tk, "composite_score": comp, "score": 70.0, "price": price,
            "sector": "Tech", "group_room": dict(_STAMP), "conviction": "High", "thesis": "t", "asset_type": "stock",
            "xref": {"verdict": verdict, "verdict_reconciled": {"verdict": verdict}},
            "sizing": _sizing(price, shares)}


def _entry(tk, comp=70.0, shares=10, price=100.0):
    return {"ticker": tk, "score": comp, "price": price, "rr": 2.5, "stop": 94.0,
            "entry_lo": 99.0, "entry_hi": 101.0, "summary": "s",
            "sizing": _sizing(price, shares), "economics": {},
            "net_capital": 10000.0, "capital_basis": "levered",
            "sector": "Tech", "group_room": dict(_STAMP)}


_UNSET = object()


class Run:
    """_run_scan with only I/O mocked. `states` = {alert_state row: dict | None}; with
    persist=True a real send's save_alert_state writes back into it (so a second Run
    with the same dict sees the first's dedup / names rows)."""

    def __init__(self, mp, picks=(), entries=(), *, still_ready=_UNSET, states=None,
                 persist=True, now=NOW, force=False, send_ok=True, wl_raises=False,
                 wl_unavailable=False, wle_extra=None, budget_inputs=BUDGET_INPUTS,
                 protective=None, exit_rows=None, trades="empty", render_raises=None,
                 morning_extra=None, scan_frame=None):
        from stock_analyzer import gate_ledger
        from stock_analyzer import reference_data as rd
        from stock_analyzer import scanner as real_scanner
        from datetime import date as _date
        self.sent, self.saved, self.events = [], [], []
        self.budget_calls, self.wash_calls, self.protective_calls = [], [], []
        self.renders, self.notified, self.logs = [], [], []
        self.alloc_saved = []        # budget_allocations rows the lane wrote
        self.states = {} if states is None else states
        picks, entries = list(picks), list(entries)
        self.picks, self.entries = picks, entries
        mp.setattr(cr, "is_trading_day", lambda _d: True)
        mp.setattr(rd, "resolve_universe_or_none",
                   lambda name: ({"Tech": ["AAA"]}, _date(2026, 9, 1), None))
        mp.setattr(real_scanner, "scan_sectors",
                   lambda *a, **k: (pd.DataFrame({"Ticker": ["AAA"], "Score": [70.0]})
                                    if scan_frame is None else scan_frame))
        mp.setattr(cr, "_build_context", lambda _d: {"ok": True, "errors": []})
        mp.setattr(cr.db, "save_scanner_cache", lambda *_a, **_k: True)
        self.payload = {"picks": picks, "errors": [], "built_at": "2026-10-16T09:45:00",
                        "diag": {"tone": "bull"}, "book_drift": None,
                        "macro_coverage": None, "grow": grow_ok(), "budget_inputs": budget_inputs,
                        "cap_room_frame": _FRAME,
                        **(morning_extra or {})}
        mp.setattr(cr, "compute_morning_picks", lambda **_k: self.payload)

        def _wl(**_k):
            if wl_raises:
                raise RuntimeError("watchlist boom")
            if wl_unavailable:
                return {"entries": None, "built_at": "x", "errors": ["wl down"],
                        "reason": "db_unavailable", "gate_degraded": False,
                        "still_ready": None}
            sr = [] if still_ready is _UNSET else still_ready
            return {"entries": entries, "built_at": "2026-10-16T09:45:00", "errors": [],
                    "reason": None, "gate_degraded": False, "still_ready": sr,
                    **(wle_extra or {})}
        mp.setattr(cr, "compute_watchlist_entries", _wl)

        def _handle(lane, now_et, detail):
            self.events.append(("handle_db_unavailable", lane))
            return 1
        mp.setattr(cr, "_handle_db_unavailable", _handle)
        mp.setattr(cr.db, "save_recommendations",
                   lambda rows: {"attempted": len(rows), "saved": len(rows), "error": None})
        mp.setattr(gate_ledger, "build_suppression_rows", lambda *_a, **_k: [])
        mp.setattr(cr.db, "save_gate_suppressions",
                   lambda _r: {"attempted": 0, "saved": 0, "error": None})
        mp.setattr(cr.db, "load_exit_signals_or_none",
                   lambda **_k: pd.DataFrame() if exit_rows is None else exit_rows)

        def _prot(**kw):
            self.protective_calls.append(kw)
            return protective if protective is not None else {
                "alerts": [], "errors": [], "coverage": {"state": "full"}}
        mp.setattr(cr, "compute_protective_alerts", _prot)

        def _load(row=1, *_a, **_k):
            return self.states.get(row)
        mp.setattr(cr.db, "load_alert_state", _load)

        def _save(date_str, fp, row=1):
            if row == cr._WATCHLIST_RUN_ROW:   # the shadow run record (C2) is pinned in test_watchlist_lane.py
                return True
            self.saved.append((date_str, fp, row))
            if persist:
                self.states[row] = {"last_emailed_date": date_str, "last_fingerprint": fp}
            return True
        mp.setattr(cr.db, "save_alert_state", _save)

        def _send(label, subject, html):
            self.events.append(("send", label))
            self.sent.append((label, subject, html))
            return send_ok
        mp.setattr(cr, "_send_email", _send)
        mp.setattr(cr, "_notify_failure", lambda lane, d: self.notified.append((lane, d)))
        mp.setattr(cr, "_notify_lane_failure",
                   lambda lane, now, failures: self.notified.append((lane, list(failures))))
        mp.setattr(cr, "_log", lambda m: self.logs.append(m))

        trades_df = pd.DataFrame(columns=_TRADE_COLS) if isinstance(trades, str) else trades
        mp.setattr(cr.db, "load_trades_or_none", lambda: trades_df)
        mp.setattr(cr.db, "load_trades", lambda: pd.DataFrame(columns=_TRADE_COLS))
        mp.setattr(cr.db, "load_budget_allocations_or_none", lambda day: {})
        mp.setattr(cr.db, "save_budget_allocations",
                   lambda rows: self.alloc_saved.extend(dict(r) for r in rows) or
                   {"attempted": len(rows), "saved": len(rows), "error": None,
                    "dropped_invalid": 0})
        real_budget = cr.run_daily_budget

        def _budget(today, now, bi, emailed, others=(), **kw):
            self.budget_calls.append((today, bi, [(k, it.get("ticker")) for k, it in emailed],
                                      [(k, it.get("ticker")) for k, it in others]))
            return real_budget(today, now, bi, emailed, others, **kw)
        mp.setattr(cr, "run_daily_budget", _budget)

        real_wash = cr._wash_notes_for_email

        def _wash(tickers, now_et):
            self.wash_calls.append(list(tickers))
            return {"AAA": "WASH-NOTE-AAA"} if "AAA" in [str(t).upper() for t in tickers] else None
        mp.setattr(cr, "_wash_notes_for_email", _wash)
        self._real_wash = real_wash

        if render_raises is not None:
            real_render = cr.render_daily_action_email

            def _render(**kw):
                self.renders.append(kw)
                if render_raises(kw):
                    raise RuntimeError("render boom")
                return real_render(**kw)
            mp.setattr(cr, "render_daily_action_email", _render)
        else:
            real_render = cr.render_daily_action_email

            def _render(**kw):
                self.renders.append(kw)
                return real_render(**kw)
            mp.setattr(cr, "render_daily_action_email", _render)

        self.rc = cr._run_scan(now, force=force)

    @property
    def labels(self):
        return [s[0] for s in self.sent]

    @property
    def subject(self):
        return self.sent[0][1]

    @property
    def html(self):
        return self.sent[0][2]

    def rows_saved(self):
        return sorted(r for _d, _f, r in self.saved)


# ── when an email goes out ────────────────────────────────────────────────────

def test_pick_only_sends_exactly_one_email(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")])
    assert r.labels == ["morning-action"] and r.rc == 0
    assert "TOP SCAN PICK" in r.html and "FROM YOUR WATCHLIST" not in r.html
    assert r.subject == "DRISHTA · Buy AAA"


def test_watchlist_only_sends_exactly_one_email(monkeypatch):
    r = Run(monkeypatch, [], [_entry("HUBB"), _entry("ROK")])
    assert r.labels == ["morning-action"] and r.rc == 0
    assert "TOP SCAN PICK" not in r.html
    assert "📋 FROM YOUR WATCHLIST (2)" in r.html
    assert r.subject == "DRISHTA · Buy HUBB, ROK"


def test_pick_and_watchlist_send_exactly_one_email_with_both(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA"), _pick("BBB", 72.0)], [_entry("HUBB")])
    assert r.labels == ["morning-action"]
    assert "TOP SCAN PICK" in r.html and "FROM YOUR WATCHLIST (1)" in r.html
    assert "OTHER 🏠 GROW TODAY PICKS" in r.html and "OTHER SETUPS" not in r.html and "BBB" in r.html
    assert r.subject == "DRISHTA · Buy AAA, HUBB"


def test_still_ready_alone_sends_nothing(monkeypatch):
    r = Run(monkeypatch, [], [], still_ready=[{"ticker": "ETN", "score": 70.0}])
    assert r.sent == [] and r.rc == 0 and r.saved == []
    assert any("no top pick and no newly Ready Watchlist name — no email." in m for m in r.logs)


def test_no_buys_and_a_trend_hold_day_send_nothing(monkeypatch):
    held = Run(monkeypatch, [], [], morning_extra={
        "diag": {"tone": "bull", "entry_hold": {"kind": "trend", "state": "falling"}}})
    assert held.sent == [] and held.saved == [] and held.rc == 0
    plain = Run(monkeypatch, [], [])
    assert plain.sent == [] and plain.saved == []


def test_a_non_go_pick_alone_sends_nothing(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA", verdict="wait")], [])
    assert r.sent == []


def test_still_ready_names_ride_a_sent_email_but_never_change_the_fingerprint(monkeypatch):
    base = Run(monkeypatch, [_pick("AAA")], still_ready=[])
    assert "Still Ready" not in base.html
    fp0 = base.states[cr._BUY_ROW]["last_fingerprint"]
    with_sr = Run(monkeypatch, [_pick("AAA")],
                  still_ready=[{"ticker": "ETN", "score": 70.0}, {"ticker": "MU", "score": 69.0}])
    assert ("Still Ready since yesterday: "
            "<span style='color:#e5e7eb;font-weight:600'>ETN, MU</span>") in with_sr.html
    assert ("Each is a buy; no size in this email: 🏠 Grow Today states its size, or why it has "
            "none.") in with_sr.html
    assert with_sr.states[cr._BUY_ROW]["last_fingerprint"] == fp0


# ── leverage-held day ─────────────────────────────────────────────────────────

def test_leverage_held_day_one_email_no_sizes_no_allocation_rows(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], budget_inputs=HOT_INPUTS)
    assert r.labels == ["morning-action"]
    assert r.subject == "DRISHTA · Not buying AAA, HUBB", r.subject      # HeldDayEmailBuyWords F6
    assert "Suggested size" not in r.html and "~10 shares" not in r.html
    # the call stands in the held note; PickZoneGuardEmailOnly: with no size there is no order line
    assert "AAA" in r.html and "→ Buy today" not in r.html and "between $99.00" not in r.html
    # one leverage banner (the card notes also read "Not buying today", without the ⛔)
    assert r.html.count("⛔ Not buying today") == 1
    assert "shares" not in r.payload["picks"][0]["sizing"]      # the pick's size was withheld
    assert r.alloc_saved == []                                 # no allocation rows written


def test_normal_day_subject_has_no_no_sizes_suffix(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")])
    assert "no sizes" not in r.subject
    assert r.html.count("~10 shares between $99.00 and $101.00") == 2   # the pick card and HUBB's
    assert "Suggested size" not in r.html
    assert sorted(a["ticker"] for a in r.alloc_saved) == ["AAA", "HUBB"]     # control: written


# ── fingerprint ───────────────────────────────────────────────────────────────

def test_fingerprint_changes_on_a_new_ready_ticker_not_on_still_ready_or_other_picks(monkeypatch):
    def fp(**kw):
        return Run(monkeypatch, kw.pop("picks", [_pick("AAA")]), kw.pop("entries", []),
                   **kw).states[cr._BUY_ROW]["last_fingerprint"]
    base = fp(entries=[_entry("HUBB")])
    assert fp(entries=[_entry("HUBB"), _entry("ROK")]) != base            # new Ready name
    assert fp(entries=[_entry("HUBB")], still_ready=[{"ticker": "ETN"}]) == base
    assert fp(picks=[_pick("AAA"), _pick("BBB", 71.0)], entries=[_entry("HUBB")]) == base
    assert fp(entries=[_entry("HUBB")], wle_extra={"built_at": "later"}) == base


def test_a_pick_only_run_keeps_the_pre_1c_fingerprint(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA", 80.0)])
    key = f"AAA:80.0|FAILED|"       # no readable exit state in this harness -> FAILED
    import hashlib
    # exit state in this harness: row 10 unreadable -> exit_check_unavailable True
    assert r.states[cr._BUY_ROW]["last_fingerprint"] == hashlib.sha1(
        key.encode("utf-8")).hexdigest()[:16]
    assert cr._daily_action_fingerprint({"ticker": "aaa", "composite_score": 80.0}, [], True) == (
        r.states[cr._BUY_ROW]["last_fingerprint"])


# ── measurement invariance ────────────────────────────────────────────────────

def test_the_allocation_set_and_budget_inputs_are_what_they_were_before_1c(monkeypatch):
    others = _pick("CCC", 71.0)
    r = Run(monkeypatch, [_pick("AAA"), others, _pick("DDD", 60.0, verdict="wait")],
            [_entry("HUBB"), _entry("ROK")])
    (today, bi, emailed, other_items), = r.budget_calls
    assert today == NOW.date() and bi is r.payload["budget_inputs"]
    assert emailed == [("pick", "AAA"), ("entry", "HUBB"), ("entry", "ROK")]
    assert other_items == [("pick", "CCC"), ("pick", "DDD")]


def test_the_allocation_set_with_no_pick_is_just_the_entries(monkeypatch):
    r = Run(monkeypatch, [], [_entry("HUBB")])
    (_t, _bi, emailed, other_items), = r.budget_calls
    assert emailed == [("entry", "HUBB")] and other_items == []


def test_the_allocation_set_does_not_depend_on_the_watchlist_state_or_still_ready(monkeypatch):
    a = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], still_ready=[])
    b = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], still_ready=None)
    assert a.budget_calls[0][2:] == b.budget_calls[0][2:]


# ── row 7 / row 3 / row 11 ────────────────────────────────────────────────────

def test_row_seven_is_never_written_and_rows_three_and_eleven_on_a_real_send(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")])
    assert r.rows_saved() == [cr._BUY_ROW, cr._MORNING_SENT_ROW]
    assert cr._WATCHLIST_ENTRIES_ROW not in r.rows_saved()
    assert me.new_since(r.states[cr._MORNING_SENT_ROW], TODAY, ["AAA", "HUBB", "ZZZ"]) == (
        "9:45 AM", ["ZZZ"])                          # row 11 holds {AAA, HUBB} at 9:45 AM
    assert r.states[cr._MORNING_SENT_ROW]["last_emailed_date"] == TODAY


def test_a_send_failure_saves_neither_row_and_uses_the_new_failure_label(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], send_ok=False)
    assert r.rc == 1 and r.saved == []
    assert "morning_email_not_delivered" in cr._LAST_LANE_FAILURE_DETAIL
    assert "morning_action_email_not_delivered" not in cr._LAST_LANE_FAILURE_DETAIL
    assert "watchlist_entries_email_not_delivered" not in cr._LAST_LANE_FAILURE_DETAIL
    assert r.labels == ["morning-action"]


def test_the_done_log_names_the_one_email_and_the_watchlist_count(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB"), _entry("ROK")])
    done = [m for m in r.logs if m.startswith("scan done")]
    assert done and "morning_sent=True" in done[0] and "watchlist_in_email=2" in done[0]
    assert "buy_sent" not in done[0] and "watchlist_entries_sent" not in done[0]
    nosend = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], send_ok=False)
    done = [m for m in nosend.logs if m.startswith("scan done")]
    assert "morning_sent=False" in done[0] and "watchlist_in_email=0" in done[0]


# ── Watchlist states ──────────────────────────────────────────────────────────

def test_compute_crash_with_a_pick_sends_the_email_with_the_box_and_still_fails_the_lane(
        monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], wl_raises=True)
    assert r.labels == ["morning-action"]
    assert _esc(BOX) in r.html and _esc(FAILED_BODY) in r.html
    assert "FROM YOUR WATCHLIST" not in r.html
    assert r.subject == "DRISHTA · Buy AAA · Watchlist not checked"
    assert r.rc == 1 and "watchlist_entries_crashed" in cr._LAST_LANE_FAILURE_DETAIL


def test_compute_crash_with_no_pick_sends_nothing_and_still_fails_the_lane(monkeypatch):
    r = Run(monkeypatch, [], [], wl_raises=True)
    assert r.sent == [] and r.rc == 1


def test_watchlist_db_unavailable_with_a_pick_sends_before_the_handler_and_returns_its_rc(
        monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], wl_unavailable=True)
    assert r.labels == ["morning-action"]
    assert _esc(BOX) in r.html and _esc(FAILED_BODY) in r.html
    # the email went out BEFORE the outage handler ran, and the handler's rc was returned
    assert r.events.index(("send", "morning-action")) < r.events.index(
        ("handle_db_unavailable", "watchlist-entries"))
    assert r.rc == 1
    assert r.rows_saved() == [cr._BUY_ROW, cr._MORNING_SENT_ROW]


def test_watchlist_db_unavailable_with_no_pick_sends_nothing_and_runs_the_handler(monkeypatch):
    r = Run(monkeypatch, [], wl_unavailable=True)
    assert r.sent == [] and r.rc == 1
    assert r.events == [("handle_db_unavailable", "watchlist-entries")]


def test_prior_day_lookup_failed_uses_the_transitions_unchecked_box(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [], still_ready=None)
    assert r.labels == ["morning-action"]
    assert _esc(BOX) in r.html and _esc(TRANS_BODY) in r.html
    assert _esc(FAILED_BODY) not in r.html
    assert "Still Ready" not in r.html                     # the box says it, no second line
    assert r.subject.endswith("Watchlist not checked")
    assert r.rc == 0                                       # not a lane failure by itself


def test_an_ok_watchlist_has_no_box_and_no_unchecked_suffix(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")])
    assert _esc(BOX) not in r.html and "Watchlist not checked" not in r.subject


def test_preview_text_carries_the_unchecked_state_and_sizes(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [], still_ready=None)
    pre = r.renders[0]["preview_text"]
    assert pre.startswith("Watchlist not checked this run · AAA 10 sh (~$1,000)")
    assert r.renders[0]["subject_line"] == r.subject


def test_the_dedup_outage_order_unpriced_line_and_state_are_forwarded(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")],
            wle_extra={"fit_read": False, "beta_read": False, "gate_degraded": True,
                       "entry_run": {"tone_state": "unavailable"}})
    kw = r.renders[0]
    assert kw["watchlist_state"] == "ok" and kw["fit_read"] is False
    assert kw["beta_read"] is False and kw["gate_degraded"] is True
    assert kw["entry_run"] == {"tone_state": "unavailable"}
    assert kw["list_label"] == "this email"
    assert "Portfolio fit checks unavailable this run" in r.html


def test_the_watchlist_unpriced_line_wins_over_the_pick_runs_line(monkeypatch):
    # The pick run and the Watchlist run read the same book; ONE box, the Watchlist's wins.
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")],
            morning_extra={"fit_state": {"state": "ready", "unpriced": {"PICKSIDE": "Energy"}}},
            wle_extra={"fit_state": {"state": "ready", "unpriced": {"WLSIDE": "Energy"}}})
    line = r.renders[0]["book_unpriced_line"]
    assert "WLSIDE" in line and "PICKSIDE" not in line
    assert r.html.count("be priced this run") == 1


def test_the_pick_runs_unpriced_line_is_used_when_the_watchlist_has_none(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")],
            morning_extra={"fit_state": {"state": "ready", "unpriced": {"PICKSIDE": "Energy"}}})
    assert "PICKSIDE" in r.renders[0]["book_unpriced_line"]


# ── render crash isolation ────────────────────────────────────────────────────

def test_a_render_crash_in_the_lane_section_sends_the_pick_alone_and_fails_the_lane(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")],
            render_raises=lambda kw: bool(kw["watchlist_entries"]))
    assert r.labels == ["morning-action"]                         # the fallback email
    # E: its own state -- "couldn't be shown", the dropped names, the budget clause
    assert _esc(SHOWN_BOX) in r.html and _esc(RENDER_BODY) in r.html
    assert _esc(BOX) not in r.html and _esc(FAILED_BODY) not in r.html
    assert "FROM YOUR WATCHLIST" not in r.html and "TOP SCAN PICK" in r.html
    assert r.subject == "DRISHTA · Buy AAA · Watchlist not shown"
    assert r.renders[-1]["watchlist_state"] == "render_crashed"
    assert r.renders[-1]["preview_text"].startswith(
        "Watchlist names not shown this run · AAA 10 sh")
    assert r.rc == 1
    assert ("morning_email_watchlist_section_crashed -- RuntimeError: render boom"
            in cr._LAST_LANE_FAILURE_DETAIL)
    # only the names actually in the sent email are recorded for the NEW SINCE tag
    assert me.new_since(r.states[cr._MORNING_SENT_ROW], TODAY, ["AAA", "HUBB"]) == (
        "9:45 AM", ["HUBB"])
    done = [m for m in r.logs if m.startswith("scan done")][0]
    assert "watchlist_in_email=0" in done


def test_a_render_crash_names_every_dropped_entry_and_drops_the_budget_clause_when_unsized(
        monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB", shares=0), _entry("ROK", shares=0)],
            render_raises=lambda kw: bool(kw["watchlist_entries"]))
    assert _esc("so its names (HUBB, ROK) aren't shown here. 🏠 Grow Today states") in r.html
    assert "budget counts their sizes" not in r.html
    assert r.subject == "DRISHTA · Buy AAA · Watchlist not shown"


def test_a_render_crash_budget_clause_when_any_dropped_entry_had_shares(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")],
            [_entry("HUBB", shares=0), _entry("ROK", shares=3)],
            render_raises=lambda kw: bool(kw["watchlist_entries"]))
    assert _esc("so its names (HUBB, ROK) aren't shown here, although today's budget "
                "counts their sizes. 🏠 Grow Today states") in r.html


def test_a_render_crash_with_no_pick_sends_nothing_and_saves_nothing(monkeypatch):
    r = Run(monkeypatch, [], [_entry("HUBB")], render_raises=lambda kw: True)
    assert r.sent == [] and r.saved == [] and r.rc == 1
    assert "morning_email_watchlist_section_crashed" in cr._LAST_LANE_FAILURE_DETAIL
    assert "morning_email_not_delivered" not in cr._LAST_LANE_FAILURE_DETAIL


# ── exit box on a Watchlist-only day ──────────────────────────────────────────

def test_exit_box_runs_and_renders_on_a_watchlist_only_day(monkeypatch):
    prot = {"alerts": [{"kind": "stop_breach", "ticker": "KO", "gap_pct": -1.0,
                        "pnl_pct": -6.2}], "errors": [], "coverage": {"state": "full"}}
    r = Run(monkeypatch, [], [_entry("HUBB")], protective=prot)
    assert len(r.protective_calls) == 1                          # the re-check ran
    assert "HANDLE EXITS BEFORE ENTERING NEW POSITIONS" in r.html and "KO" in r.html
    assert r.subject == "DRISHTA · Sell KO · Buy HUBB"
    assert r.renders[0]["preview_text"].startswith("Sell KO first · HUBB 10 sh")


def test_the_recheck_runs_once_even_when_nothing_sends_but_no_box_is_built(monkeypatch):
    # R6 C2 (owner): the protective re-check is computed once per scan run, before the send
    # decision, so the tier sightings are captured on every run; with nothing to send there
    # is still no email and no exit box.
    r = Run(monkeypatch, [], [])
    assert len(r.protective_calls) == 1
    assert r.sent == [] and r.renders == []


def test_subject_lists_sells_in_box_order_with_the_verb_sell(monkeypatch):
    prot = {"alerts": [{"kind": "stop_breach", "ticker": "KO", "gap_pct": -1.0},
                       {"kind": "risk_off_derisk", "ticker": "DELL", "shares": 3}],
            "errors": [], "coverage": {"state": "full"}}
    r = Run(monkeypatch, [_pick("LIN")], [_entry("HUBB"), _entry("ROK")], protective=prot)
    assert r.subject == "DRISHTA · Sell KO, DELL · Buy LIN, HUBB +1 more"
    assert "Exit" not in r.subject


# ── wash notes ────────────────────────────────────────────────────────────────

def test_wash_notes_are_read_once_over_the_pick_the_others_and_the_entries(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA"), _pick("BBB", 72.0)], [_entry("HUBB"), _entry("ROK")])
    assert len(r.wash_calls) == 1
    assert r.wash_calls[0] == ["AAA", "BBB", "HUBB", "ROK"]
    assert r.html.count("WASH-NOTE-AAA") == 1


def test_wash_notes_on_a_watchlist_only_day_cover_the_entries(monkeypatch):
    r = Run(monkeypatch, [], [_entry("AAA"), _entry("ROK")])
    assert r.wash_calls == [["AAA", "ROK"]]
    assert r.html.count("WASH-NOTE-AAA") == 1                   # under the Watchlist card


# ── composite (ScoreRound) ────────────────────────────────────────────────────

def test_an_edge_composite_prints_one_decimal_in_the_pick_the_card_and_other_setups(monkeypatch):
    from stock_analyzer.constants import COMPOSITE_BUY
    edge = COMPOSITE_BUY - 0.4
    r = Run(monkeypatch, [_pick("AAA", edge), _pick("BBB", edge)], [_entry("HUBB", edge)])
    txt = f"{edge:.1f}"
    assert f"<b style='color:#e5e7eb'>{txt}/100</b>" in r.html
    assert f"composite {txt}/100" in r.html                         # the Watchlist card
    assert f"&nbsp;—&nbsp;composite {txt}&nbsp;" in r.html          # other setups
    assert f"{COMPOSITE_BUY:.0f}/100" not in r.html


# ── new since ─────────────────────────────────────────────────────────────────

def _row11(names, at="9:45 AM", date=TODAY):
    import json
    return {"last_emailed_date": date,
            "last_fingerprint": json.dumps({"v": 1, "names": names, "at": at})}


def test_row_eleven_dated_today_tags_a_new_card_and_the_subject(monkeypatch):
    r = Run(monkeypatch, [], [_entry("HUBB"), _entry("ROK")],
            states={cr._MORNING_SENT_ROW: _row11(["HUBB"])})
    assert "NEW SINCE 9:45 AM" in r.html
    rok = r.html[r.html.index("NEW SINCE 9:45 AM") - 400:r.html.index("NEW SINCE 9:45 AM")]
    assert "ROK" in rok
    assert r.html.count("NEW SINCE 9:45 AM") == 1
    assert r.subject.endswith(" · new: ROK")
    assert r.html.index("ROK") < r.html.index("HUBB")           # the tagged card leads
    assert r.renders[0]["preview_text"].startswith("New since 9:45 AM: ROK")


def test_a_pick_change_on_a_re_send_tags_the_new_pick(monkeypatch):
    r = Run(monkeypatch, [_pick("ZZZ")], [_entry("HUBB")],
            states={cr._MORNING_SENT_ROW: _row11(["AAA", "HUBB"])})
    head = r.html[:r.html.index("HIGH CONVICTION")]
    assert "TOP SCAN PICK" in head
    assert "NEW SINCE 9:45 AM" in r.html and r.subject.endswith(" · new: ZZZ")


def test_row_eleven_from_yesterday_gives_no_tag(monkeypatch):
    r = Run(monkeypatch, [], [_entry("HUBB"), _entry("ROK")],
            states={cr._MORNING_SENT_ROW: _row11(["HUBB"], date="2026-10-15")})
    assert r.labels == ["morning-action"]
    assert "NEW SINCE" not in r.html and "new:" not in r.subject


def test_row_eleven_read_none_gives_no_tag_still_sends_and_logs_once(monkeypatch):
    r = Run(monkeypatch, [], [_entry("HUBB"), _entry("ROK")], states={})
    assert r.labels == ["morning-action"] and "NEW SINCE" not in r.html
    assert sum("no NEW SINCE tags" in m for m in r.logs) == 1


def test_row_eleven_malformed_json_gives_no_tag_and_still_sends(monkeypatch):
    bad = {"last_emailed_date": TODAY, "last_fingerprint": "{oops"}
    r = Run(monkeypatch, [], [_entry("HUBB")], states={cr._MORNING_SENT_ROW: bad})
    assert r.labels == ["morning-action"] and "NEW SINCE" not in r.html


# ── time contexts ─────────────────────────────────────────────────────────────

def test_monday_after_a_holiday_friday_ignores_the_stale_row_eleven_by_date(monkeypatch):
    mon = _ET.localize(datetime.datetime(2026, 4, 6, 9, 45))        # Good Friday 4-3 closed
    thu = _row11(["HUBB"], date="2026-04-02")
    old_fp = {"last_emailed_date": "2026-04-02", "last_fingerprint": "deadbeef00000000"}
    r = Run(monkeypatch, [], [_entry("HUBB"), _entry("ROK")], now=mon,
            states={cr._MORNING_SENT_ROW: thu, cr._BUY_ROW: old_fp})
    assert r.labels == ["morning-action"]                            # a stale dedup row doesn't block
    assert "NEW SINCE" not in r.html and "new:" not in r.subject


def test_edt_second_slot_resends_only_on_a_new_ready_name_with_the_new_name_tagged(monkeypatch):
    first = _ET.localize(datetime.datetime(2027, 3, 16, 9, 45))      # EDT (from 2027-03-14)
    second = _ET.localize(datetime.datetime(2027, 3, 16, 10, 45))
    states = {}
    a = Run(monkeypatch, [], [_entry("HUBB")], now=first, states=states)
    assert a.labels == ["morning-action"] and "NEW SINCE" not in a.html
    # 10:45, same names: dedup holds, nothing is re-sent
    b = Run(monkeypatch, [], [_entry("HUBB")], now=second, states=states)
    assert b.sent == [] and b.saved == []
    # 10:45, one new Ready name: the WHOLE email again, the new name tagged with the 9:45 time
    c = Run(monkeypatch, [], [_entry("ROK"), _entry("HUBB")], now=second, states=states)
    assert c.labels == ["morning-action"]
    assert "NEW SINCE 9:45 AM" in c.html and c.subject.endswith(" · new: ROK")
    assert "HUBB" in c.html and "ROK" in c.html
    assert me.new_since(states[cr._MORNING_SENT_ROW], "2027-03-16", ["ROK", "HUBB"]) == (
        None, [])                                          # row 11 now holds both, at 10:45 AM
    assert "10:45 AM" in states[cr._MORNING_SENT_ROW]["last_fingerprint"]


def test_est_single_slot_sends_once_and_a_replay_is_deduped(monkeypatch):
    est = _ET.localize(datetime.datetime(2026, 12, 8, 9, 45))        # EST
    states = {}
    a = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], now=est, states=states)
    assert a.labels == ["morning-action"]
    b = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], now=est, states=states)
    assert b.sent == [] and b.saved == []
    assert any("unchanged since last send" in m for m in b.logs)


def test_force_bypasses_the_dedup(monkeypatch):
    states = {}
    Run(monkeypatch, [_pick("AAA")], now=NOW, states=states)
    again = Run(monkeypatch, [_pick("AAA")], now=NOW, states=states, force=True)
    assert again.labels == ["morning-action"]


# ── only rows 3 and 11 are written; the retired Watchlist send is gone ────────

def test_the_scan_source_has_no_second_email_and_no_row_seven_write():
    import inspect
    src = inspect.getsource(cr._run_scan)
    assert '_send_email("watchlist-entries"' not in src
    assert "render_watchlist_entries_email" not in src
    assert "_WATCHLIST_ENTRIES_ROW" not in src
    assert src.count("_send_email(") == 1
    assert "watchlist_entries_email_not_delivered" not in src
    assert "morning_action_email_not_delivered" not in src


def test_outage_text_for_the_watchlist_lane_is_true_on_a_no_email_day():
    label, what = cr._LANE_OUTAGE_TEXT["watchlist-entries"]
    assert label == "📋 Watchlist part of the morning email"
    assert what == ("The Watchlist check did NOT run this scan; any morning email that went "
                    "out said so.")


# ── B2-lite C2: what the scan says about the names it did not rank ────────────

def _scan_df(ranked, unread, *, requested=None, download_failed=None):
    """A scan frame with a read record. AAA is the universe name the harness's pick uses."""
    req = ["AAA"] + [f"U{i}" for i in range(9)] if requested is None else requested
    df = pd.DataFrame({"Ticker": list(ranked), "Score": [70.0] * len(ranked)})
    df.attrs.update({"requested": len(req), "requested_tickers": req, "unread": list(unread),
                     "unscored": [], "stale": []})
    if download_failed is not None:
        df.attrs["download_failed"] = download_failed
    return df


_U = [f"U{i}" for i in range(9)]
REACH_9 = "9 of 10 scan names weren't ranked this run, so none of them is a scan pick in this email."
WL_CLAUSE = " 📋 Watchlist names are checked on their own."
MOVERS = "Breakout movers are decided on 🏠 Grow Today only."


def test_a_mostly_unread_scan_fails_the_lane_logs_the_reach_and_names_it_in_the_email(
        monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], scan_frame=_scan_df(["AAA"], _U))
    assert r.rc == 1
    assert "scan_mostly_unread: 9 of 10 sector-scan names couldn't be read (more than 50%)" \
        in cr._LAST_LANE_FAILURE_DETAIL
    assert any(m.startswith("scan reach: 9 of 10 sector-scan names not ranked this run: U0 (")
               for m in r.logs)
    assert any(m.startswith("scan: picks ranked without the leading-sector lift") for m in r.logs)
    kw = r.renders[0]
    assert kw["scan_reach_line"] == REACH_9 + WL_CLAUSE
    assert _esc(REACH_9) in r.html and "Watchlist names are checked on their own." in r.html
    assert "on their own below" not in r.html
    assert len(r.sent) == 1                      # the outage never blocks the email


def test_half_unread_is_logged_and_named_in_the_email_but_the_lane_stays_green(monkeypatch):
    req = ["AAA"] + [f"U{i}" for i in range(9)]
    df = _scan_df(["AAA"] + [f"U{i}" for i in range(4)], [f"U{i}" for i in range(4, 9)],
                  requested=req)           # 5 of 10 unread: exactly half
    r = Run(monkeypatch, [_pick("AAA")], scan_frame=df)
    assert r.rc == 0
    assert "scan_mostly_unread" not in (cr._LAST_LANE_FAILURE_DETAIL or "")
    assert r.renders[0]["scan_reach_line"].startswith(
        "5 of 10 scan names weren't ranked this run")


def test_the_watchlist_clause_only_rides_an_ok_watchlist(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [], scan_frame=_scan_df(["AAA"], _U), wl_raises=True)
    assert r.renders[0]["scan_reach_line"] == REACH_9          # crashed: no clause


def test_a_full_scan_with_a_pick_forwards_only_the_movers_line(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")])
    kw = r.renders[0]
    assert "scan_reach_line" not in kw
    assert kw["movers_line"] == MOVERS and _esc(MOVERS) in r.html


def test_a_watchlist_only_day_forwards_neither_line_when_all_ranked(monkeypatch):
    r = Run(monkeypatch, [], [_entry("HUBB")])
    kw = r.renders[0]
    assert "movers_line" not in kw and "scan_reach_line" not in kw


def test_a_watchlist_only_day_still_names_unranked_names_but_has_no_movers_line(monkeypatch):
    r = Run(monkeypatch, [], [_entry("HUBB")], scan_frame=_scan_df(["AAA"], _U))
    kw = r.renders[0]
    assert "movers_line" not in kw and kw["scan_reach_line"] == REACH_9 + WL_CLAUSE


def test_the_reach_lines_never_enter_the_subject_the_preview_or_the_fingerprint(monkeypatch):
    plain = Run(monkeypatch, [_pick("AAA")])
    with monkeypatch.context() as mp:
        reach = Run(mp, [_pick("AAA")], scan_frame=_scan_df(["AAA"], _U))
    assert reach.states[cr._BUY_ROW]["last_fingerprint"] == \
        plain.states[cr._BUY_ROW]["last_fingerprint"]
    assert reach.subject == plain.subject
    assert reach.renders[0]["preview_text"] == plain.renders[0]["preview_text"]
    assert "weren't ranked" not in reach.subject and "Breakout" not in reach.subject
    assert "weren't ranked" not in reach.renders[0]["preview_text"]


def test_the_render_crash_fallback_passes_both_lines_without_the_watchlist_clause(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")], [_entry("HUBB")], scan_frame=_scan_df(["AAA"], _U),
            render_raises=lambda kw: bool(kw["watchlist_entries"]))
    assert r.renders[0]["scan_reach_line"] == REACH_9 + WL_CLAUSE
    fb = r.renders[-1]
    assert fb["watchlist_state"] == "render_crashed"
    assert fb["scan_reach_line"] == REACH_9 and fb["movers_line"] == MOVERS
    assert _esc(REACH_9) in r.html and "checked on their own" not in r.html


def test_a_download_failed_record_fails_the_lane(monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")],
            scan_frame=_scan_df(["AAA"], [], download_failed=True))
    assert r.rc == 1
    assert "scan_download_failed: the sector scan's price download failed" \
        in cr._LAST_LANE_FAILURE_DETAIL


def test_an_attrs_less_scan_logs_that_the_outage_couldnt_be_checked_and_stays_green(
        monkeypatch):
    r = Run(monkeypatch, [_pick("AAA")])
    assert r.rc == 0
    assert any(m.startswith("scan reach:") and "couldn't be checked" in m for m in r.logs)


def test_a_reach_failure_is_logged_and_never_blocks_the_lane_or_the_email(monkeypatch):
    from stock_analyzer import cron_reach_lines as crl

    def _boom(*_a, **_k):
        raise RuntimeError("reach boom")
    monkeypatch.setattr(crl, "scan_reach", _boom)
    r = Run(monkeypatch, [_pick("AAA")])
    assert r.rc == 0 and len(r.sent) == 1
    assert any(m.startswith("scan reach: FAILED") and "reach boom" in m for m in r.logs)
    assert "scan_reach_line" not in r.renders[0]
    assert r.renders[0]["movers_line"] == MOVERS

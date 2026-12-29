"""The 📄 Full report's decision sections, relayed from the Research box's decision (A8 ResearchReportPack
C1-b1; docs/plans/research-report-pack.md "Refresh 2026-12-27" and the owner answers N1-N6).

This module RELAYS, it never decides. The one decision a name gets (``buy_decision.decide``, shown by
``buy_decision.research_view``) is made upstream and handed in as ``rl`` (app.py ``_relay_buy_view``'s
dict: ``decision``, ``inputs``, ``size``, ``vi``, ``view``, ``book``, ``run``). Under it the report shows
the evidence: one row per check (a green check ONLY with evidence the check ran), what would change the
call, the stop (and, for a name you hold, the dollar loss at its stop), your book, and the Next step. It
never calls ``decide``, ``research_view``, ``research_gate``, ``entry_check``, ``apply`` / ``apply_group``,
``decide_for``, ``plan`` / ``ask_for`` or ``compose`` (test-pinned): a figure it can't read from what it
was handed reads "couldn't be read", never a second calculation.

Sections (each built in its own try; a section that fails is ``{"state": "unavailable", "why": ...}`` and a
logged warning): ``header``, ``decision``, ``checks``, ``change``, ``risk``, ``book``, ``next_step``. Every
section dict carries ``state`` ("ok" / "unavailable" / "not_applicable") and ``why`` (str or None).

Every threshold is read from ``constants`` (or from the module that owns it) at call time. Plain strings
only: no HTML (the renderer escapes). Pure: no clock (``now_et`` / ``today`` are arguments), no I/O, no
streamlit, no session state. Never raises.

``build_evidence`` (A8 C1-b2a) adds the evidence sections under the decision: ``position``,
``score_parts``, ``levels``, ``exit_plan``, ``news``, ``fundamentals``, ``analysts`` (same state / why
contract, same rules: relay only, no verdict, no rating word, no bull / base / bear card).
A8 C1-b2b adds the time-bound sections: ``as_of`` (the clock, the session phase, the last completed
session), ``move`` (ticker / sector fund / index moves over three windows ending on that session's
close, a missing close read "not read", never shifted), ``stretch`` (the entry stretch row plus raw
price facts at that close) and ``history`` (your journal's round trips in the name).

A field or row carries ``"money": True`` when its text holds the owner's own dollar figures (position,
P&L, the dollar loss at the held stop, the budget, realized P&L, the last exit); market prices (stops,
levels, targets, ranges) are not money. The renderer masks only money-flagged text.

The popup is not wired yet (C2). ``home_inputs`` and ``change_lines`` are already read by 📈 Analysis's
"What would change the call?" expander (A8 C2-1), so the page and the report share one code path.
"""
from __future__ import annotations

import inspect
import logging
import re
from datetime import date, datetime, timedelta

import pandas as pd

from stock_analyzer import (
    analysis_fit_hold, buy_call_relay, buy_check_state, buy_decision, earnings_date,
    entry_eligibility, entry_rr_hold, entry_stretch, etf_scoring, fund_buy_bar, fundamentals,
    group_cap,
    group_cap_surfaces, held_stop, held_stop_view, index_move, journal_read, macro_read,
    market_trend, own_chart_hold, pillar_availability, portfolio, price_dispute_hold, scan_freshness,
    sell_signal_trim, session_labels, session_phase, stale_withhold, stop_breach_text, targets,
    technicals, ticker_history, tone_freshness, trend_hold, trim_sizing, valuation,
    valuation_target, verdict_distance,
)
from stock_analyzer import constants as _const
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.constants import (
    CORR_HIGH_PAIRS_THRESHOLD, FUNDAMENTALS_GATE_MIN_METRICS, GROUP_CEILING, RR_ENTRY_MIN, VALUATION_COVERAGE_FRESH_DAYS,
)
from stock_analyzer.data import previous_trading_day, title_key
from stock_analyzer.market_time import ET
from stock_analyzer.util import finite_or_none, sentiment_value_or_none

_log = logging.getLogger(__name__)

SECTIONS = ("header", "decision", "checks", "change", "risk", "book", "next_step")
# The evidence sections (`build_evidence`); the key set is disjoint from SECTIONS.
EVIDENCE_SECTIONS = ("position", "score_parts", "levels", "exit_plan", "news", "fundamentals",
                     "analysts", "as_of", "move", "stretch", "history")
SECTION_STATES = ("ok", "unavailable", "not_applicable")
ROW_STATES = ("pass", "hold", "unread", "not_reached", "not_run", "not_wired", "lane")

_UNAVAILABLE_WHY = "this part of the report couldn't be built"


# `by` groups (names from `buy_decision.VIEW_BY`; the set is checked against it in the tests).
# A call that carries no decision to relay: a crash, a withheld verdict, unreadable / unpriced
# holdings, a crashed entry check, "no reading", a held name whose sale couldn't be read.
_NO_DECISION_BYS = frozenset({
    "crash", "entry_crashed", "withheld", "holdings_unknown", "unpriced", "no_decision", "stale"})
# A held name's add lives on Grow Today's card: its size row reads the view's own line.
_HELD_ADD_BYS = frozenset({"add_call", "budget", "session"})
# A not-held name whose entry checks ran (the decision carries their evidence).
_ENTRY_RAN_BYS = frozenset({"buy", "size", "session", "entry_hold"})
_SELL_LABELS = ("Sell", "Strong Sell")

_RELOAD = "No step until the check can run: reload the page."
_RELOAD_HOME = "No step until 🏠 Home reads your holdings: reload Home."
_LANE_TEXT = "🏠 Grow Today decides"

_ROW_LABELS = {
    "stale": "Data freshness", "tone": "Market tone", "macro": "Macro calendar", "news": "News",
    "earnings": "Earnings", "journal": "Trade journal", "trend": "S&P 500 trend",
    "stretch": "Price stretch", "deterioration": "Own chart", "price_dispute": "Price cross-check",
    "fund_bar": "Fund buy bar", "fund_up_day": "Fund up-day rule",
    "holdings": "Your holdings", "sold": "Sold today", "fit": "Portfolio fit",
    "rr": "Entry reward : risk", "group": "Correlated group", "budget": "Today's budget",
    "leverage": "Account leverage", "size": "Today's size",
}
# The rows after the `DEFAULT_CHECKS` rows, in decide order.
_LATER_KEYS = ("holdings", "sold", "fit", "rr", "group", "budget", "leverage", "size")


# ───────────────────────────── small readers ─────────────────────────────
def _dict(x) -> dict:
    return x if isinstance(x, dict) else {}


def _list(x) -> list:
    return list(x) if isinstance(x, (list, tuple)) else []


def _frozen(x) -> "frozenset | None":
    """A caller's ticker set on a known-good read, else None (unread)."""
    return x if isinstance(x, frozenset) else None


def _txt(x, default=None):
    s = x.strip() if isinstance(x, str) else ""
    return s if s else default


def _unavailable(why=_UNAVAILABLE_WHY) -> dict:
    return {"state": "unavailable", "why": why}


def _not_applicable(why) -> dict:
    return {"state": "not_applicable", "why": why}


def _guard(name, fn, *args) -> dict:
    """One section, in its own try: a failure is the "unavailable" section and a logged warning."""
    try:
        out = fn(*args)
        if not isinstance(out, dict) or out.get("state") not in SECTION_STATES:
            raise ValueError(f"section {name} returned no state")
        out.setdefault("why", None)
        return out
    except Exception:
        _log.warning("research_report: the %s section failed", name, exc_info=True)
        return _unavailable()


def _stamp(v, today) -> "str | None":
    """A build time as "10:42 AM ET" (with the day when it isn't `today`), else None. A naive
    datetime is read as ET wall time; text that doesn't parse is shown as written."""
    try:
        if isinstance(v, str):
            s = v.strip()
            if not s:
                return None
            try:
                v = datetime.fromisoformat(s.replace("Z", "+00:00"))
            except ValueError:
                return s
        if not isinstance(v, datetime):
            return None
        if v.tzinfo is not None and v.tzinfo.utcoffset(v) is not None:
            v = v.astimezone(ET)
        clock = session_labels.clock_text(v)
        td = today.date() if isinstance(today, datetime) else today
        if isinstance(td, date) and v.date() != td:
            return f"{session_labels.day_label(v.date())} {clock} ET"
        return f"{clock} ET"
    except Exception:
        return None


def _built(stamp) -> str:
    return f"built {stamp}" if stamp else "build time not recorded"


def _slot_text() -> str:
    """The morning scan's slot as "9:45 AM ET", read from `scan_freshness`'s own slot (the Railway
    cron-scan time; display plumbing there, no decision reads it)."""
    s = scan_freshness._SCAN_SLOT_ET
    return f"{s.hour % 12 or 12}:{s.minute:02d} {'AM' if s.hour < 12 else 'PM'} ET"


# ───────────────────────────── the context ─────────────────────────────
def _context(rl, ticker, bundle, now_et, today, price_check, watchlist_members, etf_fund_list,
             candidate_tickers, home_row, home_built_at, in_earnings_window) -> dict:
    rl_d = _dict(rl)
    dec = rl_d.get("decision") if isinstance(rl_d.get("decision"), dict) else None
    view = rl_d.get("view") if isinstance(rl_d.get("view"), dict) else None
    t = ticker.strip().upper() if isinstance(ticker, str) else ""
    by = view.get("by") if view is not None else None
    return {
        "t": t, "T": t if t else "this name",
        "decision": dec, "view": view, "vi": _dict(rl_d.get("vi")),
        "book": _dict(rl_d.get("book")), "run": _dict(rl_d.get("run")),
        "bundle": _dict(bundle), "by": by,
        "by_ok": isinstance(by, str) and by in buy_decision.VIEW_BY,
        "held": dec is not None and dec.get("held") is True,
        "basis": dec.get("basis") if dec is not None else None,
        "label": dec.get("label") if dec is not None else None,
        "now_et": now_et, "today": today if isinstance(today, date) else None,
        "price_check": price_check,
        "watchlist_members": _frozen(watchlist_members), "etf_fund_list": _frozen(etf_fund_list),
        "candidate_tickers": _frozen(candidate_tickers),
        "home_row": home_row if isinstance(home_row, dict) else None,
        "home_built_at": home_built_at,
        "in_earnings_window": in_earnings_window if isinstance(in_earnings_window, bool) else None,
    }


def _no_eval_why(c) -> "str | None":
    """Why no entry check can be shown as run for this call (None = the not-held entry checks ran and
    the decision carries their evidence). Every row reads "not run: <this>"."""
    by, held, t = c["by"], c["held"], c["T"]
    if not c["by_ok"]:
        return "no decision"
    if by == "crash":
        return "the buy check couldn't run"
    if by == "entry_crashed":
        return "the entry check couldn't run"
    if by == "withheld":
        return "the verdict is withheld"
    if by == "holdings_unknown":
        return "your holdings couldn't be read"
    if by == "unpriced":
        return f"your {t} holding couldn't be priced"
    if by == "no_decision":
        return "the buy check gave no reading"
    if held:
        if by in ("act_sell", "reduce", "stop_breached"):
            return f"{t} is held"
        return f"{t} is held; its add is Grow Today's call"
    if by == "not_a_buy":
        label = c["label"] if isinstance(c["label"], str) and c["label"] else "not a Buy"
        return f"the verdict is {label}"
    if by in _ENTRY_RAN_BYS:
        d = c["decision"]
        if (d is None or d.get("entry_checked") is not True or d.get("crashed") is True
                or d.get("decide_crashed") is True):
            return "the entry check didn't run"
        return None
    return "no decision"


# ───────────────────────────── §1 header ─────────────────────────────
def _last_bar_date(df) -> "str | None":
    try:
        idx = df.index
        if len(idx) == 0:
            return None
        ts = idx[-1]
        d = ts.date() if hasattr(ts, "date") else None
        return d.isoformat() if isinstance(d, date) else None
    except Exception:
        return None


def _header(c) -> dict:
    b, basis = c["bundle"], c["basis"]
    score = None
    if basis == "etf":
        score = finite_or_none(b.get("etf_total"))
    elif basis == "equity":
        score = finite_or_none(b.get("total"))
    return {"state": "ok", "why": None, "ticker": c["t"],
            "price": finite_or_none(b.get("current_price")),
            "price_as_of": _last_bar_date(b.get("df")),
            "score": score, "score_basis": basis if basis in ("equity", "etf") else None}


# ───────────────────────────── §2 decision ─────────────────────────────
def _decision(c) -> dict:
    v = c["view"]
    if v is None:
        return _unavailable("the Research box's call couldn't be read")
    out = {"state": "ok", "why": None}
    for k in ("badge", "tone", "title", "body", "source", "caption", "by"):
        out[k] = v.get(k)
    return out


# ───────────────────────────── §3 checks ─────────────────────────────
def _row(key, state, reading, clears_when=None) -> dict:
    return {"key": key, "label": _ROW_LABELS.get(key, key), "state": state,
            "reading": reading, "clears_when": clears_when}


def _hold_row(key, h) -> dict:
    return _row(key, "hold", _txt(h.get("reason"), "held by this check"), _txt(h.get("clears_when")))


def _entry_keys() -> list:
    """The entry rows: one per `DEFAULT_CHECKS` member, read off the check functions' own names
    (`check_stale` -> "stale"), so a new check can't be left out of the report silently."""
    out = []
    for fn in entry_eligibility.DEFAULT_CHECKS:
        n = getattr(fn, "__name__", "")
        out.append(n[len("check_"):] if n.startswith("check_") else n)
    return out


class _Evidence:
    """What the decision recorded about its entry checks (holds, unchecked notes, passed notes) and
    the run context the checks read."""

    def __init__(self, c):
        d = c["decision"]
        self.holds = [h for h in _list(d.get("holds")) if isinstance(h, dict)]
        self.unchecked_notes = [u for u in _list(d.get("unchecked")) if isinstance(u, dict)]
        self.passed_notes = [p for p in _list(d.get("passed")) if isinstance(p, dict)]
        self.run_ctx = _dict(c["run"].get("run_ctx"))
        self.tiles = {}
        try:
            for tile in entry_eligibility.analysis_gate_tiles(d, self.run_ctx.get("trend_state")):
                if isinstance(tile, dict) and isinstance(tile.get("label"), str):
                    self.tiles[tile["label"]] = tile
        except Exception:
            self.tiles = {}

    def hold(self, names):
        return next((h for h in self.holds if h.get("check") in names), None)

    def unchecked(self, name):
        return next((u for u in self.unchecked_notes if u.get("check") == name), None)

    def passed(self, name):
        return next((p for p in self.passed_notes if p.get("check") == name), None)

    def tile_pass(self, label, default) -> str:
        tile = self.tiles.get(label)
        if isinstance(tile, dict) and tile.get("state") is True:
            return _txt(tile.get("detail"), default)
        return default


def _r_stale(c, e):
    h = e.hold(("stale",))
    if h:
        return _hold_row("stale", h)
    u = e.unchecked("stale")
    if u:
        return _row("stale", "unread", _txt(u.get("why"), "the data-freshness check couldn't run"))
    return _row("stale", "pass", e.tile_pass("Data fresh", "Data is current"))


def _r_tone(c, e):
    h = e.hold(("tone", tone_freshness.CHECK_UNREAD))
    if h:
        return _hold_row("tone", h)
    return _row("tone", "pass", e.tile_pass("Market tone", "The market-tone check holds nothing"))


def _r_macro(c, e):
    h = e.hold(("macro", "macro_unknown_sector", macro_read.CHECK_UNREAD))
    if h:
        return _hold_row("macro", h)
    return _row("macro", "pass", e.tile_pass("Macro", "No imminent macro event"))


def _r_news(c, e):
    h = e.hold(("news",))
    if h:
        return _hold_row("news", h)
    p = e.passed("news")
    if p:
        return _row("news", "pass", e.tile_pass("News", _txt(p.get("detail"), "No negative news")))
    u = e.unchecked("news")
    if u:
        return _row("news", "unread", _txt(u.get("why"), "the news check didn't run"))
    return _row("news", "unread", "no news result was recorded")


def _r_earnings(c, e):
    h = e.hold(("earnings", buy_check_state.CHECK_EARNINGS_UNKNOWN))
    if h:
        return _hold_row("earnings", h)
    p = e.passed("earnings")
    if p:
        return _row("earnings", "pass", _txt(p.get("detail"), "the earnings check cleared"))
    if c["basis"] == "etf" or c["bundle"].get("asset_type") == ASSET_TYPE_ETF:
        return _row("earnings", "not_run", f"not run: {c['T']} is a fund and has no earnings report")
    try:
        line = buy_call_relay.earnings_line(c["bundle"], c["today"], decision=c["decision"],
                                            held=False)
    except Exception:
        line = None
    return _row("earnings", "unread",
                _txt(line.get("text") if isinstance(line, dict) else None,
                     "no earnings result was recorded"))


def _r_journal(c, e):
    h = e.hold((journal_read.CHECK_UNREAD,))
    if h:
        return _hold_row("journal", h)
    if e.run_ctx.get("trades_read") is True:
        return _row("journal", "pass", "Your trade journal was read.")
    return _row("journal", "not_run", "not run: the trade journal wasn't read for this check")


def _r_trend(c, e):
    h = e.hold((trend_hold.CHECK_TREND, trend_hold.CHECK_UNREAD))
    if h:
        return _hold_row("trend", h)
    status = trend_hold.status(e.run_ctx.get("trend_state"))
    if status is None:
        return _row("trend", "not_wired", "—")
    if status == trend_hold.STATE_CLEAR:
        return _row("trend", "pass", e.tile_pass("Market trend", "The S&P 500 trend holds nothing"))
    return _row("trend", "unread", "the trend check's result wasn't recorded")


def _r_stretch(c, e):
    h = e.hold((entry_stretch.CHECK_STRETCH, entry_stretch.CHECK_UNREAD))
    if h:
        return _hold_row("stretch", h)
    p = e.passed(entry_stretch.CHECK_STRETCH)
    if p:
        detail = _txt(p.get("detail"), "the price-stretch check cleared")
        if p.get("lane") is True:
            return _row("stretch", "lane", detail)
        return _row("stretch", "pass", detail)
    return _row("stretch", "not_wired", "—")


def _r_deterioration(c, e):
    if _const.ENTRY_DETERIORATION_HOLD_TIER is None:
        # the hold is retired: no check ran, so never the "wasn't recorded" unread fallback
        return _row("deterioration", "not_wired", "—")
    h = e.hold((own_chart_hold.CHECK_HOLD, own_chart_hold.CHECK_UNREAD))
    if h:
        return _hold_row("deterioration", h)
    p = e.passed(own_chart_hold.CHECK_HOLD)
    if p:
        if p.get("young") is True:
            return _row("deterioration", "not_run",
                        f"not run: {c['T']} has too few sessions to read its own chart")
        return _row("deterioration", "pass", _txt(p.get("detail"), "its own chart is above the EXIT line"))
    return _row("deterioration", "unread", "the own-chart check's result wasn't recorded")


def _r_price_dispute(c, e):
    d = c["decision"]
    h = e.hold((price_dispute_hold.CHECK_PRICE_DISPUTE,))
    if h:
        return _hold_row("price_dispute", h)
    if d.get("grow_lane") is True:
        return _row("price_dispute", "lane", _LANE_TEXT)
    u = e.unchecked(price_dispute_hold.CHECK_PRICE_UNCHECKED)
    if u:
        return _row("price_dispute", "unread", _txt(u.get("why"), "couldn't be checked"))
    pc = c["price_check"]
    if isinstance(pc, dict):
        state = pc.get("state")
        if state == price_dispute_hold.AGREE:
            return _row("price_dispute", "pass", "The two price sources agree.")
        if state == price_dispute_hold.DISPUTED:
            return _row("price_dispute", "hold", f"{c['T']}'s two price sources disagree",
                        f"{c['T']}'s two price sources agree again")
        return _row("price_dispute", "unread", "couldn't be checked")
    return _row("price_dispute", "not_wired", "—")


def _is_fund_row(c) -> bool:
    return c["basis"] == "etf" or c["bundle"].get("asset_type") == ASSET_TYPE_ETF


def _is_up_day_hold(h) -> bool:
    """A fund hold that `check_fund_up_day` produced (its own check, or an abstention it raised
    for an undatable market read / a crash: `origin`), as `entry_eligibility._fund_tiles` reads it."""
    return (h.get("check") == fund_buy_bar.CHECK_FUND_UP_DAY
            or h.get("origin") == fund_buy_bar.CHECK_FUND_UP_DAY)


def _r_fund_bar(c, e):
    h = next((h for h in e.holds
              if h.get("check") in (fund_buy_bar.CHECK_FUND_BAR, fund_buy_bar.CHECK_FUND_BAR_UNREAD)
              and not _is_up_day_hold(h)), None)
    if h:
        return _hold_row("fund_bar", h)
    p = e.passed(fund_buy_bar.CHECK_FUND_BAR)
    if p:
        return _row("fund_bar", "pass", _txt(p.get("detail"), "the fund bar is cleared"))
    if not _is_fund_row(c):
        return _row("fund_bar", "not_run", f"not run: {c['T']} is not a fund")
    return _row("fund_bar", "unread", "the fund bar's result wasn't recorded")


def _r_fund_up_day(c, e):
    h = next((h for h in e.holds if _is_up_day_hold(h)), None)
    if h:
        return _hold_row("fund_up_day", h)
    p = e.passed(fund_buy_bar.CHECK_FUND_UP_DAY)
    if p:
        return _row("fund_up_day", "pass", _txt(p.get("detail"), "the fund up-day rule is cleared"))
    if not _is_fund_row(c):
        return _row("fund_up_day", "not_run", f"not run: {c['T']} is not a fund")
    if e.hold(("tone", tone_freshness.CHECK_UNREAD)):
        return _row("fund_up_day", "not_run", "not run: the market tone row above holds the name")
    return _row("fund_up_day", "not_run", "not run: outside the session")


_ENTRY_ROWS = {
    "stale": _r_stale, "fund_bar": _r_fund_bar, "tone": _r_tone, "fund_up_day": _r_fund_up_day,
    "macro": _r_macro, "news": _r_news,
    "earnings": _r_earnings, "journal": _r_journal, "trend": _r_trend, "stretch": _r_stretch,
    "deterioration": _r_deterioration, "price_dispute": _r_price_dispute,
}


def _r_holdings(c, e):
    d = c["decision"]
    if (c["book"].get("holdings_state") in ("ready", "flat") and d.get("holdings_unknown") is not True
            and d.get("unpriced") is not True):
        return _row("holdings", "pass", f"Your holdings were read; you don't hold {c['T']}.")
    return _row("holdings", "unread", "your holdings couldn't be read")


def _r_sold(c, e):
    h = e.hold((journal_read.CHECK_SOLD_TODAY,))
    if h:
        return _hold_row("sold", h)
    sold = c["run"].get("sold")
    if isinstance(sold, (set, frozenset)) and c["t"] not in {str(x).strip().upper() for x in sold}:
        return _row("sold", "pass", f"You haven't sold {c['T']} today.")
    return _row("sold", "unread", f"whether you sold {c['T']} today couldn't be read")


def _r_fit(c, e):
    d = c["decision"]
    if c["book"].get("holdings_state") not in ("ready", "flat"):
        return _row("fit", "not_run", "not run: your holdings couldn't be read")
    # a group step that raised stamps the shared "couldn't run" hold and `group_decision` None: that
    # hold belongs to the group row, the fit step before it had cleared
    group_failed = "group_decision" in d and d["group_decision"] is None
    fits = [h for h in e.holds if isinstance(h.get("check"), str) and h["check"].startswith("fit_")
            and not (h["check"] == analysis_fit_hold.CHECK_FIT_FAILED and group_failed)]
    if fits:
        return _hold_row("fit", fits[0])
    legs = ("The beta fit check holds nothing" if c["basis"] == "etf"
            else "The sector cap and beta fit checks hold nothing")
    return _row("fit", "pass", f"{legs} for {c['T']}.")


def _r_rr(c, e):
    d = c["decision"]
    h = e.hold((entry_rr_hold.CHECK_RR, entry_rr_hold.CHECK_RR_UNREAD, entry_rr_hold.CHECK_RR_FAILED))
    if h:
        return _hold_row("rr", h)
    if "rr_in_lane" not in d:
        return _row("rr", "not_run", "not run: the entry R:R check didn't run for this decision")
    lane = d["rr_in_lane"]
    if lane is True:
        return _row("rr", "lane", _LANE_TEXT)
    text = f"The entry R:R clears the {RR_ENTRY_MIN:g}:1 bar."
    if lane is None:
        text += " (Grow Today's lane couldn't be read, so the bar applied.)"
    return _row("rr", "pass", text)


# ── the group row (one formatter, used by §3 and §6) ──
def _linked_pairs(g) -> list:
    out = []
    for it in _list(g.get("linked_to")):
        if isinstance(it, (list, tuple)) and len(it) >= 2 and isinstance(it[0], str):
            out.append((it[0], finite_or_none(it[1])))
        elif isinstance(it, str):
            out.append((it, None))
    return out


def _p7(g, t) -> str:
    """The linked holdings with their correlation and the group's weight, for a CLEAR group decision
    (the `group_cap_surfaces.decide_for` dict): no second correlation calculation."""
    pairs = _linked_pairs(g)
    unmeasured = [str(u) for u in _list(g.get("unmeasured"))]
    lo, hi = finite_or_none(g.get("lo")), finite_or_none(g.get("hi"))
    thr = f"{CORR_HIGH_PAIRS_THRESHOLD:g}"
    if pairs:
        who = ", ".join(f"{n} ({v:.2f})" if v is not None else n for n, v in pairs)
        s = f"{t} moves with {who}; "
        s += (f"that group is {lo:.1f}% of your book, under the {GROUP_CEILING:g}% group cap."
              if lo is not None else "that group's weight in your book couldn't be read.")
    elif unmeasured:
        s = f"No measured holding moves with {t} at or above {thr}."
    else:
        s = f"No holding moves with {t} at or above {thr}."
    if unmeasured:
        s += f" {', '.join(unmeasured)} couldn't be measured against {t}"
        s += (f"; counting them in, the group would still be {hi:.1f}% of your book, under the cap."
              if hi is not None else ".")
    return s


def _group_row(c) -> tuple:
    """``(state, reading, clears_when)`` for the correlated-group row."""
    why = _no_eval_why(c)
    if why is not None:
        return ("not_run", f"not run: {why}", None)
    d, t = c["decision"], c["T"]
    if "group_decision" in d:
        g = d["group_decision"]
        if not isinstance(g, dict):
            return ("unread", "the group check didn't complete", None)
        if g.get("decision") == group_cap.CLEAR:
            return ("pass", _p7(g, t), None)
        return ("hold", _txt(group_cap_surfaces.clause(g), "the group check didn't complete"),
                _txt(g.get("clears_when")))
    hold = d.get("hold")
    if (entry_eligibility.analysis_needs_check(c["basis"], c["label"], False)
            and d.get("offer_size") is not True and isinstance(hold, dict)):
        # an earlier check holds the name and the group step left no decision: `note_group` runs on
        # every page that wires the group read (GroupCapUnnamedBehindHold), so this is either Grow
        # Today's own lane name (it ran the cap on its own list) or a decision built without the read
        if d.get("group_in_lane") is True:
            return ("lane", _LANE_TEXT, None)
        return ("unread", "the group check didn't run behind today's hold", None)
    return ("not_wired", "—", None)


def _r_group(c, e):
    state, reading, clears = _group_row(c)
    return _row("group", state, reading, clears)


# ── Home's figures as dated facts ──
def _budget_cache(c) -> "dict | None":
    b = c["book"].get("budget")
    return b if isinstance(b, dict) else None


def _budget_day_ok(c) -> bool:
    """True only when the budget cache was built for today's ET day (an absent day is not built),
    the same test ``buy_decision._budget_gate`` applies: a budget from another day never prints
    as "left today"."""
    b = _budget_cache(c)
    today = c["today"]
    if b is None or today is None:
        return False
    day = today.date() if isinstance(today, datetime) else today
    return b.get("day") == day.isoformat()


def _home_figure(c, kind) -> "str | None":
    b = _budget_cache(c)
    if b is None:
        return None
    built = _built(_stamp(b.get("computed_at"), c["today"]))
    if kind == "budget":
        if not _budget_day_ok(c):
            return None
        left = finite_or_none(b.get("left"))
        if left is None:
            return None
        return (f"${left:,.0f} left today (🏠 Home, {built})" if left > 0
                else f"no new-position budget left today (🏠 Home, {built})")
    x = finite_or_none(b.get("leverage"))
    return None if x is None else f"{x:.2f}× (🏠 Home, {built})"


def _r_figure(c, e, key):
    by = c["by"]
    # The budget's dollar figure is the owner's money: it's stated once, in the book section's
    # money-flagged "Today's budget" row (masked under Hide values), never in this check row.
    fig = _home_figure(c, key) if key != "budget" else None
    if by == "buy":
        base = ("Today's new-position budget leaves room." if key == "budget"
                else "The leverage limit leaves room.")
        return _row(key, "pass", f"{base} {fig}" if fig else base)
    head = ("An earlier check holds the name." if by == "entry_hold"
            else "The size row below states today's call.")
    return _row(key, "not_reached", f"{head} For reference: {fig}" if fig else head)


def _r_size(c, e):
    by, view = c["by"], c["view"]
    title = _txt(view.get("title"), "no call was recorded") if view is not None else "no call"
    if by == "buy":
        return _row("size", "pass", title)
    if by == "size":
        return _row("size", "hold" if view.get("tone") == "amber" else "unread", title)
    if by == "session":
        return _row("size", "unread" if view.get("badge") == "No decision" else "hold", title)
    return _row("size", "not_reached", "An earlier check holds the name.")


_LATER_ROWS = {
    "holdings": _r_holdings, "sold": _r_sold, "fit": _r_fit, "rr": _r_rr, "group": _r_group,
    "budget": lambda c, e: _r_figure(c, e, "budget"),
    "leverage": lambda c, e: _r_figure(c, e, "leverage"),
    "size": _r_size,
}


def _checks(c) -> dict:
    keys = _entry_keys() + list(_LATER_KEYS)
    why = _no_eval_why(c)
    if why is not None:
        rows = [_row(k, "not_run", f"not run: {why}") for k in keys]
        view = c["view"]
        if c["held"] and c["by_ok"] and c["by"] in _HELD_ADD_BYS and view is not None:
            # the held name's size row reads Grow Today's add call (the view's own line)
            rows[-1] = _row("size", "lane", _txt(view.get("title"), "no add call was recorded"))
        return {"state": "ok", "why": None, "rows": rows}
    e = _Evidence(c)
    rows = []
    for k in keys:
        fn = _ENTRY_ROWS[k] if k in _ENTRY_ROWS else _LATER_ROWS.get(k)
        if fn is None:
            _log.warning("research_report: no row reader for check %r", k)
            rows.append(_row(k, "not_wired", "this check isn't in the report yet"))
            continue
        try:
            rows.append(fn(c, e))
        except Exception:
            _log.warning("research_report: the %s row failed", k, exc_info=True)
            rows.append(_row(k, "unread", "this row couldn't be built"))
    return {"state": "ok", "why": None, "rows": rows}


# ───────────────────────────── §4 change ─────────────────────────────
_NA_CHANGE_WHY = {
    "crash": "the buy check couldn't run", "withheld": "the verdict is withheld",
    "holdings_unknown": "your holdings couldn't be read",
    "entry_crashed": "the entry check couldn't run", "no_decision": "the buy check gave no reading",
}


def home_inputs(*, memo, port_df, held_data, ticker, read_row) -> dict:
    """What a HELD name's change lines read from 🏠 Home, one reading for the report and 📈 Analysis.

    Always the keys ``home_row`` (the name's row of Home's enriched book as a dict, only on frame
    "ok"), ``home_built_at`` (Home's build clock, ``memo["built_at_iso"]``), ``in_earnings_window``
    (Act Today's own full-exit window test, read at that build clock from Home's held bundles;
    None = unread) and ``frame``. ``read_row`` is ``stale_withhold.analysis_read``'s row for the
    name; the frame reads its ``state`` and ``book["touched"]`` (never ``frame_shares_ok``, which is
    also True after a post-trade refresh and so would call a name Home never scored current):
    "ok" = Home's check is today's and the book is the one it checked (CURRENT), or a later trade
    didn't touch this name; "traded" = a trade since Home's build touched this name, or which names
    it touched couldn't be read; "unread" = Home's check isn't today's or couldn't run. Pure: no
    clock, no I/O. Never raises (any failure reads all None, frame "unread")."""
    out = {"home_row": None, "home_built_at": None, "in_earnings_window": None, "frame": "unread"}
    try:
        t = ticker.strip().upper() if isinstance(ticker, str) else ""
        if isinstance(read_row, dict):
            state = read_row.get("state")
            if state == stale_withhold.CURRENT:
                out["frame"] = "ok"
            elif state == stale_withhold.CHANGED:
                book = read_row.get("book")
                touched = book.get("touched") if isinstance(book, dict) else None
                names = ({str(x).strip().upper() for x in touched}
                         if isinstance(touched, (set, frozenset, list, tuple)) else None)
                out["frame"] = "ok" if (names is not None and t and t not in names) else "traded"
        built = memo.get("built_at_iso") if isinstance(memo, dict) else None
        if isinstance(built, str) and built.strip():
            out["home_built_at"] = built
        if (out["frame"] == "ok" and t and isinstance(port_df, pd.DataFrame) and not port_df.empty
                and "Ticker" in port_df.columns):
            keys = port_df["Ticker"].astype(str).str.strip().str.upper()
            hit = port_df[keys == t]
            if not hit.empty:
                out["home_row"] = hit.iloc[0].to_dict()
        if out["home_built_at"] is not None and t and isinstance(held_data, dict):
            entry = held_data.get(t)
            if not isinstance(entry, dict) and isinstance(ticker, str):
                entry = held_data.get(ticker)
            if isinstance(entry, dict):
                try:
                    dt = datetime.fromisoformat(out["home_built_at"].strip().replace("Z", "+00:00"))
                    dt = (dt.astimezone(ET)
                          if dt.tzinfo is not None and dt.tzinfo.utcoffset(dt) is not None
                          else dt.replace(tzinfo=ET))
                    view = sell_signal_trim.read_view({t: entry}, dt.date(), dt)
                    out["in_earnings_window"] = sell_signal_trim.full_exit_window(
                        view.get(t) if isinstance(view, dict) else None)
                except Exception:
                    out["in_earnings_window"] = None   # an unparsable clock: the window is unread
        return out
    except Exception:
        return {"home_row": None, "home_built_at": None, "in_earnings_window": None,
                "frame": "unread"}


def change_lines(*, held, unpriced, ticker, bundle, basis, home, today) -> dict:
    """What would change the call, as sentences: the ONE code path the report's change section and
    📈 Analysis's "What would change the call?" expander both read.

    ``held`` True / False / None (None = holdings couldn't be read). A name you do NOT hold gets the
    Buy line only (``verdict_distance.buy_line``); a name you HOLD gets Grow Today's add line, Act
    Today's sell-signal trim line and, only when Act Today's own exit condition holds
    (``home["in_earnings_window"]`` True), the earnings-window exit line, all from 🏠 Home's row
    Score stamped with Home's build time. ``home`` is ``home_inputs``' dict. Returns
    ``{"state": "ok", "why": None, "lines": [...], "source": str | None}`` or a section shape
    (``unavailable`` / ``not_applicable``) with a ``why``. Never raises."""
    try:
        t = ticker.strip().upper() if isinstance(ticker, str) else ""
        tt = t if t else "this name"
        home = _dict(home)
        if held is None:
            return _not_applicable("your holdings couldn't be read, so no distance is shown")
        if held is True and unpriced:
            return _not_applicable(f"your {tt} holding couldn't be priced, so no distance is shown")
        # A trade after Home's build touched this name (or the touched set couldn't be read): Home's
        # held / not-held reading of it is itself out of date, so neither branch is measured.
        if home.get("frame") == "traded":
            return _unavailable(
                f"🏠 Home's figures for {tt} are from before your latest trade, so no distance "
                f"is shown")
        if held is True:
            if home.get("frame") == "unread":
                return _unavailable(f"🏠 Home hasn't checked {tt} for today's book, so no distance is shown")
            hr = home.get("home_row")
            score = finite_or_none(hr.get("Score")) if isinstance(hr, dict) else None
            win = home.get("in_earnings_window")
            hb = verdict_distance.held_boundaries(
                score, in_earnings_window=win if isinstance(win, bool) else None)
            lines = verdict_distance.held_lines(hb, t)
            if hb is None or not lines:
                return _unavailable(f"🏠 Home's score for {tt} couldn't be read, so no distance is shown")
            stamp = _stamp(home.get("home_built_at"), today)
            return {"state": "ok", "why": None, "lines": lines,
                    "source": f"Score {hb['score']:.1f} from 🏠 Home ({_built(stamp)})"}
        bb = verdict_distance.buy_boundary(bundle, basis)
        line = verdict_distance.buy_line(bb, t)
        if line is None:
            return _unavailable(f"{tt}'s score couldn't be read, so no distance is shown")
        return {"state": "ok", "why": None, "lines": [line], "source": None}
    except Exception:
        _log.warning("research_report: change_lines failed", exc_info=True)
        return _unavailable()


def _change(c) -> dict:
    by, t = c["by"], c["T"]
    if not c["by_ok"]:
        return _not_applicable("no decision")
    if by == "unpriced":
        return _not_applicable(f"your {t} holding couldn't be priced")
    if by in _NA_CHANGE_WHY:
        return _not_applicable(_NA_CHANGE_WHY[by])
    cl = change_lines(
        held=c["held"], unpriced=False, ticker=c["t"], bundle=c["bundle"], basis=c["basis"],
        home={"home_row": c["home_row"], "home_built_at": c["home_built_at"],
              "in_earnings_window": c["in_earnings_window"], "frame": "ok"},
        today=c["today"])
    if cl["state"] != "ok":
        return _unavailable(cl["why"])
    if c["held"]:
        return {"state": "ok", "why": None, "clears_when": None, "lines": cl["lines"],
                "source": cl["source"]}
    clears = None
    v = c["view"]
    banner = " ".join(x for x in (v.get("title"), v.get("body")) if isinstance(x, str))
    if "Clears when" not in banner:
        h = c["decision"].get("hold") if c["decision"] is not None else None
        clears = _txt(h.get("clears_when")) if isinstance(h, dict) else None
    return {"state": "ok", "why": None, "clears_when": clears, "lines": cl["lines"]}


# ───────────────────────────── §5 risk ─────────────────────────────
def _risk(c) -> dict:
    by, t = c["by"], c["T"]
    if not c["by_ok"] or by in _NO_DECISION_BYS:
        return _not_applicable("no decision, so no size and no dollar figure")
    if c["held"]:
        return _held_loss(c)
    if by == "buy":
        price, stop = finite_or_none(c["bundle"].get("current_price")), finite_or_none(
            c["bundle"].get("stop"))
        if price is None or stop is None or stop <= 0 or stop >= price:
            return _unavailable("the stop couldn't be read")
        pct = (price - stop) / price * 100
        return {"state": "ok", "why": None, "stop": stop, "pct_below": pct,
                "line": f"The stop the app would use: ${stop:,.2f}, {pct:.1f}% below the price.",
                "next": f"▶ Analyze {t} for the share count and the dollar loss at the stop.",
                "money": False}
    if by == "not_a_buy":
        return _not_applicable("not a buy, so no size and no dollar figure")
    return _not_applicable("no size today, so no dollar figure")


def _held_loss(c) -> dict:
    t, hr = c["T"], c["home_row"]
    if c["vi"].get("stop_breached") is True:
        return _not_applicable("the held stop is breached, so there is no dollar loss at the stop")
    if hr is None:
        return _not_applicable(f"🏠 Home's row for {t} couldn't be read")
    stop = finite_or_none(hr.get("Stop"))
    if stop is None or stop <= 0:
        return _not_applicable(f"there is no held stop for {t}")
    if finite_or_none(hr.get("Gap to Stop (%)")) is None:
        return _not_applicable(f"🏠 Home's gap to the stop for {t} couldn't be read")
    # "Shares" is int-truncated (the Today's-P&L baseline); the loss is on the exact count
    shares, price = trim_sizing.exact_shares(hr), finite_or_none(hr.get("Price"))
    if price is None or shares <= 0 or price <= 0:
        return _not_applicable(f"🏠 Home's shares or price for {t} couldn't be read")
    if price <= stop:
        return _not_applicable("the held stop is at or above the price")
    loss = shares * (price - stop)
    return {"state": "ok", "why": None, "shares": shares, "loss": loss,
            "line": (f"Dollar loss at your held stop: {trim_sizing.fmt_shares(shares)} shares × "
                     f"${price - stop:,.2f} = ${loss:,.0f}"), "money": True}


# ───────────────────────────── §6 book ─────────────────────────────
def _book_rows(c) -> list:
    t, today = c["T"], c["today"]
    d, bk = c["decision"], c["book"]
    home = _built(_stamp(c["home_built_at"], today))
    # sector weight (what the sector-cap check read)
    sctx = _dict(d.get("sctx")) if d is not None else {}
    w = finite_or_none(sctx.get("weight_pct"))
    sector = _txt(sctx.get("sector"))
    if c["basis"] == "etf":
        sec = ("ok", f"{t} is a fund: no sector weight applies.")
    elif sctx.get("classified") is True and sector and w is not None:
        sec = ("ok", f"{sector} is {w:.1f}% of your book (🏠 Home, {home}).")
    else:
        sec = ("unread", f"{t}'s sector weight couldn't be read.")
    beta = buy_check_state.beta_or_none(_dict(bk.get("beta_fit")).get("portfolio_beta"))
    bet = (("ok", f"Your book's beta is {beta:.2f} (🏠 Home's risk read).") if beta is not None
           else ("unread", "the book beta couldn't be read"))
    lev, bud = _home_figure(c, "leverage"), _home_figure(c, "budget")
    levr = (("ok", f"Account leverage is {lev}.") if lev
            else ("unread", "the account leverage couldn't be read"))
    budr = (("ok", f"Today's new-position budget: {bud}.") if bud
            else ("unread", buy_decision._BUDGET_NOT_BUILT)
            if _budget_cache(c) is not None and not _budget_day_ok(c)
            else ("unread", "today's new-position budget couldn't be read"))
    gs, gt, _ = _group_row(c)
    return [
        {"key": "sector", "label": "Sector weight", "state": sec[0], "text": sec[1], "money": False},
        {"key": "beta", "label": "Book beta", "state": bet[0], "text": bet[1], "money": False},
        {"key": "leverage", "label": "Account leverage", "state": levr[0], "text": levr[1],
         "money": False},
        {"key": "budget", "label": "Today's budget", "state": budr[0], "text": budr[1], "money": True},
        {"key": "group", "label": "Correlated holdings", "state": gs, "text": gt, "money": False},
    ]


def _book(c) -> dict:
    return {"state": "ok", "why": None, "rows": _book_rows(c)}


# ───────────────────────────── §7 next step ─────────────────────────────
def _step(text, button=None, why=None) -> dict:
    return {"state": "ok", "why": why, "text": text, "button": button}


def _scan_day(c) -> "tuple | None":
    """``("today", None)`` / ``("day", "Mon Dec 28")`` for the next 9:45 scan, or None (clock unreadable).
    Before the open, or in the session before the slot, the next scan is today's; after the slot, after
    the close and on a weekend or holiday it is the next session's."""
    ph = session_phase.phase(c["now_et"])
    name, nxt = ph.get("phase"), ph.get("next_session")
    if name == session_phase.PRE_OPEN:
        return ("today", None)
    if name == session_phase.OPEN and not _after_slot(c):
        return ("today", None)
    if name in (session_phase.OPEN, session_phase.AFTER_CLOSE, session_phase.CLOSED_DAY):
        return ("day", session_labels.day_label(nxt)) if isinstance(nxt, date) else ("none", None)
    return None


def _after_slot(c) -> bool:
    now = c["now_et"]
    if not isinstance(now, datetime) or now.tzinfo is None or now.tzinfo.utcoffset(now) is None:
        return False
    return now.astimezone(ET).time() >= scan_freshness._SCAN_SLOT_ET


def _in_session_after_scan(c) -> bool:
    """The session is open and the 9:45 scan has already run today (a trading day by the phase)."""
    ph = session_phase.phase(c["now_et"])
    return ph.get("phase") == session_phase.OPEN and _after_slot(c)


def _scan_ref(c) -> str:
    slot, day = _slot_text(), _scan_day(c)
    if day is None or day[0] == "none":
        return f"the next session {slot} scan"
    return f"today's {slot} scan" if day[0] == "today" else f"the {day[1]} {slot} scan"


def _before_clause(c) -> str:
    slot, day = _slot_text(), _scan_day(c)
    if day is None or day[0] == "none":
        return f"before the {slot} scan on the next session"
    return f"before today's {slot} scan" if day[0] == "today" else f"before the {slot} scan on {day[1]}"


def _watchlist_step(c, *, clears_when=None, before=False) -> dict:
    t, slot = c["T"], _slot_text()
    members = c["watchlist_members"]
    member = members is not None and c["t"] in members
    if member:
        head = f"{t} is on your 📋 Watchlist."
    elif before:
        head = f"Add {t} to your 📋 Watchlist {_before_clause(c)}."
    else:
        head = f"Add {t} to your 📋 Watchlist."
    parts = [
        head,
        (f"The {slot} scan checks every Watchlist name each trading day against the same entry checks "
         f"listed above (a Buy score, reward : risk of at least {RR_ENTRY_MIN:g}:1, the market, news, "
         "earnings, price-stretch, price cross-check and portfolio-fit checks). "
         f"On a day that scan reads {t} Ready to Enter, 🏠 Home's 📋 From your Watchlist block states "
         f"the call and its size, or why it has none, and the morning email names {t} on the first "
         f"morning it turns Ready. If the scan also picks {t}, it is named as a pick instead. If a "
         "Watchlist check can't be read that morning, the email or a failure notice says so."),
    ]
    if not member and _in_session_after_scan(c):
        parts.append(f"Added now, {t} gets no size anywhere today if it reads Ready to Enter: "
                     f"📋 Watchlist names are sized from the {slot} scan.")
    clears = _txt(clears_when)
    if clears:
        parts.append(f"Today's hold clears when: {clears.rstrip('.')}.")
    return _step(" ".join(parts), None if member else "watchlist")


def _fund_text(c) -> str:
    t, funds = c["T"], c["etf_fund_list"]
    s = "No Watchlist step: the 📋 Watchlist doesn't decide funds yet."
    if funds is not None:
        s += (f" {t} is on Grow Today's fund list; Grow Today checks it each up-day morning."
              if c["t"] in funds else
              f" Nothing re-checks {t} on its own; Research a Stock decides it again when you open it.")
    return s


def _is_fund(c) -> bool:
    return c["basis"] == "etf"


def _watchlist_or_fund(c, *, clears_when=None) -> dict:
    return _step(_fund_text(c)) if _is_fund(c) else _watchlist_step(c, clears_when=clears_when)


def _session_step(c) -> dict:
    """A not-held name outside the session (owner N4)."""
    v = c["view"]
    line = _txt(v.get("title"), "No decision")
    if v.get("badge") == "No decision" or _scan_day(c) is None:
        return _step(_RELOAD)
    cands = c["candidate_tickers"]
    if cands is not None and c["t"] in cands:
        return _step(line)
    if _is_fund(c):
        return _step(f"{line} {_fund_text(c)}")
    members = c["watchlist_members"]
    if members is not None and c["t"] in members:
        return _step(f"{c['T']} is on your 📋 Watchlist; {_scan_ref(c)} checks it.")
    w = _watchlist_step(c, before=True)
    return _step(f"{line} {w['text']}", w["button"])


def _next_step(c) -> dict:
    by, t, held = c["by"], c["T"], c["held"]
    if not c["by_ok"]:
        return _step(_RELOAD, why="the call type wasn't recognised")
    if by in ("crash", "entry_crashed", "withheld", "no_decision"):
        return _step(_RELOAD)
    if by == "holdings_unknown":
        return _step(_RELOAD_HOME)
    if by == "unpriced":
        return _step(f"No step until 🏠 Home can price your {t} holding: reload Home.")
    if by == "stale":
        return _step("Refresh from 🏠 Home." if c["vi"].get("refresh") is True else _RELOAD)
    if by == "act_sell":
        return _step(f"Act Today on 🏠 Home has {t}'s sell.")
    if by == "reduce":
        # the view's own words (buy_decision "Reduce/Exit"): a reduce covers trims and watch-the-close
        # stops, so this line never says "exit" on its own
        return _step(f"Act Today on 🏠 Home has {t}'s Reduce/Exit call.")
    if by == "stop_breached":
        # Home's Brief may not list the breach, so no pointer to an Act Today card
        return _step(f"{t}'s held stop is breached: exit per Act Today's stop rule on 🏠 Home.")
    if by in ("trend", "budget", "add_call"):
        return _step(f"{t}'s add is Grow Today's call on 🏠 Home.")
    if by == "session":
        if held:
            return _step(_txt(c["view"].get("title"), _RELOAD))
        return _session_step(c)
    if by == "not_a_buy":
        label = c["label"]
        if label in _SELL_LABELS:
            return _step(f"No step: the app doesn't buy on a {label}.")
        if label == "Hold":
            return _watchlist_or_fund(c)
        return _step(_RELOAD)
    if by == "size":
        if c["view"].get("tone") == "amber":
            return _watchlist_or_fund(c)
        return _step(f"No step until the size check can run. {_txt(c['view'].get('title'), '')}".strip())
    if by == "buy":
        return _step(f"▶ Analyze {t} for the share count and the dollar loss at the stop.", "analyze")
    if by == "entry_hold":
        hold = _dict(c["decision"].get("hold")) if c["decision"] is not None else {}
        return _watchlist_or_fund(c, clears_when=hold.get("clears_when"))
    return _step(_RELOAD, why="the call type wasn't recognised")


# ───────────────────────────── the public builder ─────────────────────────────
def build_core(rl, *, ticker, bundle, now_et, today, price_check=None, watchlist_members=None,
               etf_fund_list=None, candidate_tickers=None,
               home_row=None, home_built_at=None, in_earnings_window=None) -> dict:
    """The report's decision core: ``{"ticker", "header", "decision", "checks", "change", "risk",
    "book", "next_step"}``, every section ``{"state", "why", ...}``. Relays ``rl``'s decision
    (``_relay_buy_view``'s dict) and decides nothing. Never raises: a section that fails is
    "unavailable" (logged); a missing or unknown ``rl["view"]["by"]`` fails every section closed
    (the decision relayed as is, every check "not run: no decision", the reload step) and logs.

    ``watchlist_members`` / ``etf_fund_list`` / ``candidate_tickers`` are frozensets of upper-case
    tickers on a known-good read, else None (unread). The group row reads the decision's own
    ``group_decision`` (``analysis_fit_hold.apply_group`` / ``note_group``). ``home_row`` is
    🏠 Home's port_df row for a HELD name as a dict, ``home_built_at`` Home's build time. ``in_earnings_window`` is passed
    straight to ``verdict_distance.held_boundaries``: True means Act Today's own full-exit
    condition (the name is in the earnings window and not in the MAYBE report state, from the same
    ``sell_signal_trim.read_view`` entry Act Today reads) and gives the exit line; False / None
    (unread) gives no exit line."""
    t = ticker.strip().upper() if isinstance(ticker, str) else ""
    try:
        c = _context(rl, ticker, bundle, now_et, today, price_check, watchlist_members,
                     etf_fund_list, candidate_tickers, home_row, home_built_at,
                     in_earnings_window)
        if not c["by_ok"]:
            _log.warning("research_report: unknown or missing view `by` %r for %s", c["by"], t)
    except Exception:
        _log.warning("research_report: the context couldn't be built", exc_info=True)
        return {"ticker": t, **{s: _unavailable() for s in SECTIONS}}
    return {
        "ticker": t,
        "header": _guard("header", _header, c),
        "decision": _guard("decision", _decision, c),
        "checks": _guard("checks", _checks, c),
        "change": _guard("change", _change, c),
        "risk": _guard("risk", _risk, c),
        "book": _guard("book", _book, c),
        "next_step": _guard("next_step", _next_step, c),
    }


# ═════════════════════════════ the evidence sections (C1-b2a) ═════════════════════════════
# `build_evidence` relays facts under the decision: your position, what the score is made of, the
# price levels, the exit plan after a buy, the news the sentiment part scored, the company figures
# and the Street's figures. It carries no verdict of its own, no scenario card and no rating word.
# The word "today" is never written here: every date is a day label.
_EXIT_NO_DECISION = "no decision"
_EXIT_NO_BUY = "No exit plan: the decision above makes no buy."
_EXIT_HELD_SELL = {
    "act_sell": "Act Today on 🏠 Home has {t}'s sell; no exit plan is shown beside it.",
    "reduce": "Act Today on 🏠 Home has {t}'s Reduce/Exit call; no exit plan is shown beside it.",
    "stop_breached": ("{t}'s held stop is breached: exit per Act Today's stop rule on 🏠 Home; "
                      "no exit plan is shown beside it."),
}
_RULE_HIGHEST = ("The automatic stop is the highest of the entry stop, the trailing stop and the "
                 "floor reached.")
_RULE_AFTER_ADD = ("After an add, the floors are worked from the new average cost and the highest "
                   "close is counted from the add.")
_RULE_NOT_HELD = ("Worked from the price above; after a fill the ladder is worked from your "
                  "average cost.")
_FLOOR_UNREAD = "Which floor applies couldn't be read."
_THESIS_LINE = ("When you log the buy in 📒 Trade Journal, ✨ Draft thesis can draft a thesis for "
                "you to edit; a saved thesis is reviewed weekly.")
_BASE_SOURCE_WORDS = {
    "analyst": "the analyst target used in scoring",
    "resistance": "the nearest resistance level",
    "momentum": "the 3-month momentum projection",
    "flat": "a flat placeholder",
}
_BUY_DAY_NOTE = "No completed close since the buy yet: the automatic stop is the entry stop."
_NOT_REPORTED = "not reported"


def _fmt_money(x) -> str:
    return f"${x:,.2f}"


def _signed_money(x) -> str:
    return f"{'+' if x >= 0 else '-'}${abs(x):,.2f}"


def _plural(n, word) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _iso_day(v) -> "date | None":
    """A date from a date / datetime / ISO text (a plain date or a full timestamp), else None."""
    try:
        if isinstance(v, datetime):
            return v.date()
        if isinstance(v, date):
            return v
        if isinstance(v, str) and v.strip():
            s = v.strip()
            try:
                return date.fromisoformat(s)
            except ValueError:
                return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except Exception:
        return None
    return None


def _long_day(d) -> str:
    return f"{d.strftime('%b')} {d.day}, {d.year}"


def _sentence(note) -> "str | None":
    """A reader's note as one sentence: first letter capitalised, a full stop at the end."""
    s = _txt(note)
    if s is None:
        return None
    s = s[0].upper() + s[1:]
    return s if s.endswith(".") else s + "."


# ── position ──
def _prow(key, label, text, money=False) -> dict:
    return {"key": key, "label": label, "state": "ok" if text else "unread",
            "text": text if text else "couldn't be read", "money": money}


def _position(c) -> dict:
    t, by = c["T"], c["by"]
    if c["decision"] is None:
        return _unavailable(f"whether you hold {t} couldn't be read")
    if c["by_ok"] and by in ("crash", "no_decision"):
        return _not_applicable("no decision")
    if by == "holdings_unknown":
        return _unavailable("your holdings couldn't be read")
    if by == "unpriced":
        return _unavailable(f"your {t} holding couldn't be priced")
    if not c["held"]:
        return _not_applicable(f"you don't hold {t}")
    hr = c["home_row"]
    if hr is None:
        return _unavailable(f"🏠 Home's row for {t} couldn't be read")
    shares = trim_sizing.exact_shares(hr)
    avg, price = finite_or_none(hr.get("Avg Cost")), finite_or_none(hr.get("Price"))
    value, pnl = finite_or_none(hr.get("Market Value")), finite_or_none(hr.get("P&L ($)"))
    pct = finite_or_none(hr.get("P&L (%)"))
    stop, gap = finite_or_none(hr.get("Stop")), finite_or_none(hr.get("Gap to Stop (%)"))
    noun = stop_breach_text.stop_noun(hr.get("Stop Type"))
    if c["vi"].get("stop_breached") is True:
        stop_text = (f"Your {noun} {_fmt_money(stop)} is breached." if stop is not None and stop > 0
                     else f"Your {noun} is breached.")
    elif stop is None or stop <= 0:
        stop_text = f"There is no held stop for {t}."
    elif gap is None:
        stop_text = f"Your {noun} is {_fmt_money(stop)}."
    elif gap > 0:
        stop_text = f"Your {noun} is {_fmt_money(stop)}, {gap:.1f}% below the price."
    else:
        stop_text = f"Your {noun} is {_fmt_money(stop)}, at or above the price."
    rows = [
        _prow("shares", "Shares", trim_sizing.fmt_shares(shares) if shares > 0 else None, True),
        _prow("avg_cost", "Average cost", _fmt_money(avg) if avg is not None else None, True),
        _prow("value", "Value",
              (f"{_fmt_money(value)} at 🏠 Home's price {_fmt_money(price)}"
               if value is not None and price is not None else None), True),
        _prow("pnl", "Profit / loss", _signed_money(pnl) if pnl is not None else None, True),
        _prow("pnl_pct", "Return on cost", f"{pct:+.1f}%" if pct is not None else None),
        _prow("stop", "Stop", stop_text),
        _open_since_row(c),
    ]
    return {"state": "ok", "why": None, "title": "Your position", "shares": shares, "rows": rows,
            "source": f"🏠 Home's figures, {_built(_stamp(c['home_built_at'], c['today']))}"}


# ── score parts ──
_HALF_NOTE = "A line at exactly half its points sits in neither column."


def _pillar(key, label, state, *, why=None, score=None, weight_pct=None, lifts=None, weighs=None,
            neither=None, notes=None, lines=None, text=None) -> dict:
    return {"key": key, "label": label, "state": state, "why": why, "score": score,
            "weight_pct": weight_pct, "lifts": lifts if lifts is not None else [],
            "weighs": weighs if weighs is not None else [],
            "neither": neither if neither is not None else [],
            "half_note": _HALF_NOTE if neither else None,
            "notes": notes if notes is not None else [],
            "lines": lines if lines is not None else [], "text": text}


def _weight_pct(weights, key) -> "float | None":
    w = finite_or_none(_dict(weights).get(key))
    return None if w is None else w * 100


def _identity_ok(breakdown, signals, score) -> bool:
    """The breakdown is the one the stored score came from: the same line texts AND the same
    rounded score (a different sector reading would change one or the other)."""
    sig, sc = _dict(signals), finite_or_none(score)
    if sc is None or not isinstance(breakdown, list):
        return False
    try:
        if {e["leg"]: e["text"] for e in breakdown} != sig:
            return False
        mx = sum(e["max"] for e in breakdown)
        return mx > 0 and round(sum(e["points"] for e in breakdown) / mx * 100, 1) == sc
    except Exception:
        return False


def _points_item(e) -> "dict | None":
    p, m = finite_or_none(e.get("points")), finite_or_none(e.get("max"))
    if p is None or m is None:
        return None
    return {"leg": str(e.get("leg")), "points": p, "max": m,
            "text": f"{e.get('text')} · {p:g} of {m:g} points"}


def _split_breakdown(breakdown) -> tuple:
    """``(lifts, weighs, neither, notes)``: a scored line with more than half its points lifts the
    score, one with fewer weighs on it, one at exactly half is in neither column; a line with no
    points of its own (a display-only note) is a note."""
    lifts, weighs, neither, notes = [], [], [], []
    for e in breakdown:
        if e.get("scored") is not True:
            notes.append(str(e.get("text")))
            continue
        item = _points_item(e)
        if item is None:
            continue
        if item["points"] * 2 > item["max"]:
            lifts.append(item)
        elif item["points"] * 2 < item["max"]:
            weighs.append(item)
        else:
            neither.append(item)
    return lifts, weighs, neither, notes


def _measured_pillar(key, label, weights, sectors, fn, signals, score) -> dict:
    wp, sc = _weight_pct(weights, key), finite_or_none(score)
    for s in sectors:
        try:
            bd = fn(s)
        except Exception:
            continue
        if _identity_ok(bd, signals, score):
            lifts, weighs, neither, notes = _split_breakdown(bd)
            return _pillar(key, label, "ok", score=sc, weight_pct=wp, lifts=lifts, weighs=weighs,
                           neither=neither, notes=notes)
    lines = [{"leg": str(k), "text": str(v)} for k, v in _dict(signals).items()]
    return _pillar(key, label, "unmatched", why="points per line couldn't be matched to the score",
                   score=sc, weight_pct=wp, lines=lines)


def _guard_pillar(key, label, fn) -> dict:
    try:
        return fn()
    except Exception:
        _log.warning("research_report: the %s score part failed", key, exc_info=True)
        return _pillar(key, label, "unavailable", why="this part couldn't be read")


def _technical_pillar(b, unmeasured, weights) -> dict:
    if "Technical" in unmeasured:
        return _pillar("technical", "Technical", "unmeasured",
                       why="not measured: " + pillar_availability.technical_clause(b.get("t_bars")),
                       weight_pct=_weight_pct(weights, "technical"))
    df = b["df"]
    return _measured_pillar("technical", "Technical", weights, (None,),
                            lambda _s: technicals.technical_breakdown(df),
                            b.get("t_signals"), b.get("t_score"))


def _bq_pillar(b, unmeasured, weights) -> dict:
    if "Business Quality" in unmeasured:
        return _pillar("business_quality", "Business Quality", "unmeasured",
                       why=(f"not measured: fewer than {FUNDAMENTALS_GATE_MIN_METRICS} of the "
                            "company figures it reads were reported"),
                       weight_pct=_weight_pct(weights, "business_quality"))
    fin, sector = b["financials"], b.get("sector")
    cands = (sector if isinstance(sector, str) else "", "")
    return _measured_pillar("business_quality", "Business Quality", weights,
                            tuple(dict.fromkeys(cands)),
                            lambda s: fundamentals.business_quality_breakdown(fin, s),
                            b.get("bq_signals"), b.get("bq_score"))


def _val_pillar(b, unmeasured, weights) -> dict:
    if "Valuation" in unmeasured:
        return _pillar("valuation", "Valuation", "unmeasured",
                       why="not measured: neither forward P/E nor free-cash-flow yield was reported",
                       weight_pct=_weight_pct(weights, "valuation"))
    fin, analyst, price, sector = (b["financials"], b["val_analyst_data"], b.get("current_price"),
                                   b.get("sector"))
    cands = (sector if isinstance(sector, str) else "", "")
    return _measured_pillar("valuation", "Valuation", weights, tuple(dict.fromkeys(cands)),
                            lambda s: valuation.valuation_breakdown(fin, analyst, price, s),
                            b.get("val_signals"), b.get("val_score"))


def _sentiment_pillar(b, weights) -> dict:
    wp = _weight_pct(weights, "sentiment")
    s_raw = finite_or_none(b.get("s_score"))
    heads = [h for h in _list(b.get("headlines")) if isinstance(h, dict)]
    if sentiment_value_or_none(b.get("s_score"), b) is None:
        text = "No headline was scored"
        text += (f"; the composite counts this part as {s_raw:.0f}." if s_raw is not None else ".")
        return _pillar("sentiment", "Sentiment", "unmeasured", why=text, weight_pct=wp, text=text)
    n = len(heads)
    labels = [h.get("label") for h in heads]
    text = (f"{_plural(n, 'headline')} scored: {labels.count('Positive')} positive, "
            f"{labels.count('Negative')} negative, {labels.count('Neutral')} neutral")
    avg = finite_or_none(b.get("avg_sent"))
    if avg is not None:
        text += f"; average {avg:+.2f} on a −1 to +1 scale"
    return _pillar("sentiment", "Sentiment", "ok", score=s_raw, weight_pct=wp, text=text)


def _cost_pillar(b, unmeasured, weights) -> dict:
    wp = _weight_pct(weights, "cost")
    if "Expense ratio" in unmeasured:
        text = "not measured: the fund's expense ratio wasn't reported"
        return _pillar("cost", "Cost", "unmeasured", why=text, weight_pct=wp, text=text)
    ratio = finite_or_none(_dict(b.get("etf_facts")).get("net_expense_ratio"))
    cost = finite_or_none(b.get("etf_cost_score"))
    if ratio is None or cost is None:
        return _pillar("cost", "Cost", "unavailable", why="the fund's cost figures couldn't be read",
                       weight_pct=wp)
    return _pillar("cost", "Cost", "ok", score=cost, weight_pct=wp,
                   text=f"Expense ratio {ratio:.2f}% gives a cost score of {cost:.0f}")


def _equity_weights_line(weights) -> "str | None":
    parts = []
    for key, label in (("technical", "Technical"), ("business_quality", "Business Quality"),
                       ("valuation", "Valuation"), ("sentiment", "Sentiment")):
        w = _weight_pct(weights, key)
        if w is None:
            return None
        parts.append(f"{label} {w:g}%")
    return "Composite weights: " + ", ".join(parts) + "."


def _etf_weights_line(b, weights) -> "str | None":
    t, cost, total = (finite_or_none(b.get("t_score")), finite_or_none(b.get("etf_cost_score")),
                      finite_or_none(b.get("etf_total")))
    if t is None or cost is None or total is None or etf_scoring.etf_composite(t, cost) != total:
        return None
    wt, wc = _weight_pct(weights, "technical"), _weight_pct(weights, "cost")
    if wt is None or wc is None:
        return None
    return f"Fund weights: Technical {wt:g}%, Cost {wc:g}%."


def _score_parts(c) -> dict:
    b, t = c["bundle"], c["T"]
    if not b:
        return _unavailable(f"{t}'s score data couldn't be read")
    basis = (c["basis"] if c["basis"] in ("equity", "etf", "withheld")
             else pillar_availability.verdict_basis(b))
    fund = basis == "etf" or b.get("asset_type") == ASSET_TYPE_ETF
    unmeasured = pillar_availability.unmeasured_pillars(b)
    if fund:
        w = _const.ETF_COMPOSITE_WEIGHTS
        pillars = [_guard_pillar("technical", "Technical", lambda: _technical_pillar(b, unmeasured, w)),
                   _guard_pillar("cost", "Cost", lambda: _cost_pillar(b, unmeasured, w))]
    else:
        w = _const.COMPOSITE_WEIGHTS
        pillars = [
            _guard_pillar("technical", "Technical", lambda: _technical_pillar(b, unmeasured, w)),
            _guard_pillar("business_quality", "Business Quality",
                          lambda: _bq_pillar(b, unmeasured, w)),
            _guard_pillar("valuation", "Valuation", lambda: _val_pillar(b, unmeasured, w)),
            _guard_pillar("sentiment", "Sentiment", lambda: _sentiment_pillar(b, w)),
        ]
    line = total = None
    if basis == "equity" and not fund:
        line, total = _equity_weights_line(w), finite_or_none(b.get("total"))
    elif basis == "etf":
        line, total = _etf_weights_line(b, w), finite_or_none(b.get("etf_total"))
    return {"state": "ok", "why": None, "basis": basis, "pillars": pillars, "weights_line": line,
            "total": total}


# ── levels ──
def _lookback() -> "int | None":
    """The turning-point window `targets.support_resistance` reads, from its own signature."""
    try:
        v = inspect.signature(targets.support_resistance).parameters["lookback"].default
        return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None
    except Exception:
        return None


def _level_lines(sr, price, n) -> dict:
    window = f"the last {n} sessions" if n is not None else "the recent sessions"
    nr, ns = finite_or_none(sr.get("nearest_resistance")), finite_or_none(sr.get("nearest_support"))
    if price is None:
        above = below = "The nearest levels couldn't be compared with the price."
    else:
        above = (f"Nearest level above the price: {_fmt_money(nr)}" if nr is not None and nr >= price
                 else f"No turning point above the price in {window}")
        below = (f"Nearest level below the price: {_fmt_money(ns)}" if ns is not None and ns <= price
                 else f"No turning point below the price in {window}")
    hi = [finite_or_none(x) for x in _list(sr.get("resistances"))]
    lo = [finite_or_none(x) for x in _list(sr.get("supports"))]
    hi, lo = [x for x in hi if x is not None], [x for x in lo if x is not None]
    highest = (f"Highest turning points in {window}: "
               + (", ".join(_fmt_money(x) for x in hi) if hi else "none found"))
    lowest = (f"Lowest turning points in {window}: "
              + (", ".join(_fmt_money(x) for x in lo) if lo else "none found"))
    return {"above": above, "below": below, "highest": highest, "lowest": lowest}


def _saved_copy_note(b, what) -> "list[str]":
    """The one note a section carries when its figures come from the saved copy of the company
    figures (`fund_source` "cache"): empty otherwise. One age formatter for every section."""
    if b.get("fund_source") != "cache":
        return []
    age = b.get("fund_cache_age_days")
    old = (f"{_plural(age, 'calendar day')} old." if isinstance(age, int)
           and not isinstance(age, bool) and age >= 0 else "age not recorded.")
    return [f"{what} from the saved copy, {old}"]


def _range_line(fin, price) -> str:
    lo, hi = finite_or_none(fin.get("52_week_low")), finite_or_none(fin.get("52_week_high"))
    if lo is None and hi is None:
        return "52-week range from the data provider: not reported."
    s = ("52-week range from the data provider: "
         f"{_fmt_money(lo) if lo is not None else _NOT_REPORTED} to "
         f"{_fmt_money(hi) if hi is not None else _NOT_REPORTED}")
    if hi is not None and hi > 0 and price is not None:
        below = (hi - price) / hi * 100
        s += (f"; the price is {below:.1f}% below the 52-week high" if below > 0
              else "; the price is at or above the 52-week high")
    return s + "."


def _entry_zone(c) -> tuple:
    """``(zone | None, why | None)``: a zone only for a not-held Buy whose checks leave a size on
    offer (`buy_decision.show_entry_zone`, the call 📈 Analysis makes) and a readable band."""
    t, d = c["T"], _dict(c["decision"])
    lo, hi = finite_or_none(c["bundle"].get("entry_lo")), finite_or_none(c["bundle"].get("entry_hi"))
    if c["held"]:
        return None, f"No entry zone: you hold {t}."
    if c["by"] != "buy":
        return None, "No entry zone: the decision above isn't Buy today."
    if not buy_decision.show_entry_zone(c["basis"], c["label"], c["held"], d.get("offer_size")):
        return None, "No entry zone: the decision above isn't Buy today."
    if lo is None or hi is None or lo > hi:
        return None, "No entry zone: the entry band couldn't be read."
    return {"lo": lo, "hi": hi, "text": f"Entry zone {_fmt_money(lo)} to {_fmt_money(hi)}"}, None


def _levels(c) -> dict:
    b, t = c["bundle"], c["T"]
    if not b:
        return _unavailable(f"{t}'s price data couldn't be read")
    price = finite_or_none(b.get("current_price"))
    out = {"state": "ok", "why": None, "title": "Price levels"}
    out.update(_level_lines(_dict(b.get("sr")), price, _lookback()))
    out["range52"] = _range_line(_dict(b.get("financials")), price)
    out["notes"] = _saved_copy_note(b, "52-week range")
    atr = finite_or_none(b.get("atr"))
    out["atr"] = (f"Average true range (ATR): {_fmt_money(atr)}, {atr / price * 100:.1f}% of the price"
                  if atr is not None and atr > 0 and price is not None and price > 0
                  else "Average true range (ATR) couldn't be read.")
    out["entry_zone"], out["entry_zone_why"] = _entry_zone(c)
    return out


# ── exit plan ──
def _earnings_line(c) -> str:
    t, b = c["T"], c["bundle"]
    if c["basis"] == "etf" or b.get("asset_type") == ASSET_TYPE_ETF:
        return f"No earnings: {t} is a fund."
    if c["today"] is None:
        return "The next report date couldn't be read."
    v = earnings_date.held_view(b, None, c["today"])
    if v.get("urgency") == "n/a":
        return f"No earnings: {t} is a fund."
    d, days = v.get("date"), v.get("days")
    if isinstance(d, date) and isinstance(days, int) and not isinstance(days, bool):
        if days >= 1:
            return f"Next report: {session_labels.day_label(d)} ({_plural(days, 'calendar day')} away)."
        if days == 0:
            return f"Next report: {session_labels.day_label(d)}."
    return _sentence(v.get("note")) or "The next report date couldn't be read."


def _base_target_line(c) -> "str | None":
    tg = _dict(c["bundle"].get("targets"))
    base, pct, src = finite_or_none(tg.get("base")), finite_or_none(tg.get("base_pct")), tg.get("base_source")
    words = _BASE_SOURCE_WORDS.get(src) if isinstance(src, str) else None
    if base is None or pct is None or words is None:
        return None
    s = f"Base target {_fmt_money(base)} ({pct:+.1f}%), from {words}"
    if _dict(c["decision"]).get("rr_in_lane") is not True:
        s += ": the target the entry reward : risk check reads"
    return s + "."


def _rung_text(r, basis_word) -> str:
    return (f"A completed close at or above {_fmt_money(r['trigger_price'])} (+{r['gain_pct']:g}%): "
            f"the automatic stop can't go below {_fmt_money(r['floor'])} "
            f"({basis_word} +{r['floor_pct']:g}%) · {r['label']}")


def _rungs(ladder, basis_word, money) -> list:
    out = []
    for r in _list(_dict(ladder).get("ratchet_rungs")):
        keys = ("gain_pct", "trigger_price", "floor", "floor_pct")
        vals = {k: finite_or_none(r.get(k)) for k in keys}
        if None in vals.values() or not isinstance(r.get("label"), str):
            continue
        row = {**vals, "label": r["label"]}
        row["text"] = _rung_text(row, basis_word)
        row.update({"reached": False, "reached_text": None, "money": money})
        out.append(row)
    return sorted(out, key=lambda r: r["gain_pct"])


def _mark_reached(rungs, hv) -> "str | None":
    """Mark the rung the stop's own ratchet label names and every lower one; return the one line
    that says which floor applies (None when the marks say it)."""
    label, stop = hv.get("ratchet_label"), hv.get("stop")
    if label is None:
        if stop is None or not rungs:
            return _FLOOR_UNREAD
        return f"No completed close the stop counts has reached +{rungs[0]['gain_pct']:g}%."
    idx = next((i for i, r in enumerate(rungs) if r["label"] == label), None)
    if idx is None:
        return _FLOOR_UNREAD
    hw = finite_or_none(hv.get("hw_close"))
    why = ("reached: the highest completed close the stop counts is " + _fmt_money(hw)
           if hw is not None else "reached")
    for r in rungs[:idx + 1]:
        r["reached"], r["reached_text"] = True, why
    return None


def _exit_plan(c) -> dict:
    t, by, b = c["T"], c["by"], c["bundle"]
    if not c["by_ok"] or by in _NO_DECISION_BYS:
        return _not_applicable(_EXIT_NO_DECISION)
    held = c["held"]
    if held and by in _EXIT_HELD_SELL:
        return _not_applicable(_EXIT_HELD_SELL[by].format(t=t))
    if not held and by != "buy":
        return _not_applicable(_EXIT_NO_BUY)
    if held:
        hr = c["home_row"]
        if hr is None:
            return _unavailable(f"🏠 Home's row for {t} couldn't be read")
        price, avg = finite_or_none(hr.get("Price")), finite_or_none(hr.get("Avg Cost"))
        atr = finite_or_none(b.get("atr"))
        atr = atr if atr is not None and atr > 0 else finite_or_none(hr.get("Stop ATR"))
        basis_word, title = "average cost", "Your exit plan"
    else:
        price = finite_or_none(b.get("current_price"))
        avg, atr = price, finite_or_none(b.get("atr"))
        basis_word, title = "the price above", "The exit plan after a buy"
    ladder = None
    if price is not None and avg is not None and atr is not None:
        ladder = (portfolio.stop_ladder(price, avg, atr) if held else
                  portfolio.stop_ladder(price, avg, atr, atr_stop_override=finite_or_none(b.get("stop"))))
    rungs = _rungs(ladder, basis_word, held)
    if ladder is None or not rungs:
        return _unavailable("the ladder couldn't be worked out")
    lines = []
    if held:
        hv = held_stop_view.from_row(c["home_row"])
        basis = hv.get("basis")
        if basis == "full":
            note = _mark_reached(rungs, hv)
            if note is not None:
                lines.append(note)
            # a saved floor or a carried stop that binds is a fourth part of the rule: no summary then
            if note != _FLOOR_UNREAD and hv.get("saved") is None and hv.get("carried") is None:
                lines.append(_RULE_HIGHEST)
        elif basis == "buy_day":
            lines.append(_BUY_DAY_NOTE)
        else:
            lines.append(_FLOOR_UNREAD)
        lines.append(_RULE_AFTER_ADD)
    else:
        lines.extend([_RULE_HIGHEST, _RULE_NOT_HELD])
    return {"state": "ok", "why": None, "title": title, "held": held, "rungs": rungs,
            "lines": lines, "base_target": None if held else _base_target_line(c),
            "earnings": _earnings_line(c), "thesis": None if held else _THESIS_LINE}


# ── news ──
def _when(ts) -> "str | None":
    v = finite_or_none(ts)
    if v is None or v <= 0:
        return None
    try:
        t = datetime.fromtimestamp(v, ET)
        return f"{session_labels.day_label(t.date())} {session_labels.clock_text(t)} ET"
    except Exception:
        return None


def _news(c) -> dict:
    b, t = c["bundle"], c["T"]
    status = b.get("news_status")
    if status == "error":
        return _unavailable(f"{t}'s news couldn't be read")
    if status == "cached":
        d = _iso_day(b.get("stale_as_of"))
        copy_of = session_labels.day_label(d) if d is not None else _txt(b.get("stale_as_of"))
        return _unavailable("the price data is a saved copy"
                            + (f" from {copy_of}" if copy_of else "") + ", which carries no news")
    heads = [h for h in _list(b.get("headlines")) if isinstance(h, dict)]
    if not heads and status not in ("ok", "none"):
        return _unavailable(f"{t}'s news couldn't be read")
    index = {}
    for it in _list(c["rl_inputs"].get("news_items")):
        if isinstance(it, dict):
            index.setdefault(title_key(it.get("title")), it)
    rows = []
    for h in heads:
        joined = index.get(title_key(h.get("headline")))
        pub = _txt(joined.get("publisher")) if joined is not None else None
        ts = finite_or_none(joined.get("ts")) if joined is not None else None
        rows.append({"headline": str(h.get("headline")), "label": h.get("label"),
                     "url": _txt(h.get("url")), "publisher": None if pub == "Unknown" else pub,
                     "when": _when(ts), "_ts": ts if ts is not None else 0})
    rows.sort(key=lambda r: -r["_ts"])
    for r in rows:
        del r["_ts"]
    out = {"state": "ok", "why": None, "title": "Headlines", "rows": rows,
           "empty": None if rows else f"No headlines naming {t} were found.", "unrelated": None}
    n = b.get("news_unrelated_n")
    if isinstance(n, int) and not isinstance(n, bool) and n > 0:
        out["unrelated"] = (f"1 headline that doesn't name {t} was left out." if n == 1
                            else f"{n} headlines that don't name {t} were left out.")
    return out


# ── company figures ──
_FUND_FIELDS = (
    ("revenue_growth", "Revenue growth", lambda x: f"{x * 100:+.1f}%"),
    ("earnings_growth", "Earnings growth", lambda x: f"{x * 100:+.1f}%"),
    ("profit_margins", "Profit margin", lambda x: f"{x * 100:+.1f}%"),
    ("return_on_equity", "Return on equity", lambda x: f"{x * 100:+.1f}%"),
    ("debt_to_equity", "Debt to equity", lambda x: f"{x:.0f}%"),
    ("current_ratio", "Current ratio", lambda x: f"{x:.2f}"),
    ("pe_ratio", "P/E", lambda x: f"{x:.1f}"),
    ("forward_pe", "Forward P/E", lambda x: f"{x:.1f}"),
    ("fcf_yield", "Free cash flow yield", lambda x: f"{x:.2f}%"),
    ("short_pct_float", "Short interest", lambda x: f"{x:.1f}% of float"),
    ("held_pct_insiders", "Held by insiders", lambda x: f"{x:.1f}%"),
)


def _fundamentals(c) -> dict:
    b, t = c["bundle"], c["T"]
    if c["basis"] == "etf" or b.get("asset_type") == ASSET_TYPE_ETF:
        return _not_applicable(f"{t} is a fund: no company figures")
    fin = b.get("financials")
    if not isinstance(fin, dict):
        return _unavailable(f"{t}'s company figures couldn't be read")
    rows = []
    for key, label, fmt in _FUND_FIELDS:
        v = finite_or_none(fin.get(key))
        rows.append({"key": key, "label": label, "text": fmt(v) if v is not None else _NOT_REPORTED})
    notes = _saved_copy_note(b, "Company figures")
    src = _txt(b.get("info_source"))
    if src:
        label = {"fmp": "FMP", "finnhub": "Finnhub"}.get(src, src)
        notes.append(f"Some company profile fields came from {label}.")
    return {"state": "ok", "why": None, "title": "Company figures", "rows": rows, "notes": notes}


# ── analysts ──
def _saved_research(x) -> "list | None":
    """The saved-research rows as dicts, in the order passed; None = couldn't be read."""
    if x is None:
        return None
    try:
        recs = (x.to_dict("records") if hasattr(x, "to_dict")
                else list(x) if isinstance(x, (list, tuple)) else None)
    except Exception:
        return None
    return [r for r in recs if isinstance(r, dict)] if isinstance(recs, list) else None


def _saved_line(r) -> str:
    d = _iso_day(r.get("article_date"))
    company = _txt(r.get("company"), "company not recorded")
    avg, lo, hi = (finite_or_none(r.get("avg_pt")), finite_or_none(r.get("low_pt")),
                   finite_or_none(r.get("high_pt")))
    s = f"{_long_day(d) if d is not None else 'date not recorded'} · {company} · "
    if avg is None:
        return s + "no average target recorded"
    s += f"average target {_fmt_money(avg)}"
    if lo is not None and hi is not None:
        s += f" (range {_fmt_money(lo)} – {_fmt_money(hi)})"
    return s


def _street_lines(fin, price) -> list:
    n, mean = finite_or_none(fin.get("num_analyst_opinions")), finite_or_none(fin.get("analyst_target"))
    lo, hi = finite_or_none(fin.get("target_low")), finite_or_none(fin.get("target_high"))
    if n is None and mean is None and lo is None and hi is None:
        return ["No Street analyst figures were reported."]
    mean_text = _NOT_REPORTED
    if mean is not None:
        mean_text = _fmt_money(mean)
        if price is not None and price > 0:
            mean_text += f" ({(mean - price) / price * 100:+.1f}% against the price above)"
    return [
        f"Analysts: {_plural(int(n), 'analyst') if n is not None else _NOT_REPORTED}",
        f"Mean target: {mean_text}",
        ("Target range: "
         f"{_fmt_money(lo) if lo is not None else _NOT_REPORTED} – "
         f"{_fmt_money(hi) if hi is not None else _NOT_REPORTED}"),
    ]


def _analysts(c) -> dict:
    b, t = c["bundle"], c["T"]
    if c["basis"] == "etf" or b.get("asset_type") == ASSET_TYPE_ETF:
        return _not_applicable(f"{t} is a fund: no analyst figures")
    fin = b.get("financials")
    if not isinstance(fin, dict):
        return _unavailable(f"{t}'s analyst figures couldn't be read")
    used = None
    choice = b.get("val_pt_choice")
    if isinstance(choice, dict):
        try:
            used = ("Used in scoring: "
                    + valuation_target.pt_label(choice, fresh_days=VALUATION_COVERAGE_FRESH_DAYS))
        except Exception:
            _log.warning("research_report: the price-target label failed", exc_info=True)
            used = "Used in scoring: couldn't be read."
    saved = _saved_research(c["saved_research"])
    if saved is None:
        saved_state, saved_lines = "unread", ["Your saved research couldn't be read."]
    elif not saved:
        saved_state, saved_lines = "none", [f"No saved research for {t}."]
    else:
        saved_state, saved_lines = "rows", [_saved_line(r) for r in saved]
    return {"state": "ok", "why": None, "title": "Analyst figures",
            "street": _street_lines(fin, finite_or_none(b.get("current_price"))),
            "notes": _saved_copy_note(b, "Street figures"),
            "used_in_scoring": used, "saved_state": saved_state, "saved": saved_lines}


# ═════════════════════════════ the time-bound sections (C1-b2b) ═════════════════════════════
# Every table here ends on `as_of`, the last COMPLETED NYSE session before the clock reading
# (`market_trend.as_of_session`), and uses completed bars only (`held_stop.completed_bars`: a partial
# bar, or a pre-market row dated the day itself, can't enter). A close that isn't there reads "not
# read" and is never replaced by a nearby day: the report shifts no base.
_CLOCK_UNREAD = "the clock couldn't be read"
_INDEX_LABELS = {"^GSPC": "S&P 500", "SPY": "SPY (S&P 500 fund)"}
_SMA_COLUMN = re.compile(r"^SMA_(\d+)$")
_JOURNAL_UNREAD = "your trade journal couldn't be read"
_MOVE_KEYS = ("as_of", "short", "long")


def _et_clock(v) -> "datetime | None":
    """`v` as an ET datetime when it is an aware datetime, else None (a naive clock is not read)."""
    if not isinstance(v, datetime) or v.tzinfo is None or v.tzinfo.utcoffset(v) is None:
        return None
    return v.astimezone(ET)


def _clock(c) -> tuple:
    """``(now in ET, as_of session)``, or ``(None, None)`` when the clock isn't an aware datetime."""
    t = _et_clock(c["now_et"])
    if t is None:
        return None, None
    return t, market_trend.as_of_session(t)


def _bars(frame, as_of) -> "object | None":
    """The completed bars through `as_of` as a new frame indexed by ET session date, or None when
    `frame` can't be read as price bars."""
    if frame is None:
        return None
    try:
        cb = held_stop.completed_bars(frame, as_of + timedelta(days=1))
        return cb if "Close" in cb.columns else None
    except Exception:
        return None


def _col_map(cb, col, positive=False) -> dict:
    """``{session date: finite value}`` of one column of completed bars (positive only when asked)."""
    if col not in cb.columns:
        return {}
    out = {}
    for ts, v in cb[col].items():
        x = finite_or_none(v)
        if x is not None and (x > 0 or not positive):
            out[ts.date()] = x
    return out


def _no_close(d) -> str:
    return f"not read: no close for {session_labels.day_label(d)}"


# ── as of ──
def _as_of(c) -> dict:
    b = c["bundle"]
    t, as_of = _clock(c)
    if as_of is None:
        return _unavailable(_CLOCK_UNREAD)
    ph = session_phase.phase(t)
    name, now_day = ph.get("phase"), session_labels.day_label(t.date())
    close, nxt = ph.get("close_et"), ph.get("next_session")
    if name == session_phase.PRE_OPEN:
        phase_text = f"before the {now_day} open"
    elif name == session_phase.OPEN:
        phase_text = (f"open; closes {session_labels.clock_text(close)} ET"
                      if isinstance(close, datetime) else "open")
    elif name == session_phase.AFTER_CLOSE:
        phase_text = f"after the {now_day} close"
    elif name == session_phase.CLOSED_DAY:
        phase_text = (f"market closed; next session {session_labels.day_label(nxt)}"
                      if isinstance(nxt, date) else "market closed")
    else:
        phase_text = "market hours couldn't be read"
    bar_day = _iso_day(_last_bar_date(b.get("df")))
    if bar_day is None:
        price = "Price: the date of the last price couldn't be read"
    else:
        price = f"Price: the last price of the {session_labels.day_label(bar_day)} session"
        if name == session_phase.OPEN and bar_day == t.date():
            price += " (session open)"
    stale = None
    if b.get("stale_as_of") is not None:
        d = _iso_day(b.get("stale_as_of"))
        copy_of = session_labels.day_label(d) if d is not None else _txt(b.get("stale_as_of"))
        stale = (f"Price and history from the saved copy of {copy_of}." if copy_of
                 else "Price and history from a saved copy.")
    return {"state": "ok", "why": None, "title": "As of", "as_of": as_of.isoformat(),
            "built": f"Report built {session_labels.clock_text(t)} ET on {now_day}",
            "phase_state": name, "phase": phase_text, "price": price, "stale": stale,
            "tables": f"Tables use completed sessions through {session_labels.day_label(as_of)}.",
            "home": f"🏠 Home's figures: {_built(_stamp(c['home_built_at'], c['today']))}."}


# ── sector fund ──
def sector_fund_for(sctx) -> dict:
    """The sector fund a name's sector maps to, from the decision's sector read (``decision["sctx"]``):
    ``{"state": "fund" | "unclassified" | "unmapped" | "unread", "fund", "sector"}``. "unread" = the
    sector read failed or isn't there; "unclassified" = the sector is the unclassified bucket;
    "unmapped" = no fund is mapped for the sector (the "Other" bucket's stand-in, SPY, is never a
    sector fund). Pure; never raises."""
    s = _dict(sctx)
    sector = _txt(s.get("sector"))
    if not s or s.get("error") is True or sector is None or not isinstance(s.get("classified"), bool):
        return {"state": "unread", "fund": None, "sector": None}
    if not s["classified"] or sector == _const.UNCLASSIFIED_SECTOR:
        return {"state": "unclassified", "fund": None, "sector": sector}
    fund = _txt(portfolio.SECTOR_ETF.get(sector))
    if fund is None or fund.upper() == "SPY":
        return {"state": "unmapped", "fund": None, "sector": sector}
    return {"state": "fund", "fund": fund, "sector": sector}


# ── move ──
def _windows() -> "list | None":
    """The three session counts the move table reads: one session, the dock's one-week window and
    its four-week window; None when one of them isn't a positive whole number."""
    ws = [1, market_trend._ONE_WEEK_SESSIONS, _const.TREND_RETURN_SESSIONS]
    if any(not isinstance(n, int) or isinstance(n, bool) or n <= 0 for n in ws):
        return None
    return ws


def _move_columns(as_of, ws) -> list:
    cols = []
    for key, n in zip(_MOVE_KEYS, ws):
        anchor = as_of
        for _ in range(n):
            anchor = previous_trading_day(anchor)
        label = (f"{session_labels.day_label(as_of)} close" if not cols else
                 f"{_plural(n, 'session')} (from the {session_labels.day_label(anchor)} close)")
        cols.append({"key": key, "label": label, "sessions": n, "anchor": anchor.isoformat(),
                     "_anchor": anchor})
    return cols


def _cells(closes, as_of, cols) -> list:
    """One cell per column: the move from the anchor's close to `as_of`'s close, or why it isn't read."""
    base, out = closes.get(as_of), []
    for col in cols:
        anchor = col["_anchor"]
        if base is None:
            out.append({"pct": None, "text": _no_close(as_of)})
        elif anchor not in closes:
            out.append({"pct": None, "text": _no_close(anchor)})
        else:
            pct = (base / closes[anchor] - 1) * 100
            shown = round(pct, 1)
            out.append({"pct": pct, "text": f"{(shown if shown != 0 else 0.0):+.1f}%"})
    return out


def _mrow(key, label, state, *, why=None, cells=None) -> dict:
    return {"key": key, "label": label, "state": state, "why": why,
            "cells": cells if cells is not None else []}


def _frame_row(key, label, frame, name, as_of, cols) -> dict:
    if frame is None:
        return _mrow(key, label, "unread", why=f"the {name} price history couldn't be fetched")
    cb = _bars(frame, as_of)
    if cb is None:
        return _mrow(key, label, "unread", why=f"the {name} price history couldn't be read")
    return _mrow(key, label, "ok", cells=_cells(_col_map(cb, "Close", True), as_of, cols))


def _move(c) -> dict:
    t, as_of = _clock(c)
    if as_of is None:
        return _unavailable(_CLOCK_UNREAD)
    ws = _windows()
    if ws is None:
        return _unavailable("the move windows couldn't be read")
    T, b = c["T"], c["bundle"]
    cols = _move_columns(as_of, ws)
    day = session_labels.day_label(as_of)
    volume = None
    if not index_move.nyse_calendar_applies(c["t"]):
        trow = _mrow("ticker", T, "unread", why=f"{T} trades on its own calendar")
    else:
        cb = _bars(b.get("df"), as_of)
        if cb is None:
            trow = _mrow("ticker", T, "unread", why=f"{T}'s price history couldn't be read")
        else:
            trow = _mrow("ticker", T, "ok", cells=_cells(_col_map(cb, "Close", True), as_of, cols))
            v = _col_map(cb, "Volume", True).get(as_of)
            if v is not None:
                volume = f"{day} volume: {v:,.0f} shares"
    if c["basis"] == "etf" or b.get("asset_type") == ASSET_TYPE_ETF:
        srow = _mrow("sector", "Sector fund", "not_applicable", why=f"{T} is a fund: no sector fund applies")
    else:
        sf = sector_fund_for(_dict(c["decision"]).get("sctx"))
        if sf["state"] == "unread":
            srow = _mrow("sector", "Sector fund", "unread", why=f"{T}'s sector couldn't be read")
        elif sf["state"] == "unclassified":
            srow = _mrow("sector", "Sector fund", "unread", why=f"{T}'s sector isn't classified")
        elif sf["state"] == "unmapped":
            srow = _mrow("sector", "Sector fund", "unread",
                         why=f"no sector fund is mapped for {sf['sector']}")
        else:
            srow = _frame_row("sector", f"{sf['sector']} fund ({sf['fund']})", c["fund_frame"],
                              sf["fund"], as_of, cols)
    sym = c["index_symbol"]
    label = _INDEX_LABELS.get(sym) if isinstance(sym, str) else None
    if label is None:
        irow = _mrow("index", "Index", "unread", why="the index symbol isn't one the report reads")
    else:
        irow = _frame_row("index", label, c["index_frame"], sym if sym == "SPY" else label, as_of,
                          cols)
    return {"state": "ok", "why": None, "title": "Price moves", "as_of": as_of.isoformat(),
            "columns": [{k: v for k, v in col.items() if k != "_anchor"} for col in cols],
            "rows": [trow, srow, irow], "volume": volume,
            "footer": (f"Every row ends on the {day} close; a missing close reads 'not read', "
                       "never a nearby day.")}


# ── stretch ──
def _stretch_row(c) -> dict:
    """The entry stretch row exactly as `build_core`'s checks section builds it."""
    why = _no_eval_why(c)
    if why is not None:
        return _row("stretch", "not_run", f"not run: {why}")
    try:
        return _r_stretch(c, _Evidence(c))
    except Exception:
        _log.warning("research_report: the stretch row failed", exc_info=True)
        return _row("stretch", "unread", "this row couldn't be built")


def _fact(key, label, text) -> dict:
    return {"key": key, "label": label, "text": text}


def _stretch_facts(c, as_of) -> list:
    T, b = c["T"], c["bundle"]
    cb = _bars(b.get("df"), as_of)
    if cb is None:
        return [_fact("history", "Price history", f"{T}'s price history couldn't be read")]
    day = session_labels.day_label(as_of)
    closes = _col_map(cb, "Close", True)
    close = closes.get(as_of)
    facts = []
    smas = sorted((int(m.group(1)), col) for col in cb.columns
                  if isinstance(col, str) and (m := _SMA_COLUMN.match(col)))
    if not smas:
        facts.append(_fact("average", "Moving averages", "not in the price data"))
    for n, col in smas:
        key, label = f"sma_{n}", f"{n}-day average"
        avg = _col_map(cb, col, True).get(as_of)
        if close is None:
            facts.append(_fact(key, label, _no_close(as_of)))
        elif avg is None:
            facts.append(_fact(key, label, f"the {n}-day average at the {day} close couldn't be read"))
        else:
            facts.append(_fact(key, label, f"{(close / avg - 1) * 100:+.1f}% vs its {n}-day average "
                                           f"({_fmt_money(avg)}) at the {day} close"))
    if "Technical" in pillar_availability.unmeasured_pillars(b):
        facts.append(_fact("rsi", "RSI", "not shown: Technical is not measured because "
                           + pillar_availability.technical_clause(b.get("t_bars"))))
    elif close is None:
        facts.append(_fact("rsi", "RSI", _no_close(as_of)))
    else:
        rsi = _col_map(cb, "RSI").get(as_of)
        facts.append(_fact("rsi", "RSI", f"{rsi:.1f} at the {day} close" if rsi is not None
                           else f"couldn't be read at the {day} close"))
    prev = previous_trading_day(as_of)
    opened, prev_close = _col_map(cb, "Open", True).get(as_of), closes.get(prev)
    if opened is None:
        gap = f"not read: no open for {day}"
    elif prev_close is None:
        gap = _no_close(prev)
    else:
        pct = (opened / prev_close - 1) * 100
        pday = session_labels.day_label(prev)
        gap = (f"{day} opened {abs(pct):.1f}% above the {pday} close" if pct > 0 else
               f"{day} opened {abs(pct):.1f}% below the {pday} close" if pct < 0 else
               f"{day} opened at the {pday} close")
    facts.append(_fact("gap", "Opening gap", gap))
    return facts


def _stretch(c) -> dict:
    t, as_of = _clock(c)
    if as_of is None:
        return _unavailable(_CLOCK_UNREAD)
    return {"state": "ok", "why": None, "title": "Price stretch", "as_of": as_of.isoformat(),
            "g40": _stretch_row(c), "facts": _stretch_facts(c, as_of)}


# ── history (your journal) ──
def _journal(c) -> tuple:
    """``(why, history)`` once per build: the journal's round trips in this name from
    `ticker_history.build_ticker_history`, or ``(why it can't be read, None)``. The builder is never
    called with a journal or a date that isn't there."""
    if "journal" in c:
        return c["journal"]
    frame, today = c.get("trades_df"), c["today"]
    out = (_JOURNAL_UNREAD, None)
    if isinstance(frame, pd.DataFrame) and len(frame) == 0:
        out = (None, {"episodes": [], "warnings": [], "totals": {}})     # read fine: an empty journal
    elif frame is None or "ticker" not in getattr(frame, "columns", ()):
        pass
    elif today is None:
        out = ("the date couldn't be read", None)
    elif not c["t"]:
        out = ("the ticker couldn't be read", None)
    else:
        try:
            day = today.date() if isinstance(today, datetime) else today
            h = ticker_history.build_ticker_history(
                frame, c["t"], finite_or_none(c["bundle"].get("current_price")), None, day)
            out = (_JOURNAL_UNREAD, None) if not isinstance(h, dict) else (None, h)
        except Exception:
            _log.warning("research_report: the journal history failed", exc_info=True)
    c["journal"] = out
    return out


def _open_since_row(c) -> dict:
    t = c["T"]
    why, h = _journal(c)
    unread = "first-bought date couldn't be read"
    text, state = unread, "unread"
    if h is not None:
        ep = next((e for e in _list(h.get("episodes")) if isinstance(e, dict)
                   and e.get("status") == "open"), None)
        if ep is None:
            text = f"the journal has no open entry for {t}"
        elif isinstance(ep.get("entry_date"), date):
            n = ep.get("hold_days")
            text = f"open since {_long_day(ep['entry_date'])}"
            if isinstance(n, int) and not isinstance(n, bool) and n >= 0:
                text += f" ({_plural(n, 'calendar day')})"
            state = "ok"
    return {"key": "open_since", "label": "Journal", "state": state, "text": text, "money": False}


def _shares_word(x) -> "str | None":
    v = finite_or_none(x)
    if v is None or v <= 0:
        return None
    s = trim_sizing.fmt_shares(v)
    return f"{s} {'share' if s == '1' else 'shares'}"


def _several(n) -> bool:
    """More than one fill (a count that isn't an int, is a bool or is missing reads as one fill)."""
    return isinstance(n, int) and not isinstance(n, bool) and n > 1


def _at_on(price, d, avg=False) -> str:
    s = f" at {'an average ' if avg else ''}{_fmt_money(price)}" if price is not None else ""
    return s + (f" on {_long_day(d)}" if isinstance(d, date) else "")


def _episode_line(ep) -> tuple:
    """``(text, money)`` for one round trip or the open position."""
    ed = ep.get("entry_date")
    if ep.get("status") == "open":
        return (f"Open since {_long_day(ed)}." if isinstance(ed, date)
                else "Open; the first buy's date couldn't be read."), False
    shares = _shares_word(ep.get("shares_total"))
    text = (f"Bought{' ' + shares if shares else ''}"
            f"{_at_on(finite_or_none(ep.get('entry_avg')), ed, _several(ep.get('n_buys')))}"
            f"; sold{_at_on(finite_or_none(ep.get('exit_avg')), ep.get('exit_date'), _several(ep.get('n_sells')))}")
    pct, pnl, days = (finite_or_none(ep.get("realized_pct")), finite_or_none(ep.get("realized_pnl")),
                      ep.get("hold_days"))
    parts = [f"{pct:+.1f}%"] if pct is not None else []
    if pnl is not None:
        parts.append(_signed_money(pnl))
    if isinstance(days, int) and not isinstance(days, bool) and days >= 0:
        parts.append(_plural(days, "calendar day"))
    if parts:
        text += f" ({', '.join(parts)})"
    if ep.get("realized_estimated") is True:
        text += " (estimated)"
    return text, True


_GAP_KINDS = ("orphan_sell", "bad_row")


def _warning_text(w) -> "str | None":
    """One journal note in the report's own words (the history builder's notes name the day basis in
    a way this report doesn't use)."""
    kind, d = w.get("kind"), _iso_day(w.get("date"))
    on = f"on {_long_day(d)}" if d is not None else "on a date that couldn't be read"
    if kind == "bad_row":
        return f"A journal row {on} has an invalid share count or price and was skipped."
    if kind == "orphan_sell":
        return f"A sale {on} has no earlier buy in your journal and was skipped."
    if kind == "oversell":
        return (f"A sale {on} is for more shares than your journal shows held; that sale's round trip "
                "may show understated percentages.")
    if kind == "split_in_window":
        return (f"A stock split {on}: the round trip spanning it shows split-adjusted share counts and "
                "per-share prices, so they won't match your original confirmations. Dollar P&L is "
                "unaffected.")
    return f"A journal note {on} couldn't be shown."


def _history(c) -> dict:
    T = c["T"]
    why, h = _journal(c)
    if h is None:
        return _unavailable(why)
    eps = [e for e in _list(h.get("episodes")) if isinstance(e, dict)]
    warns = [w for w in _list(h.get("warnings")) if isinstance(w, dict)]
    out = {"state": "ok", "why": None, "title": f"Your history in {T}", "rows": [], "episodes": [],
           "warnings": [_warning_text(w) for w in warns], "gap": None, "last_exit": None,
           "empty": None}
    if not eps:
        out["empty"] = f"No trades of {T} in your journal."
        return out
    totals = _dict(h.get("totals"))
    closed = [e for e in eps if e.get("status") == "closed"]
    n_open = len([e for e in eps if e.get("status") == "open"])
    trips = f"{_plural(len(closed), 'round trip')} in {T}"
    if n_open:
        trips += ", plus an open position in your journal"
    out["rows"].append(_prow("round_trips", "Round trips", trips + "."))
    first = totals.get("first_entry_date")
    if isinstance(first, date):
        out["rows"].append(_prow("first_bought", "First bought", _long_day(first)))
    net = finite_or_none(totals.get("net_realized"))
    if closed and net is not None:
        out["rows"].append(_prow("net_realized", "Net realized", _signed_money(net), True))
        k = len([w for w in warns if w.get("kind") in _GAP_KINDS])
        if k:
            out["gap"] = (f"Net realized leaves out {_plural(k, 'journal row')} that couldn't be "
                          "used.")
    for ep in eps:
        text, money = _episode_line(ep)
        j = _dict(ep.get("journal"))
        lines = []
        if _txt(j.get("user_thesis")):
            lines.append(f"What you wrote at the buy: {_txt(j.get('user_thesis'))}")
        if ep.get("status") == "closed" and _txt(j.get("lesson")):
            lines.append(f"At the sale: {_txt(j.get('lesson'))}")
        out["episodes"].append({"status": ep.get("status"), "text": text, "money": money,
                                "journal": lines})
    last = closed[0] if closed else None
    xa, xd = (finite_or_none(last.get("exit_avg")), last.get("exit_date")) if last else (None, None)
    # Fail closed: no last exit beside a sale, and none when the decision didn't run (every
    # `_NO_DECISION_BYS` member, "stale" included), since a Reduce/Exit call or a breached stop
    # is checked after those exits and so can't be ruled out there.
    if (xa is not None and isinstance(xd, date) and c["by_ok"] and c["by"] not in _EXIT_HELD_SELL
            and c["by"] not in _NO_DECISION_BYS):
        price = finite_or_none(c["bundle"].get("current_price"))
        avg = "an average " if _several(last.get("n_sells")) else ""
        out["last_exit"] = {"text": (f"Your last exit: {avg}{_fmt_money(xa)} on {_long_day(xd)}"
                                     + (f"; the price above is {_fmt_money(price)}" if price is not None
                                        else "") + "."), "money": True}
    return out


# ── the builder ──
def build_evidence(rl, *, ticker, bundle, now_et, today, home_row=None, home_built_at=None,
                   saved_research=None, trades_df=None, fund_frame=None, index_frame=None,
                   index_symbol="^GSPC") -> dict:
    """The report's evidence sections: ``{"ticker", "position", "score_parts", "levels",
    "exit_plan", "news", "fundamentals", "analysts", "as_of", "move", "stretch", "history"}``, each ``{"state", "why", ...}`` (the key set
    is disjoint from ``SECTIONS`` apart from "ticker", so a caller merges it with ``build_core``).
    Relays ``rl``'s decision and decides nothing: the entry zone shows only for a not-held Buy with a
    size on offer, the exit plan only for a not-held Buy or a held name whose call isn't a sale,
    and a no-decision call gives "no decision". Never raises: a section that fails is
    "unavailable" (logged) and leaves the others alone. ``saved_research`` is the saved-research
    frame (``db.load_analyst_coverage_or_none``'s result): None = couldn't read, empty = none saved.
    ``trades_df`` is the strict journal read (None = couldn't read; a failed read is never an empty
    frame); ``fund_frame`` / ``index_frame`` are single-symbol OHLC frames (the sector fund
    ``sector_fund_for`` names; ``index_symbol``'s own, "^GSPC" or "SPY"), None = couldn't be
    fetched. The time-bound sections read ``now_et`` / ``today`` as passed: a naive or missing
    clock makes ``as_of`` / ``move`` / ``stretch`` unavailable, and a missing ``today`` makes
    ``history`` unavailable. Nothing is fetched and no clock is read here."""
    t = ticker.strip().upper() if isinstance(ticker, str) else ""
    try:
        c = _context(rl, ticker, bundle, now_et, today, None, None, None, None,
                     home_row, home_built_at, None)
        c["rl_inputs"] = _dict(_dict(rl).get("inputs"))
        c["saved_research"] = saved_research
        c.update(trades_df=trades_df, fund_frame=fund_frame, index_frame=index_frame,
                 index_symbol=index_symbol)
        if not c["by_ok"]:
            _log.warning("research_report: unknown or missing view `by` %r for %s", c["by"], t)
    except Exception:
        _log.warning("research_report: the evidence context couldn't be built", exc_info=True)
        return {"ticker": t, **{s: _unavailable() for s in EVIDENCE_SECTIONS}}
    return {
        "ticker": t,
        "position": _guard("position", _position, c),
        "score_parts": _guard("score_parts", _score_parts, c),
        "levels": _guard("levels", _levels, c),
        "exit_plan": _guard("exit_plan", _exit_plan, c),
        "news": _guard("news", _news, c),
        "fundamentals": _guard("fundamentals", _fundamentals, c),
        "analysts": _guard("analysts", _analysts, c),
        "as_of": _guard("as_of", _as_of, c),
        "move": _guard("move", _move, c),
        "stretch": _guard("stretch", _stretch, c),
        "history": _guard("history", _history, c),
    }

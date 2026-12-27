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

Not wired to any page yet (C2 wires the popup).
"""
from __future__ import annotations

import logging
from datetime import date, datetime

from stock_analyzer import (
    analysis_fit_hold, buy_call_relay, buy_check_state, buy_decision, entry_eligibility,
    entry_rr_hold, entry_stretch, group_cap, group_cap_surfaces, journal_read, macro_read,
    price_dispute_hold, scan_freshness, session_labels, session_phase, tone_freshness,
    trend_hold, trim_sizing, verdict_distance,
)
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.constants import CORR_HIGH_PAIRS_THRESHOLD, GROUP_CEILING, RR_ENTRY_MIN
from stock_analyzer.market_time import ET
from stock_analyzer.util import finite_or_none

_log = logging.getLogger(__name__)

SECTIONS = ("header", "decision", "checks", "change", "risk", "book", "next_step")
SECTION_STATES = ("ok", "unavailable", "not_applicable")
ROW_STATES = ("pass", "hold", "unread", "not_reached", "not_run", "not_wired", "lane")

_UNAVAILABLE_WHY = "this part of the report couldn't be built"


class _NotComputed:
    """The ``group_would_be`` default: the caller didn't compute the group cap's would-be call."""

    def __repr__(self) -> str:
        return "NOT_COMPUTED"


NOT_COMPUTED = _NotComputed()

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
    "stretch": "Price stretch", "price_dispute": "Price cross-check",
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
             candidate_tickers, group_would_be, home_row, home_built_at, in_earnings_window) -> dict:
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
        "candidate_tickers": _frozen(candidate_tickers), "group_would_be": group_would_be,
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


_ENTRY_ROWS = {
    "stale": _r_stale, "tone": _r_tone, "macro": _r_macro, "news": _r_news,
    "earnings": _r_earnings, "journal": _r_journal, "trend": _r_trend, "stretch": _r_stretch,
    "price_dispute": _r_price_dispute,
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
        # an earlier check holds the name, so the group step never ran: the would-be call is shown as
        # a dated-by-the-caller fact, never a pass, never a hold, never in a holds list
        lifts = "the trend" if hold.get("check") == trend_hold.CHECK_TREND else "today's hold"
        head = "An earlier check holds the name."
        w = c["group_would_be"]
        if w is NOT_COMPUTED:
            return ("not_reached", head, None)
        if isinstance(w, dict) and w.get("decision") == group_cap.CLEAR:
            return ("not_reached", f"{head} For reference: {_p7(w, t)}", None)
        return ("not_reached", f"{head} {group_cap_surfaces.also_held_line(w, lifts=lifts)}", None)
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
    fig = _home_figure(c, key)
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


def _change(c) -> dict:
    by, t = c["by"], c["T"]
    if not c["by_ok"]:
        return _not_applicable("no decision")
    if by == "unpriced":
        return _not_applicable(f"your {t} holding couldn't be priced")
    if by in _NA_CHANGE_WHY:
        return _not_applicable(_NA_CHANGE_WHY[by])
    if c["held"]:
        hr = c["home_row"]
        score = finite_or_none(hr.get("Score")) if hr is not None else None
        hb = verdict_distance.held_boundaries(score, in_earnings_window=c["in_earnings_window"])
        lines = verdict_distance.held_lines(hb, c["t"])
        if hb is None or not lines:
            return _unavailable(f"🏠 Home's score for {t} couldn't be read, so no distance is shown")
        stamp = _stamp(c["home_built_at"], c["today"])
        return {"state": "ok", "why": None, "clears_when": None, "lines": lines,
                "source": f"Score {hb['score']:.1f} from 🏠 Home ({_built(stamp)})"}
    bb = verdict_distance.buy_boundary(c["bundle"], c["basis"])
    line = verdict_distance.buy_line(bb, c["t"])
    if line is None:
        return _unavailable(f"{t}'s score couldn't be read, so no distance is shown")
    clears = None
    v = c["view"]
    banner = " ".join(x for x in (v.get("title"), v.get("body")) if isinstance(x, str))
    if "Clears when" not in banner:
        h = c["decision"].get("hold") if c["decision"] is not None else None
        clears = _txt(h.get("clears_when")) if isinstance(h, dict) else None
    return {"state": "ok", "why": None, "clears_when": clears, "lines": [line]}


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
                "next": f"▶ Analyze {t} for the share count and the dollar loss at the stop."}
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
                     f"${price - stop:,.2f} = ${loss:,.0f}")}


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
        {"key": "sector", "label": "Sector weight", "state": sec[0], "text": sec[1]},
        {"key": "beta", "label": "Book beta", "state": bet[0], "text": bet[1]},
        {"key": "leverage", "label": "Account leverage", "state": levr[0], "text": levr[1]},
        {"key": "budget", "label": "Today's budget", "state": budr[0], "text": budr[1]},
        {"key": "group", "label": "Correlated holdings", "state": gs, "text": gt},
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
               etf_fund_list=None, candidate_tickers=None, group_would_be=NOT_COMPUTED,
               home_row=None, home_built_at=None, in_earnings_window=None) -> dict:
    """The report's decision core: ``{"ticker", "header", "decision", "checks", "change", "risk",
    "book", "next_step"}``, every section ``{"state", "why", ...}``. Relays ``rl``'s decision
    (``_relay_buy_view``'s dict) and decides nothing. Never raises: a section that fails is
    "unavailable" (logged); a missing or unknown ``rl["view"]["by"]`` fails every section closed
    (the decision relayed as is, every check "not run: no decision", the reload step) and logs.

    ``watchlist_members`` / ``etf_fund_list`` / ``candidate_tickers`` are frozensets of upper-case
    tickers on a known-good read, else None (unread). ``group_would_be`` is ``NOT_COMPUTED`` (the
    caller didn't compute it), a ``group_cap_surfaces.decide_for`` dict, or None (it failed); it is
    read only for a not-held Buy an earlier check holds. ``home_row`` is 🏠 Home's port_df row for a
    HELD name as a dict, ``home_built_at`` Home's build time. ``in_earnings_window`` is passed
    straight to ``verdict_distance.held_boundaries``: True means Act Today's own full-exit
    condition (the name is in the earnings window and not in the MAYBE report state, from the same
    ``sell_signal_trim.read_view`` entry Act Today reads) and gives the exit line; False / None
    (unread) gives no exit line."""
    t = ticker.strip().upper() if isinstance(ticker, str) else ""
    try:
        c = _context(rl, ticker, bundle, now_et, today, price_check, watchlist_members,
                     etf_fund_list, candidate_tickers, group_would_be, home_row, home_built_at,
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

"""Gate module: which names are HELD for a new-buy call, with Robinhood's own positions in the
set (WatchlistHeldSetIgnoresBroker; design c:/tmp/planner_1230/whsib_spec_v3.md + v3_1 + v3_2).

THE DEFECT. Every "is this a NEW buy?" decision read the journal's holdings only. A name Robinhood
holds that the journal doesn't (an unlogged buy) was offered as a fresh buy: one extra full size on a
name already held, with the caps blind to the first lot.

ONE RULE (owner 2026-12-30, Q1 a / Q2 no age limit / Q3 a / Q5 yes):

    held_for_buys = journal holdings  U  journal BUYs on today's ET date  U  Robinhood-only names

A UNION, never an intersection: a journal name Robinhood shows as sold (an unlogged SELL) stays held.
The Robinhood leg is "unread" (None) when there is no snapshot, the verdict can't say, or the journal
book is empty; the journal set then decides alone (accepted failed read, Q3 a). A name Robinhood
showed counts as held at ANY snapshot age (Q2): it clears when a logged trade the excusal accepts
explains it, or a later capture drops it.

ONE VERDICT BUILDER. `drift_verdict` is `broker_sync.decide_drift_banner` + `broker_connection.caveat_drift`
(HEAD's verdict, byte for byte, while the connection is not flagged), with ONE change under a flagged
SnapTrade connection (caveat "disabled" / "stale"): the broker cron writes a fresh `captured_at` even while
SnapTrade's holdings are frozen, so a sale logged after the freeze stayed "unexcused" for the whole
outage. FLAGGED anchors on the PRIMARY account's holdings stamp (`account_cash.broker_as_of`, written beside
the cash on every broker run) and excuses a gap ONLY by the exact net shares traded since that stamp
(`BROKER_DRIFT_SHARE_TOL`); never by "certainly after, excused outright" (that excused real gaps when an
empty auxiliary account's stamp lagged). A NULL, unreadable, unpaired or hand-entered stamp keeps the
anchor at `captured_at` (the tight side). The Robinhood leg and F-323's "Not protected" lines come from
the same verdict, so they cannot disagree.

Pure: no clock (callers pass `now`), no I/O, no Streamlit. Never raises; every function returns its
quiet value (None = couldn't check, an empty container = checked and none, populated = firing). Plain
text: no `$`, `**` or HTML. Counts go through the caller's `fmt` (🙈 Hide values). No threshold lives
here: `BROKER_FRAME_PAIR_MAX_MINUTES` and `BROKER_DRIFT_SHARE_TOL` are imported from constants.
Decision-bearing (a `_GATE_FILES` member).
"""
from __future__ import annotations

import pandas as pd

from stock_analyzer import broker_connection, broker_qty_check, broker_sync, cash_as_of, sync_timing
from stock_analyzer.broker_frame import BROKER_CASH_NOTE
from stock_analyzer.constants import BROKER_FRAME_PAIR_MAX_MINUTES
from stock_analyzer.daily_pnl import _is_split

KIND_CAPTURE = "capture"
KIND_PRIMARY = "primary_refresh"

WHY_HOLDINGS_UNREAD = "holdings_unread"
WHY_TRADES_UNREAD = "trades_unread"
WHY_BAD_TICKER = "bad_ticker"
WHY_TRADES_ROW_UNREADABLE = "trades_row_unreadable"

CHECK_HELD_UNREAD = "held_unread"

BASIS_JOURNAL_ONLY = "journal_only"
BASIS_JOURNAL_ROBINHOOD = "journal_plus_robinhood"

_FLAGGED_CAVEATS = ("disabled", "stale")
_COLLECTIONS = (list, tuple, set, frozenset)

# Q4 wording (owner 2026-12-30, "the spec's wording"; every banner says "buy or add" because the hold
# also empties Grow Today's add list; both journal-row causes point at 📒 Trade Journal, F5).
HOLD_LINES = {
    WHY_BAD_TICKER: ("🔍 No new buy or add today: a holdings row has no readable ticker, so the app "
                     "can't tell which names you already hold. Fix that row in 📒 Trade Journal."),
    WHY_HOLDINGS_UNREAD: "🔍 No new buy or add today: your holdings couldn't be read.",
    WHY_TRADES_UNREAD: ("🔍 No new buy or add today: your trade journal couldn't be read, so the app "
                        "can't tell which names you bought today."),
    WHY_TRADES_ROW_UNREADABLE: ("🔍 No new buy or add today: a trade in your journal has no readable "
                                "date, share count or price, so the app can't tell which names you "
                                "bought today. Fix that row in 📒 Trade Journal."),
}
_HOLD_REASONS = {
    WHY_BAD_TICKER: ("a holdings row has no readable ticker, so the app can't tell which names "
                     "you already hold"),
    WHY_HOLDINGS_UNREAD: "your holdings couldn't be read",
    WHY_TRADES_UNREAD: "your trade journal couldn't be read",
    WHY_TRADES_ROW_UNREADABLE: ("a trade in your journal has no readable date, share count or "
                                "price, so the app can't tell which names you bought today"),
}
_HOLD_CLEARS = {
    WHY_BAD_TICKER: "when that holdings row is fixed",
    WHY_HOLDINGS_UNREAD: "when your holdings can be read again",
    WHY_TRADES_UNREAD: "when the trade journal can be read again",
    WHY_TRADES_ROW_UNREADABLE: "when that journal row is fixed",
}
# The engine note for each cause (the Watchlist's early return and its journal-row branch).
_WATCHLIST_ERRORS = {
    WHY_BAD_TICKER: ("a holdings row has no readable ticker; every Watchlist name is held until "
                     "it's fixed (fix that row in the Trade Journal)"),
    WHY_HOLDINGS_UNREAD: "holdings couldn't be read; every Watchlist name is held",
    WHY_TRADES_UNREAD: "trades unavailable; suppressing all entries",
    WHY_TRADES_ROW_UNREADABLE: ("a trade in your journal has no readable date, share count or price; "
                                "suppressing all entries until that row is fixed"),
}


def watchlist_error(why) -> str:
    """The engine note for an unreadable held set, one text per cause (never one text for all)."""
    return _WATCHLIST_ERRORS.get(why, _WATCHLIST_ERRORS[WHY_HOLDINGS_UNREAD])


# ── small helpers ────────────────────────────────────────────────────────────

def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def alias(ticker) -> str:
    """The other "."/"-" spelling of a ticker (BRK.B <-> BRK-B): the FIRST "." or "-" is swapped.
    A name with neither returns itself (upper-cased, stripped). Never raises."""
    try:
        t = _norm(ticker)
        for i, ch in enumerate(t):
            if ch in ".-":
                return t[:i] + ("-" if ch == "." else ".") + t[i + 1:]
        return t
    except Exception:
        return ""


def entry_any(tmap, ticker) -> "dict | None":
    """`broker_qty_check.entry_for(tmap, ticker)`, else the entry under the ticker's other "."/"-"
    spelling. `ticker_map` is keyed by Robinhood's own spelling, so a candidate "BRK-B" against a map
    keyed "BRK.B" finds it here. `entry_for` itself stays exact-key (the sell cards). A name with no
    "." or "-" gets no alias lookup. None for no entry or any malformed input."""
    try:
        e = broker_qty_check.entry_for(tmap, ticker)
        if e is not None:
            return e
        a = alias(ticker)
        if a and a != _norm(ticker):
            return broker_qty_check.entry_for(tmap, a)
        return None
    except Exception:
        return None


def _utc(x) -> "pd.Timestamp | None":
    try:
        if x is None or isinstance(x, bool):
            return None
        t = pd.to_datetime(x, utc=True, errors="coerce", format="ISO8601")
        return None if t is None or pd.isna(t) else t
    except Exception:
        return None


# ── the anchor and the excusal (R2-1) ────────────────────────────────────────

def anchor(captured_at, conn, cash_rec, pair_max_minutes) -> dict:
    """`{"at": aware UTC Timestamp | None, "kind": "capture" | "primary_refresh"}`.

    "primary_refresh" (FLAGGED) only when ALL four hold: the connection verdict's `caveat` is
    "disabled" / "stale"; the cash row carries the broker cash note and a readable `broker_as_of`
    (the PRIMARY account's SnapTrade holdings stamp, `cash_as_of.AS_OF_KEY`; a bare date is not a
    stamp); the cash row is from the same broker sync as the snapshot (`|updated_at - captured_at|` at
    most `pair_max_minutes`, inclusive, as `broker_frame` pairs them); and `broker_as_of` is strictly
    before `captured_at`. Anything else (including a NULL, unreadable, unpaired or hand-entered stamp
    and an unknown connection) anchors on `captured_at`. An unparseable `captured_at` gives
    `{"at": None, "kind": "capture"}`. Never raises."""
    try:
        cap = _utc(captured_at)
        if cap is None:
            return {"at": None, "kind": KIND_CAPTURE}
        base = {"at": cap, "kind": KIND_CAPTURE}
        caveat = conn.get("caveat") if isinstance(conn, dict) else None
        if caveat not in _FLAGGED_CAVEATS:
            return base
        if not isinstance(cash_rec, dict) or str(cash_rec.get("note") or "").strip() != BROKER_CASH_NOTE:
            return base
        stamp = cash_as_of._ts(cash_rec.get(cash_as_of.AS_OF_KEY))
        if stamp is None:
            return base
        upd = _utc(cash_rec.get("updated_at"))
        pm = pair_max_minutes
        if upd is None or isinstance(pm, bool) or not isinstance(pm, (int, float)) or pm < 0:
            return base
        if abs((cap - upd).total_seconds()) > float(pm) * 60.0:
            return base
        if not stamp < cap:
            return base
        return {"at": stamp, "kind": KIND_PRIMARY}
    except Exception:
        return {"at": None, "kind": KIND_CAPTURE}


def excuses(trades_df, anc) -> dict:
    """`{"certain": [TICKER], "untimed": {TICKER: net signed shares}}`: what the journal can explain
    of a drift gap against the anchor.

    kind "capture": `broker_sync.drift_excuses(trades_df, anc["at"])`, unchanged. kind
    "primary_refresh" (FLAGGED): EXACT net shares only. `certain` = the tickers with a SPLIT row after
    or undetermined against the anchor (a split stays certain, as `drift_excuses` treats it);
    `untimed` = per other ticker the net BUY+/SELL- shares of its rows after OR undetermined against
    the anchor (`classify_vs_sync` `after_by_ticker` + `unknown_by_ticker`), which
    `decide_drift_banner` excuses only when the app-minus-Robinhood gap equals it within
    `BROKER_DRIFT_SHARE_TOL`. A None frame or anchor, or a failed classification, explains nothing
    away. Never raises."""
    empty = {"certain": [], "untimed": {}}
    try:
        at = anc.get("at") if isinstance(anc, dict) else None
        if trades_df is None or at is None:
            return empty
        if anc.get("kind") != KIND_PRIMARY:
            return broker_sync.drift_excuses(trades_df, at)
        cls = sync_timing.classify_vs_sync(trades_df, at)
        if cls is None:
            return empty
        split: set = set()
        if "ticker" in trades_df.columns and "action" in trades_df.columns:
            codes = sync_timing.row_codes(trades_df, at)
            if codes is not None and len(codes):
                import numpy as np
                pos = np.flatnonzero(np.isin(codes, (sync_timing.AFTER, sync_timing.UNKNOWN)))
                sub = trades_df.iloc[pos]
                for tk, act in zip(sub["ticker"], sub["action"]):
                    tk = _norm(tk)
                    if tk and _is_split(act):
                        split.add(tk)
        net: dict = {}
        for bucket in ("after_by_ticker", "unknown_by_ticker"):
            rows = cls.get(bucket)
            for t, v in (rows.items() if isinstance(rows, dict) else ()):
                tk = _norm(t)
                if tk and tk not in split:
                    net[tk] = net.get(tk, 0.0) + float(v["net_shares"])
        return {"certain": sorted(split), "untimed": net}
    except Exception:
        return empty


def drift_verdict(snapshot, holdings_df, trades_df, conn, cash_rec, now, stale_hours, *,
                  price_map=None, pair_max_minutes=BROKER_FRAME_PAIR_MAX_MINUTES) -> dict:
    """The ONE app-vs-Robinhood drift verdict for every buy-side and F-323 site:
    `broker_sync.decide_drift_banner(snapshot, holdings_df, now, stale_hours, price_map=price_map,
    recent_trade_tickers=ex["certain"], untimed_trade_shares=ex["untimed"])` laid over by
    `broker_connection.caveat_drift(., conn)`, with two additive keys: `positions_as_of` (the anchor,
    ISO, None when unknown) and `anchor_kind` ("capture" | "primary_refresh"). While the connection is
    not flagged it equals HEAD's verdict exactly (every key). An internal error gives
    `{"state": "unknown", "reason": "check_failed"}`. Never raises."""
    try:
        cap = snapshot.get("captured_at") if isinstance(snapshot, dict) else None
        anc = anchor(cap, conn, cash_rec, pair_max_minutes)
        ex = excuses(trades_df, anc)
        v = broker_sync.decide_drift_banner(
            snapshot, holdings_df, now, stale_hours, price_map=price_map,
            recent_trade_tickers=ex["certain"], untimed_trade_shares=ex["untimed"])
        v = broker_connection.caveat_drift(v, conn)
        out = dict(v) if isinstance(v, dict) else {"state": "unknown", "reason": "check_failed"}
        at = anc.get("at")
        out["positions_as_of"] = None if at is None else at.isoformat()
        out["anchor_kind"] = anc.get("kind", KIND_CAPTURE)
        return out
    except Exception:
        return {"state": "unknown", "reason": "check_failed",
                "positions_as_of": None, "anchor_kind": KIND_CAPTURE}


# ── the held set ─────────────────────────────────────────────────────────────

def robinhood_only(tmap) -> "frozenset | None":
    """The names Robinhood holds that the journal doesn't (`broker_qty_check.unprotected` of the
    verdict's map), plus each name's other "."/"-" spelling. None = not checked (a None / non-dict
    map); frozenset() = checked, none. Never raises."""
    try:
        if not isinstance(tmap, dict):
            return None
        out: set = set()
        for u in broker_qty_check.unprotected(tmap):
            t = _norm(u.get("ticker"))
            if t:
                out.add(t)
                out.add(alias(t))
        return frozenset(out)
    except Exception:
        return None


def held_for_buys(holding_tickers, bought_today, robinhood, rows_unreadable=False) -> dict:
    """`{"held", "robinhood_only", "basis", "why", "n_journal", "n_today"}`.

    held = holdings U keys(bought_today) U robinhood, upper-cased (the SAME semantics as
    `watchlist_lane.lane_held_set`). `held` is None (and `why` one of "holdings_unread",
    "trades_unread", "bad_ticker", checked in that order) when `holding_tickers` isn't a list / tuple /
    set / frozenset, `bought_today` isn't a dict (`daily_budget.buys_on_et_day`), or any ticker isn't a
    string. A non-dict `bought_today` is "trades_unread" (the journal couldn't be read), or
    "trades_row_unreadable" when the caller says the journal WAS read but a row in it can't be totalled
    (`rows_unreadable`). A None `robinhood` leg (not checked) never makes `held` None: the journal set stands and
    `basis` is "journal_only". `robinhood_only` is the Robinhood names the journal does NOT hold (None
    when the leg is unread). Invariants: held >= holdings U today's buys, and held minus that is a
    subset of `robinhood`. Never raises."""
    none = {"held": None, "robinhood_only": None, "basis": None, "n_journal": None, "n_today": None}
    try:
        if not isinstance(holding_tickers, _COLLECTIONS):
            return {**none, "why": WHY_HOLDINGS_UNREAD}
        if not isinstance(bought_today, dict):
            return {**none, "why": WHY_TRADES_ROW_UNREADABLE if rows_unreadable else WHY_TRADES_UNREAD}
        names = list(holding_tickers) + list(bought_today.keys())
        if any(not isinstance(t, str) for t in names):
            return {**none, "why": WHY_BAD_TICKER}
        journal = {t for t in (_norm(x) for x in holding_tickers) if t}
        today = {t for t in (_norm(x) for x in bought_today.keys()) if t} - journal
        base = journal | today
        if isinstance(robinhood, (set, frozenset)):
            rh = frozenset(_norm(t) for t in robinhood if _norm(t))
            return {"held": frozenset(base | rh), "robinhood_only": frozenset(rh - base),
                    "basis": BASIS_JOURNAL_ROBINHOOD, "why": None,
                    "n_journal": len(journal), "n_today": len(today)}
        return {"held": frozenset(base), "robinhood_only": None, "basis": BASIS_JOURNAL_ONLY,
                "why": None, "n_journal": len(journal), "n_today": len(today)}
    except Exception:
        return {**none, "why": WHY_HOLDINGS_UNREAD}


def held_known(holding_tickers, robinhood) -> "frozenset | None":
    """holdings U Robinhood-only names, for a surface that has no trades read (capture tags, the
    Watchlist page's override). None when the holdings aren't a collection of strings. A None
    `robinhood` leaves the holdings alone. Never raises."""
    try:
        if not isinstance(holding_tickers, _COLLECTIONS):
            return None
        if any(not isinstance(t, str) for t in holding_tickers):
            return None
        out = {t for t in (_norm(x) for x in holding_tickers) if t}
        if isinstance(robinhood, (set, frozenset)):
            out |= {_norm(t) for t in robinhood if _norm(t)}
        return frozenset(out)
    except Exception:
        return None


def held_state(snapshot, holdings_df, trades_df, conn, cash_rec, now, stale_hours, *,
               holding_tickers, bought_today, price_map=None, rows_unreadable=False) -> dict:
    """The whole chain in one call, for every caller that builds the held set from a snapshot:
    `{"verdict": drift_verdict(...), "tmap": ticker_map(verdict), "held": held_for_buys(...)}`.
    `trades_df` feeds only the verdict's excusal (None = nothing excused); `bought_today` is
    `daily_budget.buys_on_et_day`'s dict (None = the journal couldn't be read). Never raises."""
    try:
        v = drift_verdict(snapshot, holdings_df, trades_df, conn, cash_rec, now, stale_hours,
                          price_map=price_map)
        tmap = broker_qty_check.ticker_map(v)
        held = held_for_buys(holding_tickers, bought_today, robinhood_only(tmap), rows_unreadable)
        return {"verdict": v, "tmap": tmap, "held": held}
    except Exception:
        return {"verdict": None, "tmap": None,
                "held": held_for_buys(holding_tickers, bought_today, None, rows_unreadable)}


# ── the Grow Today hold ──────────────────────────────────────────────────────

def grow_hold(why, tone_hold=None) -> dict:
    """Grow Today's whole-day hold dict for an unreadable held set (strings only: JSON-safe), modelled
    on `journal_read.grow_hold`. `why` is `held_for_buys`'s "holdings_unread" / "bad_ticker" /
    "trades_unread" / "trades_row_unreadable" (anything else reads as "holdings_unread"). A `tone_not_today` `tone_hold` is merged:
    the banner names both conditions and the session / phase are copied. Never raises."""
    key = why if why in HOLD_LINES else WHY_HOLDINGS_UNREAD
    clears = _HOLD_CLEARS[key]
    session = None
    extra: dict = {}
    banner = HOLD_LINES[key]
    try:
        if isinstance(tone_hold, dict) and tone_hold.get("check") == "tone_not_today":
            t_clears = tone_hold.get("clears_when")
            if t_clears:
                clears = f"{clears}, and {t_clears}"
                banner = f"{banner} They return {clears}."
            session = tone_hold.get("session")
            if tone_hold.get("phase"):
                extra = {"phase": tone_hold["phase"]}
    except Exception:
        pass
    return {"check": CHECK_HELD_UNREAD, "reason": _HOLD_REASONS[key], "clears_when": clears,
            "banner": banner, "session": session, "held_why": key, **extra}


# ── what the surfaces say ────────────────────────────────────────────────────

def email_names(candidates, held_result, journal_held=None) -> "list[str]":
    """The names an email footer may mention: this run's CANDIDATES (a list of tickers, the names a
    lane would have offered with the journal-only held set) that the Robinhood leg alone removed
    (`held_result["robinhood_only"]`, minus `journal_held` when given). Upper-cased, de-duplicated,
    in candidate order. [] for an unread leg or any malformed input. Never raises."""
    try:
        rh = held_result.get("robinhood_only") if isinstance(held_result, dict) else None
        if not isinstance(rh, (set, frozenset)) or not rh:
            return []
        jh = {_norm(t) for t in journal_held} if isinstance(journal_held, _COLLECTIONS) else set()
        out: list = []
        for c in (candidates or []):
            t = _norm(c)
            if t and t in rh and t not in jh and t not in out:
                out.append(t)
        return out
    except Exception:
        return []


def _as_of_text(entry, positions_as_of, anchor_kind) -> str:
    """"at Mon Dec 28, 9:02 AM ET" (the capture; "(not re-checked since)" when stale), or under a
    primary_refresh anchor "SnapTrade's last Robinhood refresh, Mon Dec 28, 9:02 AM ET". Never says
    "today" or "this morning" about the snapshot."""
    if anchor_kind == KIND_PRIMARY:
        label = broker_qty_check.snapshot_label(positions_as_of)
        if label:
            return f"SnapTrade's last Robinhood refresh, {label}"
    return broker_qty_check._when(entry)


def _rh_only_entry(tmap, ticker):
    e = entry_any(tmap, ticker)
    if not isinstance(e, dict) or e.get("case") != broker_qty_check.CASE_RH_ONLY:
        return None
    rh = broker_qty_check._num(e.get("rh"))
    return None if rh is None else (e, rh)


def email_lines(names, tmap, *, fmt=None, positions_as_of=None) -> "list[str]":
    """One footer line per name (a Robinhood-only name with a readable count in `tmap`, looked up by
    `entry_any`; the line carries the candidate's own spelling): "Not a new buy: {T}. Robinhood showed
    {n} shares ({as of}) that your journal doesn't have. Log the buy in 📒 Trade Journal; its add, stop
    and sell calls start then." Pass `positions_as_of` ONLY under a primary_refresh anchor (it words the
    as-of as "SnapTrade's last Robinhood refresh, ..."); None = the capture time. A name with no such
    entry gets no line. Never raises."""
    out: list = []
    try:
        kind = KIND_PRIMARY if positions_as_of else KIND_CAPTURE
        for n in (names or []):
            t = _norm(n)
            hit = _rh_only_entry(tmap, t) if t else None
            if hit is None:
                continue
            entry, rh = hit
            out.append(
                f"Not a new buy: {t}. Robinhood showed {broker_qty_check._count(rh, fmt)} "
                f"{broker_qty_check._shares_word(rh, fmt)} "
                f"({_as_of_text(entry, positions_as_of, kind)}) that your journal doesn't have. "
                f"Log the buy in 📒 Trade Journal; its add, stop and sell calls start then.")
    except Exception:
        return out
    return out


def page_line(ticker, tmap, *, positions_as_of=None, anchor_kind=KIND_CAPTURE, fmt=None,
              mode="watchlist") -> "str | None":
    """The decision line a page states for a Robinhood-only name, or None.

    mode "watchlist" (📋 Watchlist): "{T}: not a new buy. Robinhood showed {n} shares of {T} ({as of})
    that your journal doesn't have. Log the buy in 📒 Trade Journal; its add, stop and sell calls
    start then." mode "analysis" (📈 Analysis held path): "🔍 No add decision: Robinhood showed {n}
    shares of {T} ({as of}) that your journal doesn't have. Log the buy in 📒 Trade Journal first."
    The entry is looked up by `entry_any`; {T} is the caller's spelling. Under `anchor_kind`
    "primary_refresh" the as-of is "SnapTrade's last Robinhood refresh, {positions_as_of}". Never raises."""
    try:
        t = _norm(ticker)
        hit = _rh_only_entry(tmap, t) if t else None
        if hit is None:
            return None
        entry, rh = hit
        count = f"{broker_qty_check._count(rh, fmt)} {broker_qty_check._shares_word(rh, fmt)}"
        when = _as_of_text(entry, positions_as_of, anchor_kind)
        if mode == "analysis":
            return (f"🔍 No add decision: Robinhood showed {count} of {t} ({when}) that your "
                    f"journal doesn't have. Log the buy in 📒 Trade Journal first.")
        return (f"{t}: not a new buy. Robinhood showed {count} of {t} ({when}) that your "
                f"journal doesn't have. Log the buy in 📒 Trade Journal; its add, stop and sell "
                f"calls start then.")
    except Exception:
        return None


def footer_as_of(verdict) -> "str | None":
    """The `positions_as_of` to hand `email_lines`: the verdict's anchor stamp ONLY under a
    primary_refresh anchor, else None (the capture time then comes from each entry)."""
    try:
        if isinstance(verdict, dict) and verdict.get("anchor_kind") == KIND_PRIMARY:
            v = verdict.get("positions_as_of")
            return v if isinstance(v, str) and v else None
        return None
    except Exception:
        return None


def log_line(held_result, verdict, conn) -> str:
    """The one cron log line per build, e.g. "held for buys: journal 14 + today 0 + Robinhood-only 1
    (MRNA) anchor=primary_refresh Mon Dec 28, 9:02 AM ET [connection: stale]", or "Robinhood unread:
    journal only", or "held for buys: unread (holdings_unread)". Counts only; no id or amount.
    Never raises."""
    try:
        if not isinstance(held_result, dict) or held_result.get("held") is None:
            why = held_result.get("why") if isinstance(held_result, dict) else None
            return f"held for buys: unread ({why or 'unknown'})"
        rh = held_result.get("robinhood_only")
        if rh is None:
            return "Robinhood unread: journal only"
        # Each name once: an alias spelling of a listed name is not a second name.
        shown: list = []
        for t in sorted(rh):
            if alias(t) not in shown:
                shown.append(t)
        kind = verdict.get("anchor_kind") if isinstance(verdict, dict) else None
        label = broker_qty_check.snapshot_label(
            verdict.get("positions_as_of") if isinstance(verdict, dict) else None)
        caveat = conn.get("caveat") if isinstance(conn, dict) else None
        return (f"held for buys: journal {held_result.get('n_journal')} + today "
                f"{held_result.get('n_today')} + Robinhood-only {len(shown)}"
                + (f" ({', '.join(shown)})" if shown else "")
                + f" anchor={kind or KIND_CAPTURE}" + (f" {label}" if label else "")
                + (f" [connection: {caveat}]" if caveat else ""))
    except Exception:
        return "held for buys: unread (log_failed)"


def failure_line(payload) -> "str | None":
    """The cron failure line when the run's held set couldn't be built (`payload["held_check"]["why"]`
    is set), else None. Keyed on `held_check`, not on `diag.entry_hold`: a bear-day run returns before
    the held hold, and the lane is still failed. Like `journal_read.failure_line`: no readable set is
    a failed lane, not a quiet one. Never raises."""
    try:
        hc = payload.get("held_check") if isinstance(payload, dict) else None
        why = hc.get("why") if isinstance(hc, dict) else None
        if not why:
            return None
        reason = _HOLD_REASONS.get(why, "the names you hold couldn't be read")
        return f"held_unread: {reason} — no buy-list or intraday pick this run"
    except Exception:
        return None

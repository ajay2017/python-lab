"""What the sector scan and the movers scan actually READ, and what to say about the rest
(batch 2 "buys that never surface", chunk C2c; docs/plans/batch-2-buys-surface.md).

`scanner.scan_sectors` and `scanner.scan_movers_checked` attach a read record to their frame
(`DataFrame.attrs`). A ticker Yahoo dropped, one with too little history, one that stopped
trading: none of them shows in a ranking, so a name that never surfaced used to read the same
as a name that was checked and didn't qualify. This module turns the record, and the frame
itself, into the lines the Scanner page and Grow Today show. Every line states the call
("no momentum call on these" on the Scanner, "no Grow Today pick from these today" on Grow), never
a bare disclaimer.

Pure: no Streamlit, no database, no network, no clock. Plain text only (no HTML); a `$` is
escaped for `st.caption` / markdown. Every function returns a safe value for None, garbage
and empty input and never raises.

The record is FRAGILE (pandas 2.3.3): boolean indexing, `relabel`, `to_json` and `concat` can
drop `DataFrame.attrs`, and a cron frame comes back through `read_json` with none. So every
consumer goes through `read_record`, and a missing attr means "this saved scan doesn't record
why", never "all read". `sector_view` does not depend on the record to name a missing name:
expected names minus ranked names is the list, the attrs only add the reason.

The record fields (`read_record`), each None when the frame didn't record it:
    requested          int   - tickers asked for
    requested_tickers  list  - the de-duplicated request list, in order (sector scan only)
    read               int   - tickers with a current bar AND a one-session day move (movers
                               scan only; a name whose last two closes aren't adjacent
                               sessions is `gapped`, not read)
    unread             list  - requested tickers whose price slice was missing / empty
    unscored           list  - read, but under 30 bars so no score (sector scan only)
    stale              list  - [{"ticker", "last_bar"}] (last_bar an ISO date or None); the
                               sector scan's names more than `ROSTER_STALE_MAX_SESSIONS`
                               sessions behind (with a date), the movers scan's names one
                               session behind (a plain ticker list: last_bar None)
    gapped             list  - movers scan only: tickers whose last two valid closes are not
                               adjacent NYSE sessions (a Yahoo hole), in request order
                               (IndexDayChangeSiblings)
    gap_missing        list  - the ISO dates of the sessions the gapped names lack, sorted
    download_failed    bool  - `yf.download` itself raised
"""
from __future__ import annotations

import math
import numbers
from datetime import date, datetime

import numpy as np
import pandas as pd

from stock_analyzer import trend_hold
from stock_analyzer.constants import MOVER_MIN_DAY_GAIN_PCT, SCAN_UNREAD_OUTAGE_FRAC

# Cache plumbing, NOT policy (Q3, owner 2026-12-20; the `_SCAN_REHYDRATE_TTL_S` precedent):
# a movers read that covers at least this percent of the names asked for is cached the long
# time (30 minutes); anything under it is cached the short time (5 minutes), so a partial
# read is retried soon. It decides nothing the owner reads: the page states every shortfall
# ("checked X of Y; no call on the rest") whatever this value is. An integer percent so the
# comparison is exact (no float 0.9 * N rounding).
MOVERS_CACHE_LONG_MIN_READ_PCT = 90

_REASON_UNREAD = "couldn't be read"
_REASON_UNSCORED = "couldn't be scored (too little history or unusable data)"
_REASON_UNRECORDED = "this saved scan doesn't record why"
_REASON_NOT_IN_SCAN = "not in this saved scan (🔍 Scan Now adds your watchlist)"
_REASON_NOT_IN_SCAN_LATE = "not in this scan (added after it ran; 🔍 Scan Now adds it)"
_REASON_NOT_IN_SCAN_GROW = ("not in this scan (added to the sector list after it ran, "
                            "or the scan didn't read the list)")
_REASON_STALE_NO_DATE = "no recent price bar"

_NOT_CHECKED_TEXT = (
    "⚠️ Breakout movers not checked: the discovery list's day moves couldn't be read, "
    "so no breakout mover is in today's picks. The Brief's next refresh retries it "
    "(🔄 Refresh Signals retries it at once)."
)

_UNRECORDED_TEXT = (
    "Breakout movers: this run didn't record how many discovery names were read, "
    "so the discovery list isn't counted as screened.")

SURFACE_SCANNER = "scanner"
SURFACE_GROW = "grow"

_RECORD_KEYS = ("requested", "requested_tickers", "read", "unread", "unscored", "stale",
                "gapped", "gap_missing", "download_failed")


# ── small helpers ────────────────────────────────────────────────────────────

def _esc(text: str) -> str:
    """`$` would render as LaTeX in `st.caption` / markdown."""
    return text.replace("$", "\\$")


def _tkr(x) -> str:
    """A ticker symbol, upper-cased; "" for None, NaN, a bool or empty text."""
    if x is None or isinstance(x, bool):
        return ""
    if isinstance(x, float) and math.isnan(x):
        return ""
    return str(x).strip().upper()


def _tickers(values) -> "list[str] | None":
    """An order-preserving, de-duplicated ticker list from a list / tuple / set / Index /
    Series / array; None when `values` isn't a collection (not recorded)."""
    try:
        if values is None or isinstance(values, (str, bytes, dict)):
            return None
        if isinstance(values, (set, frozenset)):
            values = sorted(values, key=str)
        out: list[str] = []
        seen: set[str] = set()
        for v in list(values):
            t = _tkr(v)
            if t and t not in seen:
                seen.add(t)
                out.append(t)
        return out
    except Exception:
        return None


def _count(v) -> "int | None":
    """A non-negative whole number, else None (bool, NaN, text and negatives are not counts)."""
    try:
        if isinstance(v, bool) or not isinstance(v, numbers.Real):
            return None
        f = float(v)
        if math.isnan(f) or math.isinf(f) or f < 0 or f != int(f):
            return None
        return int(f)
    except Exception:
        return None


def _iso(v) -> "str | None":
    """An ISO date string from a date / datetime / Timestamp / ISO string; else None."""
    try:
        if v is None:
            return None
        if isinstance(v, str):
            return date.fromisoformat(v.strip()[:10]).isoformat()
        if isinstance(v, datetime):
            return v.date().isoformat()
        if isinstance(v, date):
            return v.isoformat()
        if isinstance(v, pd.Timestamp):
            return v.date().isoformat()
    except Exception:
        return None
    return None


def _stale_list(values) -> "list[dict] | None":
    """`[{"ticker", "last_bar"}]` from dicts or plain tickers; None when not a collection."""
    try:
        if values is None or isinstance(values, (str, bytes, dict)):
            return None
        out: list[dict] = []
        seen: set[str] = set()
        for v in list(values):
            if isinstance(v, dict):
                t, lb = _tkr(v.get("ticker")), _iso(v.get("last_bar"))
            else:
                t, lb = _tkr(v), None
            if t and t not in seen:
                seen.add(t)
                out.append({"ticker": t, "last_bar": lb})
        return out
    except Exception:
        return None


def _iso_list(values) -> "list[str] | None":
    """A sorted, de-duplicated list of ISO dates from a collection of dates / ISO strings; None
    when `values` isn't a collection (not recorded)."""
    try:
        if values is None or isinstance(values, (str, bytes, dict)):
            return None
        return sorted({d for d in (_iso(v) for v in list(values)) if d is not None})
    except Exception:
        return None


def _frame_tickers(df) -> "list[str]":
    """The tickers a scan frame ranked (its "Ticker" column); [] for anything else."""
    try:
        if isinstance(df, pd.DataFrame) and "Ticker" in df.columns:
            return _none_is_empty(_tickers(df["Ticker"].tolist()))
    except Exception:
        pass
    return []


def _none_is_empty(v) -> list:
    """An explicit None check (not `or []`): None = not recorded, read here as no names."""
    return [] if v is None else v


def _norm_set(values) -> "set[str]":
    return set(_none_is_empty(_tickers(values)))


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


# ── the read record ──────────────────────────────────────────────────────────

def read_record(df) -> "dict | None":
    """The scan frame's read record, normalised and JSON-safe; None when the frame is None /
    not a DataFrame / carries no usable attrs (a cron `read_json` frame, a hydrated cache, a
    frame whose attrs a pandas op dropped). A field the frame didn't record is None, never an
    empty list: None = not recorded, [] = recorded and none. Never raises."""
    try:
        if not isinstance(df, pd.DataFrame):
            return None
        attrs = df.attrs
        if not isinstance(attrs, dict) or not attrs:
            return None
        rec = {
            "requested": _count(attrs.get("requested")),
            "requested_tickers": _tickers(attrs.get("requested_tickers")),
            "read": _count(attrs.get("read")),
            "unread": _tickers(attrs.get("unread")),
            "unscored": _tickers(attrs.get("unscored")),
            "stale": _stale_list(attrs.get("stale")),
            "gapped": _tickers(attrs.get("gapped")),
            "gap_missing": _iso_list(attrs.get("gap_missing")),
            "download_failed": (bool(attrs.get("download_failed"))
                                if isinstance(attrs.get("download_failed"), (bool, np.bool_))
                                else False),
        }
        if all(rec[k] is None for k in _RECORD_KEYS[:-1]) and not rec["download_failed"]:
            return None
        return rec
    except Exception:
        return None


def _as_record(x) -> "dict | None":
    """Accept a `read_record` dict, a raw attrs dict, or a frame; return a normalised record."""
    try:
        if isinstance(x, pd.DataFrame):
            return read_record(x)
        if not isinstance(x, dict) or not x:
            return None
        stub = pd.DataFrame()
        stub.attrs.update(x)
        return read_record(stub)
    except Exception:
        return None


# ── the sector scan (Scanner page, Grow Today) ───────────────────────────────

def _safe_sector(has_record: bool = False) -> dict:
    return {"state": "no_scan", "not_ranked": [], "n_expected": 0, "n_ranked": 0,
            "line": None, "has_record": has_record}


def sector_view(df, *, universe_all, watchlist=None, held=None,
                surface: str = SURFACE_SCANNER) -> dict:
    """Which names the sector scan did NOT rank, why, and the one line that says the call.

    `df` is the UNFILTERED scan frame (`scanner_results`); `universe_all` the sector
    universe's tickers; `watchlist` / `held` the owner's names; `surface` "scanner" or "grow".

    Expected = the record's `requested_tickers`, else `universe_all` (plus any name the
    record itself names as unread / unscored / stale). Not ranked = expected minus the
    frame's "Ticker" column, in order. Reasons, first match wins: not trading since <date> /
    couldn't be read / couldn't be scored (too little history or unusable data) / this saved
    scan doesn't record why.
    The Scanner also names the watchlist-only names (watchlist minus the universe) that the
    frame doesn't rank and the scan didn't ask for: "not in this saved scan" (it can't tell which
    scan produced an attrs-less frame, so it doesn't say). Grow expects `requested_tickers`
    plus every universe name the scan never asked for (those read "not in this scan"), leaves
    held names out (it reads their bundles itself) and never names a watchlist-only extra. The
    Scanner expects only `requested_tickers` of a recorded frame (it can't tell a deselected
    sector from a late add). Tags put the watchlist names first, then the held ones.

    Returns {"state": "all_ranked" | "some_not_ranked" | "no_scan", "not_ranked":
    [{"ticker", "why", "reason", "tags", "last_bar"}], "n_expected", "n_ranked", "line",
    "has_record"}. `why` is one of unread / unscored / stale / not_in_scan / unrecorded.
    "no_scan" = nothing to compare (no frame, or nothing expected: an empty request, or an
    attrs-less frame with an empty universe, which is "couldn't check", not clean): `line`
    None, never read as all_ranked. `all_ranked` is returned ONLY when at least one name is
    expected and every expected name is ranked. Row `ticker` / `reason` are `$`-escaped, like the line.
    """
    try:
        grow = surface == SURFACE_GROW
        if not isinstance(df, pd.DataFrame):
            return _safe_sector()
        rec = read_record(df)
        ranked = _frame_tickers(df)
        ranked_set = set(ranked)
        universe = _none_is_empty(_tickers(universe_all))
        wl = _none_is_empty(_tickers(watchlist))
        wl_set, held_set = set(wl), _norm_set(held)

        unread = set(_none_is_empty((rec or {}).get("unread")))
        unscored = set(_none_is_empty((rec or {}).get("unscored")))
        stale_by = {s["ticker"]: s["last_bar"]
                    for s in _none_is_empty((rec or {}).get("stale"))}
        req_tickers = (rec or {}).get("requested_tickers")

        if req_tickers is not None:
            expected = list(req_tickers)
        else:
            expected = list(universe)
        # A name the record itself says it couldn't rank is always named, even when the
        # universe was edited after the scan.
        exp_set = set(expected)
        for extra in (sorted(unread), sorted(unscored), list(stale_by)):
            for t in extra:
                if t not in exp_set:
                    exp_set.add(t)
                    expected.append(t)
        if grow:
            expected = [t for t in expected if t not in held_set]
        exp_set = set(expected)
        # Grow: every universe name the recorded scan never asked for is named too (a
        # watchlist-only scan, a universe resolve that failed at scan time, a late add).
        late_universe: set[str] = set()
        if grow and req_tickers is not None:
            for t in universe:
                if t not in exp_set and t not in held_set:
                    exp_set.add(t)
                    expected.append(t)
                    late_universe.add(t)

        # Scanner only: watchlist-only names the scan didn't ask for.
        late = False
        extras: list[str] = []
        if not grow:
            uni_set = set(universe)
            for t in wl:
                if t not in uni_set and t not in exp_set and t not in ranked_set:
                    extras.append(t)
            late = req_tickers is not None

        if not expected and not extras:
            return _safe_sector(rec is not None)

        rows: list[dict] = []
        for t in expected:
            if t in ranked_set:
                continue
            if t in late_universe and t not in unread and t not in unscored \
                    and t not in stale_by:
                why, lb, reason = "not_in_scan", None, _REASON_NOT_IN_SCAN_GROW
            elif t in stale_by:
                why = "stale"
                lb = stale_by[t]
                reason = f"not trading since {lb}" if lb else _REASON_STALE_NO_DATE
            elif t in unread:
                why, lb, reason = "unread", None, _REASON_UNREAD
            elif t in unscored:
                why, lb, reason = "unscored", None, _REASON_UNSCORED
            else:
                why, lb, reason = "unrecorded", None, _REASON_UNRECORDED
            rows.append({"ticker": t, "why": why, "reason": reason, "lb": lb})
        for t in extras:
            rows.append({"ticker": t, "why": "not_in_scan",
                         "reason": _REASON_NOT_IN_SCAN_LATE if late else _REASON_NOT_IN_SCAN,
                         "lb": None})

        for r in rows:
            tags = []
            if r["ticker"] in wl_set:
                tags.append("watchlist")
            if r["ticker"] in held_set:
                tags.append("held")
            r["tags"] = tags
        # watchlist names first, then held, then the rest; the scan's own order within a group
        rows.sort(key=lambda r: 0 if "watchlist" in r["tags"]
                  else 1 if "held" in r["tags"] else 2)
        not_ranked = [{"ticker": _esc(r["ticker"]), "why": r["why"], "reason": _esc(r["reason"]),
                       "tags": r["tags"], "last_bar": r["lb"]} for r in rows]

        n_expected = len(expected) + len(extras)
        n_ranked = sum(1 for t in expected if t in ranked_set)
        out = {"state": "all_ranked" if not not_ranked else "some_not_ranked",
               "not_ranked": not_ranked, "n_expected": n_expected, "n_ranked": n_ranked,
               "line": None, "has_record": rec is not None}
        if not_ranked:
            out["line"] = _sector_line(rows, n_expected, grow)
        return out
    except Exception:
        return _safe_sector()


def _sector_line(not_ranked: "list[dict]", n_expected: int, grow: bool) -> str:
    """`not_ranked` here is the raw (unescaped) rows; the one `_esc` is at the end."""
    call = "no Grow Today pick from these today" if grow else "no momentum call on these"
    k = len(not_ranked)
    groups: dict[str, list[str]] = {}
    for r in not_ranked:
        name = r["ticker"] + (f" ({', '.join(r['tags'])})" if r["tags"] else "")
        groups.setdefault(r["reason"], []).append(name)
    parts = [f"{reason[:1].upper()}{reason[1:]}: {', '.join(names)}."
             for reason, names in groups.items()]
    head = (f"{k} of {n_expected} {_plural(n_expected, 'name', 'names')} "
            f"{_plural(k, 'was', 'were')}n't ranked: {call}.")
    return _esc(f"{head} {' '.join(parts)}")


_EMPTY_SCAN_HEAD = "No momentum ranking this run: "
_EMPTY_SCAN_PRIOR = " The table below is from the last scan."


def empty_scan_line(df, *, retry: str, prior_shown: bool = False,
                    selectable: bool = True) -> str:
    """The one line an EMPTY sector-scan frame states: why there is no momentum ranking.

    `retry` is the caller's own button label ("🔍 Scan Now" on the Scanner, "🔄 Refresh
    Signals" on Home); it is `$`-escaped with the rest. `prior_shown` appends "The table below
    is from the last scan." to every case (an older frame stays on the page). `selectable`
    False is a caller with no selection control (🏠 Home scans the whole sector list, so an
    empty request there means the list resolved empty, not that the owner picked nothing).

    Always starts "No momentum ranking this run: ", then, first match wins:
      1. not a frame, or a frame with no read record, or a record that contradicts itself
         (`requested` differs from len(`requested_tickers`), or unread + unscored + stale
         doesn't equal `requested`) -> "the scan returned nothing and didn't record why;
         <retry> retries."
      2. `download_failed` -> "the price download failed, nothing was read; <retry> retries."
      3. nothing requested (`requested` 0 / an empty `requested_tickers`) -> "no stock was
         selected to scan." (no retry clause: a retry changes nothing); with `selectable`
         False -> "the scan list was empty; <retry> retries."
      4. otherwise -> "none of the N names could be ranked (u couldn't be read, s couldn't be
         scored, t not trading recently). <retry> retries." (the non-zero counts only)
    Never raises."""
    label = "the button"
    try:
        label = _esc(str(retry))
    except Exception:
        pass
    tail = _EMPTY_SCAN_PRIOR if prior_shown else ""
    case1 = (f"{_EMPTY_SCAN_HEAD}the scan returned nothing and didn't record why; "
             f"{label} retries.{tail}")
    try:
        rec = read_record(df)
        if rec is None:
            return case1
        if rec.get("download_failed"):
            return (f"{_EMPTY_SCAN_HEAD}the price download failed, nothing was read; "
                    f"{label} retries.{tail}")
        req_tickers = rec.get("requested_tickers")
        n = rec.get("requested")
        if n is None and req_tickers is not None:
            n = len(req_tickers)
        if n is not None and req_tickers is not None and n != len(req_tickers):
            return case1
        if n == 0:
            if not selectable:
                return f"{_EMPTY_SCAN_HEAD}the scan list was empty; {label} retries.{tail}"
            return f"{_EMPTY_SCAN_HEAD}no stock was selected to scan.{tail}"
        u = len(_none_is_empty(rec.get("unread")))
        s = len(_none_is_empty(rec.get("unscored")))
        t = len(_none_is_empty(rec.get("stale")))
        if not n or u + s + t != n:
            return case1
        parts = [txt for k, txt in ((u, f"{u} couldn't be read"),
                                    (s, f"{s} couldn't be scored"),
                                    (t, f"{t} not trading recently")) if k]
        return (f"{_EMPTY_SCAN_HEAD}none of the {n} {_plural(n, 'name', 'names')} could be "
                f"ranked ({', '.join(parts)}). {label} retries.{tail}")
    except Exception:
        return case1


# ── the movers scan (Grow Today) ─────────────────────────────────────────────

def movers_view(movers_checked, coverage, *, n_movers: "int | None" = None,
                when: str = "in the latest session") -> dict:
    """The movers lane's coverage state and the one line to show.

    `movers_checked`: True (the discovery download read prices; a quiet day counts), False
    (the download failed) or None (the lane didn't run). `coverage`: the `read_record` of the
    movers frame (None for an older memo / a frame whose attrs were dropped). `n_movers`: how
    many names cleared the gain bar, when the caller knows it. `when` words the session
    ("today" on a trading day).

    states: "not_run" (None: no line) / "not_checked" (False: today's "not checked" text) /
    "unrecorded" (True, no usable coverage: the discovery list is NOT counted as screened and
    the line says the count wasn't recorded) / "complete" (every requested name has a current
    bar: no line) / "partial" (names weren't read: counts, "no call on those").

    Returns {"state", "line", "discovery_screened", "discovery_n", "requested", "read",
    "unread", "stale", "gapped", "unread_names", "stale_names", "gapped_names"}.
    `discovery_screened` is True only when at least one discovery name was actually read.
    `gapped` (IndexDayChangeSiblings): names whose last two closes aren't adjacent sessions;
    a record that predates the field counts 0. Never raises."""
    out = {"state": "not_run", "line": None, "discovery_screened": False,
           "discovery_n": 0, "requested": None, "read": None, "unread": 0, "stale": 0,
           "gapped": 0, "unread_names": [], "stale_names": [], "gapped_names": []}
    try:
        if movers_checked is False:
            out.update(state="not_checked", line=_esc(_NOT_CHECKED_TEXT))
            return out
        if movers_checked is not True:
            return out
        rec = _as_record(coverage)
        req = rec.get("requested") if rec else None
        rd = rec.get("read") if rec else None
        if rec is None or req is None or rd is None or rd > req:
            out.update(state="unrecorded", line=_esc(_UNRECORDED_TEXT))
            return out
        unread_names = list(_none_is_empty(rec.get("unread")))
        stale_names = [s["ticker"] for s in _none_is_empty(rec.get("stale"))]
        gapped_names = list(_none_is_empty(rec.get("gapped")))     # legacy record: none
        y = req - rd
        if req != rd + len(unread_names) + len(stale_names) + len(gapped_names):
            # An inconsistent record (requested != read + unread + stale + gapped): the
            # counts would contradict each other, so none of it is trusted.
            out.update(state="unrecorded", line=_esc(_UNRECORDED_TEXT))
            return out
        out.update(requested=req, read=rd, unread=len(unread_names), stale=len(stale_names),
                   gapped=len(gapped_names), unread_names=unread_names,
                   stale_names=stale_names, gapped_names=gapped_names,
                   discovery_screened=rd > 0, discovery_n=rd)
        if y == 0 and not unread_names and not stale_names and not gapped_names:
            out["state"] = "complete"
            return out
        out["state"] = "partial"
        g = f"{MOVER_MIN_DAY_GAIN_PCT:g}"
        w = str(when or "").strip() or "in the latest session"
        nm = _count(n_movers)
        if rd == 0:
            head = "no discovery name was read"
        elif nm == 0:
            head = f"none of the {rd} discovery names read cleared +{g}% {w}"
        elif nm is not None:
            head = f"{nm} of the {rd} discovery names read cleared +{g}% {w}"
        else:
            head = f"the {rd} discovery names read were checked for a +{g}% move {w}"
        detail = []
        if stale_names:
            detail.append(f"{len(stale_names)} behind the newest bar")
        if unread_names:
            detail.append(f"{len(unread_names)} not returned")
        if gapped_names:
            detail.append(_gapped_detail(len(gapped_names), rec.get("gap_missing")))
        det = f" ({', '.join(detail)})" if detail else ""
        out["line"] = _esc(
            f"Breakout movers: {head}; {y} {_plural(y, 'was', 'were')}n't read{det}, "
            "no call on those; the next Brief refresh re-reads them "
            "(🔄 Refresh Signals at once).")
        return out
    except Exception:
        return {"state": "not_run", "line": None, "discovery_screened": False,
                "discovery_n": 0, "requested": None, "read": None, "unread": 0, "stale": 0,
                "gapped": 0, "unread_names": [], "stale_names": [], "gapped_names": []}


def _gapped_detail(n: int, gap_missing) -> str:
    """"3 with no close for Tue Dec 22" (the days the gapped names lack, when the record names
    them), else "3 missing a session". Never raises."""
    try:
        days = [date.fromisoformat(d) for d in _none_is_empty(gap_missing)]
        if days:
            from stock_analyzer import index_move
            return f"{n} with no close for {index_move.fmt_days(sorted(days))}"
    except Exception:
        pass
    return f"{n} missing a session"


def movers_gap_outage(checked, measured, gapped) -> bool:
    """True when the movers scan must read "not checked" because of session gaps
    (IndexDayChangeSiblings, owner Q1 + adversarial pass 2026-12-23).

    `checked`: the names that reached the day-move check (a frame that isn't stale);
    `measured`: those whose day move read as one session (qualifying or not); `gapped`: those
    whose last two closes aren't adjacent sessions. Outage = at least one gapped name AND
    (nothing was measured, OR the gapped share of `checked` is MORE than
    `SCAN_UNREAD_OUTAGE_FRAC`, the cron scan's outage line). The first leg stops a hole day with
    a short or foreign name in the batch reading "checked, quiet day"; the second stops a
    partial backfill (the index is back, most stocks still gapped) doing the same. No gapped
    name is never an outage here. A value that can't be read fails closed (True when there is,
    or may be, a gapped name). Never raises."""
    try:
        g = _count(gapped)
        if g is None:
            return True
        if g == 0:
            return False
        c, m = _count(checked), _count(measured)
        if c is None or m is None or c <= 0 or m == 0:
            return True
        return g > SCAN_UNREAD_OUTAGE_FRAC * c
    except Exception:
        return True


def movers_cache_long(attrs) -> bool:
    """True when a movers read covered enough of the names asked for to cache the long time
    (the plumbing knob `MOVERS_CACHE_LONG_MIN_READ_PCT`: at or above it, True; below it, or
    when the record is missing / garbage / requested nothing, False = the short cache so the
    read is retried soon). Takes `frame.attrs`, a `read_record` dict or a frame. Never raises."""
    try:
        rec = _as_record(attrs)
        if not rec:
            return False
        req, rd = rec.get("requested"), rec.get("read")
        if req is None or rd is None or req <= 0 or rd > req:
            return False
        return rd * 100 >= MOVERS_CACHE_LONG_MIN_READ_PCT * req
    except Exception:
        return False


# ── the reach funnel (Grow Today) ────────────────────────────────────────────

def _funnel_blank() -> dict:
    return {"tracked": 0, "watchlist_only": 0, "discovery": 0, "screened": 0,
            "src_text": "0 tracked", "discovery_counted": False, "discovery_note": None,
            "finalists": 0, "sankey": False, "caption": None}


def funnel_reach(scan_df, universe_all, watchlist, movers_coverage, movers_checked, *,
                 finalists: "int | None" = None, picks: "int | None" = None) -> dict:
    """How many names the screen actually READ (never how many were asked for), for the
    "🔭 Screened X tracked + Y watchlist-only + Z discovery names" caption and the Sankey.

    tracked        = scan frame ∩ universe, plus the scan's `unscored` names (read, not scored)
    watchlist_only = scan frame ∩ (watchlist - universe), plus its unscored names
    discovery      = the movers coverage's `read` (only when `movers_checked` is True and
                     `movers_view` calls the coverage `complete` or `partial`; an
                     unrecorded or inconsistent record gives 0, `discovery_counted` False and
                     a `discovery_note`)
    A name the scan dropped (unread, stale) is not counted: the line states what was read.

    `finalists` (names that reached full composite scoring) and `picks` are optional: when
    given, `sankey` is True only if finalists > 0 and screened >= finalists >= picks (the
    funnel must balance; otherwise there is NO Sankey). `caption` is the full caption text
    (None when nothing was screened). Returns {"tracked", "watchlist_only", "discovery",
    "screened", "src_text", "discovery_counted", "discovery_note", "finalists", "sankey",
    "caption"}. Never raises."""
    try:
        out = _funnel_blank()
        uni = set(_none_is_empty(_tickers(universe_all)))
        wl_only = set(_none_is_empty(_tickers(watchlist))) - uni
        rec = read_record(scan_df)
        names = set(_frame_tickers(scan_df)) | set(
            _none_is_empty((rec or {}).get("unscored")))
        tracked = len(names & uni)
        wl_n = len(names & wl_only)

        # One detector for movers coverage: the same verdict `movers_view` shows on the page.
        disc_n, counted, note = 0, False, None
        if movers_checked is True:
            mv = movers_view(True, movers_coverage)
            if mv["state"] in ("complete", "partial"):
                disc_n, counted = mv["discovery_n"], True
            else:
                note = "the discovery count wasn't recorded"

        parts = [f"{tracked} tracked"]
        if wl_n:
            parts.append(f"{wl_n} watchlist-only")
        if counted:
            parts.append(f"{disc_n} discovery")
        screened = tracked + wl_n + disc_n
        fin = _count(finalists) or 0
        pk = _count(picks)
        sankey = (fin > 0 and screened >= fin and (pk is None or fin >= pk))
        src = " + ".join(parts)
        caption = None
        if screened > 0:
            caption = (f"🔭 Screened {src} names → {fin} reached full composite scoring."
                       if fin else
                       f"🔭 Screened {src} names — run Refresh Signals for a fresh pass.")
            if note:
                caption += f" ({note[:1].upper()}{note[1:]}, so no discovery names are counted.)"
        out.update(tracked=tracked, watchlist_only=wl_n, discovery=disc_n, screened=screened,
                   src_text=src, discovery_counted=counted, discovery_note=note,
                   finalists=fin, sankey=sankey, caption=_esc(caption) if caption else None)
        return out
    except Exception:
        return _funnel_blank()


# ── Grow Today: which days show the path lines ───────────────────────────────

def grow_paths_show(entry_hold, *, bear: bool = False, scan_hold: bool = False) -> bool:
    """Whether Grow Today shows the reach / coverage lines.

    True on a buying day (`entry_hold` None) and on an S&P 500 trend hold (`trend` /
    `trend_unread`: the greyed lists the owner overrides from are what these lines describe).
    False on a bear day (`bear`), a scan hold (`scan_hold`: nothing was scored) and on every
    other hold, including the market-move-unread ones (`tone_unread`, `macro_unread`,
    `trades_unread`, the not-today's-session phases) and any hold this function doesn't
    recognise. Never raises."""
    try:
        if bear or scan_hold:
            return False
        if entry_hold is None:
            return True
        if isinstance(entry_hold, dict):
            return entry_hold.get("check") in (trend_hold.CHECK_TREND,
                                               trend_hold.CHECK_UNREAD)
        return False
    except Exception:
        return False

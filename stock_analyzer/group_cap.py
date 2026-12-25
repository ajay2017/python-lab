"""The correlated-group cap: which holdings form one group, and whether a buy or an add may join it.

ClusterWeightUncapped C1 (docs/plans/cluster-weight-b-c.md; owner answers 2026-12-20: cap
GROUP_CEILING, lookback GROUP_LINK_LOOKBACK_SESSIONS, a read that cannot run holds every buy).

What it decides. A group is a set of holdings joined by single linkage on the same pairwise
correlation line the app already draws (CORR_HIGH_PAIRS_THRESHOLD), with a link kept for the last
GROUP_LINK_LOOKBACK_SESSIONS completed sessions (a link at or above the line in ANY of those
windows keeps two names together, so a thin link cannot flicker a group apart overnight). A group
whose combined weight is at or above GROUP_CEILING takes no add and no new buy that joins it
(inclusive, as the single-name cap). The decision per name is one of:

  clear        -- the group (worst case included) is under the cap: buy as the other checks say;
  held         -- the group is at or above the cap: not buying / not an add today;
  no_decision  -- the group COULD be at or above the cap but a weight or a pair can't be measured;
  unread       -- the group read couldn't run at all: no buy decision on groups today.

The golden rule: this module decides, it never informs. Every text it builds states the call
(held / no decision) and what clears it; there is no disclaimer and no second voice. Weights are
never understated: an unknown weight is None, never 0, and a holding the matrix could not measure
only raises the worst case (`hi`), never the firm weight (`lo`).

An unmeasured holding could link to ANY group (single linkage), so while one is held (too little
history, or a price that never moved) the worst case for every decision is the WHOLE book: no
buy or add is cleared unless the whole book fits under the cap, and a firm hold (a measured group
already at the cap) still holds. A held name whose prices didn't load means the read couldn't run:
every buy and add is held with "no buy decision on correlated groups today".

Membership reads bars dated BEFORE `today` (the newest window ends on the last completed NYSE
session), so a 09:45 email, a 15:00 visit and a Saturday visit agree. The caller passes `today`
(ET); this module has no clock.

Pure: pandas / numpy / constants / sibling pure modules. No streamlit, no db. Never raises (every
public function reads a failure as the unread decision).

Wired in C2a through stock_analyzer/group_cap_surfaces.py (Grow Today, Home).
"""
from __future__ import annotations

import itertools
import math
import numbers
from collections import deque
from collections.abc import Mapping
from datetime import date, datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from stock_analyzer import corr_window
from stock_analyzer.constants import (
    CORR_HIGH_PAIRS_THRESHOLD,
    CORR_MIN_OBS_TRUSTED,
    GROUP_CEILING,
    GROUP_LINK_LOOKBACK_SESSIONS,
)
from stock_analyzer.data import previous_trading_day
from stock_analyzer.portfolio import (
    CORR_SAMPLE_THIN,
    CORR_SAMPLE_TRUSTED,
    correlation_sample_state,
)
from stock_analyzer.risk_window import session_closes

GROW_GATE_ID = "G-39g"        # Grow Today ledger id (registered in C2)
WATCH_GATE_ID = "G-39"        # Watchlist / Analysis id (registered in C2)
CHECK_GROUP = "group"                        # firm hold (ledgered from C2)
CHECK_GROUP_UNMEASURED = "group_unmeasured"  # no-decision hold, never ledgered
CHECK_GROUP_UNREAD = "group_unread"          # the read couldn't run, never ledgered
CLEAR, HELD, NO_DECISION, UNREAD = "clear", "held", "no_decision", "unread"

_CHECK_OF = {CLEAR: None, HELD: CHECK_GROUP, NO_DECISION: CHECK_GROUP_UNMEASURED,
             UNREAD: CHECK_GROUP_UNREAD}

_DIDNT_COMPLETE = "the group check didn't complete"


# ── small helpers ─────────────────────────────────────────────────────────────
def _norm(t) -> str | None:
    if t is None:
        return None
    s = str(t).strip().upper()
    return s or None


def _real(x) -> bool:
    """True for a finite real number that is not a bool."""
    try:
        return (not isinstance(x, (bool, np.bool_)) and isinstance(x, numbers.Real)
                and math.isfinite(float(x)))
    except Exception:
        return False


def _wt(x):
    """A strict weight: a finite real number, else None (unknown, never 0)."""
    return float(x) if _real(x) else None


def _sum_strict(vals) -> float | None:
    """Sum of weights; None when any one is unknown. An empty list sums to 0.0."""
    total = 0.0
    for v in vals:
        if v is None:
            return None
        total += v
    return total


def _k_of(k) -> int:
    if isinstance(k, bool) or not isinstance(k, numbers.Integral) or int(k) < 1:
        return 1
    return int(k)


def _s(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _today_date(today):
    """`today` as a date: a tz-aware datetime is read in America/New_York first (the hosted
    containers run UTC); a naive datetime or a date is taken as given."""
    if isinstance(today, datetime):
        if today.utcoffset() is not None:
            today = today.astimezone(ZoneInfo("America/New_York"))
        return today.date()
    return today


def session_ends(today, k=GROUP_LINK_LOOKBACK_SESSIONS) -> list:
    """The k most recent NYSE sessions strictly before `today`, newest first. A tz-aware datetime
    is converted to New York time, then reduced to its date; a naive datetime is reduced as it
    is; a k that isn't a real int (bool excluded) or is below 1 reads as 1."""
    cur = _today_date(today)
    out = []
    for _ in range(_k_of(k)):
        cur = previous_trading_day(cur)
        out.append(cur)
    return out


# ── closes and windows ────────────────────────────────────────────────────────
def _closes_of(entry):
    """A held_data value ({"df": frame} or {"history": frame}; df wins when not None) as a
    session-dated close Series, or None."""
    if not isinstance(entry, dict):
        return None
    frame = entry.get("df")
    if frame is None:
        frame = entry.get("history")
    return session_closes(frame)


def _trunc(closes, end):
    """The closes dated on or before `end`; None when there are none."""
    if closes is None:
        return None
    out = closes[closes.index <= pd.Timestamp(end)]
    return out if len(out) else None


def _n_shared_returns(a: pd.Series, b: pd.Series) -> int:
    return max(0, len(a.index.intersection(b.index)) - 1)   # pct_change drops the first bar


def _window_links(closes_by_ticker, end):
    """(matrix, coverage, links) of the window ending `end`: the correlation matrix and its
    coverage over every held ticker (an unpriced one shows in coverage left_out as no_prices),
    and the links = every pair at or above CORR_HIGH_PAIRS_THRESHOLD with at least
    CORR_MIN_OBS_TRUSTED shared returns."""
    trunc, tcs = {}, {}
    for t, c in closes_by_ticker.items():
        tc = _trunc(c, end)
        tcs[t] = tc
        trunc[t] = {"df": pd.DataFrame({"Close": tc})} if tc is not None else {"df": None}
    m = corr_window.corr_matrix(trunc)
    cov = corr_window.corr_coverage(trunc)
    links = []
    if isinstance(m, pd.DataFrame) and not m.empty:
        for a, b in itertools.combinations(sorted(m.columns), 2):
            try:
                v = float(m.loc[a, b])
            except Exception:
                continue
            if not math.isfinite(v) or v < CORR_HIGH_PAIRS_THRESHOLD:
                continue
            if tcs.get(a) is None or tcs.get(b) is None:
                continue
            if _n_shared_returns(tcs[a], tcs[b]) < CORR_MIN_OBS_TRUSTED:
                continue
            links.append((a, b, v))
    return m, cov, links


def _components(nodes, edges):
    """Connected components (BFS) of `nodes` over {(a, b): corr} edges. Returns
    [{"tickers": sorted list, "links": [(a, b, corr)]}] with singletons included."""
    adj = {n: set() for n in nodes}
    for (a, b) in edges:
        if a in adj and b in adj:
            adj[a].add(b)
            adj[b].add(a)
    seen, out = set(), []
    for n in nodes:
        if n in seen:
            continue
        members, q = [], deque([n])
        seen.add(n)
        while q:
            cur = q.popleft()
            members.append(cur)
            for nb in sorted(adj[cur]):
                if nb not in seen:
                    seen.add(nb)
                    q.append(nb)
        mset = set(members)
        links = sorted((a, b, c) for (a, b), c in edges.items() if a in mset and b in mset)
        out.append({"tickers": sorted(members), "links": links})
    return out


# ── the read ──────────────────────────────────────────────────────────────────
def _unread(reason: str) -> dict:
    return {"state": "unread", "reason": reason}


def read(held_data, held_tickers, weights, today, *, k=None, cap=None) -> dict:
    """The group read for the book. `weights` is {ticker: weight % of the pre-trade gross book}
    (strict: a missing / None / NaN / bool / non-numeric weight is unknown, never 0). States:
    not_applicable (no holdings), unread (+ reason), ok (components, unmeasured, ...).
    A held name whose prices didn't load makes the whole read unread. A holding left out of the
    matrix (too little history, or a price that never moved) is listed in `unmeasured`: it could
    link to any group, so the worst case for every decision is the whole book while one exists.
    Never raises."""
    try:
        return _read_impl(held_data, held_tickers, weights, today, k, cap)
    except Exception:
        return _unread(_DIDNT_COMPLETE)


def _read_impl(held_data, held_tickers, weights, today, k, cap) -> dict:
    cap = GROUP_CEILING if cap is None else cap
    need = CORR_MIN_OBS_TRUSTED
    if held_tickers is None or isinstance(held_tickers, (str, bytes)):
        return _unread("the holdings list couldn't be read")
    try:
        names = list(held_tickers)
    except TypeError:
        return _unread("the holdings list couldn't be read")
    held = sorted({n for n in (_norm(t) for t in names) if n})
    if not held:
        return {"state": "not_applicable"}

    wmap = {}
    if isinstance(weights, Mapping):
        for key, v in weights.items():
            n = _norm(key)
            if n:
                wmap[n] = v
    hw = {t: _wt(wmap.get(t)) for t in held}
    hd = {}
    if isinstance(held_data, Mapping):
        for key, v in held_data.items():
            n = _norm(key)
            if n:
                hd[n] = v

    sessions = session_ends(today, GROUP_LINK_LOOKBACK_SESSIONS if k is None else k)
    newest = sessions[0]
    closes = {t: _closes_of(hd.get(t)) for t in held}

    un_map = {}
    if len(held) == 1:
        t = held[0]
        c = _trunc(closes[t], newest)
        n = max(len(c) - 1, 0) if c is not None else 0
        measured = [t] if (c is not None and n >= need) else []
        if not measured:
            un_map[t] = ("short_history" if c is not None else "no_prices", n)
        edges = {}
    else:
        m0, cov0, links0 = _window_links(closes, newest)
        if not isinstance(m0, pd.DataFrame) or m0.empty:
            return _unread("fewer than 2 holdings have enough price history to pair")
        sample = correlation_sample_state(cov0)
        if sample == CORR_SAMPLE_THIN:
            n = int(cov0["n_obs"])
            return _unread(f"only {_s(n, 'shared daily return')}, {need} needed")
        if sample != CORR_SAMPLE_TRUSTED:
            return _unread("the number of shared daily returns couldn't be read")
        cols = [t for t in m0.columns if t in hw]

        def _fin(a, b):
            try:
                return math.isfinite(float(m0.loc[a, b]))
            except Exception:
                return False
        finite_of = {t: any(_fin(t, u) for u in cols if u != t) for t in cols}
        if not any(finite_of.values()):
            return _unread("the correlations couldn't be computed from the price data")
        measured = [t for t in cols if finite_of[t]]
        for x in corr_window.raw_left_out(cov0):
            tk = _norm(x.get("ticker"))
            if tk and tk not in measured:
                nr = x.get("n_returns")
                un_map[tk] = (x.get("reason") if x.get("reason") in ("short_history", "no_prices")
                              else "no_prices", int(nr) if _real(nr) else 0)
        for t in cols:                      # counted, but no finite pair (zero variance, e.g. halted)
            if not finite_of[t]:
                tc = _trunc(closes.get(t), newest)
                un_map[t] = ("flat", max(len(tc) - 1, 0) if tc is not None else 0)
        mset = set(measured)
        all_links = list(links0)
        for s in sessions[1:]:
            all_links.extend(_window_links(closes, s)[2])
        edges = {}
        for a, b, c in all_links:
            if a in mset and b in mset:
                key = (a, b) if a < b else (b, a)
                edges[key] = max(edges.get(key, -math.inf), c)

    for t in held:                                  # anything neither measured nor reported
        if t not in measured and t not in un_map:
            un_map[t] = ("no_prices", 0)

    unpriced = sorted(t for t, (why, _n) in un_map.items() if why == "no_prices")
    if unpriced:
        return _unread(f"price data didn't load for {', '.join(unpriced)}")

    comps = _components(measured, edges)
    for c in comps:
        c["lo"] = _sum_strict([hw[t] for t in c["tickers"]])
    comps.sort(key=lambda c: (c["lo"] is None, -(c["lo"] if c["lo"] is not None else 0.0),
                              -len(c["tickers"]), c["tickers"]))
    member_of = {t: i for i, c in enumerate(comps) for t in c["tickers"]}
    unmeasured = [{"ticker": t, "reason": un_map[t][0], "n_returns": un_map[t][1], "weight": hw[t]}
                  for t in sorted(un_map)]
    mcloses = {t: _trunc(closes[t], newest) for t in measured}
    last = [c.index.max() for c in mcloses.values() if c is not None]
    return {
        "state": "ok",
        "sessions": [s.isoformat() for s in sessions],
        "as_of": max(last).date().isoformat() if last else None,
        "cap": cap,
        "need": need,
        "components": comps,
        "member_of": member_of,
        "groups": [i for i, c in enumerate(comps) if len(c["tickers"]) >= 2],
        "unmeasured": unmeasured,
        "unmeasured_weight": _sum_strict([u["weight"] for u in unmeasured]),
        "held_weights": hw,
        "closes": {t: c for t, c in mcloses.items() if c is not None},
    }


# ── the decision ──────────────────────────────────────────────────────────────
def _names(tickers) -> str:
    return ", ".join(tickers)


def _clause(u: dict, need) -> str:
    if u.get("reason") == "short_history":
        return f"{_s(int(u.get('n_returns') or 0), 'daily return')}, {need} needed"
    if u.get("reason") == "flat":
        return "its price didn't move, so its correlation can't be measured"
    return "no price data"


def _out(decision, ticker, *, group=(), lo=None, hi=None, room=None, linked=(), unmeasured=(),
         reason=None, clears_when=None, hi_set=None) -> dict:
    """`hi_set` (C5a, cap_room): the sorted held tickers whose weights make up `hi` (the whole
    book while any holding is unmeasured), or None when no held name is behind it. It carries no
    decision; `room_stamp` turns it into the stamp the post-trade room reads."""
    return {
        "decision": decision, "check": _CHECK_OF[decision], "ticker": ticker,
        "group": list(group), "lo": lo, "hi": hi, "room": room,
        "linked_to": list(linked), "unmeasured": list(unmeasured),
        "reason": reason, "clears_when": clears_when,
        "hi_set": sorted(set(hi_set)) if hi_set else None,
    }


def _unread_decision(ticker, why) -> dict:
    return _out(UNREAD, ticker,
                reason=f"No buy decision on correlated groups today: the group check couldn't run ({why}).",
                clears_when="the group check can run")


def _held_decision(ticker, held, cap, group, lo, linked=(), tops=(), hi_set=None) -> dict:
    if held:
        reason = (f"Not an add today: {ticker} is in a correlated group ({_names(group)}) at "
                  f"{lo:.1f}% of your book, at or above your {cap:g}% group cap.")
    else:
        if len(tops) >= 2:
            parts = [f"{n} ({c:.2f})" for n, c in tops]
            who = ", ".join(parts[:-1]) + " and " + parts[-1]
            reason = (f"Not buying today: {ticker} moves with {who}, joining groups that together "
                      f"are {lo:.1f}% of your book, at or above your {cap:g}% group cap.")
        else:
            top, corr = tops[0] if tops else linked[0]
            reason = (f"Not buying today: {ticker} moves with {top} ({corr:.2f}), whose group is "
                      f"{lo:.1f}% of your book, at or above your {cap:g}% group cap.")
    return _out(HELD, ticker, group=group, lo=lo, linked=linked, reason=reason,
                clears_when=f"the group is under {cap:g}% of your book", hi_set=hi_set)


def _nd_decision(ticker, held, cap, *, whys, group=(), lo=None, hi=None, linked=(), unmeasured=(),
                 hi_set=None) -> dict:
    reason = (f"No {'add' if held else 'buy'} decision: {ticker}'s group could reach your "
              f"{cap:g}% group cap, because {'; '.join(whys)}.")
    return _out(NO_DECISION, ticker, group=group, lo=lo, hi=hi, linked=linked,
                unmeasured=unmeasured, reason=reason,
                clears_when="the group check can measure every holding it could join",
                hi_set=hi_set)


def _unmeasured_whys(read, only=None) -> list:
    need = read.get("need", CORR_MIN_OBS_TRUSTED)
    return [f"{u['ticker']} can't be measured yet ({_clause(u, need)})"
            for u in read["unmeasured"] if only is None or u["ticker"] in only]


def decide(read, ticker, *, held, candidate=None) -> dict:
    """The group-cap call for one name. `held` True = an add to a held name; False = a new buy
    (`candidate` is its held_data-shaped entry, or None when it has no usable prices). Compares
    unrounded numbers; `>=` is inclusive. Never raises (a failure reads as the unread decision)."""
    t = None
    try:
        t = _norm(ticker)
        return _decide_impl(read, t, bool(held), candidate)
    except Exception:
        return _unread_decision(t, _DIDNT_COMPLETE)


def _decide_impl(rd, t, held, candidate) -> dict:
    if t is None:
        raise ValueError("no ticker")
    if not isinstance(rd, dict):
        return _unread_decision(t, "no group read was available")
    st = rd.get("state")
    if st == "not_applicable":
        return _out(CLEAR, t)
    if st == "unread":
        why = rd.get("reason")
        return _unread_decision(t, why if isinstance(why, str) and why else _DIDNT_COMPLETE)
    if st != "ok":
        return _unread_decision(t, "the group read was unreadable")
    if held:
        return _decide_held(rd, t)
    return _decide_candidate(rd, t, candidate)


def _decide_held(rd, t) -> dict:
    cap, comps, member_of = rd["cap"], rd["components"], rd["member_of"]
    hw = rd["held_weights"]
    um = {u["ticker"]: u for u in rd["unmeasured"]}
    um_names = sorted(um)
    unknown = "a holding's weight couldn't be read"
    book = _sum_strict(hw.values())          # the worst case while any holding is unmeasured
    whole = sorted(hw)                       # hi_set while any holding is unmeasured: the whole book
    if t in member_of:
        comp = comps[member_of[t]]
        members, lo = comp["tickers"], comp["lo"]
        grp = members if len(members) >= 2 else []
        if len(members) >= 2:
            if lo is None:
                return _nd_decision(t, True, cap, whys=[unknown], group=grp, hi_set=members)
            if lo >= cap:
                return _held_decision(t, True, cap, members, lo, hi_set=members)
        elif not um:
            return _out(CLEAR, t, lo=lo, hi_set=members)
        hi = book if um else lo
        hset = whole if um else members
        if hi is None:
            return _nd_decision(t, True, cap, whys=[unknown] + _unmeasured_whys(rd), group=grp,
                                lo=lo, unmeasured=um_names, hi_set=hset)
        if hi >= cap:
            return _nd_decision(t, True, cap, whys=_unmeasured_whys(rd), group=grp, lo=lo, hi=hi,
                                unmeasured=um_names, hi_set=hset)
        return _out(CLEAR, t, group=grp, lo=lo, hi=hi, room=cap - hi, unmeasured=um_names,
                    hi_set=hset)
    if t in um:
        lo = hw.get(t)
        if book is None:
            return _nd_decision(t, True, cap, whys=[unknown] + _unmeasured_whys(rd), lo=lo,
                                unmeasured=um_names, hi_set=whole)
        if book >= cap:
            return _nd_decision(t, True, cap, whys=_unmeasured_whys(rd), lo=lo, hi=book,
                                unmeasured=um_names, hi_set=whole)
        return _out(CLEAR, t, lo=lo, hi=book, room=cap - book, unmeasured=um_names,
                    hi_set=whole)
    return _nd_decision(t, True, cap, whys=[f"the group check didn't include {t}"], hi_set=[t])


def _corr_on(a: pd.Series, b: pd.Series) -> float:
    """Daily-return correlation on two close Series already on the same dates, rounded as the
    matrix is (3 dp); NaN when it can't be measured."""
    ra = a.pct_change(fill_method=None).iloc[1:]
    rb = b.pct_change(fill_method=None).iloc[1:]
    with np.errstate(all="ignore"):
        v = ra.corr(rb)
    return round(float(v), 3) if v is not None and math.isfinite(float(v)) else float("nan")


def _decide_candidate(rd, t, candidate) -> dict:
    cap, need = rd["cap"], rd["need"]
    comps, member_of = rd["components"], rd["member_of"]
    has_um = bool(rd["unmeasured"])
    book = _sum_strict(rd["held_weights"].values())
    try:
        cl = _closes_of(candidate)
    except Exception:
        cl = None
    sessions = [date.fromisoformat(s) for s in rd["sessions"]]
    link, newest_unm = {}, {}
    for wi, s in enumerate(sessions):
        ct = _trunc(cl, s) if cl is not None else None
        for h, hc in rd["closes"].items():
            if h == t:
                continue
            v, unm = None, True
            ht = _trunc(hc, s) if ct is not None else None
            if ct is not None and ht is not None:
                shared = ct.index.intersection(ht.index)
                if len(shared) - 1 >= need:
                    v = _corr_on(ct.loc[shared], ht.loc[shared])
                    unm = not math.isfinite(v)
            if wi == 0:
                newest_unm[h] = unm
            if v is not None and math.isfinite(v) and v >= CORR_HIGH_PAIRS_THRESHOLD:
                link[h] = max(link.get(h, -math.inf), v)
    linked = sorted(link.items(), key=lambda kv: (-kv[1], kv[0]))
    pair_unm = sorted(h for h in rd["closes"] if h != t and h not in link and newest_unm.get(h, True))
    L = sorted({member_of[h] for h in link})
    M = sorted({member_of[h] for h in pair_unm} - set(L))
    lo = _sum_strict([comps[i]["lo"] for i in L])
    # an unmeasured holding could link anywhere: the whole book is the worst case while one exists
    hi = book if has_um else _sum_strict([lo] + [comps[i]["lo"] for i in M])
    group = sorted({x for i in L for x in comps[i]["tickers"]}) + ([t] if L else [])
    um_held = sorted(u["ticker"] for u in rd["unmeasured"])
    m_names = sorted(h for h in pair_unm if member_of[h] in M)
    unmeasured = sorted(set(um_held) | set(pair_unm))
    # the held names behind `hi`: the whole book while any holding is unmeasured, else the linked
    # (L) and pair-unmeasured (M) components (C5a: the stamp the post-trade room reads)
    hs = (sorted(rd["held_weights"]) if has_um
          else sorted({x for i in (*L, *M) for x in comps[i]["tickers"]}))
    common = dict(group=group, lo=lo, hi=hi, linked=linked, unmeasured=unmeasured, hi_set=hs)
    # a firm hold needs only `lo` (a known group at or above the cap), so an unknown weight
    # elsewhere in the book (`hi` None) never turns it into "no decision" (C2a carried fix)
    if L and lo is not None and lo >= cap:
        tops, seen_comp = [], set()
        for h, c in linked:                       # the top-corr name of each linked group
            if member_of[h] not in seen_comp:
                seen_comp.add(member_of[h])
                tops.append((h, c))
        return _held_decision(t, False, cap, group, lo, linked, tops, hi_set=hs)
    if lo is None or hi is None:
        whys = ["a holding's weight couldn't be read"]
        if lo is not None:
            whys += _unmeasured_whys(rd)
        return _nd_decision(t, False, cap, whys=whys, **common)
    if hi >= cap:
        whys = _unmeasured_whys(rd)
        if m_names:
            whys.append(f"{t} has no price data" if cl is None else
                        f"{t} has fewer than {need} shared daily returns with {_names(m_names)}")
        return _nd_decision(t, False, cap, whys=whys, **common)
    room = cap - hi if (L or M or has_um) else None
    return _out(CLEAR, t, group=group, lo=lo, hi=hi, room=room, linked=linked, unmeasured=unmeasured,
                hi_set=hs)


# ── the post-trade room's inputs (cap_room, C5a) ──────────────────────────────
def room_stamp(d, as_of=None) -> "dict | None":
    """The stamp a CLEARED name carries to the post-trade group room (`cap_room.meta_of`):
    {"set": the sorted held tickers behind the decision's `hi` or None, "as_of", "worst": True when
    that set came from an unmeasured holding or pair; cosmetic in one case: a pair-unmeasured name
    that sits in an already linked group sets it though the set is firm, and only the label then
    reads "the group it could join"}. `set` None = a new pick that joins no held
    group (no group room applies to it). None for any decision that isn't CLEAR (a held / no-decision
    / unread name is never sized, and a missing stamp reads as UNKNOWN downstream, never as "no
    group"). Additive: it reads `hi_set` and `unmeasured`, it decides nothing."""
    if not isinstance(d, dict) or d.get("decision") != CLEAR:
        return None
    hs = d.get("hi_set")
    return {"set": list(hs) if hs else None, "as_of": as_of, "worst": bool(d.get("unmeasured"))}


def pair_link(a, b, today, *, k=None) -> dict:
    """Is the pair (`a`, `b`) linked by the group read's own rule? Each of `a` / `b` is a
    held_data-shaped entry ({"df": frame} or {"history": frame}; None = no usable prices). The same
    windows and line `_decide_candidate` draws between a candidate and a held name: for each of the
    last GROUP_LINK_LOOKBACK_SESSIONS completed sessions before `today` (ET), the daily-return
    correlation on shared dates with at least CORR_MIN_OBS_TRUSTED shared returns; at or above
    CORR_HIGH_PAIRS_THRESHOLD in ANY window = linked. Returns {"state": "linked" | "clear" |
    "unmeasured", "corr": the highest linking correlation or None}; "unmeasured" = no link in any
    window and the newest window can't be measured. Never raises (a failure reads "unmeasured")."""
    try:
        need = CORR_MIN_OBS_TRUSTED
        sessions = session_ends(today, GROUP_LINK_LOOKBACK_SESSIONS if k is None else k)
        ca, cb = _closes_of(a), _closes_of(b)
        best, newest_unm = None, True
        for wi, s in enumerate(sessions):
            ta = _trunc(ca, s) if ca is not None else None
            tb = _trunc(cb, s) if ta is not None else None
            v, unm = None, True
            if ta is not None and tb is not None:
                shared = ta.index.intersection(tb.index)
                if len(shared) - 1 >= need:
                    v = _corr_on(ta.loc[shared], tb.loc[shared])
                    unm = not math.isfinite(v)
            if wi == 0:
                newest_unm = unm
            if v is not None and math.isfinite(v) and v >= CORR_HIGH_PAIRS_THRESHOLD:
                best = v if best is None else max(best, v)
        if best is not None:
            return {"state": "linked", "corr": best}
        return {"state": "unmeasured" if newest_unm else "clear", "corr": None}
    except Exception:
        return {"state": "unmeasured", "corr": None}


# ── Grow Today final pass ─────────────────────────────────────────────────────
def _lst(v) -> list:
    return v if isinstance(v, list) else []


def _price_of(v):
    """A usable price (a real, finite number above zero), else None: never invented."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
        return None
    return float(v)


def _pick_view(p: dict) -> dict:
    return {"ticker": p.get("ticker"), "price": p.get("price"),
            "composite_score": p.get("composite_score"),
            "momentum_score": p.get("score"), "sector": p.get("sector"),
            "asset_type": p.get("asset_type")}


def _add_view(a: dict, add_prices) -> dict:
    px = a.get("price")
    if px is None and isinstance(add_prices, dict):
        px = add_prices.get(str(a.get("ticker") or "").strip().upper())
    return {"ticker": a.get("ticker"), "price": _price_of(px),
            "composite_score": a.get("score"), "momentum_score": None,
            "sector": a.get("sector"), "asset_type": a.get("asset_type")}


def _record(view: dict, d: dict, cap) -> dict:
    firm = d["decision"] == HELD
    return {
        "ticker": view.get("ticker"),
        "gate_id": GROW_GATE_ID if firm else None,
        "check": d["check"],
        "price": view.get("price"),
        "composite_score": view.get("composite_score"),
        "momentum_score": view.get("momentum_score"),
        "sector": view.get("sector"),
        "asset_type": view.get("asset_type"),
        "reason": d["reason"],
        "clears_when": d["clears_when"],
        "counterfactual": True,
        "gate_value": d["lo"] if firm else None,
        "gate_threshold": cap if firm else None,
    }


def apply_to_grow(grow, read, candidates=None, add_prices=None) -> dict | None:
    """The group cap as a FINAL pass over Grow Today (after trend_hold.apply_to_grow). Returns a
    new dict; `grow` and its items are never mutated. Keys always present: group_cap
    ({"state", "as_of"}), group_held_picks, group_held_adds, group_held_pick_cards,
    group_held_add_cards. A day already held (entry_hold set, or a bear tone) moves nothing.
    Otherwise each new pick (a stock or an ETF) and each add that is not CLEAR leaves
    new_picks / add_positions for the group_held lists as a would-be-call record (the key set of
    trend_hold._held_item; gate id G-39g only for a firm hold) plus a card copy without sizing.
    overflow_picks and flat_day_held are untouched. Every CLEAR survivor is a COPY carrying
    `group_room` (`room_stamp`: the held names its decision's `hi` rests on). `grow` not a dict is
    returned as given."""
    if not isinstance(grow, dict):
        return grow
    out = dict(grow)
    rd = read if isinstance(read, dict) else {}
    out["group_cap"] = {"state": rd.get("state"), "as_of": rd.get("as_of")}
    out["group_held_picks"] = []
    out["group_held_adds"] = []
    out["group_held_pick_cards"] = []
    out["group_held_add_cards"] = []
    if isinstance(grow.get("entry_hold"), dict) or grow.get("tone") == "bear":
        return out
    cap = rd.get("cap")
    cands = {}
    if isinstance(candidates, Mapping):
        for key, v in candidates.items():
            n = _norm(key)
            if n:
                cands[n] = v

    def _split(items, held):
        keep = []
        for it in _lst(items):
            if not isinstance(it, dict):
                keep.append(it)
                continue
            tk = _norm(it.get("ticker"))
            d = decide(read, tk, held=held, candidate=None if held else cands.get(tk))
            if d["decision"] == CLEAR:
                # ClusterWeightUncapped C5b: the survivor carries the group it was decided under,
                # for the post-trade room (`cap_room.meta_of`); a copy, the input item is untouched
                keep.append({**it, "group_room": room_stamp(d, rd.get("as_of"))})
                continue
            view = _add_view(it, add_prices) if held else _pick_view(it)
            bucket = out["group_held_adds"] if held else out["group_held_picks"]
            cards = out["group_held_add_cards"] if held else out["group_held_pick_cards"]
            bucket.append(_record(view, d, cap))
            cards.append({k: v for k, v in it.items() if k != "sizing"})
        return keep

    if "new_picks" in grow:
        out["new_picks"] = _split(grow.get("new_picks"), False)
    if "add_positions" in grow:
        out["add_positions"] = _split(grow.get("add_positions"), True)
    return out


# ── memo signature ────────────────────────────────────────────────────────────
def signature(read) -> tuple:
    """A hashable digest of a read for the Home memo (C2): (state, as_of, groups as (tickers,
    weight to 0.1, at-or-above-cap flag), unmeasured tickers, unmeasured weight to 0.1, reason,
    whether any holding is unmeasured). The cap flag is on the unrounded weight, so a group that
    crosses the cap changes the digest even when both weights round alike. A non-dict reads as
    seven Nones."""
    if not isinstance(read, dict):
        return (None,) * 7
    comps = _lst(read.get("components"))
    cap = read.get("cap")

    def _group(c):
        lo = c.get("lo")
        firm = (lo >= cap) if (lo is not None and _real(cap)) else None
        return (tuple(c["tickers"]), round(lo, 1) if lo is not None else None, firm)
    groups = tuple(_group(comps[i]) for i in _lst(read.get("groups"))
                   if isinstance(i, int) and 0 <= i < len(comps))
    ums = [u for u in _lst(read.get("unmeasured")) if isinstance(u, dict)]
    um = tuple(sorted(str(u.get("ticker")) for u in ums))
    uw = read.get("unmeasured_weight")
    return (read.get("state"), read.get("as_of"), groups, um,
            round(uw, 1) if _real(uw) else None, read.get("reason"), bool(ums))

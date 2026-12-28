"""The post-trade sector and group rooms -- what a buy may add before it breaks SECTOR_CEILING /
GROUP_CEILING (ClusterWeightUncapped C5 + SectorCapPreTradeOnly, docs/plans/c5-group-sector-room-spec.md).

G-16 / G-05 (sector) and G-39 / G-39g (group) decide PRE-trade: a bucket at or above its cap takes no
buy. They never said how big a buy into a bucket UNDER the cap may be. This module is the pure core
of that second leg: given the holdings frame, what each candidate's sector and group are, and what
today's other buys already use, it says how many dollars each bucket can still take and the
`daily_budget.allocate` room loop sizes the buy to the smallest room. A buy sized to the room lands
the bucket at or under its cap (inclusive, the same 1e-9 tolerance as the other rooms).

  * `NOT_WIRED`          -- the default of `allocate(rooms=...)`: no rooms, byte-identical to before.
                            An explicit `None` means "couldn't measure" and fails closed.
  * `frame_of`           -- the holdings as one frame: gross, market value and sector per name.
  * `meta_of`            -- a candidate's {sector, group} (the stamp the group read left on it).
  * `orphan_meta`        -- the same for an emailed name this run doesn't decide (OQ1 fallback).
  * `Ledger`             -- the buckets: seeded from the holdings and today's emailed / logged buys,
                            asked `room_for` a candidate, charged by `spend`.
  * `post_buy`           -- the post-trade bucket percentages of one buy (the Trade Journal preview).
  * `row_stamp` / `meta_from_row` -- the allocation row's sector / sector_exempt / group_set columns (C5b).
  * `build_rooms` / `unknown_names` / `failure_line` / `carry` / `rooms_log_suffix` / `grow_extras`
                         -- the production wiring shared by the app and the cron (C5b).
  * `link_candidates` / `apply_links` -- OQ3: candidates that move together are ONE group.

Basis: the pre-trade gross `Sum of Market Value` (the SECTOR_CEILING / GROUP_CEILING basis, one
frame at one pricing time). A buy sized to the room therefore lands its bucket at
cap * G / (G + x) after the trade, under the cap.

Three-state conventions: a sector or group that can't be read is `UNKNOWN`, never "none". An UNKNOWN
emailed allocation is charged to EVERY bucket of that kind (the worst case; the card says so); an
UNKNOWN candidate is not sized. `None` is a real answer: an exempt sector (an ETF, or an add to an
"Other" holding) or a pick that joins no held group.

Pure: pandas / constants / sibling pure modules. No I/O, no clock, never raises. Decision-bearing, so
a `_GATE_FILES` member.
"""
from __future__ import annotations

import itertools
import math

from stock_analyzer import group_cap
from stock_analyzer.constants import GROUP_CEILING, SECTOR_CEILING, UNCLASSIFIED_SECTOR
from stock_analyzer.portfolio import resolve_sector

KIND_GROUP = "group"
KIND_SECTOR = "sector"
_CAP = {KIND_GROUP: GROUP_CEILING, KIND_SECTOR: SECTOR_CEILING}

_TOL = 1e-9

# The alloc-row stamp for "no sector room applies" (an exempt ETF): a real sector name can't be this.
EXEMPT_STAMP = "(exempt)"
UNMEASURED_REASON = "the sector and group caps couldn't be measured"


class _Marker:
    """A named singleton (compared with `is`)."""
    __slots__ = ("name",)

    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return self.name


NOT_WIRED = _Marker("NOT_WIRED")   # `allocate(rooms=NOT_WIRED)`: the sector / group rooms don't exist
UNKNOWN = _Marker("UNKNOWN")       # a sector / group that couldn't be read (never "none")


def unknown_reason(kind) -> str:
    """Why a candidate whose sector / group couldn't be read gets no size (limit from the constant)."""
    return f"its {kind} couldn't be read for the {_CAP[kind]:g}% {kind} cap"


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _norm(t):
    if t is None:
        return None
    s = str(t).strip().upper()
    return s or None


def _is_blank_sector(s) -> bool:
    return not s or s.lower() in (UNCLASSIFIED_SECTOR.lower(), "nan", "none")


# ── the frame ─────────────────────────────────────────────────────────────────
def _unknown_frame(reason) -> dict:
    return {"state": "unknown", "reason": reason}


def frame_of(port_df) -> dict:
    """The holdings as {"state": "ok", "gross": Sum MV, "mv": {T: MV}, "sector": {T: sector or None}}.
    "Other" (and a blank sector) maps to None: an unclassified holding is not a sector (G-16's own
    exclusion). State "unknown" (+ "reason") when the frame is missing / empty, a Ticker / Market
    Value / Sector column is absent, a ticker is blank, a market value isn't a finite number at or
    above zero, or the gross isn't above zero. Never raises."""
    try:
        if port_df is None or getattr(port_df, "empty", True):
            return _unknown_frame("no holdings were available")
        cols = getattr(port_df, "columns", ())
        if any(c not in cols for c in ("Ticker", "Market Value", "Sector")):
            return _unknown_frame("the holdings frame is missing a column")
        mv: dict = {}
        sector: dict = {}
        for tk, val, sec in zip(port_df["Ticker"], port_df["Market Value"], port_df["Sector"]):
            t = _norm(tk)
            v = _num(val)
            if t is None or v is None or v < 0:
                return _unknown_frame("a holding's market value couldn't be read")
            mv[t] = mv.get(t, 0.0) + v
            s = None if sec is None else str(sec).strip()
            if t not in sector or sector[t] is None:
                sector[t] = None if _is_blank_sector(s) else s
        gross = sum(mv.values())
        if not gross > 0:
            return _unknown_frame("the holdings' gross value isn't above zero")
        return {"state": "ok", "gross": gross, "mv": mv, "sector": sector}
    except Exception:
        return _unknown_frame("the holdings frame couldn't be read")


def _frame_ok(frame) -> bool:
    return (isinstance(frame, dict) and frame.get("state") == "ok"
            and _num(frame.get("gross")) is not None and frame["gross"] > 0
            and isinstance(frame.get("mv"), dict) and isinstance(frame.get("sector"), dict))


# ── what a name belongs to ────────────────────────────────────────────────────
def _meta(sector, group, worst=False) -> dict:
    return {"sector": sector, "group": group, "group_worst": bool(worst)}


def meta_of(item, *, is_etf, frame=None) -> dict:
    """{"sector": str | None | UNKNOWN, "group": frozenset | None | UNKNOWN, "group_worst": bool}
    for one candidate (a Grow Today pick / add, a Watchlist entry, a go-pick).

    Sector: an ETF (or an item stamped `sector_exempt` True: a Watchlist ETF card, whose entry
    carries no `asset_type`) is None (exempt, as G-16 / G-05); a name the `frame` holds takes the frame's sector
    (an add to an "Other" holding is None, exempt); otherwise the item's own `sector`, and a blank or
    "Other" one is UNKNOWN (unreachable today: `sector_unknown_picks` and the Watchlist's
    `sector_unknown` hold stop those names first, so it fails closed).
    Group: the item's `group_room` stamp (`group_cap.room_stamp`): a list = the held names it could
    join (frozenset), `{"set": None}` = it joins no held group (None); a missing or malformed stamp
    is UNKNOWN. `group_worst` is the stamp's own "worst" flag (the set came from an unmeasured
    holding or pair). Never raises (a failure reads as UNKNOWN / UNKNOWN)."""
    try:
        it = item if isinstance(item, dict) else {}
        t = _norm(it.get("ticker"))
        if is_etf or it.get("sector_exempt") is True:
            sec = None
        elif _frame_ok(frame) and t in frame["mv"]:
            sec = frame["sector"].get(t)
        else:
            raw = it.get("sector")
            s = "" if raw is None else str(raw).strip()
            sec = UNKNOWN if _is_blank_sector(s) else s
        stamp = it.get("group_room")
        grp, worst = UNKNOWN, False
        if isinstance(stamp, dict) and "set" in stamp:
            st = stamp["set"]
            if st is None:
                grp = None
            elif isinstance(st, (list, tuple, set, frozenset)):
                names = frozenset(n for n in (_norm(x) for x in st) if n)
                grp = names if names else None
            worst = bool(stamp.get("worst"))
        return _meta(sec, grp, worst)
    except Exception:
        return _meta(UNKNOWN, UNKNOWN)


def stamp_fields(meta) -> dict:
    """The two columns an emailed allocation row carries so a later run can charge it to its own
    buckets (OQ1; the DDL and the db read come in C5b): {"sector": the sector, EXEMPT_STAMP for an
    exempt one, None for UNKNOWN; "group_set": a sorted list (empty = joins no held group), None for
    UNKNOWN}. `meta_from_row` reads them back. Never raises."""
    try:
        m = meta if isinstance(meta, dict) else {}
        sec, grp = m.get("sector", UNKNOWN), m.get("group", UNKNOWN)
        return {"sector": (None if sec is UNKNOWN else EXEMPT_STAMP if sec is None else str(sec)),
                "group_set": (None if grp is UNKNOWN else [] if grp is None else sorted(grp))}
    except Exception:
        return {"sector": None, "group_set": None}


def row_stamp(meta) -> dict:
    """The columns an emailed allocation row carries in the database (C5b, the OQ1 DDL
    `docs/sql/new-position-budget-allocations-room-stamps.sql`): {"sector": the sector name, None
    when exempt or UNKNOWN; "sector_exempt": True = no sector room applies (an ETF, an add to an
    unclassified holding), False = a real sector, None = not recorded (UNKNOWN); "group_set": a
    sorted list ([] = joins no held group), None = UNKNOWN}. A boolean column, not a literal, so a
    sector can never be mistaken for the marker. `meta_from_row` reads it back. Never raises."""
    try:
        m = meta if isinstance(meta, dict) else {}
        sec, grp = m.get("sector", UNKNOWN), m.get("group", UNKNOWN)
        return {"sector": None if sec is UNKNOWN or sec is None else str(sec),
                "sector_exempt": None if sec is UNKNOWN else sec is None,
                "group_set": (None if grp is UNKNOWN else [] if grp is None else sorted(grp))}
    except Exception:
        return {"sector": None, "sector_exempt": None, "group_set": None}


def meta_from_row(row) -> dict:
    """The meta an allocation row's stamp fields give (`stamp_fields`'s inverse). A row with no
    `sector` / `group_set` (a legacy row, or one written before the stamp existed) is UNKNOWN on
    that side: None-safe `.get`, never an error."""
    try:
        r = row if isinstance(row, dict) else {}
        sec_raw = r.get("sector")
        flag = r.get("sector_exempt")
        if flag is True or (flag is None and sec_raw == EXEMPT_STAMP):
            sec = None           # the db column (`row_stamp`) or, with no column, the literal (`stamp_fields`)
        else:
            s = "" if sec_raw is None else str(sec_raw).strip()
            sec = UNKNOWN if _is_blank_sector(s) else s
        gs = r.get("group_set")
        if isinstance(gs, (list, tuple, set, frozenset)):
            names = frozenset(n for n in (_norm(x) for x in gs) if n)
            grp = names if names else None
        else:
            grp = UNKNOWN
        return _meta(sec, grp)
    except Exception:
        return _meta(UNKNOWN, UNKNOWN)


def orphan_meta(ticker, frame, read_component=None, *, is_etf=False) -> dict:
    """The meta of an emailed name this run doesn't decide and whose row carries no stamp.
    A held name takes its sector from the `frame` ("Other" = None, exempt) and its group from
    `read_component(ticker)` (an iterable of its component's tickers, or None when unknown): no
    `read_component` = UNKNOWN. A name that isn't held takes its sector from
    `portfolio.resolve_sector` (the curated / owner map, no provider label; "Other" = UNKNOWN unless
    `is_etf`, which is exempt = None) and an UNKNOWN group. Never raises."""
    try:
        t = _norm(ticker)
        if t is None:
            return _meta(UNKNOWN, UNKNOWN)
        grp = UNKNOWN
        if _frame_ok(frame) and t in frame["mv"]:
            sec = frame["sector"].get(t)
            if callable(read_component):
                comp = read_component(t)
                if comp is not None:
                    names = frozenset(n for n in (_norm(x) for x in comp) if n) | {t}
                    grp = names
            return _meta(sec, grp)
        if is_etf:
            return _meta(None, grp)
        s = resolve_sector(t)
        return _meta(UNKNOWN if _is_blank_sector(str(s or "").strip()) else str(s).strip(), grp)
    except Exception:
        return _meta(UNKNOWN, UNKNOWN)


# ── OQ3: candidates that move together are one group ─────────────────────────
def link_candidates(tickers, bundles, today, *, k=None) -> dict:
    """Measure the links among ONE run's candidate names (OQ3) with the group read's own pair rule
    (`group_cap.pair_link`: CORR_HIGH_PAIRS_THRESHOLD in any of the last GROUP_LINK_LOOKBACK_SESSIONS
    windows). `tickers` = the run's candidate tickers that are NOT held (a pick's link to a held name
    is already in its group stamp); `bundles` = {ticker: held_data-shaped entry ({"df": frame})},
    the same shape `group_cap.apply_to_grow` reads. A pair that can't be measured counts as linked
    too (the group read's own worst case); a name linked only that way is in `worst`. Returns
    {"neighbours": {ticker: sorted names it is linked to or can't be measured against} (names
    with none are absent), "components": [sorted lists of 2+ tickers chained through those links,
    for display only: `apply_links` never merges through a name that isn't bought],
    "worst": sorted tickers linked only through unmeasured pairs}. Never raises (a failure makes
    every name a worst-case neighbour of every other)."""
    names: list = []
    try:
        names = sorted({n for n in (_norm(t) for t in (tickers or ())) if n})
        bd = {}
        if isinstance(bundles, dict):
            bd = {n: v for n, v in ((_norm(k_), v) for k_, v in bundles.items()) if n}
        adj = {n: set() for n in names}
        sure: dict = {n: set() for n in names}
        for a, b in itertools.combinations(names, 2):
            st = group_cap.pair_link(bd.get(a), bd.get(b), today, k=k)["state"]
            if st in ("linked", "unmeasured"):
                adj[a].add(b)
                adj[b].add(a)
            if st == "linked":
                sure[a].add(b)
                sure[b].add(a)
        seen: set = set()
        comps: list = []
        for n in names:
            if n in seen:
                continue
            stack, members = [n], []
            seen.add(n)
            while stack:
                cur = stack.pop()
                members.append(cur)
                for nb in sorted(adj[cur]):
                    if nb not in seen:
                        seen.add(nb)
                        stack.append(nb)
            if len(members) >= 2:
                comps.append(sorted(members))
        nbrs = {n: sorted(adj[n]) for n in names if adj[n]}
        worst = sorted(n for n in nbrs if not sure[n])
        return {"neighbours": nbrs, "components": comps, "worst": worst}
    except Exception:
        many = len(names) >= 2
        return {"neighbours": {n: [x for x in names if x != n] for n in names} if many else {},
                "components": [sorted(names)] if many else [],
                "worst": sorted(names) if many else []}


def apply_links(meta, links) -> dict:
    """`meta` ({TICKER: meta_of dict}) with every linked candidate's DIRECT neighbours added to its
    group set (OQ3): a name's set gains the tickers of the names it is linked to, never their held
    sets. The Ledger counts a neighbour only once it is bought (sized or emailed) and then reaches
    that neighbour's bucket and held set; an unbought neighbour carries no dollars and bridges
    nothing (A links held X, B links only A: B is charged to X's group only once A is bought, and
    A-Z-B with Z unbought never joins A and B). A name whose group is UNKNOWN stays UNKNOWN (an
    unread name isn't sized and adds nothing to the others). `links` = `link_candidates`'s result.
    Input never mutated."""
    out = dict(meta) if isinstance(meta, dict) else {}
    try:
        lk = links if isinstance(links, dict) else {}
        w = lk.get("worst")
        worst = set(w) if isinstance(w, (list, tuple, set, frozenset)) else set()
        nb = lk.get("neighbours")
        for key, others in (nb.items() if isinstance(nb, dict) else ()):
            t = _norm(key)
            m = meta.get(t) if isinstance(meta, dict) else None
            if t is None or not isinstance(m, dict) or m.get("group") is UNKNOWN:
                continue
            held = m["group"] if isinstance(m.get("group"), frozenset) else frozenset()
            names = others if isinstance(others, (list, tuple, set, frozenset)) else ()
            adds = frozenset(n for n in (_norm(x) for x in names) if n and n != t)
            out[t] = _meta(m.get("sector", UNKNOWN), held | adds,
                           m.get("group_worst") or t in worst)
    except Exception:
        pass
    return out


# ── the ledger ────────────────────────────────────────────────────────────────
def usable(rooms) -> bool:
    """True when `rooms` is a wired rooms input: a dict with an ok frame and a meta dict."""
    return (isinstance(rooms, dict) and _frame_ok(rooms.get("frame"))
            and isinstance(rooms.get("meta"), dict)
            and (rooms.get("extra_committed") is None
                 or isinstance(rooms.get("extra_committed"), dict)))


def with_candidate_meta(rooms, candidates):
    """`rooms` with its `meta` extended by `meta_of` for every candidate dict (a non-marker one) the
    meta doesn't already name: the stamps a candidate carries (`sector`, `group_room`) are its meta
    unless the caller says otherwise, so an emailed size for a candidate (a reserved one) is charged
    to that candidate's own buckets and not as an orphan. None when `rooms` isn't usable. A new dict;
    the input is never mutated."""
    try:
        if not usable(rooms):
            return None
        meta = {}
        for k, v in rooms["meta"].items():
            t = _norm(k)
            if t and isinstance(v, dict):
                meta[t] = v
        for c in (candidates or ()):
            t = _norm(c.get("ticker")) if isinstance(c, dict) else None
            if t and t not in meta:
                meta[t] = meta_of(c, is_etf=bool(c.get("is_etf")), frame=rooms["frame"])
        return {**rooms, "meta": meta}
    except Exception:
        return None


def _holder(ticker, shares) -> dict:
    n = _num(shares)
    return {"ticker": ticker, "shares": int(n) if n is not None and n >= 1 else None}


class Ledger:
    """The sector and group buckets of one `allocate` run.

    A SECTOR bucket is a sector name: used = the held market value in it + the dollars charged to it.
    A GROUP bucket is a set of tickers (held names a candidate could join, linked candidates, the
    candidate itself), merged transitively: used = the held market value of every member + the dollars
    charged to the merged bucket. Charged = today's emailed-not-logged allocations (`live_allocs`),
    the caller's `extra_committed` ({ticker: dollars}, the cron's pass-2 carry), and every size
    `spend` records. A live row flagged `pseudo` True (`budget_view._plan`'s Grow Today / Watchlist
    sizes, which were never emailed) is charged the same but never named in a bucket's `holders`
    (the "Emailed, not logged yet" note). A buy LOGGED today is already in the frame's market value: its group is merged
    (so the whole group is one bucket) and no dollars are charged. `meta` = {ticker: meta dict} for
    every name this run decided; a name it lacks reads its allocation row's stamp, then
    `orphan_meta`. An UNKNOWN sector / group on an emailed allocation is charged to EVERY bucket of
    that kind (the worst case); `ok` is False when the ledger couldn't be built (callers fail
    closed). A live row flagged `group_stale` True (GroupReReadAfterTrade; an in-memory copy made by
    `page_sizing`, never stored) keeps its stamped set bridged but charges its dollars to the worst-case
    group charge like an UNKNOWN one (`_seed`). Never raises."""

    def __init__(self, frame, meta, logged, live_allocs, extra_committed=None, stamp_rows=None):
        self.ok = False
        try:
            self._init(frame, meta, logged, live_allocs, extra_committed, stamp_rows)
            self.ok = True
        except Exception:
            self.ok = False

    # -- construction
    def _init(self, frame, meta, logged, live_allocs, extra_committed, stamp_rows):
        if not _frame_ok(frame):
            raise ValueError("no frame")
        self._frame = frame
        self._gross = float(frame["gross"])
        self._mv = {str(k): float(v) for k, v in frame["mv"].items()}
        self._sec_mv: dict = {}
        for t, m in self._mv.items():
            s = frame["sector"].get(t)
            if s:
                self._sec_mv[s] = self._sec_mv.get(s, 0.0) + m
        self._meta = {}
        for k, v in (meta or {}).items():
            t = _norm(k)
            if t and isinstance(v, dict):
                self._meta[t] = v
        self._rows = {}
        for k, v in (stamp_rows or {}).items():
            t = _norm(k)
            if t and isinstance(v, dict):
                self._rows[t] = v
        self._bucket: dict = {}      # ticker -> bucket id
        self._buckets: dict = {}     # bucket id -> {"tickers", "committed", "holders"}
        self._next = 0
        self._sec_comm: dict = {}
        self._sec_hold: dict = {}
        self._unk_sec = 0.0
        self._unk_sec_hold: list = []
        self._unk_grp = 0.0
        self._unk_grp_hold: list = []
        for k, row in (live_allocs or {}).items():           # a bought name is in a bucket from the
            t = _norm(k)                                     # start, whatever the order they are seeded
            if t and isinstance(row, dict):
                self._merge({t})
        for k in (extra_committed or {}):
            t = _norm(k)
            if t:
                self._merge({t})
        for k in (logged or {}):
            t = _norm(k)
            g = self._resolve(t).get("group") if t else None
            if isinstance(g, frozenset):
                self._merge(self._joined(g, t))
        for k, row in (live_allocs or {}).items():
            t = _norm(k)
            if t and isinstance(row, dict):
                # a `pseudo` row (`budget_view._plan`'s Grow Today / Watchlist sizes, not emailed) is
                # charged its dollars like any other but never named as an emailed holder
                self._seed(t, row.get("dollars"), row.get("shares"),
                           holder=row.get("pseudo") is not True,
                           stale=row.get("group_stale") is True)
        for k, usd in (extra_committed or {}).items():
            t = _norm(k)
            if t:
                self._seed(t, usd, None)

    def _meta_dict(self, t, meta=None) -> dict:
        """The meta dict to use for `t`: the one passed, else this run's, else {} (all UNKNOWN)."""
        m = meta if isinstance(meta, dict) else self._meta.get(t)
        return m if isinstance(m, dict) else {}

    def _resolve(self, t) -> dict:
        """A name's meta: this run's decision first, then its allocation row's stamp, then the
        orphan rule; each side (sector, group) is filled independently."""
        base = self._meta_dict(t)
        sec = base.get("sector", UNKNOWN)
        grp = base.get("group", UNKNOWN)
        worst = bool(base.get("group_worst"))
        if sec is UNKNOWN or grp is UNKNOWN:
            row = meta_from_row(self._rows.get(t)) if t in self._rows else None
            if row is not None:
                sec = row["sector"] if sec is UNKNOWN else sec
                grp = row["group"] if grp is UNKNOWN else grp
        if sec is UNKNOWN or grp is UNKNOWN:
            om = orphan_meta(t, self._frame)
            sec = om["sector"] if sec is UNKNOWN else sec
            grp = om["group"] if grp is UNKNOWN else grp
        return _meta(sec, grp, worst)

    def _joined(self, group, t) -> set:
        """What a name's group set joins when it is bought: only the held names and the names already
        bought (in a bucket), plus the name itself. A neighbour that is not bought carries no
        dollars, so it bridges nothing."""
        return {x for x in group if x in self._mv or x in self._bucket} | {t}

    def _merge(self, tickers) -> int:
        """The id of the one bucket holding every ticker of `tickers` (existing buckets that touch
        it are merged; a new one is made when none does)."""
        ids = sorted({self._bucket[t] for t in tickers if t in self._bucket})
        if not ids:
            bid = self._next
            self._next += 1
            self._buckets[bid] = {"tickers": set(), "committed": 0.0, "holders": []}
            ids = [bid]
        keep = ids[0]
        b = self._buckets[keep]
        for other in ids[1:]:
            o = self._buckets.pop(other)
            b["tickers"] |= o["tickers"]
            b["committed"] += o["committed"]
            b["holders"].extend(o["holders"])
        b["tickers"] |= set(tickers)
        for t in b["tickers"]:
            self._bucket[t] = keep
        return keep

    def _is_stale(self, t) -> bool:
        """True when `t`'s allocation row is flagged `group_stale` (GroupReReadAfterTrade: a row whose
        `group_set` predates an in-app trade; set on an in-memory copy by `page_sizing`, never stored)."""
        row = self._rows.get(t)
        return isinstance(row, dict) and row.get("group_stale") is True

    def _seed(self, t, dollars, shares, holder=True, stale=False) -> None:
        """Charge one live allocation. `stale` (GroupReReadAfterTrade, a row flagged `group_stale` True):
        its stamped group set is pre-trade, so it still MERGES that set (the held names stay bridged, as
        before the flag) but its dollars go to the worst-case charge `_unk_grp` (every group bucket),
        never to the merged bucket's own committed dollars; a stale stamp of None / UNKNOWN charges
        `_unk_grp` as UNKNOWN does. The sector side is unchanged. A row without the flag is unchanged."""
        d = _num(dollars)
        if d is None or d <= 0:
            return
        m = self._resolve(t)
        h = _holder(t, shares)
        sec, grp = m["sector"], m["group"]
        if sec is UNKNOWN:
            self._unk_sec += d
            if holder:
                self._unk_sec_hold.append(h)
        elif sec is not None:
            self._sec_comm[sec] = self._sec_comm.get(sec, 0.0) + d
            if holder:
                self._sec_hold.setdefault(sec, []).append(h)
        if grp is UNKNOWN or stale:
            self._unk_grp += d
            if holder:
                self._unk_grp_hold.append(h)
            if stale and isinstance(grp, frozenset):
                self._merge(self._joined(grp, t))        # the stamped members stay bridged
        else:
            bid = self._merge(self._joined(grp, t) if isinstance(grp, frozenset) else {t})
            self._buckets[bid]["committed"] += d
            if holder:
                self._buckets[bid]["holders"].append(h)

    # -- the rooms
    def _closure(self, t, g):
        """(tickers, bucket ids) of the merged bucket a candidate with held-set `g` would form."""
        base = (g | {t}) if isinstance(g, frozenset) else {t}
        ids = {self._bucket[x] for x in base if x in self._bucket}
        tickers = set(base)
        for i in ids:
            tickers |= self._buckets[i]["tickers"]
        return tickers, ids

    def room_for(self, ticker, meta=None) -> dict:
        """{"group": room | None, "sector": room | None} for one candidate, each room a dict
        {"kind", "dollars" (what the bucket can still take, floored at 0), "dollars_ex_unknown"
        (the same without the worst-case charges), "unknown" (the worst-case dollars in `used`),
        "label" (the sentence noun phrase), "cap", "at_cap" (the bucket alone is at or over the cap),
        "holders" ([{"ticker", "shares"}] of the emailed names using the bucket), "used_today"
        (today's emailed / sized buys are charged to it), "dollars_ex_today" (what the holdings alone
        leave), "at_cap_merged" (a group at the cap only because it merged through a name bought
        today: the candidate's own stamped set is under it)}; None = no such
        room applies (an exempt sector, a pick that joins no held group). A sector or group that
        is UNKNOWN fails closed (zero room, worst-case flags); callers withhold the size first."""
        out = {"group": None, "sector": None}
        try:
            t = _norm(ticker)
            m = self._meta_dict(t, meta)
            sec, grp = m.get("sector", UNKNOWN), m.get("group", UNKNOWN)
            if grp is UNKNOWN:
                out["group"] = self._closed(KIND_GROUP, "its group")
            elif isinstance(grp, frozenset) or t in self._bucket:
                tickers, ids = self._closure(t, grp)
                mv = sum(self._mv.get(x, 0.0) for x in tickers)
                committed = sum(self._buckets[i]["committed"] for i in ids)
                cap_d = GROUP_CEILING / 100.0 * self._gross
                # only held and bought names are named (an unbought neighbour is no member of it)
                members = ", ".join(sorted(x for x in tickers
                                           if x in self._mv or x in self._bucket or x == t))
                label = (f"the group it could join ({members})" if m.get("group_worst")
                         else f"the {members} group")
                holders = [h for i in ids for h in self._buckets[i]["holders"]] + self._unk_grp_hold
                # the candidate's own stamped set (no merge through today's buys): when the closure
                # is at the cap and this alone is not, the bucket is at the cap only because it
                # merged through a name bought today
                own = (grp | {t}) if isinstance(grp, frozenset) else {t}
                own_mv = sum(self._mv.get(x, 0.0) for x in own)
                out["group"] = self._room(KIND_GROUP, cap_d, mv, committed, self._unk_grp, label,
                                          holders, merged=own_mv < cap_d - _TOL)
            if sec is UNKNOWN:
                out["sector"] = self._closed(KIND_SECTOR, "its sector")
            elif sec is not None:
                cap_d = SECTOR_CEILING / 100.0 * self._gross
                holders = list(self._sec_hold.get(sec, [])) + self._unk_sec_hold
                out["sector"] = self._room(KIND_SECTOR, cap_d, self._sec_mv.get(sec, 0.0),
                                           self._sec_comm.get(sec, 0.0), self._unk_sec, sec, holders)
        except Exception:
            out = {"group": self._closed(KIND_GROUP, "its group"),
                   "sector": self._closed(KIND_SECTOR, "its sector")}
        return out

    def bridges_unknown(self, ticker, meta=None) -> bool:
        """True when the merged group bucket `ticker` would form (the same closure `room_for` reads:
        its own set, today's links, the row stamps and `_joined`) holds a BOUGHT name (in a bucket,
        not held) whose group resolves UNKNOWN, or whose allocation row is flagged `group_stale`
        (GroupReReadAfterTrade: its stamped set predates an in-app trade, so it is untrusted). That
        name's own held group is unread, so its value is
        in no bucket and the ask's room would be under-charged: the caller marks the ask's group
        UNKNOWN (C4g; never read this inside `room_for`: its closed room words "no room"). False when
        the ticker's own group is already UNKNOWN (the caller withholds it first). Never raises (an
        error reads True: fail closed)."""
        try:
            t = _norm(ticker)
            grp = self._meta_dict(t, meta).get("group", UNKNOWN)
            if grp is UNKNOWN:
                return False
            tickers, _ids = self._closure(t, grp)
            return any(x != t and x in self._bucket and x not in self._mv
                       and (self._resolve(x).get("group") is UNKNOWN or self._is_stale(x))
                       for x in tickers)
        except Exception:
            return True

    @staticmethod
    def _room(kind, cap_d, mv, committed, unknown, label, holders, merged=False) -> dict:
        used = mv + committed + unknown
        at_cap = mv >= cap_d - _TOL
        return {"kind": kind, "dollars": max(0.0, cap_d - used),
                "dollars_ex_unknown": max(0.0, cap_d - (used - unknown)),
                # what the holdings alone leave (no charge of today's): `allocate` turns it into
                # shares at the candidate's price to say whether today's buys used the room
                "dollars_ex_today": max(0.0, cap_d - mv),
                "unknown": unknown, "label": label, "cap": _CAP[kind],
                "at_cap": at_cap, "at_cap_merged": bool(at_cap and merged), "holders": holders,
                # today's charges (emailed and sized buys, worst-case ones included) are part of the
                # shortfall: without them the room is just what the holdings leave
                "used_today": (committed + unknown) > _TOL}

    @staticmethod
    def _closed(kind, label) -> dict:
        return {"kind": kind, "dollars": 0.0, "dollars_ex_unknown": 0.0, "dollars_ex_today": 0.0,
                "unknown": 1.0, "label": label, "cap": _CAP[kind], "at_cap": False,
                "at_cap_merged": False, "holders": [], "used_today": True}

    def spend(self, ticker, dollars, meta=None) -> None:
        """Charge `dollars` of a size just given to `ticker`: its sector bucket, and its group
        bucket (merged with every bucket it touches)."""
        try:
            t = _norm(ticker)
            d = _num(dollars)
            if t is None or d is None or d <= 0:
                return
            m = self._meta_dict(t, meta)
            sec, grp = m.get("sector", UNKNOWN), m.get("group", UNKNOWN)
            if sec is UNKNOWN:
                self._unk_sec += d
            elif sec is not None:
                self._sec_comm[sec] = self._sec_comm.get(sec, 0.0) + d
            if grp is UNKNOWN:
                self._unk_grp += d
            elif isinstance(grp, frozenset) or t in self._bucket:
                bid = self._merge(self._joined(grp, t) if isinstance(grp, frozenset) else {t})
                self._buckets[bid]["committed"] += d
        except Exception:
            self.ok = False

    def summary(self) -> dict:
        """The cache view of the rooms, as percentages of the gross: {"groups": [{"label",
        "members", "used_pct" (held), "committed_pct" (today's emailed / sized buys), "left_pct",
        "worst"}], "sectors": [{"sector", "used_pct", "committed_pct", "left_pct"}]}. Only
        multi-name groups and groups with charged dollars are listed."""
        try:
            g = self._gross
            groups = []
            for b in sorted(self._buckets.values(), key=lambda x: sorted(x["tickers"])):
                if len(b["tickers"]) < 2 and not b["committed"]:
                    continue
                used = sum(self._mv.get(x, 0.0) for x in b["tickers"]) / g * 100.0
                comm = (b["committed"] + self._unk_grp) / g * 100.0
                members = sorted(b["tickers"])
                groups.append({"label": ", ".join(members), "members": members,
                               "used_pct": used, "committed_pct": comm,
                               "left_pct": max(0.0, GROUP_CEILING - used - comm),
                               "worst": self._unk_grp > 0})
            sectors = []
            for s in sorted(set(self._sec_mv) | set(self._sec_comm)):
                used = self._sec_mv.get(s, 0.0) / g * 100.0
                comm = (self._sec_comm.get(s, 0.0) + self._unk_sec) / g * 100.0
                sectors.append({"sector": s, "used_pct": used, "committed_pct": comm,
                                "left_pct": max(0.0, SECTOR_CEILING - used - comm)})
            return {"groups": groups, "sectors": sectors}
        except Exception:
            return {"groups": [], "sectors": []}


def build_ledger(rooms, logged, allocations, released=()):
    """The `Ledger` of one `allocate` run, or None when it can't be built. `logged` = {ticker:
    dollars bought today}, `allocations` = every emailed row ({ticker: {"shares", "dollars", ...}});
    the live ones (not logged, not in `released`) are charged, every row's stamp is available to
    name resolution. Uses the same predicates `daily_budget.allocate` charges its day budget with."""
    try:
        if not usable(rooms):
            return None
        logged_n = {str(k).upper(): v for k, v in (logged or {}).items() if _num(v)}
        rel = {str(t).upper() for t in released}
        alloc_n = {str(k).upper(): v for k, v in (allocations or {}).items()
                   if isinstance(v, dict)}
        live = {k: v for k, v in alloc_n.items() if k not in logged_n and k not in rel}
        led = Ledger(rooms["frame"], rooms["meta"], logged_n, live,
                     rooms.get("extra_committed"), stamp_rows=alloc_n)
        return led if led.ok else None
    except Exception:
        return None


# ── the production wiring (C5b): one builder for the app and the cron ─────────
def item_is_etf(item) -> bool:
    """True for a Grow Today / Watchlist / go-pick item that is an ETF (`asset_type` "etf": the
    rule `budget_view.collect_candidates` and `headless_alert_engine._budget_candidate` share)."""
    return isinstance(item, dict) and item.get("asset_type") == "etf"


def build_rooms(frame, items, links=None, extra_committed=None) -> dict:
    """The `rooms` input of `daily_budget.allocate` for ONE run, the same builder in the app
    (`budget_view.postpass`) and the cron (`headless_alert_engine`) so both give identical per-ticker
    results on identical inputs. `items` = every item this run decided (a Grow Today pick, add or
    overflow pick, a Watchlist entry, a go-pick; the first one for a ticker wins): each one's meta
    is `meta_of` (its own stamps; a held name takes the frame's sector). `links` = `link_candidates`'s
    result (OQ3): applied BEFORE the meta is handed over, so `rooms["meta"]` already holds every
    linked candidate's direct neighbours. Never mutates its inputs; never raises (a failure leaves
    the meta empty, so every candidate reads UNKNOWN and is withheld)."""
    meta: dict = {}
    try:
        for it in items or ():
            t = _norm(it.get("ticker")) if isinstance(it, dict) else None
            if t and t not in meta:
                meta[t] = meta_of(it, is_etf=item_is_etf(it), frame=frame)
        if isinstance(links, dict) and links:
            meta = apply_links(meta, links)
    except Exception:
        meta = {}
    return {"frame": frame, "meta": meta, "extra_committed": extra_committed}


def unknown_names(rooms, items) -> list:
    """Sorted tickers among `items` whose size the rooms can't bound: a non-marker sizing (it has
    `shares`) whose sector or group is UNKNOWN in `rooms["meta"]`; ["frame"] when `rooms` isn't
    usable (no frame, or a frame that isn't ok). The cron's `room_unknown` (a lane failure)."""
    try:
        if not usable(rooms):
            return ["frame"]
        meta = rooms["meta"]
        out = set()
        for it in items or ():
            if not isinstance(it, dict):
                continue
            sz = it.get("sizing")
            t = _norm(it.get("ticker"))
            if not t or not isinstance(sz, dict) or "shares" not in sz:
                continue
            m = meta.get(t)
            if not isinstance(m, dict) or m.get("sector") is UNKNOWN or m.get("group") is UNKNOWN:
                out.add(t)
        return sorted(out)
    except Exception:
        return ["frame"]


def failure_line(room_unknown) -> "str | None":
    """The lane-failure line when a run's sector / group rooms couldn't be read (the cron's
    `group_unread` precedent): None for an empty / missing list; "frame" = no rooms at all."""
    try:
        names = [str(n) for n in (room_unknown or ()) if str(n).strip()]
        if not names:
            return None
        if names == ["frame"]:
            return ("room_unknown: the sector and group caps couldn't be measured (the holdings "
                    "frame wasn't readable) -- every buy size was withheld this run")
        return (f"room_unknown: the sector or group couldn't be read for {', '.join(names)} -- "
                "their buy sizes were withheld this run")
    except Exception:
        return None


def carry(res, logged) -> dict:
    """{TICKER: dollars} of the sizes a pass gave to names already LOGGED today (a logged name is
    never an allocation, so its new size is in neither the holdings nor the allocations): the
    cron's pass 2 charges them through `extra_committed`. `res` = an `allocate` result. Empty when
    the pass didn't size anything or `logged` isn't a dict. Never raises."""
    out: dict = {}
    try:
        lg = {_norm(k) for k in (logged or {})} if isinstance(logged, dict) else set()
        per = res.get("per_ticker") if isinstance(res, dict) and res.get("state") == "ok" else None
        for tk, ent in (per or {}).items():
            t = _norm(tk)
            d = _num(ent.get("dollars")) if isinstance(ent, dict) else None
            if (t in lg and d and d > 0
                    and ent.get("status") in ("sized", "budget_partial")):
                out[t] = out.get(t, 0.0) + d
    except Exception:
        return {}
    return out


def _rows_of(summary, key):
    """The list under `summary[key]`, or `()` when it isn't a list (log-only reader)."""
    v = summary.get(key)
    return v if isinstance(v, (list, tuple)) else ()


def grow_extras(payload):
    """`(overflow_picks, room_links)` from a morning payload's `grow` dict: `([], None)` when the
    payload has no usable grow. The cron's `known_items` / `room_links` inputs (C5b)."""
    grow = payload.get("grow") if isinstance(payload, dict) else None
    if not isinstance(grow, dict):
        return [], None
    ov = grow.get("overflow_picks")
    return (list(ov) if isinstance(ov, (list, tuple)) else []), grow.get("room_links")


def rooms_log_suffix(summary, unknown=None) -> str:
    """The cron's log suffix for the rooms: ` · rooms: sector Tech 24.1%+3.2% today, 7.7% left;
    group ANT, CRWD 30.0%+1.0% today, 4.0% left (worst)`. Only buckets today's buys are charged to
    (or a worst-case charge sits on) are listed; ` · rooms: no sector or group charged today` when
    none is; ` · rooms: n/a` when `summary` is None (the rooms weren't built). `unknown` (the run's
    `room_unknown`) adds ` room_unknown=a,b`. Never raises."""
    try:
        tail = f" room_unknown={','.join(str(u) for u in unknown)}" if unknown else ""
        if not isinstance(summary, dict):
            return " · rooms: n/a" + tail
        parts = []
        for r in _rows_of(summary, "sectors"):
            if r.get("committed_pct", 0) > 0:
                parts.append(f"sector {r['sector']} {r['used_pct']:.1f}%+{r['committed_pct']:.1f}% "
                             f"today, {r['left_pct']:.1f}% left")
        for r in _rows_of(summary, "groups"):
            if r.get("committed_pct", 0) > 0 or r.get("worst"):
                parts.append(f"group {r['label']} {r['used_pct']:.1f}%+{r['committed_pct']:.1f}% "
                             f"today, {r['left_pct']:.1f}% left" + (" (worst)" if r.get("worst") else ""))
        return (" · rooms: " + ("; ".join(parts) if parts else "no sector or group charged today")
                + tail)
    except Exception:
        return " · rooms: n/a"


def post_buy(frame, ticker, sector, group_set, dollars) -> dict:
    """The post-trade percentages of one buy of `dollars` (the Trade Journal preview, C6): the
    sector's and the group's market value plus the buy, over the gross plus the buy (a buy raises
    the gross). `sector` None = exempt; `group_set` = the held names it joins (None = none).
    {"state": "ok", "sector": pct | None, "group": pct | None, "gross_after"} or {"state":
    "unknown"}. Not wired in C5a."""
    try:
        d = _num(dollars)
        t = _norm(ticker)
        if not _frame_ok(frame) or d is None or d < 0 or t is None:
            return {"state": "unknown"}
        gross_after = float(frame["gross"]) + d
        sec_pct = None
        if sector is not None:
            held = sum(m for x, m in frame["mv"].items() if frame["sector"].get(x) == sector)
            sec_pct = (held + d) / gross_after * 100.0
        grp_pct = None
        if group_set is not None:
            members = {n for n in (_norm(x) for x in group_set) if n} | {t}
            grp_pct = (sum(frame["mv"].get(x, 0.0) for x in members) + d) / gross_after * 100.0
        return {"state": "ok", "sector": sec_pct, "group": grp_pct, "gross_after": gross_after}
    except Exception:
        return {"state": "unknown"}

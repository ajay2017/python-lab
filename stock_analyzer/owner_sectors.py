"""Owner-set sectors: the sector the OWNER chose in the app for a held (or
being-bought) name that is not on the curated `portfolio.TICKER_SECTORS` map
(docs/plans/sector-set-in-app.md, SectorSetInApp).

Resolver order, applied in ONE place (`portfolio.resolve_sector`):
    curated TICKER_SECTORS -> owner_sectors -> translated provider label
    -> raw provider label -> "Other".
A row here can never move a curated name; once code curates a ticker the code
wins (🩺 System Trust ⑦ flags any disagreement, nothing is deleted).

Pure module: no Streamlit, no DB. It holds the last good copy of the
`owner_sectors` table for this process (the app) or run (cron) and decides what
a read or a confirmed write does to it. The DB read / write live in `db.py`.

Three-state copy, per the coordination rule (`None` = couldn't read, `{}` =
read and empty, populated = firing): `Snapshot.owner_map is None` is "offline".
A failed read KEEPS the earlier copy (`next_snapshot`), and `status` says which
of the four situations the app is in so a caller can word it. Imports only
`sector_vocab` and `asset_type` (and the stdlib), so `portfolio` can import it
without a cycle.
"""
from __future__ import annotations

import contextvars
import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Mapping, Optional

from stock_analyzer.asset_type import ASSET_TYPE_ETF, normalize as _normalize_asset_type
from stock_analyzer.sector_vocab import CURATED_SECTORS

# Must equal the DDL's `set_via IN (...)` list (docs/sql/owner-sectors.sql); a test pins it.
SET_VIA: frozenset = frozenset({"system_trust", "log_trade"})

# Default for a reader's `owner_map=` parameter: "use the map in force for this run".
CURRENT = object()


@dataclass(frozen=True)
class Snapshot:
    """One read of the `owner_sectors` table, plus how that read went.

    owner_map     {TICKER: sector} for the rows, or None = no copy at all.
    rows          {TICKER: full row dict}, or None (kept alongside owner_map).
    last_read_ok  None = never attempted, True / False = the last attempt's outcome.
    good_read_at  ET time of the last SUCCESSFUL read (never moved by a failure).
    attempted_at  ET time of the last attempt, success or not.
    """
    owner_map: Optional[Mapping[str, str]] = None
    rows: Optional[Mapping[str, dict]] = None
    last_read_ok: Optional[bool] = None
    good_read_at: Optional[datetime] = None
    attempted_at: Optional[datetime] = None


EMPTY = Snapshot()


def _norm(ticker) -> str:
    return "" if ticker is None else str(ticker).strip().upper()


def next_snapshot(prev: Snapshot, read_result, now_et: datetime) -> Snapshot:
    """The snapshot after one read attempt. Pure.

    read_result None  the read failed: keep `prev`'s map and rows, mark the read
                      failed, move `attempted_at` only (`good_read_at` stays).
    read_result {}    the table was read and is empty: an EMPTY map. An emptied
                      table must clear the copy, never keep the old rows.
    read_result {TICKER: {"sector": ..., <other columns>}}
                      replaces the map. A row without a usable string sector is
                      skipped. A label that is no longer curated is KEPT in the
                      map (so ⑦ can say it is ignored); `lookup` is what refuses it."""
    if read_result is None:
        return Snapshot(owner_map=prev.owner_map, rows=prev.rows, last_read_ok=False,
                        good_read_at=prev.good_read_at, attempted_at=now_et)
    owner_map: dict = {}
    rows: dict = {}
    for raw_tk, row in read_result.items():
        tk = _norm(raw_tk)
        sector = row.get("sector") if isinstance(row, dict) else None
        if not tk or not isinstance(sector, str) or not sector.strip():
            continue
        owner_map[tk] = sector
        rows[tk] = dict(row)
    return Snapshot(owner_map=owner_map, rows=rows, last_read_ok=True,
                    good_read_at=now_et, attempted_at=now_et)


def apply_write(prev: Snapshot, op: str, ticker, row, now_et: datetime) -> Snapshot:
    """The snapshot after a CONFIRMED write of one row (`op` "set" or "remove"). Pure.

    A delta on top of a USABLE map only: when `prev.owner_map` is None (no copy
    at all) `prev` is returned unchanged, because a one-row map built on nothing
    would hide that the rest of the table is unread; the next read heals it.
    The read-status stamps (`last_read_ok`, `good_read_at`, `attempted_at`) are
    deliberately not moved: a write is not a read of the table. `now_et` is
    accepted so every snapshot transition has one signature. A blank ticker is a
    no-op; an unknown `op` raises ValueError (a caller bug, not a runtime state)."""
    if op not in ("set", "remove"):
        raise ValueError(f"owner_sectors.apply_write: unknown op {op!r}")
    tk = _norm(ticker)
    if prev.owner_map is None or not tk:
        return prev
    owner_map = dict(prev.owner_map)
    rows = dict(prev.rows) if prev.rows is not None else {}
    if op == "set":
        new_row = dict(row) if isinstance(row, dict) else {}
        sector = new_row.get("sector")
        if not isinstance(sector, str) or not sector.strip():
            return prev
        owner_map[tk] = sector
        rows[tk] = new_row
    else:
        owner_map.pop(tk, None)
        rows.pop(tk, None)
    return Snapshot(owner_map=owner_map, rows=rows, last_read_ok=prev.last_read_ok,
                    good_read_at=prev.good_read_at, attempted_at=prev.attempted_at)


# ── the process holder and the per-run pin ───────────────────────────────────
_installed: Snapshot = EMPTY
_pinned: contextvars.ContextVar = contextvars.ContextVar("owner_sectors_pin", default=None)


def install(snap: Snapshot) -> None:
    """Make `snap` the process-wide last good copy (the app / a cron lane)."""
    global _installed
    _installed = snap


def snapshot() -> Snapshot:
    """The installed snapshot (`EMPTY` before anything is installed)."""
    return _installed


def pin_for_run(snap: Snapshot) -> None:
    """Pin `snap` for the current context (one Streamlit script run), so every
    reader in that run sees one map even if another session installs a newer one."""
    _pinned.set(snap)


def current_map() -> Optional[Mapping[str, str]]:
    """The owner map in force: the pinned snapshot's, else the installed one's,
    else None (no copy: callers fall back to the provider-label chain)."""
    pinned = _pinned.get()
    if pinned is not None:
        return pinned.owner_map
    return _installed.owner_map


def reset_for_tests() -> None:
    """Clear the process holder and the pin. Test isolation only."""
    global _installed
    _installed = EMPTY
    _pinned.set(None)


# ── readers ──────────────────────────────────────────────────────────────────
def lookup(ticker, owner_map) -> Optional[str]:
    """The owner-set curated sector for `ticker`, or None.

    The ticker is normalised with strip + upper only (no share-class or exchange
    rewrite: BRK-B and 000660.KS are keys as typed). `owner_map` keys are
    expected upper-case (`next_snapshot` / `apply_write` normalise them). A value
    that is not a `CURATED_SECTORS` label ("Other", a provider label, a label
    since renamed) is ignored. A None map or a blank ticker is None."""
    if owner_map is None:
        return None
    tk = _norm(ticker)
    if not tk:
        return None
    val = owner_map.get(tk)
    return val if isinstance(val, str) and val in CURATED_SECTORS else None


def mapped_sector(ticker, curated, owner_map=CURRENT) -> Optional[str]:
    """Curated map first, then the owner map; None when neither places it.
    `owner_map=CURRENT` (default) reads `current_map()`."""
    tk = _norm(ticker)
    hit = curated.get(tk) if tk else None
    if hit:
        return hit
    return lookup(tk, current_map() if owner_map is CURRENT else owner_map)


def status(snap: Snapshot) -> str:
    """"not_loaded" (never attempted), "ok" (the last read succeeded),
    "stale_copy" (the last read failed, an earlier copy is in use) or "no_copy"
    (the last read failed and there is no copy at all)."""
    if snap.last_read_ok is None:
        return "not_loaded"
    if snap.last_read_ok:
        return "ok"
    return "stale_copy" if snap.owner_map is not None else "no_copy"


def fingerprint(snap: Snapshot) -> str:
    """"offline" when there is no copy, else a sha1 of the sorted (ticker,
    sector) items. Content only: no timestamp or read status goes in, so two
    reads of the same table match and a changed row changes it."""
    if snap.owner_map is None:
        return "offline"
    return hashlib.sha1(repr(sorted(snap.owner_map.items())).encode("utf-8")).hexdigest()


# Pages whose run retries a failed read (the two that say what the owner's sector
# settings do: 🏠 Home builds the buy / sell decisions, 🩺 System Trust shows ⑦).
_RETRY_PAGES = frozenset({"🏠 Home", "🩺 System Trust"})


def should_read(view, page, refresh_pressed) -> bool:
    """Whether this Streamlit run reads the `owner_sectors` table. Pure.

    view             this SESSION's last attempt: None = never attempted, True = it
                     read fine, False = it failed.
    page             the active page label (`nav_page`).
    refresh_pressed  True on the run the 🩺 System Trust "🔄 Refresh checks" button
                     was pressed.

    Reads on: the session's first run; a 🏠 Home / 🩺 System Trust run while the
    session's last attempt failed; a refresh press. Never otherwise (no timer: a
    row another tab writes reaches this session through the fingerprint check
    after its next read)."""
    if view is None:
        return True
    if refresh_pressed:
        return True
    return view is False and page in _RETRY_PAGES


def validate_set(ticker, sector, *, curated, is_fund: bool, held_or_buying: bool,
                 set_via) -> tuple[bool, str]:
    """(True, "ok") when an owner row for `ticker` -> `sector` may be written,
    else (False, <reason code>). Checked in this order:
    "blank_ticker", "curated" (the ticker is on `curated`), "not_curated_label"
    (the sector is not a `CURATED_SECTORS` label: "Other" and every provider
    label land here), "fund", "not_held" (neither held nor being bought),
    "bad_set_via" (not in `SET_VIA`)."""
    tk = _norm(ticker)
    if not tk:
        return False, "blank_ticker"
    if tk in curated:
        return False, "curated"
    if not isinstance(sector, str) or sector not in CURATED_SECTORS:
        return False, "not_curated_label"
    if is_fund:
        return False, "fund"
    if not held_or_buying:
        return False, "not_held"
    if set_via not in SET_VIA:
        return False, "bad_set_via"
    return True, "ok"


def is_fund(holding_asset_type, bundle_asset_type) -> bool:
    """True when either the holdings row's "Asset Type" or the loaded bundle's
    asset type is the ETF type (`asset_type.normalize` default: anything that
    is not exactly "etf" reads "stock", the app's fail-safe)."""
    return ASSET_TYPE_ETF in (_normalize_asset_type(holding_asset_type),
                              _normalize_asset_type(bundle_asset_type))

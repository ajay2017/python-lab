"""Leading sectors: which sector funds are CONFIRMED leaders when some could not be
read (YfBatchDropsTicker C1, owner decision D1 2026-12-19).

The Brief ranks the `SECTOR_ETF` funds by 1-week return and calls the top
`LEADING_SECTORS_TOP_N` "leading". Those funds feed a rank bonus in
`daily_briefing._sector_bonus`, the Home tone card's "Leading:" line, Grow Today's
header and Catalyst Watch's 🔥 flag. A batch download can drop a single fund
without raising, so the ranking may be built from a partial frame. Ranking only
the funds that came back could crown a fund that is not really top N, so:

  RULE (confirmed leaders). With m funds unread, only the top (N - m) READ funds
  are leaders; no leader is confirmed when m >= N.
  PROOF. At most m unread funds can rank above a read fund. So a read fund at read
  rank k has a true rank of at most k + m. If k <= N - m then its true rank <= N.
  When m >= N no read fund can be shown to be in the top N, so none is confirmed.

Pure: no streamlit, no network, no clock. Nothing here raises; a failure reads as
UNREAD (no bonus), never as "nothing is leading". Plain text only (the caller
escapes at the HTML sink).
"""
from __future__ import annotations

import math

import pandas as pd

from stock_analyzer.constants import LEADING_SECTORS_TOP_N
from stock_analyzer.portfolio import SECTOR_ETF

COMPLETE, PARTIAL, UNREAD = "complete", "partial", "unread"

# Today's pinned wording for a failed read (the tone card says so instead of
# dropping the line; the strings are pinned by tests).
_NOT_CHECKED_UNAVAILABLE = (
    " · Leading sectors not checked (sector prices unavailable; the Brief's next refresh retries)"
)
_CATALYST_UNAVAILABLE = " · ⚪ 🔥 leading-sector flag unavailable this session"


def _finite(v) -> bool:
    try:
        return v is not None and math.isfinite(float(v))
    except (TypeError, ValueError):
        return False


def _expected_funds(sector_etf: dict) -> list[str]:
    """Every distinct fund of the sector map, upper-cased, in map order."""
    return list(dict.fromkeys(str(v).upper() for v in sector_etf.values()))


def _as_list(v) -> list:
    return list(v) if isinstance(v, (list, tuple, set, frozenset)) else []


def confirmed_leaders(returns: dict, expected: list, top_n: int = LEADING_SECTORS_TOP_N) -> dict:
    """{"state", "confirmed", "unconfirmed", "unread_funds"} for `returns` (fund ->
    1W %) against the `expected` fund list.

    A fund is read only when it is in `expected` and its return is finite. Read
    funds are ranked descending, ties in `expected` order (a stable sort, as
    `leading_bonus_readout.leading_funds` does). `confirmed` is the first
    (top_n - m) of them, `unconfirmed` the read funds that would be in the top
    `top_n` of the read set but cannot be shown to be in the true top `top_n`.
    State: COMPLETE (m == 0), PARTIAL (0 < m < top_n), UNREAD (m >= top_n, or
    nothing expected)."""
    try:
        exp = list(dict.fromkeys(str(f).upper() for f in expected))
        ret = {str(k).upper(): v for k, v in (returns.items() if isinstance(returns, dict) else ())}
        read = [f for f in exp if _finite(ret.get(f))]
        unread = [f for f in exp if f not in read]
        m = len(unread)
        if not exp or m >= top_n:
            return {"state": UNREAD, "confirmed": [], "unconfirmed": [],
                    "unread_funds": unread}
        ranked = sorted(read, key=lambda f: -float(ret[f]))   # stable
        n_ok = top_n - m
        return {"state": COMPLETE if m == 0 else PARTIAL,
                "confirmed": ranked[:n_ok], "unconfirmed": ranked[n_ok:top_n],
                "unread_funds": unread}
    except Exception:
        return {"state": UNREAD, "confirmed": [], "unconfirmed": [], "unread_funds": []}


def decide(sect_df, sector_etf: dict = SECTOR_ETF, top_n: int = LEADING_SECTORS_TOP_N) -> dict:
    """The Brief's leading-sector read from the sector-returns frame (columns "ETF"
    and "1W"; `attrs["missing_funds"]` when the producer left funds out).

    Returns {"state", "leading": [{"etf", "sector", "aliases", "return_1w"}],
    "unread_funds": [...]}. Each entry has the shape the Brief has always used:
    `aliases` is every `sector_etf` key sharing the fund (IGV -> three), `sector`
    the first alias. Unread funds = expected funds missing from the frame or with a
    non-finite 1W, UNION the frame's own `missing_funds` note (so a frame that lost
    its attrs through a cache is still detected, and a fund the note names is
    never trusted). A frame that is None, not a DataFrame, empty or without both
    columns is UNREAD with no funds named; so is any exception."""
    unread_result = {"state": UNREAD, "leading": [], "unread_funds": []}
    try:
        if (sect_df is None or not isinstance(sect_df, pd.DataFrame) or sect_df.empty
                or "ETF" not in sect_df.columns or "1W" not in sect_df.columns):
            return unread_result
        expected = _expected_funds(sector_etf)
        returns: dict[str, float] = {}
        for etf, r in zip(sect_df["ETF"], sect_df["1W"]):
            key = str(etf).upper()
            if key not in returns and _finite(r):
                returns[key] = float(r)
        noted = sect_df.attrs.get("missing_funds") if isinstance(sect_df.attrs, dict) else None
        for f in _as_list(noted):
            returns.pop(str(f).upper(), None)
        res = confirmed_leaders(returns, expected, top_n)
        leading = []
        for etf in res["confirmed"]:
            aliases = [k for k, v in sector_etf.items() if str(v).upper() == etf]
            leading.append({
                "etf": etf,
                "sector": aliases[0] if aliases else etf,
                "aliases": aliases,
                "return_1w": float(returns[etf]),
            })
        return {"state": res["state"], "leading": leading, "unread_funds": res["unread_funds"]}
    except Exception:
        return unread_result


def unread_label(fund: str, sector_etf: dict = SECTOR_ETF) -> str:
    """"Healthcare (XLV)": the fund's first sector alias and its ticker."""
    f = str(fund).upper()
    for k, v in sector_etf.items():
        if str(v).upper() == f:
            return f"{k} ({f})"
    return f


def _state_of(mc) -> str:
    """The market context's leading state; a missing / unknown `leading_state` is
    derived from `leading_checked` (an older bundle reads as checked)."""
    if not isinstance(mc, dict):
        return UNREAD
    st = mc.get("leading_state")
    if st in (COMPLETE, PARTIAL, UNREAD):
        return st
    return COMPLETE if mc.get("leading_checked", True) else UNREAD


def _unread_funds_of(mc) -> list:
    return _as_list(mc.get("leading_unread_funds")) if isinstance(mc, dict) else []


def lead_text(market_context, sector_etf: dict = SECTOR_ETF) -> str:
    """The tone card's leading-sectors segment (plain text, with its own leading
    " · "), per state: the "Leading:" line for the first two confirmed leaders; the
    same plus the funds not read when partial; "not checked" when unread."""
    try:
        mc = market_context
        state = _state_of(mc)
        unread = _unread_funds_of(mc)
        if state == UNREAD:
            if not unread:
                return _NOT_CHECKED_UNAVAILABLE
            total = len(_expected_funds(sector_etf))
            return (f" · Leading sectors not checked ({len(unread)} of {total} sector fund "
                    f"prices couldn't be read; the Brief's next refresh reads them again)")
        leading = _as_list(mc.get("leading_sectors"))
        base = (" · Leading: " + ", ".join(
            f"{ls['sector']} ({float(ls['return_1w']):+.1f}% 1W)" for ls in leading[:2]
        )) if leading else ""
        if state == PARTIAL and unread:
            labels = ", ".join(unread_label(f, sector_etf) for f in unread)
            if not base:
                return f" · Leading sectors not confirmed ({labels} not read)"
            return base + f" ({labels} not read, so another sector may also be leading)"
        return base
    except Exception:
        return _NOT_CHECKED_UNAVAILABLE


def leading_cache_value(market_context):
    """Catalyst Watch's `_leading_sectors_cache` value from a market context: every
    alias of each confirmed leader (sorted), or None when the read was unread."""
    if _state_of(market_context) == UNREAD:
        return None
    try:
        return sorted({
            alias
            for ls in _as_list(market_context.get("leading_sectors"))
            for alias in (ls.get("aliases") or [ls.get("sector", "")])
        })
    except Exception:
        return None


def unread_cache_value(market_context):
    """`_leading_funds_unread_cache`: None = leading set not checked (unread), []
    = every fund read, a list = the funds not read (partial)."""
    state = _state_of(market_context)
    if state == UNREAD:
        return None
    if state == COMPLETE:
        return []
    return _unread_funds_of(market_context)


def catalyst_note(leading_raw, unread_raw, sector_etf: dict = SECTOR_ETF) -> str:
    """The Catalyst Watch caption suffix: leading flag unavailable (cache None), or
    which funds were not read so a leading sector may be unmarked, else ""."""
    if leading_raw is None:
        return _CATALYST_UNAVAILABLE
    funds = _as_list(unread_raw)
    if funds:
        labels = ", ".join(unread_label(f, sector_etf) for f in funds)
        return (f" · 🔥 marks confirmed leading sectors only: {labels} not read, "
                f"so a leading sector may be unmarked")
    return ""

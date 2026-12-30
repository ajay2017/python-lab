"""The lines 🏠 Home's held boxes say under Grow Today (XcheckGrowTodaySize C3a,
docs/plans/xcheck-grow-today.md): one line per pick / mover / ETF pick / add Grow Today HELD today
because its two price sources disagree (`grow["price_held_picks"]`, the price-dispute box).

  lines(items, holders, cache_day, today, releasable) -> [{"ticker", "line"}]

The same function serves the two own-chart boxes (FallingNameEnterNow D1 C4,
`grow["deterioration_held_picks"]` and `grow["deterioration_unread_picks"]`) through keyword-only
options for the fallback clauses, the two verbs and whether the reason already carries its clearing
clause; the defaults give the price-dispute wording unchanged.

A held name falls in one of two cases, read from Home's own budget cache:

* RESERVED: the name still holds an UNRELEASED emailed allocation from Grow Today's own emails
  (`entry_rr_hold.GROW_ALLOC_SOURCES`; `holders` is the cache's ``holders`` list, the cache's
  ``day`` must be today). The email already charged its room to today's budget and the
  allocation stands until the owner releases it, so the line says the pick is no longer a buy
  today and that its room stays reserved in today's budget ("Its N-share room stays reserved in
  today's budget.", or "Its room stays reserved." when the share count can't be read). A
  "Not buying these today?" pointer is added to a reserved name's line only when THAT ticker is in
  `releasable` (the tickers whose release the page offers; an iterable of tickers, or None / empty).
* NOT RESERVED: nothing was emailed (or it was released, or the cache is not today's): "not a buy
  today".

Every line ends with when the hold clears. Plain text beside a bold ticker (``**TK**``); the
caller escapes ``$`` for its renderer. Pure: no clock (``today`` is passed in), no I/O, no
streamlit, no threshold. Never raises: a malformed item is skipped, a malformed input reads as
nothing reserved.
"""
from __future__ import annotations

from stock_analyzer.entry_rr_hold import GROW_ALLOC_SOURCES

_REASON_FALLBACK = "its two price sources disagree"
_CLEARS_FALLBACK = "its two price sources agree again"

# The keyword options 🏠 Home's two own-chart boxes pass (FallingNameEnterNow D1 C4); app.py and the
# tests use these same dicts. The unread box also passes `clears_override` (app.py builds it from
# BRIEF_AUTO_REFRESH_MINUTES).
OWN_CHART_HELD_KW = dict(reason_fallback="its own chart reads EXIT",
                         clears_fallback="its own chart no longer reads EXIT", reason_has_clears=True)
OWN_CHART_UNREAD_KW = dict(reason_fallback="its own chart couldn't be read",
                           clears_fallback="its chart is read again",
                           free_verb="no decision today", reserved_verb="no longer a buy today")


def _plain(text) -> str:
    """No dollar sign and no bold marker survives into a clause."""
    return str(text if text is not None else "").replace("**", "").replace("$", "").strip()


def _clause(text, fallback) -> str:
    """A reason / condition clause with no trailing period, `fallback` when it is empty."""
    t = _plain(text).rstrip(".").strip()
    return t or fallback


def _clears(text, fallback=_CLEARS_FALLBACK) -> str:
    t = _clause(text, fallback)
    return t[len("when "):].strip() if t.lower().startswith("when ") else t


def _reserved_shares(holders, cache_day, today) -> dict:
    """``{TICKER: shares | None}`` for every unreleased Grow-source holder, {} when the holder
    list or the cache's day can't be read for today."""
    out: dict = {}
    try:
        today_iso = today.isoformat() if hasattr(today, "isoformat") else str(today)
        if not isinstance(holders, list) or cache_day != today_iso:
            return out
        for h in holders:
            if not isinstance(h, dict) or h.get("released_at"):
                continue
            src = h.get("source")
            if not (isinstance(src, str) and src.strip() in GROW_ALLOC_SOURCES):
                continue
            tk = str(h.get("ticker") or "").strip().upper()
            if not tk:
                continue
            n = h.get("shares")
            ok = isinstance(n, int) and not isinstance(n, bool) and n >= 1
            out[tk] = n if ok else None
    except Exception:
        return {}
    return out


def lines(items, holders, cache_day, today, releasable, *, reason_fallback=_REASON_FALLBACK,
          clears_fallback=_CLEARS_FALLBACK, reason_has_clears=False,
          free_verb="not a buy today", reserved_verb="no longer a buy today",
          clears_override=None) -> list:
    """``[{"ticker", "line"}]``, one per distinct price-held ticker in `items` (the
    ``price_held_picks`` dicts: ``ticker``, ``reason``, ``clears_when``), in order.

    Reserved (see the module note): ``**TK** — no longer a buy today: {reason}. Its N-share room
    stays reserved in today's budget.`` (``Its room stays reserved.`` when the share count is
    unknown), then `` Tap "Not buying these today?" above to free its room.`` only when that ticker
    (upper-cased) is in `releasable` (a list / tuple / set of tickers; anything else, None included,
    offers no release). Not reserved: ``**TK** — not a buy today: {reason}.`` Both end
    `` Clears when {clears_when}.``, unless `reason_has_clears` and the item's OWN reason was
    non-empty (it already ends with its clearing clause, so nothing is appended; a reason that fell
    back gets the clause as usual). `free_verb` / `reserved_verb` replace the two verbs,
    `reason_fallback` / `clears_fallback` the texts used when an item's own are empty, and a
    non-empty string `clears_override` replaces every item's `clears_when`. Never raises."""
    out: list = []
    try:
        reserved = _reserved_shares(holders, cache_day, today)
        rel = ({str(t).strip().upper() for t in releasable}
               if isinstance(releasable, (list, tuple, set, frozenset)) else set())
        seen: set = set()
        for it in (items if isinstance(items, (list, tuple)) else []):
            try:
                if not isinstance(it, dict):
                    continue
                tk = str(it.get("ticker") or "").strip().upper()
                if not tk or tk in seen:
                    continue
                seen.add(tk)
                own_reason = _clause(it.get("reason"), "")
                reason = own_reason or reason_fallback
                if tk in reserved:
                    n = reserved[tk]
                    stay = f"Its {n}-share room stays reserved in today's budget." if n is not None \
                        else "Its room stays reserved."
                    line = f"**{tk}** — {reserved_verb}: {reason}. {stay}"
                    if tk in rel:
                        line += " Tap \"Not buying these today?\" above to free its room."
                else:
                    line = f"**{tk}** — {free_verb}: {reason}."
                if not (reason_has_clears and own_reason):
                    when = _clears(clears_override if isinstance(clears_override, str) and clears_override.strip()
                                   else it.get("clears_when"), clears_fallback)
                    line += f" Clears when {when}."
                out.append({"ticker": tk, "line": line})
            except Exception:
                continue
    except Exception:
        return []
    return out

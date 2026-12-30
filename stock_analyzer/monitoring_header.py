"""Wording for the Monitoring / Awareness section when it holds a stop to raise.

Sweep #38 (AwarenessOnlyText leg, owner 2026-12-28): 🏠 Home's Monitoring header said
"FYI" and "no action needed" right above a "→ ACT: Raise stop to $X" card (a TIGHTEN_ONLY
action). The header now NAMES the stop to raise ("1 stop to raise (SPCX), no trade"), and the
green all-clear box, the Act Today header ("no trade", not "you're set"), the Today's Actions
tile and 🧾 Summary's green box say the same.

Pure: no streamlit, no app imports. app.py only renders these strings (it escapes every
ticker through `_safe_html` at the render site).
"""
from __future__ import annotations


def _raise_rows(items):
    """(ticker, under_reduce) of the Awareness cards whose action is a stop raise
    (TIGHTEN_ONLY), upper-cased, de-duplicated, in card order. Malformed rows are skipped.
    `under_reduce` marks a stop card that sits beside today's Act Today sale of the same
    name (it tightens the stop on the shares kept after that sale)."""
    out: list[tuple[str, bool]] = []
    seen: set[str] = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        action = item.get("action")
        if not isinstance(action, dict) or action.get("type") != "TIGHTEN_ONLY":
            continue
        t = str(item.get("ticker") or "").strip().upper()
        if t and t not in seen:
            seen.add(t)
            out.append((t, action.get("under_reduce") is True))
    return out


def stop_raise_tickers(items) -> list[str]:
    """Tickers of the Awareness cards whose action is a stop raise (TIGHTEN_ONLY),
    upper-cased, de-duplicated, in card order. Malformed rows are skipped."""
    return [t for t, _ in _raise_rows(items)]


def stop_raise_phrase(tickers) -> str | None:
    """'1 stop to raise (SPCX)' / '2 stops to raise (SPCX, META)'; None when empty."""
    if not tickers:
        return None
    n = len(tickers)
    return f"{n} stop{'s' if n != 1 else ''} to raise ({', '.join(tickers)})"


KEPT_SHARES = "on the shares kept after today's sale"


def header_note(items) -> str:
    """The note after 🏠 Home's Monitoring header. A stop card beside today's sale of the same
    name is never paired with "no trade" (Act Today above sells that name): it says the stop is
    on the shares kept after the sale, and "no trade" is added only when no stop card is."""
    rows = _raise_rows(items)
    if not rows:
        return "No action today"
    kept = [t for t, r in rows if not r]
    reduce = [t for t, r in rows if r]
    n = len(rows)
    inner = ", ".join(kept)
    if reduce:
        inner += ("; " if kept else "") + f"{', '.join(reduce)} {KEPT_SHARES}"
    note = f"{n} stop{'s' if n != 1 else ''} to raise ({inner})"
    return note if reduce else f"{note}, no trade"


def act_label(items) -> str | None:
    """🏠 Home's Act Today header on a day with no Act Today card while a stop is to raise
    below ("no trade", never "you're set"); None otherwise (the app keeps its own label)."""
    return "✅ Act Today — no trade" if _raise_rows(items) else None


def all_clear_head(items) -> str | None:
    """Bold line of Home's green all-clear box when a stop is to raise; None otherwise
    (the app keeps its 'Nothing to act on' line)."""
    phrase = stop_raise_phrase(stop_raise_tickers(items))
    return f"No trade today — {phrase} below." if phrase else None


def tile_suffix(items) -> str:
    """Suffix after the Today's Actions tile's monitoring count ('' when no raise)."""
    phrase = stop_raise_phrase(stop_raise_tickers(items))
    return f", {phrase}" if phrase else ""


def summary_line(items) -> str | None:
    """🧾 Summary's green-box line (points at 🏠 Home); None when no stop is to raise."""
    phrase = stop_raise_phrase(stop_raise_tickers(items))
    return f"No trade today — {phrase} on 🏠 Home." if phrase else None

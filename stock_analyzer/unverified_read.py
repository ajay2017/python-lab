"""What stands while a price or a fundamentals read is unverified (pure, no I/O).

VerifyWithBrokerLines (2026-12-25): three screens used to hand the decision back to the owner
("verify against your broker", "treat with caution"). The app decides, so each now says what is
in force and what clears it:

* `xcheck_home_text`      the tail of 🏠 Home's "Price unverified - sources disagree" banner;
* `xcheck_analysis_text`  the matching note under 📈 Analysis's banner;
* `fundamentals_gap_text` the line under 📈 Analysis's "Verdict withheld - fundamentals
                          unavailable" box, relaying whichever 🏠 Grow Today call stands.

Display only: it never creates, removes or resizes a call. No constant, no threshold, no clock,
no streamlit. Never raises. Plain text only (no `$`, no `**`, no HTML), so every line is safe in
`st.error` / `st.warning` and, escaped by the caller, inside a `<small>`.

`bad` is the dict of ALREADY-FILTERED cross-check rows the page lists ({ticker: row}, filtered by
`util.xcheck_is_alarm_worthy`: app.py's `_xc_bad` / `_an_bad`); this module does not re-apply
that filter. A row is a dict from `orchestrator`'s price cross-check
(`prev_ok`, `live_ok`, `primary_source`, ...); anything else is skipped.
"""
from __future__ import annotations

from stock_analyzer import pillar_availability

_NAME_FALLBACK = "this name"
_PRIMARY_FALLBACK = "the primary source"


def _tick(value) -> str:
    """A display ticker: stripped, upper-cased, markup characters removed; "" if unusable
    (not a string, empty, NAN / NONE)."""
    if not isinstance(value, str):
        return ""
    t = value.strip().upper()
    for ch in "$<>*":
        t = t.replace(ch, "")
    t = t.strip()
    return "" if t in ("", "NAN", "NONE") else t


def _join(names) -> str:
    """"A", "A and B", "A, B and C"."""
    names = list(names)
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _usable(bad) -> dict:
    """{clean ticker: row} for the usable rows of `bad` (a dict of dict rows), else {}."""
    if not isinstance(bad, dict):
        return {}
    out = {}
    for k, row in bad.items():
        t = _tick(k)
        if t and isinstance(row, dict) and t not in out:
            out[t] = row
    return out


def _it(n: int) -> str:
    return "it" if n == 1 else "them"


def xcheck_primary_source(bad):
    """The first named `primary_source` among the usable rows (a provider key such as
    "finnhub"), or None when no row names one. The caller maps it to a label."""
    try:
        for row in _usable(bad).values():
            ps = row.get("primary_source")
            if isinstance(ps, str) and ps.strip():
                return ps.strip()
    except Exception:
        pass
    return None


def xcheck_home_text(bad, when_phrase, primary_label, stop_lines=None):
    """The text under 🏠 Home's price-cross-check banner, or None when no row is usable.

    `when_phrase` is `session_label.move_when_phrase(now_et)` ("today", "in the last session
    (Fri Dec 25)"); falsy reads "today". `primary_label` is the primary source's display name;
    falsy / non-string reads "the primary source".

    Rows whose two prior closes disagree (`prev_ok is False`) are left out of Day Shock and show
    an unverified day change on the Live Prices strip and the Holdings table; the sentence names
    them. The second sentence is said for every row: the stop, value and P&L stand, and so do
    🔴 Act Today's calls (stop calls read the primary live price and the daily history).

    `stop_lines` (XcheckStraddleStop S2b; `stop_price_dispute.banner_lines`) is ``{ticker:
    sentence}`` for the names whose stop sits between the two prices during the session. It is
    used only for names that are also usable rows of `bad`, and only non-empty strings. The
    endorsement is withheld for such a name, and that name gets 🔴 Act Today's stop call instead;
    the other names keep it. No usable stop line leaves the text byte-identical."""
    try:
        rows = _usable(bad)
        if not rows:
            return None
        when = when_phrase.strip() if isinstance(when_phrase, str) and when_phrase.strip() \
            else "today"
        label = (primary_label.strip()
                 if isinstance(primary_label, str) and primary_label.strip()
                 else _PRIMARY_FALLBACK)
        prev = sorted(t for t, r in rows.items() if r.get("prev_ok") is False)
        parts = []
        if prev:
            parts.append(
                f"{_join(prev)}'s move {when} is left out of Day Shock and the day change "
                f"shown for {_it(len(prev))} while the two prior closes disagree.")
        lines = {}
        if isinstance(stop_lines, dict):
            for k, v in stop_lines.items():
                t = _tick(k)
                if t in rows and isinstance(v, str) and v.strip() and t not in lines:
                    lines[t] = v.strip()
        if not lines:
            parts.append(
                "For every name above, the stop, value and P&L stand as shown, and so do "
                f"🔴 Act Today's calls on {_it(len(rows))}: stop calls are made on {label}'s live "
                "price and the daily price history behind each stop. This banner clears when the "
                "sources agree.")
            return " ".join(parts)
        rest = sorted(t for t in rows if t not in lines)
        if rest:
            parts.append(
                f"For {_join(rest)}, the stop, value and P&L stand as shown, and so do "
                f"🔴 Act Today's calls on {_it(len(rest))}: stop calls are made on {label}'s live "
                "price and the daily price history behind each stop.")
        disputed = sorted(lines)
        parts.extend(lines[t] for t in disputed)
        parts.append(f"The value and P&L shown for {_join(disputed)} stand. "
                     "This banner clears when the sources agree.")
        return " ".join(parts)
    except Exception:
        return None


def xcheck_analysis_text(bad, held_back=()):
    """The note after 📈 Analysis's price-cross-check banner, or None when no row is usable.

    `held_back` (XcheckBuyHold C1) is the names whose size the page withheld on the dispute
    (their decision carries a ``price_dispute`` hold); only those that are also on the banner
    are named. With none, the text is the one this note always had; with some it first says no
    size is offered for them and keeps "stand as shown" for the rest."""
    try:
        names = sorted(_usable(bad))
        if not names:
            return None
        held = sorted({_tick(t) for t in (held_back or ())} & set(names))
        if not held:
            return (f"This page's calls for {_join(names)} stand as shown. "
                    "This note clears when the sources agree.")
        rest = [n for n in names if n not in held]
        return (f"No size is offered for {_join(held)} while the two sources disagree."
                + (f" This page's calls for {_join(rest)} stand as shown." if rest else "")
                + " This note clears when the sources agree.")
    except Exception:
        return None


def refresh_clears_gap(bundle) -> bool:
    """True only when Business Quality is the missing pillar and Technical is measured: the
    one withheld verdict a re-read of the fundamentals (🔄 Refresh All Data) can clear. A
    valuation-only gap, a technical gap or an unreadable bundle is False. Never raises."""
    try:
        missing = pillar_availability.unmeasured_pillars(bundle)
        return "Business Quality" in missing and "Technical" not in missing
    except Exception:
        return False


_REFRESH = (" 🔄 Refresh All Data in the sidebar re-reads them. This is a data gap, not a "
            "change in the company.")


def fundamentals_gap_text(ticker, *, held, lane, book_known, refresh_clears,
                          watchlist_emailed=None, lane_member=None) -> str:
    """The line under a withheld equity verdict on 📈 Analysis: which 🏠 Grow Today call stands.

    Precedence: a held name (`held is True`, an unpriced holding counts as held) first, then an
    unreadable book (`book_known` anything but True), then `lane` True (Grow Today's list today,
    or an unreleased emailed Grow pick), then `watchlist_emailed` True (the name was emailed as a
    📋 Watchlist buy with a size today and isn't in Grow Today's lane: the Watchlist's call
    stands), then `lane_member` True (C3b-4: 🏠 Home's 📋 Watchlist lane sizes the name today
    without an email: that call stands), then `lane` False (read for today, the name is on
    neither), else unknown. `watchlist_emailed` and `lane_member` are keyword-only and default to
    None, so a call without them reads as before. `refresh_clears` True adds the Refresh sentence (see `refresh_clears_gap`). Never
    raises: a bad ticker reads "this name"."""
    try:
        t = _tick(ticker) or _NAME_FALLBACK
        if held is True:
            body = (f"No add decision on {t} from this page until its fundamentals read again; "
                    f"🏠 Grow Today's call on {t} stands as shown there.")
        elif book_known is not True:
            body = f"No buy or add decision on {t} until its fundamentals and your holdings read again."
        elif lane is True:
            body = ("This page's verdict is withheld; "
                    f"🏠 Grow Today's call on {t} (or today's emailed pick) was made on an "
                    "earlier read and stands as shown there.")
        elif watchlist_emailed is True:
            body = (f"No buy decision on {t} from this page until its fundamentals read again; "
                    f"the 📋 Watchlist's call on {t} (emailed with a size today) stands as shown "
                    "there.")
        elif lane_member is True:
            body = (f"No buy decision on {t} from this page until its fundamentals read again; "
                    f"🏠 Home's 📋 Watchlist lane call on {t} stands as shown there.")
        elif lane is False:
            body = (f"No buy decision on {t} until its fundamentals read again: "
                    f"🏠 Grow Today has no buy call on {t} today.")
        else:
            body = (f"No buy decision on {t} from this page until its fundamentals read again; "
                    f"any 🏠 Grow Today call on {t} stands as shown there.")
        return body + (_REFRESH if refresh_clears is True else "")
    except Exception:
        return "No buy or add decision on this name until its fundamentals read again."

"""Gate module: which Act Today card owns a name that is being sold (sell-cards Batch 3,
docs/plans/sell-cards-batch3.md; bug-register rows DetExitUnderSell, LadderPeakJournal).

One name, one sell card. Owner ruling 2026-11-28 (ruling 7): a deterioration EXIT beats a
composite Sell signal on the same name, and the Sell reason rides on the EXIT card. The
Brief used to build the Sell card first and skip the EXIT card (so Home showed the weaker
card), while the 08:00 email built the EXIT (`headless_alert_engine`). This module is the
ONE order both read:

  stop_breach > deterioration_exit > sell_signal > deterioration_trim

(B1: a "watch the close" stop, which sells nothing today, ranks last instead of first; see
`conditional_exit` and `owner_kind(breach_conditional=)`. Every current caller still uses the
default, where a breach always owns.)

  SELL_SIGNAL_WORDS / is_sell_signal(sig)   the composite-Signal words that make a Sell
                                            card (moved verbatim from `daily_briefing`)
  exit_tier_tickers(deterioration)          upper-cased names whose deterioration tier is EXIT
  owner_kind(breached=, sell_signal=, det_tier=, breach_conditional=False)
                                            the one card kind that owns a name (or None);
                                            a conditional ("watch the close") stop, B1, ranks
                                            below every definite sell: stop_breach (definite)
                                            > exit > sell > trim > stop_breach (conditional)
  sell_rider(sig, score) / rider_text(r)    the Sell reason that rides on an EXIT card
                                            ("The composite signal is also Sell (score 28/100).")
  peak_basis(trades_readable, lots, failed) / peak_caveat(basis, ticker)
                                            LadderPeakJournal: when the deterioration peak fell
                                            back to the last DETERIORATION_PEAK_FALLBACK_BARS
                                            sessions (journal unreadable / no open buy / lots
                                            failed), the card says so. The tier is kept: a weak
                                            input is disclosed, never a reason to hide a
                                            protective call (precedent U-H).

Pure: no streamlit, no I/O, no clock. Inputs are never mutated; nothing here raises. No `$`,
`**` or HTML in any produced text.
"""
from __future__ import annotations

import math

from stock_analyzer.constants import DETERIORATION_PEAK_FALLBACK_BARS
from stock_analyzer.score_text import composite_score_text

# The held-name composite Signals that make a Sell card. "Weak Hold" / "Avoid" are kept
# verbatim from the pre-Batch-3 list (no held label produces them today).
SELL_SIGNAL_WORDS = ("Sell", "Avoid", "Weak Hold")

_EXIT_TIER = "EXIT"
_TRIM_TIER = "TRIM"

# Where the deterioration peak came from (stamped on each held bundle as `peak_basis`).
BASIS_ENTRY = "entry"                       # anchored to a journal buy date: no caveat
BASIS_NO_BUY = "no_journal_buy"             # journal read, no open buy lot for the name
BASIS_UNREADABLE = "journal_unreadable"     # the trade journal could not be read
BASIS_LOTS_FAILED = "lots_failed"           # building the open lots raised
_FALLBACK_BASES = frozenset({BASIS_NO_BUY, BASIS_UNREADABLE, BASIS_LOTS_FAILED})


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def is_sell_signal(sig) -> bool:
    """True when a composite Signal text contains a Sell word (substring, as before)."""
    s = "" if sig is None else str(sig)
    return any(w in s for w in SELL_SIGNAL_WORDS)


def exit_tier_tickers(deterioration) -> frozenset:
    """Upper-cased tickers whose deterioration tier is EXIT. A non-list `deterioration`
    (None, {}) gives the empty set; a non-dict entry is ignored."""
    out: set = set()
    if isinstance(deterioration, (list, tuple)):
        for d in deterioration:
            if isinstance(d, dict) and d.get("tier") == _EXIT_TIER:
                t = _norm(d.get("ticker"))
                if t:
                    out.add(t)
    return frozenset(out)


def owner_kind(*, breached: bool, sell_signal: bool, det_tier,
               breach_conditional: bool = False) -> str | None:
    """The one Act card kind that owns a held name, or None when none of the four applies.

    stop_breach > deterioration_exit > sell_signal > deterioration_trim. `det_tier` is the
    name's deterioration tier ("WATCH" / "TRIM" / "EXIT" / None); WATCH is a Review-lane
    awareness card, never an Act owner.

    `breach_conditional` (B1, `conditional_exit`) says the breach is a "watch the close" stop,
    which sells nothing today: it then loses to every definite sell, so the order is
    stop_breach (definite) > deterioration_exit > sell_signal > deterioration_trim >
    stop_breach (conditional). It only qualifies `breached`: with `breached` False the flag
    is ignored. The default False keeps every caller's behaviour as before."""
    if breached and not breach_conditional:
        return "stop_breach"
    if det_tier == _EXIT_TIER:
        return "deterioration_exit"
    if sell_signal:
        return "sell_signal"
    if det_tier == _TRIM_TIER:
        return "deterioration_trim"
    if breached:
        return "stop_breach"
    return None


# ── the Sell reason that rides on an EXIT card ───────────────────────────────

def sell_rider(sig, score) -> dict | None:
    """{"signal": str, "score": float | None} when `sig` is a Sell signal, else None.
    An unusable score (None / NaN / not a number) is kept as None, never as 0."""
    if not is_sell_signal(sig):
        return None
    sc = None
    try:
        f = float(score)
        if math.isfinite(f):
            sc = f
    except (TypeError, ValueError):
        sc = None
    return {"signal": str(sig).strip(), "score": sc}


def rider_text(rider) -> str:
    """"The composite signal is also Sell (score 28/100)." ("" for a missing rider; the
    score clause is left out when the score is unusable)."""
    if not isinstance(rider, dict) or not rider.get("signal"):
        return ""
    sig = str(rider["signal"])
    sc = rider.get("score")
    if sc is None:
        return f"The composite signal is also {sig}."
    return f"The composite signal is also {sig} (score {composite_score_text(sc)}/100)."


# ── LadderPeakJournal: where the peak came from ──────────────────────────────

def peak_basis(trades_readable, lots, *, failed: bool = False) -> str:
    """The basis of a held name's deterioration peak.

    `trades_readable` False (the strict journal read failed) -> "journal_unreadable" (the
    root cause wins over a downstream failure); `failed` True (building the open lots
    raised) -> "lots_failed"; no lots (a readable journal with no open buy for the name)
    -> "no_journal_buy"; otherwise "entry" (anchored to a buy date)."""
    if not trades_readable:
        return BASIS_UNREADABLE
    if failed:
        return BASIS_LOTS_FAILED
    if not lots:
        return BASIS_NO_BUY
    return BASIS_ENTRY


def peak_caveat(basis, ticker) -> str:
    """One sentence for a card whose peak is on a fallback basis; "" for an entry basis,
    a missing basis (a legacy bundle) or anything unrecognised (never guess a caveat)."""
    if basis not in _FALLBACK_BASES:
        return ""
    t = _norm(ticker) or "the name"
    n = DETERIORATION_PEAK_FALLBACK_BARS
    if basis == BASIS_UNREADABLE:
        why = "The trade journal couldn't be read"
    elif basis == BASIS_LOTS_FAILED:
        why = f"The open lots for {t} couldn't be built from the trade journal"
    else:
        why = f"The trade journal has no open buy for {t}"
    return (f"{why}, so this peak is the highest close of the last {n} sessions, which may be "
            f"from before you bought {t}. Check the drop against your own buy before acting.")

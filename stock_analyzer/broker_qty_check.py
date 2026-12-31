"""Gate module: the Robinhood share count on a sell card, and Robinhood-only positions
(sell-cards Batch 3, docs/plans/sell-cards-batch3.md; bug-register rows
SellSizeJournalShares, BrokerOnlyUnprotected).

A sell card's share count is the JOURNAL's count (the book the stops, ladder and risk-off
checks run on). Robinhood's snapshot updates at a different time (~11:15 / 16:15 ET, up to
`SNAPTRADE_BALANCE_STALE_HOURS` old), so it is NEVER mixed into a size (one freshness per
number): when the two counts differ the card gets one dated "Robinhood showed ..." line
instead. A position Robinhood holds that the journal lacks has no stop, ladder or risk-off
check at all; that is a separate "not protected" line (🏠 Home caption, the protective
email's section), never a card, never a size.

THE ONE SOURCE: `broker_sync.decide_drift_banner`'s verdict. Its `diff` is already
filtered by `_split_awaiting` (a trade logged after the snapshot, or an untimed import
that exactly explains the gap, never makes a line) and already honours
`BROKER_DRIFT_SHARE_TOL`. Nothing is re-diffed here, and never against `port_df`'s
int-truncated "Shares".

  ticker_map(drift_verdict)              None (not checked) | {} (checked, no mismatch) |
                                         {TICKER: {case, rh, book, captured_at, stale}}
  snapshot_label(captured_at)            "Fri Nov 27, 4:15 PM ET" in America/New_York ("" if
                                         it can't be read)
  card_line(entry, ticker, kind, ...)    the card's line, or None
  item_has_size(item)                    does the Act card print a share count of its own?
  review_card_line(item, tmap, ...)      the same line for a Review trim in the Act bucket
  standing_map(verdict, v_epoch, epoch)  ticker_map for a standing page, only while the
                                         verdict was published at the CURRENT journal epoch
  entry_for(tmap, ticker)                one entry by normalised ticker, or None
  standing_line(tmap, ticker, ...)       the same line for a standing surface that prints a
                                         trim / sell size (Signals, Catalyst Watch, Rebalancer,
                                         Home Tune-up, Risk Analysis); None for a None / {} map;
                                         a beta card (dollar-sized) gets the neutral form
  prefill_note(entry, ticker, ...)       the words under a "📒 Log this trim" button; never
                                         changes the prefilled number
  unprotected(tmap) / unprotected_lines  the Robinhood-only positions and their sentences
  no_trade_note(tmap)                    the empty-state line that replaces "you're set"
  no_trade_header(tmap)                  the Act Today header on such a day (amber)
  unchecked_line(tmap, alerts)           the email footer line when the check couldn't run

Cases: "rh_more" / "rh_less" (a quantity mismatch), "rh_none" (the journal holds it, the
snapshot shows none), "rh_only" (the snapshot holds it, the journal has none).

Fail directions: a verdict that is None, "unknown" or "no_holdings" gives None, which is
NOT an all-clear (no "matches" line is ever printed from it); the stale flag is wording
only (the mismatch is shown, dated, "(not re-checked since)"). Pure: no streamlit, no I/O,
no clock. Every function returns its quiet value on malformed input and never raises.
Share counts go through the caller's `fmt` (🙈 Hide values masks them on 🏠 Home). Plain
text: no `$`, `**` or HTML.
"""
from __future__ import annotations

import math

import pandas as pd

from stock_analyzer import conditional_exit
from stock_analyzer.text_fmt import share_word
from stock_analyzer.trim_sizing import fmt_shares

# Act kinds that sell the WHOLE position, and the partial ones. Asserted equal to
# `act_sell_cover`'s membership in a test, so a new Act kind can't drift past this module.
FULL_EXIT_KINDS = frozenset({"stop_breach", "deterioration_exit", "sell_signal_exit"})
PARTIAL_KINDS = frozenset({"deterioration_trim", "risk_off_derisk", "sell_signal"})

CASE_RH_MORE = "rh_more"
CASE_RH_LESS = "rh_less"
CASE_RH_NONE = "rh_none"
CASE_RH_ONLY = "rh_only"

_STALE_NOTE = "(not re-checked since)"


def _num(v) -> float | None:
    try:
        if v is None or isinstance(v, bool):
            return None
        f = float(v)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


# ── the verdict -> a per-ticker map ──────────────────────────────────────────

def _rows(diff, key) -> list:
    """One diff bucket as a list; a missing / non-list bucket reads as no rows."""
    v = diff.get(key)
    return v if isinstance(v, list) else []


def ticker_map(drift_verdict) -> dict | None:
    """The per-ticker mismatch map from a `decide_drift_banner` verdict.

    None = NOT CHECKED: no verdict, a non-dict, state "unknown", state "none" for any
    reason but "clean" (e.g. "no_holdings"), or a verdict whose shape can't be read. {} =
    checked, nothing differs ("clean" / "stale_clean" / "awaiting_sync"). A "drift"
    verdict gives {TICKER: {"case", "rh", "book", "captured_at", "stale"}} from its
    `diff`; a malformed row is skipped."""
    try:
        if not isinstance(drift_verdict, dict):
            return None
        state = drift_verdict.get("state")
        if state == "none":
            return {} if drift_verdict.get("reason") == "clean" else None
        if state in ("stale_clean", "awaiting_sync"):
            # "No mismatch" is only true of the accounts that answered: when a linked
            # account didn't respond (`all_accounts_ok` False) a clean read can't rule out
            # a difference there, so it is NOT checked (never a quiet {}).
            return None if drift_verdict.get("all_accounts_ok") is False else {}
        if state != "drift":
            return None
        diff = drift_verdict.get("diff")
        if not isinstance(diff, dict):
            return None
        captured_at = drift_verdict.get("captured_at")
        stale = bool(drift_verdict.get("is_stale"))
        out: dict = {}

        def _put(t, case, rh, book):
            out[t] = {"case": case, "rh": rh, "book": book,
                      "captured_at": captured_at, "stale": stale}

        for r in _rows(diff, "qty_mismatch"):
            if not isinstance(r, dict):
                continue
            t, rh, book = _norm(r.get("ticker")), _num(r.get("rh_shares")), _num(r.get("app_shares"))
            if not t or rh is None or book is None:
                continue
            if rh <= 0:
                _put(t, CASE_RH_NONE, 0.0, book)
            else:
                _put(t, CASE_RH_MORE if rh > book else CASE_RH_LESS, rh, book)
        for r in _rows(diff, "app_only"):
            if not isinstance(r, dict):
                continue
            t, book = _norm(r.get("ticker")), _num(r.get("shares"))
            if t and book is not None:
                _put(t, CASE_RH_NONE, 0.0, book)
        for r in _rows(diff, "rh_only"):
            if not isinstance(r, dict):
                continue
            t, rh = _norm(r.get("ticker")), _num(r.get("shares"))
            if t and rh is not None:
                _put(t, CASE_RH_ONLY, rh, 0.0)
        return out
    except Exception:
        return None


# ── wording ──────────────────────────────────────────────────────────────────

def snapshot_label(captured_at) -> str:
    """A capture time as an ET wall clock, "Fri Nov 27, 4:15 PM ET" ("" when it can't be
    read). `captured_at` is a timestamptz (UTC from PostgREST); the conversion is done by
    zone, so a DST-change day reads the right hour."""
    try:
        ts = pd.to_datetime(captured_at, utc=True, errors="coerce", format="ISO8601")
        if ts is None or pd.isna(ts):
            return ""
        et = ts.tz_convert("America/New_York")
        hour12 = et.hour % 12 or 12
        ampm = "AM" if et.hour < 12 else "PM"
        return f"{et:%a %b} {et.day}, {hour12}:{et.minute:02d} {ampm} ET"
    except Exception:
        return ""


def _count(n, fmt) -> str:
    """A share count as text through the caller's formatter (the masker on 🏠 Home)."""
    try:
        return str(fmt(n)) if fmt is not None else fmt_shares(n)
    except Exception:
        return fmt_shares(n)


def _shares_word(n, fmt) -> str:
    """"share" / "shares" by the count; always plural when the formatter MASKED the count
    (its text differs from the plain `fmt_shares` text), so a hidden 1 never leaks."""
    if fmt is not None and _count(n, fmt) != fmt_shares(n):
        return "shares"
    return share_word(n)


def _when(entry) -> str:
    label = snapshot_label(entry.get("captured_at"))
    at = f"at {label}" if label else "at the last check"
    return f"{at} {_STALE_NOTE}" if entry.get("stale") else at


def card_line(entry, ticker, kind, *, has_size: bool, fmt=None) -> str | None:
    """The line one Act card carries about Robinhood's count, or None.

    `entry` is one `ticker_map` value; `kind` the card's kind; `has_size` True when the
    card prints a share count of its own. A full-exit kind says the exit is the whole
    position; a partial kind says where its size came from; an unsized card gets the
    neutral form. A Robinhood-only entry, a kind that sells nothing (critical news, risk,
    macro, premortem) and any malformed input give None."""
    try:
        if not isinstance(entry, dict):
            return None
        case = entry.get("case")
        if case not in (CASE_RH_MORE, CASE_RH_LESS, CASE_RH_NONE):
            return None
        rh, book = _num(entry.get("rh")), _num(entry.get("book"))
        if rh is None or book is None:
            return None
        t = _norm(ticker)
        if not t:
            return None
        when = _when(entry)
        rh_txt = _count(rh, fmt)
        book_txt = _count(book, fmt)
        rh_words = ("no shares" if case == CASE_RH_NONE
                    else f"{rh_txt} {_shares_word(rh, fmt)}")
        if kind in FULL_EXIT_KINDS:
            if case == CASE_RH_MORE:
                return (f"Robinhood showed {rh_txt} {_shares_word(rh, fmt)} of {t} {when}; "
                        f"your journal has {book_txt}. The exit is the whole position: "
                        f"sell every share you hold.")
            if case == CASE_RH_LESS:
                return (f"Robinhood showed {rh_txt} {_shares_word(rh, fmt)} of {t} {when}, "
                        f"fewer than your journal's {book_txt}. Sell what you hold; if you "
                        f"already sold some, log it in 📒 Trade Journal.")
            return (f"Robinhood showed no {t} shares {when}. If you already sold, log the "
                    f"sale in 📒 Trade Journal.")
        if kind in PARTIAL_KINDS:
            if not has_size:
                return f"Robinhood showed {rh_words}, your journal {book_txt} ({when})."
            return (f"This size is from your journal's {book_txt} {_shares_word(book, fmt)}; "
                    f"Robinhood showed {rh_words} {when}. Fix the journal "
                    f"(💰 Account → Broker Sync) and the size follows.")
        return None
    except Exception:
        return None


def _positive(v) -> bool:
    n = _num(v)
    return n is not None and n > 0


def item_has_size(item) -> bool:
    """True when an Act card prints a share count of its own (so `card_line` may say
    "this size is from your journal's N shares"): a full-exit card always does (its count
    is the whole position); a `sell_signal` with its own `trim_shares` or a `min_trim`; a `deterioration_trim`
    with its own `trim_shares` or a folded `min_trim`; a `risk_off_derisk` with
    `trim_shares`. Anything else, or a non-dict, is False (the neutral wording)."""
    try:
        if not isinstance(item, dict):
            return False
        # B1: a "watch the close" stop is not a sale today (STOP_WATCH is in no kind set), so
        # it prints no size and `card_line` gives it no line.
        kind = conditional_exit.sale_kind(item)
        if kind in FULL_EXIT_KINDS:
            return True
        mt = item.get("min_trim")
        folded = isinstance(mt, dict) and _positive(mt.get("trim_shares"))
        if kind == "sell_signal":
            # SellSignalEitherOr: a sized trim prints its own count (a conditional-only card
            # carries trim_shares 0, so it prints none)
            return _positive(item.get("trim_shares")) or folded
        if kind == "deterioration_trim":
            return _positive(item.get("trim_shares")) or folded
        if kind == "risk_off_derisk":
            return _positive(item.get("trim_shares"))
        return False
    except Exception:
        return False


# ── a Review trim in the Act bucket (R4 C4) ──────────────────────────────────

# The Review action types that land in the Act Today bucket. Asserted equal to
# `decision_bucket._ACT_REVIEW_TYPES` in a test, so a new Act review type can't skip the line.
REVIEW_TRIM_TYPES = frozenset({"TRIM_TO_TARGET", "TRIM_AND_TIGHTEN", "PROTECTIVE_TRIM"})

# TRIM_TO_TARGET and TRIM_AND_TIGHTEN are sized off the journal's share count (a weight or a
# fraction of the shares), so they take the partial wording of an Act `deterioration_trim`
# ("This size is from your journal's N shares; ..."). Any PARTIAL_KINDS member reads the
# same; one is named so that text stays decided in `card_line`.
_REVIEW_LINE_KIND = "deterioration_trim"

# A PROTECTIVE_TRIM is NOT journal-share-sized: `macro_trim_target.size_trim` sizes it as a
# dollar slice of the book (portfolio value x reduction pp / price), so "this size is from
# your journal's N shares ... the size follows" would be a false cause. It gets a neutral
# dated line that names the ticker (a macro card's title is the event, not the name).
_DOLLAR_SIZED_REVIEW_TYPES = frozenset({"PROTECTIVE_TRIM"})


def _neutral_review_line(entry, subject, fmt) -> str | None:
    """"Robinhood showed 2 shares of AAA, your journal 6 (at Fri Nov 27, 4:15 PM ET)." (or
    "no shares of AAA"); no claim about where the size came from. Same states, count
    formatter and time text as `card_line`; None for a Robinhood-only or malformed entry."""
    if not isinstance(entry, dict):
        return None
    case = entry.get("case")
    if case not in (CASE_RH_MORE, CASE_RH_LESS, CASE_RH_NONE):
        return None
    rh, book = _num(entry.get("rh")), _num(entry.get("book"))
    if rh is None or book is None:
        return None
    rh_words = ("no shares" if case == CASE_RH_NONE
                else f"{_count(rh, fmt)} {_shares_word(rh, fmt)}")
    return (f"Robinhood showed {rh_words} of {subject}, your journal "
            f"{_count(book, fmt)} ({_when(entry)}).")


def review_card_line(item, tmap, *, fmt=None) -> str | None:
    """The line a Review trim card in the Act bucket carries about Robinhood's count, or None.

    `item` is a Review item (`_source` "review"): the subject is `action.trim_ticker` when
    present (a PROTECTIVE_TRIM carries `ticker` None), else `ticker`. TRIM_TO_TARGET and
    TRIM_AND_TIGHTEN are journal-sized: sized (`action.trim_shares` at least 1) picks "This
    size is from your journal's N shares ..." over `card_line`'s neutral form. A
    PROTECTIVE_TRIM is dollar-sized, so it gets the neutral line naming the ticker whatever
    its `trim_shares`. WATCH, TIGHTEN_ONLY and any type outside `REVIEW_TRIM_TYPES` give
    None, as does a `tmap` that is None or {} (not checked / no mismatch: the Act card is the
    same), a subject with no entry, and any malformed input. The time text is `card_line`'s."""
    try:
        if not isinstance(item, dict) or not isinstance(tmap, dict) or not tmap:
            return None
        action = item.get("action")
        if not isinstance(action, dict) or action.get("type") not in REVIEW_TRIM_TYPES:
            return None
        subject = _norm(action.get("trim_ticker") or item.get("ticker"))
        if not subject:
            return None
        if action.get("type") in _DOLLAR_SIZED_REVIEW_TYPES:
            return _neutral_review_line(tmap.get(subject), subject, fmt)
        n = _num(action.get("trim_shares"))
        return card_line(tmap.get(subject), subject, _REVIEW_LINE_KIND,
                         has_size=n is not None and n >= 1, fmt=fmt)
    except Exception:
        return None


# ── standing surfaces (R7 C5, BrokerLineStandingSurfaces) ────────────────────

# A standing card whose size is a DOLLAR slice of the book, not the name's journal shares: the beta
# trim (`beta_trim_size.size` -> `beta_repair.dollars_to_target_trim`, a dollar amount of the whole
# book / price), so "this size is from your journal's N shares ... the size follows" would be a
# false cause. Same reason as `_DOLLAR_SIZED_REVIEW_TYPES`. "beta" is the card's `type` on both the
# Home Tune-up card (`daily_briefing._portfolio_tuneup`) and the Risk Analysis rec
# (`risk_advisor`'s beta rec); a single-name card (`single_name_concentration`) is journal-sized.
_DOLLAR_SIZED_STANDING_TYPES = frozenset({"beta"})


def standing_map(verdict, verdict_epoch, epoch) -> dict | None:
    """The per-ticker map for a standing page (not 🏠 Home, which republishes every run).

    `verdict` is the `_broker_drift_cache` Home published; `verdict_epoch` the `_coord_epoch` it
    was published at; `epoch` the current one. The verdict's `book` counts are the journal at
    that build, so after a trade or import (the epoch moved) they describe a journal that no
    longer exists: None (not checked: no line), never the old counts. Both epochs must be ints
    (not bool) and equal; anything else is None. Never raises."""
    try:
        for e in (verdict_epoch, epoch):
            if isinstance(e, bool) or not isinstance(e, int):
                return None
        if verdict_epoch != epoch:
            return None
        return ticker_map(verdict)
    except Exception:
        return None


def entry_for(tmap, ticker) -> dict | None:
    """One `ticker_map` entry by ticker, normalised like the map's keys (strip, upper-case);
    None for a None / {} map, a blank ticker or no entry. Never raises."""
    try:
        if not isinstance(tmap, dict) or not tmap:
            return None
        t = _norm(ticker)
        e = tmap.get(t) if t else None
        return e if isinstance(e, dict) else None
    except Exception:
        return None


def standing_line(tmap, ticker, *, trim_shares=None, dollar_sized=False, card_type=None,
                  has_size=None, fmt=None) -> str | None:
    """The dated "Robinhood showed ..." line for a standing surface that prints a trim / sell
    size (📡 Signals, 🔔 Catalyst Watch, the Rebalancer, the Home Tune-up, Risk Analysis), or
    None. Same wording as a Review trim in the Act bucket (`review_card_line`).

    `trim_shares` is the size the surface prints (journal shares); a finite number of at least
    1 picks "This size is from your journal's N shares ...", anything else the neutral form.
    `has_size` (True / False) overrides that derivation for a card that prints a size but carries
    no separate count; None derives it from `trim_shares`. `dollar_sized` True, or a `card_type`
    in `_DOLLAR_SIZED_STANDING_TYPES` (the beta card), always takes the neutral form, which makes
    no claim about where the size came from. None when `tmap` is not a non-empty dict (not
    checked / no mismatch: no line, never an all-clear), when the ticker has no entry, for a
    Robinhood-only entry, and for any malformed input."""
    try:
        if not isinstance(tmap, dict) or not tmap:
            return None
        t = _norm(ticker)
        if not t:
            return None
        entry = tmap.get(t)
        if entry is None:
            return None
        if dollar_sized or card_type in _DOLLAR_SIZED_STANDING_TYPES:
            return _neutral_review_line(entry, t, fmt)
        if has_size is None:
            n = _num(trim_shares)
            has_size = n is not None and n >= 1
        return card_line(entry, t, _REVIEW_LINE_KIND, has_size=bool(has_size), fmt=fmt)
    except Exception:
        return None


def prefill_note(entry, ticker, trim_shares, fmt=None) -> str | None:
    """The words under a "📒 Log this trim" button when Robinhood's last count differs from
    the journal's, or None. It NEVER changes the prefilled number (blank beats a forced
    guess): it only says what the owner may need to log instead. `entry` is one `ticker_map`
    value. "rh_none" (the snapshot showed none) warns that the whole position may already be
    gone; "rh_less" says to log what was actually sold; "rh_more", "rh_only" and any
    malformed input give None. `trim_shares` is accepted for the call site's symmetry with
    `standing_line` and does not change the text."""
    try:
        if not isinstance(entry, dict):
            return None
        case = entry.get("case")
        if case not in (CASE_RH_NONE, CASE_RH_LESS):
            return None
        rh, book = _num(entry.get("rh")), _num(entry.get("book"))
        if rh is None or book is None:
            return None
        t = _norm(ticker)
        if not t:
            return None
        when = _when(entry)
        book_txt = _count(book, fmt)
        if case == CASE_RH_NONE:
            return (f"Robinhood showed no {t} shares {when}. If you already sold the whole "
                    f"position, log all {book_txt} {_shares_word(book, fmt)} from your "
                    f"journal, not just this trim.")
        return (f"Robinhood showed {_count(rh, fmt)} {_shares_word(rh, fmt)} {when}, fewer "
                f"than your journal's {book_txt}; log what you actually sold.")
    except Exception:
        return None


# ── Robinhood-only positions (no stop, ladder or risk-off check runs on them) ─

def unprotected(tmap) -> list[dict]:
    """The Robinhood-only entries with a readable count, sorted by ticker:
    [{"ticker", "rh", "captured_at", "stale"}]. [] for a None / {} map. Parallel (same
    order and length) to `unprotected_lines`."""
    out: list[dict] = []
    if not isinstance(tmap, dict):
        return out
    for t in sorted(tmap):
        e = tmap[t]
        if isinstance(e, dict) and e.get("case") == CASE_RH_ONLY and _num(e.get("rh")) is not None:
            out.append({"ticker": t, "rh": e.get("rh"),
                        "captured_at": e.get("captured_at"), "stale": bool(e.get("stale"))})
    return out


def unprotected_lines(tmap, fmt=None) -> list[str]:
    """One sentence per Robinhood-only position, in `unprotected` order.
    WatchlistHeldSetIgnoresBroker A1: the name is held for new buys (broker_held), so the line
    says it gets no buy or add call."""
    lines: list[str] = []
    for u in unprotected(tmap):
        rh = _num(u.get("rh"))
        if rh is None:
            continue
        lines.append(
            f"⚠️ Not protected: Robinhood showed {_count(rh, fmt)} {_shares_word(rh, fmt)} of "
            f"{u['ticker']} {_when(u)} that your journal doesn't have, so no stop, "
            f"deterioration or risk-off check runs on those shares, and {u['ticker']} gets no "
            f"buy or add call. Log the buy in 📒 Trade Journal.")
    return lines


def no_trade_note(tmap) -> str | None:
    """The 🏠 Home line that replaces the green "Nothing to act on" box on a day with no
    trade call but Robinhood-only positions: "No trade calls today, but N Robinhood
    position(s) aren't protected (see above)." None when there are none (or the check
    couldn't run). The Act count is unchanged; this only words the empty state."""
    n = len(unprotected(tmap))
    if n == 0:
        return None
    noun = "position isn't" if n == 1 else "positions aren't"
    return f"No trade calls today, but {n} Robinhood {noun} protected (see above)."


def no_trade_header(tmap) -> str | None:
    """The 🏠 Home Act Today header for a day with no Act item but Robinhood-only
    positions: "⚠️ Act Today — Robinhood position(s) not protected". None when there are
    none (or the check couldn't run). Same condition as `no_trade_note`; the caller picks
    it only when nothing outranks it (offline, an Act item, the risk-off-unchecked
    header). The Act count is unchanged."""
    n = len(unprotected(tmap))
    if n == 0:
        return None
    return ("⚠️ Act Today — Robinhood position not protected" if n == 1
            else "⚠️ Act Today — Robinhood positions not protected")


def unchecked_line(tmap, alerts) -> str | None:
    """The email footer line for a check that couldn't run: only when `tmap` is None AND
    the email carries a share-sized alert (a positive `shares`); otherwise None."""
    if tmap is not None:
        return None
    try:
        for a in (alerts or []):
            n = _num(a.get("shares")) if isinstance(a, dict) else None
            if n is not None and n > 0:
                return ("Robinhood's share count couldn't be checked this morning; counts "
                        "above are from your journal.")
    except Exception:
        return None
    return None

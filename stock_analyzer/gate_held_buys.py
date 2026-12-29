"""
Which BUYs were of a name the app was holding back under a gate.

A buy of a name that Grow Today / the Watchlist had shown but held (the S&P 500
trend hold, a macro hold, the bear-day hold, the sector / beta / news / R:R /
cooldown / correlation / size gates) has no `recommendations` row: a held name
never becomes a buy call. Every reader that asks "did the owner act on an app
call?" therefore reads such a buy as the owner's own idea. This module answers
the other question: "had the app held this name back in the days before the
buy?", from the `gate_suppressions` ledger (docs/plans/trend-held-buys.md).

Pure logic: no Streamlit, no DB, no clock. The caller supplies the ledger
(`db.load_gate_suppressions()`: a list of row dicts, or None when it couldn't
be read; a DataFrame of the same rows is accepted too) and the journal.

Contracts (the three-state cache rule):
  - ledger None / unreadable / missing a required column -> `prepare_holds`
    returns None, `holds_for` returns None ("couldn't check"), never [].
  - ledger readable and empty, or with no qualifying row -> `{}`; `holds_for`
    then returns [] ("checked, none").

A row counts only when it is a HELD CALL (`HELD_CALL_GATES`, per lane) and its
`counterfactual` is a real affirmative (the binding hold: the sole-hold rule logs
the first binding gate, so a non-binding row is context, not a hold). A Grow Today
new-pick row from G-07 / G-16 fires before the composite gate, so it is only a
would-be pick when `composite_score >= COMPOSITE_BUY`.

A Watchlist-lane row (lane "downgrade") also exists for names already held in the
portfolio (the ledger keeps them on purpose), where it says nothing about a NEW
buy. It counts only when the journal shows no shares at the start of the row's ET
day; an unknowable position is not counted. An add-lane row ("add_winner") is the
reverse: it counts only when the journal shows shares at the start of its ET day,
because a row for a name flat at day start can only have been written after a
same-day buy (the first Home build after a logged buy). The post-add cooldown (G-24)
is never a hold (`OWNER_CAUSED_GATES`): the owner's own buy sets it off.

Matching is date-level, in ET: the trade's ET day (`trade_day.et_day`) against the
row's `rec_date`; intraday times are never compared.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import date
from numbers import Real as _Real

import pandas as pd

from stock_analyzer import gate_registry
from stock_analyzer.constants import COMPOSITE_BUY
from stock_analyzer.entry_call_action import (
    ENTRY_CALL_REC_TYPES, REASON_GROW_UNREAD_OR_UNCHECKED, _call_date, _norm_text, _truthy_flag,
    not_entry_call_reason)
from stock_analyzer.trade_day import et_day


# ── Gate classification ─────────────────────────────────────────────────────
# Every `gate_registry.GATE_IDS` key is in exactly one of the five sets below
# (tests/test_gate_held_buys.py fails on an unclassified new id).

# Lane -> the gate ids whose binding row there means "the app held this name back".
# Lane strings are the ones gate_ledger.py writes.
HELD_CALL_GATES: dict[str, frozenset] = {
    # Grow Today, new-pick lane.
    "new_pick": frozenset({"G-37g", "G-07", "G-16", "G-30", "G-06g", "G-39g", "G-42g"}),
    # Grow Today, add-to-winner lane.
    "add_winner": frozenset({"G-37g", "G-25", "G-26", "G-30", "G-06g",
                             "G-31", "G-04", "G-16", "G-39g"}),
    # Watchlist: ENTER_NOW held (ENTRY_HELD) or downgraded to NEAR_ENTRY.
    "downgrade": frozenset({"G-37", "G-28", "G-29", "G-05", "G-06", "G-13", "G-39", "G-40",
                            "G-42"}),
}
HELD_CALL_IDS: frozenset = frozenset().union(*HELD_CALL_GATES.values())

# A rule the OWNER'S OWN BUY set off, not the app judging the name: the post-add
# cooldown (G-24) fires on a lot bought today, so the first Home rebuild after a logged
# buy writes an add_winner-lane G-24 row for the name just bought. Counting it would
# tag that buy as "held back". Never a hold, on any lane.
OWNER_CAUSED_GATES: frozenset = frozenset({"G-24"})

# The engine had a REDUCE view of the name (risk TRIM, drift-overweight, stop
# breach, early deterioration): a buy of it is a different question (register row
# OwnBuyEngineViewUncaptured), never tagged "held back".
SELL_SIDE_CONFLICT_GATES: frozenset = frozenset({"G-01", "G-02", "G-09", "G-18", "G-20"})

# Not about one ticker (the bear-day synthetic row).
NO_TICKER_GATES: frozenset = frozenset({"G-23"})

# A measure-only SHADOW count (EtfBuyBarSplit C4: G-41, ledger lane "shadow"): a fund the
# up-day rule alone held on a flat session. Never a held call, never a "held back" tag.
SHADOW_GATES: frozenset = gate_registry.SHADOW_GATE_IDS

# The S&P 500 trend hold, on both surfaces (Watchlist G-37, Grow Today G-37g): the one
# gate 📜 Recommendations History explains when a month has no buy call.
TREND_HOLD_GATES: frozenset = frozenset({"G-37", "G-37g"})

# Lanes the matcher may read; the Watchlist one carries the held-name rule (a row
# counts only for a name NOT held at the start of its day), the add one the reverse
# (the add lane exists only for a name already held, so a row for a name that was flat
# at the start of its day can only come from a same-day buy).
WATCHLIST_LANE = "downgrade"
ADD_LANE = "add_winner"

# G-07 / G-16 new-pick rows fire before the composite gate: a would-be pick only
# when the composite cleared the Buy bar.
_COMPOSITE_FILTERED = ("G-07", "G-16")

# Float-noise guard for "no shares" (same idiom as capital_vs_margin / account_snapshot_repair);
# not a policy threshold.
_FLAT_EPS = 1e-6

# Wording (docs/plans/trend-held-buys.md section 5): gate -> plain phrase, lane -> surface.
GATE_PHRASES: dict[str, str] = {
    "G-37": "the S&P 500 trend hold",
    "G-37g": "the S&P 500 trend hold",
    "G-28": "an imminent macro event",
    "G-07": "an imminent macro event",
    "G-29": "the bear-day hold",
    "G-16": "the sector cap",
    "G-05": "the sector cap",
    "G-06": "the portfolio-beta hold",
    "G-06g": "the portfolio-beta hold",
    "G-30": "the negative-news skip",
    "G-13": "the R:R check",
    "G-25": "the correlation check",
    "G-26": "the correlation check",
    "G-31": "the position-size cap",
    "G-04": "the position-size cap",
    "G-39": "the correlated-group cap",
    "G-39g": "the correlated-group cap",
    "G-40": "the price-stretch hold",
    "G-42": "the own-chart hold",
    "G-42g": "the own-chart hold",
}
LANE_SURFACES: dict[str, str] = {
    "new_pick": "Grow Today",
    "add_winner": "Grow Today",
    "downgrade": "Watchlist",
}


def gate_phrase(gate_id) -> str | None:
    """Plain-text phrase for a held-call gate id, or None when it has none."""
    return GATE_PHRASES.get(str(gate_id).strip()) if gate_id is not None else None


def lane_surface(lane) -> str | None:
    """"Grow Today" / "Watchlist" for a held-call lane, or None."""
    return LANE_SURFACES.get(str(lane).strip().lower()) if lane is not None else None


# ── Ledger readers ──────────────────────────────────────────────────────────

_REQUIRED_LEDGER_COLS = ("ticker", "gate_id", "rec_date", "lane", "counterfactual")


def _ledger_rows(suppressions) -> "list | None":
    """The ledger as a list of row mappings, or None when it can't be read: None,
    a non-row container, a non-empty frame missing a required column, or a row
    list with a non-mapping row or a row missing a required key. An empty frame
    / list is a genuinely empty ledger ([])."""
    if suppressions is None:
        return None
    if isinstance(suppressions, pd.DataFrame):
        if len(suppressions) == 0:
            return []
        if any(c not in suppressions.columns for c in _REQUIRED_LEDGER_COLS):
            return None
        return suppressions.to_dict("records")
    if isinstance(suppressions, (str, bytes, Mapping)):
        return None
    try:
        rows = list(suppressions)
    except TypeError:
        return None
    for r in rows:
        if not isinstance(r, Mapping):
            return None
        if any(c not in r for c in _REQUIRED_LEDGER_COLS):
            return None
    return rows


def _composite_clears_bar(v) -> bool:
    """A real, finite number >= COMPOSITE_BUY. None / NaN / inf / bool / text
    ("70") do not."""
    if isinstance(v, bool) or not isinstance(v, _Real):
        return False
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(x) and x >= COMPOSITE_BUY


def _gate_id_text(v) -> str:
    """A gate id as stripped text (case kept: "G-37g"); None / NaN -> ""."""
    if v is None:
        return ""
    if isinstance(v, float) and v != v:
        return ""
    return str(v).strip()


def prepare_holds(suppressions) -> "dict | None":
    """{TICKER: [hold row, ...]} of the ledger rows that mean "the app held this
    name back", built once for a batch. Each hold row is
    {"gate_id", "lane", "rec_date" (date), "source", "composite_score"}, sorted by
    rec_date then gate id.

    None when the ledger can't be read (see the module note): the caller could not
    check. `{}` when it is readable but empty or holds no qualifying row. Only rows
    with a truthy `counterfactual`, a gate in `HELD_CALL_GATES[lane]`, a ticker and
    a readable `rec_date` count; a G-07 / G-16 new-pick row also needs
    `composite_score >= COMPOSITE_BUY`.
    """
    rows = _ledger_rows(suppressions)
    if rows is None:
        return None
    out: dict[str, list] = {}
    for r in rows:
        if not _truthy_flag(r.get("counterfactual")):
            continue
        gid = _gate_id_text(r.get("gate_id"))
        lane = _norm_text(r.get("lane")).lower()
        if gid not in HELD_CALL_GATES.get(lane, ()):
            continue
        if lane == "new_pick" and gid in _COMPOSITE_FILTERED \
                and not _composite_clears_bar(r.get("composite_score")):
            continue
        tk = _norm_text(r.get("ticker"))
        d = _call_date(r.get("rec_date"))
        if not tk or d is None:
            continue
        out.setdefault(tk, []).append({
            "gate_id": gid,
            "lane": lane,
            "rec_date": d,
            "source": _norm_text(r.get("source")).lower() or None,
            "composite_score": r.get("composite_score"),
        })
    for lst in out.values():
        lst.sort(key=lambda h: (h["rec_date"], h["gate_id"]))
    return out


def coverage_start(suppressions) -> "date | None":
    """Earliest `rec_date` anywhere in the ledger (the date from which a missing hold
    row means "not held" rather than "not recorded"), or None when the ledger
    can't be read, is empty or has no readable date."""
    rows = _ledger_rows(suppressions)
    if not rows:
        return None
    ds = [d for d in (_call_date(r.get("rec_date")) for r in rows) if d is not None]
    return min(ds) if ds else None


# ── Position at the start of a day (journal) ────────────────────────────────

_TRADE_COLS = ("ticker", "action", "shares", "traded_at")


def _split_row_replays(r) -> bool:
    """Whether `db.recalculate_from_trades` applies this SPLIT row: it reads
    `float(x or 0)` for shares and price and skips the row on a TypeError / ValueError or when
    either is <= 0. A row with no `price` key is judged on its shares alone."""
    try:
        sh = float(r.get("shares") or 0)
        px = float(r.get("price") or 0) if "price" in r else 1.0
    except (TypeError, ValueError):
        return False
    return not (sh <= 0 or px <= 0)


def position_at_day_start(trades, ticker, day) -> "float | None":
    """Net shares of `ticker` held when ET day `day` began, replayed over the trades whose
    ET date (`trade_day.et_day`) is before `day`: BUY adds, SELL subtracts, and a SPLIT row
    SETS the net to its shares (a journal SPLIT row stores the post-split TOTAL, as
    `db.recalculate_from_trades` reads it; M3a, HeldBuySplitPosition: it used to be ignored,
    so a 10-share position that split 10:1 then sold 50 read -40, and a split name read as
    flat or held on the wrong side). The rows replay in the db's order: parsed `traded_at`
    (UTC, unreadable last), then `id` (a row with no id keeps its place). A SPLIT row the
    replay skips is skipped here too (`float(x or 0)` semantics: shares or price unreadable or
    <= 0; a row with no `price` key is judged on its shares only), whatever its date. Any
    other action is ignored. None when it can't be known: no journal, a non-empty frame
    without ticker / action / shares / traded_at, an unreadable `day`, or a BUY / SELL of this
    ticker with an unreadable date or share count, or a replayable SPLIT with an unreadable
    date. An empty journal is 0.0.
    """
    if trades is None:
        return None
    d0 = et_day(day)
    tk = _norm_text(ticker)
    if d0 is None or not tk:
        return None
    if isinstance(trades, pd.DataFrame):
        if len(trades) == 0:
            return 0.0
        if any(c not in trades.columns for c in _TRADE_COLS):
            return None
        mask = trades["ticker"].map(_norm_text) == tk
        rows = trades.loc[mask].to_dict("records")
    else:
        if isinstance(trades, (str, bytes, Mapping)):
            return None
        try:
            rows = [r for r in trades if isinstance(r, Mapping)
                    and _norm_text(r.get("ticker")) == tk]
        except TypeError:
            return None
    entries = []
    for seq, r in enumerate(rows):
        act = _norm_text(r.get("action"))
        if act not in ("BUY", "SELL", "SPLIT"):
            continue
        if act == "SPLIT" and not _split_row_replays(r):
            continue                  # `db.recalculate_from_trades` skips it
        d = et_day(r.get("traded_at"))
        try:
            sh = float(r.get("shares"))
        except (TypeError, ValueError):
            return None
        if d is None or sh != sh:
            return None
        if d >= d0:
            continue
        ts = pd.to_datetime(r.get("traded_at"), errors="coerce", utc=True, format="ISO8601")
        try:
            rid = float(r.get("id"))
        except (TypeError, ValueError):
            rid = math.inf
        if rid != rid:
            rid = math.inf
        entries.append((bool(pd.isna(ts)), 0 if pd.isna(ts) else ts.value, rid, seq, act, sh))
    net = 0.0
    for _nat, _ts, _rid, _seq, act, sh in sorted(entries, key=lambda e: e[:4]):
        if act == "SPLIT":
            net = sh
        else:
            net += sh if act == "BUY" else -sh
    return net


# ── The match ────────────────────────────────────────────────────────────────

def counts_given_position(lane, ticker, rec_date, trades) -> bool:
    """Whether a hold row of `lane` counts, given the journal: a Watchlist-lane row
    only for a name flat at the start of its day, an add-lane row only for a name held
    at the start of its day; any other lane always. An unknowable position (no
    journal, an unreadable one) is not counted."""
    if lane == WATCHLIST_LANE:
        pos = position_at_day_start(trades, ticker, rec_date)
        return pos is not None and pos <= _FLAT_EPS
    if lane == ADD_LANE:
        pos = position_at_day_start(trades, ticker, rec_date)
        return pos is not None and pos > _FLAT_EPS
    return True


def holds_for(prepared, ticker, trade_day, window_start, trades=None) -> "list | None":
    """The hold rows of `ticker` dated in [window_start, trade_day] (ET days).

    None when `prepared` is None (the ledger couldn't be read: not checked).
    [] when checked and none qualify. Otherwise the rows from `prepare_holds`,
    oldest first. A Watchlist-lane row counts only when `trades` shows no shares of
    the ticker at the start of that row's day (`position_at_day_start`), an add-lane
    row only when it shows shares (`counts_given_position`); an unknowable position is
    not counted. A `rec_date` after `trade_day` never matches.
    """
    if prepared is None:
        return None
    d1 = et_day(trade_day)
    d0 = et_day(window_start)
    tk = _norm_text(ticker)
    if d1 is None or d0 is None:
        return None
    out: list = []
    for h in prepared.get(tk, ()):
        if not (d0 <= h["rec_date"] <= d1):
            continue
        if not counts_given_position(h["lane"], tk, h["rec_date"], trades):
            continue
        out.append(h)
    return out


def held_by_ids(rows) -> "list | None":
    """Sorted distinct gate ids of `holds_for` rows; None stays None (couldn't check)."""
    if rows is None:
        return None
    return sorted({h["gate_id"] for h in rows})


# On an exact tie (same date, source and lane group) a surface names the hold by this
# order: the S&P 500 trend hold first (the gate the app explains elsewhere), then the
# rest: macro, bear-day, beta, news, sector cap, R:R, correlation, size. An id not
# listed sorts last. Not gate-id string order.
_PICK_ORDER: tuple = tuple(sorted(TREND_HOLD_GATES)) + (
    "G-28", "G-07", "G-29", "G-06", "G-06g", "G-30", "G-16", "G-05", "G-39", "G-39g",
    "G-13", "G-40", "G-42", "G-42g", "G-25", "G-26", "G-31", "G-04")


def _pick_rank(gate_id) -> int:
    """Higher = named first on a tie (a trend-hold gate highest)."""
    try:
        return len(_PICK_ORDER) - _PICK_ORDER.index(gate_id)
    except ValueError:
        return 0


def pick_hold(rows) -> "dict | None":
    """The one hold row a surface names a buy by: the latest `rec_date`, then an
    app-source row, then a Grow Today lane (new_pick / add_winner) before the Watchlist
    one, then `_PICK_ORDER` (the trend hold first). None for no rows (or None)."""
    if not rows:
        return None
    return max(rows, key=lambda h: (h["rec_date"], h.get("source") == "app",
                                    h["lane"] != WATCHLIST_LANE,
                                    _pick_rank(h["gate_id"])))


def holds_on_day(prepared, day, trades=None) -> "dict | None":
    """{TICKER: [hold rows dated exactly `day`]} for every name the app held back
    that ET day (the Watchlist-lane held-name rule applied via `trades`). None when
    `prepared` is None (the ledger couldn't be read) or `day` is unreadable; {} when
    checked and none."""
    if prepared is None or et_day(day) is None:
        return None
    out: dict = {}
    for tk in prepared:
        rows = holds_for(prepared, tk, day, day, trades)
        if rows:
            out[tk] = rows
    return out


# Log Trade (D9): a caption only, never a change to the "Did you follow the signal?"
# input's default or options.
LOG_TRADE_HELD_CAPTION = "\U0001F4C9 The app held {t} back today ({gate}) \u2014 it was not a buy call."


def buy_call_tickers(recs_df) -> "set | None":
    """{TICKER} of the names with an entry call (`ENTRY_CALL_REC_TYPES`) in a
    `recommendations` frame (the caller passes one day's rows), or None when the frame
    is None / has no ticker or rec_type column (couldn't check). A Watchlist
    `enter_now` row that `entry_call_action.not_entry_call_reason` rules out (already held,
    the lane's own non-buy call, or a Grow Today hold) isn't one. A row captured with no
    decision (Grow abstained / unread / unchecked) still counts as a call here: this is a
    claim site ("it was not a buy call"), so it never claims what the capture could not
    decide. An empty frame is `set()` (checked, none).

    Used by the surfaces that say "it was not a buy call" about a bought, held-back
    name: a call the same day wins (D4, "any call wins")."""
    if recs_df is None or not isinstance(recs_df, pd.DataFrame):
        return None
    if len(recs_df) == 0:
        return set()
    if "ticker" not in recs_df.columns or "rec_type" not in recs_df.columns:
        return None
    out: set = set()
    for r in recs_df.to_dict("records"):
        rt = _norm_text(r.get("rec_type")).lower()
        if rt not in ENTRY_CALL_REC_TYPES:
            continue
        if rt == "enter_now":
            why = not_entry_call_reason(r)
            if why is not None and why != REASON_GROW_UNREAD_OR_UNCHECKED:
                continue
        tk = _norm_text(r.get("ticker"))
        if tk:
            out.add(tk)
    return out


def log_trade_caption(suppressions, ticker, day, trades=None,
                      call_tickers=None) -> "str | None":
    """The caption for a BUY of `ticker` logged on ET day `day`, or None: the app held
    the name back that day (a qualifying ledger row, `holds_for`). None as well when
    the ledger couldn't be read (never a guess), the name wasn't held, or the name has
    an entry call that day (`call_tickers`, from `buy_call_tickers`; None = not
    supplied / couldn't be read, which adds no skip)."""
    if call_tickers and _norm_text(ticker) in call_tickers:
        return None
    rows = holds_for(prepare_holds(suppressions), ticker, day, day, trades)
    if not rows:
        return None
    h = pick_hold(rows)
    return LOG_TRADE_HELD_CAPTION.format(
        t=_norm_text(ticker), gate=gate_phrase(h["gate_id"]) or f"gate {h['gate_id']}")

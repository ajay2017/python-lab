"""
Trades made WITHOUT an app signal -- the weekly debrief's missing bullet type
(DebriefEnterNow cause 3, docs/plans/r7-failed-reads.md C6).

The debrief narrates every entry call (acted / not acted) and every protective
signal, but a trade the owner made with nothing behind it was never named. Two
facts, both stated only as far as the data shows:

  * a BUY is prompted if any entry call (`new_pick` / `add_winner` / `enter_now`) or
    `diversify_add` card on that name is dated on or before it, back to the recs
    load start (`debrief_entry_calls.recs_load_start(week_start, n)`): the entry
    block already narrates a call the owner bought late as "not acted on". A
    `diversify_add` card names every `candidates` ticker, not just its first. With
    no readable `week_start` the card falls back to the acted window
    (`entry_call_action.window_end`: the card day plus
    `constants.ENTRY_CALL_ACTION_WINDOW_TRADING_DAYS` NYSE sessions). So a Friday
    call bought on Monday is NOT unprompted;
  * a SELL is prompted if a sell call on that name is within the
    `constants.EXIT_SIGNAL_ACT_WINDOW_DAYS` calendar days up to and including the
    sell date: an `exit_signals` row (any tier, WATCH included) or a
    `rec_events` sell ask (`rebal_trim`, `beta_trim`, `single_name_concentration`,
    `sector_concentration` -- a sector card names every `candidates` ticker --
    and `conc_trim`, Act Today's trim above the single-name trigger, which it inherits
    from `self_track_record._SELL_EVENT_TYPES`).

It does NOT agree with `self_track_record.classify_sells` on purpose: that matcher
uses SELF_TRACK_SELL_SIGNAL_WINDOW_DAYS (5) and ignores WATCH; this one uses a 7-day
window and counts WATCH, and counts the two concentration cards too. Every
difference leans toward saying nothing.

Never bulleted: a trade the owner tagged as prompted -- `trigger_type` anything but
MANUAL / blank (STOP_HIT, REBAL_TRIM, TAX_HARVEST, RECOMMENDATION ...), or
`followed_signal` reading yes (`followed_signal.normalise`). The app does not log
stop breaches, so the SELL wording says so.

Dates are ET trading dates of the re-anchored `traded_at`
(`trade_time.normalize_traded_at` + `et_trade_date`), the same reading the acted
rule uses, so a 20:00 ET fill is its ET day, not the next UTC day.

NEVER A GUESS. A bullet is a claim of absence, so it is made only when the input
that would show the opposite was read:
  * `entry_calls_window` None / unreadable -> no BUY is judged (`buys_checked`
    False); a name with an undated call is not claimed either.
  * `rec_events` None / unreadable -> neither side is judged (`events_unavailable`):
    one "couldn't check" line per side that had a trade.
  * `exit_signals_df` None -> sells are not judged (`sells_checked` False);
    `exit_unavailable` (the read failed) or a frame missing ticker / signal_date
    reads as "couldn't check sells", never as "none".
  * a SELL whose signal window starts before `exit_covered_from` (the earliest
    signal date the loaded frame is known to reach) is listed in
    `sells_unchecked`; one with an unreadable signal / card date in `sells_unreadable`.

The suffix "the app's last call on it this week was a buy" is attached only when
every input was read AND the name's latest in-week entry call is strictly after its
latest in-week exit signal and sell card (a same-day or later sell signal would make
it false: same-day rows can't be ordered);
on a BUY the call is necessarily after the buy. No row or line says "against".

HELD BUYS (docs/plans/trend-held-buys.md, C3). A BUY with no entry call or add card
behind it, of a name the app was holding back under a gate in the same window
(`gate_held_buys.holds_for`, back to `recs_load_start(week_start, n)`; the buy day
itself when there is no readable week start), is not "unprompted": a held name never
became a buy call. It leaves HEADER and is named under HELD_HEADER, even when the
owner tagged it as following a signal (D7: the app held it, so the tag cannot be
right). A call on the name still wins (it is prompted). The ledger
(`suppressions`) unreadable -> buys are kept as unprompted and one "couldn't check"
line is added; the Watchlist-lane held-name rule needs the whole journal
(`trades_all`), and with none a Watchlist row is not counted.

Pure / no Streamlit / no DB / no clock. No policy value is defined here: both
windows are imported.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date, timedelta

import pandas as pd

from stock_analyzer import entry_call_action as eca
from stock_analyzer import followed_signal
from stock_analyzer import gate_held_buys as _ghb
from stock_analyzer import self_track_record as _str
from stock_analyzer.constants import EXIT_SIGNAL_ACT_WINDOW_DAYS
from stock_analyzer.debrief_entry_calls import recs_load_start
from stock_analyzer.market_trend import fmt_session
from stock_analyzer.trade_time import et_trade_date, normalize_traded_at

HEADER = "Trades made without an app signal:"
BUY_TEXT = "Bought {t} with no app entry call in the days before"
SELL_TEXT = ("Sold {t} with no protective signal or trim card on record "
             "(stop breaches aren't logged)")
SUFFIX = "; the app's last call on it this week was a buy"
EXIT_UNAVAILABLE_LINE = "couldn't check sells: protective-signal history unreadable"
EVENTS_SELLS_LINE = "couldn't check sells against trim cards: trim-card history unreadable"
EVENTS_BUYS_LINE = "couldn't check buys against add cards: card history unreadable"
SELLS_UNCHECKED_TEXT = ("couldn't check the sale of {names} against protective "
                        "signals: the signal history loaded doesn't reach back far "
                        "enough")
SELLS_UNREADABLE_TEXT = "couldn't check the sale of {names} against the app's signals"
FAILED_LINE = "couldn't check this week's trades against the app's signals: the check failed"
HELD_HEADER = "Bought while the app was holding the name back:"
HELD_BUY_TEXT = ("Bought {t} while the app was holding it back "
                 "({surface}: {gate}, {held_on}); it was not a buy call")
HELD_BUY_EARLIER_TEXT = ("Bought {t} after the app held it back "
                         "({surface}: {gate}, {held_on}); it was not a buy call")
HELD_SAME_DAY = "same day"
HELD_UNREAD_LINE = ("couldn't check buys against names the app held back: "
                    "the gate-hold ledger was unreadable")
HELD_PROMPT = ("Bought while the app held the name back: {names}. These were not "
               "app buy calls; do not call them mistakes.")

# rec_events asks: sells = the trim cards (classify_sells' own set, which includes Act Today's
# >18% trim `conc_trim`, + the two concentration cards it does not read); buys = the
# Diversification Add card.
SELL_ASK_TYPES = tuple(_str._SELL_EVENT_TYPES) + (
    "single_name_concentration", "sector_concentration")
BUY_ASK_TYPES = tuple(_str._BUY_EVENT_TYPES)

_REQUIRED_TRADE_COLS = ("ticker", "action", "traded_at")
_REQUIRED_CALL_COLS = ("ticker", "rec_date", "rec_type")
_REQUIRED_SIGNAL_COLS = ("ticker", "signal_date")
_REQUIRED_EVENT_COLS = ("ticker", "rec_type", "fired_date")


def _empty() -> dict:
    return {"buys": [], "sells": [], "sells_unchecked": [], "sells_unreadable": [],
            "held_buys": [], "held_unread": False,
            "n_buys": 0, "n_sells": 0,
            "buys_checked": False, "sells_checked": False,
            "exit_unavailable": False, "events_unavailable": False}


def _owner_tagged(row) -> bool:
    """True when the owner marked the trade as app-prompted: a trigger_type other
    than MANUAL / blank, or followed_signal reading yes."""
    if eca._norm_text(row.get("trigger_type")) not in ("", "MANUAL"):
        return True
    return followed_signal.normalise(row.get("followed_signal")) is True


def _candidates(v) -> list:
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return []
    return list(v) if isinstance(v, (list, tuple)) else []


def _prepare_events(rec_events):
    """(buy_index, sell_index, undated_buy_tickers, undated_sell_tickers) built once,
    or None when `rec_events` can't be read (None, or not rows / a frame with the
    wrong columns).  Each index is {TICKER: [fired dates]}.  Rows are exploded to
    one per ticker (a sector card names every candidate) and handed to
    `self_track_record._rec_event_index`, the matcher Self Track Record uses."""
    if rec_events is None:
        return None
    if isinstance(rec_events, pd.DataFrame):
        if len(rec_events) and any(c not in rec_events.columns
                                   for c in _REQUIRED_EVENT_COLS):
            return None
        rows = rec_events.to_dict("records")
    elif isinstance(rec_events, (list, tuple)):
        rows = list(rec_events)
        if rows and not any(isinstance(r, Mapping) for r in rows):
            return None
    else:
        return None
    wanted = BUY_ASK_TYPES + SELL_ASK_TYPES
    exploded: list[dict] = []
    undated = {"buy": set(), "sell": set()}
    for r in rows:
        if not isinstance(r, Mapping):
            continue
        rt = str(r.get("rec_type") or "").strip()
        if rt not in wanted:
            continue
        tks = [r.get("ticker")]
        if rt in ("sector_concentration", "diversify_add"):
            tks += _candidates(r.get("candidates"))
        fd = eca._call_date(r.get("fired_date"))
        side = "buy" if rt in BUY_ASK_TYPES else "sell"
        for tk in tks:
            tk = eca._norm_text(tk)
            if not tk:
                continue
            if fd is None:
                undated[side].add(tk)
            else:
                exploded.append({"rec_type": rt, "ticker": tk, "fired_date": fd})
    df = pd.DataFrame(exploded, columns=["rec_type", "ticker", "fired_date"])
    def _flat(types):
        out: dict[str, list[date]] = {}
        for by_tk in _str._rec_event_index(df, types).values():
            for tk, ds in by_tk.items():
                out.setdefault(tk, []).extend(ds)
        return out
    return _flat(BUY_ASK_TYPES), _flat(SELL_ASK_TYPES), undated["buy"], undated["sell"]


def _window_signals(exit_signals_df):
    """({TICKER: [signal dates]}, {TICKER with an unreadable date}) or None when the
    frame can't be read (not a frame, or non-empty without ticker / signal_date)."""
    if not isinstance(exit_signals_df, pd.DataFrame):
        return None
    if len(exit_signals_df) and any(c not in exit_signals_df.columns
                                    for c in _REQUIRED_SIGNAL_COLS):
        return None
    by_tk: dict[str, list[date]] = {}
    undated: set[str] = set()
    for r in exit_signals_df.to_dict("records"):
        tk = eca._norm_text(r.get("ticker"))
        if not tk:
            continue
        d = eca._call_date(r.get("signal_date"))
        if d is None:
            undated.add(tk)
        else:
            by_tk.setdefault(tk, []).append(d)
    return by_tk, undated


def unprompted(trades_week, entry_calls_window, exit_signals_df, *,
               exit_unavailable: bool = False, rec_events=None,
               exit_covered_from=None, week_start=None, week_ending=None,
               window_trading_days: "int | None" = None,
               suppressions=None, trades_all=None) -> dict:
    """The week's BUYs and SELLs that no app signal stands behind.

    trades_week:         the week's trades (a frame with ticker / action /
                         traded_at, optionally trigger_type / followed_signal),
                         already limited to the week by the caller.
                         None / unreadable -> nothing is judged.
    entry_calls_window:  recommendations frame (ticker / rec_date / rec_type) that
                         reaches back far enough to hold every call whose window
                         can reach the week (`recs_load_start`). None -> BUYs not
                         judged. Only entry-call types are used. A BUY is prompted
                         by any entry call or add card on the name dated on or
                         before it (back to `recs_load_start(week_start, n)`).
    exit_signals_df:     the `exit_signals` frame, None = not supplied.
    exit_unavailable:    True when the caller's protective-signal read FAILED.
    rec_events:          `db.load_rec_events()` (a list of rows or a frame); None =
                         that read failed, and neither side is judged.
    exit_covered_from:   earliest signal date the frame is known to cover; a SELL
                         whose window starts earlier is not judged. None = the
                         frame is taken to cover every window.
    week_start/week_ending: bound "this week" for the suffix; both None = no bound.
                         `week_start` also sets how far back an add card counts for
                         a BUY; None / unreadable = the acted-window rule.
    suppressions:        `db.load_gate_suppressions()` (rows, or None = the ledger
                         couldn't be read). A BUY with no call behind it that has a
                         qualifying hold in its window (`gate_held_buys`) is listed in
                         `held_buys`, not `buys`. None -> `held_unread` is True when an
                         unprompted BUY is listed (never a claim of "not held").
    trades_all:          the whole journal (ticker / action / shares / traded_at), for
                         the Watchlist-lane held-name rule (`position_at_day_start`);
                         None -> a Watchlist-lane hold is not counted.
    A SELL is prompted by a protective signal or trim / concentration card within
    EXIT_SIGNAL_ACT_WINDOW_DAYS before it; a trade the owner tagged as prompted is
    never named.

    Returns {buys, sells: [{ticker, date ISO, buy_call_this_week}], held_buys:
    [{ticker, date ISO, surface, gate, held_on}], held_unread, sells_unchecked,
    sells_unreadable: [TICKER], n_buys, n_sells (owner-untagged trades with a
    readable date, plus held buys), buys_checked, sells_checked, exit_unavailable,
    events_unavailable}. A name appears once per list, at its earliest unprompted
    date; a name with a held buy is listed only in `held_buys`.
    """
    out = _empty()
    out["exit_unavailable"] = bool(exit_unavailable)
    if (not isinstance(trades_week, pd.DataFrame)
            or (len(trades_week) and any(c not in trades_week.columns
                                         for c in _REQUIRED_TRADE_COLS))):
        return out
    n = window_trading_days
    ws, we = eca._call_date(week_start), eca._call_date(week_ending)

    # ── the entry calls: {TICKER: [(rec_date, window_end)]}, names with an undated call
    calls: dict[str, list[tuple[date, date]]] = {}
    undated_call: set[str] = set()
    calls_ok = False
    if isinstance(entry_calls_window, pd.DataFrame) and (
            not len(entry_calls_window)
            or all(c in entry_calls_window.columns for c in _REQUIRED_CALL_COLS)):
        calls_ok = True
        for r in entry_calls_window.to_dict("records"):
            if str(r.get("rec_type") or "").strip() not in eca.ENTRY_CALL_REC_TYPES:
                continue
            tk = eca._norm_text(r.get("ticker"))
            if not tk:
                continue
            rd = eca._call_date(r.get("rec_date"))
            if rd is None:
                undated_call.add(tk)
                continue
            calls.setdefault(tk, []).append((rd, eca.window_end(rd, n)))

    # ── the trim / add cards
    ev = _prepare_events(rec_events)
    events_ok = ev is not None
    out["events_unavailable"] = not events_ok
    buy_asks, sell_asks, undated_buy_ask, undated_sell_ask = (
        ev if events_ok else ({}, {}, set(), set()))

    # ── the protective signals
    sig = _window_signals(exit_signals_df) if not exit_unavailable else None
    if not exit_unavailable and exit_signals_df is not None and sig is None:
        out["exit_unavailable"] = True      # a frame we can't read is a failed read
    sig_by_tk, undated_sig = sig if sig is not None else ({}, set())
    covered = eca._call_date(exit_covered_from)
    buys_checked = calls_ok and events_ok
    sells_checked = sig is not None and events_ok

    def _in_week(d: date) -> bool:
        return (ws is None or d >= ws) and (we is None or d <= we)

    def _suffix_ok(tk: str) -> bool:
        """The latest in-week entry call is strictly later than the latest in-week sell
        signal / card, and every input behind that comparison was read."""
        if not (calls_ok and events_ok and sig is not None):
            return False
        wk = [rd for rd, _ in calls.get(tk, ()) if _in_week(rd)]
        if not wk or tk in undated_call or tk in undated_sig or tk in undated_sell_ask:
            return False
        other = [d for d in sig_by_tk.get(tk, []) + sell_asks.get(tk, [])
                 if _in_week(d)]
        # strictly later: same-day rows can't be ordered, so a tie claims nothing
        return not other or max(wk) > max(other)

    # earliest add-card date that counts as a prompt for a buy: the recs load start
    # (None = no readable week start -> the acted-window rule)
    card_lo = None
    if ws is not None:
        try:
            card_lo = recs_load_start(ws, n)
        except ValueError:
            card_lo = None

    def _card_prompts(f: date, d: date) -> bool:
        """An add card fired `f` stands behind a buy on `d`."""
        if card_lo is None:
            return f <= d <= eca.window_end(f, n)
        return card_lo <= f <= d

    # ── the held-back ledger (None = couldn't read it)
    prepared = _ghb.prepare_holds(suppressions)

    def _held_rows(tk: str, d: date):
        """holds_for over the buy's window: None = couldn't check, [] = none."""
        return _ghb.holds_for(prepared, tk, d, card_lo if card_lo is not None else d,
                              trades_all)

    # ── the trades
    df = normalize_traded_at(trades_week) if len(trades_week) else trades_week
    first_buy: dict[str, date] = {}
    first_held: dict[str, tuple] = {}
    first_sell: dict[str, date] = {}
    unchecked: set[str] = set()
    unreadable: set[str] = set()
    n_buys = n_sells = 0
    for r in (df.to_dict("records") if len(df) else ()):
        tk = eca._norm_text(r.get("ticker"))
        action = eca._norm_text(r.get("action"))
        if not tk or action not in ("BUY", "SELL"):
            continue
        d = et_trade_date(r.get("traded_at"))
        if d is None:
            continue
        held_rows = _held_rows(tk, d) if action == "BUY" else None
        # a held buy is named whatever the owner's tag says (D7)
        if _owner_tagged(r) and not held_rows:
            continue
        if action == "BUY":
            n_buys += 1
            if not buys_checked or tk in undated_call or tk in undated_buy_ask:
                continue
            # any entry call on or before the buy (this week's, or last week's still
            # in the frame): the entry block already narrates it, acted or not
            if any(rd <= d for rd, _ in calls.get(tk, ())):
                continue
            # an add card on the name dated on or before the buy, back to the recs
            # load start (same reach as an entry call); with no readable week start,
            # only a card whose acted window reaches the buy
            if any(_card_prompts(f, d) for f in buy_asks.get(tk, ())):
                continue
            if held_rows:
                if tk not in first_held or d < first_held[tk][0]:
                    first_held[tk] = (d, _ghb.pick_hold(held_rows))
                continue
            if tk not in first_buy or d < first_buy[tk]:
                first_buy[tk] = d
        else:
            n_sells += 1
            if not sells_checked:
                continue
            start = d - timedelta(days=EXIT_SIGNAL_ACT_WINDOW_DAYS)
            if tk in undated_sig or tk in undated_sell_ask:
                unreadable.add(tk)
                continue
            if covered is not None and start < covered:
                unchecked.add(tk)
                continue
            if any(start <= x <= d for x in sig_by_tk.get(tk, []) + sell_asks.get(tk, [])):
                continue
            if tk not in first_sell or d < first_sell[tk]:
                first_sell[tk] = d

    # a name with a held buy is named once, under the held header
    out["buys"] = [{"ticker": tk, "date": d.isoformat(),
                    "buy_call_this_week": _suffix_ok(tk)}
                   for tk, d in sorted(first_buy.items()) if tk not in first_held]
    out["held_buys"] = [_held_row(tk, d, h) for tk, (d, h) in sorted(first_held.items())]
    out["held_unread"] = prepared is None and bool(out["buys"])
    out["sells"] = [{"ticker": tk, "date": d.isoformat(),
                     "buy_call_this_week": _suffix_ok(tk)}
                    for tk, d in sorted(first_sell.items())]
    out["sells_unchecked"] = sorted(unchecked)
    out["sells_unreadable"] = sorted(unreadable)
    out["n_buys"], out["n_sells"] = n_buys, n_sells
    out["buys_checked"] = buys_checked
    out["sells_checked"] = sells_checked
    return out


def _held_row(tk: str, d: date, h: dict) -> dict:
    """The held-buy row: surface and gate in plain words, `held_on` "same day" or
    the hold's session day."""
    return {"ticker": tk, "date": d.isoformat(),
            "surface": _ghb.lane_surface(h["lane"]) or "the app",
            "gate": _ghb.gate_phrase(h["gate_id"]) or f"gate {h['gate_id']}",
            "held_on": HELD_SAME_DAY if h["rec_date"] == d else fmt_session(h["rec_date"])}


def _held_text(r: dict) -> str:
    """One held-buy bullet: "while ... holding it back" when the hold was the same day
    as the buy, "after the app held it back" when it was an earlier day."""
    tpl = HELD_BUY_TEXT if r.get("held_on") == HELD_SAME_DAY else HELD_BUY_EARLIER_TEXT
    return tpl.format(t=r["ticker"], surface=r["surface"], gate=r["gate"],
                      held_on=r["held_on"])


def _rows(result: dict, key: str) -> list:
    """The row list under `key`; an absent key is no rows."""
    v = result.get(key)
    return [] if v is None else list(v)


def _bullet(template: str, row: dict) -> str:
    text = template.format(t=row["ticker"])
    if row.get("buy_call_this_week"):
        text += SUFFIX
    return f"• {text}."


def lines(result) -> "list[str]":
    """The debrief bullets for an `unprompted` result, plain text, [] when there
    is nothing to say. A header line, then one bullet per BUY / SELL; a failed
    protective-signal or trim-card read is one line per side that had a trade (never
    an empty "none"). `{"failed": True}` (the check itself raised) is one line.
    """
    if not isinstance(result, dict):
        return []
    body: list[str] = []
    if result.get("failed"):
        body.append(f"• {FAILED_LINE}.")
    for row in _rows(result, "buys"):
        body.append(_bullet(BUY_TEXT, row))
    for row in _rows(result, "sells"):
        body.append(_bullet(SELL_TEXT, row))
    if result.get("sells_unchecked"):
        names = ", ".join(result["sells_unchecked"])
        body.append("• " + SELLS_UNCHECKED_TEXT.format(names=names) + ".")
    if result.get("sells_unreadable"):
        names = ", ".join(result["sells_unreadable"])
        body.append("• " + SELLS_UNREADABLE_TEXT.format(names=names) + ".")
    if result.get("exit_unavailable") and (result.get("n_sells") or 0) > 0:
        body.append(f"• {EXIT_UNAVAILABLE_LINE}.")
    if result.get("events_unavailable"):
        if (result.get("n_sells") or 0) > 0:
            body.append(f"• {EVENTS_SELLS_LINE}.")
        if (result.get("n_buys") or 0) > 0:
            body.append(f"• {EVENTS_BUYS_LINE}.")
    if result.get("held_unread"):
        body.append(f"• {HELD_UNREAD_LINE}.")
    out = [HEADER] + body if body else []
    held = [f"• {_held_text(r)}." for r in _rows(result, "held_buys")]
    if held:
        out += [HELD_HEADER] + held
    return out


def tickers(result) -> "list[str]":
    """Every ticker the app wrote a bullet for (buys, held buys and sells), for the
    model-bullet drop list."""
    if not isinstance(result, dict):
        return []
    return [r["ticker"] for r in (_rows(result, "buys") + _rows(result, "held_buys")
                                  + _rows(result, "sells"))]


def prompt_line(result) -> "str | None":
    """One line for the model prompt (None when there is nothing to name): the app
    has already written the bullets; the model must not restate them or call a
    trade a mistake."""
    if not isinstance(result, dict):
        return None
    buys = [r["ticker"] for r in _rows(result, "buys")]
    sells = [r["ticker"] for r in _rows(result, "sells")]
    held = [r["ticker"] for r in _rows(result, "held_buys")]
    if not buys and not sells and not held:
        return None
    parts = []
    if buys or sells:
        bits = []
        if buys:
            bits.append("bought " + ", ".join(buys))
        if sells:
            bits.append("sold " + ", ".join(sells))
        parts.append("Trades made with no app signal or trim card on record this week ("
                     + "; ".join(bits)
                     + "). The app has already written one bullet for each at the top of "
                       "\"Decisions you made\"; do not restate them, and do not call any of them "
                       "a mistake or say the app advised otherwise.")
    if held:
        parts.append(HELD_PROMPT.format(names=", ".join(held)))
    return " ".join(parts)

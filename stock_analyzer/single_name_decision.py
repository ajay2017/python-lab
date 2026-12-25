"""Gate module: what the 🔧 Tune-up / 🔗 Risk Analysis single-name card tells the owner today
(A4 C3a-i, docs/plans/tuneup-sell.md "C3 build spec"; owner answers Q1-Q5 2026-12-22).

The single-name card no longer sells anything. The app's one single-name sale is 🏠 Act Today's
(the >18% trim to the 15% ceiling, `concentration_trim`, plus the earnings-week, risk-off, exit
and Sell-signal sales it already carries), so the card states a DECISION about today's sale of
its name: the Act Today sale it relays, or why there is no trim today, or "no decision" when the
check couldn't run. It never carries a size, a share count, a dollar figure or a "Sell" line.

First match wins:

  1  unread / stale            the Act Today read isn't for the current book (a refresh is offered)
  2  unchecked / view          the Act Today cover couldn't be built
  3  act_sells                 Act Today exits, risk-off trims or sells the name (exit / risk_off /
                               sale)
  4  unchecked / weight_unread the weight or share count couldn't be read
  5  conditional               Act Today's trim of the name applies only if the company hasn't
                               reported yet (report day, `report_window.is_conditional_trim`)
  6  `concentration_trim.decide` states: subshare, unchecked / mismatch (a trim is due but Act Today
     has none: fail closed, refresh), in_window (under the earnings-week line / under one share /
     mismatch), none (at or over the ceiling but not above the trim trigger, or under the ceiling)

`concentration_trim` is the SHARED rule (one freshness per number): the same holdings and the same
earnings days Act Today uses decide whether a trim is due, so this card can never say "no trim"
about a name Act Today trims, nor stay silent about a due trim Act Today lacks (that is the fail-
closed "mismatch" state). `hold_line` states the G-04 add hold ("Adds held: ...") only in a decided
state and only when the weight is read and at or above the ceiling.

Pure (no streamlit, no I/O, no session state, no date logic; inputs are never mutated; every
function returns a result and never raises) so app.py stays render-only. Every threshold in a text
comes from `constants.py`. No `$`, `**` or share count in any produced text (🙈 Hide values masks
shares; the strings render unmasked).

  decide(ticker, weight_pct, shares, cover, *, ...)   -> {"state","reason","text","hold_line","refresh"}
  decide_read(ticker, weight_pct, shares, read, *, ...) -> decide over the verified Act Today read (A6 C6)
  decide_card(card, cover, port_df, earnings_by_ticker, *, ...) -> that dict + "ticker"
  error_result()                                       -> the "couldn't run" decision
  strip_sale(items)                                    -> items with the single-name sale text blanked
  restore_deferred(cards, deferred)                    -> cards + the Brief's deferred single-name cards
"""
from __future__ import annotations

import math
from numbers import Integral

from stock_analyzer import (
    act_sell_cover,
    concentration_trim,
    held_trim_owner,
    stale_withhold,
    standing_trim_settle,
    trim_sizing,
)
from stock_analyzer.constants import SINGLE_NAME_CEILING, SINGLE_NAME_TRIM_TRIGGER

STATE_UNREAD = "unread"
STATE_UNCHECKED = "unchecked"
STATE_ACT_SELLS = "act_sells"
STATE_CONDITIONAL = "conditional"
STATE_SUBSHARE = "subshare"
STATE_IN_WINDOW = "in_window"
STATE_NONE = "none"

SINGLE_NAME_TYPE = "single_name_concentration"

ERROR_TEXT = "No single-name decision today: the check couldn't run."


def _result(state, reason, text, hold_line=None, refresh=False) -> dict:
    return {"state": state, "reason": reason, "text": text, "hold_line": hold_line,
            "refresh": refresh}


def error_result() -> dict:
    """The decision for a card whose check couldn't run at all (never a blank card)."""
    return _result(STATE_UNCHECKED, "error", ERROR_TEXT)


def _pos(x):
    """Finite float > 0, else None (bool, None, NaN, inf, non-numeric, <= 0)."""
    if isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0 else None


def _days(x):
    """Earnings days as an int (any integral type, e.g. a numpy int), else None (bool, float,
    garbage): the same reading `concentration_trim` applies."""
    if isinstance(x, bool) or not isinstance(x, Integral):
        return None
    return int(x)


def _is_unread(flag) -> bool:
    """Fail toward unread: "changed" / "unread" or any other truthy flag reads unread, and a flag
    whose truth value raises reads unread (`stale_withhold.withheld_reason`, A6 C10)."""
    return stale_withhold.withheld_reason(flag) is not None


def _in_conditional(conditional, t) -> bool:
    """True when `t` is among the tickers `conditional` names (case-insensitive); None, a bare
    str / bytes / dict, a non-iterable or one that raises makes no claim."""
    if conditional is None or isinstance(conditional, (str, bytes, dict)):
        return False
    try:
        return any(isinstance(x, str) and x.strip().upper() == t for x in list(conditional))
    except Exception:  # noqa: BLE001
        return False


def _weight_unread_text(t) -> str:
    return f"No single-name decision today: {t}'s weight couldn't be read."


def _refresh_tail(surface) -> str:
    # On 🏠 Home itself there is no refresh to offer: Home's own next build re-checks it.
    return stale_withhold.tail("home" if surface == "home" else "page")


def _mismatch_text(t, surface="card") -> str:
    return (f"No single-name decision today: {t} is over the {SINGLE_NAME_TRIM_TRIGGER:.0f}% trim "
            f"trigger but 🏠 Act Today has no trim of it, so the check didn't finish. "
            f"{_refresh_tail(surface)}")


def _earnings_mismatch_text(t, when, floor, surface="card") -> str:
    # Review FIX-FIRST (C3a-i): an earnings-week trim on a name at or under the 18% trigger (8 or
    # more holdings put the line under 18%) must not claim "over the 18% trim trigger".
    return (f"No single-name decision today: {t} reports {when} and is over its {floor:.1f}% "
            f"earnings-week line, but 🏠 Act Today has no trim of it, so the check didn't finish. "
            f"{_refresh_tail(surface)}")


def _subshare_text(t) -> str:
    return (f"No trim today: {t} is over the {SINGLE_NAME_TRIM_TRIGGER:.0f}% trim trigger, but its "
            f"excess over the {SINGLE_NAME_CEILING:.0f}% ceiling is under one share at today's price.")


def decide(ticker, weight_pct, shares, cover, *, earnings_days=None, n_positions=0,
           conditional=None, unread=False, surface="card") -> dict:
    """The single-name decision for one held name -> {"state", "reason", "text", "hold_line",
    "refresh"}; first match wins (see the module doc). `cover` = `act_sell_cover.view_sell_cover(view)`
    (None = the Act Today view couldn't be built); `earnings_days` = THIS ticker's days to its
    report; `n_positions` = the holding count (the earnings-week line scales with it);
    `conditional` = `act_sell_cover.conditional_trim_tickers(view)`; `unread` = the Act Today read
    isn't for the current book: "changed" / "unread" (A6 C10), read through
    `stale_withhold.withheld_reason` (a legacy truthy flag reads "changed"). `surface` = "home"
    on 🏠 Home (the mismatch text then says Home's next build re-checks it, since Home has no
    refresh to offer); any other value (the default "card", later "rebalancer") offers
    "🔄 Refresh from Home". Never raises: anything unexpected is the "couldn't run" decision."""
    try:
        t = str(ticker).strip().upper()
        w, s = _pos(weight_pct), _pos(shares)
        hold = (f"Adds held: 📈 Grow Today adds nothing to {t} while it is at or above "
                f"{SINGLE_NAME_CEILING:.0f}%."
                if w is not None and w >= SINGLE_NAME_CEILING else None)
        r = stale_withhold.withheld_reason(unread)
        if r is not None:
            return _result(STATE_UNREAD, "stale",
                           stale_withhold.text(r, noun="single-name",
                                               surface=("home" if surface == "home" else "page")),
                           refresh=True)
        if not isinstance(cover, dict):
            return _result(STATE_UNCHECKED, "view",
                           f"No single-name decision today: 🏠 Act Today couldn't be built, so its "
                           f"sales of {t} couldn't be checked.")
        entry = act_sell_cover.cover_for(cover, t)
        if entry is not None:
            if entry.get("exit") is True:
                return _result(STATE_ACT_SELLS, "exit",
                               f"No separate trim: 🏠 Act Today exits {t} today.", hold)
            if entry.get("risk_off") is True:
                return _result(STATE_ACT_SELLS, "risk_off",
                               f"No separate trim: today's sale of {t} is 🏠 Act Today's "
                               f"risk-off trim.", hold)
            return _result(STATE_ACT_SELLS, "sale",
                           f"No separate trim: today's sale of {t} is the one on 🏠 Act Today.", hold)
        if w is None or s is None:
            return _result(STATE_UNCHECKED, "weight_unread", _weight_unread_text(t))
        if _in_conditional(conditional, t):
            return _result(STATE_CONDITIONAL, "conditional",
                           f"No separate trim: 🏠 Act Today's trim of {t} applies only if the "
                           f"company hasn't reported yet.", hold)
        days = _days(earnings_days)
        d = concentration_trim.decide(w, s, days)
        st_ = d.get("state")
        if st_ == "subshare":
            return _result(STATE_SUBSHARE, "subshare", _subshare_text(t), hold)
        if st_ == "trim":
            return _result(STATE_UNCHECKED, "mismatch", _mismatch_text(t, surface), refresh=True)
        if st_ == "in_window":
            try:
                n = int(n_positions)
            except Exception:  # noqa: BLE001
                n = 0
            floor = trim_sizing.earnings_overweight_floor(n)
            when = "today" if days == 0 else f"in {days}d"
            ed = trim_sizing.earnings_week_decision(w, n, s)
            if ed is None:
                return _result(STATE_IN_WINDOW, "under_line",
                               f"No trim today: {t} reports {when} and is at or under its "
                               f"{floor:.1f}% earnings-week line, so the earnings-week rule sizes "
                               f"no sale before the report.", hold)
            if ed.get("trim_shares") == 0:
                if ed.get("basis") == "standing_in_window":
                    # Over the trim trigger but not above the earnings-week line (a small book):
                    # the sale it would size is the standing one, under one share.
                    return _result(STATE_SUBSHARE, "subshare", _subshare_text(t), hold)
                return _result(STATE_IN_WINDOW, "subshare",
                               f"No trim today: {t} reports {when}; it is over its {floor:.1f}% "
                               f"earnings-week line by less than one share at today's price.", hold)
            if ed.get("basis") == "earnings_week":
                return _result(STATE_UNCHECKED, "mismatch",
                               _earnings_mismatch_text(t, when, floor, surface), refresh=True)
            # standing_in_window is reached only above the 18% trigger (a small book)
            return _result(STATE_UNCHECKED, "mismatch", _mismatch_text(t, surface), refresh=True)
        if st_ == "none":
            if w >= SINGLE_NAME_CEILING:
                return _result(STATE_NONE, "none",
                               f"No trim today: {t} is {w:.1f}% of your book, at or over the "
                               f"{SINGLE_NAME_CEILING:.0f}% ceiling but not above the "
                               f"{SINGLE_NAME_TRIM_TRIGGER:.0f}% single-name trim trigger, and "
                               f"🏠 Act Today has no sale of it.", hold)
            return _result(STATE_NONE, "none",
                           f"No trim today: {t} is under the {SINGLE_NAME_CEILING:.0f}% ceiling "
                           f"now, and 🏠 Act Today has no sale of it.", hold)
        return _result(STATE_UNCHECKED, "weight_unread", _weight_unread_text(t))
    except Exception:  # noqa: BLE001 — a decision helper never raises into a render
        return error_result()


def decide_read(ticker, weight_pct, shares, read, *, earnings_days=None, n_positions=0,
                surface="card") -> dict:
    """`decide(...)` for one ⚖️ Rebalancer row over the verified Act Today read
    (`_verified_act_today_read()`), A6 C6. Off a CHANGED book the inputs are HEAD's
    (`stale_withhold.relay_input(read, ticker, "book")`), so the decision is `decide`'s, byte for
    byte. On a CHANGED book (OQ4: never "none") only a full exit that still stands is stated
    (`hold_line` None: the "Adds held" line is dropped, `refresh` False; the held share count is
    used only on an untouched name); anything else is the "No decision" result (state unread,
    reason "changed", `refresh` True). Never raises."""
    try:
        t = str(ticker).strip().upper()
        ri = stale_withhold.relay_input(read, t, "book")
        if not ri["changed"]:
            return decide(t, weight_pct, shares, ri["cover"], earnings_days=earnings_days,
                          n_positions=n_positions, conditional=ri["conditional"],
                          unread=ri["unread"], surface=surface)
        if ri["unread"]:
            return _result(STATE_UNREAD, "changed", ri["text"], None, refresh=True)
        d = decide(t, weight_pct, shares if ri["held_shares_ok"] else None, ri["cover"],
                   earnings_days=earnings_days, n_positions=n_positions,
                   conditional=ri["conditional"], unread=False, surface=surface)
        if d.get("state") != STATE_ACT_SELLS:
            return _result(STATE_UNREAD, "changed",
                           stale_withhold.text("changed", ticker=t or None), None, refresh=True)
        return {**d, "hold_line": None, "refresh": False}
    except Exception:  # noqa: BLE001 — a decision helper never raises into a render
        return error_result()


def decide_card(card, cover, port_df, earnings_by_ticker, *, conditional=None,
                unread=False, surface="card") -> dict:
    """`decide(...)` for one single-name card / rec, plus `"ticker"` (its subject, None when the
    card names none). The subject is `standing_trim_settle.rec_subject_need(card)[0]`; the weight,
    share count and holding count come from the enriched book (`held_trim_owner.book_inputs`, the
    row's `Weight (%)`, never the rec's own weight); `earnings_by_ticker` = the upper-cased
    {ticker: days} map (`trim_sizing.earnings_days_by_ticker`), None / not a dict = no one is in
    the window. No readable subject is the "couldn't run" decision. Never raises."""
    try:
        subject = standing_trim_settle.rec_subject_need(card)[0]
        if not subject:
            return {**error_result(), "ticker": None}
        inp = held_trim_owner.book_inputs(port_df, subject)
        days = earnings_by_ticker.get(subject) if isinstance(earnings_by_ticker, dict) else None
        out = decide(subject, inp["weight_pct"], inp["shares"], cover, earnings_days=days,
                     n_positions=inp["n_positions"], conditional=conditional, unread=unread,
                     surface=surface)
        return {**out, "ticker": subject}
    except Exception:  # noqa: BLE001
        return {**error_result(), "ticker": None}


def strip_sale(items) -> list:
    """A new list in which every single-name card / rec has its sale text blanked
    (`recommendation` and `expected_outcome` "" and `trim_shares` None), so no downstream settler
    sizes against a sale the card doesn't make. Every other item is the same object; a non-list /
    tuple is []. Inputs are never mutated."""
    if not isinstance(items, (list, tuple)):
        return []
    out = []
    for it in items:
        if isinstance(it, dict) and it.get("type") == SINGLE_NAME_TYPE:
            out.append({**it, "recommendation": "", "expected_outcome": "", "trim_shares": None})
        else:
            out.append(it)
    return out


def restore_deferred(cards, deferred) -> list:
    """`cards` plus each Brief-deferred single-name card (`deferred` = `portfolio_tuneup_deferred`,
    {TICKER: {"text", "card"}}), in ticker order, unless its name already has a single-name card
    among `cards`: the card now states a decision, so it is never dropped for an Act Today sale.
    A payload that is not a dict or carries no dict `card` adds nothing. A new list; inputs are
    never mutated; non-list `cards` is []."""
    if not isinstance(cards, (list, tuple)):
        return []
    out = list(cards)
    if not isinstance(deferred, dict):
        return out
    try:
        have = {standing_trim_settle.rec_subject_need(c)[0] for c in out
                if isinstance(c, dict) and c.get("type") == SINGLE_NAME_TYPE}
        for key in sorted(deferred, key=lambda k: str(k).upper()):
            payload = deferred[key]
            card = payload.get("card") if isinstance(payload, dict) else None
            if not isinstance(card, dict):
                continue
            subject = standing_trim_settle.rec_subject_need(card)[0]
            if subject is not None and subject in have:
                continue
            out.append(card)
            if subject is not None:
                have.add(subject)
    except Exception:  # noqa: BLE001
        return list(cards)
    return out
